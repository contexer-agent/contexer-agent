"""The owl of the live block: one gesture for each thing a run can be doing (issue 625).

It is drawn in pixels, two to a terminal cell, with half blocks. Each picture comes from the gesture's name
and the run's clock alone, so the owl has no state and a redraw at any moment gives the same picture. Which
event of a run asks for which gesture is not decided here.

Green, red and yellow mean proven, failed and "needs a person" everywhere in Contexer, so the owl has none of
them: the one yellow thing is the sign it holds up in ``warn``. Where ``can_draw`` says no, the small face of
``mascot.py`` is drawn in its place.
"""

from __future__ import annotations

import math
from functools import cache

from rich.console import Console
from rich.style import Style

from contexer.cli import term

GESTURES: tuple[str, ...] = (
    "idle",  # nothing to show: it blinks, and turns its head all the way round
    "draft",  # writes a list: the checks are drafted
    "ask",  # holds up a question: it waits for an answer
    "think",  # the model is thinking
    "read",
    "search",
    "write",
    "run",  # a command, in a small terminal
    "quiet",  # no answer for a while: it nods off
    "asleep",  # no answer for minutes
    "fly",  # to the next check
    "test",  # the browser replays a check: it looks closely
    "pass",  # a check is proven
    "fail",  # a check failed
    "puzzle",  # looks for the cause
    "back",  # puts files back
    "review",
    "letter",  # carries the pull request over
    "warn",  # holds up a warning: the run needs a person
    "glad",  # pleased, with nothing proven yet: no wings in the air
)

COLUMNS, ROWS = 32, 9  # of a frame, in cells: the owl, and room for what it holds
CENTRE = 16  # the column of the owl's middle in a frame
_LEFT, _TOP = 9, 6  # where the top left pixel of the owl itself is in a frame

# Every colour but the white and black of the eyes can be told from a white background and from a black one.
PALETTE = {
    "B": "#5aa9ff",  # the owl
    "D": "#2f78c4",  # its wings
    "L": "#bcdcff",  # its belly
    "W": "#f4f7fa",  # its eyes, and the letters on a screen
    "K": "#10141a",
    "Y": "#f0a35e",  # beak and feet
    "P": "#d3dde8",  # paper
    "I": "#8b98a6",  # what is written on it
    "S": "#3a4552",  # the frame of a screen, the cover of a book
    "Q": "#9fb0c0",  # glasses, and the stick of a sign
    "!": "#e3b341",  # the sign that a person is needed, and nothing else
}

# In a drawing "." is nothing, and "#" the colour it is given when it is put down.
_BODY = [
    ".B..........B.",
    ".BB........BB.",
    ".BBBBBBBBBBBB.",
    ".BBBBBBBBBBBB.",
    ".BBBBBBBBBBBB.",
    ".BBBBBBBBBBBB.",
    ".BBBBBBBBBBBB.",
    ".BBBBBYYBBBBB.",
    ".BBLLLLLLLLBB.",
    ".BBLLLLLLLLBB.",
    ".BBBLLLLLLBBB.",
    "...YY....YY...",
]
_HEAD = 7  # rows of the body that move with the head
_EYES = {
    "mid": ["WWWW", "WKKW", "WKKW", "WWWW"],
    "left": ["WWWW", "KKWW", "KKWW", "WWWW"],
    "right": ["WWWW", "WWKK", "WWKK", "WWWW"],
    "up": ["WKKW", "WKKW", "WWWW", "WWWW"],
    "down": ["WWWW", "WWWW", "WKKW", "WKKW"],
    "low-left": ["WWWW", "WWWW", "KKWW", "KKWW"],
    "low-right": ["WWWW", "WWWW", "WWKK", "WWKK"],
    "half": ["BBBB", "BBBB", "WKKW", "WWWW"],
    "shut": ["BBBB", "BBBB", "KKKK", "BBBB"],
    "happy": ["BBBB", "BKKB", "KBBK", "BBBB"],
    "hurt": ["BKBB", "BBKB", "BKBB", "BBBB"],  # the other eye is its mirror
    "away": ["BBBB", "BBBB", "BBBB", "BBBB"],  # the back of the head
}
_OPEN = ("mid", "left", "right", "up", "down", "low-left", "low-right")  # the eyes that blink
# The wing on the left: where its top left pixel goes, and the drawing. The one on the right is its mirror.
_WINGS = {
    "rest": (0, 8, ["D", "D"]),
    "up": (-4, 2, ["DD...", "DDDD.", ".DDDD", "..DDD"]),
    "down": (-4, 7, ["..DDD", ".DDDD", "DDDD.", "DD..."]),
    "hold": (-1, 7, [".D", "DD"]),
}
_QUESTION = ["###", "..#", ".##", "...", ".#."]
_EXCLAMATION = [".#.", ".#.", ".#.", "...", ".#."]
_SNORE = ["###", ".#.", "###"]


