"""Whether the change broke an earlier check, or the data did: the code as it was found is asked, once (#370).

A check that passed before the first turn and fails now was called broken by the change, whatever had changed in between.
Contexer's own checks store rows, and ``[app] reset`` may not clear them. Seen on a live run: two checks of another page
failed on such rows, the attempt that proved the whole goal was undone for them, and the coding agent deleted every row of
two tables to make them pass.

So such a check is replayed once on the code as it was found, on the data as it is now. The rules:

* Only when the answer decides something: before a repair is asked for the check, or an attempt is undone for it. Once for
  a check in a run. It costs one start of the app and one replay of those checks alone.
* Only a check that fails there in the same way (``facts.py: same_failure``) is taken off the change's account. It is
  then not judged: named, never proven, and nobody is asked to repair it. One that passes there, that fails there for
  another reason or with other numbers, or that could not be asked stays a regression.
* The project holds the code as it was found only while it is asked. The attempt's files are a snapshot before that, and
  are put back whatever happens in between, Ctrl+C too. After a kill they are in the attempt's own snapshot: a resume
  starts from it, and ``contexer restore RUN --attempt N`` puts it back.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from contexer.checkpoint.outside import is_database
from contexer.controller.shared import DEPENDENCY_FILES, kept_over
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.graph.context import RunContext
from contexer.graph.facts import FAILS_THERE, _contract, _contracts, _regressions, failure_words, same_failure
from contexer.graph.replays import _decide_again, _replay_only, _replays_so_far, _restart, _told, _verdicts
from contexer.graph.state import CARRIED_SCORE, LoopState
from contexer.verification.models import CriterionResult

# What came of the question, for one check. The first (``facts.py: FAILS_THERE``) is the only one that sets a check aside.
_PASSES, _OTHERWISE, _NO_ANSWER = "passes", "fails for another reason", "no answer"
# As much of a failure as a line of the run's log quotes.
_EVIDENCE_CHARS = 200


async def ask_the_found_code(ctx: RunContext, state: LoopState, result: RunResult, start: Callable[[], str | None]) -> dict[str, Any]:
    """In the ``score`` node, before ``result`` is scored: settle whose failure an earlier check is. What the state gets.

    A check the data fails is set aside in ``result``, which is decided again and saved. Empty: nothing was asked.
    ``start`` starts the app and answers why it did not: a run that was resumed in this node has none yet.
    """
    asked = state.get("asked_as_found") or {}
    failing = _to_ask(ctx, state, result, asked)
    if not failing or not _decides(ctx, state, result, set(failing)):
        return {}
    n, problem = state["n"], _why_not(ctx, state)
    rows: dict[str, CriterionResult] = {}
    if not problem:
        found = state["snapshots"]["0"]
        held = ctx.shadow.snapshot(f"{ctx.run.run_id}/asked", "before the code as it was found was asked")
        changed = ctx.shadow.changed_paths(found, held)
        # With no file changed the attempt is that code, and what it showed is the answer.
        if not changed:
            rows = failing
        elif ctx.app is None and (why := start()) is not None:
            problem = f"the app did not start: {why.splitlines()[0]}"
        else:
            rows, problem = await _on_the_found_code(ctx, n, set(failing), found, held, changed)

    came = {label: _answer(was, rows.get(label)) for label, was in failing.items()}
    new = {label: {"n": n, "came": how, "failure": failure_words(failing[label]), "moves": _moves(failing[label])} for label, how in came.items()}
    updates: dict[str, Any] = {"asked_as_found": {**asked, **new}}
    _say(ctx, came, rows, problem or "the app stopped the replay")
    if FAILS_THERE in came.values():
        now: LoopState = {**state, **updates}  # type: ignore[typeddict-item]
        _decide_again(ctx, now, result)
        result.decision.regressions = _regressions(now, result)
        ctx.save_result(n, result)
    # What the coding agent is told of this attempt's replays: nothing of a check the data fails, and of one the change
    # broke that the data is not why. Seen live, it took the rows for the reason and deleted them.
    so_far, aside = _replays_so_far(state, result), set(result.decision.fails_as_found)
    told = list(so_far["told"])
    if passes := sorted(label for label, how in came.items() if how == _PASSES):
        text = f"{', '.join(passes)} {_verb(passes, 'passes', 'pass')} on the code as it was found, on the data as it is now, so the data is not why."
        told.append({"text": text})
    updates["replayed"] = {**so_far, "said": " ".join(line for replay in told if (line := _told(replay, aside))), "told": told}
    return updates


def _to_ask(ctx: RunContext, state: LoopState, result: RunResult, asked: Collection[str]) -> dict[str, CriterionResult]:
    """The earlier checks that passed before the first turn, failed in ``result`` and were not asked about in this run.

    Read from the verdicts and the state, not from the decision: a node that runs again after a kill asks again.
    """
    passed = set((state.get("baseline") or {}).get("passed", [])) - set(asked)
    own = f"{_contract(ctx).id}/"
    return {
        label: r
        for label, r in _verdicts(result).items()
        if label in passed and not label.startswith(own) and r.verdict != "verified" and not r.limited and r.check_result is not None
    }


def _decides(ctx: RunContext, state: LoopState, result: RunResult, labels: set[str]) -> bool:
    """Whether the run goes on in another way when the checks in ``labels`` are not the change's."""
    n = state["n"]
    without = result.model_copy()
    _decide_again(ctx, state, without, also=labels)
    if without.decision.outcome == "pass":
        return True
    if str(state.get("review_passed")) in state.get("snapshots", {}):
        return False  # the repair a review asked for, undone for what else fails
    if n <= ctx.settings.max_repair_rounds:
        return True  # a repair is asked for next, and it names every check that counts against the change
    before = state.get("before_score") or {}
    standing = before if before.get("n") == n else state
    best = standing.get("best")
    kept = ctx.result(best) if best is not None and best != n and standing.get("best_score", 0) > CARRIED_SCORE else None
    if kept is None:
        return False
    checks = {f"{c.id}/{k.id}" for c in _contracts(ctx) for k in c.criteria if k.check}
    stands, would = (kept_over(seen, kept, _contract(ctx).id, checks) in ("better", "later") for seen in (result, without))
    return stands != would


