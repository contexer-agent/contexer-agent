"""The checks of an attempt replayed again: why, on which app, and what the later replay changes in the result.

The ``test`` node replays every check once; whatever is replayed after that is here. Three rules hold for all of it:

* A replay is only made on an app that runs the files it is judged on (``_app_answers``): on one whose restart
  failed it would turn every check into a failure.
* It writes its evidence in a folder of its own, so the screenshot of a verdict that stands stays what it was.
* What the browser saw last is what counts, except that no pass is made of data that was not put back.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import re
import subprocess
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

from contexer.appserver import AppStartError, RunningApp
from contexer.appserver.devserver import DevServerError
from contexer.checkpoint.outside import without_rows, written_by_the_app
from contexer.contract import Contract
from contexer.controller.models import Attempt
from contexer.controller.shared import sig_label, signatures
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import decide
from contexer.gate.models import ContractOutcome, FlakyPolicy, GateDecision, RunResult
from contexer.gate.session import VerificationSession, data_stays
from contexer.graph.context import RunContext
from contexer.graph.doubt import doubted_labels
from contexer.graph.facts import (
    BASELINE_DIR,
    _attempts,
    _contract,
    _contracts,
    _fails_as_found,
    _regressions,
    _stale,
    _unjudged,
    as_found_why,
    checked,
    no_baseline_why,
    retry_after,
)
from contexer.graph.state import LoopState
from contexer.observer.network import without_seconds
from contexer.verification.checks import (
    DEV_SERVER_TIMEOUT_SCALE,
    FOR_A_PERSON,
    LEFT_BY_OTHERS,
    PUT_IT_BACK,
    RATE_LIMIT_WAIT,
    Check,
)
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier, put_verdicts

# -- the app a replay is made on ----------------------------------------------------------------------------


# What a start of the app raises when it does not work; ValueError is Python's for a value of `.env` that no process can
# be given, and TimeoutExpired is a process of the app's that did not end when it was killed. Anything else is a fault in
# Contexer and ends the run as one (`endings.crashed_outcome`): told as the app's, it went to the coding agent to repair.
_NOT_STARTED = (AppStartError, DevServerError, OSError, ValueError, subprocess.TimeoutExpired)


def _app_answers(ctx: RunContext) -> bool:
    """Whether the app runs, on the files as they are: not when its last start failed (``RunningApp.files_changed``)."""
    return ctx.app is not None and not ctx.app.is_stale()


def _sign_in_scale(app: RunningApp) -> float:
    """What the first sign-in's waits are multiplied by: a dev server that just started compiles that page too."""
    return DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0


def _restart(ctx: RunContext, app: RunningApp, why: str) -> None:
    """Start again what Contexer started, for ``why``, with an install when one is due.

    A start that fails at once is tried once more with everything stopped (``restart`` stops all of it first): a
    port or a lock of the old process may not be free yet. One that took all its time is not: the second wait would
    be as long and end the same. Raises what the last one raises.
    """
    what = "the app" if app.services is None else "the app and its services"
    due = "Dependencies changed; restarting the dev server" if app.needs_install and app.server is not None else f"Restarting {what} {why}"
    ctx.event("app", due)
    try:
        app.restart()
    except Exception as exc:
        if not getattr(exc, "quick", False):
            raise
        ctx.event("app", f"The restart failed; stopping everything and trying once more ({str(exc).splitlines()[0] if str(exc) else type(exc).__name__})")
        app.restart()


# A line of a dev server's log that says a request failed on the server: a 5xx answer, an error it threw.
_SERVER_ERROR = re.compile(
    r"internal server error|fetch failed|unhandled|uncaught|econnrefused|econnreset|etimedout"
    r"|\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b[^\n]*\b5\d\d\b"
    r"|\b5\d\d\b[^\n]*\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b"
    r"|^\s*(?:\[?error\]?\b|\w*Error\b)",
    re.IGNORECASE | re.MULTILINE,
)


def _server_error(text: str) -> bool:
    """Whether a piece of a dev server's log says a request failed on the server."""
    return bool(_SERVER_ERROR.search(text))


def _log_size(log: Path) -> int:
    """Where the server log ends now: what is written after this is what the next checks made it say."""
    try:
        return log.stat().st_size
    except OSError:
        return 0


def _log_since(log: Path, since: int) -> str:
    """What the server log got after byte ``since``; '' when there is none, as for an app Contexer did not start."""
    try:
        with log.open("rb") as f:
            f.seek(since)
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


# -- what a result holds ------------------------------------------------------------------------------------


def _verdicts(result: RunResult) -> dict[str, CriterionResult]:
    """Every check a browser ran in ``result``, as ``contract/check``."""
    return {
        f"{outcome.contract.id}/{r.criterion_id}": r
        for outcome in result.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.proven
    }


def _decide_again(ctx: RunContext, state: LoopState, result: RunResult, n: int | None = None) -> None:
    """Decide ``result`` (attempt ``n``; the latest unless given) again from its verdicts, with what the baseline says.

    The checks that were failing before the first turn are left out; with no baseline, an earlier check that
    fails is left out as not judged (``facts.py: _unjudged``). So is one that fails on the code as it was found too
    (``_fails_as_found``). A restart since may have tried an install that failed.
    """
    result.install_problem = result.install_problem or (ctx.app.install_problem if ctx.app is not None else "")
    result.decision = _decided(ctx, state, result, n)


def _decided(ctx: RunContext, state: LoopState, result: RunResult, n: int | None, *, flaky: FlakyPolicy = "pass") -> GateDecision:
    """What the gate makes of the verdicts in ``result``, with what the baseline and the code as it was found say."""
    as_found = _fails_as_found(state, result)
    return result.told(
        decide(
            result.contracts,
            require_approval=result.require_approval,
            judged_policy=ctx.settings.judged_policy,
            stale=_stale(ctx, state),
            unjudged=_unjudged(ctx, state, n),
            unjudged_why=no_baseline_why(state),
            as_found=as_found,
            as_found_why=as_found_why(ctx, state) if as_found else "",
            stale_since=state.get("not_judged_since"),
            flaky=flaky,
        )
    )


