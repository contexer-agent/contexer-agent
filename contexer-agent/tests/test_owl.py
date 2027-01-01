"""The owl of the run view (issue 625): every frame has one size, every gesture moves, and no colour lies."""

from __future__ import annotations

import colorsys
import io
import sys

import pytest
from rich.console import Console

from contexer.cli import owl, term

MOODS = (
    "idle", "draft", "ask", "think", "read", "search", "write", "run", "quiet", "asleep",
    "fly", "test", "pass", "fail", "puzzle", "back", "review", "letter", "warn", "glad",
)  # fmt: skip
EVERY = [(mood, left) for mood in MOODS for left in (False, True)]


def moments(start: float, seconds: float) -> list[float]:
    """Twelve moments a second, more than the block is redrawn."""
    return [start + i / 12 for i in range(round(seconds * 12) + 1)]


def painted(frame) -> list[list[str | None]]:
    """What a frame shows, as the colour of each pixel: two rows of pixels for a row of cells."""
    rows: list[list[str | None]] = []
    for cells in frame:
        up: list[str | None] = []
        low: list[str | None] = []
        for cell in cells:
            glyph, style = cell if cell else (" ", None)
            fore = style.color.name if style and style.color else None
            back = style.bgcolor.name if style and style.bgcolor else None
            up.append(fore if glyph == "▀" else back)
            low.append(fore if glyph == "▄" else back)
        rows += [up, low]
    return rows


def meaning(colour: str) -> str:
    """Which of the three colours with a meaning a person would call this one, or ""."""
    red, green, blue = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, _, saturation = colorsys.rgb_to_hls(red, green, blue)
    hue *= 360
    if saturation < 0.25:
        return ""
    if hue < 18 or hue > 340:
        return "red"
    if 38 <= hue <= 70:
        return "yellow"
    return "green" if 70 < hue < 170 else ""


def test_the_gestures_are_the_ones_the_run_view_asks_for():
    assert owl.GESTURES == MOODS
    assert (owl.COLUMNS, owl.ROWS, owl.CENTRE) == (32, 9, 16)


@pytest.mark.parametrize("mood,left", EVERY)
def test_every_frame_of_every_gesture_has_the_same_size(mood, left):
    for now in moments(0, 15):
        rows = owl.pixels(mood, now, left)
        assert [len(row) for row in rows] == [owl.COLUMNS] * owl.ROWS * 2
        assert set("".join(rows)) <= {".", *owl.PALETTE}
        assert [len(cells) for cells in owl.frame(mood, now, left)] == [owl.COLUMNS] * owl.ROWS


@pytest.mark.parametrize("mood,left", EVERY)
def test_something_moves_within_any_two_seconds(mood, left):
    for start in range(15):
        assert len({tuple(owl.pixels(mood, now, left)) for now in moments(start, 2)}) > 1, f"still from {start} s"


def test_no_two_gestures_look_the_same():
    played = {mood: tuple(tuple(owl.pixels(mood, now)) for now in moments(0, 7)) for mood in MOODS}
    assert len(set(played.values())) == len(MOODS)


def test_it_looks_the_way_it_flies():
    assert owl.pixels("fly", 1.0, left=True) != owl.pixels("fly", 1.0, left=False)


def test_the_owl_stands_around_its_centre():
    feet = owl.pixels("idle", 1.0)[-1]
    assert feet.strip(".") == "YY....YY"
    assert feet.index("Y") + len(feet.strip(".")) // 2 == owl.CENTRE


def test_an_unknown_mood_is_the_plain_owl():
    for now in moments(0, 7):
        assert owl.pixels("no such tool", now) == owl.pixels("idle", now)


@pytest.mark.parametrize("mood", MOODS)
def test_the_same_moment_gives_the_same_picture_whatever_the_clock_says(mood):
    for now in (-1e9, -0.5, 0, 1e9 + 0.3):
        assert owl.pixels(mood, now) == owl.pixels(mood, now)
        assert len(owl.frame(mood, now)) == owl.ROWS
    assert owl.pixels(mood, -3.0) == owl.pixels(mood, 0.0)


