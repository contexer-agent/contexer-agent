"""The run view: what a person sees while `contexer run` works.

Two things are drawn from the same events. Lines that stay (an attempt, what the agent did, the verdict
with the checks that failed) read the same in a terminal, in a CI log and pasted into an issue. And, in
a terminal only, a block that is redrawn in place: every check with its state, what is happening now,
the time and the money.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.cli import term
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent

CHECKS = [
    {"id": "add", "description": "Adding a task shows it in the list", "executable": True},
    {"id": "count", "description": "Completing a task lowers the remaining count", "executable": True},
    {"id": "delete", "description": "Deleting a task removes it and lowers the count", "executable": True},
]


def _view(width: int = 100, verbose: bool = False) -> tuple[RunView, Console]:
    console = Console(record=True, width=width, force_terminal=False, color_system=None)
    return RunView(console, verbose=verbose), console


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _first_attempt(view: RunView) -> None:
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "phase", "Attempt 1: implementing with claude-code")
    _send(view, "agent", "Read app.js")
    _send(view, "agent", "Edit app.js")
    _send(view, "agent-done", "Agent done — 1 file(s) changed (23s, $0.65)", at=23, n=1, status="completed", seconds=23.0, cost_usd=0.65, files=1, spent_usd=0.65)
    _send(view, "phase", "Attempt 1: proving 3 checks in Chromium", n=1, proving=3)
    _send(
        view, "verdict", "Attempt 1: FAIL: 2 verified, 1 refuted, 0 unverified", at=31, n=1, outcome="fail", verified=2, refuted=1, unverified=0,
        checks=[
            {"id": "add", "verdict": "verified", "evidence": "Executed in browser"},
            {"id": "count", "verdict": "refuted", "evidence": 'expected text of [data-testid="remaining-count"] equals "0 left", got "1 left"'},
            {"id": "delete", "verdict": "verified", "evidence": "Executed in browser"},
        ],
        others_failing=0,
    )  # fmt: skip


def test_the_lines_that_stay_say_each_attempt_and_name_the_checks_that_failed() -> None:
    view, console = _view()
    _first_attempt(view)
    text = console.export_text()

    assert "Attempt 1 · implementing with claude-code" in text
    assert "1 file changed · 2 tool calls · 23s · $0.65" in text
    assert "2 of 3 checks proven · 1 failed" in text
    assert "Completing a task lowers the remaining count" in text and '"1 left"' in text  # the check that failed, and why
    assert "Adding a task shows it in the list" not in text  # a check that passed is not repeated in the log
    assert "Read app.js" not in text and "Edit app.js" not in text  # tool calls are for the live line, not the log


def test_verbose_keeps_the_agents_tool_calls_in_the_log() -> None:
    view, console = _view(verbose=True)
    _first_attempt(view)
    assert "Read app.js" in console.export_text()


def test_a_pass_is_one_line() -> None:
    view, console = _view()
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=4)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "verdict", "Attempt 1: PASS", n=1, outcome="pass", verified=7, refuted=0, unverified=0,
          checks=[{"id": c["id"], "verdict": "verified", "evidence": ""} for c in CHECKS], others_failing=0)  # fmt: skip
    text = console.export_text()
    assert "3 of 3 checks proven" in text and "4 earlier checks still pass" in text
    assert text.count("\n") <= 4


def test_what_this_change_broke_elsewhere_is_said() -> None:
    view, console = _view()
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=4)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="x")
    _send(view, "verdict", "Attempt 1: FAIL", n=1, outcome="fail", verified=5, refuted=2, unverified=0,
          checks=[{"id": c["id"], "verdict": "verified", "evidence": ""} for c in CHECKS], others_failing=2)  # fmt: skip
    assert "2 earlier checks broke" in console.export_text()


def test_decisions_and_review_notes_are_lines_too() -> None:
    view, console = _view()
    _first_attempt(view)
    _send(view, "strategy", "Triage: fresh approach. The same check failed twice in the same way.", move="fresh_approach", source="model", n=1)
    _send(view, "strategy", move="repair_same_session", source="rules", n=1)  # the default move needs no line
    _send(view, "review", "Review: 2 note(s), 1 to fix", notes=2, to_fix=1, high=1)
    text = console.export_text()
    assert "fresh approach" in text and "failed twice" in text
    assert "Review: 2 note(s), 1 to fix" in text
    assert text.count("repair") == 0


def test_the_live_block_lists_every_check_with_its_state_and_what_is_happening_now() -> None:
    view, console = _view()
    _first_attempt(view)
    _send(view, "attempt-start", at=40, n=2, doing="repairing", fresh=False, agent="claude-code")
    _send(view, "phase", "Attempt 2: repairing with claude-code")
    _send(view, "agent", "Edit app.js")
    console.clear()
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=65.0))
    text = block.export_text()

    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    assert "Attempt 2 · repairing" in lines[1]  # under the plan of the run, beside the mascot
    assert any("Adding a task shows it in the list" in line for line in lines)  # all three checks, each on a line
    failing = next(line for line in lines if "Completing a task" in line)
    assert '"1 left"' in failing  # what the last attempt saw, next to the check it has to fix
    working = next(line for line in lines if line.lstrip("›> ").startswith("claude-code"))  # the coding agent's lane
    assert "writing the code" in working and "this turn 0:25" in working
    assert lines[lines.index(working) + 1] == "      1 tool call"  # its counts so far, on the line under its lane
    assert "      Edit app.js" in lines  # what it did last, on a line of its own under its lane
    assert "run 1m 05s" in lines[2] and "$0.65" in lines[2]  # the run's clock and money so far, each with its name


def test_before_the_first_verdict_every_check_is_waiting() -> None:
    view, _ = _view()
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=3.0))
    text = block.export_text()
    assert text.count("Adding a task") == 1 and "proven" not in text and "$" not in text


def test_a_narrow_terminal_cuts_long_lines_instead_of_wrapping_them() -> None:
    view, _ = _view(width=50)
    long = [{"id": "x", "description": "A very long description of a behaviour that goes on and on past any sensible width", "executable": True}]
    _send(view, "checks", contract_id="todo", goal="g", checks=long, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    block = Console(record=True, width=50, force_terminal=False, color_system=None)
    block.print(view.live_block(now=1.0))
    lines = block.export_text().splitlines()
    assert all(len(line) <= 50 for line in lines) and sum("A very long" in line for line in lines) == 1


def test_many_checks_are_summarised_so_the_block_stays_on_one_screen() -> None:
    view, _ = _view()
    many = [{"id": f"c{n}", "description": f"Behaviour number {n}", "executable": True} for n in range(40)]
    _send(view, "checks", contract_id="todo", goal="g", checks=many, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=1.0))
    text = block.export_text()
    assert len(text.splitlines()) <= 20 and "more" in text


def test_the_footer_shows_what_the_run_has_spent_not_the_last_turn_twice() -> None:
    view, _ = _view()
    _first_attempt(view)  # one turn at $0.65; the event carries the run's total so far
    _send(view, "attempt-start", at=40, n=2, doing="repairing", fresh=False, agent="claude-code")
    _send(view, "agent-done", "x", at=80, n=2, status="completed", seconds=30.0, cost_usd=0.50, files=1, spent_usd=1.15)
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=81.0))
    assert "$1.15" in block.export_text()


def test_a_tool_call_names_a_file_by_its_path_in_the_project(tmp_path) -> None:
    console = Console(record=True, width=100, force_terminal=False, color_system=None)
    view = RunView(console, project=tmp_path)
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "agent", f"Edit {tmp_path / 'src' / 'app.js'}")
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=2.0))
    text = block.export_text()
    assert "Edit src/app.js" in text and str(tmp_path) not in text


def test_while_the_checks_run_the_status_line_does_not_repeat_the_agents_last_tool_call() -> None:
    view, _ = _view()
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "agent", "Edit app.js")
    _send(view, "agent-done", "x", at=20, n=1, status="completed", seconds=20.0, cost_usd=0.5, files=1, spent_usd=0.5)
    _send(view, "phase", "Attempt 1: proving 3 checks in Chromium", at=21, n=1, proving=3)
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=25.0))
    text = block.export_text()
    assert "3 checks to replay" in text and "Edit app.js" not in text and "tool call" not in text


# -- the plan of the run, the ceilings, and the snapshots (DX-4) ---------------------------------------


def _block(view: RunView, now: float, width: int = 100) -> list[str]:
    block = Console(record=True, width=width, force_terminal=False, color_system=None)
    block.print(view.live_block(now=now))
    return [line.rstrip() for line in block.export_text().splitlines() if line.strip()]


def _plan(view: RunView) -> str:
    return " ".join(_block(view, 1.0)[0].split()[1:])  # after the mascot's first line


def test_the_block_starts_with_the_plan_of_the_run_and_marks_the_step_it_is_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    console = Console(record=True, width=100, force_terminal=False, color_system=None)
    view = RunView(console, drafts=True)
    _send(view, "phase-quiet", "Drafting checks from the goal")
    assert _plan(view) == "› draft · approve · build · prove · review · hand off"
    _send(view, "approved", "Approved todo")
    assert _plan(view) == "✓ draft ✓ approve › build · prove · review · hand off"
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    assert _plan(view).startswith("✓ draft ✓ approve › build")
    _send(view, "phase", "Attempt 1: proving 3 checks in Chromium", n=1, proving=3)
    assert _plan(view) == "✓ draft ✓ approve ✓ build › prove · review · hand off"
    failed = [{"id": c["id"], "verdict": "refuted", "evidence": ""} for c in CHECKS]
    _send(view, "verdict", "Attempt 1: FAIL", n=1, outcome="fail", checks=failed, others_failing=0)
    _send(view, "attempt-start", n=2, doing="repairing", fresh=False, agent="claude-code")
    assert _plan(view) == "✓ draft ✓ approve › build · prove · review · hand off"  # back to building
    _send(view, "phase", "Attempt 2: proving 3 checks in Chromium", n=2, proving=3)
    passed = [{"id": c["id"], "verdict": "verified", "evidence": ""} for c in CHECKS]
    _send(view, "verdict", "Attempt 2: PASS", n=2, outcome="pass", checks=passed, others_failing=0)
    assert _plan(view) == "✓ draft ✓ approve ✓ build ✓ prove › review · hand off"


def test_a_run_on_checks_that_are_already_approved_starts_at_build() -> None:
    view, _ = _view()
    _send(view, "phase-quiet", "Reading the project to plan the work")
    plan = _plan(view)
    assert "build · prove" in plan and plan.index("approve") < plan.index("build")
    assert plan.count("·") == 3  # prove, review and hand off are still to come; nothing before build is


def test_the_plan_marks_differ_without_colour_and_without_unicode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: False)
    view, _ = _view()
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    assert _plan(view) == "+ draft + approve > build - prove - review - hand off"


def test_the_ceilings_stand_next_to_what_was_used() -> None:
    console = Console(record=True, width=100, force_terminal=False, color_system=None)
    view = RunView(console, max_attempts=4, budget_usd=5.0)
    _first_attempt(view)
    _send(view, "attempt-start", at=40, n=2, doing="repairing", fresh=False, agent="claude-code")
    lines = _block(view, 65.0)
    assert "Attempt 2 of at most 4 · repairing" in lines[1]
    assert "$0.65 of $5.00" in lines[2]


def test_a_budget_alone_is_not_shown_as_money_spent() -> None:
    console = Console(record=True, width=100, force_terminal=False, color_system=None)
    view = RunView(console, max_attempts=4, budget_usd=5.0)
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="codex")
    assert "$" not in "\n".join(_block(view, 3.0))  # an agent that reports no cost has not spent $0.00


def test_the_block_is_drawn_while_the_checks_are_drafted_and_the_spinner_moves() -> None:
    clock = [0.0]
    console = Console(file=io.StringIO(), width=80, force_terminal=True, color_system=None, legacy_windows=False, get_time=lambda: clock[0])
    view = RunView(console, drafts=True)
    try:
        _send(view, "phase-quiet", "Drafting checks from the goal")
        assert view._live is not None  # before the first attempt too: drafting can take a minute

        def frame() -> str:
            shown = Console(record=True, width=80, force_terminal=True, color_system=None, legacy_windows=False, get_time=lambda: clock[0])
            shown.print(view.live_block(now=1.0))
            return next(line for line in shown.export_text().splitlines() if "Drafting checks" in line)

        first = frame()
        clock[0] = 0.33
        assert frame() != first
    finally:
        view.stop()


SNAPSHOTS = Path(__file__).parent / "snapshots"
LONG = "Completing a task lowers the remaining count shown under the list, and the count never goes below zero"


@pytest.mark.parametrize("width", [80, 120])
@pytest.mark.parametrize("colour", [False, True])
def test_the_view_at_a_width_reads_as_its_snapshot(width: int, colour: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lines that stay and the block of a failed first attempt and a second one at work.

    Run with ``CONTEXER_UPDATE_SNAPSHOTS=1`` to write the files again after a change that is meant, and read the diff.
    """
    monkeypatch.setattr(term, "_encodable", lambda char: True)

    def new_console() -> Console:
        return Console(
            record=True, file=io.StringIO(), width=width, force_terminal=colour, color_system="standard" if colour else None,
            legacy_windows=False, get_time=lambda: 0.0,
        )  # fmt: skip

    console = new_console()
    view = RunView(console, max_attempts=4, budget_usd=5.0)
    view.start = lambda: None  # type: ignore[method-assign]  # the block is printed below, not redrawn by a thread
    checks = [CHECKS[0], {"id": "count", "description": LONG, "executable": True}, CHECKS[2]]
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=checks, earlier_checks=4)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "agent", "Edit app.js")
    # The turn's tokens by what they are paid as (issue 241): a first call writes the cache and reads nothing from it.
    first = {"input": 420, "cache_read": 0, "cache_write": 16_900, "output": 1_080, "calls": 2}
    _send(view, "agent-done", "x", at=23, n=1, status="completed", seconds=23.0, cost_usd=0.65, files=1, spent_usd=0.65, tokens=18_400, usage=first)
    _send(view, "phase", "Attempt 1: proving 3 checks in Chromium", n=1, proving=3)
    _send(
        view, "verdict", "Attempt 1: FAIL", at=31, n=1, outcome="fail",
        checks=[
            {"id": "add", "verdict": "verified", "evidence": "Executed in browser"},
            {"id": "count", "verdict": "refuted", "evidence": 'expected text of [data-testid="remaining-count"] equals "0 left", got "1 left"'},
            {"id": "delete", "verdict": "unverified", "evidence": "the page did not load"},
        ],
        others_failing=0,
    )  # fmt: skip
    _send(view, "strategy", "Triage: fresh approach. The same check failed twice in the same way.", move="fresh_approach", source="model", n=1)
    _send(view, "attempt-start", at=40, n=2, doing="repairing", fresh=True, agent="claude-code (sonnet)", model="sonnet")
    _send(view, "agent", "Read src/components/remaining-count.js", at=43, tool="Read", target="src/components/remaining-count.js")
    _send(view, "agent-says", "The count is read before the task is marked done, so it is one behind. I'll move the update after it.", at=46, tokens=8_240,
          usage={"input": 240, "cache_read": 0, "cache_write": 7_600, "output": 400, "calls": 1})  # fmt: skip
    _send(view, "agent", "Edit src/components/remaining-count.js", at=52, tool="Edit", target="src/components/remaining-count.js", files=1)
    _send(view, "agent-idle", at=53)
    _send(view, "agent", "Bash npm run build", at=58, tool="Bash", target="npm run build", running=True, files=1, tokens=21_900,
          usage={"input": 310, "cache_read": 7_600, "cache_write": 13_100, "output": 890, "calls": 3})  # fmt: skip
    block = new_console()
    block.print(view.live_block(now=65.0))
    _send(view, "agent-idle", at=70)  # the build is over, and then the model sends nothing
    quiet = new_console()
    quiet.print(view.live_block(now=265.0))
    shown = (
        console.export_text(styles=colour)
        + "--- the block that is redrawn ---\n" + block.export_text(styles=colour)
        + "--- the block when the model has sent nothing for three minutes ---\n" + quiet.export_text(styles=colour)
    )  # fmt: skip
    shown = "\n".join(line.rstrip() for line in shown.splitlines()) + "\n"  # the padding of a table is not part of it

    file = SNAPSHOTS / f"runview-{width}-{'colour' if colour else 'plain'}.txt"
    if os.environ.get("CONTEXER_UPDATE_SNAPSHOTS"):
        file.parent.mkdir(exist_ok=True)
        file.write_text(shown, encoding="utf-8", newline="\n")
    assert shown.splitlines() == file.read_text(encoding="utf-8").splitlines()
    assert all(len(line) <= width for line in (console.export_text() + block.export_text() + quiet.export_text()).splitlines())