def _put_rows(ctx: RunContext, state: LoopState, result: RunResult, rows: dict[str, CriterionResult], n: int | None = None) -> None:
    """Put the verdicts of ``rows`` (by ``contract/check``) into ``result``, and let the gate decide it again.

    What a check stored before it was replayed is stored still, so its new row says it too (``_others_stored``).
    """
    for outcome in result.contracts:
        held = outcome.verification.criteria_results if outcome.verification else []
        mine = {r.criterion_id: rows[label] for r in held if (label := f"{outcome.contract.id}/{r.criterion_id}") in rows}
        for r in held:
            if (now := mine.get(r.criterion_id)) is not None and now.check_result is not None and r.check_result is not None:
                now.check_result.wrote = now.check_result.wrote or r.check_result.wrote
        if mine and outcome.verification is not None:
            put_verdicts(outcome.verification, mine)
    _decide_again(ctx, state, result, n)
    result.decision.regressions = _regressions(state, result)


def _flaky(found: CriterionResult, first_failure: str, how: str = "") -> None:
    """Mark a check that passed as flaky: it failed before on the same files, ``first_failure`` says on what."""
    if found.check_result is None:
        return
    found.check_result.flaky, found.check_result.flaky_how = True, how
    found.check_result.first_failure = first_failure
    found.evidence = found.check_result.summary()


def _with_requests(row: CriterionResult) -> str:
    """What ``row`` failed on, with the requests that were late or had no answer."""
    asked = [] if row.check_result is None else row.check_result.server_trouble[:3]
    return f"{row.evidence} ({', '.join(asked)})" if asked else row.evidence


async def _replay_only(ctx: RunContext, n: int, labels: set[str], *, twice: bool = False) -> dict[str, CriterionResult]:
    """Replay only the checks named in ``labels`` (``contract/check``), each once, on the app as it runs now.

    ``twice``: one that fails gets a second try, as it does in an attempt.
    Their verdicts, by label; none when the app does not run. The evidence goes to a new folder in attempt ``n``'s.
    """
    if ctx.app is None or not _app_answers(ctx):
        return {}
    picked: list[Contract] = []
    for contract in _contracts(ctx):
        criteria = [c for c in contract.criteria if f"{contract.id}/{c.id}" in labels]
        if criteria:
            picked.append(contract.model_copy(update={"criteria": criteria}))
    if not picked:
        return {}
    attempt = ctx.attempt_dir(n)
    name = f"replay-{1 + sum(1 for _ in attempt.path.glob('replay-*'))}"
    folder = RunDir(run_id=f"{attempt.run_id}/{name}", path=attempt.path / name)
    folder.path.mkdir(exist_ok=True)
    runner = copy.copy(ctx.runner) if ctx.runner is not None else CheckRunner()
    runner.replay_failed = twice
    session = VerificationSession(ctx.project, folder, verifier=Verifier(llm_provider=None, runner=runner), config=ctx.config())
    session.sign_in_scale = _sign_in_scale(ctx.app)
    replayed = await session.verify(ctx.app, picked, require_approval=False, judged_policy=ctx.settings.judged_policy)
    return {label: r for label, r in _verdicts(replayed).items() if label in labels}


# -- failing checks, before a coding turn is paid for ----------------------------------------------------------
#
# Seen on real apps: a check of an earlier contract failed on a 500 of the dev server, and passed after a coding turn
# that changed nothing (REL-20, 208 s). A check of the goal failed on a 500, the Diagnoser read the code and found
# nothing wrong, and was right (#250). A dev server stalled for 20.9 s and answered 503 while a check of the goal ran,
# and the coding agent added a retry of every request to a file the goal has nothing to do with (#353).
#
# So such a check is seen again first: once for an attempt, on an app that was started again when its server may be
# what is broken. What the check shows then takes the place of what it showed before.

# What one of them came to, in the words the run's log and the coding agent are told.
_SAME, _OTHER = "still fails", "fails, as shown above"
# It failed on a server error, which stays the result (`CheckResult.stands_over`), and was in doubt with no such error now (#392).
_DOUBTED = f"did not show that server error again{{}}, and fails in {FOR_A_PERSON}"
_OTHERWISE = "fails otherwise on the data the other checks left, as shown above"  # and the failure before it is quoted
_PASSED = "passed, alone and with every check again"
_MIXED = "passed alone and failed again with the other checks"
_ALONE = "passed when replayed alone"  # and not proven with the others: another check fails, or the app stopped it
_LEFT = LEFT_BY_OTHERS
_STOPPED = "could not be checked then, so the failure seen before stands"
_BROKE = "failed when every check was replayed"
_SLOW_THERE = "passed, failed on a server that stalled when every check was replayed, and passed when replayed once more"
_NOT_COUNTED = f" {PUT_IT_BACK}"


def _failing_now(ctx: RunContext, state: LoopState, result: RunResult) -> dict[str, CriterionResult]:
    """The checks that failed in ``result`` and count against the change, as ``contract/check``.

    One the app stopped (a 429, signed out) is neither passed nor failed: ``_replay_not_checked`` is for those.
    """
    aside = _stale(ctx, state) | set(result.decision.not_judged)
    return {label: r for label, r in _verdicts(result).items() if r.verdict != "verified" and not r.limited and label not in aside}


def _data_put_back(ctx: RunContext, label: str) -> bool:
    """Whether a check that is replayed again starts from its own data, and not from what the checks after it left.

    Seen in a review: a new list page answered 500 while nothing was stored, a later check added a row, and then the
    first one passed, alone and with the others. The crash was in the code. The rule is ``gate/session.py: data_stays``.
    """
    config = ctx.config()
    named = any(c.check is not None and c.check.data is not None for k in _contracts(ctx) for c in k.criteria if f"{k.id}/{c.id}" == label)
    return named or not data_stays(ctx.app, config.app.reset if config is not None else None)


