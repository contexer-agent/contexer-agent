"""A check whose two replays fail for different reasons keeps both, and is judged on the one that got further (issue 353).

Seen live on 0.11.0: a check failed an expectation with every request answered in 0.2 s, and its second replay met a
dev server that stalled for 20.9 s and answered 503, so a click timed out. The second result replaced the first. The
coding agent was sent "click timed out" and "GET /api/expenses 503", added a retry of every request to a file the goal
has nothing to do with, and the real reason came out one attempt and 13 minutes later.

The first part is the rule with scripted replays and no browser; the last part is a real page in a real browser.
"""

from __future__ import annotations

import http.server
import itertools
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.controller.prompts import repair_prompt
from contexer.controller.shared import signatures
from contexer.crew.checkfacts import suspected
from contexer.crew.diagnoser import Failure, _seen, fix_prompt
from contexer.evidence.report import _criterion_row
from contexer.graph.doubt import doubted_labels, only_doubted
from contexer.graph.replays import _later_failure
from contexer.observer.network import MAX_TROUBLE, MAX_WRITES, RequestLog
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner, _LimitWaits
from contexer.verification.verifier import put_verdicts
from tests.test_repair_prompt import run_result

CID = "complete-decrements"
# Three steps, then two expectations: how far a replay got is counted in these.
CHECK = Check.model_validate(
    {
        "steps": [
            {"action": "goto", "value": "/loans"},
            {"action": "click", "target": {"role": "button", "name": "Edit"}},
            {"action": "click", "target": {"role": "button", "name": "Cancel"}},
        ],
        "expect": [{"kind": "hidden", "target": {"role": "button", "name": "Save"}}, {"kind": "no_errors"}],
    }
)
ALL_STEPS, JUDGED = 4, 5
CLICK = "step 2 'click button \"Edit\"' takes effect"
TIMED_OUT = "the action did not complete: Locator.click: Timeout 7500ms exceeded."
STALL = "GET /api/expenses 503 after 20.9 s"
LATE = "GET /api/loans 200 after 8.2 s"


def _judged(*held: bool, actual: str = "visible", **more: Any) -> CheckResult:
    """A replay that carried out every step and looked at the expectations; ``held`` says which of them held."""
    outcomes = [ExpectationOutcome(description=f"expectation {i}", passed=ok, actual="yes" if ok else actual) for i, ok in enumerate(held, 1)]
    return CheckResult(criterion_id=CID, passed=all(held), outcomes=outcomes, got_to=JUDGED, **more)


def _no_effect(step: int = 2, **more: Any) -> CheckResult:
    """A replay whose step found its target and did nothing: seen to be wrong, so refuted."""
    said = CLICK if step == 2 else f"step {step} takes effect"
    outcome = ExpectationOutcome(description=said, passed=False, actual=TIMED_OUT)
    return CheckResult(criterion_id=CID, passed=False, outcomes=[outcome], got_to=step, **more)


def _not_found(step: int, **more: Any) -> CheckResult:
    """A replay whose step did not find its target: unverified."""
    return CheckResult(criterion_id=CID, passed=False, failed_step=f"step {step} 'click' (Timeout)", blocked=True, got_to=step, **more)


def _no_dialog() -> CheckResult:
    outcome = ExpectationOutcome(description="a dialog opens for the check to accept_dialog", passed=False, actual="no dialog opened")
    return CheckResult(criterion_id=CID, passed=False, outcomes=[outcome], got_to=ALL_STEPS)


def _not_opened(why: str = "navigation to http://app/ (Timeout)") -> CheckResult:
    return CheckResult(criterion_id=CID, passed=False, failed_step=why)


def _limited() -> CheckResult:
    return _not_found(2, rate_limited=["GET /auth/me"], retry_after=1.0)


def _verdict(result: CheckResult) -> str:
    return CriterionResult(criterion_id=CID, description="d", passed=result.passed, method="assertion", check_result=result).verdict


async def _again(first: CheckResult, *later: CheckResult) -> CheckResult:
    """What a check comes to whose first replay is ``first`` and whose later ones are ``later``, by the runner's own rule."""
    replays = iter(later)

    class Scripted(CheckRunner):
        async def _run_one(self, *_args: Any, **_kwargs: Any) -> CheckResult:
            return next(replays)

    async def no_wait(_seconds: float) -> None:
        return None

    runner = Scripted()
    runner.sleep = no_wait
    result, _state, _stopped = await runner._replay(None, "http://app/", CID, CHECK, None, None, None, first, _LimitWaits(60.0, 120.0))  # type: ignore[arg-type]
    assert next(replays, None) is None, "a replay that was expected was not made"
    return result


