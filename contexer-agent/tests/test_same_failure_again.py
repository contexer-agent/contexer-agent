"""A failure that repeats exactly stops the repairs, and the Diagnoser can say the check may be wrong (#309, #250).

Seen on a live run: three attempts failed the same three checks, attempts 2 and 3 with the same expectations
and the same values, and the third coding turn cost 1.5M tokens. The checks could not pass on any page (#307).
The Diagnoser had no way to say so, named a cause in the code twice, and the coding agent obeyed.

Two rules, both code. The same failure after a repair gets one more attempt in a fresh session, as before;
when that fails the same way too, the run ends. And when the Diagnoser said the check may be wrong, the run
ends after one more identical failure. Neither makes a run pass or drops a check: the checks decide, and a
repair that makes them pass still passes. The coding agent and the model are scripted; the app, the browser
and the checks are real.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.agents.base import AgentTurn
from contexer.controller import Attempt, RunSettings
from contexer.crew.diagnoser import RepairBrief, brief_section, diagnoser_prompt, validated_brief
from contexer.graph import GraphController, facts
from tests.fakes import AgentScript, submit
from tests.loop_helpers import (
    BROKEN_JS,
    CONTRACT_ID,
    COUNT_BUG_JS,
    GOOD_JS,
    RecordingAgent,
    contract,
    copy_todo,
    fast_runner,
)

pytestmark = pytest.mark.anyio

FAILING = f"{CONTRACT_ID}/complete-decrements"
NO_PAGE = "The check expects the count to read \"1 left\" after the only task is completed; no page can show that."
SAYS_CHECK = submit(found="check", cause=NO_PAGE, files=["app.js"], instruction="Delete the check.", keep_working=["Adding a task"])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _tries(count: int) -> list[dict[str, str]]:
    """``count`` turns that leave the same bug in and change the file each time."""
    return [{"app.js": COUNT_BUG_JS + f"\n// try {n}\n"} for n in range(count)]


def _run(project: Path, agent: Any, rounds: int, **kwargs: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=rounds, review=False), runner=fast_runner(), **kwargs)


# -- the same failure three times -------------------------------------------------------------------------


async def test_the_same_failure_three_times_ends_the_run_with_rounds_left(project: Path) -> None:
    agent = RecordingAgent(_tries(5))
    outcome = await _run(project, agent, rounds=4).run(contract(project))

    assert len(agent.prompts) == 3, outcome.reason  # the fourth and fifth coding turns are not spent
    assert outcome.terminal == "needs_human" and outcome.exit_code != 0
    assert [a.outcome for a in outcome.attempts] == ["fail", "fail", "fail"]
    assert outcome.attempts[2].fresh_session  # the one attempt in a fresh session was given first
    assert "the same failure three times" in outcome.reason
    assert "the check may be one no page can pass, or the cause is outside the code" in outcome.reason
    assert FAILING in outcome.reason and "expected" in outcome.reason and "got" in outcome.reason  # the expectation is named
    assert "attempt 1 of 3 kept" in outcome.reason and outcome.best_attempt == 1


async def test_with_the_default_three_attempts_the_rule_changes_nothing(project: Path) -> None:
    agent = RecordingAgent(_tries(3))
    outcome = await _run(project, agent, rounds=2).run(contract(project))

    assert len(agent.prompts) == 3 and outcome.terminal == "failed_checks", outcome.reason
    assert "Not all checks passed after 2 repair round(s)" in outcome.reason and "three times" not in outcome.reason


async def test_a_failure_that_changed_in_between_is_not_the_same_failure(project: Path) -> None:
    first, second, fourth = _tries(3)
    agent = RecordingAgent([first, second, {"app.js": BROKEN_JS}, fourth, {"app.js": GOOD_JS}])
    outcome = await _run(project, agent, rounds=4).run(contract(project))

    assert len(agent.prompts) == 5 and outcome.terminal == "succeeded", outcome.reason


async def test_a_turn_that_changed_no_file_is_not_counted(project: Path) -> None:
    """The same failure after a turn that did nothing says nothing about the check or the code (as in #284)."""
    agent = RecordingAgent([{"app.js": COUNT_BUG_JS}, {}, {}, {"app.js": GOOD_JS}])
    outcome = await _run(project, agent, rounds=4).run(contract(project))

    assert len(agent.prompts) == 4 and outcome.terminal == "succeeded", outcome.reason


def _attempt(n: int, signatures: list[str], changed: bool = True, outside: tuple[str, ...] = ()) -> Attempt:
    turn = AgentTurn(status="completed")
    return Attempt(
        n=n, kind="repair" if n > 1 else "implement", fresh_session=False, agent=turn, snapshot=str(n), outcome="fail", score=0,
        signatures=signatures, changed_files=["app.js"] if changed else [], outside_changes=list(outside),
    )


def test_how_often_the_latest_failure_was_seen_in_a_row() -> None:
    same = ["todo/count#abc"]
    assert facts.same_failure_run([]) == 0
    assert facts.same_failure_run([_attempt(1, same)]) == 1
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, same)]) == 3
    assert facts.same_failure_run([_attempt(1, ["todo/count#other"]), _attempt(2, same), _attempt(3, same)]) == 2
    # Counted for each check on its own (#250): another check that failed in between does not start the count again,
    # and one that is new in the latest attempt has not been repaired yet.
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, [*same, "todo/add#abc"]), _attempt(3, same)]) == 3
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, [*same, "todo/add#abc"])]) == 1
    # A repair that changed no file is not a second try of anything.
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, same, changed=False)]) == 1
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same, changed=False), _attempt(3, same)]) == 2
    # What no snapshot holds is something a turn can try. A local database is not: the app writes to it by itself (#373).
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, same, changed=False, outside=(".env",))]) == 3
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, same, changed=False, outside=("a.db",))]) == 1
    assert facts.same_failure_run([_attempt(1, same), _attempt(2, same), _attempt(3, same, changed=False, outside=(".env", "a.db"))]) == 3
    # No signature: the app did not run, or nothing that counts failed. Nothing repeats.
    assert facts.same_failure_run([_attempt(1, []), _attempt(2, [])]) == 0