def _later_failure(was: CriterionResult, now: CriterionResult) -> CriterionResult:
    """Which of two failures of one check stands, when ``now`` was seen later: ``now``, as the app has moved on since.

    ``was`` stands only when it got further (``CheckResult.stands_over``, without the count of expectations): a replay that
    ended at an earlier step, or on a failing server, says less than ``was``. The other one is quoted beside it: seen in
    a review, a list page answered 500 while nothing was stored and showed one row too many afterwards, the coding agent
    was told only of the row, and the run succeeded with the crash in the code. What was only a stall of the server is
    not quoted when it is replaced (``CheckResult.takes_over``).
    """
    before, after = was.check_result, now.check_result
    if before is None or after is None:
        return now
    if before.stands_over(after, met=False):
        before.beside(after)
        was.evidence = before.summary()
        return was
    after.takes_over(before)
    now.evidence = after.summary()
    return now


def _said(came: dict[str, str]) -> str:
    """What the replayed checks came to, the ones that came to the same said together."""
    alike: dict[str, list[str]] = {}
    for label, how in sorted(came.items()):
        alike.setdefault(how, []).append(label)
    return "; ".join(f"{', '.join(labels)} {how if len(labels) == 1 else how.replace('fails', 'fail')}" for how, labels in alike.items())


def _told(replay: Mapping[str, Any], without: Collection[str] = ()) -> str:
    """One replay of failing checks (``_replay_failing``) as the coding agent is told of it, or ''.

    ``without`` leaves out checks that turned out not to be the change's (``found_code.py``): told of one, the coding
    agent repairs it (#370).
    """
    if "text" in replay:
        return str(replay["text"])
    came = {label: how for label, how in replay["came"].items() if label not in without}
    if not came:
        return ""
    count = len(set(replay["failed"]) - set(without))
    what = f"{count} failing check{'' if count == 1 else 's'}" if count else "the checks"
    return f"Contexer {'restarted the app and replayed' if replay['restart'] else 'replayed'} {what} once: {_said(came)}."


def _say_beside(r: CriterionResult, other: str) -> None:
    """Say on a check that failed what another replay of it came to: ``passed when ...``."""
    if r.check_result is not None:
        if other == _LEFT:
            r.check_result.not_counted()
        else:
            r.check_result.quote(other)
        r.evidence = r.check_result.summary()


# As much of the server's log as an attempt's own result holds (appserver/devserver.py: DevServer.log_tail).
_REPLAY_LOG_LINES = 80


def _log_of_the_replay(ctx: RunContext, state: LoopState, result: RunResult, since: int, seen_then: Collection[str]) -> None:
    """Give ``result`` the server log from byte ``since`` on, when every failure left in it is one of ``seen_then``.

    The log goes to the coding agent beside the failures: lines of a server that is gone would explain what was replaced.
    A failure that is still quoted is not among ``seen_then``: the trace of its crash is only in the log there was.
    """
    failing = set(_failing_now(ctx, state, result))
    if failing and failing <= set(seen_then) and ctx.run.server_log.exists():
        result.server_log_tail = "\n".join(_log_since(ctx.run.server_log, since).splitlines()[-_REPLAY_LOG_LINES:])


def _failure_keys(result: RunResult) -> set[str]:
    """Every failure of ``result`` as a later attempt knows it again: its signature, and what the app's server did.

    The page says the same after a real 500 in one attempt and in the next while the server stalls. The seconds are
    left out: they are never the same twice. ``sig_label`` gives the check of a key as it does of a signature.
    """
    rows, keys = _verdicts(result), set()
    for sig in signatures(result):
        seen = rows[sig_label(sig)].check_result
        keys.add(" ".join([sig, *sorted({without_seconds(line) for line in seen.server_trouble})]) if seen else sig)
    return keys


def _replays_so_far(state: LoopState, result: RunResult) -> dict[str, Any]:
    """The state's ``replayed`` for this attempt: what was replayed in it, and which failures a replay showed already."""
    held = state.get("replayed") or {}
    mine = held.get("n") == state["n"]
    again = sorted(_failure_keys(result) & set(held.get("again", [])))
    told = held.get("told", []) if mine else []
    return {"n": state["n"], "said": held["said"] if mine else "", "told": told, "checks": held["checks"] if mine else [], "again": again, "left": held.get("left", [])}


def _left_as_corrected(state: LoopState, before: Contract, after: Contract) -> dict[str, Any]:
    """``replayed`` once a person corrected the checks: what is said of one that changed or went was seen of the old one."""
    held = state.get("replayed") or {}
    gone = {f"{before.id}/{c.id}" for c in before.criteria if c not in after.criteria}
    return {"replayed": {**held, "left": [label for label in held["left"] if label not in gone]}} if held.get("left") else {}


_MAX_NAMED = 6


def _what_changed(before: Contract, after: Contract) -> str:
    """Which checks a correction changed, added, took out and left: a person who corrected several looks for the one that
    stayed as it was (#375). '' when only something beside the checks changed."""
    was, now = {c.id: c for c in before.criteria}, {c.id: c for c in after.criteria}
    changed = [i for i, criterion in now.items() if i in was and criterion != was[i]]
    parts = [
        f"{how} {len(ids)} {_named(ids)}"
        for how, ids in (("changed", changed), ("added", [i for i in now if i not in was]), ("took out", [i for i in was if i not in now]))
        if ids
    ]
    if not parts:
        return ""
    left = [i for i in now if i in was and i not in changed]
    stayed = f"{len(left)} {'is as it was' if len(left) == 1 else 'are as they were'} {_named(left)}" if left else "None is as it was"
    return f"{' and '.join([', '.join(parts[:-1]), *parts[-1:]] if parts[1:] else parts)}. {stayed}."


def _named(ids: list[str]) -> str:
    return f"({', '.join(ids[:_MAX_NAMED])}{f' and {len(ids) - _MAX_NAMED} more' if len(ids) > _MAX_NAMED else ''})"


