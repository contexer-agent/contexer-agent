"""What a repair prompt holds, and how long it is (issue 241, step 6).

The failing checks, for each what was expected against what the browser saw, and what must keep working as a
short list of names. Not the text of the checks that pass, not the same error under every check that showed
it, not a server log that says nothing. A continued session is not told the job again; a fresh one is, with
only the checks that do not pass spelled out. The cases here are the ones the sizes in
``docs/production/cost.md`` §8 are measured on.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from contexer.appserver import devserver, services
from contexer.appserver.detect import StartPlan
from contexer.config.project import ServiceSettings
from contexer.contract import Contract, ContractStore
from contexer.controller.prompts import (
    OBSERVED_RULE,
    RULES,
    failure_report,
    implement_prompt,
    masked_for_agent,
    repair_prompt,
)
from contexer.crew.diagnoser import (
    MODEL_WRITTEN_NOTE,
    Evidence,
    RepairBrief,
    Tried,
    brief_section,
    tried_for_fresh_session,
)
from contexer.crew.untrusted import KEEP_THE_GOAL
from contexer.gate.models import ContractOutcome, GateDecision, RunResult
from contexer.verification.checks import MASK, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from tests.loop_helpers import CONTRACT_ID, FIXTURE

COUNT = 'text of [data-testid="remaining-count"] equals "1 left"'
QUIET_LOG = "\n".join(
    ["Serving ./ at http://127.0.0.1:5173", *[f"GET /{name} 200 {n} ms" for n, name in enumerate(["", "app.js", "style.css"] * 5, 1)]]
)
FAILING_LOG = QUIET_LOG + "\nTypeError: Cannot read properties of undefined (reading 'done')\n    at render (app.js:41:17)\nGET /api/tasks 500 3 ms"
PAGE = "\n".join(
    [
        'heading "Todo" [level=1]',
        'textbox "New task" [placeholder="What needs doing?"]',
        'button "Add task"',
        'list "Tasks"',
        'status [data-testid="remaining-count"]: 0 left',
        'link "About"',
        'button "Clear completed"',
        'contentinfo: Made with care',
    ]
)
ERROR = "ReferenceError: remaining is not defined\n    at render (http://127.0.0.1:5173/app.js:38:5)\n    at add (http://127.0.0.1:5173/app.js:22:3)"
BRIEF = RepairBrief(
    cause="remaining() in app.js counts every task in the list, the completed ones too, so checking a task off leaves the count where it was.",
    files=["app.js"],
    instruction="In remaining(), count only the tasks whose done flag is false, and call render() after the checkbox handler flips it.",
)


def todo() -> Contract:
    return ContractStore(FIXTURE / "app").load(CONTRACT_ID)


def _refuted(check_id: str) -> CheckResult:
    outcome = ExpectationOutcome(description=COUNT, passed=False, actual="2 left")
    return CheckResult(criterion_id=check_id, passed=False, outcomes=[outcome])


def _blocked(check_id: str, step: str) -> CheckResult:
    return CheckResult(
        criterion_id=check_id, passed=False, blocked=True, ui_at_failure=PAGE, page_errors=[ERROR], console_errors=[ERROR],
        failed_step=f"step 2 '{step}' (Locator.click: Timeout 1500ms exceeded.)",
    )  # fmt: skip


def run_result(failed: dict[str, CheckResult], *, log: str = QUIET_LOG, ran: bool = True) -> RunResult:
    """A replay of the todo contract in which the checks in ``failed`` did not pass and the others did."""
    contract = todo()
    results = [
        CriterionResult(
            criterion_id=c.id, description=c.description, passed=c.id not in failed, method="assertion", check_result=failed.get(c.id)
        )
        for c in contract.criteria
    ]
    verification = VerificationResult(passed=not failed, criteria_results=results) if ran else None
    decision = GateDecision(outcome="fail" if ran else "error", refuted=len(failed), verified=len(results) - len(failed))
    return RunResult(
        run_id="r", project_dir=".", started_at="2026-12-10T00:00:00Z", decision=decision, server_log_tail=log,
        contracts=[ContractOutcome(contract=contract, verification=verification)],
    )  # fmt: skip


def one_refuted() -> RunResult:
    return run_result({"complete-decrements": _refuted("complete-decrements")})


def three_blocked() -> RunResult:
    click = 'click button "Add"'
    return run_result({name: _blocked(name, click) for name in ("add-shows-task", "empty-not-added", "count-tracks-adds")})


def _prompt(result: RunResult, *, fresh: bool = False, brief: RepairBrief | None = BRIEF, app_error: str | None = None) -> str:
    prompt = repair_prompt(todo(), result, repeated=[], reverted_from=None, fresh_session=fresh, app_error=app_error)
    section = brief_section(brief)
    return prompt + ("\n\n" + section if section else "")  # as graph/nodes.py: diagnose_node puts them together


# The cases the sizes are measured on: (name, the prompt, its characters before this change at 67f6867).
CASES: list[tuple[str, Callable[[], str], int]] = [
    ("one check refuted, session continued", lambda: _prompt(one_refuted()), 1966),
    ("one check refuted, fresh session", lambda: _prompt(one_refuted(), fresh=True), 5584),
    ("three checks blocked on one page, session continued", lambda: _prompt(three_blocked()), 4035),
    ("three checks blocked on one page, fresh session", lambda: _prompt(three_blocked(), fresh=True), 7653),
    ("a server error in the log, session continued", lambda: _prompt(run_result({"complete-decrements": _refuted("complete-decrements")}, log=FAILING_LOG)), 2083),
]
# What each may hold now, in characters: a longer prompt than this is a regression to look at.
# A fresh session's holds the job, and since #301 the job says how the work is checked: 500 characters more.
# Since #323 every repair holds KEEP_THE_GOAL (200 characters), and the job a line about the disk outside the project.
# And since #350 how a name longer than the text shown is given: 50 more.
# And since #508 where a message stands that answers a press: 150 more.
BUDGETS = [1800, 4600, 3000, 6100, 2300]


# -- what it holds -------------------------------------------------------------------------------------


def test_a_continued_repair_holds_the_failure_and_names_what_passes() -> None:
    prompt = _prompt(one_refuted())

    assert f"[{CONTRACT_ID}/complete-decrements]" in prompt
    assert f"expected: {COUNT}" in prompt and "actual:   2 left" in prompt  # expected against seen
    assert BRIEF.cause in prompt and BRIEF.instruction in prompt and MODEL_WRITTEN_NOTE in prompt
    # What must keep working: the six names, and not a step of any of them.
    for name in ("add-shows-task", "add-clears-input", "empty-not-added", "count-tracks-adds", "delete-removes-right-task", "loads-clean"):
        assert name in prompt
    assert "do:" not in prompt and 'click button "Delete Buy milk"' not in prompt
    # The session has the job already: no goal, no contract, no rules a second time.
    assert "Acceptance checks" not in prompt and RULES not in prompt and "Goal:" not in prompt
    assert OBSERVED_RULE in prompt and '<untrusted source="browser">' in prompt
    assert prompt.rstrip().endswith(BRIEF.instruction)


def test_a_fresh_session_gets_the_job_with_only_the_failing_checks_spelled_out() -> None:
    prompt = _prompt(one_refuted(), fresh=True)

    assert "Goal: Users can add, complete and delete tasks" in prompt and RULES in prompt and "Acceptance checks" in prompt
    assert 'do:     check checkbox "Complete Buy milk"' in prompt  # the failing check, as it is executed
    assert "- [complete-decrements] Completing a task lowers the remaining count" in prompt
    # The checks that pass on the code as it is are named, not spelled out.
    assert 'click button "Delete Buy milk"' not in prompt and "- [loads-clean]" not in prompt
    assert "delete-removes-right-task" in prompt and "loads-clean" in prompt
    assert prompt.index("Acceptance checks") < prompt.index("Earlier attempts did not pass") < prompt.index("expected:")


def test_a_fresh_session_gets_every_check_when_none_could_run() -> None:
    nothing_ran = run_result({}, ran=False)
    prompt = _prompt(nothing_ran, fresh=True, brief=None, app_error="Error: Cannot find module 'express'")

    for criterion in todo().criteria:
        assert f"- [{criterion.id}] {criterion.description}" in prompt
    assert prompt.count("    do: ") == 20 and "Already passing" not in prompt
    assert '<untrusted source="app-start">' in prompt and "Cannot find module 'express'" in prompt


@pytest.mark.parametrize("what", ["the app", "a service"])
@pytest.mark.parametrize("told_by", ["the start", "the result"])
def test_a_port_someone_else_holds_is_not_an_order_to_free_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, told_by: str) -> None:
    """The error tells the person to stop what runs there. A coding agent would read that as its job, and end their server."""
    clock = itertools.count(step=10)
    for module in (devserver, services):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _s: None))
        monkeypatch.setattr(module, "port_taken", lambda _port: True)
    held = (
        devserver.DevServer(StartPlan(argv=["x"], display="npm run dev", port=5199, cwd=tmp_path))
        if what == "the app"
        else services.Service(tmp_path, ServiceSettings(name="worker", start="node worker.js", port=5199))
    )
    with pytest.raises((devserver.DevServerError, services.ServiceError)) as info:
        held.start()
    error = str(info.value)
    assert "Stop what is running on it" in error  # what the person reads

    result = run_result({}, ran=False)
    result.decision.reasons = [f"App did not start: {error}"]
    result.server_log_tail = error  # with no log of its own, the attempt's result holds the error there
    prompt = _prompt(result, brief=None, app_error=error if told_by == "the start" else None)  # a run resumed at the replay has only the result

    assert "port 5199 is held by a program that is not part of this task and must not be stopped" in prompt
    assert "Stop what is running" not in prompt and "already in use" not in prompt


def test_what_the_app_says_about_a_port_is_still_shown() -> None:
    """The app's own words, below Contexer's: two servers of the change on one port are the change's to repair."""
    error = "`npm run dev` exited with code 1 before it was ready\nError: port 5199 is already in use"
    prompt = _prompt(run_result({}, ran=False), brief=None, app_error=error)
    assert "Error: port 5199 is already in use" in prompt and "must not be stopped" not in prompt


