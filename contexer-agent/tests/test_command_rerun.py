"""A project command that fails once is run again before it costs a repair round (REL-19).

A run on a real app (2026-12-04): every check passed, then `npm run test` failed once (two 20 s timeouts
under load). Contexer spent a coding turn that changed no file, replayed every check on the same files and
ran all three commands again: 412 s, 27% of the run. The second review overwrote the first, so the failed run
and the Reviewer's one real note were not in the report.

A command that fails is run once more before it may ask for a repair. One that then passes is said as
unstable, and asks for nothing. A repair turn the review asked for that changes no file leaves the pass that
was proven as it was: the checks are not replayed and the commands are not run again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.controller import RunSettings
from contexer.crew import reviewer
from contexer.crew.reviewer import CommandRun, ProjectCommand, blocking_notes, command_caveats, review
from contexer.graph import GraphController
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

DIFF = "\n".join(["diff --git a/src/cart.js b/src/cart.js", "--- a/src/cart.js", "+++ b/src/cart.js", "@@ -1,0 +1,1 @@", "+const total = 1;", ""])
TIMEOUTS = "FAIL src/cart.test.js > adds a line\nError: Test timed out in 20000ms."


def _ended(status: str, name: str = "test", code: int | None = None, seconds: float = 20.0, tail: str = "") -> CommandRun:
    exit_code = code if code is not None else (0 if status == "passed" else 1 if status == "failed" else None)
    return CommandRun(name=name, command=f"npm run {name}", status=status, exit_code=exit_code, seconds=seconds, limit=600.0, output_tail=tail)  # type: ignore[arg-type]


def _scripted(monkeypatch: pytest.MonkeyPatch, endings: dict[str, list[CommandRun]]) -> dict[str, int]:
    """The project's commands end, run after run, as ``endings`` says (the last one repeats). Returns how often each ran."""
    ran: dict[str, int] = {name: 0 for name in endings}

    def run(_project: Path, name: str, _shown: str, _argv: Any, timeout: float, tail: int = 0) -> CommandRun:
        script = endings[name]
        ending = script[min(ran[name], len(script) - 1)]
        ran[name] += 1
        return ending.model_copy(update={"limit": timeout})

    monkeypatch.setattr(reviewer, "project_commands", lambda _project: [ProjectCommand(name=name, argv=["true"]) for name in endings])
    monkeypatch.setattr(reviewer.shutil, "which", lambda _name: "npm")
    monkeypatch.setattr(reviewer, "_needs_install", lambda _project: False)
    monkeypatch.setattr(reviewer, "_run", run)
    return ran


# -- the review: a failure is run once more ---------------------------------------------------------------


async def test_a_command_that_fails_once_and_then_passes_is_unstable_and_asks_for_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _scripted(monkeypatch, {"test": [_ended("failed", seconds=41.0, tail=TIMEOUTS), _ended("passed", seconds=38.0)], "lint": [_ended("passed")]})
    result = await review(DIFF, tmp_path, None, lookup=None)

    assert ran == {"test": 2, "lint": 1}  # the one that failed was run again, the one that passed was not
    test, lint = result.commands
    assert (test.status, test.retried, test.first_exit_code, test.first_seconds, test.seconds) == ("passed", True, 1, 41.0, 38.0)
    assert test.unstable and not lint.retried and not lint.unstable
    [note] = result.notes
    assert note.backed and note.source == "command" and note.severity == "low"
    assert "`npm run test` failed once (exit 1) and passed when it was run again with no change: unstable" in note.explanation
    assert "timed out in 20000ms" in note.evidence  # what the run that failed printed
    assert blocking_notes(result.notes) == [] and result.blocking == []  # no repair is asked for
    # Said beside "every check proven", not hidden behind the second run.
    assert command_caveats(result.commands) == [
        "`npm run test` failed once and passed when it was run again with no change, so the project's tests are unstable."
    ]