def _to_replay(ctx: RunContext, state: LoopState, result: RunResult, so_far: dict[str, Any]) -> dict[str, CriterionResult]:
    """The failing checks a replay may still say something new about.

    Not one this attempt replayed already, and not one that fails as it did on the replay of an attempt before: an app
    that really answers 500 pays for one restart and one replay for the same failure, and not for one in every attempt.
    """
    known = {*so_far["checks"], *(sig_label(key) for key in so_far["again"])}
    return {label: r for label, r in _failing_now(ctx, state, result).items() if label not in known}


async def _replay_before_repair(ctx: RunContext, state: LoopState, result: RunResult, log_from: int) -> dict[str, Any]:
    """In the ``test`` node: replay the earlier checks that failed, and the goal's that failed while the app's server did.

    A repair is for the goal's checks, so one of them that failed with every request answered is not replayed. The app
    is restarted first when its server answered 5xx, did not answer or was gone, though it may be new for this
    attempt: the process may be what is broken. So it is when an earlier check failed and the server's log shows an
    error since the checks began (byte ``log_from``). A server that did answer, only too late, is not restarted: a new
    process is cold, and as late. Answers the state's ``replayed``.
    """
    so_far = _replays_so_far(state, result)
    own = f"{ctx.contract.id}/" if ctx.contract is not None else ""
    failing = _to_replay(ctx, state, result, so_far)
    trouble = {label: r.check_result for label, r in failing.items() if r.check_result is not None and r.check_result.server_trouble}
    earlier = [label for label in failing if not (own and label.startswith(own))]
    failed = {label: r for label, r in failing.items() if label in trouble or label in earlier}
    broken = any(seen.server_failed() for seen in trouble.values()) or (bool(earlier) and _server_error(_log_since(ctx.run.server_log, log_from)))
    first = next((seen.server_trouble[0] for seen in trouble.values()), "")
    why = f"The app's server failed or stalled ({first})" if first else "A check that passed before this change fails"
    return await _replay_failing(ctx, state, result, failed, so_far, restart=broken, why=why)


async def _replay_without_a_cause(ctx: RunContext, state: LoopState, result: RunResult) -> dict[str, Any]:
    """In the ``diagnose`` node: replay what fails, because a reading of the code found no cause in it (#250).

    The reading only asks; what the checks do decides. The app is restarted first when it is older than the attempt
    or does not run. One that was started for it and answered every request would show the same again (#353). The
    result is kept with what the replay saw. Answers the state's ``replayed``.
    """
    so_far = _replays_so_far(state, result)
    failed = _to_replay(ctx, state, result, so_far)
    restart = not ctx.app_is_new or not _app_answers(ctx)
    so_far = await _replay_failing(ctx, state, result, failed, so_far, restart=restart, why="The Diagnoser found no cause in the code")
    ctx.save_result(state["n"], result)
    return so_far