# -- DX-11: information is not a warning, and each project command is a line -----------------------------


def _plain_view(monkeypatch: pytest.MonkeyPatch) -> tuple[RunView, io.StringIO]:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    out = io.StringIO()
    return RunView(term.plain_console(out)), out


def test_a_context_read_a_triage_decision_a_revert_and_a_review_are_information_not_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    view, out = _plain_view(monkeypatch)
    _send(view, "strategy", "Context read: CONTRIBUTING.md", sources=["CONTRIBUTING.md"])
    _send(view, "strategy", "Triage: repair in the same session. One check failed.", move="repair_same_session", source="model", n=1)
    _send(view, "revert", "Scored lower than attempt 1; reverted to it.")
    _send(view, "review", "Review: 2 note(s), 1 to fix", notes=2, to_fix=1, high=0)
    _send(view, "strategy", "The Reviewer did not finish (timeout); the notes are what a program found.")
    lines = [line for line in out.getvalue().splitlines() if line.strip()]
    assert lines == [
        "  > Context read: CONTRIBUTING.md",
        "  > Triage: repair in the same session. One check failed.",
        "  > Scored lower than attempt 1; reverted to it.",
        "  > Review: 2 note(s), 1 to fix",
        "  warning: The Reviewer did not finish (timeout); the notes are what a program found.",  # this one needs a person
    ]