def _put(canvas: list[list[str]], x: int, y: int, drawing: list[str], ink: str = "") -> None:
    """Lay ``drawing`` over ``canvas``, its top left at ``x``, ``y`` from the top left of the owl."""
    for r, row in enumerate(drawing, _TOP + y):
        for c, pixel in enumerate(row, _LEFT + x):
            if pixel != "." and 0 <= r < len(canvas) and 0 <= c < COLUMNS:
                canvas[r][c] = ink if pixel == "#" else pixel


def _pose(mood: str, now: float, left: bool) -> tuple[str, str, str, int, int]:
    """The eyes, the left wing, the right wing, and how far the head is to the right and down."""
    ahead = "left" if left else "right"
    beat = int(now * 6)
    flap = "up" if beat % 2 else "down"
    match mood:
        case "read" | "review":
            return ("low-left", "down", "low-right", "down")[int(now * 3) % 4], "hold", "hold", 0, 0
        case "draft" | "write":
            return "low-right", "rest", "hold", 0, 0
        case "run":
            return "right", "rest", "hold" if beat % 2 else "rest", 0, 0
        case "search":
            return "right" if math.sin(now * 2.2) > 0 else "mid", "rest", "rest", 0, 0
        case "think":
            return "up", "rest", "rest", 0, 0
        case "quiet":
            return "half", "rest", "rest", 0, int(now) % 2
        case "asleep":
            return "shut", "rest", "rest", 0, 1
        case "fly" | "letter":
            return ahead, flap, flap, 0, 0
        case "test":
            return ("low-left", "down", "low-right")[int(now * 4) % 3], "rest", "rest", 0, int(now * 3) % 2
        case "pass":
            slow = "up" if beat % 4 < 2 else "down"
            return "happy", slow, slow, 0, 0
        case "glad":
            return "happy", "rest", "rest", 0, int(now * 2) % 2
        case "fail":
            return "hurt", "rest", "rest", 0, 0
        case "puzzle":
            return "up", "rest", "rest", 1 if int(now * 1.6) % 2 else -1, 0
        case "back":
            return "left", "hold", "rest", 0, 0
        case "ask" | "warn":
            return "mid", "rest", "hold", 0, 0
    turn = int((now % 7 - 5.6) / 0.35)  # once in seven seconds, the way owls do
    return ("right", "away", "away", "left")[turn] if 0 <= turn < 4 else "mid", "rest", "rest", 0, 0


def _put_owl(canvas: list[list[str]], mood: str, now: float, left: bool) -> None:
    eyes, left_wing, right_wing, tilt, sink = _pose(mood, now, left)
    if eyes in _OPEN and now % 2 < 1 / 6:
        eyes = "shut"
    _put(canvas, 0, _HEAD, _BODY[_HEAD:])
    _put(canvas, tilt, sink, _BODY[:_HEAD])
    _put(canvas, 2 + tilt, 3 + sink, _EYES[eyes])
    _put(canvas, 8 + tilt, 3 + sink, [row[::-1] for row in _EYES[eyes]] if eyes == "hurt" else _EYES[eyes])
    if mood in ("test", "review"):  # its reading glasses
        for x in (1, 7):
            _put(canvas, x + tilt, 2 + sink, [".QQQQ.", *["Q....Q"] * 4, ".QQQQ."])
        _put(canvas, 6 + tilt, 4 + sink, ["QQ"])
    if eyes == "away":
        _put(canvas, 6, _HEAD, ["BB"])
    else:
        _put(canvas, 6 + tilt, 6 + sink, ["YY", "YY"])
    x, y, wing = _WINGS[left_wing]
    _put(canvas, x, y, wing)
    x, y, wing = _WINGS[right_wing]
    _put(canvas, len(_BODY[0]) - x - len(wing[0]), y, [row[::-1] for row in wing])