async def _replay_failing(
    ctx: RunContext, state: LoopState, result: RunResult, failed: dict[str, CriterionResult], so_far: dict[str, Any], *, restart: bool, why: str
) -> dict[str, Any]:
    """Replay the checks of ``failed`` alone, each once, and put what the browser saw last into ``result``.

    A check that fails again is judged on that replay, and one the app stopped on what was seen before. A pass alone
    proves nothing by itself: it leaves out what this change may break the check with. So every check is then replayed
    in order, and only one that passes there too counts as passed, and is named flaky. For a check of the goal that is
    done only when nothing else is left to repair: a coding turn is due then, and it stays failed and says that it
    passed alone. No turn is due for a check a rule doubts (``doubt.py``), so that one does not keep it from being proven.
    An earlier check that fails is held against the attempt, which may be undone for it. One that had passed and now fails while
    all that went wrong is a server that stalled (``CheckResult.only_stalled``) is replayed once more alone, and judged on that:
    seen live, the server was slow again in this very replay, and a coding turn rewrote what was right (#423). Not where a check after
    it stored something that nobody puts back: the page may have been wrong too, and on other data it is another page. One that passed on data nobody
    put back (``_data_put_back``) stays failed too when another check stored something since: it may fail only on the data it
    first ran on. With nothing stored by another, that data is what it passed on.

    Answers ``so_far`` with these replays in it. A restart that fails replays nothing, and the failures stand.
    """
    n, app = state["n"], ctx.app
    if not failed or app is None:
        return so_far
    restart = restart and app.restartable
    if restart:
        try:
            _restart(ctx, app, "before the failing checks are replayed")
        except _NOT_STARTED as exc:  # DevServerError carries the server's log
            ctx.app_is_new = False
            ctx.event("app", f"The app did not restart, so nothing was replayed on it: {exc}")
            return so_far
        ctx.app_is_new = True
    since = _log_size(ctx.run.server_log)
    after = " after a restart of the app" if restart else ""
    count = f"{len(failed)} failing check{'' if len(failed) == 1 else 's'}"
    ctx.event("phase-quiet", f"{why}: replaying {count} alone{after}", actor="chromium")

    cured = _DOUBTED.format(" after the restart" if restart else "")
    came: dict[str, str] = {}
    on_left: set[str] = set()  # they fail otherwise now, on data another check may have changed
    rows: dict[str, CriterionResult] = {}
    again = await _replay_only(ctx, n, set(failed))
    more = bool(so_far["checks"])
    changed = {label for label in again if not _data_put_back(ctx, label) and _others_stored(ctx, state, result, label, again, more=more)}
    for label, was in failed.items():
        now = again.get(label)
        if now is None or now.limited:
            came[label] = _STOPPED
        elif now.verdict == "verified":
            came[label] = _LEFT if label in changed else _ALONE
        else:
            same = was.check_result is not None and now.check_result is not None and was.check_result.failed_on() == now.check_result.failed_on()
            rows[label] = stands = _later_failure(was, now)
            quoted = now.check_result is not None and bool(now.check_result.other_replay)
            rests = stands is now and label in changed
            came[label] = _SAME if same else _OTHERWISE if rests and quoted else _OTHER
            if stands is was and was.check_result is not None and now.check_result is not None and now.check_result.in_doubt():
                if was.check_result.server_broke() and not now.check_result.broke():
                    came[label] = cured
            # Quoted or not: a stall is not told to the agent, and the person still hears what a later pass may rest on.
            # One that fails the same way quotes what went away: the page says the same, and its 500 is gone.
            if rests and (quoted or not same):
                on_left.add(label)
    alone = {label for label, how in came.items() if how == _ALONE}
    if alone:
        _put_rows(ctx, state, result, rows)  # what still fails is doubted, or not, for what it shows now
    to_repair = set(_failing_now(ctx, state, result)) - alone - doubted_labels(result).keys()
    if any(not label.startswith(f"{_contract(ctx).id}/") for label in alone) or (alone and not to_repair):
        # Every check, in order, as the attempt ran them (the ones carried from the baseline left out): what proves it.
        every = {f"{c.id}/{k.id}" for c in _contracts(ctx) for k in c.criteria} - _stale(ctx, state)
        passed_before = {label for label, r in _verdicts(result).items() if r.verdict == "verified"}
        with_all = await _replay_only(ctx, n, every)
        slow = {label for label in passed_before & with_all.keys() if (seen := with_all[label].check_result) and not seen.passed and not seen.limited and seen.only_stalled()}
        stays = {label for label in slow if not _data_put_back(ctx, label)}
        slow -= {label for label in stays if _stored(with_all, label, after=True)}
        replayed = await _replay_only(ctx, n, slow) if slow else {}
        once_more = {label: row for label, row in replayed.items() if label not in stays or not _stored(replayed, label, after=False)}
        for label, now in with_all.items():
            if label in alone and now.verdict == "verified":
                was = failed[label]
                twice = was.check_result is not None and was.check_result.failed_twice
                how = f"failed {'twice' if twice else 'once'}, then passed {'after a restart of the app' if restart else 'when replayed again'}"
                _flaky(now, was.evidence, how)
                came[label], rows[label] = _PASSED, now
            elif label in alone and not now.limited:
                came[label], rows[label] = _MIXED, _later_failure(failed[label], now)
            elif label in once_more and once_more[label].verdict == "verified":
                came[label], rows[label] = _SLOW_THERE, once_more[label]
                _flaky(rows[label], _with_requests(now), "passed, then failed once while the app's server stalled, then passed when replayed again")
            elif label in passed_before and now.verdict != "verified" and not now.limited:
                last = once_more.get(label, now)
                came[label], rows[label] = _BROKE, now if last.limited else last

    seen_then = {label for label, r in rows.items() if r is not failed.get(label) and not (r.check_result and r.check_result.other_replay)}
    for label, how in came.items():
        beside = {_LEFT: _LEFT, _ALONE: _ALONE, _MIXED: _ALONE, _BROKE: f"passed in attempt {n}, on the same files"}.get(how)
        if beside:
            _say_beside(rows.setdefault(label, failed[label]) if label in failed else rows[label], beside)
    _put_rows(ctx, state, result, rows)
    _log_of_the_replay(ctx, state, result, since, seen_then)

    passed = sorted(label for label, how in came.items() if how in (_PASSED, _SLOW_THERE))
    here = {_OTHER: "fails now for another reason", _OTHERWISE: "fails now for another reason, on the data the other checks left"}
    now_said = _said({label: here.get(how, how) for label, how in came.items()})
    ctx.event(
        "strategy",
        f"{why}, so {count} {'was' if len(failed) == 1 else 'were'} replayed alone{after}: {now_said}."
        + (f" No coding turn is spent on {', '.join(passed)}: flaky." if passed else "")
        + (_NOT_COUNTED if _LEFT in came.values() else ""),
    )
    # The coding agent is not shown a check a rule doubts, so nothing of it is "above".
    unseen = doubted_labels(result)
    to_agent = {label: _SAME if label in unseen and how in (_OTHER, _OTHERWISE) else how for label, how in came.items()}
    told = {"restart": restart, "failed": sorted(failed), "came": to_agent}
    # One that passed on the data that was left would only do so again: the same failure in the next attempt is known.
    known = {label for label, how in came.items() if how in (_SAME, _OTHER, cured, _OTHERWISE, _MIXED, _BROKE, _LEFT)}
    return {
        "n": n,
        "said": f"{so_far['said']} {_told(told)}".strip(),
        "told": [*so_far.get("told", []), told],
        "checks": sorted({*so_far["checks"], *came}),
        "again": sorted({*so_far["again"], *(key for key in _failure_keys(result) if sig_label(key) in known)}),
        "left": sorted({*so_far["left"], *on_left, *(label for label, how in came.items() if how == _LEFT)}),
    }


def _same_files(state: LoopState) -> list[tuple[int, list[str]]]:
    """The attempts whose files this one replayed again, the latest first, each with the local databases that changed since.

    Empty when this turn changed what runs, and nothing from before a turn that did. A turn began from the files of the
    attempt before it, or of the one they were put back to; with no file changed those are the files it replayed. A turn that
    changed only what no snapshot holds (a name in ``.env``, a package) changed what the app runs, and so did one that was undone
    since: only its files were put back. A local database is not a sign of that: the running app writes it by itself, also while the coding agent works.
    One that changed in an undone attempt is not named either: what it stored is what may hide the crash.
    """
    every = _attempts(state)
    attempts = checked(every)
    found: list[tuple[int, list[str]]] = []
    outside: set[str] = set()
    changed = state.get("changed")
    if isinstance(changed, list) and attempts:
        changed = without_rows(changed, attempts[-1].outside_changes)
    at = 0 if changed else len(attempts) - 1
    while at > 0:
        now, before = attempts[at], attempts[at - 1]
        n = before.reverted_to if before.reverted_to is not None else before.n
        since = [attempt for attempt in every if n < attempt.n <= now.n]
        outside |= {name for attempt in since for name in attempt.outside_changes if attempt.reverted_to is None or not written_by_the_app(name)}
        if without_rows(now.changed_files, now.outside_changes) or not all(map(written_by_the_app, outside)):
            break
        found.append((n, sorted(outside)))
        at = next((i for i, attempt in enumerate(attempts) if attempt.n == n), 0)
    return found


