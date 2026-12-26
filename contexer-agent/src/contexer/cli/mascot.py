"""The mascot of the live block, and the bar of a replay: the parts of the run view that move (issue 232).

A small face at the top of the block that is redrawn in a terminal. It says at a glance what the run is
at: it watches while the coding agent works, reads while one of Contexer's own agents reads, opens its
eyes wide while the browser replays the checks, dozes when the model has sent nothing for minutes, and
smiles or winces at a verdict. It is drawn from the run's clock, so it blinks and glances without any
state of its own.

It never reaches a log: ``--plain``, ``--json``, a pipe and a CI job have no block (``runview.py``), so
they have no mascot. Where the terminal cannot encode the box characters it is drawn in ASCII.
"""

from __future__ import annotations

from rich.text import Text

from contexer.cli import term

# Frames a second. The block is redrawn eight times a second; a face that changed that often would flicker.
FRAMES_PER_SECOND = 4

# What is between the cheeks, three characters wide, frame by frame: (as drawn, in ASCII).
_WATCH = [("o o", "o o")] * 5 + [("oo ", "oo ")] * 2 + [("o o", "o o")] * 3 + [(" oo", " oo")] * 2 + [("o o", "o o")] * 3 + [("- -", "- -")]
_READ = [("• •", ". .")] * 14 + [("- -", "- -")] * 2
_PROVE = [("◉ ◉", "O O")] * 3 + [("● ●", "0 0")]
_FACES: dict[str, list[tuple[str, str]]] = {
    "idle": [("o o", "o o")] * 15 + [("- -", "- -")],
    "watch": _WATCH,  # the coding agent works
    "read": _READ,  # one of Contexer's own agents reads
    "prove": _PROVE,  # the browser replays the checks
    "quiet": [("- -", "- -")],  # nothing from the model for a while
    "asleep": [("z z", "z z")],  # nothing for minutes
    "pass": [("^ ^", "^ ^")],
    "fail": [("> <", "> <")],
}
_FACE_STYLE = {"pass": "bold green", "fail": "bold red", "asleep": "yellow", "quiet": "dim"}
_BODY = (("╭───╮", "│", "╰─┬─╯"), (".---.", "|", "'-+-'"))

WIDTH = 5
MOODS = tuple(_FACES)


def face(mood: str, now: float) -> str:
    """The mascot's eyes for ``mood``, ``now`` seconds into the run."""
    frames = _FACES.get(mood) or _FACES["idle"]
    drawn, ascii_only = frames[int(max(0.0, now) * FRAMES_PER_SECOND) % len(frames)]
    return drawn if all(term._encodable(char) for char in drawn) else ascii_only


def rows(mood: str, now: float) -> list[Text]:
    """The mascot as three lines of the same width, to stand beside the first three lines of the block."""
    top, cheek, bottom = _BODY[0] if term._encodable(_BODY[0][0][0]) else _BODY[1]
    middle = Text(cheek, style="dim")
    middle.append(face(mood, now), style=_FACE_STYLE.get(mood, "bold"))
    middle.append(cheek, style="dim")
    return [Text(top, style="dim"), middle, Text(bottom, style="dim")]


def bar(done: int, total: int, width: int = 20) -> Text:
    """``━━━━━━━─────────────``: how much of a replay is behind it."""
    full, rest = ("━", "─") if term._encodable("━") else ("#", "-")
    filled = 0 if total <= 0 else min(width, round(width * min(done, total) / total))
    line = Text(full * filled, style="bold")
    line.append(rest * (width - filled), style="dim")
    return line