# -- which of two failures is the result --------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("further", "other", "verdict"),
    [
        (_judged(False, True), _no_effect(server_trouble=[STALL]), "refuted"),  # the live run
        (_judged(False, True), _not_found(2), "refuted"),  # "could not run" does not hide what was seen to be wrong
        (_judged(False, True), _not_opened(), "refuted"),
        (_judged(False, True), _no_dialog(), "refuted"),
        (_no_dialog(), _no_effect(3), "refuted"),
        (_not_found(3), _no_effect(2), "unverified"),  # and the other way round: step 2 worked in the replay that got to 3
        (_no_effect(3), _not_found(3), "refuted"),  # at the same step: the one that found the target
        (_not_found(1), _not_opened(), "unverified"),
        (_judged(False, True), _judged(False, False), "refuted"),  # as far: the one that met more of the check
        (_judged(False, True, actual="1"), _judged(False, True, actual="2", server_trouble=[STALL]), "refuted"),  # as much: with no trouble
        (_judged(False, False), _judged(False, True, server_trouble=[STALL]), "refuted"),  # "is hidden" holds on an error page too
        (_judged(False, True, server_trouble=[LATE]), _judged(False, False), "refuted"),  # an answer that was only late is an answer
        (_judged(False, False, server_trouble=[LATE]), _judged(False, True, server_trouble=[STALL]), "refuted"),
    ],
    ids=[
        "stall", "not-found", "not-opened", "no-dialog", "dialog-over-step", "contradicted", "found", "opened", "met-more", "no-trouble",
        "server-before-met-more", "late-is-answered", "late-before-stall",
    ],
)
async def test_the_failure_that_got_further_is_the_result_whichever_came_first(further: CheckResult, other: CheckResult, verdict: str) -> None:
    for first, second in ((further, other), (other, further)):
        result = await _again(first.model_copy(deep=True), second.model_copy(deep=True))

        assert not result.passed and not result.flaky
        assert (result.got_to, result.failed_step, result.outcomes) == (further.got_to, further.failed_step, further.outcomes)
        assert _verdict(result) == verdict
        assert result.other_replay.startswith("failed differently: ")
        for said in (*other.server_trouble, other.failed_step or next(o.actual for o in other.outcomes if not o.passed)):
            assert said in result.other_replay


@pytest.mark.anyio
async def test_two_failures_that_got_as_far_leave_the_later_one_as_before() -> None:
    result = await _again(_judged(False, True, actual="1 left"), _judged(False, True, actual="2 left"))

    assert result.outcomes[0].actual == "2 left" and "1 left" in result.other_replay


@pytest.mark.anyio
async def test_the_same_failure_twice_is_said_once() -> None:
    result = await _again(_judged(False, True), _judged(False, True))

    assert result.other_replay == "" and result.other_line() == "" and "differently" not in result.summary()
    assert result.failed_twice


BOOM = "GET /api/loans 500"
WAITS = "GET /api/loans not answered after 14 s, while the server answered others (normal for a long poll)"


@pytest.mark.anyio
@pytest.mark.parametrize("first_boomed", [True, False])
async def test_the_same_words_with_a_server_error_behind_one_of_them_say_the_error(first_boomed: bool) -> None:
    """A page that shows nothing says "not found", whether its server answered 500 or had nothing to show."""
    boomed, quiet = _judged(False, True, server_trouble=[STALL, BOOM]), _judged(False, True)
    result = await _again(boomed, quiet) if first_boomed else await _again(quiet, boomed)

    assert result.other_line() == f"Its other replay failed the same way, with {BOOM}"
    assert (await _again(_judged(False, True, server_trouble=[STALL]), _judged(False, True))).other_replay == ""


@pytest.mark.parametrize(
    ("requests", "quoted"),
    [
        ([STALL], False),
        ([LATE], False),
        (["GET /api/a 502 after 8.1 s", "GET /api/b 504 after 9.0 s", "GET /api/c no answer after 14.0 s", "POST /api/d no answer"], False),
        # At once, it is an answer: what a `catch` in the code gives, or a proxy whose backend the code ended.
        (["GET /api/loans 503"], True),
        (["GET /api/loans 502"], True),
        ([STALL, "GET /api/loans 504"], True),
        ([BOOM], True),
        (["GET /api/loans 500 after 20.9 s"], True),  # slow, and an answer that says it broke
        ([STALL, BOOM], True),
        (["GET /api/loans failed (net::ERR_EMPTY_RESPONSE)"], True),  # the process went away: the code may have ended it
        ([], True),  # every request was answered: what the page showed is the app's
    ],
)
def test_a_failure_that_a_later_one_replaces_is_quoted_unless_it_was_only_a_stall(requests: list[str], quoted: bool) -> None:
    """A page that crashed while nothing was stored fails otherwise once a row is there, and the crash is still in the code."""
    now = _judged(False, actual="one row too many")
    now.takes_over(_judged(False, actual="an empty page", server_trouble=requests))

    assert now.failed_twice and ("an empty page" in now.other_line()) is quoted
    assert now.other_replay == "" or all(said in now.other_line() for said in requests[:2])


def test_a_stall_beside_a_request_that_failed_for_its_own_reason_is_not_only_a_stall() -> None:
    now = _judged(False, actual="one row too many")
    now.takes_over(_judged(False, actual="a blank page", server_trouble=[STALL], network_errors=["GET /api/expenses 503", "GET /app.js 404"]))

    assert "a blank page" in now.other_line()