def _check_of(contracts: list[Contract], label: str) -> Check | None:
    """The check ``contract/check`` of ``contracts``, as it is written there."""
    return next((c.check for contract in contracts for c in contract.criteria if f"{contract.id}/{c.id}" == label), None)


def _last_ran(ctx: RunContext, state: LoopState, label: str) -> tuple[int, list[str]] | None:
    """The one of ``_same_files`` in which ``label`` last passed or failed on what the app showed; the latest when it did in none.

    An attempt in which the app answered it with 429 throughout says nothing of it, and hid a crash in the one before (#573).
    Where a person has corrected the check since, what the old one expected is nothing this one has to answer for, and None when
    that is all there is. That the app broke on the page (``CheckResult.broke``) is in the code still, whatever was expected.
    """
    same = _same_files(state)
    corrected = False
    for n, outside in same:
        earlier = ctx.result(n)
        was = _check_of([outcome.contract for outcome in earlier.contracts], label) if earlier is not None else None
        corrected = corrected or (was is not None and was != _check_of(_contracts(ctx), label))
        row = _verdicts(earlier).get(label) if earlier is not None else None
        if row is not None and row.verdict == "verified":
            return n, outside
        if _failed_there(row) and (not corrected or (row is not None and row.check_result is not None and row.check_result.broke())):
            return n, outside
    return same[0] if same and not corrected else None


def _stored(rows: Mapping[str, CriterionResult], label: str, *, after: bool) -> bool:
    """Whether another check of ``rows``, which are in the order they ran, stored something after ``label`` had its turn, or before.

    One that was replayed twice may have had its second replay after every other check (``CheckRunner._settle_held``). What
    ``label`` stored itself does not count, as in the runner (``CheckRunner._replay``).
    """
    had_its_turn = False
    for name, r in rows.items():
        seen = r.check_result
        if name == label:
            had_its_turn = True
        elif seen is not None and seen.wrote:
            twice = seen.flaky or seen.failed_twice or seen.passed_on_left_data
            if had_its_turn is after or (after and twice):
                return True
    return False


def _failed_there(row: CriterionResult | None) -> bool:
    """Whether the check of ``row`` ran in that attempt and failed on what the app showed: a target it did not find too, though its
    verdict is "unverified". One the app stopped (429, signed out), or that met no app, did not fail: its pass is the first."""
    seen = row.check_result if row is not None else None
    return seen is not None and not seen.passed and not seen.limited and not seen.met_no_app()


def _others_stored(
    ctx: RunContext,
    state: LoopState,
    result: RunResult,
    label: str,
    again: Mapping[str, CriterionResult] | None = None,
    *,
    more: bool = False,
    last: bool = False,
) -> bool:
    """Whether another check stored something between a failure of ``label`` and its pass, in ``result`` or in ``again``, the
    replays made after it (``more``: they are not the first of this attempt). ``last``: it passed after all the others had run.

    The failure is that of the last attempt in which the check ran, when no turn since changed a file (``_last_ran``); or,
    with ``again``, that of this attempt.
    """
    now, base = _verdicts(result), _last_ran(ctx, state, label)
    # A local database that changed since may be a fix: the check stays flaky, and the database is named (``_flaky_on_the_same_files``).
    earlier = ctx.result(base[0]) if base is not None and not base[1] else None
    then = _verdicts(earlier) if earlier is not None else {}
    if base is not None and _failed_there(then.get(label)):
        held = then[label].check_result
        if held is not None and held.passed_on_left_data:  # it passed there already, and that was not counted: the data is still there
            return True
        if _stored(then, label, after=True) or _stored(now, label, after=False):
            return True
        same = {n for n, _outside in _same_files(state)}
        for attempt in checked(_attempts(state)):
            ran = ctx.result(attempt.n) if base[0] < attempt.n < state["n"] else None
            if ran is None:
                continue
            # What it stored itself counts only where it ran on other files, in an attempt that was undone.
            itself = label if attempt.n in same else ""
            if _stored(_verdicts(ran), itself, after=False) or _stored(_verdicts(ran), itself, after=True):
                return True
        if last and _stored(now, label, after=True):
            return True
    if again is None:
        return False
    return _stored(now, label, after=True) or _stored(again, label, after=False) or (more and _stored(now, label, after=False))


def _with_what_was_left(ctx: RunContext, result: RunResult, replayed: dict[str, Any]) -> dict[str, Any]:
    """``replayed`` with the checks whose pass did not count, for the caveat of a later attempt; the new ones are said."""
    found = {label for label, r in _verdicts(result).items() if r.check_result is not None and r.check_result.passed_on_left_data}
    if new := sorted(found - set(replayed["left"])):
        ctx.event("strategy", f"{', '.join(new)} failed, and passed on a later replay, on data that other checks may have changed.{_NOT_COUNTED}")
    return {**replayed, "left": sorted({*replayed["left"], *found})} if found else replayed


def began_on_left_data(ctx: RunContext, attempts: list[Attempt], best: int | None) -> str:
    """For a run that passed after a repair: that its checks began from what the attempts before had stored, or '' (#366).

    A page that crashes while nothing is stored can pass after a change that has nothing to do with it. What a check stored
    itself counts here: it is only said, and no check fails of it.
    """
    config = ctx.config()
    if best is None or not data_stays(ctx.app, config.app.reset if config is not None else None):
        return ""
    before = [ran for attempt in attempts if attempt.n < best and (ran := ctx.result(attempt.n)) is not None]
    if not any(_stored(_verdicts(ran), "", after=False) for ran in before):
        return ""
    return (
        f"The project has no [app] reset, so the checks of attempt {best} began with whatever the checks of earlier attempts had stored: "
        "a page that fails only while nothing is stored would pass there. Set [app] reset in contexer.toml to be sure."
    )


def saved_so_far(ctx: RunContext, n: int) -> list[str]:
    """For a run that goes on in a new process: which checks may have saved something before it stopped, in attempt ``n`` or
    earlier (#537). The runner that knew it is gone, and what they saved may still be there. A result that cannot be read is
    left out."""
    for ran in range(n, 0, -1):
        with contextlib.suppress(OSError, ValueError):
            if (result := ctx.result(ran)) is not None and result.may_have_saved:
                return result.may_have_saved
    found = baseline_result(ctx)
    return found.may_have_saved if found is not None else []


