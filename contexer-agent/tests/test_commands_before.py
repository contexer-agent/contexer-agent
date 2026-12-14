"""A project command that was failing before the change is a note, never a repair turn (#281).

A run on a real app (2026-12-13): attempt 1 passed every check in 1m 58s. The review ran `npm run lint`,
which failed because eslint was not installed, and asked for a repair. That turn took 16 minutes, installed
eslint, rewrote `package-lock.json`, was stopped at its time limit, and was the attempt handed over.

The project's commands are run before the first turn too, and the result is kept. One that failed then is
said to the person and costs no turn; one that passed then and fails now still asks for a repair.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.crew.reviewer import blocking_notes, review
from contexer.graph.routing import EDGES
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo
from tests.test_command_rerun import DIFF, _ended, _graph, _scripted

pytestmark = pytest.mark.anyio

NO_ESLINT = "sh: 1: eslint: not found"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


# -- the review: what a command did before the change decides what its failure is ---------------------------


async def test_a_command_that_failed_before_the_change_is_a_low_note_that_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _scripted(monkeypatch, {"lint": [_ended("failed", name="lint", tail=NO_ESLINT)]})
    result = await review(DIFF, tmp_path, None, lookup=None, commands_before=[_ended("failed", name="lint")])

    [note] = result.notes
    assert note.severity == "low" and note.backed and note.source == "command"
    assert "`npm run lint` fails (exit 1), twice in a row" in note.explanation
    assert "was failing before this change" in note.explanation and "may have failed then" not in note.explanation
    assert note.evidence == NO_ESLINT
    assert blocking_notes(result.notes) == []  # no repair turn is asked for it
    assert [(ran.status, ran.before) for ran in result.commands] == [("failed", "failed")]


async def test_a_command_that_passed_before_and_fails_after_still_asks_for_a_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _scripted(monkeypatch, {"lint": [_ended("failed", name="lint")]})
    result = await review(DIFF, tmp_path, None, lookup=None, commands_before=[_ended("passed", name="lint")])

    [note] = result.notes
    assert note.severity == "medium" and "It passed before this change" in note.explanation
    assert blocking_notes(result.notes) == [note]
    assert result.commands[0].before == "passed"


async def test_a_command_that_was_unstable_before_the_change_asks_for_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _scripted(monkeypatch, {"test": [_ended("failed")]})
    unstable = _ended("passed").model_copy(update={"retried": True, "first_exit_code": 1})
    result = await review(DIFF, tmp_path, None, lookup=None, commands_before=[unstable])

    [note] = result.notes
    assert note.severity == "low" and "failed once before this change" in note.explanation
    assert blocking_notes(result.notes) == [] and result.commands[0].before == "unstable"


@pytest.mark.parametrize("status", ["timed_out", "not_run"])
async def test_a_command_nothing_is_known_about_before_the_change_says_that(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    _scripted(monkeypatch, {"lint": [_ended("failed", name="lint")]})
    result = await review(DIFF, tmp_path, None, lookup=None, commands_before=[_ended(status, name="lint")])

    [note] = result.notes
    assert note.severity == "medium" and "may have failed then too" in note.explanation
    assert "did not finish before the change" in note.explanation or "could not be run before the change" in note.explanation


# -- the run -----------------------------------------------------------------------------------------------


def test_the_commands_are_run_once_before_the_first_turn() -> None:
    assert EDGES["plan"]({"other_ids": []}) == "baseline"  # type: ignore[typeddict-item]
    assert EDGES["plan"]({"other_ids": [], "baseline_commands": []}) == "coder_turn"  # type: ignore[typeddict-item]
    assert EDGES["plan"]({"other_ids": ["earlier"], "baseline": {"ran": True}}) == "baseline"  # type: ignore[typeddict-item]
    assert EDGES["plan"]({"other_ids": ["earlier"], "baseline": {"ran": True}, "baseline_commands": []}) == "coder_turn"  # type: ignore[typeddict-item]


async def test_a_lint_that_failed_before_the_change_ends_the_run_after_attempt_1(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _scripted(monkeypatch, {"lint": [_ended("failed", name="lint", tail=NO_ESLINT)]})
    events: list[tuple[str, str]] = []
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}, {"package.json": "{}\n"}])
    controller, runner = _graph(project, agent, events)
    outcome = await controller.run(contract(project))

    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1 and len(outcome.attempts) == 1, outcome.reason
    assert ran == {"lint": 4}  # twice before the first turn, twice in the review
    assert runner.replays == 1
    [note] = outcome.review
    assert note.severity == "low" and "was failing before this change" in note.explanation
    assert any(kind == "review" and "0 to fix" in message for kind, message in events)
    # Said before the first turn, when it is seen.
    assert any(kind == "strategy" and "`npm run lint` fails before this change" in message for kind, message in events)

    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert [(kept["name"], kept["status"], kept["retried"]) for kept in saved["commands_before"]] == [("lint", "failed", True)]
    assert [(kept["status"], kept["before"]) for kept in saved["commands"]] == [("failed", "failed")]
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "was failing before this change" in report


async def test_a_lint_that_passed_before_the_change_and_fails_after_sends_a_repair_turn(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _scripted(monkeypatch, {"lint": [_ended("passed", name="lint"), _ended("failed", name="lint")]})
    events: list[tuple[str, str]] = []
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}, {}])  # the repair changes nothing
    controller, _runner = _graph(project, agent, events)
    outcome = await controller.run(contract(project))

    assert len(agent.prompts) == 2 and "npm run lint" in agent.prompts[1]
    assert ran == {"lint": 3}  # once before the first turn (it passed), twice in the review
    assert outcome.terminal == "succeeded" and outcome.best_attempt == 1, outcome.reason
    assert any("It passed before this change" in note.explanation and note.severity == "medium" for note in outcome.review)


async def test_a_command_that_writes_files_before_the_first_turn_leaves_the_project_as_it_was(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.crew import reviewer

    ran = _scripted(monkeypatch, {"lint": [_ended("passed", name="lint")]})
    scripted = reviewer._run
    before = (project / "app.js").read_text(encoding="utf-8")

    def formats(project_dir: Path, *args: Any, **kwargs: Any) -> Any:
        if not ran["lint"]:  # the run before the first turn
            (Path(project_dir) / "app.js").write_text("reformatted by the linter", encoding="utf-8")
        return scripted(project_dir, *args, **kwargs)

    monkeypatch.setattr(reviewer, "_run", formats)
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}])
    controller, _runner = _graph(project, agent, [])
    outcome = await controller.run(contract(project))

    assert agent.found == [before]  # the coding agent began on the project as it was found
    assert outcome.terminal == "succeeded", outcome.reason


async def test_with_the_review_off_no_command_is_run_before_the_first_turn(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.controller import RunSettings
    from contexer.graph import GraphController
    from tests.loop_helpers import fast_runner

    ran = _scripted(monkeypatch, {"lint": [_ended("failed", name="lint")]})
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=fast_runner()).run(contract(project))
    assert outcome.terminal == "succeeded" and ran == {"lint": 0} and outcome.commands_before == []