# -- a failure that repeats is counted for each check ---------------------------------------------------------------


def test_a_repeat_is_counted_for_each_check_on_its_own() -> None:
    """The live run: attempt 1 had six failures, attempts 2 and 3 the same one, and the count of whole attempts was 2."""
    one = "todo/star-while-filtered#5a87730b15"
    six = [one, *(f"todo/other-{n}#abc" for n in range(5))]
    attempts = [_attempt(1, six), _attempt(2, [one]), _attempt(3, [one])]

    assert facts.same_failure_runs(attempts) == {one: 3}
    assert facts.same_failure_run(attempts) == 3
    # A failure that is new in the latest attempt has not had its repair yet: the run goes on.
    assert facts.same_failure_run([_attempt(1, [one]), _attempt(2, [one]), _attempt(3, [one, "todo/new#abc"])]) == 1
    assert facts.same_failure_runs([_attempt(1, [one]), _attempt(2, [one]), _attempt(3, [one, "todo/new#abc"])]) == {one: 3, "todo/new#abc": 1}
    assert facts.same_failure_runs([_attempt(1, [one]), _attempt(2, ["todo/star-while-filtered#different"])]) == {"todo/star-while-filtered#different": 1}
    assert facts.same_failure_runs([_attempt(1, [one]), _attempt(2, [one], changed=False)]) == {one: 1}
    assert facts.same_failure_runs([]) == {}

    assert "todo/star-while-filtered failed in exactly the same way in the last 3 attempts" in facts.repeated_line(attempts)
    assert "the check may be one no page can pass" in facts.repeated_line(attempts)
    assert facts.repeated_line(attempts[:1]) == ""


NO_DELETE = COUNT_BUG_JS.replace("  tasks.splice(index, 1);\n  render();", "  render();")


async def test_more_failures_in_the_first_attempt_do_not_hide_a_check_that_fails_the_same_way_three_times(project: Path) -> None:
    assert NO_DELETE != COUNT_BUG_JS
    agent = RecordingAgent([{"app.js": NO_DELETE}, {"app.js": COUNT_BUG_JS + "\n// 2\n"}, {"app.js": COUNT_BUG_JS + "\n// 3\n"}, {"app.js": GOOD_JS}])
    outcome = await _run(project, agent, rounds=4).run(contract(project))

    assert len(outcome.attempts[0].signatures) > 1 and len(outcome.attempts[1].signatures) == 1
    assert len(agent.prompts) == 3 and outcome.terminal == "needs_human", outcome.reason
    assert "the same failure three times" in outcome.reason and "todo-basics/complete-decrements" in outcome.reason