def _why_not(ctx: RunContext, state: LoopState) -> str:
    """Why the code as it was found cannot be asked, or ''.

    What no snapshot holds is not put back with it: with an ``.env`` or a package a turn changed it would not be that
    code. A database is what is asked about, so a change there is no reason (it is named: ``facts.py: as_found_why``).
    """
    if ctx.url:
        return "the app is at --url, and Contexer cannot put other code in it"
    lost = [path for path in state.get("outside_changes", []) if not is_database(path)]
    if lost:
        named = ", ".join(lost[:3]) + (f" and {len(lost) - 3} more" if len(lost) > 3 else "")
        return f"{named} changed during a coding turn, and no snapshot holds what it was"
    return ""


async def _on_the_found_code(
    ctx: RunContext, n: int, labels: set[str], found: str, held: str, changed: list[str]
) -> tuple[dict[str, CriterionResult], str]:
    """Replay ``labels`` on the files of ``found`` and put those of ``held`` back. The verdicts, and why there are none.

    The app is not started again afterwards: whatever needs it next starts it on the files there are then
    (``RunningApp.files_changed``), as after any other change of files. Packages are different: nothing would install
    those of the attempt again when the run ends here, so that is done at once.
    """
    app = ctx.app
    assert app is not None
    due = app.needs_install or (app.server is not None and bool(DEPENDENCY_FILES & {Path(path).name for path in changed}))
    rows: dict[str, CriterionResult] = {}
    problem = ""
    count = f"{len(labels)} earlier check{'' if len(labels) == 1 else 's'}"
    # Printed, so it is on the screen when the process is killed before the `finally` below: nothing else can say it then.
    ctx.event(
        "strategy",
        f"{count} that passed before this change {_verb(labels, 'fails', 'fail')}: replayed once on the code as it was found, then the files of attempt {n} "
        f"are put back. If this run is killed meanwhile, `contexer restore {ctx.run.run_id} --attempt {n}` puts them back.",
    )
    ctx.event("phase-quiet", f"Replaying {count} on the code as it was found", actor="chromium")
    try:
        ctx.shadow.restore(found)
        app.files_changed, app.needs_install = True, due
        if app.restartable:
            try:
                _restart(ctx, app, "on the code as it was found")
            except Exception as exc:  # DevServerError carries the server's log
                problem = f"the app did not start on it: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}"
        if not problem:
            rows = await _replay_only(ctx, n, labels, twice=True)
    finally:
        ctx.shadow.restore(held)
        app.files_changed, app.needs_install = True, app.needs_install or due
        ctx.app_is_new = False
    if due:
        try:
            _restart(ctx, app, f"on the files of attempt {n}")
            ctx.app_is_new = True
        except Exception as exc:  # the next start tries again and reports the failure
            ctx.event("app", f"The app did not restart on the files of attempt {n}: {exc}")
    if rows:
        await _reset_on_these_files(ctx)
    return rows, problem or ("" if rows else "nothing could be replayed on it")