@pytest.mark.parametrize("mood,left", EVERY)
def test_green_red_and_yellow_are_left_to_what_they_mean(mood, left):
    used = {colour for now in moments(0, 7) for row in painted(owl.frame(mood, now, left)) for colour in row if colour}
    assert {meaning(colour) for colour in used} - {""} == ({"yellow"} if mood == "warn" else set())


def test_the_colours_that_mean_something_are_told_from_the_beak():
    assert [meaning(c) for c in ("#3fb950", "#f8625a", "#e3b341", "#f0a35e", "#5aa9ff")] == ["green", "red", "yellow", "", ""]


@pytest.mark.parametrize("mood", MOODS)
def test_a_frame_shows_the_pixels_and_an_empty_half_keeps_the_background_of_the_terminal(mood):
    for now in moments(0, 3):
        frame, drawn = owl.frame(mood, now), owl.pixels(mood, now)
        assert painted(frame) == [[owl.PALETTE.get(pixel) for pixel in row] for row in drawn]
        for r, cells in enumerate(frame):
            for c, cell in enumerate(cells):
                up, low = drawn[2 * r][c] != ".", drawn[2 * r + 1][c] != "."
                assert (cell is None) == (not up and not low)
                if cell:
                    assert cell[0] == ("▀" if up else "▄")
                    assert (cell[1].bgcolor is not None) == (up and low)


@pytest.mark.parametrize("lift", [0, 1, 2, 3, 7, 10])
def test_a_lifted_owl_is_that_many_pixels_higher_in_a_taller_frame(lift):
    still, lifted = painted(owl.frame("fly", 1.0)), painted(owl.frame("fly", 1.0, lift=lift))
    nothing: list[str | None] = [None] * owl.COLUMNS
    assert len(lifted) == 2 * owl.height(lift)
    assert lifted == [nothing] * (len(lifted) - len(still) - lift) + still + [nothing] * lift
    assert owl.height(lift) == owl.ROWS + (lift + 1) // 2


def test_an_owl_is_never_below_the_ground():
    assert owl.height(-4) == owl.ROWS
    assert owl.frame("fly", 1.0, lift=-4) == owl.frame("fly", 1.0)


class Tty(io.StringIO):
    """A file that says it is a terminal."""

    def isatty(self) -> bool:
        return True


def terminal(monkeypatch, system: str | None = "truecolor", env: dict[str, str] | None = None, tty: bool = True) -> Console:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    return Console(file=Tty() if tty else io.StringIO(), force_terminal=tty, color_system=system, _environ=env or {})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "system,drawn", [("truecolor", True), ("256", True), ("standard", False), ("windows", False), (None, False)]
)
def test_it_needs_256_colours(monkeypatch, system, drawn):
    assert owl.can_draw(terminal(monkeypatch, system)) is drawn


def test_it_needs_a_terminal(monkeypatch):
    assert not owl.can_draw(terminal(monkeypatch, tty=False))
    assert not owl.can_draw(term.plain_console(io.StringIO()))


def test_a_pipe_that_is_called_a_terminal_gets_no_owl(monkeypatch):
    """``FORCE_COLOR`` in a CI job: Rich calls the pipe a terminal, and nobody sees a redraw there."""
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    console = Console(file=io.StringIO(), color_system="truecolor", _environ={"FORCE_COLOR": "1"})
    assert console.is_terminal
    assert not owl.can_draw(console)


def test_no_color_is_obeyed_though_rich_still_names_a_colour_system(monkeypatch):
    console = terminal(monkeypatch, env={"NO_COLOR": "1"})
    assert console.color_system == "truecolor"
    assert not owl.can_draw(console)


def test_a_dumb_terminal_gets_no_owl(monkeypatch):
    assert not owl.can_draw(terminal(monkeypatch, env={"TERM": "dumb"}))


def test_it_needs_half_blocks(monkeypatch):
    console = terminal(monkeypatch)
    monkeypatch.undo()
    for encoding, drawn in (("ascii", False), ("utf-8", True)):
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding=encoding))
        assert owl.can_draw(console) is drawn