def test_a_long_poll_beside_a_stall_does_not_bring_the_stall_back() -> None:
    """An app that polls has a request open in every replay, so it says nothing of why this one failed."""
    now = _judged(False, actual="one row too many")
    now.takes_over(_judged(False, actual="an empty page", server_trouble=[STALL], unanswered=[WAITS]))
    assert now.failed_twice and now.other_replay == ""

    now.takes_over(_judged(False, actual="an empty page", unanswered=[WAITS]))  # alone it may be why the check failed
    assert "an empty page" in now.other_line() and WAITS in now.other_line()


def test_what_the_replaced_failure_had_quoted_itself_is_kept() -> None:
    def held(first: list[str]) -> CheckResult:
        was = _judged(False, actual="b", server_trouble=[STALL])
        was.beside(_judged(False, actual="a", server_trouble=first))
        return was

    for later in ("b", "c"):  # it still fails, or for another reason
        now = _judged(False, actual=later)
        now.takes_over(held([BOOM]))
        assert now.other_line() == f"Its other replay failed differently: expected expectation 1, got a ({BOOM})", later
        now = _judged(False, actual=later)
        now.takes_over(held([STALL]))
        assert now.other_replay == "", later

    was = _judged(False, actual="b", server_trouble=[BOOM])
    was.beside(_judged(False, actual="a"))
    now = _judged(False, actual="c")
    now.takes_over(was)
    assert "got b (GET /api/loans 500). Another failed differently: expected expectation 1, got a" in now.other_line()


def test_a_flaky_pass_says_how_often_it_failed_when_that_is_known() -> None:
    result = _judged(True, True, flaky=True, first_failure="an empty page")
    assert "(flaky: the first replay failed, the second passed. First: an empty page)" in result.summary()
    assert result.flaky_line() == "It failed once and then passed on the same code. First failure: an empty page"

    result.flaky_how = "failed twice, then passed after a restart of the app"
    assert "(flaky: failed twice, then passed after a restart of the app. First: an empty page)" in result.summary()
    assert result.flaky_line() == "It failed twice, then passed after a restart of the app on the same code. First failure: an empty page"


@pytest.mark.anyio
@pytest.mark.parametrize("first", [_judged(False, False), _no_effect(), _not_found(1), _not_opened()], ids=["judged", "no-effect", "not-found", "not-opened"])
async def test_a_second_replay_that_passes_is_still_flaky_and_nothing_else_makes_a_failure_a_pass(first: CheckResult) -> None:
    result = await _again(first, _judged(True, True))

    assert result.passed and result.flaky and result.other_replay == "" and result.first_failure


@pytest.mark.anyio
async def test_a_replay_the_app_limited_is_never_the_other_failure() -> None:
    """It says nothing of the check. The failure that was seen stands and says it was seen once (#295)."""
    stood = await _again(_judged(False, True), _limited(), _limited())
    assert _verdict(stood) == "refuted" and stood.second_replay_stopped and stood.other_replay == ""

    # The replay after the wait ran: it is the second failure, and the rule is the same for it.
    third = await _again(_judged(False, True), _limited(), _no_effect(server_trouble=[STALL]))
    assert third.got_to == JUDGED and STALL in third.other_replay and "429" not in third.other_replay


@pytest.mark.anyio
async def test_the_evidence_files_are_the_ones_of_the_replay_that_is_the_result(tmp_path: Path) -> None:
    shot = tmp_path / "check.jpg"
    shot.write_text("first", encoding="utf-8")
    first = _judged(False, True, screenshot=str(shot), duration_seconds=2.0)

    class Scripted(CheckRunner):
        async def _run_one(self, *_args: Any, **_kwargs: Any) -> CheckResult:
            shot.write_text("second", encoding="utf-8")
            return _no_effect(screenshot=str(shot), duration_seconds=3.0)

    result, _state, _stopped = await Scripted()._replay(None, "http://app/", CID, CHECK, tmp_path, None, None, first, _LimitWaits(60.0, 120.0))  # type: ignore[arg-type]

    assert result.got_to == JUDGED and shot.read_text(encoding="utf-8") == "first"
    assert result.duration_seconds == 5.0  # both replays were waited for
    assert [p.name for p in tmp_path.iterdir()] == ["check.jpg"]


@pytest.mark.anyio
async def test_the_same_two_failures_have_one_signature_whichever_came_first() -> None:
    """Triage and the end of a run compare signatures: what the other replay saw must not make a repeated failure a new one."""
    seen, stalled = _judged(False, True), _no_effect(server_trouble=[STALL])
    results = [
        await _again(seen.model_copy(deep=True), stalled.model_copy(deep=True)),
        await _again(stalled.model_copy(deep=True), seen.model_copy(deep=True)),
        await _again(seen.model_copy(deep=True), seen.model_copy(deep=True)),
    ]
    assert len({frozenset(signatures(run_result({CID: result}))) for result in results}) == 1