def _put_things(canvas: list[list[str]], mood: str, now: float) -> None:
    """What the owl holds, and what is in the air around it."""
    match mood:
        case "read":
            _put(canvas, 1, 8, ["PPPPPSSPPPPP", "PIIIPSSPIIIP", "PPPPPSSPPPPP", "SSSSSSSSSSSS"])
            if int(now * 2.5) % 5 == 4:  # it turns the page
                _put(canvas, 7, 7, ["PP"] * 4)
        case "review":
            _put(canvas, 2, 8, ["SSSSSSSSSS", "PPPPPPPPPP", "PBPIIIIIPP", "PPPPPPPPPP"])
        case "draft" | "write":
            # A sheet that is filled line by line, with the pen at the end of the line. A draft is a list.
            written = now * 1.1 % 4
            _put(canvas, 14, 4, ["P" * 8] * 8)
            for line in range(3):
                width = max(0, min(5, int((written - line) * 6)))
                if mood == "write":
                    _put(canvas, 15 + line % 2, 5 + line * 2, ["I" * width])
                elif written > line:
                    _put(canvas, 15, 5 + line * 2, ["B." + "I" * (width - 1)])
            line = min(2, int(written))
            _put(canvas, 15 + min(4, int((written - line) * 6)), 1 + line * 2, ["..DD", ".DDB", ".DB.", "K..."])
        case "run":
            _put(canvas, 13, 3, ["S" * 9, *["SKKKKKKKS"] * 6, "S" * 9])
            _put(canvas, 15, 5, ["B." + "W" * min(3, int(now * 7) % 6)])
            _put(canvas, 15, 7, ["I" * (5 if int(now * 6) % 12 > 5 else 3)])
            _put(canvas, 12, 11, ["Q" * 11])
        case "search":
            lens = [".QQQ.", "Q...Q", "Q...Q", "Q...Q", ".QQQ.", "....QQ", ".....QQ"]
            _put(canvas, 13 + round(3 * math.sin(now * 2.2)), 2, lens)
        case "think":
            for i in range(int(now * 3) % 4):
                _put(canvas, 14 + i * 3, 1 - i * 2, ["BB", "BB"] if i else ["B"])
        case "asleep":
            for i in range(2):
                up = (now * 0.7 + i) % 2
                _put(canvas, 14 + round(up * 3), 1 - round(up * 3), _SNORE, "I" if up > 1.4 else "B")
        case "fail":
            if now % 1.6 < 1:  # it hides its eyes, then looks
                _put(canvas, 1, 3, ["DDDDD", "DDDDD", ".DDDD"])
                _put(canvas, 8, 3, ["DDDDD", "DDDDD", "DDDD."])
        case "puzzle":
            _put(canvas, 14, int(now * 1.6) % 2 - 3, _QUESTION, "B")
        case "back":
            _put(canvas, -6 - int(now * 4) % 4, 6, ["IIIIII", "PPPPPP", "PIIIIP", "PIIIIP", "PPPPPP", "PPPPPP"])
        case "ask" | "warn":
            bob = int(now * 2) % 2
            card, sign, ink = ("P", _QUESTION, "D") if mood == "ask" else ("!", _EXCLAMATION, "K")
            _put(canvas, 14, bob - 3, [card * 7] * 8 + ["...Q..."] * (7 - bob))
            _put(canvas, 16, bob - 1, sign, ink)
        case "letter":
            _put(canvas, 2, 8, ["PPPPPPPPPP", "PIPPPPPPIP", "PPIPPPPIPP", "PPPIIIIPPP"])


def pixels(mood: str, now: float, left: bool = False) -> list[str]:
    """The owl doing ``mood``, ``now`` seconds into the run: ``2 * ROWS`` rows of ``COLUMNS`` letters.

    A letter is a colour of ``PALETTE``, and "." is nothing. ``left`` is the way it looks when it flies or
    carries the letter. A mood that is not in ``GESTURES`` is drawn as ``idle``, and a time before the run
    as its first moment.
    """
    now = max(0.0, now)
    canvas = [["."] * COLUMNS for _ in range(2 * ROWS)]
    _put_owl(canvas, mood, now, left)
    _put_things(canvas, mood, now)
    return ["".join(row) for row in canvas]


@cache
def _cell(up: str, low: str) -> tuple[str, Style] | None:
    """Two pixels as one cell. A half with nothing in it sets no colour, so the terminal's own shows."""
    if up == low == ".":
        return None
    if up == ".":
        return "▄", Style(color=PALETTE[low])
    return "▀", Style(color=PALETTE[up], bgcolor=PALETTE.get(low))


def height(lift: int = 0) -> int:
    """How many rows of cells a frame has for an owl ``lift`` pixels above the ground."""
    return ROWS + (max(0, lift) + 1) // 2


def frame(mood: str, now: float, left: bool = False, lift: int = 0) -> list[list[tuple[str, Style] | None]]:
    """``pixels`` as ``height(lift)`` rows of ``COLUMNS`` cells, ``None`` for a cell with nothing in it.

    The last row is always the one on the ground. ``lift`` raises the owl by that many pixels, half a row
    each: the frame gets its extra rows at the top, and the rows below the owl are empty. So a caller keeps
    the last row where it is and lays the frame over what is there.
    """
    lift = max(0, lift)
    nothing = "." * COLUMNS
    drawn = [nothing] * (lift % 2) + pixels(mood, now, left) + [nothing] * lift
    return [[_cell(*pair) for pair in zip(up, low)] for up, low in zip(drawn[::2], drawn[1::2])]


def can_draw(console: Console) -> bool:
    """Whether the owl can be drawn here: a real terminal with 256 colours or more, and half blocks.

    Rich calls a pipe a terminal when ``FORCE_COLOR`` is set, as some CI jobs do: the file itself is asked too.
    Rich still names a colour system when ``NO_COLOR`` is set, and for a ``TERM=dumb`` that is given one, so
    both are asked for by themselves.
    """
    return (
        console.is_terminal
        and console.file.isatty()
        and not console.is_dumb_terminal
        and not console.no_color
        and not term.is_plain(console)
        and console.color_system in ("256", "truecolor")
        and term._encodable("▀")
    )
