"""The run loop: implement, prove, repair; able to wait, stop and continue.

``run`` takes an approved contract. ``run_goal`` starts one step earlier:
the Intent agent drafts the checks and the run waits for a person to approve
them. ``resume`` continues a run whose process ended, from the checkpoint in
its run folder.

With no model configured the graph applies fixed rules and writes plain
prompts; ``tests/test_controller.py`` pins what those produce.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.errors import NodeCancelledError
from langgraph.types import Command

from contexer.agents.base import CodingAgentAdapter
from contexer.checkpoint import ShadowRepo, SnapshotError
from contexer.checkpoint.ignored import before_a_run
from contexer.checkpoint.outside import named
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.kinds import in_short
from contexer.contract.lint import flagged_lines
from contexer.contract.models import utc_now
from contexer.contract.runrecord import (
    RecordError,
    RunRecord,
    finish,
    keep_approval,
    keep_start,
    read_record,
    record_path,
)
from contexer.contract.store import CONTEXER_DIR, CONTRACTS_DIR, approved_automatically
from contexer.contract.unproven import left_beside, never_passed, note_approval, note_passed
from contexer.controller.models import RunOutcome, RunSettings
from contexer.controller.prompts import implement_prompt
from contexer.controller.shared import ContractGuard
from contexer.crew.budget import Budget
from contexer.crew.transcript import Masker, Trace, repaired_calls
from contexer.evidence.rundir import RUNS_DIR, RunDir, write_whole
from contexer.evidence.test_report import AgentUsage
from contexer.graph.build import CHECKPOINT_FILE, build_graph, step_limit
from contexer.graph.context import (
    ASKING_FILE,
    STOPPED_FILE,
    AskFn,
    DetailFn,
    EventFn,
    RunContext,
    RunEvent,
    guard_digest,
)
from contexer.graph.cut_off import cut_off_turn, take_turn
from contexer.graph.endings import crashed_outcome, stopped_outcome
from contexer.graph.facts import take_up
from contexer.graph.kept_secrets import put_back_missing
from contexer.graph.replays import saved_so_far
from contexer.graph.resume_point import asking_attempt, left_by_a_kill
from contexer.graph.saved_meanwhile import asking_mark, keep_saved, what_became
from contexer.graph.state import UNSCORED, LoopState
from contexer.intent.store import IntentStore
from contexer.verification.checks import masking
from contexer.verification.runner import CheckRunner
from contexer.workflow.inspector import RepositoryInspector
from contexer.workflow.static_site import servers_in


class ResumeError(Exception):
    """A run cannot be continued: it does not exist, has no checkpoint, or what defines done changed."""


class GraphController:
    def __init__(
        self,
        project_dir: str | Path,
        agent: CodingAgentAdapter,
        settings: RunSettings | None = None,
        *,
        url: str | None = None,
        on_event: EventFn | None = None,
        runner: CheckRunner | None = None,
        model: BaseChatModel | None = None,
        ask: AskFn | None = None,
        budget: Budget | None = None,
        corrections: Any = None,
        can_ask: bool | None = None,
        models: dict[str, BaseChatModel] | None = None,
        on_detail: DetailFn | None = None,
        escalation: CodingAgentAdapter | None = None,
        spent: Sequence[AgentUsage] = (),
    ) -> None:
        self.project = Path(project_dir).resolve()
        self.agent = agent
        # The same agent on a stronger model; the run switches to it once, by a rule in code (graph/facts.py).
        self.escalation = escalation
        self.settings = settings or RunSettings()
        self.url = url
        self.on_event = on_event or (lambda _kind, _msg: None)
        # The same events with their data, for a live view or `--json`.
        self.on_detail = on_detail
        self.runner = runner or CheckRunner(trace="on-failure")
        # The model for Contexer's own agents (Intent, Triage, Diagnoser). None: the rules decide.
        self.model = model
        self.models = dict(models or {})
        # How a person is asked. None: nobody is there, so nothing is approved and nobody is asked.
        self.ask = ask
        # Whether Triage may stop the run to ask a question. Approvals do not depend on it.
        self.can_ask = (ask is not None) if can_ask is None else (can_ask and ask is not None)
        self.budget = budget
        # What an agent used for this run before it began. ``budget`` has it already: it is counted there as it is spent.
        self.spent = list(spent)
        # Called between attempts; returns a correction the person gave since, or None.
        self.corrections = corrections
        # Set as soon as a run ends, also when it is stopped with an exception.
        self.last_outcome: RunOutcome | None = None

    # -- starting ------------------------------------------------------------------------------

    async def run(self, contract: Contract, others: list[Contract] | None = None) -> RunOutcome:
        """Drive the agent to an approved contract."""
        if contract.status != "approved":
            raise ValueError(f"contract '{contract.id}' must be approved before a run ({contract.status})")
        said = left_by_a_kill(self.project)  # `initial_state` snapshots what is there as the project's own
        ctx = self._context(RunDir.create(self.project))
        if said:
            ctx.event("strategy", said)
        ctx.contract = contract
        self._set_others(ctx, contract.id, others)
        for line in left_beside(ctx.store, contract) if ctx.unbuilt else []:
            ctx.event("strategy", line)  # this run approves nothing, so nothing replaces the others of its goal
        state = self.initial_state(ctx, goal=contract.goal, contract_id=contract.id)
        state["approved_hash"] = contract.content_hash()
        self._keep_approval(ctx, contract.id, state["approved_hash"])
        state["prompt"] = implement_prompt(contract, ctx.repo, ctx.others, start=ctx.app_start())
        return await self._drive(ctx, state)

    async def run_goal(
        self,
        goal: str,
        draft: Contract | None = None,
        others: list[Contract] | None = None,
        contract_id: str | None = None,
        origin: str = "",
    ) -> RunOutcome:
        """Start from a goal: draft the checks (or take ``draft``), wait for approval, then build."""
        if draft is None and self.model is None:
            raise ValueError("a goal needs a model to draft its checks, or a draft contract")
        said = left_by_a_kill(self.project)
        store = ContractStore(self.project)
        if draft is not None:
            store.save(draft)
            contract_id = draft.id
        ctx = self._context(RunDir.create(self.project))
        if said:
            ctx.event("strategy", said)
        self._set_others(ctx, contract_id or "", others if others is not None else store.list())
        state = self.initial_state(ctx, goal=goal, contract_id=contract_id or "", origin=origin)
        return await self._drive(ctx, state)

    def initial_state(self, ctx: RunContext, *, goal: str, contract_id: str, origin: str = "") -> LoopState:
        baseline = ctx.shadow.snapshot(f"{ctx.run.run_id}/0", "baseline")
        ctx.shadow.begin()
        self._keep_start(ctx)
        if inside := ctx.shadow.unsubmodules():
            one = len(inside) == 1
            ctx.event(
                "strategy",
                f"{named(inside)} {'is a git repository of its own' if one else 'are git repositories of their own'} inside the project. What changes in "
                f"{'it' if one else 'them'} is in no snapshot, diff or commit of this run, and the run cannot put it back.",
            )
        lean = getattr(ctx.agent, "lean", None)
        ctx.were_files = servers_in(self.project) if ctx.repo is not None and ctx.repo.is_static_site else None
        return LoopState(
            were_files=ctx.were_files,
            lean=lean.as_json() if lean is not None else None,
            run_id=ctx.run.run_id,
            goal=goal,
            goal_origin=origin,
            started_at=utc_now(),
            contract_id=contract_id,
            other_ids=[c.id for c in ctx.others],
            unproven_ids=[c.id for c in ctx.unbuilt],
            intent_id="",
            approved_hash="",
            guard=ctx.recapture_guard(),
            correction="",
            corrections=[],
            restate="",
            n=0,
            attempts=[],
            snapshots={"0": baseline},
            current=baseline,
            best=None,
            best_score=UNSCORED,
            session_id=None,
            fresh=True,
            prompt="",
            last_signatures=[],
            repeats={},
            reverted_from=None,
            changed=[],
            app_error=None,
            move="",
            decisions=[],
            asked=0,
            answer="",
            agents=[row.model_dump(mode="json") for row in self.spent],
            cost_usd=0.0,
            elapsed=0.0,
            terminal="",
            reason="",
        )

    # -- continuing ------------------------------------------------------------------------------

    async def resume(self, run_id: str, *, correction: str | None = None, reapprove: bool = False) -> RunOutcome:
        """Continue a run from its checkpoint: reset the files to the last snapshot, then go on.

        A coding turn the run was stopped in is continued in its session, with its files (``cut_off.py``).
        ``reapprove``: show the approved checks and go on only if the person approves them again (a resume that
        ends in a pull request), before any file is touched.
        """
        path = self.project / CONTEXER_DIR / RUNS_DIR / run_id
        if not run_id.strip() or not path.is_dir():
            raise ResumeError(f"There is no run '{run_id}' in this project (looked in {path.parent}).")
        if not (path / CHECKPOINT_FILE).is_file():
            raise ResumeError(f"Run '{run_id}' has no checkpoint. Only runs on the graph engine can be resumed.")
        said = left_by_a_kill(self.project, run_id)  # another run's, killed since this one
        ctx = self._context(RunDir(run_id=run_id, path=path))
        if said:
            ctx.event("strategy", said)
        ctx.pending_correction = (correction or "").strip() or None
        return await self._drive(ctx, None, reapprove=reapprove)

    def _prepare_resume(
        self,
        ctx: RunContext,
        values: dict[str, Any],
        waiting: bool,
        next_nodes: tuple[str, ...] = (),
        *,
        reapprove: bool = False,
    ) -> None:
        """Bring the project and the context back to where the checkpoint says the run was."""
        assert ctx.guard is not None
        # The checkpoint is in the project, where the agent's code can write it; what a person approved and what
        # Contexer last wrote of the files that define done are also kept outside it (contract/runrecord.py).
        record = self._record(ctx)
        contract_name = values.get("contract_id") or record.contract_id
        named = f"contract '{contract_name}'" if contract_name else "its contract"
        now, then, kept = guard_digest(ctx.guard), dict(values.get("guard") or {}), record.guard
        touched = sorted(name for name in set(now) | set(then) | set(kept) if not now.get(name) == then.get(name) == kept.get(name))
        if touched and not (now == kept and self._only_who_approved(values, touched)):
            rewritten = (
                " The run's checkpoint agrees with the files but not with what Contexer noted outside the project, "
                "so both were rewritten."
                if now == then
                else ""
            )
            raise ResumeError(
                f"What defines done changed while run '{ctx.run.run_id}' was stopped ({', '.join(touched)}; {named})."
                f"{rewritten} Nobody approved that inside this run, so it is not continued. Start a new run."
            )
        approved_hash = values.get("approved_hash") or ""
        if approved_hash and approved_hash not in record.approved:
            raise ResumeError(
                f"Run '{ctx.run.run_id}' says {named} was approved at a hash that nobody approved in this run "
                "(Contexer notes each approval outside the project). Its checkpoint was changed while it was stopped, "
                "so it is not continued. Start a new run."
            )
        if values.get("escalated_at") is not None and ctx.escalation is None:
            # The state says which model the run had reached; without that agent it would go back to the first.
            raise ResumeError(
                f"Run '{ctx.run.run_id}' had switched to its second coding model, and this resume was given none. "
                "Resume with the same --agent and the [agent] escalate_model it ran with, or start a new run."
            )
        store = ContractStore(self.project)
        contract_id = values.get("contract_id") or ""
        try:
            contract = store.load(contract_id) if contract_id and store.exists(contract_id) else None
            ctx.others = [store.load(cid) for cid in values.get("other_ids", []) if store.exists(cid)]
            ctx.unbuilt = [store.load(cid) for cid in values.get("unproven_ids", []) if store.exists(cid)]
        except ContractError as exc:
            raise ResumeError(f"Run '{ctx.run.run_id}' cannot be continued: {exc}") from exc
        take_up(ctx, values.get("baseline"))
        ctx.runner.left_in_app.checks.update(saved_so_far(ctx, int(values.get("n") or 0)))
        ctx.were_files = values.get("were_files")  # the files are the turn's by now
        if contract is not None and contract.status == "approved" and contract.content_hash() == values.get("approved_hash"):
            ctx.contract = contract
        elif not waiting and values.get("n", 0) > 0 and not values.get("restate"):
            raise ResumeError(f"Run '{ctx.run.run_id}' cannot be continued: {named} is no longer approved.")
        if reapprove and ctx.contract is not None:
            # Before anything is put back. A run with no approved checks yet asks for them in its approve node.
            ctx.now_theirs = self._approve_again(ctx, ctx.contract)
        ctx.base_elapsed = float(values.get("elapsed") or 0.0)
        ctx.mirror = dict(values)
        if ctx.budget is not None:
            # A new process builds a new budget. What the run's agents had spent is in the state.
            for row in values.get("agents") or []:
                ctx.budget.spend(int(row.get("tokens_in") or 0), int(row.get("tokens_out") or 0), row.get("cost_usd"))
            ctx.budget.other_usd = float(values.get("cost_usd") or 0.0)
        for saved in sorted(ctx.run.path.glob("attempt-*/result.json")):
            try:
                json.loads(saved.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ResumeError(
                    f"Run '{ctx.run.run_id}' cannot be continued: {saved.parent.name}/{saved.name} cannot be read "
                    f"({type(exc).__name__}). The run was probably killed while writing it. Start a new run."
                ) from exc
        marker = ctx.run.path / STOPPED_FILE
        try:
            stopped_work = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
        except (OSError, ValueError) as exc:
            raise ResumeError(f"Run '{ctx.run.run_id}' cannot be continued: {marker.name} cannot be read ({type(exc).__name__}).") from exc
        marker.unlink(missing_ok=True)
        # The coding turn that was under way, if its agent had said its session. Read once, like the marker.
        under_way = take_turn(ctx.run.path)
        current = values.get("current")
        if not current:
            return
        found = ctx.shadow.snapshot(f"{ctx.run.run_id}/before-resume", "the files as they were when the run was resumed")
        # The secret files are in no snapshot: only one that is missing is put back. A changed one may be the person's.
        put_back_missing(ctx)
        if "guard_snapshot" in next_nodes:
            # The coding agent's turn had returned and only its snapshot was missing. That work is what the
            # next node must see: after an orderly stop it is in the `stopped` snapshot, after a kill it is
            # still in the project.
            if stopped_work:
                ctx.shadow.restore(stopped_work)
            return
        # Whatever a cut-off turn left behind was kept above; the files go back to the state the next node expects.
        asking = None if asking_mark(ctx.run.path).get("left") else asking_attempt(ctx.run.path)
        put_back = ctx.shadow.changed_paths(found, current)
        if asking is not None and keep_saved(ctx.shadow, ctx.run.run_id, found):
            put_back = [path for path in put_back if path not in ctx.shadow.made_meanwhile]
        left = ctx.shadow.restore(current)
        put_back = [path for path in put_back if path not in left]
        (ctx.run.path / ASKING_FILE).unlink(missing_ok=True)
        if asking is not None:
            but = f", except {', '.join(left)}, which a program has open: it is as that replay left it" if left else ""
            ctx.event(
                "revert",
                f"This run was ended while the project held the code as it was found, to compare the attempt with it. The files of attempt {asking} are back{but}.",
            )
            # What the run had kept and could not say any more is said too.
            if became := what_became(ctx.shadow, ctx.run.run_id, ctx.shadow.times_kept(ctx.run.run_id), current, f"in attempt {asking}"):
                ctx.event("revert", became)
        elif left:
            said = f"Not put back to where the run left off, because a program has it open: {', '.join(left)}. This run goes on with it as it is."
            ctx.event("revert", said, put_back=False)
        said = ""
        if put_back:
            # It may be what a cut-off turn left, or what the person changed since. Code cannot tell which, so it
            # says what it did and where the files are.
            listed = ", ".join(put_back[:8]) + (f" and {len(put_back) - 8} more" if len(put_back) > 8 else "")
            said = (
                f"Resuming put {len(put_back)} file(s) back to where the run left off: {listed}. What was there is "
                f"kept: `contexer restore {ctx.run.run_id} --before-resume`."
            )
        if next_nodes == ("coder_turn",) and not waiting:
            # Stopped inside a coding turn. The node brings that turn's files back and goes on in its session
            # (graph/cut_off.py); until it does, the files are where every other node expects them.
            ctx.cut_off = cut_off_turn(ctx, values, under_way, stopped_work, found)
        if ctx.cut_off is not None:
            ctx.cut_off.put_back = said  # said by the node, if the turn is not continued after all
        elif said:
            ctx.event("revert", said)

    def _only_who_approved(self, values: dict[str, Any], behind: list[str]) -> bool:
        """Whether the checkpoint is behind the record in nothing but who approved the checks this run was built against.

        A run that was stopped between the two in :meth:`_approve_in_their_name` leaves that, and goes on: the record is
        outside the project, where the coding agent's turn does not write (what that is worth: ``contract/runrecord.py``).
        ``behind`` are the files the checkpoint has another digest of. Any more, and a step that was not stored had written
        them: going on would drop the rest of that step without a word, such as an answer about the reading of the goal.
        """
        contract_id = str(values.get("contract_id") or "")
        if behind != [f"{CONTEXER_DIR}/{CONTRACTS_DIR}/{contract_id}.json"]:
            return False
        try:
            contract = ContractStore(self.project).load(contract_id)
        except ContractError:
            return False
        return contract.status == "approved" and contract.content_hash() == values.get("approved_hash")

    # -- the loop ----------------------------------------------------------------------------------

    async def _drive(self, ctx: RunContext, state: LoopState | None, *, reapprove: bool = False) -> RunOutcome:
        # Whatever cuts a text during the run (a command's output, a diff, a file) masks it first.
        with masking(ctx.secrets()):
            return await self._to_the_end(ctx, state, reapprove=reapprove)

    async def _to_the_end(self, ctx: RunContext, state: LoopState | None, *, reapprove: bool) -> RunOutcome:
        config: dict[str, Any] = {
            "configurable": {"thread_id": ctx.run.run_id},
            "recursion_limit": step_limit(self.settings.max_repair_rounds),
        }
        resuming = state is None
        if not resuming:
            ctx.mirror = dict(state or {})
        try:
            async with AsyncSqliteSaver.from_conn_string(str(ctx.run.path / CHECKPOINT_FILE)) as saver:
                graph = build_graph(ctx, saver)
                send: Any = state
                first_question: Any = None
                if resuming:
                    snapshot = await graph.aget_state(config)
                    if not snapshot.values:
                        raise ResumeError(f"Run '{ctx.run.run_id}' has an empty checkpoint; it ended before it began.")
                    if not snapshot.next:
                        # Its run.json is in the project, where the agent's code can write it: a result read back
                        # from there is not given out (or handed off) as the run's.
                        raise ResumeError(
                            f"Run '{ctx.run.run_id}' has already finished, so there is nothing to continue. Its result "
                            "is not read back from run.json and given out again: `contexer runs show "
                            f"{ctx.run.run_id}` shows how it ended, and a new run proves the checks again."
                        )
                    waiting = [i for task in snapshot.tasks for i in task.interrupts]
                    self._prepare_resume(ctx, dict(snapshot.values), bool(waiting), tuple(snapshot.next), reapprove=reapprove)
                    send = None
                    first_question = waiting[0].value if waiting else None
                try:
                    if first_question is not None:
                        send = Command(resume=self._answer(ctx, first_question))
                    if ctx.now_theirs:  # last: whoever leaves the question above has a run that resumes as before
                        await asyncio.sleep(0)  # a Ctrl+C that came with the yes is taken here, before anything is written
                        send = Command(resume=send.resume if send is not None else None, update=self._approve_in_their_name(ctx))
                    while True:
                        # "sync": the checkpoint is on disk before the next node starts, so a killed process loses
                        # at most the node it was in.
                        result = await graph.ainvoke(send, config, durability="sync")
                        waiting_for = result.get("__interrupt__") if isinstance(result, dict) else None
                        if not waiting_for:
                            break
                        send = Command(resume=self._answer(ctx, waiting_for[0].value))
                    finish(self.project, ctx.run.run_id)  # the graph reached its end: this run is never resumed
                except BaseException as exc:
                    # LangGraph reports a cancel raised from inside a node (an adapter's own timeout scope,
                    # say) as NodeCancelledError. To the run it is the same thing: it was stopped.
                    stopped = isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, NodeCancelledError))
                    if stopped or getattr(exc, "stops_run", False):
                        # Ctrl+C, or the person walked away from a question. The app stops first, then the
                        # agent, then the files go back to a state that was proven or found.
                        ctx.close_app()
                        self._stop_agents()
                        self.last_outcome = stopped_outcome(ctx)
                        self._count_repairs(ctx, self.last_outcome)
                        self._note_passed(self.last_outcome)
                    if isinstance(exc, NodeCancelledError):
                        raise asyncio.CancelledError from exc
                    if stopped or getattr(exc, "stops_run", False):
                        raise
                    # Anything else is a fault in Contexer. A process that is being killed (not an Exception)
                    # and a snapshot store that cannot be written (the CLI explains that one) pass through.
                    if not isinstance(exc, Exception) or isinstance(exc, SnapshotError):
                        raise
                    ctx.close_app()
                    self._stop_agents()
                    crashed_outcome(ctx, exc)
        finally:
            ctx.close_app()
        if ctx.outcome is None:  # the graph ended without finalize; routing makes this unreachable
            raise RuntimeError("the run ended without an outcome")
        self._count_repairs(ctx, ctx.outcome)
        self._note_passed(ctx.outcome)
        self.last_outcome = ctx.outcome
        return ctx.outcome

    def _answer(self, ctx: RunContext, request: Any) -> dict[str, Any]:
        """Put a question to the person. With nobody there, the answer is the one that changes nothing."""
        request = request if isinstance(request, dict) else {}
        if request.get("kind") in ("approve", "reading") and ctx.pending_correction:
            correction, ctx.pending_correction = ctx.pending_correction, None
            if self.model is not None:
                return {"correction": correction}
        if self.ask is None:
            return {"approve": False} if request.get("kind") == "approve" else {"answer": ""}
        answer = self._ask_person(request)
        if request.get("kind") == "approve" and answer.get("approve") is True:
            # What the person said yes to, noted outside the project before the node writes the approval into it.
            # The node approves the file as it is now; nothing else runs in between.
            contract_id = str(request.get("contract_id") or "")
            store = ContractStore(self.project)
            try:
                shown = store.load(contract_id) if contract_id and store.exists(contract_id) else None
            except ContractError:
                shown = None  # the node finds the same problem and says it
            if shown is not None:
                self._keep_approval(ctx, shown.id, shown.content_hash())
                # Approved, and not built yet (#319).
                note_approval(self.project, shown, IntentStore(self.project).digest(shown.goal))
        return answer

    def _ask_person(self, request: dict[str, Any]) -> dict[str, Any]:
        assert self.ask is not None
        try:
            answer = self.ask(request)
        except BaseException as exc:
            # Whatever a person does to leave a prompt (Ctrl+C, closing the terminal) stops the run in order.
            try:
                exc.stops_run = True  # type: ignore[attr-defined]
            except AttributeError:
                pass
            raise
        return answer if isinstance(answer, dict) else {}

    # -- what a person approved, kept outside the project -------------------------------------------

    def _keep_approval(self, ctx: RunContext, contract_id: str, content_hash: str) -> None:
        try:
            keep_approval(self.project, ctx.run.run_id, contract_id, content_hash)
        except (OSError, ValueError) as exc:
            # The run goes on; a resume finds no such approval noted and refuses, which is the safe side.
            ctx.event("strategy", f"The approval could not be noted outside the project ({type(exc).__name__}), so this run cannot be resumed.")

    def _keep_start(self, ctx: RunContext) -> None:
        """Note what git ignores or does not have now, and what the first snapshot left out, before any agent is at work: a resume that ends in
        a pull request goes by the one, and every later process that puts files back by the other."""
        began = before_a_run(self.project) or ("", [], [])
        try:
            keep_start(self.project, ctx.run.run_id, *began, ctx.shadow.left_out, ctx.shadow.links)
        except (OSError, ValueError) as exc:
            ctx.event(
                "strategy",
                f"What git ignores could not be noted outside the project ({type(exc).__name__}): a resume and `contexer restore` go by what it ignores then.",
            )

    def _record(self, ctx: RunContext) -> RunRecord:
        try:
            record = read_record(self.project, ctx.run.run_id)
        except (RecordError, ValueError) as exc:
            raise ResumeError(
                f"Run '{ctx.run.run_id}' cannot be continued: what Contexer noted about it outside the project cannot "
                f"be read ({exc}). Start a new run."
            ) from exc
        if record is None:
            raise ResumeError(
                f"Run '{ctx.run.run_id}' has no record outside the project ({record_path(self.project, ctx.run.run_id)}). "
                "Contexer keeps one there for every run it starts, to check the approval and the files that define done "
                "against: a run started by an earlier version has none, and neither has one whose project folder moved "
                "or whose CONTEXER_HOME changed. Without it the run's own folder cannot be checked, so it is not "
                "continued. Start a new run."
            )
        return record

    def _approve_again(self, ctx: RunContext, contract: Contract) -> bool:
        """Show the approved checks and go on only on a yes: a resume that ends in a pull request asks again.

        True when that yes is the first a person gives: only `--yes` had approved these checks (#371).
        """
        by = contract.approval.by if contract.approval is not None else ""
        request = {
            "kind": "approve",
            "again": True,
            "approved_by": by,
            "contract_id": contract.id,
            "goal": contract.goal,
            "checks": flagged_lines(contract),
            "flagged": in_short(contract).model_dump(),
            "assumptions": [],
            "narrowed": [r.model_dump() for r in contract.narrowed],
            "unused_fields": contract.unused_lines(),
            "unchecked": contract.unchecked_lines(),
            "not_checked": contract.unobservable_lines(),
            "shows_little": contract.what_little_it_shows(),
            "no_app": "",
            "source": contract.source,
            "changed": False,
        }
        answer = self._ask_person(request) if self.ask is not None else {}
        if answer.get("approve") is not True:
            why = f" {answer['why']}" if answer.get("why") else ""
            raise ResumeError(
                f"The checks of contract '{contract.id}' were not approved again, so run '{ctx.run.run_id}' was not "
                f"continued and nothing was handed off.{why} To change what done means, resume with --correct \"...\": "
                "the new checks are asked for too."
            )
        assert ctx.guard is not None
        if ctx.guard.restore_if_changed():
            # The yes was to other checks than the ones this run was built against.
            raise ResumeError(
                f"What defines done was edited while the checks of contract '{contract.id}' were asked about again. A resume "
                f"goes on with the checks run '{ctx.run.run_id}' was built against, so the files were put back and it was not "
                "continued. To change what done means, resume with --correct \"...\"."
            )
        return approved_automatically(by) and not answer.get("by")

    def _approve_in_their_name(self, ctx: RunContext) -> dict[str, Any]:
        """Write the approval the person just gave into the contract; returns what the state has to know of it.

        The contract is a file that defines done. Its new digest goes into the record outside the project here and into
        the checkpoint with the step that follows. A resume that finds the record behind says that somebody changed the
        file, and one that finds only the checkpoint behind goes on (:meth:`_only_who_approved`).
        """
        assert ctx.guard is not None and ctx.contract is not None
        ctx.guard.restore_if_changed()  # what was shown is what is approved, whatever was written since
        ctx.contract = ctx.store.approve(ctx.contract.id)
        ctx.now_theirs = False
        ctx.event("approved", f"Approved {ctx.contract.id}")
        known = {"guard": ctx.recapture_guard()}
        ctx.mirror.update(known)
        return known

    # -- pieces ----------------------------------------------------------------------------------------

    def _context(self, run: RunDir) -> RunContext:
        ctx = RunContext(
            project=self.project,
            agent=self.agent,
            settings=self.settings,
            run=run,
            shadow=ShadowRepo(self.project, run.run_id),
            store=ContractStore(self.project),
            intents=IntentStore(self.project),
            runner=self.runner,
            on_event=self.on_event,
            escalation=self.escalation,
            on_detail=self.on_detail,
            repo=RepositoryInspector().inspect(self.project),
            url=self.url,
            model=self.model,
            models=self.models,
            budget=self.budget,
            can_ask=self.can_ask,
            corrections=self.corrections,
        )
        ctx.shadow.say = lambda line: ctx.event("strategy", line)
        ctx.guard = ContractGuard(self.project)
        # Every event of the run goes to trace.jsonl as the line `--json` prints, masked, then on to the view.
        trace = Trace(run.path, Masker(ctx.secrets()))
        watcher = self.on_detail

        def record(event: RunEvent) -> None:
            trace.write(event.as_json())
            if watcher is not None:
                watcher(event)

        ctx.on_detail = record
        return ctx

    def _stop_agents(self) -> None:
        self.agent.stop()
        if self.escalation is not None:
            self.escalation.stop()

    def _count_repairs(self, ctx: RunContext, outcome: RunOutcome) -> None:
        """Put each agent's repaired tool calls in ``run.json``, when there were any.

        They are counted from the trace, where every agent of the run writes its tool calls, so the
        number also holds for a run that was stopped and continued by another process.
        """
        counts = repaired_calls(ctx.run.trace_jsonl)
        path = ctx.run.path / "run.json"
        if not any(counts.get(row.agent) for row in outcome.agents) or not path.is_file():
            return
        for row in outcome.agents:
            row.repaired_calls = counts.get(row.agent, 0)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for row in saved.get("agents") or []:
                row["repaired_calls"] = counts.get(row.get("agent"), 0)
            write_whole(path, json.dumps(saved, indent=2, ensure_ascii=False))
        except (OSError, ValueError, AttributeError):
            pass  # run.json stays as the run wrote it; the trace still has the calls

    def _set_others(self, ctx: RunContext, contract_id: str, others: list[Contract] | None) -> None:
        """The approved contracts besides the run's own: the earlier ones, and the ones that never passed (#319).

        What becomes of the second kind is settled by the replay before the first turn (``facts.py: take_up``).
        """
        if self.settings.replay_others:
            approved = [c for c in (others or []) if c.id != contract_id and c.status == "approved"]
            ctx.unbuilt = never_passed(self.project, approved)
            ctx.others = [c for c in approved if c not in ctx.unbuilt]

    def _note_passed(self, outcome: RunOutcome) -> None:
        """A contract whose checks all pass on the files this run leaves is an earlier one from now on."""
        if outcome.final is not None and outcome.terminal != "tampered":
            unrecorded = note_passed(self.project, outcome.final.all_passed())
            if unrecorded:
                self.on_event("strategy", unrecorded)
                if self.on_detail is not None:
                    self.on_detail(RunEvent("strategy", unrecorded, {}, outcome.duration_seconds))