# -- a failure that is no proof that the page is wrong (#346, #350) ------------------------------------------------------

OLDER = 'button "Save profile and spending"'
TWO_LISTS = 'the heading "Now" may be the title of another list'
SHOWN = "0 rows"


def _doubted(kind: str, **more: Any) -> CheckResult:
    """A replay a rule doubts: what holds a name was there before, or the page does not tell which item is meant."""
    if kind == "step":
        return _not_found(2, not_told=True, near=TWO_LISTS, refused_item='listitem "Milk" under "Now"', **more)
    result = _judged(False, True, actual=f"visible: {OLDER} holds that name" if kind == "older" else TWO_LISTS, **more)
    result.outcomes[0].held_before, result.outcomes[0].not_told = kind == "older", kind == "expectation"
    return result


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["older", "expectation", "step"])
async def test_what_a_doubted_replay_saw_is_not_handed_to_the_coding_agent_beside_another_failure(kind: str) -> None:
    """No repair is asked for such a failure: told that a longer name is what is left, a coding agent renamed that button."""
    doubted = _doubted(kind, server_trouble=[BOOM])
    assert suspected([], doubted) is not None
    for result in (await _again(doubted, _judged(True, False, actual=SHOWN)), _judged(True, False, actual=SHOWN)):
        if not result.other_replay:
            result.takes_over(doubted)  # a later replay in a run, after a restart
        assert suspected([], result) is None and result.failed_twice  # it is repaired, for its own reason
        told = [
            repair_prompt(run_result({CID: result}).contracts[0].contract, run_result({CID: result}), repeated=[], reverted_from=None),
            fix_prompt([Failure(title="t", check=CHECK, result=result)]),
            _seen(result),
            result.summary(),
        ]
        for text in told:
            assert SHOWN in text and OLDER not in text and TWO_LISTS not in text
            assert "Its other replay failed in a way only a person can judge" in text
            assert BOOM in text  # a request that failed is the app's own, whatever the check asks for


def _row(result: CheckResult) -> CriterionResult:
    return CriterionResult(criterion_id=CID, description="d", passed=False, evidence=result.summary(), method="assertion", check_result=result)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["older", "expectation", "step"])
@pytest.mark.parametrize("doubted_first", [True, False])
async def test_a_server_error_is_repaired_when_the_replay_that_got_further_is_doubted(kind: str, doubted_first: bool) -> None:
    """The 500 stood only beside a question about the check, and the run ended for a person with no repair (#392)."""
    boomed, doubted = _not_found(1, server_trouble=[BOOM]), _doubted(kind)
    first, second = (doubted, boomed) if doubted_first else (boomed, doubted)
    in_an_attempt = await _again(first.model_copy(deep=True), second.model_copy(deep=True))
    after_a_restart = _later_failure(_row(first.model_copy(deep=True)), _row(second.model_copy(deep=True))).check_result
    for result in (in_an_attempt, after_a_restart):
        assert result is not None and not result.passed and result.failed_twice
        whole = run_result({CID: result})
        assert doubted_labels(whole) == {} and only_doubted(whole) == ""
        prompt = repair_prompt(whole.contracts[0].contract, whole, repeated=[], reverted_from=None)
        for text in (prompt, fix_prompt([Failure(title="t", check=CHECK, result=result)]), _seen(result)):
            assert BOOM in text and OLDER not in text and TWO_LISTS not in text
            assert "Its other replay failed in a way only a person can judge" in text


@pytest.mark.anyio
@pytest.mark.parametrize(
    "other",
    [
        _doubted("older"),
        _doubted("older", server_trouble=[BOOM]),  # the 500 changed nothing of what the check saw
        _not_found(1, server_trouble=[STALL]),
        _not_found(1, server_trouble=[LATE]),
        _not_found(1),
    ],
    ids=["the same doubt", "the same doubt beside a 500", "a stall", "a late answer", "no trouble"],
)
async def test_a_doubted_failure_with_no_server_error_in_the_other_replay_gets_no_repair_as_before(other: CheckResult) -> None:
    for first, second in ((_doubted("older"), other), (other, _doubted("older"))):
        whole = run_result({CID: await _again(first.model_copy(deep=True), second.model_copy(deep=True))})
        assert list(doubted_labels(whole)) and only_doubted(whole)


@pytest.mark.anyio
async def test_a_replay_that_fails_for_more_than_a_doubt_is_quoted_as_before() -> None:
    both = _doubted("older")
    both.outcomes[1] = ExpectationOutcome(description="expectation 2", passed=False, actual="an error")

    assert "got an error" in (await _again(both, _judged(True, False, actual=SHOWN))).other_replay


# -- what each reader is told ----------------------------------------------------------------------------------------------


def _live(**more: Any) -> CheckResult:
    """What the live run would have kept: the failed expectation, and the stall beside it."""
    result = _judged(False, True, actual='visible: button "Save profile and spending" holds that name', **more)
    result.beside(_no_effect(server_trouble=[STALL]))
    return result


LINE = f"Its other replay failed differently: expected {CLICK}, got {TIMED_OUT} ({STALL})"


