"""The draft suite: can the checks drafted before a feature exists be used as they are? (#352)

Checks are drafted when the app does not have the feature yet. Seen live on two real apps, 1 of 28 drafted
checks would have passed a correct app; the others matched two elements, expected a change in every row, or
named a test id nobody had written. The other suites replay contracts that were written with the finished app
at hand, so none of them shows this.

A case (``bench/draft/<case>/``) is a fixture app, its goal as a person would write it, and overlays::

    case.json          {"app", "goal", "shape", "section"}: the fixture, the goal, what the case is like, and
                       optionally a text of the part of the page the goal is about
    before/            optional: laid on the fixture app, the app before the feature
    after/             laid on that, the correct app with the feature
    bugs/<id>/         laid on that, one seeded bug (with BUG.md)
    drafts/<name>.json a recorded reply of a drafting model, and how it must score; ``good`` is the reference

The draft is made on ``before`` by the code the user's command runs, never by a shortcut of this module:

* ``contract-draft``: ``cli/gate_cli.py: draft_on_the_app``, which ``contexer contract draft`` calls too.
* ``run``: ``graph/engine.py: GraphController.run_goal``, as ``contexer run`` drives it when its own agents
  have a model. The suite answers the approval question with no, so nothing is built. It keeps what was asked.

What comes out is replayed as it is on ``after`` and, when usable, on each bug. The scoring is in
``draft_score.py``. With no model the recorded replies are used: that tests the scoring and measures nobody.

What stands in the way of a score is an error and never a 0: an app that does not start, a model that never
answers, a case whose own reference draft does not pass on the correct app.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from contexer.agents.base import AgentTurn, CodingAgentAdapter
from contexer.appserver import AppStartError, open_app
from contexer.bench.draft_score import (
    IN_OUTLINE,
    NOT_IN_OUTLINE,
    BugRun,
    DraftBenchReport,
    DraftRun,
    not_usable,
    score_checks,
)
from contexer.bench.runner import FixtureApp, Variant, Workspace, _summarise
from contexer.contract import Contract, ContractStore
from contexer.contract.models import utc_now
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR, RunDir
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.llm.base import LLMProvider, LLMResponse
from contexer.verification.checks import CheckResult
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier
from contexer.workflow.criteria import GoalAnalyzer

CONTRACT_DRAFT, RUN = "contract-draft", "run"
DRAFTERS = (CONTRACT_DRAFT, RUN)
REFERENCE = "good"


# -- the cases ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordedDraft:
    """A drafting model's reply, kept in a file, and what the scoring must say of it."""

    name: str
    what: str
    reply: dict[str, Any]
    usable: bool
    checks: dict[str, str]  # criterion id -> its label
    caught: tuple[str, ...]


@dataclass(frozen=True)
class DraftCase:
    name: str
    app: FixtureApp
    goal: str
    shape: str
    section: str
    before: tuple[Path, ...]  # the overlays that make the app before the feature
    after: Path
    bugs: tuple[Variant, ...]
    drafts: tuple[RecordedDraft, ...] = field(repr=False, default=())

    @property
    def reference(self) -> RecordedDraft:
        return next(d for d in self.drafts if d.name == REFERENCE)


def load_cases(cases_root: Path, fixtures_root: Path, only: Sequence[str] | None = None) -> list[DraftCase]:
    """The cases of ``cases_root`` in name order. ValueError names a case that is not whole, or a name no case has."""
    folders = sorted(p.parent for p in cases_root.glob("*/case.json"))
    known = [folder.name for folder in folders]
    unknown = [name for name in only or () if name not in known]
    if unknown:
        raise ValueError(f"no draft case named '{unknown[0]}' in {cases_root}. The cases: {', '.join(known) or 'none'}")
    return [_load_case(folder, fixtures_root) for folder in folders if not only or folder.name in only]


def _load_case(folder: Path, fixtures_root: Path) -> DraftCase:
    try:
        told = json.loads((folder / "case.json").read_text(encoding="utf-8"))
        root = fixtures_root / told["app"]
        if not (root / "app").is_dir():
            raise ValueError(f"no fixture app '{told['app']}' in {fixtures_root}")
        if not (folder / "after").is_dir():
            raise ValueError("it has no after/ folder: the correct app with the feature")
        drafts = tuple(_load_draft(path) for path in sorted((folder / "drafts").glob("*.json")))
        if REFERENCE not in [draft.name for draft in drafts]:
            raise ValueError(f"it has no drafts/{REFERENCE}.json: the draft that shows the correct app can be proven")
        return DraftCase(
            name=folder.name,
            app=FixtureApp(name=root.name, root=root, contracts=[]),
            goal=told["goal"],
            shape=told["shape"],
            section=told.get("section", ""),
            before=(folder / "before",) if (folder / "before").is_dir() else (),
            after=folder / "after",
            bugs=tuple(Variant(app=root.name, kind="bug", name=p.name, overlay=p) for p in sorted((folder / "bugs").glob("*")) if p.is_dir()),
            drafts=drafts,
        )
    except KeyError as exc:
        raise ValueError(f"the draft case {folder.name} has no {exc}") from exc
    except (OSError, ValueError) as exc:
        raise ValueError(f"the draft case {folder.name} cannot be read: {exc}") from exc


