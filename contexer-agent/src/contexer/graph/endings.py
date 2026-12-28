"""How a run ends when it does not reach its own end: stopped by a person, or an error in Contexer itself.

Either way it still ends as a run: the unfinished work is kept as a snapshot, a state that was proven
or found is put back, and ``run.json`` and the report are written. ``finalize`` in ``nodes.py`` writes the
ending a run reaches on its own; the outcome both start from is built here.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable
from typing import Any

from contexer.controller.models import Attempt, RunOutcome
from contexer.controller.shared import write_run_evidence
from contexer.crew.reviewer import CommandRun, ReviewNote
from contexer.crew.transcript import Masker
from contexer.crew.triage import TriageDecision
from contexer.evidence.rundir import write_whole
from contexer.evidence.test_report import AgentUsage
from contexer.graph.context import ASKING_FILE, STOPPED_FILE, RunContext
from contexer.graph.facts import _attempts, _crew_cost, left_by_a_stop, left_unjudged
from contexer.graph.kept_secrets import named, put_back_at_the_end
from contexer.graph.replays import data_left
from contexer.graph.restyle import left_by_a_cut_short_run
from contexer.graph.state import LoopState
from contexer.llm.chat import clean_error


def _outcome(ctx: RunContext, state: LoopState, attempts: list[Attempt]) -> RunOutcome:
    # The switch is on record once an attempt was built with the second model, not when it was only decided.
    at = state.get("escalated_at")
    return RunOutcome(
        run_id=ctx.run.run_id,
        contract_id=state.get("contract_id") or "",
        agent=ctx.agent.describe(),
        agent_model=ctx.agent.model,
        escalate_model=ctx.escalation.model if ctx.escalation is not None else None,
        escalated_at=at if at is not None and any(a.n >= at for a in attempts) else None,
        terminal="failed_checks",
        attempts=attempts,
        cost_usd=state.get("cost_usd", 0.0),
        started_at=state.get("started_at", ""),
        run_dir=str(ctx.run.path),
        engine="graph",
        triage=[TriageDecision.model_validate(d) for d in state.get("decisions", [])],
        agents=[AgentUsage.model_validate(row) for row in state.get("agents", [])],
        intent_id=state.get("intent_id") or "",
        corrections=list(state.get("corrections", [])),
        review=[ReviewNote.model_validate(note) for note in state.get("review", [])],
        commands=[CommandRun.model_validate(ran) for ran in state.get("review_commands", [])],
        commands_before=[CommandRun.model_validate(ran) for ran in state.get("baseline_commands") or []],
        crew_cost_usd=_crew_cost(state),
        crew_cost_estimated=bool(ctx.budget is not None and ctx.budget.estimated),
        baseline=state.get("baseline"),
        phases=dict(state.get("phases") or {}),
        limit_waits=dict(state.get("limit_waits") or {}),
        check_pace=state.get("check_pace", 0.0),
        data_left=data_left(ctx, attempts),
    )


# The traceback of a run that ended on an error in Contexer itself, in its run folder.
CRASH_FILE = "crash.txt"


ISSUES_URL = "https://github.com/contexer-agent/contexer-agent/issues"


def stopped_outcome(ctx: RunContext) -> RunOutcome:
    """A run that was stopped: keep the unfinished work as a snapshot, put back a state that was proven or found."""
    return _cut_short(
        ctx,
        "cancelled",
        lambda put_back, kept: (
            f"Stopped before the run ended; left {put_back}.{kept} "
            f"`contexer run --resume {ctx.run.run_id}` continues it."
        ),
    )


def crashed_outcome(ctx: RunContext, exc: Exception) -> RunOutcome:
    """A run that ended on an error in Contexer itself. It still ends as a run: files put back, a report written."""
    mask = Masker(ctx.secrets()).text
    what = f"{type(exc).__name__}: {clean_error(exc, mask)}"
    trace = ctx.run.path / CRASH_FILE
    try:
        trace.write_text(mask("".join(traceback.format_exception(exc))), encoding="utf-8")
        where = f" The traceback is in {trace}."
    except OSError:
        where = ""
    report = f"{where} Please report it: {ISSUES_URL}."
    again = f"`contexer run --resume {ctx.run.run_id}` tries again from the last step that finished."
    try:
        return _cut_short(
            ctx,
            "internal_error",
            lambda put_back, kept: (
                f"Contexer itself failed ({what}). This is a fault in Contexer, not in the project. "
                f"Left {put_back}.{kept}{report} {again}"
            ),
        )
    except Exception as second:
        # Putting the files back failed too. Say so, and still leave a run.json.
        state: LoopState = ctx.mirror  # type: ignore[assignment]
        outcome = _outcome(ctx, state, _attempts(state))
        outcome.terminal = "internal_error"
        outcome.reason = (
            f"Contexer itself failed ({what}). This is a fault in Contexer, not in the project. The files could not "
            f"be put back ({type(second).__name__}: {clean_error(second, mask)}); they are as the run left them.{report}"
        )
        outcome.duration_seconds = ctx.elapsed()
        try:
            write_run_evidence(ctx.project, outcome, ctx.run)
        except Exception:
            pass
        ctx.outcome = outcome
        return outcome


def _cut_short(ctx: RunContext, terminal: Any, reason: Callable[[str, str], str]) -> RunOutcome:
    """End a run that did not reach its own end: unfinished work kept as a snapshot, a known state put back."""
    state: LoopState = ctx.mirror  # type: ignore[assignment]
    snapshots = state.get("snapshots", {})
    attempts = _attempts(state)
    # An attempt that was snapshotted but never scored is unfinished work, not a result.
    scored = [a for a in attempts if a.outcome != "error" or a.result_dir]
    best = state.get("best")
    unfinished = ctx.shadow.snapshot(f"{ctx.run.run_id}/stopped", "stopped before the run ended")
    target = left_by_a_stop(state)
    put_back = f"attempt {best}, the best one reached" if best is not None else "the project as it was"
    kept = ""
    # Where the unfinished work is, for a resume that needs it back (context.py: STOPPED_FILE).
    write_whole(ctx.run.path / STOPPED_FILE, unfinished)
    if ctx.shadow.changed_paths(target, unfinished):
        ctx.shadow.restore(target)
        kept = f" The unfinished work is kept: `contexer restore {ctx.run.run_id} --stopped` brings it back."
    (ctx.run.path / ASKING_FILE).unlink(missing_ok=True)  # what the project holds now is what the outcome says it does
    # The files that hold secrets are in no snapshot; their own copy is from before the first turn (kept_secrets.py).
    said, remains = put_back_at_the_end(ctx, state.get("outside_changes", []), state.get("put_back", []))
    if remains and best is None:
        put_back += f", except {named(remains)}"
    kept += f" {said}" if said else ""
    look, not_known = left_by_a_cut_short_run(ctx, best)
    kept += not_known
    outcome = _outcome(ctx, state, scored)
    outcome.look = look
    outcome.terminal = terminal
    outcome.reason = reason(put_back, kept)
    outcome.best_attempt = best
    outcome.final = ctx.result(best)
    if outcome.final is not None:
        outcome.stale, outcome.regressions = list(outcome.final.decision.stale), dict(outcome.final.decision.regressions)
        outcome.not_judged = list(outcome.final.decision.not_judged)
    outcome.not_judged_since = left_unjudged(state, ctx.run.run_id, outcome.final)
    outcome.diff = ctx.shadow.diff(snapshots["0"], target)
    outcome.changed_files = ctx.shadow.changed_paths(snapshots["0"], target)
    outcome.created_files = ctx.shadow.created_paths(snapshots["0"], target)
    outcome.duration_seconds = ctx.elapsed()
    write_run_evidence(ctx.project, outcome, ctx.run)
    ctx.outcome = outcome
    return outcome
