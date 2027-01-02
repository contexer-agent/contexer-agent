"""The stage of a run: the owl on the wire of checks, in a terminal with room for it (``cli/stage.py``, issue 626).

``stage.draw`` is asked directly here: ``runblock.draw`` falls back to the smaller block when it raises, and would
hide the error.
"""

from __future__ import annotations

import io
import math
import re
from typing import Any

import pytest
from rich.cells import cell_len
from rich.console import Console

from contexer.cli import owl, runblock, stage, term
from contexer.cli.gestures import FLIGHT
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent
from tests.test_runview_frames import Terminal

AGENT = "opencode (azure/DeepSeek-V4.1)"
NAMES = ["Delete opens a dialog", "The dialog names the task", "Confirm removes the task", "Cancel keeps the task", "Escape keeps the task", "The count drops by one", "Still gone after a reload"]
OWL = "▀▄"


@pytest.fixture(autouse=True)
def _a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    monkeypatch.delenv(stage.STILL_SWITCH, raising=False)


class Tty(io.StringIO):
    """A file that says it is a terminal."""

    def isatty(self) -> bool:
        return True


def _console(width: int = 84, height: int = 24, colour: str | None = "truecolor") -> Console:
    return Console(file=Tty(), width=width, height=height, force_terminal=True, color_system=colour, legacy_windows=False, _environ={})  # type: ignore[arg-type]


def _checks(count: int) -> list[dict[str, Any]]:
    return [{"id": f"c{n}", "description": NAMES[n] if n < len(NAMES) else f"Behaviour {n}", "executable": True} for n in range(count)]


def _view(count: int = 7, goal: str = "Ask before a task is deleted", width: int = 84, height: int = 24, **options: Any) -> RunView:
    view = RunView(_console(width, height), agent=AGENT, max_attempts=3, **options)
    view._refresh = lambda: None  # type: ignore[method-assign]  # no thread draws beside the test
    _send(view, "checks", contract_id="todo", goal=goal, checks=_checks(count), earlier_checks=0)
    return view


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _turn(view: RunView, at: float = 0.0, n: int = 1) -> None:
    _send(view, "attempt-start", at=at, n=n, doing="implementing", fresh=False, agent=AGENT, model="azure/DeepSeek-V4.1", actor="coder")


def _call(view: RunView, tool: str, target: str, at: float, **data: Any) -> None:
    _send(view, "agent", f"{tool} {target}", at=at, tool=tool, target=target, **data)


def _replay(view: RunView, at: float, browser: bool = True) -> None:
    _send(view, "phase", "Attempt 1: proving", at=at, n=1, proving=len(view.checks), actor="chromium")
    if browser:
        _send(view, "browser", at=at, contract="todo", browser="chromium", version="131.0", headless=True)


def _start(view: RunView, n: int, at: float, contract: str = "todo") -> None:
    _send(view, "check-start", at=at, contract=contract, id=f"c{n}")


def _done(view: RunView, n: int, at: float, passed: bool = True, contract: str = "todo", **data: Any) -> None:
    _send(view, "check-done", at=at, contract=contract, id=f"c{n}", passed=passed, **data)


def _verdict(view: RunView, at: float, failed: dict[int, str]) -> None:
    rows = [{"id": c["id"], "verdict": "refuted" if n in failed else "verified", "evidence": failed.get(n, "")} for n, c in enumerate(view.checks)]
    _send(view, "verdict", at=at, n=1, outcome="fail" if failed else "pass", verified=len(rows) - len(failed), total=len(rows), checks=rows, others_failing=0)


def _lines(view: RunView, now: float) -> list[str]:
    size = view.console.size
    shown = Console(record=True, file=io.StringIO(), width=size.width + 40, height=size.height, color_system=None, _environ={})
    shown.print(stage.draw(view, now))
    return [line.rstrip() for line in shown.export_text().splitlines()]


def _wire(lines: list[str]) -> str:
    return lines[stage.WIRE]


def _owl_columns(lines: list[str]) -> list[int]:
    rows = lines[stage.AREA_TOP : stage.WIRE]
    return [column for row in rows for column, char in enumerate(row) if char in OWL]