def _that_count(ctx: RunContext, state: LoopState, result: RunResult, passed: Mapping[str, CriterionResult], *, last: bool = False) -> list[str]:
    """The checks of ``passed`` whose pass counts, each with its failure on these same files (``last``: ``_others_stored``).

    Where nothing puts the data back and another check has stored something since, the pass may be the work of that data.
    The check then stays failed in ``result`` as it was then (#366).
    """
    rows: dict[str, CriterionResult] = {}
    for label, then in passed.items():
        if not _others_stored(ctx, state, result, label, last=last) or _data_put_back(ctx, label):
            continue
        rows[label] = was = then.model_copy(deep=True)
        if was.check_result is not None:
            was.check_result.wrote = False  # what it stored then is no part of this attempt
        _say_beside(was, _LEFT)
    if rows:
        _put_rows(ctx, state, result, rows)
    return [label for label in passed if label not in rows]


def only_such_passes(state: LoopState, result: RunResult) -> str:
    """Why no turn is paid for after one that changed no file, when all that still fails did pass later, on data that others may
    have changed; '' in any other case (#366).

    A coding agent that was told of the failure and found nothing to change was asked twice more. For the person: a repair
    prompt never names contexer.toml, which is not the coding agent's to change.
    """
    failing, rows = sorted({sig_label(sig) for sig in signatures(result)}), _verdicts(result)
    held = [seen for label in failing if (seen := rows[label].check_result) is not None and seen.passed_on_left_data]
    if not failing or len(held) < len(failing) or not _same_files(state):
        return ""
    return f"{', '.join(failing)} failed first and passed later, on data that other checks may have changed, and the last turn changed no file. {PUT_IT_BACK}"


def _flaky_on_the_same_files(ctx: RunContext, state: LoopState, result: RunResult, later: Collection[str] | None = None) -> None:
    """A check that failed on these files in an earlier attempt and passes now, after a turn that changed no file, is flaky.

    A pass there says the check passes sometimes, not that anything was fixed (REL-20, ``_last_ran``). When a local database
    changed since, the check is flaky as well, and the person is told of the database, since a migration can be a real fix.

    Nor does it say even that when it rests on what other checks stored in between (``_that_count``), whether it passed at once
    or on a second try. ``later``: only these, which the app had stopped and which were replayed after the others.
    """
    now = _verdicts(result)
    failed_then: dict[str, CriterionResult] = {}
    since_when: dict[str, tuple[int, str]] = {}
    for label in sorted(label for label, r in now.items() if r.verdict == "verified" and (later is None or label in later)):
        ran = _last_ran(ctx, state, label)
        earlier = ctx.result(ran[0]) if ran is not None else None
        row = _verdicts(earlier).get(label) if earlier is not None else None
        if ran is not None and row is not None and row.verdict != "verified":
            failed_then[label], since_when[label] = row, (ran[0], ", ".join(ran[1]))
    passed = _that_count(ctx, state, result, failed_then, last=later is not None)
    flaky = [label for label in passed if (seen := now[label].check_result) is None or not seen.flaky]
    for label in flaky:
        base, names = since_when[label]
        since = f", with a local database that changed since ({names})" if names else ""
        _flaky(now[label], f"failed in attempt {base} on the same files{since}: {failed_then[label].evidence}")
    if flaky:
        # The same verdicts, decided again so that the attempt's decision names them as well (#216).
        _decide_again(ctx, state, result)
        result.decision.regressions = _regressions(state, result)
    for base, names in sorted({since_when[label] for label in flaky}):
        alike = [label for label in flaky if since_when[label] == (base, names)]
        one = len(alike) == 1
        ctx.event(
            "strategy",
            f"{len(alike)} check{'' if one else 's'} that failed in attempt {base} passed in attempt {state['n']}, whose turn "
            f"changed no file{f' but a local database ({names})' if names else ''}: {', '.join(alike)}. {'It is' if one else 'They are'} flaky, not fixed"
            + (", unless that was a migration the app needed." if names else "."),
        )


# -- what already failed before the first turn is replayed at the baseline and at the end (COST-10) ---------

# How the verdict of a check that was not replayed in an attempt begins: the baseline's verdict stands in for it.
_NOT_REPLAYED = "Not replayed in this attempt: it was already failing before the first turn."


def baseline_result(ctx: RunContext) -> RunResult | None:
    """The replay of this run before its first turn, from its file; None when there was none."""
    path = ctx.run.path / BASELINE_DIR / "run-result.json"
    try:
        return RunResult.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _carried_from_baseline(ctx: RunContext, stale: set[str]) -> dict[str, CriterionResult]:
    """The baseline's verdicts on the checks in ``stale``, said as not replayed, by ``contract/check``.

    Seen on a real app: two such checks were replayed twice each in every attempt, 178 of 290 s of check time,
    and could not change the verdict. Empty when there is no baseline file to take them from: then they are
    replayed as before.
    """
    baseline = baseline_result(ctx) if stale else None
    if baseline is None:
        return {}
    carried: dict[str, CriterionResult] = {}
    for label, r in _verdicts(baseline).items():
        if label in stale and r.verdict != "verified":
            copied = r.model_copy(deep=True)
            copied.evidence = f"{_NOT_REPLAYED} Then: {r.evidence}"
            if copied.check_result is not None:  # in this attempt it stored nothing, and did not pass on what was left
                copied.check_result.wrote = copied.check_result.passed_on_left_data = False
            carried[label] = copied
    return carried


def _without(contracts: list[Contract], labels: set[str]) -> list[Contract]:
    """``contracts`` without the checks named in ``labels``; a contract left with no criterion is left out."""
    kept: list[Contract] = []
    for contract in contracts:
        criteria = [c for c in contract.criteria if f"{contract.id}/{c.id}" not in labels]
        if len(criteria) == len(contract.criteria):
            kept.append(contract)
        elif criteria:
            kept.append(contract.model_copy(update={"criteria": criteria}))
    return kept