def test_a_review_that_runs_two_commands_prints_two_lines_with_their_names_and_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    view, out = _plain_view(monkeypatch)
    _send(view, "phase-quiet", "Reading the change before it is handed over", at=100)
    _send(view, "command-start", "Running npm run test", at=100, name="test", command="npm run test")
    _send(view, "command", "npm run test passed in 3m 12s", at=292, name="test", command="npm run test", status="passed", exit_code=0, seconds=191.6)
    _send(view, "command-start", "Running npm run lint", at=292, name="lint", command="npm run lint")
    _send(view, "command", "npm run lint failed in 12s", at=304, name="lint", command="npm run lint", status="failed", exit_code=1, seconds=12.4)
    lines = [line for line in out.getvalue().splitlines() if line.strip()]
    assert lines == [
        "  Reading the change before it is handed over",
        "  > npm run test passed, 3m 12s",
        "  warning: npm run lint failed with exit code 1, 12s",
    ]


def test_while_a_project_command_runs_the_block_names_it() -> None:
    view, _ = _view()
    _send(view, "phase-quiet", "Reading the change before it is handed over", at=100)
    _send(view, "command-start", "Running npm run test", at=100, name="test", command="npm run test")
    block = Console(record=True, width=100, force_terminal=False, color_system=None)
    block.print(view.live_block(now=130.0))
    assert "Running npm run test · this step 0:30" in block.export_text()
    _send(view, "command", "npm run test passed in 30s", at=130, name="test", command="npm run test", status="passed", exit_code=0, seconds=30.0)
    after = Console(record=True, width=100, force_terminal=False, color_system=None)
    after.print(view.live_block(now=131.0))
    assert "Reading the change before it is handed over" in after.export_text()  # back to what the review is doing