def test_what_several_checks_saw_alike_is_said_once() -> None:
    prompt = _prompt(three_blocked(), brief=None)

    for name in ("add-shows-task", "empty-not-added", "count-tracks-adds"):
        assert f"[{CONTRACT_ID}/{name}]" in prompt
    assert prompt.count("could not perform step 2") == 3  # each check's own failed step
    assert prompt.count('button "Add task"') == 1 and prompt.count("the page offered instead:") == 1
    assert prompt.count("ReferenceError: remaining is not defined") == 2  # once as an exception, once as a console line
    assert prompt.count(f"as [{CONTRACT_ID}/add-shows-task]") == 4  # the two later checks point at the first, for the page and the errors


def test_a_check_that_saw_something_else_still_says_it() -> None:
    other = _blocked("count-tracks-adds", 'click button "Add"').model_copy(update={"page_errors": ["TypeError: x is null"], "ui_at_failure": 'button "Save"'})
    result = run_result({"add-shows-task": _blocked("add-shows-task", 'click button "Add"'), "count-tracks-adds": other})
    prompt = _prompt(result, brief=None)

    assert "uncaught exception: TypeError: x is null" in prompt and '    button "Save"' in prompt
    assert prompt.count("the page offered instead:") == 2


def test_a_server_log_is_kept_only_when_it_says_something_went_wrong() -> None:
    quiet = _prompt(one_refuted(), brief=None)
    failing = _prompt(run_result({"complete-decrements": _refuted("complete-decrements")}, log=FAILING_LOG), brief=None)

    assert "Dev server log" not in quiet and "GET /app.js 200" not in quiet
    assert '<untrusted source="server-log">' in failing and "TypeError: Cannot read properties of undefined" in failing
    assert "GET /api/tasks 500" in failing


