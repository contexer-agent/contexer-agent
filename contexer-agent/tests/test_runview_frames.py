"""What a terminal is left with when the block of a run is taken away (issue 239).

The block is redrawn in place: before each frame the cursor goes up over the last one and erases it, and at
a question or at the end the block is erased for good. A terminal cannot go up into its scrollback, so a row
of the block that has scrolled off the top of the screen stays there, above the lines that stay. That
happens when the block is as tall as the screen at the moment it is taken away.

These tests replay what the view writes into a small model of a terminal (rows, a cursor, a scrollback) and
read what is left. Recordings of a real pseudo console (ConPTY, both console hosts) replayed in xterm.js say
the same for the sizes tried: 13 rows left one row of the block, 12 rows two.
"""

from __future__ import annotations

import io
import re
from typing import Any, Literal

import pytest
from rich.console import Console
from rich.live import Live

from contexer.cli import runview, term
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent

AGENT = "opencode (azure/DeepSeek-V4.1)"
LONG = "holds when the page is used, and the count under the list never goes below zero whatever is clicked"
CHECKS = [{"id": f"c{n}", "description": f"Check {n} {LONG}", "executable": True} for n in range(1, 8)]
# A row that holds any of these is a row of the block: the mascot, the plan of the run, what a lane says.
BLOCK_MARKS = ("╭", "╰", "hand off", "never edits your code", "writes the code", "replays the checks in a real browser", "writing the code")
HEIGHTS = [4, 6, 8, 10, 12, 13, 14, 15, 16, 20, 30]


@pytest.fixture(autouse=True)
def _a_terminal_that_is_still(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unicode marks, and frames only when a test asks: a thread that redraws eight times a second would make
    what was written depend on the clock."""
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    monkeypatch.setattr(runview, "Live", lambda block, **options: Live(block, **{**options, "auto_refresh": False}))


class Tty(io.StringIO):
    """A file that says it is a terminal."""

    def isatty(self) -> bool:
        return True


class Terminal:
    """As much of a terminal as the run view uses: rows, a cursor that cannot leave the screen, and a scrollback."""

    _PIECE = re.compile(r"\x1b\][^\x07]*\x07|\x1b\[(\??[\d;]*)([A-Za-z])|\r|\n|[^\x1b\r\n]+")

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.rows = [""] * height
        self.scrollback: list[str] = []
        self.x = self.y = 0

    def feed(self, text: str) -> None:
        at = 0
        for piece in self._PIECE.finditer(text):
            assert piece.start() == at, f"something this terminal does not know: {text[at : piece.start()]!r}"
            at = piece.end()
            whole, final = piece[0], piece[2]
            if whole.startswith("\x1b]"):
                pass  # the tab's title, which is not on the screen
            elif whole == "\r":
                self.x = 0
            elif whole == "\n":  # as a terminal is sent it: a line feed with its carriage return
                self.x, self.y = 0, self.y + 1
                if self.y == self.height:
                    self.scrollback.append(self.rows.pop(0))
                    self.rows.append("")
                    self.y -= 1
            elif final == "A":
                self.y = max(0, self.y - int(piece[1] or 1))  # up, and never into the scrollback
            elif final == "K":
                assert piece[1] == "2", whole
                self.rows[self.y] = ""
            elif final in ("m", "h", "l"):
                pass  # colour, and showing or hiding the cursor
            elif final:
                raise AssertionError(f"a sequence the run view is not expected to send: {whole!r}")
            else:
                assert self.x + len(whole) <= self.width, f"a line wider than the terminal: {whole!r}"
                row = self.rows[self.y].ljust(self.x)
                self.rows[self.y] = row[: self.x] + whole + row[self.x + len(whole) :]
                self.x += len(whole)
        assert at == len(text), f"something this terminal does not know: {text[at:]!r}"

    def held(self) -> list[str]:
        """Every row with something on it, the scrollback first."""
        return [row.rstrip() for row in [*self.scrollback, *self.rows] if row.strip()]


def _view(height: int, width: int = 80, colour: Literal["truecolor"] | None = None) -> tuple[RunView, io.StringIO]:
    written = Tty()
    console = Console(file=written, width=width, height=height, force_terminal=True, color_system=colour, legacy_windows=False, _environ={})
    return RunView(console, max_attempts=3, agent=AGENT), written


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))
    if view._live is not None:
        view._live.refresh()  # the frame the refresh thread would draw next


def _a_turn_at_its_fullest(view: RunView) -> None:
    """A coding turn with every line the block can have under the agent's lane, the one for a silent model too."""
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "phase-quiet", "Reading the project to plan the work", at=1, actor="contexer", agent="planner", model="gpt-5.4")
    _send(view, "attempt-start", at=5, n=1, doing="implementing", fresh=False, agent=AGENT, model="azure/DeepSeek-V4.1", actor="coder")
    _send(view, "agent", "Read app.js", at=6, tool="Read", target="app.js")
    _send(view, "agent", "Read index.html", at=7, tool="Read", target="index.html")
    _send(view, "agent-says", "The count is read before the task is marked done, so it is one behind.", at=8, tokens=8_240)
    _send(view, "agent", "Edit app.js", at=9, tool="Edit", target="app.js", files=1)
    _send(view, "agent-idle", at=10)
    _send(view, "agent-quiet", "no answer from azure/DeepSeek-V4.1 for 3m 20s", at=210, seconds=200)  # the clock, three minutes on


