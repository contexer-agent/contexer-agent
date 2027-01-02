"""What a run's state and results say: read-only questions the nodes ask.

Nothing here starts anything, writes anything or asks a model. Each function takes the state (or a
result) and answers from it, so the nodes stay about what happens next and these stay easy to test.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from contexer.checkpoint.outside import without_rows, written_by_the_app
from contexer.config.project import AuthSettings
from contexer.contract import Contract
from contexer.controller.models import Attempt
from contexer.controller.prompts import port_held
from contexer.controller.shared import sig_label, signatures
from contexer.crew.checkfacts import check_facts, siblings, suspected
from contexer.crew.diagnoser import Failure, Tried
from contexer.crew.reviewer import CommandRun, command_caveats
from contexer.crew.session_cost import SessionCost
from contexer.evidence.test_report import AgentUsage
from contexer.gate.models import AsFound, RunResult
from contexer.graph.context import RunContext
from contexer.graph.state import LoopState
from contexer.intent.store import SavedCheck
from contexer.observer.network import without_seconds
from contexer.verification.checks import FOR_A_PERSON, PAUSE_ADVICE, SIGNED_OUT_ADVICE
from contexer.verification.models import AcceptanceCriterion, CriterionResult
from contexer.verification.near import NOT_VISIBLE
from contexer.verification.ownnames import without_tags


def _attempts(state: LoopState) -> list[Attempt]:
    return [Attempt.model_validate(a) for a in state.get("attempts", [])]


def _dump(attempts: list[Attempt]) -> list[dict[str, Any]]:
    return [a.model_dump(mode="json") for a in attempts]


def _contract(ctx: RunContext) -> Contract:
    if ctx.contract is None:
        raise RuntimeError("the run has no approved contract")  # routing makes this unreachable
    return ctx.contract


def _contracts(ctx: RunContext) -> list[Contract]:
    return [_contract(ctx), *ctx.others, *ctx.unbuilt]


def left_by_a_stop(state: Mapping[str, Any]) -> str:
    """The snapshot a stopped run leaves in the project: the best attempt reached, else the project as it was found."""
    snapshots = state.get("snapshots", {})
    best = state.get("best")
    return snapshots[str(best)] if best is not None and str(best) in snapshots else snapshots["0"]


# The node whose time is each phase of a run's work (#261). The rest of a run (waiting for a person, the app
# starting, Contexer's own agents) is what is left of its duration.
PHASES = {"baseline": "baseline", "coder_turn": "turns", "test": "replays", "review": "review"}


def with_phase(phases: Mapping[str, float], node: str, seconds: float) -> dict[str, float] | None:
    """``phases`` with ``seconds`` more in the phase ``node`` is, or None when the node is no phase of the work."""
    phase = PHASES.get(node)
    if phase is None:
        return None
    return {**phases, phase: round(phases.get(phase, 0.0) + seconds, 3)}


def with_wait(waits: Mapping[str, float], node: str, seconds: float) -> dict[str, float] | None:
    """``waits`` with ``seconds`` more waited for the app's rate limit in ``node``, or None when it waited nothing (#302).

    The baseline's waits are the baseline's. Every other node that replays checks (an attempt's replay, the
    replay before a run ends on checks the app stopped, the last replay of what failed before the run) adds
    to "replays", as its seconds do.
    """
    if seconds <= 0:
        return None
    phase = "baseline" if node == "baseline" else "replays"
    return {**waits, phase: round(waits.get(phase, 0.0) + seconds, 3)}


def session_cost(state: LoopState, now: float) -> SessionCost | None:
    """What continuing the coding agent's session would carry, for the rule in ``crew/session_cost.py``.

    ``now`` is the clock's time in seconds (``time.time``), as ``turn_ended`` in the state is. None when the
    run has no session, or its agent did not say its model calls apart: then nothing is decided on cost.
    The session began with the latest attempt that started a fresh one; its first model call is the fixed
    cost, and what the latest attempt's last call carried and wrote beyond that is the history.
    """
    attempts = _attempts(state)
    if not attempts or not state.get("session_id"):
        return None
    began = next((a for a in reversed(attempts) if a.fresh_session), attempts[0])
    first, last, used = began.agent.first_call, attempts[-1].agent.last_call, attempts[-1].agent.usage
    if first is None or last is None:
        return None
    fixed = first.input + first.cache_read + first.cache_write
    ended = state.get("turn_ended")
    return SessionCost(
        fixed=fixed,
        history=max(0, last.total - fixed),
        idle_seconds=None if ended is None else max(0.0, now - ended),
        # One call says nothing about a cache: its prompt was new. Two or more that read none: there is none.
        cached=used.cache_read > 0 if used is not None and (used.calls or 0) >= 2 else None,
    )


def escalation_due(state: LoopState, after: int) -> bool:
    """Whether the next coding turn goes to the second model: ``after`` repairs in a row did not help, and the run has not switched yet.

    A repair "did not help" when it did not raise the best score (``score`` in ``nodes.py`` counts them in
    ``stalled``). The same number keep-best compares, so a repair that was reverted, one that failed in the
    same way and one that only moved the failure elsewhere all count; one more check proven does not.
    """
    return state.get("escalated_at") is None and state.get("stalled", 0) >= after


def _caveats(state: LoopState, attempts: list[Attempt], best: int | None, turn_timeout: float) -> list[str]:
    """What a run that passed its checks does not know, as sentences for the end of its reason (``RunOutcome.caveats``).

    Both are read from data the run kept, never from text:

    * a coding turn that was stopped at its time limit (``AgentTurn.status == "timeout"``, which the adapter
      sets) or for another reason before the agent said it was done (``AgentTurn.stopped_early``: a model
      that sent nothing), when its work is what the run hands over: the attempt that stands, and the attempt a review's
      repair was asked on, because that repair was told to fix one thing and not to finish the work. A
      stopped turn whose checks failed, and that a later repair turn completed, is not held against the
      run: the agent ended a turn on that work by its own account;
    * a project command the review could not finish, or could not run (``crew/reviewer.py: command_caveats``);
    * a check that counts as passed in the attempt that stands but failed once on the same files (flaky, REL-20);
    * a check that passed in the attempt that stands with a request answered from a fixture (``[checks.routes]``, #265);
    * a check whose failure went away in an earlier attempt on data other checks had left, which nobody puts back (#353);
    * a check that passes in the attempt that stands, and failed in another one and on the code as it was found too
      (#370): the data has changed since, and nobody saw by whom.
    """
    handed = {best, state.get("review_passed")}
    said = [
        f"The coding agent was stopped at its time limit ({turn_timeout:g} s) in attempt {a.n}, so its work may be unfinished."
        if a.agent.status == "timeout"
        else f"The coding agent was stopped in attempt {a.n} because {a.agent.stopped_early}, so its work may be unfinished."
        for a in attempts
        if a.n in handed and (a.agent.status == "timeout" or a.agent.stopped_early)
    ]
    said += command_caveats([CommandRun.model_validate(ran) for ran in state.get("review_commands", [])])
    failed_there = {label for label, seen in (state.get("asked_as_found") or {}).items() if seen.get("there")}
    if left := [label for label in (state.get("replayed") or {}).get("left", []) if label not in failed_there]:
        said.append(
            f"{', '.join(left)} failed at first in a way that went away on data other checks had left, and nothing puts that data back, "
            f"so {'its pass' if len(left) == 1 else 'their passes'} may rest on it: set [app] reset in contexer.toml to be sure."
        )
    if passes := sorted(failed_there & _passed_in(attempts, best)):
        said.append(
            f"{', '.join(passes)} failed in another attempt, and also on the code as it was found, with the data as it was then, "
            f"so {'its pass' if len(passes) == 1 else 'their passes'} may rest on data that has changed since."
        )
    return said + _flaky_caveats(attempts, best) + _stubbed_caveats(attempts, best)


def _passed_in(attempts: list[Attempt], best: int | None) -> set[str]:
    """The checks that a replay proved in the attempt that stands, as ``contract/check``."""
    kept = next((a for a in attempts if a.n == best), None)
    if kept is None or not kept.result_dir:
        return set()
    try:
        result = RunResult.model_validate_json((Path(kept.result_dir) / "run-result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return _passed(result)


def _stubbed_caveats(attempts: list[Attempt], best: int | None) -> list[str]:
    """A sentence naming the checks of the attempt that stands that passed with a request answered from a fixture."""
    kept = next((a for a in attempts if a.n == best), None)
    if kept is None or not kept.result_dir:
        return []
    try:
        result = RunResult.model_validate_json((Path(kept.result_dir) / "run-result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    stubbed: dict[str, list[str]] = {}
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if r.passed and r.check_result is not None and r.check_result.stubbed:
                stubbed[f"{outcome.contract.id}/{r.criterion_id}"] = r.check_result.stubbed
    if not stubbed:
        return []
    routes = ", ".join(dict.fromkeys(said for found in stubbed.values() for said in found))
    return [
        f"{', '.join(sorted(stubbed))} passed with stubbed responses ({routes}), so {'it proves' if len(stubbed) == 1 else 'they prove'} "
        "the app against the fixture and not against the live service."
    ]


def _flaky_caveats(attempts: list[Attempt], best: int | None) -> list[str]:
    """A sentence naming the checks that passed in the attempt that stands only after failing once on the same files."""
    kept = next((a for a in attempts if a.n == best), None)
    if kept is None or not kept.result_dir:
        return []
    try:
        result = RunResult.model_validate_json((Path(kept.result_dir) / "run-result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    flaky: dict[str, list[str]] = {}
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if r.passed and r.check_result is not None and r.check_result.flaky:
                flaky.setdefault(r.check_result.flaky_how or "failed once and then passed", []).append(f"{outcome.contract.id}/{r.criterion_id}")
    lines = [
        f"{', '.join(sorted(labels))} {how} on the same files (flaky), so {'it is' if len(labels) == 1 else 'they are'} proven less firmly than the rest."
        for how, labels in flaky.items()
    ]
    if lines and (database := only_a_database_line(kept)):
        lines[-1] += f" {database}"
    return lines


def only_a_database_line(attempt: Attempt | None) -> str:
    """For a person who judges a flaky check of ``attempt``: its turn changed a local database and nothing else; else ''."""
    if attempt is None or not attempt.outside_changes or not all(map(written_by_the_app, attempt.outside_changes)):
        return ""
    if without_rows(attempt.changed_files, attempt.outside_changes):
        return ""
    return (
        f"The turn of attempt {attempt.n} changed no file but a local database ({', '.join(attempt.outside_changes)}). The app may have "
        "written that itself; if it was a migration, that may be the fix."
    )


def _check_rows(result: RunResult, contract_id: str) -> list[dict[str, Any]]:
    """This run's own checks with their verdicts and what the browser saw, in the contract's order."""
    rows: list[dict[str, Any]] = []
    for outcome in result.contracts:
        if outcome.contract.id != contract_id or outcome.verification is None:
            continue
        for r in outcome.verification.criteria_results:
            left = r.check_result.left_data if r.check_result is not None else ""  # beside the evidence, which an agent gets too
            rows.append({"id": r.criterion_id, "verdict": r.verdict, "evidence": " ".join(r.evidence.split())[:300], "left_data": left})
    return rows


def _others_failing(result: RunResult, contract_id: str) -> int:
    """How many checks of earlier approved contracts did not hold: what this change broke elsewhere.

    A check that was already failing before the run is not among them, nor is one that no baseline can
    judge (``decision.not_judged``); the verdict counts those apart.
    """
    stale = set(result.decision.set_aside)
    return sum(
        1
        for outcome in result.contracts
        if outcome.contract.id != contract_id and outcome.verification is not None
        for r in outcome.verification.criteria_results
        if r.verdict != "verified" and f"{outcome.contract.id}/{r.criterion_id}" not in stale
    )


def baseline_checks(result: RunResult) -> tuple[list[str], list[str]]:
    """The earlier checks a replay proved and the ones it did not, as ``contract/check``. Only checks a browser ran."""
    passed: list[str] = []
    failing: list[str] = []
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if r.proven:
                (passed if r.verdict == "verified" else failing).append(f"{outcome.contract.id}/{r.criterion_id}")
    return passed, failing


# The folder in a run's folder with the replay of the earlier contracts before the first turn.
BASELINE_DIR = "baseline"
# How many different reasons the warning gives, and how long each may be. The rest is in the evidence file.
MAX_BASELINE_CAUSES = 3
_CAUSE_CHARS = 260


def _why_failed(r: CriterionResult) -> str:
    """Why one check failed, from what its replay recorded.

    When the app moved the browser off the page the check opened, that is the reason, and it is the same
    for every check it happened to (``CheckResult.redirect`` and ``redirect_advice``, set by the runner).
    Otherwise it is what the check expected and what it got.
    """
    held = r.check_result
    if held is not None and held.limited:
        return held.limit_reason()  # the app's rate limit, or the app ending the session, moved the browser: that is the reason
    if held is not None and held.redirect:
        moved = f"the app sent the browser {held.redirect} before the check did anything there"
        return moved + (f"; {held.redirect_advice}" if held.redirect_advice else "")
    said = " ".join((r.evidence or (held.summary() if held is not None else "")).split())
    return said if len(said) <= _CAUSE_CHARS else f"{said[: _CAUSE_CHARS - 1]}…"


def already_failing_line(result: RunResult, apart: Collection[str] = ()) -> str:
    """The warning for the earlier checks that failed before the first turn, or '' when none did.

    It names the checks and says why (``baseline_causes``). ``apart`` are checks that are no earlier ones.
    """
    failing = [label for label in baseline_checks(result)[1] if label not in apart]
    if not failing:
        return ""
    one = len(failing) == 1
    line = (
        f"{len(failing)} earlier check{' was' if one else 's were'} already failing before this change: "
        f"{', '.join(failing)}. {'It is' if one else 'They are'} not counted against it, and not proven."
    )
    why = baseline_causes(result, failing)
    return f"{line} {why}" if why else line


def baseline_causes(result: RunResult, failing: Collection[str]) -> str:
    """Why the checks in ``failing`` did not pass before the first turn, each reason once; '' when nothing was recorded.

    Three checks that failed for one reason are one sentence, not three. Seen on a real project, where the
    warning named three checks and the reason they shared (they started signed in, and were about the sign-in
    form) stayed in the evidence file.
    """
    causes: dict[str, list[str]] = {}
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            label = f"{outcome.contract.id}/{r.criterion_id}"
            if label in failing:
                causes.setdefault(_why_failed(r), []).append(label)
    # The reason most checks share first. A reason nothing recorded is not made up.
    known = sorted(((why, labels) for why, labels in causes.items() if why), key=lambda item: -len(item[1]))
    if not known:
        return ""
    if len(known) == 1 and len(known[0][1]) == len(failing):
        return f"Why: {known[0][0].rstrip('.')}."  # one reason for all of them: the checks are named above
    why = " ".join(f"{cause.rstrip('.')} ({', '.join(labels)})." for cause, labels in known[:MAX_BASELINE_CAUSES])
    left = sum(len(labels) for _cause, labels in known[MAX_BASELINE_CAUSES:])
    more = f" The reasons for {left} more are in {BASELINE_DIR}/run-result.json in the run's folder." if left else ""
    return f"Why: {why}{more}"


def check_labels(contract: Contract) -> list[str]:
    """The checks of ``contract`` a browser can run, as ``contract/check``."""
    return [f"{contract.id}/{c.id}" for c in contract.criteria if c.check is not None]


def delivered(contract: Contract, passed: Collection[str]) -> Contract | None:
    """What of ``contract``, which never passed, is there to keep: its checks in ``passed``. None when there is none.

    All of it is the contract itself. A part is a copy for this run alone, never saved: it holds those checks, says
    no more of the goal than they show, and carries the approval over, since a person approved each of them. Its
    hash is its own, so a pass of it is not taken for a pass of the contract.
    """
    kept = [c for c in contract.criteria if f"{contract.id}/{c.id}" in passed]
    if not kept or contract.approval is None:
        return None
    if len(kept) == len(check_labels(contract)):
        return contract
    goal = "; ".join(c.description for c in kept)
    part = contract.model_copy(update={"goal": goal, "criteria": kept, "unchecked": [], "unobservable": []})
    return part.model_copy(update={"approval": contract.approval.model_copy(update={"sha256": part.content_hash()})})


def take_up(ctx: RunContext, baseline: dict[str, Any] | None) -> list[Contract]:
    """Settle the contracts that never passed by the replay before the first turn; the ones now guarded (#319).

    A check of them that passed there works in the project as it was found, so it is an earlier check from then
    on, whoever built it. One that did not was never delivered, and is left out of the run. When that replay did
    not run nothing says which is which: they stay in ``ctx.unbuilt``, are replayed after each turn, and one that
    fails is not judged (``_unjudged``). A resume calls this again with the baseline its checkpoint holds.
    """
    if baseline is None:
        return []
    if not baseline.get("ran"):
        cannot = set(baseline.get("never_passed", []))  # those that cannot be replayed in this project at all
        ctx.unbuilt = [c for c in ctx.unbuilt if not cannot & set(check_labels(c))]
        return []
    found = [delivered(c, baseline.get("passed", [])) for c in ctx.unbuilt]
    guarded = [c for c in found if c is not None]
    ctx.others, ctx.unbuilt = [*ctx.others, *guarded], []
    return guarded


def _stale(ctx: RunContext, state: LoopState) -> set[str]:
    """The earlier checks that already failed before the first turn. Never a check of the contract being built."""
    own = f"{ctx.contract.id}/" if ctx.contract is not None else ""
    failing = (state.get("baseline") or {}).get("failing", [])
    return {label for label in failing if not (own and label.startswith(own))}


# How much of the reason a baseline did not run is repeated in a sentence about the checks it left unjudged.
_WHY_CHARS = 240


def _unjudged(ctx: RunContext, state: LoopState, n: int | None = None) -> set[str]:
    """The earlier checks nothing can judge in attempt ``n`` (the latest, unless given); none when a baseline ran (#304).

    When the replay before the first turn did not run, nothing says whether an earlier check passed on the
    project as it was found. So one that fails after a turn is not judged (``gate/decision.py: decide``):
    not charged to the change, never sent to a repair, never called proven. Seen on a live run: four checks
    of an old contract, failing on the base branch, cost two repair turns and nine changed files.

    One thing does judge such a check, and it is a replay: it passed after an earlier attempt of this run. A
    later attempt that fails it broke it, and is charged for it as before. Never a check of the contract
    being built.
    """
    found = state.get("baseline")
    if not found or found.get("ran", True):
        return set()
    own = ctx.contract.id if ctx.contract is not None else ""
    every = {f"{c.id}/{k.id}" for c in [*ctx.others, *ctx.unbuilt] if c.id != own for k in c.criteria}
    latest = state.get("n", 0) if n is None else n
    for earlier in range(1, latest):
        seen = ctx.result(earlier)
        if seen is not None:
            every -= _passed(seen)
    return every


def no_baseline_why(state: LoopState) -> str:
    """Why the earlier checks were not replayed before the first turn, on one line and cut; '' when they were."""
    found = state.get("baseline") or {}
    said = "" if found.get("ran", True) else " ".join(str(found.get("why") or "").split())
    return said if len(said) <= _WHY_CHARS else f"{said[: _WHY_CHARS - 1]}…"


def no_baseline_line(why: str, unbuilt: Sequence[Contract] = ()) -> str:
    """What a run says when the earlier checks could not be replayed before its first turn, with the real reason.

    ``unbuilt`` are the contracts among them that never passed: nothing says whether they work.
    """
    reason = f": {why.rstrip('.')}." if why else "."
    never = f" That goes for {', '.join(c.id for c in unbuilt)} too, approved and never passed: it may work or may never have been built." if unbuilt else ""
    return (
        f"The earlier checks could not be replayed before the first turn{reason} Nothing says which of them were "
        "already failing, so an earlier check that fails after this change is not judged: it is not counted "
        f"against the change, nobody is asked to repair it, and it is not proven.{never}"
    )


# What came of asking the code as it was found about a check (found_code.py): it failed there in the same way, or for
# another reason.
FAILS_THERE, FAILS_OTHERWISE = "fails", "fails for another reason"


# A number in what a check saw, or a request with its status. A status is what the server did, and no amount of data.
_NUMBER = re.compile(r"\b((?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) \S+) (\d{3})\b|\d+")


def _any_number(text: str) -> str:
    """``text`` with ``#`` for every number but the status of a request."""
    return _NUMBER.sub(lambda m: f"{re.sub(r'[0-9]+', '#', m[1])} {m[2]}" if m[1] else "#", text)


# How a `count` begins (checks.py: Expectation.describe): how many elements there may be. And what one that failed says it
# counted (runner.py: _probe, _count_within): "3 matching", with or without the names of the elements after it, or
# "item 2 of 3 has 5 (...)" for each item it failed in.
_COUNT = re.compile(r"(?:exactly (?P<just>\d+)|at least (?P<least>\d+)|at most (?P<most>\d+)|between (?P<low>\d+) and (?P<high>\d+)) × ")
_COUNTED = re.compile(r"(\d+) matching\b")
_COUNTED_IN_ITEM = re.compile(r"(?:^|; )item \d+ of \d+ has (\d+)\b")


def _too_few_or_many(expects: str, saw: str) -> str:
    """``saw``, or for a ``count`` that failed only whether there were too few or too many elements.

    How many there are and what they are called is the data's: one more row is another number and another name, and the
    same failure. Too few is not too many: a button the change took away is no row the checks stored.
    """
    asked = _COUNT.match(expects)
    if asked is None:
        return saw
    counted = [whole[1]] if (whole := _COUNTED.match(saw)) else _COUNTED_IN_ITEM.findall(saw)
    least, most = asked["just"] or asked["least"] or asked["low"], asked["just"] or asked["most"] or asked["high"]
    few = least is not None and any(int(n) < int(least) for n in counted)
    many = most is not None and any(int(n) > int(most) for n in counted)
    return " and ".join(word for word, so in (("too few", few), ("too many", many)) if so) or saw


def failure_words(r: CriterionResult) -> str:
    """What a failure is about, to know the same one again on other files or later (:func:`same_failure`): the step, what
    the expectations that did not hold saw, the closest elements the page has, its first exception, the requests the
    app's server failed, and why the page may be right (``CheckResult.in_doubt``). The closest elements, because a button the
    change renamed and a row too many are both "no matching element". The doubt, because one element too many that was there
    before the check's steps is another failure than one its steps should have taken away. What a replay added has a tag of
    its own where the data stays (``ownnames.py``), and is no other failure for that.
    """
    seen = r.check_result
    if seen is None:
        return r.verdict
    step, missed, error = seen.failed_on()
    saw = [(expects, _too_few_or_many(expects, actual)) for expects, actual in missed]
    trouble = sorted({_any_number(without_seconds(line)) for line in seen.server_trouble})  # its path may name a row
    return without_tags(json.dumps([step, saw, seen.near, error.split("\n")[0], trouble, seen.in_doubt()], ensure_ascii=False))


def same_failure(then: str, now: str) -> bool:
    """Whether two failures of one check, as :func:`failure_words` says them, are one: ``now`` was seen after ``then``.

    In the same words, a number may have become more in between and none less: rows the checks store only become more. So
    a change that shows too few of them ("0 rows", and "13 rows" on the code as it was found) is taken for the same
    failure too. That excuses nothing: such a check goes to a person (``nodes.py: finalize``).
    """
    return then == now or (_any_number(then) == _any_number(now) and _only_more(then, now))


def _only_more(then: str, now: str) -> bool:
    """Whether no number of ``now`` is smaller than its number in ``then``."""
    before, after = ([int(number) for number in re.findall(r"\d+", text)] for text in (then, now))
    return len(before) == len(after) and all(new >= old for old, new in zip(before, after, strict=True))


# How much of what a check saw is repeated beside it.
_SAW_CHARS = 200


def what_it_saw(r: CriterionResult) -> str:
    """The evidence of a verdict on one line, cut, and why the page may be right all the same (``CheckResult.in_doubt``)."""
    said = " ".join(r.evidence.split())
    said = said if len(said) <= _SAW_CHARS else f"{said[: _SAW_CHARS - 1]}…"
    doubt = r.check_result.in_doubt() if r.check_result is not None else ""
    return f"{said} (the page may be right: {doubt})" if doubt else said


def _fails_as_found(state: LoopState, result: RunResult) -> dict[str, AsFound]:
    """The earlier checks that fail in ``result`` as they do on the code as it was found, on the data there is now (#370).

    They are not judged (``gate/decision.py: decide``), and each comes with what it saw on both codes. A check that fails
    in a way nobody has seen on that code is not among them. The code as it was found is asked once in a run, so a
    later attempt is compared with what it showed then. An attempt that broke the check in its own way is charged for
    that; the next, which repaired it, is not charged for the rows that are left. One that passed there is never
    set aside afterwards, whatever the data has become: a coding turn may have written or deleted it to get out.
    """

    def known(r: CriterionResult, seen: Mapping[str, Any]) -> bool:
        now, failure, there = failure_words(r), seen["failure"], seen.get("there", "")
        if seen.get("away"):  # it never got to do anything there, whatever it says now
            return True
        if seen["came"] == FAILS_THERE:
            return same_failure(failure, now) or same_failure(there, now)
        # Only as that code failed it, and no longer as the change did: "99 rows" where that code showed 3 is the change's doing.
        return bool(there) and same_failure(there, now) and not same_failure(failure, now)

    asked = state.get("asked_as_found") or {}
    rows = {f"{o.contract.id}/{r.criterion_id}": r for o in result.contracts for r in (o.verification.criteria_results if o.verification else [])}
    return {
        label: AsFound(here=what_it_saw(r), there=seen.get("saw", ""))
        for label, seen in asked.items()
        if seen["came"] in (FAILS_THERE, FAILS_OTHERWISE)
        and (r := rows.get(label)) is not None
        and r.verdict != "verified"
        and not r.limited
        and known(r, seen)
    }


def as_found_why(ctx: RunContext, state: LoopState) -> str:
    """What is known of the data such a check fails on. Nothing looked into it, so nothing is said of what is in it."""
    config = ctx.config()
    reset = config is not None and config.app.reset
    why = "[app] reset ran before each check" if reset else "no [app] reset is set in contexer.toml"
    databases = [path for path in state.get("outside_changes", []) if written_by_the_app(path)]
    return why + (f"; {', '.join(databases[:3])} changed during a coding turn" if databases else "")


def left_unjudged(state: LoopState, run: str, result: RunResult | None) -> dict[str, str]:
    """What ``run`` leaves for the next one to say: each check nobody could judge -> the run that could not (#370).

    Its own, and the ones of an earlier run, those that pass now too: this run's work may never land, and the next run
    then starts from code where they fail. Only a pass before a later run's first turn settles one
    (``baseline_reuse.py: not_judged_since``). One that a review's repair was undone for passed in the attempt that
    stands before that repair, and fails since: it is named.
    """
    held = dict(state.get("not_judged_since") or {})
    if result is None:
        return held
    stands, asked = state.get("accepted"), state.get("asked_as_found") or {}
    undone = [label for label, seen in asked.items() if stands is not None and seen["n"] > stands and seen["came"] == FAILS_THERE]
    return {**held, **dict.fromkeys([*result.decision.fails_as_found, *undone], run)}


def _regressions(state: LoopState, result: RunResult) -> dict[str, int]:
    """The earlier checks that passed before the first turn and fail in ``result`` -> the attempt that broke each."""
    passed = set((state.get("baseline") or {}).get("passed", []))
    broken = sorted({sig_label(s) for s in signatures(result)} & passed)
    attempts = _attempts(state)
    return {label: _broken_in(label, attempts) for label in broken} if attempts else {}


def _broken_in(label: str, attempts: list[Attempt]) -> int:
    """The attempt that broke a check which fails in the latest one, with the project as found as attempt 0.

    Walks back through the attempts the files came from (the one before, or the one they were put back
    to), as ``_tried`` does, to the first that began from files where the check passed. An attempt
    where no check ran did not show it passing, so the walk goes on through it.
    """
    by_n = {a.n: a for a in attempts}
    n = attempts[-1].n
    while True:
        before = by_n.get(n - 1)
        if before is None:
            return n  # it began from the project as found, where the check passed
        base = by_n.get(before.reverted_to, before) if before.reverted_to is not None else before
        if base.outcome != "error" and label not in {sig_label(s) for s in base.signatures}:
            return n
        n = base.n


def _used(state: LoopState, agent: str, used: Any, cost: float | None) -> list[dict[str, Any]]:
    """The usage list with one run of an agent (``used``, its result) added to its row."""
    rows = [AgentUsage.model_validate(row) for row in state.get("agents", [])]
    row = next((r for r in rows if r.agent == agent), None)
    if row is None:
        row = AgentUsage(agent=agent)
        rows.append(row)
    row.add(used, cost)
    return [r.model_dump(mode="json") for r in rows]


def _saved_checks(contract: Contract) -> list[SavedCheck]:
    return [SavedCheck(id=c.id, description=c.description, check=c.check) for c in contract.criteria if c.check is not None]


def _criteria(checks: list[SavedCheck], existing: Contract | None) -> list[AcceptanceCriterion]:
    """The Intent agent's checks as criteria. A criterion that did not change is kept exactly as it was approved."""
    old = {c.id: c for c in existing.criteria} if existing is not None else {}
    criteria: list[AcceptanceCriterion] = []
    for check in checks:
        before = old.get(check.id)
        if before is not None and before.check == check.check and before.description == check.description:
            criteria.append(before)
        else:
            criteria.append(
                AcceptanceCriterion(id=check.id, description=check.description, verification_method="interactive_test", check=check.check)
            )
    # Criteria a person judges have no check, so the Intent agent never saw them: they stay.
    criteria += [c for c in old.values() if c.check is None]
    return criteria


def _failures(result: RunResult, goal: str = "") -> list[Failure]:
    """The checks that were run and did not hold, in the shape the Diagnoser reads.

    Each is named as the run names it, and one that passed before the change (``decision.regressions``)
    says which attempt broke it: the coding agent's prompt says both, and the Diagnoser was not told (#250).
    ``goal`` is the id of the contract being built: a check of any other is marked as an earlier one (#304).
    Each also carries what code read from the checks themselves (``crew/checkfacts.py``): its siblings, the
    sentences their steps give, and the one that is this failure, if any. A check that passed before the
    change is never that, because a page did pass it, but for one: the page does not tell its item any more
    (``not_told``). A right change does that too, and a repair would undo it or lay the page out for the check.
    """
    failures: list[Failure] = []
    stale = set(result.decision.set_aside)  # failing before the run, or not judged: not this change's to repair
    regressions = result.decision.regressions
    for outcome in result.contracts:
        checks = {c.id: c for c in outcome.contract.criteria}
        others = {c.id: c.check for c in outcome.contract.criteria if c.check is not None}
        for r in outcome.verification.criteria_results if outcome.verification else []:
            criterion = checks.get(r.criterion_id)
            if not r.proven or r.verdict == "verified" or r.check_result is None or criterion is None or criterion.check is None:
                continue
            label = f"{outcome.contract.id}/{r.criterion_id}"
            if label in stale or r.check_result.limited:  # the app's rate limit, or signed out: no cause in the code to look for
                continue
            read = check_facts(r.criterion_id, criterion.check, others, goal=outcome.contract.goal)
            hit = suspected(read, r.check_result)
            if hit is not None and label in regressions and hit.kind != "not_told":
                hit = None
            failures.append(
                Failure(
                    title=criterion.description,
                    check=criterion.check,
                    result=r.check_result,
                    label=label,
                    broken_in=regressions.get(label),
                    earlier=bool(goal) and outcome.contract.id != goal,
                    siblings=siblings(r.criterion_id, criterion.check, others),
                    facts=[fact.line for fact in read],
                    suspect=hit.line if hit is not None else "",
                    suspect_kind=hit.kind if hit is not None else "",
                    suspect_names=[r.criterion_id, *hit.names] if hit is not None else [],
                )
            )
    return failures


def _goal_proven(ctx: RunContext, result: RunResult) -> int | None:
    """How many of the goal's checks a replay proved in ``result``; None when it was replayed on other checks than these."""
    contract = _contract(ctx)
    mine = next((o for o in result.contracts if o.contract.id == contract.id), None)
    if mine is None or mine.verification is None or mine.contract.content_hash() != contract.content_hash():
        return None
    return sum(1 for r in mine.verification.criteria_results if r.proven and r.verdict == "verified")


def proved_more_line(ctx: RunContext, tried: Sequence[int], kept: int | None) -> str:
    """The attempt of ``tried`` that proved more of the goal than the one that is kept, and what speaks against it; '' for none.

    Seen on a live run (#370): attempt 3 proved the whole goal and was undone, and the run ended "none of the goal proven".
    """
    left = ctx.result(kept)
    standing = _goal_proven(ctx, left) if left is not None else None
    if standing is None:
        return ""
    most, best, against = standing, 0, list[str]()
    for n in tried:
        seen = ctx.result(n) if n != kept else None
        proven = _goal_proven(ctx, seen) if seen is not None else None
        if seen is not None and proven is not None and proven > most:
            own = f"{_contract(ctx).id}/"
            most, best = proven, n
            against = sorted({label for s in signatures(seen) if not (label := sig_label(s)).startswith(own)})
    if not best:
        return ""
    total = len(_contract(ctx).criteria)
    why = f", and is not kept because it fails {', '.join(against)}" if against else ", and is not kept"
    return (
        f"Attempt {best} proved {most} of the goal's {total} checks, more than attempt {kept} ({standing}){why}. "
        f"`contexer restore {ctx.run.run_id} --attempt {best}` brings it back."
    )


def kept_words(kept: int, attempts: int) -> str:
    """``attempt 2 of 3 kept``: which attempt's files a run that did not pass leaves, as its reason says it (#309)."""
    return f"attempt {kept} of {attempts} kept"


# How often in a row a failure is seen, to the letter, before the repairs end: once, again after a repair,
# and again after the one more attempt in a fresh session. With the default of 2 repair rounds the rounds
# end at the third attempt anyway; the rule is for a larger budget (#309).
SAME_FAILURE_LIMIT = 3
# The same once the Diagnoser said the check may be wrong (#250): one more identical failure ends the repairs.
DOUBTED_CHECK_LIMIT = 2


# How often a run goes on after a turn that was stopped in a command before it changed a file (#324). Apart from the
# repair rounds, which are for work that was checked: seen live, two searches that hung used two of three attempts, and
# none was left for the one mistake in the work (#434). An agent that always hangs still ends the run.
MAX_HUNG_TURNS = 3


def checked(attempts: Sequence[Attempt]) -> list[Attempt]:
    """The attempts that can be compared with one another: without the turns that hung, in which nothing was built or checked."""
    return [attempt for attempt in attempts if not attempt.hung]


def hung_turns(attempts: Sequence[Attempt]) -> int:
    """How many of the attempts are turns that were stopped in a command before they changed a file."""
    return len(attempts) - len(checked(attempts))


def checked_before(attempts: Sequence[Attempt]) -> int:
    """The attempt the latest one is a repair of, or 0 when it is the first that built something."""
    before = checked(attempts[:-1])
    return before[-1].n if before else 0


def sign_in_repairs(attempts: Sequence[Attempt]) -> dict[int, list[str]]:
    """What each repair changed that was sent because Contexer could not sign in: a person reads it (#286)."""
    built = checked(attempts)
    return {
        after.n: after.changed_files
        for before, after in zip(built, built[1:], strict=False)
        if before.could_not_sign_in and after.reverted_to is None
    }


def same_failure_runs(attempts: Sequence[Attempt]) -> dict[str, int]:
    """For each failure of the latest attempt: how many attempts in a row, the latest among them, failed in that way.

    Counted for each check on its own (#250): seen live, attempt 1 had six failures and attempts 2 and 3 the
    same one, and a count of whole attempts that failed alike never reached three. The same way: the same
    signature (``controller/shared.py: signatures``), so the same check, the same failed expectations and the
    same values. A repair that changed no file is no second try of anything, so a count ends before it. Nor is one
    after which only a local database is another one: the running app writes to it by itself, while the coding agent
    works too (#373). A turn that hung is no try at all, and is passed over.
    """
    attempts = checked(attempts)
    if not attempts:
        return {}
    runs: dict[str, int] = {}
    for signature in attempts[-1].signatures:
        seen = 1
        for earlier, later in zip(reversed(attempts[:-1]), reversed(attempts[1:]), strict=True):
            changed = without_rows(later.changed_files, later.outside_changes) or not all(map(written_by_the_app, later.outside_changes))
            if not changed or signature not in earlier.signatures:
                break
            seen += 1
        runs[signature] = seen
    return runs


def same_failure_run(attempts: Sequence[Attempt]) -> int:
    """How many attempts in a row, the latest among them, every failure of the latest attempt was seen in.

    0 when the latest has none (it passed, or the app did not run). A failure that is new in the latest
    attempt makes this 1: there is something a repair has not been tried on yet.
    """
    return min(same_failure_runs(attempts).values(), default=0)


def repeated_line(attempts: Sequence[Attempt]) -> str:
    """What a run that ends at its attempt limit says of a check that failed in exactly the same way twice or more; '' with none."""
    runs = {sig_label(s): seen for s, seen in same_failure_runs(attempts).items() if seen >= 2}
    if not runs:
        return ""
    names = sorted(runs)
    more = f" (and {len(names) - 2} more)" if len(names) > 2 else ""
    return (
        f"{', '.join(names[:2])}{more} failed in exactly the same way in the last {min(runs.values())} attempts, though the code "
        "changed in between: the check may be one no page can pass, or the cause is outside the code."
    )


def _named(failures: Sequence[Failure]) -> str:
    """The first two failures by their check, each with the expectation that failed and what was there instead."""
    said: list[str] = []
    for failure in failures:
        missed = [o for o in failure.result.outcomes if not o.passed]
        if missed:
            said.append(f"{failure.label} expected {missed[0].description} and got: {missed[0].actual}")
        elif failure.result.failed_step:
            said.append(f"{failure.label} could not perform: {failure.result.failed_step}")
        else:
            said.append(failure.label)
    more = f" (and {len(said) - 2} more)" if len(said) > 2 else ""
    return "; ".join(said[:2]) + more


def same_failure_line(attempts: Sequence[Attempt], result: RunResult, *, doubted: bool = False) -> str:
    """What to say when the repairs end on a failure that repeats; '' while they go on.

    Three times in a row (:data:`SAME_FAILURE_LIMIT`): the attempt, its repair, and the attempt in a fresh
    session that Triage's rule gives a failure that repeats. Twice when the Diagnoser's lead before the latest
    attempt said the check may be wrong (``doubted``). Code counts the signatures; a model's word shortens the
    count by one and does nothing else.
    """
    limit = DOUBTED_CHECK_LIMIT if doubted else SAME_FAILURE_LIMIT
    if same_failure_run(attempts) < limit:
        return ""
    failures = _failures(result)
    named = _named(failures) or ", ".join(sorted({sig_label(s) for s in attempts[-1].signatures}))
    # A server error is repaired before a doubt is asked about (#392). When no repair ends it, the person still has that question.
    asked = next((f" {f.result.other_line()}." for f in failures if FOR_A_PERSON in f.result.other_replay), "")
    if doubted:
        return f"the same failure twice, after the Diagnoser said the check may be wrong. {named}.{asked}"
    return f"the same failure three times: the check may be one no page can pass, or the cause is outside the code. {named}.{asked}"


def doubted_check(state: LoopState, after: int | None = None) -> str:
    """Why the Diagnoser said the check may be wrong, in the lead written after attempt ``after`` (None: its latest lead).

    '' when that lead said anything else, or there is none.
    """
    leads = state.get("leads") or {}
    key = str(after) if after is not None else max(leads, key=int, default="")
    lead = leads.get(key) or {}
    return (lead.get("cause") or "").strip() if lead.get("found") == "check" else ""


def never_seen(result: RunResult, repeated: Sequence[str]) -> str:
    """What to say when no further coding turn is worth it: every failure is an element that is there and not seen, twice.

    ``repeated`` are the checks that failed in exactly the same way as in the attempt before. '' unless every
    failing check is among them and each of its failed expectations found its element and could not see it
    (``present but not visible``): the code has what the check asks for, so the check may be what is wrong. Seen
    on a live run: an option of a closed select expected to be ``visible`` cost two repair turns (#284). Any
    other failure beside these, or a judged criterion that failed, and the repairs go on as before.
    """
    failing = _failures(result)
    if not failing or {f.label for f in failing} != {sig_label(s) for s in signatures(result)} or not {f.label for f in failing} <= set(repeated):
        return ""
    said: list[str] = []
    for failure in failing:
        missed = [o for o in failure.result.outcomes if not o.passed]
        if failure.result.blocked or failure.result.failed_step or not missed or not all(o.actual.startswith(NOT_VISIBLE) for o in missed):
            return ""
        said.append(f"{failure.label} expected {missed[0].description} and got: {missed[0].actual}")
    more = f" (and {len(said) - 2} more)" if len(said) > 2 else ""
    return "; ".join(said[:2]) + more


def rate_limited_checks(result: RunResult) -> list[str]:
    """The checks of ``result`` the app's rate limit stopped (HTTP 429 during the replay), as ``contract/check``."""
    return [label for label, _r in result.rate_limited()]


def passed_before(result: RunResult, earlier: Mapping[int, RunResult]) -> dict[str, int]:
    """The checks ``result`` could not check that passed on an earlier attempt -> the latest attempt where each did.

    Read from the recorded results. It is a fact about other files, never proof of these (#292).
    """
    found: dict[str, int] = {}
    for label, _r in result.not_checked():
        for n in sorted(earlier, reverse=True):
            if earlier[n] is not result and label in _passed(earlier[n]):
                found[label] = n
                break
    return found


def _passed(result: RunResult) -> set[str]:
    """The checks a browser ran in ``result`` that passed, as ``contract/check``."""
    return {
        f"{outcome.contract.id}/{r.criterion_id}"
        for outcome in result.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.proven and r.verdict == "verified"
    }


def retry_after(result: RunResult) -> float:
    """The longest wait the app asked for, in seconds, when it limited checks of ``result``; 0 when it named none."""
    return max((r.check_result.retry_after for _label, r in result.rate_limited() if r.check_result is not None), default=0.0)


def _stopped_by(rows: Sequence[tuple[str, CriterionResult]]) -> str:
    """What stopped the checks of ``rows``, each reason once, and which they are."""
    why = dict.fromkeys(r.check_result.limit_reason() for _label, r in rows if r.check_result is not None)
    return f"{'; '.join(why)} ({', '.join(label for label, _r in rows)})"


def repair_not_checked(result: RunResult, asked_on: RunResult | None, n: int, touched: Sequence[str] = ()) -> str:
    """For a repair a review asked for of which nothing was seen: what stopped its checks; '' when one of them failed (#473).

    A sign-in of Contexer's own that failed is said as that, also after a change to the sign-in: no check ran, so none broke.
    ``asked_on`` is the result of attempt ``n``, the one that passed: where the sign-in worked there, or a check that is signed
    out now passed, the repair may be why, and that is said. ``touched``: the files of the repair that name the sign-in
    (``sign_in_files``), not those of the whole change.
    """
    why = f"on attempt {n}, so the repair may be why"
    if result.sign_in_failed:
        worked = asked_on is not None and asked_on.sign_in_tries and not asked_on.sign_in_failed and not asked_on.sign_in_doubt
        before = f"; it worked {why}" if worked else ""
        named = f"; the repair touched what names the sign-in: {', '.join(touched[:5])}" if touched else ""
        return f"could not be checked: Contexer could not sign in ({result.sign_in_failed}){before}{named}"
    if not only_not_checked(result):
        return ""
    signed_out = {label for label, r in result.not_checked() if r.check_result is not None and r.check_result.signed_out}
    stayed = asked_on is not None and bool(signed_out & _passed(asked_on))
    return f"could not be checked: {_stopped_by(result.not_checked())}{f'; the check passed {why}' if stayed else ''}"


def only_not_checked(result: RunResult, earlier: Mapping[int, RunResult] | None = None, *, replayed: str = "") -> str:
    """Why no repair is asked, when all that keeps ``result`` from a pass is what the app stopped; else ''.

    Seen on a real app (#283): 25 signed-in checks made its API answer 429, the checks after that ended on
    the sign-in page, and two repair turns were spent on a login flow the change never touched. The same
    holds for a check the app signed out, also after a new sign-in (#290). A repair can do nothing about a
    check that could not be checked. The gate still says needs action: nothing is proven.

    ``earlier`` is the results of the attempts before this one, by number: a check that passed on one of
    them is said to have, as a fact and not as proof (#292). ``replayed`` says how the checks were replayed
    once more before the run ended, when they were.
    """
    limited = result.not_checked()
    if not limited or result.decision.outcome != "needs_action" or signatures(result):
        return ""
    held = [r.check_result for _label, r in limited if r.check_result is not None]
    one = len(limited) == 1
    because: list[str] = []
    if any(check.rate_limited for check in held):
        because.append(f"that is the app's rate limit on the replay, not the change. {PAUSE_ADVICE}")
    if any(check.signed_out for check in held):
        because.append(f"the app ended the replay's session, and nothing was seen of what the check is about. {SIGNED_OUT_ADVICE}")
    before = passed_before(result, earlier or {})
    if before and len(before) == len(limited) and len(set(before.values())) == 1:
        on = f"{'It' if one else 'They'} passed on attempt {next(iter(before.values()))}"
    else:
        on = "; ".join(f"{label} passed on attempt {n}" for label, n in before.items())
    passed = f" {on}, on other files: {'it is' if one else 'they are'} not proven on this attempt." if before else ""
    return (
        f"{len(limited)} check{'' if one else 's'} could not be checked: {_stopped_by(limited)}.{passed} "
        f"{replayed + ' ' if replayed else ''}No repair turn was sent for {'it' if one else 'them'}: {' Also: '.join(because)}"
    )


# -- the [auth] sign-in failing after a coding turn (#286) --------------------------------------------------

# In a path with its case, hyphens, underscores and spaces taken out: `sign-in-card.tsx`, `SignInForm.vue`,
# `app/(auth)/page.tsx`, `lib/session.ts`.
_SIGN_IN_WORDS = ("signin", "login", "logon", "auth", "session")
# A name the sign-in steps use is looked for in the changed lines only from this length: "Go" is in every file.
_MIN_SIGN_IN_NAME = 4


def _squashed(text: str) -> str:
    return re.sub(r"[-_\s]", "", text.lower())


def _changed_lines(diff: str) -> dict[str, list[str]]:
    """The lines a unified diff adds and removes, by file."""
    lines: dict[str, list[str]] = {}
    path = ""
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path = line.split(" b/", 1)[-1] if " b/" in line else ""
        elif line.startswith(("+++", "---")):
            continue
        elif path and line[:1] in ("+", "-"):
            lines.setdefault(path, []).append(line[1:])
    return lines


def sign_in_files(changed: Sequence[str], diff: str, auth: AuthSettings) -> list[str]:
    """The files of ``changed`` that name the sign-in, in their order: the rule for "the change touched sign-in".

    Nothing in Contexer maps a route to the files it loads, so this is a rule on names, and it is all of it:

    * the path, without case, hyphens, underscores and spaces, has one of ``_SIGN_IN_WORDS`` in it;
    * a folder or the file's own name is a segment of the ``[auth] url`` path (``/members/enter``: ``members``
      or ``enter``), three characters or longer;
    * a line the change added or removed in the file (``diff``) has a name the sign-in steps or expectations
      find an element by (role name, text, label, placeholder, test id), four characters or longer, any case.

    What the steps type is never looked for. A change that breaks the sign-in from a file none of these names
    (a shared layout, a database helper) is not found: the attempt then could not be checked, and a person is told.
    """
    segments = {_squashed(part.rsplit(".", 1)[0]) for part in auth.url.split("?")[0].split("/")}
    segments = {part for part in segments if len(part) >= 3}
    targets = [step.target for step in auth.steps] + [target for exp in auth.expect for target in (exp.target, exp.before)]
    names = {
        value.strip().lower()
        for target in targets
        if target is not None
        for value in (target.name, target.text, target.label, target.placeholder, target.test_id)
        if value and len(value.strip()) >= _MIN_SIGN_IN_NAME
    }
    lines = _changed_lines(diff)
    found: list[str] = []
    for path in changed:
        squashed = _squashed(path)
        parts = {part.rsplit(".", 1)[0] for part in squashed.split("/")} | set(squashed.split("/"))
        touched = "\n".join(lines.get(path, [])).lower()
        if any(word in squashed for word in _SIGN_IN_WORDS) or parts & segments or any(name in touched for name in names):
            found.append(path)
    return found


def could_not_sign_in(result: RunResult, *, signed_in_before: bool) -> str:
    """Why no repair is asked, when Contexer's own sign-in is all that kept ``result`` from being checked; else ''.

    Seen on a live run (#286): the click on "Sign In" timed out on a dev server that had just restarted, two
    repair turns carried that error, and in the third the coding agent rewrote the app's sign-in card for the
    harness's sake. ``signed_in_before``: the same steps signed in before the first turn. When they did, and
    the change touched no file that names the sign-in (``sign_in_files``), nothing says the change broke it:
    the attempt could not be checked. Otherwise it is a failure the coding agent is shown, as before.
    """
    if not result.sign_in_failed or not signed_in_before or result.sign_in_touched:
        return ""
    tries = f"{result.sign_in_tries} tries" if result.sign_in_tries > 1 else "1 try"
    return (
        f"Could not be checked: Contexer could not sign in with the [auth] flow in contexer.toml ({tries}): {result.sign_in_failed}. "
        "The same steps signed in before the first turn, and the change touched no file that names the sign-in, so this is "
        "not held against the change. No repair turn was sent for it. Look at sign-in.jpg in the attempt's folder, then run "
        "again; if the change did break the sign-in, it did so from a file whose path and changed lines do not name it."
    )


def port_taken_line(error: str, contract_id: str) -> str:
    """How a run ends when ``error`` says that a port it needs is taken; '' for any other error.

    No coding turn can free a port, and each was told not to touch what holds it: three were paid for that, and then
    the change was put back (a review of #341). The attempt could not be checked, as in ``could_not_sign_in``.
    """
    if not port_held(error):
        return ""
    return (
        f"Could not be checked, because the app did not start: {error.splitlines()[0].rstrip('.')}. That is not held against the "
        "change. No repair turn was sent for it, since no change of the code frees a port. When the port is free, "
        f"`contexer verify --contract {contract_id}` checks the files as they are now."
    )


def port_taken(result: RunResult) -> str:
    """``port_taken_line`` of an attempt that ended on it, read back from its ``result``; else ''."""
    reason = result.decision.reasons[0] if result.decision.reasons and not result.contracts else ""
    return reason if result.decision.outcome == "needs_action" and port_held(reason) else ""


def no_browser_line(result: RunResult, contract_id: str) -> str:
    """How a run ends when no browser could be started to check an attempt; '' when one could (#429).

    Nothing was seen of the app, and no coding turn starts a browser, as none frees a port (``port_taken_line``).
    """
    if not result.no_browser:
        return ""
    return (
        f"Could not be checked: {result.no_browser.rstrip('.')}. That is not held against the change. No repair turn was sent for "
        "it, since no change of the code starts a browser. When `contexer doctor` says that one starts, "
        f"`contexer verify --contract {contract_id}` checks the files as they are now."
    )


def kept_services_line(attempts: Sequence[Attempt], best: int | None) -> str:
    """The services that ran as they were before the change in the attempt that stands (or the last one); '' when none did."""
    stands = next((a for a in attempts if a.n == best), attempts[-1] if attempts else None)
    if stands is None or not stands.kept_services:
        return ""
    one = len(stands.kept_services) == 1
    named = " and ".join(f'"{name}"' for name in stands.kept_services)
    return (
        f"The service{'' if one else 's'} {named} could not be started again for attempt {stands.n}: {'it goes' if one else 'they go'} on "
        f"when {'its command is' if one else 'their commands are'} stopped, as a container does, or could not be stopped. So {'it' if one else 'they'} may run "
        "code from before the change."
    )


_NO_CHECK_CHARS = 200


def no_check_ran(result: RunResult) -> str:
    """What the terminal says beside "0 of 0 checks proven": why no check ran, on one line; '' when one did."""
    if result.decision.total or result.decision.outcome == "pass":
        return ""
    if result.sign_in_failed:
        tries = f" ({result.sign_in_tries} tries)" if result.sign_in_tries > 1 else ""
        why = f"Contexer could not sign in{tries}: {result.sign_in_failed}"
    else:
        why = result.decision.reasons[0] if result.decision.reasons else ""
    flat = " ".join(why.split())
    return f"no check ran: {flat[:_NO_CHECK_CHARS].rstrip()}{'...' if len(flat) > _NO_CHECK_CHARS else ''}" if flat else ""



def _passing(result: RunResult) -> list[str]:
    """The checks a browser ran in ``result`` that hold, as ``contract/check``, in the contracts' order."""
    return [
        f"{outcome.contract.id}/{r.criterion_id}"
        for outcome in result.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.proven and r.verdict == "verified"
    ]


def _tried(state: LoopState) -> list[Tried]:
    """Each lead the Diagnoser already gave in this run, with what the attempt that worked from it did."""
    attempts = {a.n: a for a in _attempts(state)}
    tried: list[Tried] = []
    for key, lead in sorted(state.get("leads", {}).items(), key=lambda item: int(item[0])):
        before, after = attempts.get(int(key)), attempts.get(int(key) + 1)
        if before is None or after is None:
            continue
        # The attempt began from the files of the one before it, or of the one those were put back to.
        base = attempts.get(before.reverted_to, before) if before.reverted_to is not None else before
        was, now = {sig_label(s) for s in base.signatures}, {sig_label(s) for s in after.signatures}
        tried.append(
            Tried(
                attempt=after.n,
                cause=lead.get("cause", ""),
                instruction=lead.get("instruction", ""),
                found=lead.get("found", "code"),  # a lead from before the field existed named a cause
                changed_files=[*after.changed_files, *after.outside_changes],
                fixed=sorted(was - now),
                broke=sorted(now - was),
                still_failing=sorted(was & now),
                no_check_ran=after.outcome == "error",
                undone_to=after.reverted_to,
            )
        )
    return tried


def _crew_cost(state: LoopState) -> float | None:
    """The sum of what each of Contexer's agents cost, or None when no call has a known cost."""
    costs = [row.get("cost_usd") for row in state.get("agents", [])]
    known = [c for c in costs if c is not None]
    return sum(known) if known else None