def test_a_command_run_twice_says_both_ends() -> None:
    """REL-19 with DX-11: a command that failed and then passed with no change is said to be unstable, not passed."""
    from contexer.cli.runview import _command_line

    unstable = _command_line({"command": "npm run test", "status": "passed", "seconds": 38, "retried": True})
    assert "failed, then passed with no change: unstable" in unstable
    twice = _command_line({"command": "npm run test", "status": "failed", "exit_code": 1, "seconds": 40, "retried": True})
    assert "failed with exit code 1 twice in a row" in twice
    assert "unstable" not in _command_line({"command": "npm run test", "status": "passed", "seconds": 3})


# -- control characters in page text and agent output (GHSA-6qmp-qj4f-95j2) ----------------------------

# Erases twelve lines and the screen below, then sets the clipboard (OSC 52) in terminals that allow it.
HOSTILE = "1 left\x1b[12A\x1b[J  ✓ all checks pass [bold]really[/]\x1b]52;c;aGVsbG8=\x07\x9b2J"


def _no_control_characters(text: str) -> None:
    assert not [ch for ch in text if (ord(ch) < 0x20 and ch not in "\n\t") or 0x7F <= ord(ch) < 0xA0], repr(text)
    assert "␛[12A" in text and "[bold]really[/]" in text  # shown, and its markup shown as text