def _put_back(result: RunResult, contracts: list[Contract], carried: dict[str, CriterionResult]) -> None:
    """Put the verdicts that were not replayed back into ``result``, each contract whole and as it was approved."""
    if not carried:
        return
    by_id = {outcome.contract.id: outcome for outcome in result.contracts}
    outcomes: list[ContractOutcome] = []
    for contract in contracts:
        mine = {label.split("/", 1)[1]: r for label, r in carried.items() if label.startswith(f"{contract.id}/")}
        outcome = by_id.get(contract.id)
        if outcome is None:
            if not mine:
                continue  # not replayed for another reason; the result says what it says
            outcome = ContractOutcome(contract=contract, verification=VerificationResult(passed=False))
        outcome.contract = contract  # the copy that was replayed had fewer criteria, so another hash
        if mine and outcome.verification is not None:
            ran = {r.criterion_id: r for r in outcome.verification.criteria_results}
            order = [c.id for c in contract.criteria]
            rows = [ran.get(cid) or mine.get(cid) for cid in order]
            extra = [r for cid, r in ran.items() if cid not in order]
            outcome.verification.criteria_results = [r for r in rows if r is not None] + extra
            outcome.verification.passed = False
        outcomes.append(outcome)
    result.contracts = outcomes


# -- the checks the app stopped, and the ones that failed before the first turn ----------------------------------


async def _replay_not_checked(ctx: RunContext, state: LoopState, result: RunResult) -> str:
    """Replay the checks of this attempt the app stopped once more, alone; what came of it as a sentence, '' when nothing ran.

    Seen on a real app (#292): the repair fixed the failing check, another check was rate limited in its
    replay, and the run ended needs human though a minute later the app would have answered. The files
    are this attempt's, which was just replayed on them. The app's rate limit is waited for first: what
    it asked for (``Retry-After``) when that is within ``[checks] rate_limit_wait``, the whole of it or none
    (#293: a shorter wait only meets the limit again); no wait when it named none.

    The verdicts go into ``result``, which the gate decides again: a check that passes now was run and is
    proven, one the app stopped again stays "could not be checked", and one that fails now is a failure
    like any other. Only a failure of the same check on the same files is taken from an earlier attempt.
    """
    n = state["n"]
    labels = [label for label, _r in result.not_checked()]
    if not labels or not _app_answers(ctx):
        return ""  # on an app that does not run they would all fail
    one = len(labels) == 1
    config = ctx.config()
    limit = config.checks.rate_limit_wait if config is not None else RATE_LIMIT_WAIT
    asked = retry_after(result)
    wait = asked if 0 < asked <= limit else 0.0
    after = f" after a wait of {wait:g} s" if wait > 0 else ""
    ctx.event("phase-quiet", f"Replaying the {'check' if one else f'{len(labels)} checks'} that could not be checked once more{after}", actor="chromium")
    if wait > 0:
        await asyncio.sleep(wait)
        ctx.runner.limits.waited += wait  # time of the run spent on the app's rate limit (#302)
    again = await _replay_only(ctx, n, set(labels))
    if not again:
        return ""
    _put_rows(ctx, state, result, again)
    # The attempt before may have failed one that passes now: a 429 in between does not make that pass its first (#366).
    _flaky_on_the_same_files(ctx, state, result, again)
    ctx.save_result(n, result)
    now = {label: r for label, r in _verdicts(result).items() if label in again}
    passing = [label for label in labels if label in now and now[label].verdict == "verified"]
    stopped = [label for label in labels if label in now and now[label].limited]
    on_left = [label for label in labels if label in now and (seen := now[label].check_result) is not None and seen.passed_on_left_data]
    failing = [label for label in labels if label in now and label not in {*passing, *stopped, *on_left}]
    parts = [
        f"now passing: {', '.join(passing)}" if passing else "",
        f"passing, but not counted, since other checks saved something after it had failed: {', '.join(on_left)}" if on_left else "",
        f"could not be checked again: {', '.join(stopped)}" if stopped else "",
        f"failing: {', '.join(failing)}" if failing else "",
    ]
    said = f"replayed once more{after}, alone, on attempt {n}; " + "; ".join(part for part in parts if part) + "."
    ctx.event("strategy", f"The check{'' if one else 's'} that could not be checked {'was' if one else 'were'} {said}")
    return f"{'It was' if one else 'They were'} {said}"


async def _replay_stale_once(ctx: RunContext, state: LoopState, n: int, start: Callable[[], str | None]) -> None:
    """Replay the checks attempt ``n`` did not replay because they failed before the first turn: once, with no second try.

    On the files that are handed over, so the hand-over can say whether the change happened to fix them. A
    check that passes now counts as proven; one that fails is left out as it was. The verdict cannot get
    worse: a failing check in the baseline's list does not count.
    """
    stale = _stale(ctx, state)
    result = ctx.result(n)
    if not stale or result is None or not result.contracts:
        return
    carried = sorted(label for label, r in _verdicts(result).items() if label in stale and r.evidence.startswith(_NOT_REPLAYED))
    # Files that were just put back to attempt n's start the app again here (``start``), or nothing is replayed: a pass
    # on the last attempt's code would be said of files that do not have it.
    if not carried or start() is not None:
        return
    again = await _replay_only(ctx, n, set(carried))
    if not again:
        return
    regressions = result.decision.regressions
    _put_rows(ctx, state, result, again, n)
    result.decision.regressions = regressions
    ctx.save_result(n, result)
    fixed = [label for label in carried if label in again and again[label].verdict == "verified"]
    failing = [label for label in carried if label not in fixed]
    said = [f"now passing: {', '.join(fixed)}" if fixed else "", f"still failing: {', '.join(failing)}" if failing else ""]
    ctx.event(
        "strategy",
        f"The earlier check{'' if len(carried) == 1 else 's'} that failed before this change "
        f"{'was' if len(carried) == 1 else 'were'} replayed once on the attempt that is kept; "
        + "; ".join(part for part in said if part)
        + ".",
    )