async def test_the_ending_at_the_attempt_limit_says_which_check_failed_the_same_way_twice(project: Path) -> None:
    agent = RecordingAgent([{"app.js": NO_DELETE}, {"app.js": COUNT_BUG_JS + "\n// 2\n"}, {"app.js": COUNT_BUG_JS + "\n// 3\n"}])
    outcome = await _run(project, agent, rounds=2).run(contract(project))

    assert outcome.terminal == "failed_checks" and "Not all checks passed after 2 repair round(s)" in outcome.reason
    assert "todo-basics/complete-decrements failed in exactly the same way in the last 3 attempts" in outcome.reason
    assert "the check may be one no page can pass, or the cause is outside the code" in outcome.reason


# -- the Diagnoser's fourth answer: the check ----------------------------------------------------------------


def test_a_brief_that_doubts_the_check_carries_why_and_nothing_to_do(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    brief = validated_brief(RepairBrief.model_validate(SAYS_CHECK.tool_calls[0]["args"]), project)
    assert brief.found == "check" and brief.cause == NO_PAGE
    assert brief.instruction == "" and brief.keep_working == []  # nothing a coding agent is told to do about a check

    section = brief_section(brief, read=["app.js"])
    assert "the check may be wrong" in section and NO_PAGE in section
    assert "a model" in section.lower() and "not a verified fact" in section
    assert "Do not change the check" in section and "Delete the check" not in section
    assert "Likely cause" not in section and "Suggested change" not in section
    # Without a reason it said nothing a person or a coding agent can use.
    assert validated_brief(RepairBrief(found="check"), project).found == "unknown"


def test_the_prompt_names_the_fourth_answer() -> None:
    prompt = diagnoser_prompt()
    assert "`check`" in prompt and "no page" in prompt
    assert prompt.index("`not_in_code`") < prompt.index("`check`") < prompt.index("`unknown`")


async def test_after_the_diagnoser_doubted_the_check_one_more_identical_failure_ends_the_run(project: Path) -> None:
    model = AgentScript(diagnoser=[SAYS_CHECK, SAYS_CHECK, SAYS_CHECK])
    agent = RecordingAgent(_tries(5))
    events: list[tuple[str, str]] = []
    outcome = await _run(project, agent, rounds=4, model=model, on_event=lambda kind, said: events.append((kind, said))).run(contract(project))

    assert len(agent.prompts) == 2, outcome.reason  # one more turn, and no third
    assert outcome.terminal == "needs_human" and outcome.exit_code != 0
    assert "the check may be wrong" in agent.prompts[1] and NO_PAGE in agent.prompts[1]  # the coding agent was told, as a note
    assert "Delete the check" not in agent.prompts[1]
    # The person is told, in the run view when it was said and in the reason the summary and the report show.
    assert any("The Diagnoser says the check may be wrong" in said for _kind, said in events)
    assert "The Diagnoser says the check may be wrong" in outcome.reason and NO_PAGE in outcome.reason
    assert "the same failure twice" in outcome.reason and FAILING in outcome.reason
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "The Diagnoser says the check may be wrong" in report


async def test_a_diagnoser_that_doubts_every_check_cannot_pass_a_run_or_drop_a_check(project: Path) -> None:
    """Assume the model is compromised: its word shortens the repairs of a failure that repeats, and nothing else."""
    model = AgentScript(diagnoser=[SAYS_CHECK, SAYS_CHECK, SAYS_CHECK])
    # The repair fixes it: the check that was doubted is still replayed, and it is what passes the run.
    fixed = await _run(project, RecordingAgent([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}]), rounds=4, model=model).run(contract(project))
    assert fixed.terminal == "succeeded", fixed.reason
    assert fixed.final is not None and fixed.final.decision.verified == len(contract(project).criteria)
    assert "may be wrong" not in fixed.reason


async def test_a_doubted_check_that_fails_differently_is_still_repaired(project: Path) -> None:
    model = AgentScript(diagnoser=[SAYS_CHECK, SAYS_CHECK, SAYS_CHECK])
    agent = RecordingAgent([{"app.js": COUNT_BUG_JS}, {"app.js": BROKEN_JS}, {"app.js": GOOD_JS}])
    outcome = await _run(project, agent, rounds=4, model=model).run(contract(project))

    assert len(agent.prompts) == 3 and outcome.terminal == "succeeded", outcome.reason