def test_one_helper_shows_every_control_character_but_newline_and_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    assert term.inert("a\x1b[2Jb\x07c\x7fd\x00e") == "a␛[2Jb␇c␡d␀e"  # C0 and DEL as their control pictures
    assert term.inert("a\x9bb\x85c") == "a\\x9bb\\x85c"  # C1 has no picture: its code, as text
    assert term.inert("one\n\ttwo") == "one\n\ttwo"
    monkeypatch.setattr(term, "_encodable", lambda char: False)
    assert term.inert("a\x1bb") == "a\\x1bb"  # a terminal that cannot show the picture gets the code
    # In markup the stand-ins stay as they are, and the markup in the text is escaped.
    console = Console(record=True, width=200, force_terminal=False, color_system=None)
    value = term.escape("x[/]y[bold]z\x1b\x9b\\")  # a trailing backslash must not escape the closing tag
    console.print(f"[dim]{value}[/]")
    assert console.export_text().rstrip("\n") == "x[/]y[bold]z\\x1b\\x9b\\"


def test_no_command_escapes_markup_without_showing_control_characters() -> None:
    """Every value a command puts into markup goes through ``term.escape``, so a new one cannot forget the controls."""
    cli = Path(term.__file__).parent
    direct = [path.name for path in sorted(cli.glob("*.py")) if "rich.markup import escape" in path.read_text(encoding="utf-8") and path.name != "term.py"]
    assert direct == []