def _style(view: RunView, now: float, row: int, text: str) -> str:
    """The style of ``text`` in a row of the stage."""
    line = stage.draw(view, now).renderables[row]  # type: ignore[union-attr]
    at = line.plain.index(text)
    return " ".join(str(span.style) for span in line.spans if span.start <= at < span.end)


# -- where it is drawn ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("width", "height", "colour", "large"),
    [(84, 24, "truecolor", True), (200, 60, "256", True), (83, 24, "truecolor", False), (84, 23, "truecolor", False), (120, 40, "standard", False), (120, 40, None, False)],
)
def test_the_stage_is_drawn_where_there_is_room_and_colour(width: int, height: int, colour: str | None, large: bool) -> None:
    view = _view()
    view.console = _console(width, height, colour)
    _turn(view)
    shown = Console(record=True, file=io.StringIO(), width=width, height=height, color_system=None, _environ={})
    shown.print(runblock.draw(view, 5.0))
    text = shown.export_text()
    assert ("ctrl+c" in text) is large
    assert ("╭───╮" in text and "never edits your code" in text) is not large


def test_an_error_in_the_stage_draws_the_block_of_before_and_is_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    view = _view(width=100, height=40)
    _turn(view)
    monkeypatch.setattr(owl, "frame", lambda *args, **options: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        stage.draw(view, 5.0)
    caplog.set_level("DEBUG", logger="contexer.cli.runblock")
    shown = Console(record=True, file=io.StringIO(), width=100, height=40, color_system=None, _environ={})
    shown.print(runblock.draw(view, 5.0))
    assert "never edits your code" in shown.export_text()
    assert "ZeroDivisionError" in caplog.text


# -- its size ---------------------------------------------------------------------------------------------


WIDE = "タスクを削除する前に確認 🗑️ " * 12


@pytest.mark.parametrize("count", [0, 1, 7, 17, 40])
@pytest.mark.parametrize(("width", "height"), [(84, 24), (100, 30), (160, 50)])
def test_every_frame_of_a_run_has_one_height_and_fits(width: int, height: int, count: int) -> None:
    view = _view(count, goal=WIDE, width=width, height=height, budget_usd=5.0)
    for check in view.checks:
        check["description"] = WIDE
    frames: list[list[str]] = [_lines(view, 0.5)]

    def look(*times: float) -> None:
        frames.extend(_lines(view, now) for now in times)

    _send(view, "phase-quiet", WIDE, at=1, actor="contexer", agent="planner", model="m" * 200)
    look(1.5, 90)
    _turn(view, at=100)
    _call(view, "Read", WIDE, at=101)
    _call(view, "Bash", WIDE, at=102, running=True, files=3)
    _send(view, "agent-says", WIDE, at=103, tokens=165_600, usage={"input": 56_500, "cache_read": 108_000, "output": 1_000, "calls": 6}, cost_usd=0.4)
    look(103.5, 200)
    _send(view, "agent-idle", at=201)
    look(240, 500)
    _send(view, "agent-done", at=501, n=1, status="completed", seconds=400.0, files=3, spent_usd=0.4)
    look(501.5)
    _replay(view, at=502)
    look(502.5)
    for n in range(count):
        _start(view, n, at=510 + n * 2)
        look(*(510 + n * 2 + part * FLIGHT / 5 for part in range(6)))
        _done(view, n, at=511.5 + n * 2, passed=n % 2 == 0)
    _verdict(view, 700, {n: WIDE for n in range(1, count, 2)})
    look(700.5)
    _turn(view, at=710, n=2)
    for n in range(4):
        _call(view, "Edit", WIDE, at=711 + n)
    _send(view, "agent-says", WIDE, at=716)
    look(716.5)

    assert {len(lines) for lines in frames} == {stage.HEIGHT} and stage.HEIGHT <= height - 1
    assert max(cell_len(line) for lines in frames for line in lines) <= width


def test_a_newline_or_a_control_character_in_a_text_stays_in_its_line() -> None:
    nasty = "one\ntwo\r\nthree\tfour\x1b[2Jfive [red]six[/]"
    view = _view(goal=nasty)
    view.agent = f"evil\x1b[2J{AGENT}"
    view.checks[0]["description"] = nasty
    _verdict(view, 1, {0: nasty})
    _turn(view, at=2)
    view.coder_model = nasty
    _call(view, "Bash", nasty, at=3)
    _send(view, "agent-says", nasty, at=4)
    for now in (4.5, 300.0):
        lines = _lines(view, now)
        assert len(lines) == stage.HEIGHT
        assert not any(char < " " or "\x7f" <= char <= "\x9f" for line in lines for char in line)
        assert "one two three four␛[2Jfive [red]six[/]" in lines[1]
        assert max(map(cell_len, lines)) <= 84


def test_an_emoji_that_rich_counts_as_one_cell_and_a_terminal_draws_in_two_does_not_widen_a_row() -> None:
    """⚠ and ❤ are one cell; the selector after them makes many terminals draw two, and a full row would be cut or wrap."""
    view = _view(goal="⚠\ufe0f ❤\ufe0f ask")
    _turn(view)
    _call(view, "Bash", "echo ⚠\ufe0f", at=1, running=True)
    text = "\n".join(_lines(view, 2.0))
    assert "⚠ ❤ ask" in text and "Run echo ⚠" in text and "\ufe0f" not in text


# -- the head and the steps ---------------------------------------------------------------------------------


def test_the_head_has_the_goal_the_clock_and_the_money() -> None:
    view = _view(budget_usd=5.0)
    assert _lines(view, 65.0)[1].endswith("run 1:05") and "$" not in _lines(view, 65.0)[1]  # no cost reported is not $0.00
    view.spent_usd = 0.4
    line = _lines(view, 65.0)[1]
    assert line.startswith("   Ask before a task is deleted") and line.endswith("run 1:05 · $0.40 of $5.00")


def test_the_steps_are_one_line_with_the_current_one_bold_and_the_attempt_at_the_right() -> None:
    view = _view()
    _turn(view)
    lines = _lines(view, 5.0)
    assert lines[3].split() == ["draft", "approve", "build", "prove", "review", "hand", "off", "attempt", "1", "of", "3"]
    assert _style(view, 5.0, 3, "build") == "bold" and _style(view, 5.0, 3, "draft") == "" and _style(view, 5.0, 3, "review") == "dim"
    assert [len(part) for part in lines[4].split()] == [5, 7, 5, 5, 6, 8]  # a bar under each
    assert len({str(stage.draw(view, 5 + tick / 8).renderables[4].spans) for tick in range(8)}) > 1  # type: ignore[union-attr]


# -- the wire ---------------------------------------------------------------------------------------------


def test_the_wire_has_a_mark_for_each_check_as_the_replay_leaves_it() -> None:
    view = _view(4)
    assert [char for char in _wire(_lines(view, 1.0)) if char not in " ─"] == ["○"] * 4
    _replay(view, at=10)
    _start(view, 0, at=11)
    _done(view, 0, at=12)
    _start(view, 1, at=13)
    _done(view, 1, at=14, passed=False)
    _start(view, 2, at=15)
    assert [char for char in _wire(_lines(view, 17.0)) if char not in " ─"] == ["✓", "✗", "●", "○"]
    assert "green" in _style(view, 17.0, stage.WIRE, "✓") and "red" in _style(view, 17.0, stage.WIRE, "✗")


def test_a_check_that_could_not_be_tried_is_not_marked_as_failed_during_the_replay() -> None:
    view = _view(4)
    _replay(view, at=10)
    for n, verdict in enumerate(({"verdict": "verified"}, {"verdict": "unverified"}, {"verdict": "refuted"}, {})):
        _start(view, n, at=11 + n)
        _done(view, n, at=11.5 + n, passed=n in (0, 3), **verdict)
    assert [char for char in _wire(_lines(view, 20.0)) if char not in " ─"] == ["✓", "?", "✗", "✓"]  # the last event says only that it passed
    assert "yellow" in _style(view, 20.0, stage.WIRE, "?")


def test_with_no_checks_and_before_the_first_second_it_is_drawn() -> None:
    view = _view(0)
    _turn(view, at=5)
    for now in (-1.0, 0.0, 4.0):  # the clock of the drawing may be a little behind the event's
        assert len(_lines(view, now)) == stage.HEIGHT


def test_the_verdict_marks_a_check_that_could_not_be_checked() -> None:
    view = _view(2)
    rows = [{"id": "c0", "verdict": "verified"}, {"id": "c1", "verdict": "unverified", "evidence": "the page did not load"}]
    _send(view, "verdict", at=5, n=1, outcome="needs_action", checks=rows, others_failing=0)
    lines = _lines(view, 6.0)
    assert [char for char in _wire(lines) if char not in " ─"] == ["✓", "?"]
    assert "the page did not load" in "\n".join(lines)


def test_more_checks_than_fit_are_counted_at_each_end_around_the_current_one() -> None:
    view = _view(40)
    _replay(view, at=1)
    for n in range(20):
        _start(view, n, at=2 + n)
        _done(view, n, at=2.5 + n)
    _start(view, 20, at=30)
    wire = _wire(_lines(view, 35.0))
    marks = [char for char in wire if char in "✓●○"]
    before, after = int(wire.split()[1]), int(wire.split()[-2])
    assert wire.split()[0] == "‹" and wire.split()[-1] == "›"
    assert before + len(marks) + after == 40 and before + marks.index("●") == 20
    assert before > 0 and after > 0


@pytest.mark.parametrize("count", [1, 7, 13, 17, 40])
def test_the_owl_stands_over_the_check_under_replay(count: int) -> None:
    view = _view(count)
    _replay(view, at=1)
    for n in range(count):
        _start(view, n, at=10 + n * 3)
        lines = _lines(view, 12 + n * 3)
        columns = _owl_columns(lines)
        assert abs((min(columns) + max(columns)) / 2 - _wire(lines).index("●")) <= 2
        assert min(columns) >= 0 and max(columns) < 84
        _done(view, n, at=12.5 + n * 3)


def test_it_flies_in_an_arc_and_stays_under_the_steps() -> None:
    view = _view(7)
    _replay(view, at=1)
    _start(view, 6, at=10)
    tops, middles = [], []
    for part in range(1, 10):
        lines = _lines(view, 10 + FLIGHT * part / 10)
        rows = [row for row in range(stage.AREA_TOP, stage.WIRE) if any(char in OWL for char in lines[row])]
        tops.append(max(rows))
        middles.append(sum(_owl_columns(lines)) / len(_owl_columns(lines)))
        assert not any(char in OWL for line in lines[: stage.AREA_TOP] + lines[stage.WIRE :] for char in line)
    assert middles == sorted(middles)
    assert tops[4] < tops[0] <= stage.WIRE - 1  # its feet leave the wire and come back to it


@pytest.mark.parametrize("mood", owl.GESTURES)
@pytest.mark.parametrize("place", [0, 3, 6])
def test_no_gesture_covers_a_text(monkeypatch: pytest.MonkeyPatch, mood: str, place: int) -> None:
    """Every word of the stage is the same with the owl and without it, whatever it does and wherever it stands."""
    view = _view(7)
    _verdict(view, 1, {1: "got 3", 4: "the dialog stayed open"})
    _turn(view, at=2)
    _call(view, "Read", "src/app.js", at=3)
    _send(view, "agent-says", "The count is read too early.", at=4)
    view.cues.place_from = view.cues.place_to = place
    for tick in range(16):
        monkeypatch.setattr(stage.gestures, "gesture", lambda view, now: stage.gestures.Gesture(mood, 0.0))
        lines = _lines(view, 5 + tick / 8)
        text = "\n".join(lines)
        for word in ("✗ The dialog names", "got 3", "✗ Escape keeps", "the dialog", "Read src/app.js"):
            assert word in text, (mood, place, text)
        assert max(_owl_columns(lines)) < 84


# -- what happens now, and who does it ------------------------------------------------------------------------


def test_the_coding_agents_call_is_the_line_and_its_name_model_and_counts_are_under_it() -> None:
    view = _view()
    _turn(view)
    _call(view, "Read", "src/app.js", at=5)
    _call(view, "Edit", "src/app.js", at=6, files=1)
    _call(view, "Bash", "npm test", at=10, running=True)
    _send(view, "agent-usage", at=11, tokens=12_431, cost_usd=0.31)
    lines = _lines(view, 20.0)
    assert lines[stage.NOW] == "   Run npm test"
    assert lines[stage.NOW + 1] == "   opencode · azure/DeepSeek-V4.1 · this turn 0:20"
    assert lines[stage.NOW + 2] == "   3 tool calls · 1 file changed · 12.4k tokens · $0.31"
    area = "\n".join(lines[stage.AREA_TOP : stage.WIRE])
    assert "Read src/app.js" in area and "Edit src/app.js" in area and "Run npm test" not in area
    assert _lines(view, 65.0)[stage.NOW] == "   Run npm test · this call 55s"


def test_tokens_drop_whole_parts_where_there_is_no_room() -> None:
    usage = {"input": 56_500, "cache_read": 108_000, "output": 1_000, "calls": 6}
    for width, kept in ((84, "$0.40 · 56.5k tokens in"), (160, "56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls")):
        view = _view(width=width, height=30)
        _turn(view)
        _call(view, "Edit", "app.js", at=5, files=2)
        _send(view, "agent-usage", at=6, tokens=165_500, usage=usage, cost_usd=0.4)
        assert _lines(view, 7.0)[stage.NOW + 2].endswith(kept)


def test_a_silent_model_is_said_with_how_long_and_as_a_warning_after_three_minutes() -> None:
    view = _view()
    _turn(view)
    _send(view, "agent-idle", at=10)
    assert _lines(view, 30.0)[stage.NOW] == "   Writing the code"
    assert _lines(view, 50.0)[stage.NOW] == "   No answer from azure/DeepSeek-V4.1 for 40s"
    assert _lines(view, 200.0)[stage.NOW] == "   ! No answer from azure/DeepSeek-V4.1 for 3m 10s"
    assert "yellow" in _style(view, 200.0, stage.NOW, "No answer") and "yellow" not in _style(view, 50.0, stage.NOW, "No answer")


def test_one_of_contexers_agents_is_named_with_its_model_and_that_it_only_reads() -> None:
    view = _view()
    _send(view, "phase-quiet", "Reading the code for the cause", at=2, actor="contexer", agent="diagnoser", model="gpt-5.4")
    lines = _lines(view, 16.0)
    assert lines[stage.NOW] == "   Reading the code for the cause"
    assert lines[stage.NOW + 1] == "   Contexer's Diagnoser (gpt-5.4, reads only) · this step 0:14"


def test_a_project_command_is_contexers() -> None:
    view = _view()
    _send(view, "command-start", "Running npm run test", at=41, name="test", command="npm run test")
    lines = _lines(view, 60.0)
    assert lines[stage.NOW] == "   Running npm run test"
    assert lines[stage.NOW + 1] == "   Contexer · a command of this project · this step 0:19"


def test_a_replay_names_the_check_the_browser_and_how_far_it_is() -> None:
    view = _view()
    _replay(view, at=10)
    assert "Proving 7 checks in Chromium" in _lines(view, 11.0)[stage.NOW]
    _start(view, 0, at=12)
    _done(view, 0, at=13, passed=False)
    assert NAMES[0] in _lines(view, 13.1)[stage.NOW]  # not another text for the moment between two checks
    _start(view, 1, at=13.5)
    lines = _lines(view, 16.0)
    assert lines[stage.NOW].strip() == NAMES[1]
    assert lines[stage.NOW + 1].strip() == "Chromium 131.0 (headless) · check 2 of 7 · 1 failed · this replay 0:06"


def test_an_earlier_check_is_not_said_to_be_one_of_this_run() -> None:
    view = _view()
    _send(view, "phase-quiet", "Replaying the earlier checks before the first turn", at=1, actor="chromium", proving=2)
    _start(view, 3, at=2, contract="older")
    assert _lines(view, 3.0)[stage.NOW] == "   Replaying the earlier checks before the first turn"  # all of them are
    _replay(view, at=10)
    _start(view, 0, at=12)
    _done(view, 0, at=13)
    _start(view, 3, at=14, contract="older")
    assert _lines(view, 16.0)[stage.NOW] == "   A check of an earlier contract"


def test_an_earlier_check_that_failed_is_not_blamed_on_a_check_of_this_run() -> None:
    view = _view()
    _replay(view, at=10)
    _start(view, 0, at=12)
    _done(view, 0, at=13)
    _start(view, 3, at=14, contract="older")
    _done(view, 3, at=15, passed=False, contract="older")
    for now in (15.1, 15.8, 20.0):
        lines = _lines(view, now)
        assert lines[stage.NOW] == "   A check of an earlier contract"
        assert "check 2 of 7 · 1 failed" in lines[stage.NOW + 1]
    _start(view, 1, at=21)
    assert _lines(view, 22.0)[stage.NOW].strip() == NAMES[1]


def test_before_the_first_check_the_replay_says_how_many_there_are() -> None:
    view = _view()
    _replay(view, at=10)
    assert _lines(view, 29.0)[stage.NOW + 1] == "   Chromium 131.0 (headless) · 7 checks to replay · this replay 0:19"
    _start(view, 0, at=30)
    assert "check 1 of 7" in _lines(view, 31.0)[stage.NOW + 1]
    _done(view, 0, at=32)
    assert "check 1 of 7" in _lines(view, 32.5)[stage.NOW + 1]  # the one that ended, not the next
    one = _view(1)
    _replay(one, at=10)
    assert "1 check to replay" in _lines(one, 11.0)[stage.NOW + 1]


@pytest.mark.parametrize("after_a_replay", [False, True])
def test_the_browser_at_something_else_than_a_replay_has_a_step(after_a_replay: bool) -> None:
    view = _view(2)
    if after_a_replay:
        _replay(view, at=1)
        for n in range(2):
            _start(view, n, at=2 + n)
            _done(view, n, at=2.5 + n)
    _send(view, "phase-quiet", "Looking at the pages no check ended on", at=10, actor="chromium")
    lines = _lines(view, 20.0)
    assert lines[stage.NOW] == "   Looking at the pages no check ended on"
    assert lines[stage.NOW + 1].endswith("· this step 0:10") and "check" not in lines[stage.NOW + 1]
    if after_a_replay:  # and a check that is replayed once more is one again
        _start(view, 1, at=21)
        lines = _lines(view, 23.0)
        assert lines[stage.NOW].strip() == NAMES[1]
        assert "this replay" in lines[stage.NOW + 1] and "check 2 of 2" not in lines[stage.NOW + 1]


def test_who_works_says_which_replay_the_marks_are_of_where_there_is_room() -> None:
    view = _view(width=100, height=30)
    _turn(view)
    assert "last replay" not in _lines(view, 5.0)[stage.NOW + 1]
    _verdict(view, 10, {1: "x"})
    _send(view, "phase-quiet", "Reading the code for the cause", at=11, actor="contexer", agent="diagnoser", model="gpt-5.4")
    assert _lines(view, 12.0)[stage.NOW + 1].endswith("this step 0:01 · last replay: 6 of 7 proven")
    _turn(view, at=20, n=2)
    assert _lines(view, 25.0)[stage.NOW + 1] == "   opencode · azure/DeepSeek-V4.1 · this turn 0:05 · last replay: 6 of 7 proven"
    view.console = _console(84)
    view.coder_model = "azure/a-deployment-with-a-long-name"
    assert _lines(view, 25.0)[stage.NOW + 1] == "   opencode · azure/a-deployment-with-a-long-name · this turn 0:05"


def test_only_a_pass_is_green_and_what_failed_is_red() -> None:
    view = _view(3)
    _replay(view, at=1)
    _start(view, 0, at=2)
    _done(view, 0, at=3, passed=False)
    assert "red" in _style(view, 4.0, stage.NOW + 1, "1 failed")
    _verdict(view, 5, {0: "x"})
    assert "green" not in _style(view, 6.0, stage.NOW, "2 of 3 proven")
    _verdict(view, 7, {})
    assert "green" in _style(view, 8.0, stage.NOW, "3 of 3 proven")


def test_what_was_refuted_is_named_before_what_could_not_be_tried() -> None:
    view = _view(5)
    rows = [{"id": f"c{n}", "verdict": "refuted" if n == 4 else "unverified", "evidence": "x"} for n in range(5)]
    _send(view, "verdict", at=5, n=1, outcome="fail", checks=rows, others_failing=0)
    assert f"✗ {NAMES[4]}" in _lines(view, 6.0)[stage.AREA_TOP]


# -- what failed -------------------------------------------------------------------------------------------


def test_failed_checks_say_what_the_browser_saw_after_the_verdict_and_through_the_repair() -> None:
    view = _view()
    _turn(view)
    _replay(view, at=20)
    for n in range(7):
        _start(view, n, at=21 + n)
        _done(view, n, at=21.5 + n, passed=n not in (1, 3, 4, 6))
    _verdict(view, 30, {1: "expected 'Buy milk', got 'undefined'", 3: "x", 4: "the dialog stayed open", 6: "Buy milk came back"})
    text = "\n".join(_lines(view, 33.0))
    assert "✗ The dialog names the task" in text and "got 'undefined'" in text and "the dialog stayed open" in text
    assert "and 1 more" in text and "3 of 7 proven" in text
    _turn(view, at=40, n=2)
    _call(view, "Read", "src/app.js", at=41)
    text = "\n".join(_lines(view, 42.0))
    assert "✗ The dialog names the task" in text and "got 'undefined'" in text and "and 2 more" in text and "Read src/app.js" in text
    _replay(view, at=50)
    assert "got 'undefined'" not in "\n".join(_lines(view, 51.0))  # what the last attempt saw is not this replay's


# -- held still --------------------------------------------------------------------------------------------


def _picture(view: RunView, now: float) -> list[str]:
    return [f"{line.plain}{line.spans}" for line in stage.draw(view, now).renderables[2 : stage.NOW]]  # type: ignore[union-attr]


@pytest.mark.parametrize(("value", "still"), [("1", True), ("true", True), ("", False), ("0", False), ("no", False)])
def test_a_setting_holds_everything_still(monkeypatch: pytest.MonkeyPatch, value: str, still: bool) -> None:
    monkeypatch.setenv(stage.STILL_SWITCH, value)
    view = _view()
    _turn(view)
    _send(view, "agent-busy", "Thinking", at=1)
    assert (len({str(_picture(view, 2 + tick / 8)) for tick in range(40)}) == 1) is still


def test_held_still_it_is_at_the_next_check_without_a_flight_and_the_words_are_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    view = _view()
    _replay(view, at=1)
    _start(view, 3, at=10)
    moving = _lines(view, 10.4)
    monkeypatch.setenv(stage.STILL_SWITCH, "1")
    lines = _lines(view, 10.4)
    assert _picture(view, 10.1) == _picture(view, 10.4) == _picture(view, 15.0)
    columns = _owl_columns(lines)
    assert math.isclose((min(columns) + max(columns)) / 2, _wire(lines).index("●"), abs_tol=2)
    assert lines[stage.NOW :] == moving[stage.NOW :]


@pytest.mark.parametrize("passed", [True, False])
def test_held_still_a_result_is_shown_over_its_own_check(monkeypatch: pytest.MonkeyPatch, passed: bool) -> None:
    monkeypatch.setenv(stage.STILL_SWITCH, "1")
    view = _view(3)
    _replay(view, at=1)
    _start(view, 0, at=5)
    _done(view, 0, at=8, passed=passed)
    own = _picture(view, 8.005)[stage.AREA_TOP - 2 : stage.WIRE - 2]
    _start(view, 1, at=8.01)  # the next one begins as it ends, and the result is held
    assert _picture(view, 8.3)[stage.AREA_TOP - 2 : stage.WIRE - 2] == own
    lines = _lines(view, 8.7)
    columns = _owl_columns(lines)
    assert abs((min(columns) + max(columns)) / 2 - _wire(lines).index("●")) <= 2


@pytest.mark.parametrize("mood", owl.GESTURES)
def test_every_gesture_held_still_has_its_eyes_as_it_should(mood: str) -> None:
    """The one moment that is drawn is not a blink, and not the hidden eyes of a failure."""
    eyes = owl._pose(mood, stage.STILL_AT, False)[0]
    assert not (eyes in owl._OPEN and stage.STILL_AT % 2 < 1 / 6) and eyes != "away"
    assert stage.STILL_AT % 1.6 >= 1


def test_the_goal_heads_the_stage_before_the_first_checks_are_known() -> None:
    """Seen in a real run of an approved contract: "Getting ready" stood there for the whole planning step."""
    view = RunView(_console(), goal="Ask before a task\nis deleted", agent=AGENT)
    view._refresh = lambda: None  # type: ignore[method-assign]
    _send(view, "phase-quiet", "Reading the project to plan the work", actor="contexer", agent="planner")
    assert "Ask before a task is deleted" in _lines(view, 2.0)[1]


# -- the hand-off, and the terminal's tab ---------------------------------------------------------------------


def test_the_owl_carries_the_letter_while_the_pull_request_is_opened_and_leaves_nothing() -> None:
    console = _console(100, 30)
    with stage.handing_over(console, "Opening a pull request"):
        pass
    written = console.file.getvalue()  # type: ignore[attr-defined]
    assert "Opening a pull request" in written and "▀" in written
    terminal = Terminal(100, 30)
    terminal.feed(written)
    assert not "".join(terminal.held()).strip()


def test_every_moment_of_the_hand_off_has_one_height_and_fits() -> None:
    for tenth in range(80):
        lines = stage._letter("Opening a pull request " * 9, tenth / 10, 84, still=False)
        assert len(lines) == len(stage._letter("x", 0.0, 84, still=False))
        assert all(line.cell_len <= 84 for line in lines)
    assert stage._letter("x", 1.0, 84, still=True) == stage._letter("x", 7.3, 84, still=True)


def test_a_small_terminal_hands_over_with_the_line_it_had(monkeypatch: pytest.MonkeyPatch) -> None:
    console = _console(60, 20)
    with stage.handing_over(console, "Opening a pull request"):
        pass
    written = console.file.getvalue()  # type: ignore[attr-defined]
    assert "Opening a pull request" in written and "▀" not in written


def _titles(view: RunView) -> list[str]:
    return re.findall(r"\x1b]0;(.*?)\x07", view.console.file.getvalue())  # type: ignore[attr-defined]


def test_the_tab_says_how_far_the_run_is_and_is_given_back() -> None:
    view = _view(3)
    _turn(view, 1.0)
    _call(view, "read", "src/app.js", 2.0)
    _replay(view, 3.0)
    _start(view, 0, 4.0)
    _done(view, 0, 5.0)
    _verdict(view, 6.0, {1: "got 2 left"})
    view.stop()
    titles = _titles(view)
    assert "contexer: build, attempt 1 of 3" in titles
    assert "contexer: prove, 1 of 3" in titles
    assert titles[-1] == ""
    assert all(one != two for one, two in zip(titles, titles[1:]))  # said once, not at every event


def test_the_tab_is_left_alone_without_a_terminal_of_its_own() -> None:
    file = io.StringIO()  # FORCE_COLOR in a CI job: Rich calls it a terminal, and it is a log
    view = RunView(Console(file=file, force_terminal=True, color_system="truecolor", _environ={}), agent=AGENT, max_attempts=3)
    view._refresh = lambda: None  # type: ignore[method-assign]
    _turn(view, 1.0)
    view.stop()
    assert "\x1b]0;" not in file.getvalue()


def test_a_replay_of_a_resumed_run_says_its_attempt_and_blames_no_earlier_contract() -> None:
    """A run that was cut off while it proved goes on with no coding turn, so nothing named the attempt."""
    view = RunView(_console(), agent=AGENT, max_attempts=3)
    view._refresh = lambda: None  # type: ignore[method-assign]
    _send(view, "phase", "Attempt 2: proving 3 checks in Chromium", at=1.0, n=2, proving=3, actor="chromium")
    _start(view, 0, 2.0)
    shown = "\n".join(_lines(view, 3.0))
    assert "earlier contract" not in shown  # whose checks they are is not known
    assert "attempt 2 of 3" in shown


def test_a_fault_in_the_picture_does_not_stop_the_hand_off(monkeypatch: pytest.MonkeyPatch) -> None:
    def fault(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("no such picture")

    monkeypatch.setattr(stage.owl, "frame", fault)
    console, did = _console(100, 30), []
    with stage.handing_over(console, "Opening a pull request"):
        did.append("pushed")
    assert did == ["pushed"]
    assert "Opening a pull request" in console.file.getvalue()  # type: ignore[attr-defined]


@pytest.mark.parametrize(("still", "times"), [("1", 2), ("", 8)])
def test_a_picture_that_holds_still_is_drawn_less_often(monkeypatch: pytest.MonkeyPatch, still: str, times: int) -> None:
    """Only its clock changes, and every drawing is some kilobytes: that counts over SSH."""
    monkeypatch.setenv("CONTEXER_NO_MOTION", still)
    view = RunView(_console(), agent=AGENT, max_attempts=3)
    view.start()
    assert view._live is not None and view._live.refresh_per_second == times
    view.stop()