def test_the_log_is_kept_when_no_check_could_run() -> None:
    """Nothing else says why: a log with no line that looks like an error can still be the only evidence."""
    result = run_result({}, ran=False)
    result.decision.reasons = ["Could not sign in: the sign-in page did not load"]
    prompt = _prompt(result, brief=None)

    assert "No check could run" in prompt and "GET /app.js 200" in prompt


def test_a_long_value_from_the_page_is_cut_and_says_so() -> None:
    whole_page = "Buy milk " * 600
    seen = CheckResult(
        criterion_id="complete-decrements", passed=False, page_errors=["Error: " + "x" * 3000],
        outcomes=[ExpectationOutcome(description=COUNT, passed=False, actual=whole_page)],
    )  # fmt: skip
    prompt = _prompt(run_result({"complete-decrements": seen}), brief=None)

    assert len(prompt) < 2000
    assert "more characters)" in prompt and "actual:   Buy milk Buy milk" in prompt


def test_a_secret_the_page_showed_is_still_masked_and_quoted() -> None:
    secret = "made-up-password-0123456789"
    seen = CheckResult(
        criterion_id="complete-decrements", passed=False,
        outcomes=[ExpectationOutcome(description=COUNT, passed=False, actual=f"2 left {secret}")],
    )  # fmt: skip
    for fresh in (False, True):
        sent = masked_for_agent(_prompt(run_result({"complete-decrements": seen}), fresh=fresh), [secret])
        assert secret not in sent and MASK in sent
        opened = sent.index('<untrusted source="browser">')
        assert opened < sent.index(MASK) < sent.index("</untrusted>", opened)


def test_triage_reads_the_same_failures_without_the_repeats() -> None:
    report = failure_report(three_blocked())
    assert report.count('button "Add task"') == 1 and report.count("could not perform step 2") == 3


# -- what a lead and the earlier leads add (issue 250) ---------------------------------------------------

