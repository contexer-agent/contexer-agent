"""The code as it was found is asked while an attempt is judged: whether an earlier check fails only since the change (#370).

A check that passed before the first turn and fails now was called broken by the change, whatever had changed in between.
Contexer's own checks store rows, and ``[app] reset`` may not clear them. Seen on a live run: two checks of another page
failed on such rows, the attempt that proved the whole goal was undone for them, and the coding agent deleted every row of
two tables to make them pass.

So such a check is replayed once on the code as it was found, on the data as it is now. The rules:

* Once for a check in a run. It costs one start of the app and one replay of those checks alone, and a later attempt is
  compared with what was seen then (``facts.py: _fails_as_found``).
* Only a check that fails there in the same way (``facts.py: same_failure``), or a check of the sign-in page that the app
  sent away from it before it did anything there (``_sent_away``), is taken off the change's account. It is
  then not judged: named, never proven, and nobody is asked to repair it. One that passes there, that fails there for
  another reason, whose server failed there, or that could not be asked stays a regression. No answer is taken from an app
  that may not be that code: its install failed, a service outlived its command, or a program kept a database open.
* That it fails on both codes does not say why. Rows the checks stored do that, and so do a migration that forgets a
  page, a delete that no longer deletes, and a table a coding turn emptied. No number tells them apart: a form that stores
  two rows for one submit makes a count grow on both codes too. So the attempt is kept, and a person decides, always
  (``nodes.py: finalize``).
* The project holds the code as it was found only while it is asked. The attempt's files are a snapshot before that, and
  are put back whatever happens in between, Ctrl+C too. After a kill they are in the attempt's own snapshot, and a file in
  the run's folder says so (``context.py: ASKING_FILE``): ``runs show`` names the command that puts them back, a resume
  does it, and no other run starts while the files are as that kill left them (``resume_point.py: settle_left_asking``).
  What somebody saved in that time is kept first (``saved_meanwhile.py``).

``on_the_found_code`` is that last rule, for whatever is asked. A run that replaces how the pages look asks there what a page
had at a width nobody could know before (``restyle.py``).
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Awaitable, Callable, Collection
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

from contexer.appserver import RunningApp
from contexer.appserver.services import ServiceError
from contexer.checkpoint import SnapshotError
from contexer.checkpoint.outside import written_by_the_app
from contexer.controller.shared import DEPENDENCY_FILES
from contexer.evidence.rundir import write_whole
from contexer.gate.models import WHOSE_DATA, RunResult
from contexer.gate.session import VerificationSession
from contexer.graph.context import ASKING_FILE, RunContext
from contexer.graph.facts import (
    FAILS_OTHERWISE,
    FAILS_THERE,
    _contract,
    _regressions,
    failure_words,
    same_failure,
    what_it_saw,
)
from contexer.graph.kept_secrets import changed_since_the_start, named
from contexer.graph.replays import (
    _NOT_STARTED,
    _decide_again,
    _replay_only,
    _replays_so_far,
    _restart,
    _told,
    _verdicts,
)
from contexer.graph.saved_meanwhile import files_are_back, keep_saved, what_became
from contexer.graph.state import LoopState
from contexer.verification.checks import Check
from contexer.verification.models import CriterionResult

# What else can come of the question, for one check (``facts.py``: FAILS_THERE, FAILS_OTHERWISE).
_PASSES, _SERVER_FAILED, _NO_ANSWER = "passes", "its server failed", "no answer"
T = TypeVar("T")


async def ask_the_found_code(ctx: RunContext, state: LoopState, result: RunResult, start: Callable[[], str | None]) -> dict[str, Any]:
    """In the ``score`` node, before ``result`` is scored: settle whose failure an earlier check is. What the state gets.

    A check that fails on both codes is set aside in ``result``, which is decided again and saved. Empty: nothing was asked.
    ``start`` starts the app and answers why it did not: a run that was resumed in this node has none yet.
    """
    asked = state.get("asked_as_found") or {}
    failing = _to_ask(ctx, state, result, asked)
    if not failing:
        return {}
    n, count = state["n"], f"{len(failing)} earlier check{'' if len(failing) == 1 else 's'}"

    async def replay() -> dict[str, CriterionResult] | None:
        return await _replay_only(ctx, n, set(failing), twice=True) or None

    came_back, problem, went_back = await on_the_found_code(
        ctx,
        state,
        start,
        replay,
        same=failing,
        said=f"{count} that passed before this change {_verb(failing, 'fails', 'fail')}: replayed once",
        doing=f"Replaying {count}",
    )
    rows = came_back or {}
    problem = problem or ("" if rows else "nothing could be replayed on it")

    config = ctx.config()
    at = config.auth.url if config is not None and config.auth is not None else None
    checks = {f"{o.contract.id}/{c.id}": c.check for o in result.contracts for c in o.contract.criteria}
    sign_in = {label: sign_in_of(checks.get(label), at) for label in failing}
    came = {label: _answer(was, rows.get(label), sign_in[label]) for label, was in failing.items()}
    new = {label: _kept(n, how, failing[label], rows.get(label), sign_in[label]) for label, how in came.items()}
    updates: dict[str, Any] = {"asked_as_found": {**asked, **new}}
    _say(ctx, came, new, rows, problem or "the app stopped the replay", went_back)
    if FAILS_THERE in came.values():
        now: LoopState = {**state, **updates}  # type: ignore[typeddict-item]
        _decide_again(ctx, now, result)
        result.decision.regressions = _regressions(now, result)
        ctx.save_result(n, result)
    # What the coding agent is told of this attempt's replays: nothing of a check that is set aside, and of one the change
    # broke that the data is not why, when it is known. Seen live, it took the rows for the reason and deleted them.
    so_far, aside = _replays_so_far(state, result), set(result.decision.fails_as_found)
    told = list(so_far["told"])
    if (passes := sorted(label for label, how in came.items() if how == _PASSES)) and not went_back:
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


def _why_not(ctx: RunContext, state: LoopState) -> str:
    """Why the code as it was found cannot be asked, or ''.

    What no snapshot holds is not put back with it: with an ``.env`` or a package a turn changed it would not be that
    code. A database is what is asked about, so a change there is no reason (it is named: ``facts.py: as_found_why``). Nor is
    a secret file that a turn deleted and Contexer put back, and that is still as it was before the run.
    """
    if ctx.url:
        return "the app is at --url, and Contexer cannot put other code in it"
    as_before = set(state.get("put_back", [])) - set(changed_since_the_start(ctx))
    lost = [path for path in state.get("outside_changes", []) if not written_by_the_app(path) and path not in as_before]
    return f"{named(lost)} changed during a coding turn, and no snapshot holds what it was" if lost else ""


async def on_the_found_code(
    ctx: RunContext, state: LoopState, start: Callable[[], str | None], ask: Callable[[], Awaitable[T | None]], *, same: T | None, said: str, doing: str,
    start_again: bool = False,
) -> tuple[T | None, str, list[str]]:  # fmt: skip
    """What ``ask`` gets from the app on the code as it was found, with the files that are there now put back after it. The
    answer, why there is none, and the files that were written since the coding turn and went back with the code.

    ``same`` is the answer when no file changed: the attempt is that code. None where that is no answer, because what no
    snapshot holds may have changed. ``start`` starts the app where none runs, and says why it did not. ``said`` and ``doing``
    tell what is asked, for the person who watches.

    The app is stopped for each change of the files and not started again after the last: whatever needs it next starts it
    on the files there are then (``RunningApp.files_changed``). Packages are different: nothing would install those of the
    attempt again when the run ends here, so that is done at once. ``start_again`` is for a build folder in the same way: the
    start on the found code may have built it, and a person opens what is in it.
    """
    if why := _why_not(ctx, state):
        return None, why, []
    n, found, turned = state["n"], state["snapshots"]["0"], state["snapshots"].get(str(state["n"]))
    changed = ctx.shadow.changed_paths(found, ctx.shadow.snapshot())
    if not changed:
        return same, "" if same is not None else "no file that a snapshot holds was changed", []
    if ctx.app is None and (why := start()) is not None:
        return None, f"the app did not start: {why.splitlines()[0]}", []
    app = ctx.app
    assert app is not None
    if goes_on := _outlived(app):  # known since the restart for this attempt: nothing is changed to learn it again
        return None, goes_on, []
    due = app.needs_install or (app.server is not None and bool(DEPENDENCY_FILES & {Path(path).name for path in changed}))
    installed = app.install_problem
    answer: T | None = None
    ctx.event(
        "strategy",
        f"{said} on the code as it was found, then the files of attempt {n} are put back. If this run is killed meanwhile, "
        f"`contexer restore {ctx.run.run_id} --attempt {n}` puts them back.",
    )
    ctx.event("phase-quiet", f"{doing} on the code as it was found", actor="chromium")
    # On Windows a file that the app or a service holds open cannot be replaced, so both are stopped first. The snapshot is
    # taken after that: what they had still to write is in it. An app that does not end keeps the attempt's files.
    try:
        app.stop()
    except (OSError, subprocess.SubprocessError):  # a TimeoutExpired quotes the whole command
        return None, "the app did not end when it was stopped", []
    held = ctx.shadow.snapshot(f"{ctx.run.run_id}/asked", "before the code as it was found was asked")
    # Files the app wrote since the turn, its data among them, are in the snapshots and go back with the code.
    went_back = ctx.shadow.changed_paths(turned, held) if turned else []
    write_whole(ctx.run.path / ASKING_FILE, json.dumps({"attempt": n, "install": due}))
    problem = ""
    try:
        problem = _put_in(ctx, found)
        app.needs_install = due
        if not problem and (app.restartable or app.is_stale()):
            try:
                _restart(ctx, app, "on the code as it was found")
                problem = _not_that_code(app)
            except _NOT_STARTED as exc:  # DevServerError carries the server's log
                problem = f"the app did not start on it: {_first_line(exc)}"
        if not problem:
            answer = await ask()
    finally:
        app.needs_install = app.needs_install or due
        if due:
            app.install_problem = installed  # how the install of that code's packages went is not about the attempt's
        ctx.app_is_new = False
        _put_back(ctx, app, n, held)
    if due or (start_again and (app.restartable or app.is_stale())):
        try:
            _restart(ctx, app, f"on the files of attempt {n}")
            ctx.app_is_new = True
        except _NOT_STARTED as exc:  # the next start tries again and reports the failure
            ctx.event("app", f"The app did not restart on the files of attempt {n}: {exc}")
    if answer is not None:
        await _reset_on_these_files(ctx, n)
    return answer, problem, went_back


def _put_in(ctx: RunContext, found: str) -> str:
    """Put the files of ``found`` into the project; why the project does not hold that code now, or ''."""
    try:
        left = ctx.shadow.restore(found)
    except SnapshotError as exc:
        return f"its files could not be put into the project: {_first_line(exc)}"
    return f"a program has {named(left)} open, so it did not go back with the code" if left else ""


def _not_that_code(app: RunningApp) -> str:
    """Why the app that was just started may not be the code as it was found, though its files are; '' when it is."""
    if app.install_problem:
        return "its install did not work, so it ran on packages that may not be its own"
    return _outlived(app)


def _outlived(app: RunningApp) -> str:
    """Which services go on when they are stopped, as a container does: nothing here puts other code in one. '' for none."""
    kept = app.kept_services
    return f"the service {named(kept)} goes on when its command is stopped, so it may run the changed code" if kept else ""


def _put_back(ctx: RunContext, app: RunningApp, n: int, held: str) -> None:
    """Put the files of ``held`` back, and take away the file that says they are not there.

    An app that does not end is no reason not to try. When the files cannot be put back the run ends on it, and that file
    stays: the project holds code nobody left there on purpose. It stays for a file too that a program opened in the
    meantime, and names it: the run goes on, and what is written from then on is no longer saved in that time.
    """
    try:
        app.stop()
    except (OSError, subprocess.SubprocessError):
        ctx.event("app", f"The app did not end when it was stopped. The files of attempt {n} are put back all the same.")
    finally:
        try:
            saved = keep_saved(ctx.shadow, ctx.run.run_id)
            left = ctx.shadow.restore(held)
        except SnapshotError as exc:
            raise SnapshotError(
                f"The project holds the code as it was found, and the files of attempt {n} could not be put back: {_first_line(exc)}. Close "
                f"what holds them open, then run `contexer restore {ctx.run.run_id} --attempt {n}`."
            ) from exc
        if left:
            ctx.event(
                "revert",
                f"The files of attempt {n} are back, except {named(left)}, which a program has open: it is as the code as it was found left it. "
                f"To put it back, close that program and run `contexer restore {ctx.run.run_id} --attempt {n}` when this run has ended.",
            )
        files_are_back(ctx.run.path, left)
        if saved and (became := what_became(ctx.shadow, ctx.run.run_id, saved, held, f"in attempt {n}")):
            ctx.event("revert", became)


def _first_line(exc: Exception) -> str:
    return str(exc).splitlines()[0].rstrip(".") if str(exc) else type(exc).__name__


async def _reset_on_these_files(ctx: RunContext, n: int) -> None:
    """Run ``[app] reset`` once more, with the attempt's files back in the project.

    A reset may build the tables and not only empty them. The code as it was found ran it last, so a person who opens the
    app next would have the old tables under the new code. One that asks the running app (``{url}``, ``{port}``) builds
    none, and that app does not run then. The services were stopped with it, and the reset may need one (a database), so
    they are started first; the next start of the app starts them again with it.
    """
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    if ctx.app is None or not session.reset or "{url}" in session.reset or "{port}" in session.reset:
        return
    if ctx.app.services is not None:
        try:
            ctx.app.services.ensure_running()
        except (ServiceError, *_NOT_STARTED) as exc:  # ServiceError names the service
            ctx.event(
                "app",
                f"The [app] reset was not run again on the files of attempt {n}, because what it may need did not start: {_first_line(exc)}. The "
                "code as it was found ran it last, so the data may have the shape that code gives it.",
            )
            return
    reset = session.reset_before_each(ctx.app)
    problem = await reset() if reset is not None else None
    if problem is not None:
        ctx.event("app", f"The [app] reset did not work once the files were put back: {problem}")


def _answer(was: CriterionResult, there: CriterionResult | None, sign_in: str | None = None) -> str:
    """What the failure ``was`` came to on the code as it was found.

    A server that failed there answered nothing: a row the change stored may be what the page of before cannot show, and
    a 500 is the same on both codes whatever is behind it.
    """
    if there is None or there.check_result is None or there.limited or there.check_result.second_replay_stopped:
        return _NO_ANSWER
    if there.verdict == "verified":
        return _PASSES
    if there.check_result.server_failed():
        return _SERVER_FAILED
    return FAILS_THERE if _sent_away(there, sign_in) or same_failure(failure_words(was), failure_words(there)) else FAILS_OTHERWISE


def sign_in_of(check: Check | None, sign_in: str | None) -> str | None:
    """The ``[auth]`` sign-in page for ``_sent_away``. None for a check that expects an address: where it is sent is what that is about."""
    return None if check is None or any(e.kind == "url" for e in check.expect) else sign_in


def _sent_away(there: CriterionResult, sign_in: str | None) -> str:
    """Where the app sent a check of the ``[auth]`` sign-in page (``sign_in``) before it did anything on the code as it was found, and
    what to do; '' otherwise (#613).

    It started signed in. The app does that to both codes, some milliseconds sooner or later, so the check fails in other words each
    time and tells nothing of the change. Only for that page: any visitor of "/" may be sent on, and a check can pass that way.
    """
    seen, at = there.check_result, (urlsplit(sign_in).path.rstrip("/") if sign_in is not None else "")
    if not at or seen is None or not seen.redirect_advice or not seen.redirect.startswith(f"from {at}") or seen.redirect.split()[1].rstrip("/") != at:
        return ""
    return f"the app sent the browser {seen.redirect}; {seen.redirect_advice}"


def _kept(n: int, how: str, was: CriterionResult, there: CriterionResult | None, sign_in: str | None = None) -> dict[str, Any]:
    """What the state keeps of one check that was asked about (``state.py: asked_as_found``)."""
    kept: dict[str, Any] = {"n": n, "came": how, "failure": failure_words(was)}
    if how in (FAILS_THERE, FAILS_OTHERWISE) and there is not None and there.check_result is not None:
        kept.update(there=failure_words(there), saw=what_it_saw(there))
        if away := _sent_away(there, sign_in):
            kept.update(away=away, saw=away)
    return kept


def _verb(labels: Collection[str], one: str, more: str) -> str:
    return one if len(labels) == 1 else more


def _say(
    ctx: RunContext, came: dict[str, str], kept: dict[str, dict[str, Any]], rows: dict[str, CriterionResult], problem: str, went_back: list[str]
) -> None:
    """Say what came of the question, and what the run makes of it: one line for the checks that came to the same."""
    alike: dict[str, list[str]] = {}
    for label, how in sorted(came.items()):
        alike.setdefault(how, []).append(label)
    data = "with the data as it is now"
    if went_back:
        data = f"with the data as it is now, except what is in {', '.join(went_back[:3])}{' and more' if len(went_back) > 3 else ''}, which went back with the code"
    for how, labels in alike.items():
        named, it, them = ", ".join(labels), _verb(labels, "it", "they"), _verb(labels, "it", "them")
        counts = f"so {it} {_verb(labels, 'counts', 'count')} as broken by the change"
        fails = _verb(labels, "fails", "fail")
        if how == FAILS_THERE and (away := {label: kept[label]["away"] for label in labels if kept[label].get("away")}):
            ctx.event(
                "strategy",
                f"{', '.join(away)} passed before this change and {_verb(away, 'fails', 'fail')} now, and on the code as it was found too: "
                f"{'; '.join(dict.fromkeys(away.values()))}. Not judged, and nobody is asked to repair {_verb(away, 'it', 'them')}: if the goal is proven, a person decides.",
            )
            if not (labels := [label for label in labels if label not in away]):
                continue
            named, it, them, fails = ", ".join(labels), _verb(labels, "it", "they"), _verb(labels, "it", "them"), _verb(labels, "fails", "fail")
        if how == FAILS_THERE:
            said = (
                f"{named} passed before this change and {fails} now, and {it} also {fails} on the code as it was found, {data}. {WHOSE_DATA} "
                f"Not judged, and nobody is asked to repair {them}. Nothing shows which it is: if the goal is proven, a person decides."
            )
        elif how == _PASSES:
            said = f"{named} {_verb(labels, 'passes', 'pass')} on the code as it was found, {data}: the change broke {them}."
        elif how == FAILS_OTHERWISE:
            saw = "; ".join(kept[label]["saw"] for label in labels)
            said = f"{named} {fails} for another reason on the code as it was found ({saw}), {counts}."
        elif how == _SERVER_FAILED:
            broke = "; ".join(dict.fromkeys(seen.server_trouble[0] for label in labels if (seen := rows[label].check_result) and seen.server_trouble))
            said = f"On the code as it was found the app's server failed under {named} ({broke}). That is no answer, {counts}."
        else:
            said = f"Whether {named} {fails} on the code as it was found too could not be asked ({problem}), {counts}."
        ctx.event("strategy", said)