async def _reset_on_these_files(ctx: RunContext) -> None:
    """Run ``[app] reset`` once more, with the attempt's files back in the project.

    A reset may build the tables and not only empty them. The code as it was found ran it last, so a person who opens the
    app next would have the old tables under the new code. One that asks the running app (``{url}``, ``{port}``) builds
    none, and that app may still be the other code's.
    """
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    if ctx.app is None or not session.reset or "{url}" in session.reset or "{port}" in session.reset:
        return
    reset = session.reset_before_each(ctx.app)
    problem = await reset() if reset is not None else None
    if problem is not None:
        ctx.event("app", f"The [app] reset did not work once the files were put back: {problem}")


def _answer(was: CriterionResult, there: CriterionResult | None) -> str:
    """What the failure ``was`` came to on the code as it was found."""
    if there is None or there.check_result is None or there.limited or there.check_result.second_replay_stopped:
        return _NO_ANSWER
    if there.verdict == "verified":
        return _PASSES
    return FAILS_THERE if same_failure(failure_words(was), failure_words(there), _moves(was)) else _OTHERWISE


def _moves(r: CriterionResult) -> bool:
    return r.check_result is not None and r.check_result.numbers_moved()


def _verb(labels: Collection[str], one: str, more: str) -> str:
    return one if len(labels) == 1 else more


def _say(ctx: RunContext, came: dict[str, str], rows: dict[str, CriterionResult], problem: str) -> None:
    """Say what came of the question, and what the run makes of it: one line for the checks that came to the same."""
    alike: dict[str, list[str]] = {}
    for label, how in sorted(came.items()):
        alike.setdefault(how, []).append(label)
    for how, labels in alike.items():
        named, it = ", ".join(labels), _verb(labels, "it", "they")
        if how == FAILS_THERE:
            said = (
                f"{named} passed before this change and {_verb(labels, 'fails', 'fail')} now, in the same way on the code as it was found, on the "
                f"data as it is now. The change is not why: {it} {_verb(labels, 'is', 'are')} not judged, and nobody is asked to repair {_verb(labels, 'it', 'them')}."
            )
        elif how == _PASSES:
            said = f"{named} {_verb(labels, 'passes', 'pass')} on the code as it was found, on the data as it is now: the change broke {_verb(labels, 'it', 'them')}."
        elif how == _OTHERWISE:
            saw = "; ".join(rows[label].evidence[:_EVIDENCE_CHARS] for label in labels)
            said = f"{named} {_verb(labels, 'fails', 'fail')} for another reason on the code as it was found ({saw}), so {it} still {_verb(labels, 'counts', 'count')} as broken by the change."
        else:
            said = f"Whether {named} {_verb(labels, 'fails', 'fail')} on the code as it was found too could not be asked ({problem}), so {it} {_verb(labels, 'counts', 'count')} as broken by the change."
        ctx.event("strategy", said)