def test_the_repair_prompt_the_report_the_terminal_and_json_say_both() -> None:
    result = _live()
    prompt = repair_prompt(run_result({CID: result}).contracts[0].contract, run_result({CID: result}), repeated=[], reverted_from=None)
    judged = CriterionResult(criterion_id=CID, description="d", passed=False, method="assertion", check_result=result, evidence=result.summary())

    main = 'visible: button "Save profile and spending" holds that name'
    assert result.other_line() == LINE
    assert prompt.index(main) < prompt.index(LINE)  # what the repair is for comes first
    assert LINE in result.failure_report() and main in result.failure_report()  # the terminal, the MCP server, the Diagnoser
    assert result.summary().endswith(LINE)  # the evidence line: the gate's reason, the pull request, --json
    report = _criterion_row(CID, "d", [], judged)
    assert "Its other replay failed differently" in report and "GET /api/expenses 503 after 20.9 s" in report
    assert result.model_dump()["other_replay"].startswith("failed differently: ")
    assert LINE in fix_prompt([Failure(title="t", check=CHECK, result=result)])


def test_a_later_verdict_replaces_the_earlier_one_in_what_sums_the_checks_up_too() -> None:
    """`result.json` holds a reason and a list of failures beside the rows: they must not name a failure that is gone."""

    def row(cid: str, result: CheckResult) -> CriterionResult:
        result.criterion_id = cid
        return CriterionResult(criterion_id=cid, description="d", passed=result.passed, evidence=result.summary(), method="assertion", check_result=result)

    old, other = row("lists", _judged(False, actual="an empty page", server_trouble=[STALL])), row("adds", _not_found(1))
    verification = VerificationResult(
        passed=False,
        confidence=1.0,
        criteria_results=[old, other],
        evidence=["HTTP Status: 200"],
        failures=[r.check_result.failure_report() for r in (old, other) if r.check_result],
        reason=f"[lists] {old.evidence}; [adds] {other.evidence}",
        summary="0/2 proven in browser (1 blocked)",
    )
    put_verdicts(verification, {"lists": row("lists", _judged(False, actual="the wrong list"))})
    said = verification.model_dump_json()
    assert "an empty page" not in said and STALL not in said and "the wrong list" in verification.reason
    assert [line.split("]")[0] for line in sorted(verification.failures)] == ["[adds", "[lists"] and not verification.passed

    put_verdicts(verification, {"lists": row("lists", _judged(True)), "adds": row("adds", _judged(True))})
    assert verification.passed and verification.failures == [] and verification.reason == "All acceptance criteria satisfied."
    assert verification.summary == "2/2 proven in browser" and len(verification.evidence) == 3

    judged = CriterionResult(criterion_id="nice", description="d", passed=True, evidence="ok", method="judgment")
    refused = VerificationResult(passed=False, criteria_results=[old, judged], failures=["[lists] gone"], reason="not what was asked")
    put_verdicts(refused, {"lists": row("lists", _judged(True))})
    assert not refused.passed and refused.reason == "Acceptance criteria not met."  # a pass of one check is no answer to that


def test_the_terminal_shows_what_failed_before_what_the_page_offered() -> None:
    """`contexer verify` prints the first lines of the report: the page's controls came first and filled them."""
    result = _no_effect(server_trouble=[STALL], ui_at_failure="\n".join(f'- button "{n}"' for n in range(30)))
    lines = result.failure_report().splitlines()

    assert any("actual:" in line for line in lines[1:10]) and any(STALL in line for line in lines[1:10])
    assert "  the page offered instead:" in lines


def test_a_failure_says_what_the_apps_server_did_and_what_was_sent_to_it() -> None:
    result = _no_effect(server_trouble=[STALL], network_errors=["GET /api/expenses 503", "GET /api/loans 500"], writes=["POST /api/loans 200"])
    prompt = repair_prompt(run_result({CID: result}).contracts[0].contract, run_result({CID: result}), repeated=[], reverted_from=None)

    assert f"  request: {STALL}" in prompt and "  request: GET /api/loans 500" in prompt
    assert "  request: GET /api/expenses 503\n" not in prompt  # the same request, said once
    assert "  sent to the app: POST /api/loans 200" in prompt
    seen = _seen(result)
    assert seen.count("GET /api/expenses 503") == 1 and seen.count("GET /api/loans 500") == 1 and "POST /api/loans 200" in seen
    # None of it is a reason a check fails, so none of it is in what is compared from attempt to attempt.
    assert signatures(run_result({CID: result})) == signatures(run_result({CID: _no_effect()}))


def test_a_request_that_hangs_while_others_are_answered_is_told_and_counts_for_nothing() -> None:
    result = _judged(False, True, unanswered=[WAITS])
    prompt = repair_prompt(run_result({CID: result}).contracts[0].contract, run_result({CID: result}), repeated=[], reverted_from=None)
    judged = CriterionResult(criterion_id=CID, description="d", passed=False, method="assertion", check_result=result, evidence=result.summary())

    for told in (prompt, result.failure_report(), _seen(result), _criterion_row(CID, "d", [], judged)):
        assert told.count(WAITS) == 1
    assert not result.server_failed() and not result.server_trouble and result.reached() == _judged(False, True).reached()
    assert signatures(run_result({CID: result})) == signatures(run_result({CID: _judged(False, True)}))