def _block_lines(view: RunView, height: int, now: float, width: int = 80) -> list[str]:
    shown = Console(record=True, file=io.StringIO(), width=width, height=height, force_terminal=False, color_system=None, _environ={})
    shown.print(view.live_block(now=now))
    return shown.export_text().splitlines()


@pytest.mark.parametrize("height", HEIGHTS)
def test_a_block_taken_away_in_the_middle_of_a_turn_leaves_no_row_of_itself(height: int) -> None:
    """Ctrl+C or a question while the agent works: at 13 rows the top of the mascot stayed above the lines that stay."""
    view, written = _view(height)
    _a_turn_at_its_fullest(view)
    view.stop()
    view.console.print("the line after")

    terminal = Terminal(80, height)
    terminal.feed(written.getvalue())
    held = terminal.held()
    assert [row for row in held if any(mark in row for mark in BLOCK_MARKS)] == []
    assert held[-2:] == [f"› Attempt 1 · implementing with {AGENT}", "the line after"]  # the lines that stay, and nothing between


@pytest.mark.parametrize("height", HEIGHTS)
def test_no_frame_is_as_tall_as_the_terminal(height: int) -> None:
    """One row is kept free: the block is erased from the row under it, and a full screen scrolls its top row away."""
    view, _ = _view(height)
    try:
        _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
        _send(view, "phase-quiet", "Reading the project to plan the work", at=1, actor="contexer", agent="planner", model="gpt-5.4")
        assert len(_block_lines(view, height, 2.0)) <= height - 1  # one of Contexer's own agents works
        _a_turn_at_its_fullest(view)
        assert len(_block_lines(view, height, 215.0)) <= height - 1  # the coding agent works, and its model is silent
        _send(view, "agent-done", "x", at=220, n=1, status="completed", seconds=215.0, files=1, spent_usd=0.4)
        _send(view, "phase", "Attempt 1: proving 7 checks in Chromium", at=221, n=1, proving=7, actor="chromium")
        _send(view, "check-start", at=222, actor="chromium", contract="todo", id="c1")
        assert len(_block_lines(view, height, 223.0)) <= height - 1  # the browser replays the checks
        _send(view, "verdict", "x", at=230, n=1, outcome="pass", verified=7, total=7, checks=[], others_failing=0)
        assert len(_block_lines(view, height, 231.0)) <= height - 1  # between two steps
    finally:
        view.stop()


# With colours and this much room the block is the stage (``stage.py``): the owl, its wire, its own last line.
STAGE_MARKS = ("▀", "▄", "○", "●", "hand off", "ctrl+c")