LEAD_WITH_ITS_LINES = BRIEF.model_copy(
    update={
        "evidence": [Evidence(file="app.js", line=33, quote="const left = tasks.length;")],
        "keep_working": ["Deleting a task still lowers the count", "Adding a task raises the count"],
    }
)
TRIED = [
    Tried(attempt=2, cause=BRIEF.cause, instruction=BRIEF.instruction, changed_files=["app.js"], still_failing=[f"{CONTRACT_ID}/complete-decrements"])
]


def test_a_fresh_session_is_told_what_was_tried_and_a_continued_one_is_not() -> None:
    told = tried_for_fresh_session(TRIED)
    fresh = repair_prompt(todo(), one_refuted(), repeated=[], reverted_from=None, fresh_session=True, tried=told)

    order = ["Earlier attempts did not pass", "The lead after attempt 1", "Attempt 2 changed: app.js", "Here is what Contexer observed", "expected:"]
    assert [fresh.index(part) for part in order] == sorted(fresh.index(part) for part in order)
    assert BRIEF.cause in fresh and f"Still failing: {CONTRACT_ID}/complete-decrements" in fresh
    # The session that is continued has its own memory of the leads: it is not sent them again.
    continued = repair_prompt(todo(), one_refuted(), repeated=[], reverted_from=None, fresh_session=False, tried=told)
    assert "The lead after attempt 1" not in continued and BRIEF.cause not in continued
    # With no earlier lead the sentence is the one it was.
    assert "Earlier attempts did not pass. Here is what Contexer observed on the current code." in _prompt(one_refuted(), fresh=True)


def test_what_a_lead_and_the_earlier_leads_add_to_a_repair_prompt_is_capped() -> None:
    plain = len(brief_section(BRIEF))
    usual = len(brief_section(LEAD_WITH_ITS_LINES)) - plain
    most_brief = BRIEF.model_copy(
        update={
            "evidence": [Evidence(file="src/components/list.js", line=1000 + n, quote="q" * 160) for n in range(5)],
            "keep_working": ["k" * 200] * 8,
        }
    )
    most = len(brief_section(most_brief)) - plain
    long_leads = [Tried(attempt=n, cause="c" * 800, instruction="i" * 1500, changed_files=[f"src/file-{k}.js" for k in range(12)]) for n in range(2, 9)]
    told = len(tried_for_fresh_session(long_leads))

    assert usual <= 350, usual  # one quoted line and two neighbours of the fix
    assert most <= 1300, most  # three quotes and four neighbours, each cut, however many were handed in
    assert told <= 2500, told  # the latest three leads, each cut
    assert len(tried_for_fresh_session(TRIED)) <= 700


def test_every_repair_prompt_says_to_keep_what_the_goal_asks_for() -> None:
    # Seen live: with no check in doubt the sentence was not sent, and a repair renamed the button the goal names (#323).
    from contexer.controller.prompts import restated_prompt
    from contexer.crew.reviewer import ReviewNote, review_repair_prompt

    said = "Do not remove or weaken behaviour the goal asks for."
    prompts = [prompt() for _, prompt, _ in CASES]
    prompts.append(repair_prompt(todo(), one_refuted(), repeated=[], reverted_from=None, app_error="it did not start"))
    prompts.append(repair_prompt(todo(), one_refuted(), repeated=[], reverted_from=None, doubted={f"{CONTRACT_ID}/complete-decrements": "a fact"}))
    prompts.append(restated_prompt(todo(), [], "Count the open ones"))
    prompts.append(review_repair_prompt([ReviewNote(severity="high", explanation="the count is wrong")]))
    for prompt in prompts:
        assert prompt.count(said) == 1 and "aria-label" in prompt


def test_the_job_says_the_disk_outside_the_project_is_not_to_be_searched() -> None:
    assert "do not search the disk outside it" in " ".join(implement_prompt(todo(), None, []).split())


def test_the_diagnoser_is_told_not_to_take_away_what_the_goal_asks_for() -> None:
    from contexer.crew.diagnoser import diagnoser_prompt

    text = diagnoser_prompt()
    assert "removes or weakens what the goal asks for" in text and "aria-label" in text


# -- how long it is ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("case", "budget"), list(zip(CASES, BUDGETS, strict=True)), ids=[name for name, _, _ in CASES])
def test_a_repair_prompt_stays_within_its_size(case: tuple[str, Callable[[], str], int], budget: int) -> None:
    _, prompt, before = case
    assert len(prompt()) <= budget <= before + 50 + len(KEEP_THE_GOAL)  # the one case that did not shrink is the log that says what failed


def test_keeping_the_goals_words_does_not_forbid_an_icon_button_that_was_asked_for() -> None:
    assert "unless the goal or a review note asks for an icon" in KEEP_THE_GOAL