def test_what_the_other_replay_saw_and_the_requests_are_masked() -> None:
    secret = "sk-or-v1-" + "a1b2c3d4" * 6
    result = _judged(False, server_trouble=[f"GET /reset/{secret} 500"], unanswered=[f"GET /{secret} x"], writes=[f"POST /reset/{secret} 200"])
    result.other_replay = f"failed differently: {secret}"

    masked = result.masked(lambda text: text.replace(secret, "[hidden]"))

    assert secret not in masked.model_dump_json()


def test_a_long_other_failure_is_cut_and_keeps_its_requests() -> None:
    result = _judged(False, True)
    result.beside(_judged(False, False, actual="x" * 2000, server_trouble=[STALL]))

    assert len(result.other_line()) < 480 and result.other_line().endswith(f"({STALL})")


# -- the requests of a check -------------------------------------------------------------------------------------------------

APP = "http://localhost:3000/"


class _Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def _log(**more: Any) -> tuple[RequestLog, _Clock]:
    clock = _Clock()
    return RequestLog(APP, more.pop("mode", "own-5xx"), slow_after=3.0, unanswered_after=2.0, clock=clock), clock


def _request(path: str, method: str = "GET", kind: str = "fetch", host: str = "http://localhost:3000") -> Any:
    return SimpleNamespace(url=host + path, method=method, resource_type=kind)


def _ask(log: RequestLog, clock: _Clock, request: Any, status: int, seconds: float = 0.1) -> None:
    log.sent(request)
    clock.now += seconds
    log.answered(request, status)


def test_a_request_with_no_answer_or_a_slow_one_is_noted_without_its_query() -> None:
    log, clock = _log()
    _ask(log, clock, _request("/api/quick"), 200)
    _ask(log, clock, _request("/api/slow?token=abc"), 200, seconds=8.2)
    _ask(log, clock, _request("/api/expenses"), 503, seconds=20.93)
    _ask(log, clock, _request("/api/boom"), 500)
    log.sent(_request("/api/never?key=abc"))
    clock.now += 7.0
    log.sent(_request("/api/just-now"))

    # The one that says the code broke comes before the ones that waited, so that a reader who is shown two sees it.
    assert log.trouble() == ["GET /api/boom 500", "GET /api/expenses 503 after 20.9 s", "GET /api/never no answer after 7.0 s", "GET /api/slow 200 after 8.2 s"]
    assert log.unanswered() == []  # while it waited, the server answered nothing else
    assert log.writes() == []


def test_a_long_poll_is_not_a_server_that_stalls() -> None:
    """The server holds one request open on purpose and answers the ones that are sent meanwhile."""
    log, clock = _log()
    poll, left = _request("/api/updates"), _request("/api/updates?since=1")
    log.sent(poll)
    clock.now += 0.5
    _ask(log, clock, _request("/api/loans"), 200)
    clock.now += 25
    log.answered(poll, 204)  # nothing new: the page asks again
    log.sent(left)
    clock.now += 0.5
    _ask(log, clock, _request("/api/loans", "POST"), 201)
    clock.now += 9
    assert log.trouble() == []

    log.failed(left, "net::ERR_ABORTED")  # the check went to another page
    assert log.trouble() == []
    # Whether it waits on purpose is not known here, so it is said, once, for whoever reads why a check failed.
    assert log.unanswered() == ["GET /api/updates not answered after 10 s, while the server answered others (normal for a long poll)"]


@pytest.mark.parametrize(("path", "kind"), [("/_next/static/chunks/a.js", "script"), ("/api/me", "fetch")])
def test_a_request_that_hangs_is_not_lost_when_a_later_one_is_answered(path: str, kind: str) -> None:
    """One script chunk that is answered after it was enough: then nobody learned why the check failed."""
    log, clock = _log()
    log.sent(_request("/api/loans?key=abc"))
    clock.now += 0.3
    _ask(log, clock, _request(path, kind=kind), 200)
    clock.now += 1
    assert log.unanswered() == []  # it may still be answered in time
    clock.now += 12.6

    assert log.unanswered() == [WAITS] and log.trouble() == []


def test_the_requests_that_hang_are_said_once_each_and_only_a_few() -> None:
    log, clock = _log()
    for n in range(20):
        log.sent(_request(f"/api/{n // 2}"))
    log.sent(_request("/events", kind="eventsource"))
    clock.now += 0.3
    _ask(log, clock, _request("/a.js", kind="script"), 200)
    clock.now += 9

    assert len(log.unanswered()) == MAX_TROUBLE == len(set(log.unanswered())) and "/events" not in " ".join(log.unanswered())