@pytest.mark.parametrize("count", [0, 1, 7, 17, 40])
@pytest.mark.parametrize(("width", "height"), [(84, 24), (84, 25), (120, 40)])
def test_the_stage_is_never_as_tall_as_the_terminal_and_leaves_no_row_of_itself(width: int, height: int, count: int) -> None:
    checks = [{"id": f"c{n}", "description": f"Check {n} {LONG}", "executable": True} for n in range(count)]
    view, written = _view(height, width, "truecolor")
    _a_turn_at_its_fullest(view)
    _send(view, "checks", at=211, contract_id="todo", goal="A todo list", checks=checks, earlier_checks=0)
    assert any("ctrl+c" in line for line in _block_lines(view, height, 215.0, width))
    _send(view, "phase", "Attempt 1: proving", at=221, n=1, proving=count, actor="chromium")
    heights = []
    for n in range(count):
        _send(view, "check-start", at=222 + n, actor="chromium", contract="todo", id=f"c{n}")
        heights += [len(_block_lines(view, height, 222.1 + n + part / 5, width)) for part in range(4)]
        _send(view, "check-done", at=222.9 + n, actor="chromium", contract="todo", id=f"c{n}", passed=n % 3 > 0)
    assert all(tall <= height - 1 for tall in [*heights, len(_block_lines(view, height, 300.0, width))])
    view.stop()
    view.console.print("the line after")

    terminal = Terminal(width, height)
    terminal.feed(written.getvalue())
    held = terminal.held()
    assert [row for row in held if any(mark in row for mark in STAGE_MARKS)] == []
    assert held[-2:] == [f"› Attempt 1 · implementing with {AGENT}", "the line after"]


def test_a_small_terminal_keeps_what_says_who_works_and_on_what() -> None:
    """What goes first when there is no room: the checks, then the older lines under the lane, then the mascot."""
    view, _ = _view(10)
    try:
        _a_turn_at_its_fullest(view)
        _send(view, "agent", "Bash npm test", at=211, tool="Bash", target="npm test", running=True)
        ten = _block_lines(view, 10, 212.0)
        assert len(ten) == 9
        assert any("writing the code" in line for line in ten)  # the lane that works
        assert any("› Run npm test" in line for line in ten)  # the call it is at
        assert any("contexer" in line for line in ten) and any("chromium" in line for line in ten)  # the lanes stay where they are
        assert not any("Check 1" in line for line in ten)  # no room for a check
    finally:
        view.stop()

    view, _ = _view(6)
    try:
        _a_turn_at_its_fullest(view)
        six = _block_lines(view, 6, 212.0)
        assert len(six) <= 5 and any("writing the code" in line for line in six)
        assert not any("╭" in line or "╰" in line for line in six)  # half a mascot is not drawn
    finally:
        view.stop()


def test_a_terminal_with_room_shows_what_it_showed() -> None:
    """At 20 rows and more nothing is left out that was shown before: the bound is for a terminal with no room."""
    view, _ = _view(20)
    try:
        _a_turn_at_its_fullest(view)
        lines = _block_lines(view, 20, 215.0)
        assert len(lines) == 19  # the mascot's three lines, three lanes, six lines of the turn, and every check
        assert sum("Check" in line for line in lines) == 7
        assert any("3 tool calls" in line for line in lines) and any("Read app.js" in line for line in lines)
        assert any("no answer from azure/DeepSeek-V4.1 for 3m 25s" in line for line in lines)
    finally:
        view.stop()


def test_the_end_of_a_run_takes_the_block_away_for_good() -> None:
    """The last event stopped the block and then started it again, as an event after a question does: the block
    stood there until the command stopped it once more, and a caller that did not was left with it under its summary."""
    view, written = _view(24)
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "phase-quiet", "Reading the change before it is handed over", at=40, actor="contexer", agent="reviewer", model="gpt-5.4")
    assert view._live is not None
    _send(view, "end", at=45)
    assert view._live is None
    view.console.print("the summary")

    terminal = Terminal(80, 24)
    terminal.feed(written.getvalue())
    assert terminal.held() == ["the summary"]