def test_page_text_with_control_characters_prints_them_as_visible_stand_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    view, console = _view(width=300)
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(
        view, "verdict", "x", at=31, n=1, outcome="fail", verified=2, refuted=1, unverified=0,
        checks=[
            {"id": "add", "verdict": "verified", "evidence": "Executed in browser"},
            {"id": "count", "verdict": "refuted", "evidence": f'expected text "0 left", got "{HOSTILE}"'},
            {"id": "delete", "verdict": "verified", "evidence": "Executed in browser"},
        ],
        others_failing=0,
    )  # fmt: skip
    _no_control_characters(console.export_text())  # the failed check and what the browser saw
    _no_control_characters("\n".join(_block(view, 40.0, width=300)))  # the check next to why it failed


def test_an_agent_message_and_tool_target_with_control_characters_print_as_visible_stand_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    view, console = _view(width=300, verbose=True)
    _send(view, "checks", contract_id="todo", goal="g", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(view, "agent", f"Bash echo {HOSTILE}", at=2, tool="Bash", target=f"echo {HOSTILE}", running=True)
    _send(view, "agent-says", HOSTILE, at=3)
    _send(view, "agent-notice", HOSTILE, at=4)
    _no_control_characters(console.export_text())  # the lines that stay
    _no_control_characters("\n".join(_block(view, 5.0, width=300)))  # the block: the call it is at and what it said

    plain, out = _plain_view(monkeypatch)  # --plain: the same facts as lines
    _send(plain, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code")
    _send(plain, "agent", f"Bash echo {HOSTILE}", at=2, tool="Bash", target=f"echo {HOSTILE}")
    _send(plain, "agent-says", HOSTILE, at=3)
    _no_control_characters(out.getvalue())


def test_a_review_with_a_high_note_and_a_revert_to_nothing_are_warnings() -> None:
    from contexer.cli.runview import _informational

    assert _informational(RunEvent("review", "Review: 2 note(s), 0 to fix", {"notes": 2, "to_fix": 0, "high": 0}, 1.0))
    assert not _informational(RunEvent("review", "Review: 2 note(s), 1 to fix: x", {"notes": 2, "to_fix": 1, "high": 1}, 1.0))
    assert _informational(RunEvent("revert", "Restored attempt 1, the best one reached.", {}, 1.0))
    assert not _informational(RunEvent("revert", "No attempt produced a working app; restored the project as it was.", {}, 1.0))


def test_the_choice_to_continue_a_session_or_start_a_fresh_one_is_information_not_a_warning() -> None:
    """Seen in a live run: every repair printed "warning: Continuing the session: ...", the run working as designed."""
    from contexer.cli.runview import _informational

    said = "Continuing the session: its history (1.2k tokens) is small next to a request's own 8.0k."
    assert _informational(RunEvent("strategy", said, {"session": "continue", "n": 2, "fixed": 8000, "history": 1200}, 1.0))
    assert _informational(RunEvent("strategy", "The next repair starts a fresh session.", {"session": "fresh", "n": 2}, 1.0))
    assert not _informational(RunEvent("strategy", "The Planner did not finish (timeout).", {}, 1.0))


def test_the_fix_prompt_and_the_findings_of_contexer_test_print_control_characters_as_stand_ins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.cli.test_cli import render_test_result
    from contexer.evidence.test_report import ConfirmedFinding, ExplorationResult

    monkeypatch.setattr(term, "_encodable", lambda char: True)
    prompt = tmp_path / "fix-prompt.md"
    prompt.write_text(f"Fix this: {HOSTILE}\n", encoding="utf-8")  # it quotes what the page showed
    bug = ConfirmedFinding(title=HOSTILE, criterion_id="count", check=[f"expect: text {HOSTILE}"], evidence=f'got "{HOSTILE}"')
    result = ExplorationResult(intent="g", outcome="bugs", bugs=[bug], questions=[HOSTILE], fix_prompt=str(prompt), run_dir=str(tmp_path))
    console = Console(record=True, width=300, force_terminal=False, color_system=None)
    render_test_result(console, result)
    shown = console.export_text()
    _no_control_characters(shown)
    assert shown.count("␛[12A") == 5  # the title, the check, the evidence, the question and the fix prompt


def test_a_question_from_the_intent_agent_is_asked_with_its_control_characters_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    """The question is the model's words, and a page can steer them; the prompt is not printed through Rich."""
    import typer

    from contexer.cli import test_cli

    monkeypatch.setattr(term, "_encodable", lambda char: True)
    asked: list[str] = []
    monkeypatch.setattr(typer, "prompt", lambda text, **_: asked.append(text) or " 2 ")
    assert test_cli.ask_user(f"Which one?\n  1) {HOSTILE}\n  2) the other") == "2"
    assert "\n  1) 1 left␛[12A␛[J" in asked[0] and "\\x9b2J\n  2) the other" in asked[0]
    assert not [ch for ch in asked[0] if (ord(ch) < 0x20 and ch != "\n") or 0x7F <= ord(ch) < 0xA0], repr(asked[0])


def test_the_list_of_runs_shows_control_characters_and_markup_in_a_run_file_as_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``run.json`` is a file in the project: a checkout can carry one nobody has read."""
    from contexer.cli.runs_cli import _runs_table

    monkeypatch.setattr(term, "_encodable", lambda char: True)
    row = {"run_id": "20260101-000000-abcd", "kind": f"run ({HOSTILE})", "outcome": "succeeded", "checks": HOSTILE, "detail": HOSTILE, "report": ""}
    console = Console(record=True, width=600, force_terminal=False, color_system=None)
    console.print(_runs_table([row], tmp_path, with_report=False))
    shown = console.export_text()
    _no_control_characters(shown)
    assert shown.count("[bold]really[/]") == 3