@pytest.mark.parametrize(
    ("path", "status", "seconds", "host"),
    [
        ("/api/loans", None, 0.0, "http://localhost:3000"),  # sent later and not answered either
        ("/api/loans", 200, 8.0, "http://localhost:3000"),  # answered, too late
        ("/api/loans", 500, 0.1, "http://localhost:3000"),
        ("/logo.js", 200, 0.1, "http://localhost:5173"),  # the front end answers, the API behind the page does not
        ("/collect", 200, 0.1, "https://analytics.example"),
    ],
)
def test_a_server_that_answers_nothing_else_in_time_does_stall(path: str, status: int | None, seconds: float, host: str) -> None:
    log, clock = _log()
    log.sent(_request("/api/expenses"))
    clock.now += 1
    other = _request(path, host=host)
    log.sent(other)
    clock.now += seconds
    if status is not None:
        log.answered(other, status)
    clock.now += 10

    assert [said for said in log.trouble() if said.startswith("GET /api/expenses no answer after ")]


def test_an_answer_in_time_after_a_stall_does_not_undo_it() -> None:
    """The live run: 20.9 s with nothing, then the server answers again. What it answered since says nothing of then."""
    log, clock = _log()
    _ask(log, clock, _request("/api/expenses"), 503, seconds=20.9)
    _ask(log, clock, _request("/api/slow"), 200, seconds=8.2)
    _ask(log, clock, _request("/api/loans"), 200)

    assert log.trouble() == [STALL, "GET /api/slow 200 after 8.2 s"]


def test_a_server_error_and_a_server_that_is_gone_stay_trouble_whatever_else_is_answered() -> None:
    log, clock = _log()
    boom, gone = _request("/api/boom"), _request("/api/gone")
    log.sent(boom)
    log.sent(gone)
    clock.now += 0.5
    _ask(log, clock, _request("/api/loans"), 200)
    clock.now += 5
    log.answered(boom, 500)
    log.failed(gone, "net::ERR_EMPTY_RESPONSE")

    assert sorted(log.trouble()) == ["GET /api/boom 500 after 5.6 s", "GET /api/gone failed (net::ERR_EMPTY_RESPONSE)"]


def test_the_status_of_a_write_is_noted_whatever_it_is() -> None:
    log, clock = _log()
    _ask(log, clock, _request("/api/loans?x=1", "POST"), 201)
    _ask(log, clock, _request("/api/loans/3", "DELETE"), 404)
    left = _request("/api/loans/4", "PUT")
    log.sent(left)
    log.failed(left, "net::ERR_ABORTED")  # the check opened the next page before the app had answered
    log.sent(_request("/api/loans/5", "PATCH"))

    assert log.writes() == ["POST /api/loans 201", "DELETE /api/loans/3 404", "PUT /api/loans/4 cancelled before an answer", "PATCH /api/loans/5 not answered yet"]
    assert log.trouble() == []


def test_only_the_apps_own_server_counts_and_not_what_a_browser_waits_for_by_itself() -> None:
    log, clock = _log()
    _ask(log, clock, _request("/collect", "POST", host="https://analytics.example"), 500, seconds=9)
    _ask(log, clock, _request("/dashboard", kind="document"), 200, seconds=9)  # a dev server compiling the page: `goto` waits for it
    log.sent(_request("/events", kind="eventsource"))  # open for as long as the page is
    log.sent(_request("/logo.png", kind="image"))
    clock.now += 30

    assert log.trouble() == [] and log.writes() == []

    log.sent(_request("/dashboard", kind="document"))
    clock.now += 15
    assert log.trouble() == ["GET /dashboard no answer after 15.0 s"]


@pytest.mark.parametrize(
    ("failure", "noted"),
    [("net::ERR_CONNECTION_REFUSED", True), ("net::ERR_EMPTY_RESPONSE", True), ("net::ERR_ABORTED", False), ("net::ERR_FAILED", False)],
)
def test_a_server_that_went_away_is_trouble_and_a_refusal_of_the_browser_is_not(failure: str, noted: bool) -> None:
    log, _clock = _log()
    request = _request("/api/x")
    log.sent(request)
    log.failed(request, failure)

    assert log.trouble() == ([f"GET /api/x failed ({failure})"] if noted else [])


def test_a_project_that_counts_no_request_gets_no_trouble_from_an_answer() -> None:
    log, clock = _log(mode="off")
    _ask(log, clock, _request("/api/boom"), 500)
    log.sent(_request("/api/never"))
    clock.now += 5

    assert log.trouble() == ["GET /api/never no answer after 5.0 s"]


def test_a_request_step_that_is_answered_5xx_or_not_at_all_is_trouble_too() -> None:
    log, _clock = _log()
    log.asked("GET", "/api/health?x=1", 200)
    log.asked("POST", "/api/loans", 500)
    log.asked("GET", "/api/hang", None)

    assert log.trouble() == ["POST /api/loans 500", "GET /api/hang no answer"]
    assert log.writes() == ["POST /api/loans 500"]


