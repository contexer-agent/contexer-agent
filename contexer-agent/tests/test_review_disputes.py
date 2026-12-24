"""A run whose checks passed while its own review says a sentence of the goal is not met says so (#314).

Seen on a real app (2026-12-21): all 13 checks passed, the Reviewer wrote in seconds which sentence of the
goal the code does not do, and it was right. The run ended "Succeeded", the pull request opened "13 checks
proven in a real browser", and the note was at character 8,836 of 9,917.

A model's note is still no proof and fails no run: the checks' verdict stands. What changes is what is said
beside it: the headline, ``run.json``, ``result.json`` and the first line of the pull request.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.cli.run_cli import _render
from contexer.controller import RunSettings
from contexer.controller.models import RunOutcome
from contexer.crew.reviewer import ReviewNote, dispute_line, disputing_note, holds_pull_request
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController
from tests.fakes import AgentScript, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner
from tests.test_review_goal_sentence import NOTE, PAGE, SENTENCE

pytestmark = pytest.mark.anyio

# -- 3: which note disputes a success -------------------------------------------------------------------------


def _note(**over: Any) -> ReviewNote:
    note: dict[str, Any] = {
        "file": PAGE, "line": 486, "severity": "high", "category": "logic", "explanation": NOTE["explanation"],
        "source": "reviewer", "goal_says": SENTENCE,
    }  # fmt: skip
    return ReviewNote.model_validate({**note, **over})


def test_a_high_note_that_quotes_the_goal_and_nothing_answered_disputes_the_success() -> None:
    assert disputing_note([_note()]) == _note()
    assert dispute_line([_note()]) == f"Checks passed; the review disputes: «{SENTENCE}»"


@pytest.mark.parametrize(
    "over",
    [
        {"severity": "medium"},  # lowered, or handed in lower: advice
        {"goal_says": ""},  # security and weakened tests are high without a sentence: they hold the pull request, as before
        {"source": "scan", "backed": True},  # a program's note is a fact, and has its own row
        {"proof": {"file": "a.test.js", "code": "c", "quote": "q", "status": "passed"}},  # its own test did not support it
        {"proof": {"file": "a.test.js", "code": "c", "quote": "q", "status": "set_aside"}},
    ],
    ids=["medium", "no sentence", "a program's", "test passed", "test set aside"],
)
def test_other_notes_dispute_nothing(over: dict[str, Any]) -> None:
    assert disputing_note([_note(**over)]) is None and dispute_line([_note(**over)]) == ""


def test_no_notes_dispute_nothing() -> None:
    assert disputing_note([]) is None and dispute_line([]) == ""


# -- 3: what a run says ---------------------------------------------------------------------------------------


def _todo_note(project: Path, **over: Any) -> dict[str, Any]:
    goal = contract(project).goal
    note = {
        "file": "app.js", "line": 3, "quote": "const tasks = [];", "goal_says": goal, "severity": "high", "category": "logic",
        "explanation": "The count leaves out the done ones.",
    }  # fmt: skip
    return {**note, **over}


async def _run(project: Path, *notes: dict[str, Any]) -> RunOutcome:
    model = AgentScript(reviewer=[submit(notes=list(notes))])
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}])
    return await GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner(), model=model).run(contract(project))


def _summary(outcome: RunOutcome) -> str:
    console = Console(record=True, width=300, force_terminal=False, color_system=None)
    _render(console, outcome)
    return console.export_text()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    return copy_todo(tmp_path)


async def test_a_disputed_success_is_said_in_the_headline_the_records_and_the_first_line_of_the_pull_request(project: Path) -> None:
    outcome = await _run(project, _todo_note(project))
    goal = contract(project).goal
    line = f"Checks passed; the review disputes: «{goal}»"

    # The checks' verdict stands: only a check that ran is proof, and a model's note is none.
    assert outcome.terminal == "succeeded" and outcome.exit_code == 0
    assert outcome.final is not None and outcome.final.decision.outcome == "pass"
    assert outcome.disputed == goal
    said = _summary(outcome)
    headline = next(row for row in said.splitlines() if row.strip())
    assert line in headline and "Succeeded" not in headline
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["disputed"] == goal and saved["terminal"] == "succeeded"
    result = json.loads((Path(outcome.run_dir) / "result.json").read_text(encoding="utf-8"))
    assert result["agent_run"]["disputed"] == goal
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "the review disputes" in report
    body = pull_request_body(outcome, contract(project))
    assert body.splitlines()[0].startswith("⚠️ **Checks passed; the review disputes:**") and goal in body.splitlines()[0]
    assert "proven in a real browser" in body  # still said, after the dispute
    assert holds_pull_request(outcome.review)  # so the pull request stays a draft


async def test_a_run_with_no_notes_says_what_it_said_before(project: Path) -> None:
    outcome = await _run(project)

    assert outcome.terminal == "succeeded" and outcome.disputed == "" and outcome.review == []
    headline = next(row for row in _summary(outcome).splitlines() if row.strip())
    assert "Succeeded · Every check proven in the browser." in headline
    assert "disputes" not in _summary(outcome)
    body = pull_request_body(outcome, contract(project))
    assert body.splitlines()[0] == f"✅ **All {outcome.final.decision.verified} checks proven in a real browser.**"  # type: ignore[union-attr]
    assert "disputes" not in body
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["disputed"] == ""


async def test_a_note_that_quotes_nothing_the_goal_says_disputes_nothing_and_is_named_to_be_read(project: Path) -> None:
    outcome = await _run(project, _todo_note(project, goal_says="The count is always right, whatever happens."))

    assert outcome.terminal == "succeeded" and outcome.disputed == ""
    [note] = outcome.review
    assert note.severity == "medium"  # lowered, as before
    assert "disputes" not in _summary(outcome)
    assert outcome.read_first == ["app.js:3, a model's reading: The count leaves out the done ones"]  # (#355)
    assert f"Checks passed · read 1 thing before merging: {outcome.read_first[0]}" in _summary(outcome)