async def test_a_command_that_fails_twice_still_asks_for_a_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _scripted(monkeypatch, {"test": [_ended("failed", tail=TIMEOUTS)]})
    result = await review(DIFF, tmp_path, None, lookup=None)

    assert ran == {"test": 2}
    [test] = result.commands
    assert (test.status, test.retried, test.first_exit_code, test.unstable) == ("failed", True, 1, False)
    [note] = result.notes
    assert note.severity == "medium" and blocking_notes(result.notes) == [note]
    assert "`npm run test` fails (exit 1), twice in a row" in note.explanation
    assert command_caveats(result.commands) == []


async def test_a_command_that_did_not_finish_is_not_run_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _scripted(monkeypatch, {"test": [_ended("timed_out", seconds=600.0)]})
    result = await review(DIFF, tmp_path, None, lookup=None)
    assert ran == {"test": 1}  # ten more minutes would say nothing new
    assert not result.commands[0].retried


# -- the run -----------------------------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


class _CountingRunner(type(fast_runner())):  # type: ignore[misc]
    """The fast runner, counting how many times the checks were replayed."""

    replays = 0

    async def run(self, *args: Any, **kwargs: Any) -> Any:
        type(self).replays += 1
        return await super().run(*args, **kwargs)


def _graph(project: Path, agent: Any, events: list[tuple[str, str]]) -> tuple[GraphController, type[_CountingRunner]]:
    counting = type("_Runner", (_CountingRunner,), {"replays": 0})
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=2),
        runner=counting(action_timeout=1.5, expect_timeout=1.0),
        on_event=lambda kind, message: events.append((kind, message)),
    )
    return controller, counting


async def test_a_run_whose_tests_fail_once_spends_no_turn_and_reports_both_runs(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The first ending is the run before the first turn (#281): the tests passed on the project as it was found.
    ran = _scripted(monkeypatch, {"test": [_ended("passed"), _ended("failed", seconds=41.0, tail=TIMEOUTS), _ended("passed", seconds=38.0)]})
    events: list[tuple[str, str]] = []
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}])
    controller, _runner = _graph(project, agent, events)
    outcome = await controller.run(contract(project))

    unstable = "`npm run test` failed once and passed when it was run again with no change, so the project's tests are unstable."
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1 and len(outcome.attempts) == 1  # no repair turn
    assert ran == {"test": 3}  # once before the first turn, twice in the review
    assert unstable in outcome.reason and outcome.caveats == [unstable]  # the last line says so
    assert ("strategy", unstable) in events  # and it is said when it happens
    [note] = outcome.review
    assert "unstable" in note.explanation and note.severity == "low"

    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    [kept] = saved["commands"]
    assert (kept["status"], kept["retried"], kept["first_exit_code"], kept["first_seconds"], kept["seconds"]) == ("passed", True, 1, 41.0, 38.0)
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "failed</span> (exit 1) in 41 s, then passed in 38 s with no change: unstable" in report  # both runs


async def test_a_repair_turn_that_changes_no_file_replays_nothing_and_runs_no_command_again(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # They passed before the first turn (#281), so the failure after it is the change's and asks for the repair.
    ran = _scripted(monkeypatch, {"test": [_ended("passed"), _ended("failed", tail=TIMEOUTS)]})
    events: list[tuple[str, str]] = []
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}, {}])  # the repair changes nothing
    controller, runner = _graph(project, agent, events)
    outcome = await controller.run(contract(project))

    assert len(agent.prompts) == 2  # failing twice asked for the repair
    assert ran == {"test": 3}  # one before the first turn, both runs in the first review; none after a turn that changed nothing
    assert runner.replays == 1  # the checks were replayed for attempt 1 only
    assert not (Path(outcome.run_dir) / "attempt-2" / "run-result.json").exists()
    assert outcome.terminal == "succeeded" and outcome.best_attempt == 1, outcome.reason
    assert "changed no file" in (outcome.attempts[1].note or "")
    # The first review's notes stand: the failure is still in the hand-over.
    assert any("fails (exit 1), twice in a row" in note.explanation for note in outcome.review)
    # The terminal line of the review names what it asks to fix.
    assert any(kind == "review" and "1 to fix" in message and "npm run test" in message for kind, message in events)