def test_what_is_kept_is_limited_in_number_and_length() -> None:
    log, clock = _log()
    for n in range(40):
        _ask(log, clock, _request(f"/api/{n}"), 500)
        _ask(log, clock, _request(f"/api/{n}/{'x' * 500}", "POST"), 200)

    assert len(log.trouble()) == MAX_TROUBLE and len(log.writes()) == MAX_WRITES
    assert log.writes()[-1].startswith("POST /api/39/")  # the last writes are the ones nearest to the failure
    assert all(len(said) < 160 for said in log.writes())


# -- in a real browser ---------------------------------------------------------------------------------------------------------

PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1>
<button onclick="fetch('/api/loans?draft=1', {method: 'POST'})">Save</button>
<div id="root">loading</div>
<script>
fetch('/api/expenses').then((r) => r.ok ? r.text() : 'none').then(() => {
  document.getElementById('root').innerHTML = '<button id="edit">Edit</button><button>Save profile</button>';
  document.getElementById('edit').onclick = (e) => { e.target.textContent = 'Editing'; };
});
</script>"""


class _Loans(http.server.BaseHTTPRequestHandler):
    """Answers the page at once. ``stalls`` is how long `/api/expenses` waits, by the visit of the page it belongs to."""

    stalls: list[float] = []
    visits = itertools.count()

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path != "/api/expenses":
            return self._send(200, PAGE.encode(), "text/html")
        visit = next(type(self).visits)
        wait = type(self).stalls[visit] if visit < len(type(self).stalls) else 0.0
        time.sleep(wait)
        try:
            self._send(503 if wait else 200, b"[]", "application/json")
        except OSError:  # the browser left
            pass

    def do_POST(self) -> None:
        self._send(200, b"{}", "application/json")

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def loans() -> Iterator[Any]:
    """Starts the app with the given stalls, one for each visit of its page."""
    servers: list[http.server.ThreadingHTTPServer] = []

    def start(*stalls: float) -> str:
        handler = type("_App", (_Loans,), {"stalls": list(stalls), "visits": itertools.count()})
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}/"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _browser() -> CheckRunner:
    return CheckRunner(action_timeout=1.5, expect_timeout=0.5)


EDITS = Check.model_validate(
    {
        "steps": [{"action": "click", "target": {"css": "#edit"}}],
        "expect": [{"kind": "visible", "target": {"role": "button", "name": "Edited"}}],
    }
)


@pytest.mark.anyio
async def test_a_page_that_fails_an_expectation_first_and_stalls_second_keeps_both(loans: Any) -> None:
    [result] = await _browser().run(loans(0.0, 3.0), [("edits", EDITS)])

    assert not result.passed and result.got_to == len(EDITS.steps) + 2 and result.server_trouble == []
    assert 'button "Edited" is visible' in result.summary()
    assert "failed differently" in result.other_replay and "step 1" in result.other_replay
    assert "GET /api/expenses" in result.other_replay


@pytest.mark.anyio
async def test_a_page_that_stalls_first_and_fails_an_expectation_second_is_judged_the_same(loans: Any) -> None:
    [result] = await _browser().run(loans(3.0, 0.0), [("edits", EDITS)])

    assert not result.passed and result.got_to == len(EDITS.steps) + 2
    assert "GET /api/expenses" in result.other_replay and result.server_trouble == []


@pytest.mark.anyio
@pytest.mark.parametrize("saves", [False, True], ids=["nothing else is asked", "a write is answered meanwhile"])
async def test_a_stalled_request_and_a_write_are_evidence_and_fail_nothing(loans: Any, saves: bool) -> None:
    save = [{"action": "click", "target": {"role": "button", "name": "Save"}}] if saves else []
    check = Check.model_validate(
        {
            "steps": [*save, {"action": "wait", "value": "900"}],
            "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Loans"}}, {"kind": "no_errors"}],
        }
    )
    [result] = await _browser().run(loans(4.0), [("saves", check)])

    assert result.passed and not result.flaky
    if saves:  # a server that answers the write is not one that stalls: the list may be a long poll
        assert result.writes == ["POST /api/loans 200"] and result.server_trouble == []
    else:
        assert len(result.server_trouble) == 1 and result.server_trouble[0].startswith("GET /api/expenses no answer after ")


def test_a_one_time_link_is_in_none_of_the_three_lists() -> None:
    """They stand in a report, in `result.json` and in a prompt: who reads one could open the link."""
    log, clock = _log()
    _ask(log, clock, _request("/reset/k3y-one", "POST"), 500)
    _ask(log, clock, _request("/reset/k3y-two", "POST"), 500)
    log.asked("POST", "/invite/k3y-three", 200)
    log.sent(_request("/magic/k3y-four"))
    clock.now += 1
    _ask(log, clock, _request("/api/notes"), 200)
    clock.now += 4
    assert log.trouble() == ["POST /reset/… 500"]
    assert log.writes() == ["POST /reset/… 500 (2 times)", "POST /invite/… 200"]
    [hangs] = log.unanswered()
    assert hangs.startswith("GET /magic/… not answered after 5 s")