def _load_draft(path: Path) -> RecordedDraft:
    data = json.loads(path.read_text(encoding="utf-8"))
    expect = data["expect"]
    return RecordedDraft(path.stem, data["what"], data["reply"], expect["usable"], dict(expect["checks"]), tuple(expect.get("caught", ())))


# -- the models a draft is asked of ------------------------------------------------------------------


class RecordedModel(LLMProvider):
    """Answers the first drafting call with a recorded reply and refuses any other.

    The command asks a second time when a draft can be improved. Nothing is recorded for that, and a call that
    fails keeps the first draft, as it does for a user: the draft that is scored is the one in the file.
    """

    def __init__(self, reply: dict[str, Any]) -> None:
        self._replies = [json.dumps(reply)]

    @property
    def name(self) -> str:
        return "recorded"

    @property
    def model(self) -> str:
        return "recorded-reply"

    async def generate(self, prompt: str | list[Any], system_instruction: str | None = None, **kwargs: Any) -> LLMResponse:
        if not self._replies:
            raise LookupError("no reply is recorded for a second call")
        return LLMResponse(text=self._replies.pop(), model=self.model)

    def validate_configuration(self) -> tuple[bool, str | None]:
        return True, None


class _Counted(LLMProvider):
    """Passes every call on, and counts the calls, the answers and the tokens the provider reports."""

    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.calls = self.answered = self.tokens_in = self.tokens_out = 0

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model(self) -> str:
        return self._inner.model

    async def generate(self, prompt: str | list[Any], system_instruction: str | None = None, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        response = await self._inner.generate(prompt, system_instruction, **kwargs)
        self.answered += 1
        usage = response.usage or {}
        self.tokens_in += int(usage.get("prompt_tokens") or 0)
        self.tokens_out += int(usage.get("completion_tokens") or 0)
        return response

    def validate_configuration(self) -> tuple[bool, str | None]:
        return self._inner.validate_configuration()


# -- drafting, by the way each command drafts -----------------------------------------------------------


class _NotScored(Exception):
    """Something other than the draft is why there is nothing to score."""


@dataclass
class _Drafted:
    """What a command ended with. No contract: it saved none, and ``why`` is what it told the person."""

    contract: Contract | None
    why: str = ""
    # The command's own replay of the draft on the app as it is, when it made one: criterion id -> result.
    tried: dict[str, CheckResult] = field(default_factory=dict)


async def _contract_draft(work: Path, case: DraftCase, model: LLMProvider, run: DraftRun) -> _Drafted:
    from contexer.cli.gate_cli import draft_on_the_app

    counted = _Counted(model)
    analyzer = GoalAnalyzer(llm_provider=counted)
    try:
        drafted = await draft_on_the_app(work, case.goal, analyzer, ContractStore(work).unique_id(case.goal))
    finally:
        run.calls, run.tokens_in, run.tokens_out = counted.calls, counted.tokens_in, counted.tokens_out
    if drafted.start_error:
        raise _NotScored(f"the app before the feature did not start: {drafted.start_error}")
    if drafted.contract.source == "rules" and not counted.answered:
        raise _NotScored(f"the model did not answer: {analyzer.last_error}")
    run.model, run.redraft = analyzer.drafted_by or counted.model, analyzer.redraft_line
    run.section = _said_section(case, drafted.grounding.ui_snapshot)
    return _Drafted(drafted.contract, tried=_check_results(drafted.preview))


class _NeverBuilds(CodingAgentAdapter):
    """The coding agent of a run whose checks are never approved. A turn asked of it is a fault, not a result."""

    name = "none"

    async def run_turn(self, workdir: Path, prompt: str, **_: Any) -> AgentTurn:  # type: ignore[override]
        raise RuntimeError("the draft suite approves no checks, so no coding turn should start")


async def _run_draft(work: Path, case: DraftCase, model: Any, run: DraftRun) -> _Drafted:
    from contexer.crew.transcript import AGENTS_DIR, read_transcript
    from contexer.graph import GraphController

    asked: list[Contract] = []

    def ask(request: dict[str, Any]) -> dict[str, Any]:
        if request.get("kind") == "approve":
            asked.append(ContractStore(work).load(str(request["contract_id"])))
        return {"approve": False, "answer": ""}

    outcome = await GraphController(work, _NeverBuilds(), model=model, ask=ask).run_goal(case.goal)
    for used in outcome.agents:
        run.calls += used.steps
        run.tokens_in += used.tokens_in
        run.tokens_out += used.tokens_out
        run.model = used.model or run.model
        if used.cost_usd is not None:
            run.cost_usd = (run.cost_usd or 0.0) + used.cost_usd
    path = work / CONTEXER_DIR / RUNS_DIR / outcome.run_id / AGENTS_DIR / "intent.jsonl"
    said = read_transcript(path) if path.is_file() else []
    # Its first input is what it drafted from; the later ones quote its own checks back to it.
    run.section = _said_section(case, next((str(line.get("input") or "") for line in said if line.get("event") == "start"), ""))
    if asked:
        return _Drafted(asked[-1])
    # The run ended before anybody was asked. The Intent agent's own record says whether its model ever answered.
    ends = [line.get("status") for line in said if line.get("event") == "end"]
    if not any(status not in ("model_error", "timeout") for status in ends):
        raise _NotScored(outcome.reason)
    return _Drafted(None, outcome.reason)


def _said_section(case: DraftCase, outline: str) -> str:
    if not case.section or not outline:
        return ""
    return IN_OUTLINE if case.section in outline else NOT_IN_OUTLINE


# -- replaying ---------------------------------------------------------------------------------------------


class Replayed(NamedTuple):
    """A contract replayed on one variant: each check's result, and the ids the gate would not pass."""

    results: dict[str, CheckResult]
    refuted: list[str]
    unverified: list[str]


def _check_results(result: RunResult | None) -> dict[str, CheckResult]:
    outcomes = result.contracts if result is not None else []
    return {
        r.criterion_id: r.check_result
        for outcome in outcomes
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.check_result is not None
    }


async def replay(work: Path, contract: Contract) -> Replayed:
    """``contract`` replayed on the app in ``work`` as the gate replays one, with no model."""
    run_dir = RunDir.create(work)
    session = VerificationSession(work, run_dir, verifier=Verifier(llm_provider=None, runner=CheckRunner()))
    with open_app(work, log_path=run_dir.server_log) as app:
        result = await session.verify(app, [contract.approved_by("bench")])
    if result.decision.outcome == "error":
        raise _NotScored(f"the checks could not be replayed: {'; '.join(result.decision.reasons)}")
    summary = _summarise(Variant(app="", kind="good", name=""), 0, result, 0.0)
    return Replayed(_check_results(result), summary.refuted, summary.unverified)


def _all_replayed(contract: Contract, results: dict[str, CheckResult]) -> bool:
    return all(c.id in results for c in contract.criteria if c.check is not None)


async def _replay_all(work: Path, contract: Contract) -> Replayed:
    done = await replay(work, contract)
    if not _all_replayed(contract, done.results):
        raise _NotScored("a check of the draft was not replayed")
    broken = next((r.failed_step for r in done.results.values() if (r.failed_step or "").startswith("browser launch")), None)
    if broken:
        raise _NotScored(broken)
    return done


# -- the suite ------------------------------------------------------------------------------------------------


async def run_draft_bench(
    cases: Iterable[DraftCase],
    *,
    drafter: str = CONTRACT_DRAFT,
    model: Any = None,
    repeats: int = 1,
    on_run: Callable[[DraftRun], None] | None = None,
) -> DraftBenchReport:
    """Draft every case on the app before its feature and score the drafts on the correct app after it.

    ``model`` is what the drafter asks: an ``LLMProvider`` for ``contract-draft``, a chat model for ``run``.
    None: the recorded drafts of every case, through ``contract-draft``.
    """
    started = time.monotonic()
    listed = list(cases)
    recorded = model is None
    if recorded and drafter != CONTRACT_DRAFT:
        raise ValueError(f"no drafts are recorded for {drafter}: it needs a model")
    report = DraftBenchReport(started_at=utc_now(), drafter=drafter, recorded=recorded, repeats=repeats, cases=[c.name for c in listed])

    def done(run: DraftRun) -> None:
        report.runs.append(run)
        if on_run is not None:
            on_run(run)

    for case in listed:
        with Workspace(case.app) as workspace:
            broken = "" if recorded else await _broken(case, workspace)
            for repeat in range(repeats):
                for draft in case.drafts if recorded else (None,):
                    run = DraftRun(case=case.name, draft=draft.name if draft is not None else "", repeat=repeat, seeded=len(case.bugs), error=broken)
                    if not broken:
                        await _one(case, draft, drafter, model, workspace, run)
                    done(run)
    report.duration_seconds = time.monotonic() - started
    return report


async def _broken(case: DraftCase, workspace: Workspace) -> str:
    """Why this case can score nobody: its reference draft does not pass on the correct app. '' when it does."""
    analysis = await GoalAnalyzer(llm_provider=RecordedModel(case.reference.reply)).analyze(case.goal)
    contract = Contract.from_analysis(analysis, "reference")
    try:
        before = await _replay_all(workspace.materialise(*case.before), contract)
        after = await _replay_all(workspace.materialise(*case.before, case.after), contract)
    except (AppStartError, _NotScored) as exc:
        return f"the case could not be run: {exc}"
    why = not_usable(contract, score_checks(contract, before.results, after.results))
    return f"the case is broken, its reference draft is not usable: {why}" if why else ""


async def _one(case: DraftCase, draft: RecordedDraft | None, drafter: str, model: Any, workspace: Workspace, run: DraftRun) -> None:
    """Make one draft, replay it, and write what came of it into ``run``."""
    began = time.monotonic()
    try:
        work = workspace.materialise(*case.before)
        if drafter == RUN:
            drafted = await _run_draft(work, case, model, run)
        else:
            drafted = await _contract_draft(work, case, model if draft is None else RecordedModel(draft.reply), run)
        await _score(case, drafted, workspace, run)
    except Exception as exc:  # noqa: BLE001 - nothing was measured: said, and never counted as a bad draft
        why = str(exc).strip() if isinstance(exc, (_NotScored, AppStartError)) else f"{type(exc).__name__}: {exc}"
        run.error, run.usable, run.checks, run.bugs = " ".join(why.split())[:500] or type(exc).__name__, False, [], []
    run.seconds = round(time.monotonic() - began, 1)
    if draft is not None and not run.error:
        run.mismatches = _mismatches(draft, run)


async def _score(case: DraftCase, drafted: _Drafted, workspace: Workspace, run: DraftRun) -> None:
    contract = drafted.contract
    if contract is None:
        run.why_not = f"the command ended with no checks: {drafted.why}"
        return
    run.source, run.contract = contract.source, contract.to_file_dict()
    # The command already tried the draft on the app as it is; it is tried again only when it did not.
    before = drafted.tried
    if not _all_replayed(contract, before):
        before = (await _replay_all(workspace.materialise(*case.before), contract)).results
    limited = next((r.limit_reason() for r in before.values() if r.limited), None)
    if limited is not None:  # it did not fail for want of the feature, so it may not count as if it had
        raise _NotScored(f"a check could not be tried on the app before the feature: {limited}")
    after = await _replay_all(workspace.materialise(*case.before, case.after), contract)
    run.checks = score_checks(contract, before, after.results)
    run.why_not = not_usable(contract, run.checks)
    run.usable = not run.why_not
    if not run.usable:
        return  # nobody could build against it, so what it would catch is not asked
    for bug in case.bugs:
        assert bug.overlay is not None
        seen = await _replay_all(workspace.materialise(*case.before, case.after, bug.overlay), contract)
        verdict = "caught" if seen.refuted else "flagged" if seen.unverified else "missed"
        run.bugs.append(BugRun(bug=bug.name, verdict=verdict, by=seen.refuted or seen.unverified))


def _mismatches(draft: RecordedDraft, run: DraftRun) -> list[str]:
    """Where the scoring differs from what the recorded draft's file says of it."""
    said: list[str] = []
    if run.usable != draft.usable:
        said.append(f"usable is {run.usable}, the file says {draft.usable}" + (f" ({run.why_not})" if run.why_not else ""))
    found = {c.id: (str(c.label), c.why) for c in run.checks if not c.added}
    for cid in sorted({*found, *draft.checks}):
        label, why = found.get(cid, ("not in the draft", ""))
        wanted = draft.checks.get(cid, "nothing of it")
        if label != wanted:
            said.append(f"{cid} is '{label}', the file says '{wanted}'" + (f" ({why})" if why else ""))
    caught = {bug.bug for bug in run.bugs if bug.verdict == "caught"}
    if caught != set(draft.caught):
        said.append(f"caught {', '.join(sorted(caught)) or 'no bug'}, the file says {', '.join(sorted(draft.caught)) or 'no bug'}")
    return said
