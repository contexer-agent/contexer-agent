"""The live block of a run where the terminal has room for it: the owl on the wire of checks (issue 626).

From top to bottom, always ``HEIGHT`` rows: the goal, the run's clock and money; the steps of the run; the owl, and
beside it what failed and what the agent did last; a mark for each check; one line for what happens now and one under
it for who does it. ``runblock.py`` chooses between this and the smaller block, and draws that one if this raises.

Every line is a ``Text`` of its own, measured in cells. What the owl does and where it is come from ``gestures.py``.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from rich.cells import cell_len
from rich.console import Console, Group
from rich.live import Live
from rich.style import Style
from rich.text import Text

from contexer.cli import gestures, owl, runblock, term  # runblock: the module, not its names, it imports this one
from contexer.cli.usage import usage_parts

if TYPE_CHECKING:
    from contexer.cli.runview import RunView

# Set to 1, nothing moves: the owl stands, and no light runs under the step. The words are the same.
STILL_SWITCH = "CONTEXER_NO_MOTION"
# The moment of a gesture that is drawn then: no blink, a sheet with words on it, a thought with all its bubbles.
STILL_AT = 2.62

MIN_WIDTH, MIN_HEIGHT = 84, 24
# The rows: the area has room for the owl at the top of its flight.
HEIGHT = 23
AREA_TOP, WIRE, NOW = 6, 16, 18
AREA = WIRE - AREA_TOP
MARGIN = 3
# The first and the last check are this far from the sides, so that what the owl holds is never cut.
_EDGE = owl.CENTRE + 2
# Columns between two checks at least; what does not fit is counted at the ends.
_CLOSEST = 4
# How high a flight goes, in half rows.
_LIFT = 7
_ACCENT = "cyan"


def fits(console: Console) -> bool:
    """Whether this terminal has the room and the colours for the stage."""
    size = console.size
    return size.width >= MIN_WIDTH and size.height >= MIN_HEIGHT and owl.can_draw(console)


def is_still() -> bool:
    """Whether the person asked for a picture that does not move."""
    return os.environ.get(STILL_SWITCH, "").strip().lower() not in ("", "0", "false", "no")


def draw(view: RunView, now: float) -> Group:
    """The stage of ``view``, ``now`` seconds into the run: ``HEIGHT`` rows, none wider than the terminal."""
    width = view.console.size.width
    still = is_still()
    first, posts = _posts(view, width)
    steps, bars = _steps(view, now, width, still)
    lines = [
        Text(),
        _head(view, now, width),
        Text(),
        steps,
        bars,
        Text(),
        *_area(view, now, width, still, first, posts),
        _wire(view, width, first, posts),
        Text(),
        *_words(view, now, width, posts[_within(view.cues.place_to - first, posts)]),
        Text(),
        _row((MARGIN, Text("ctrl+c", style="bold")), (MARGIN + 7, Text("stop", style="dim"))),
    ]
    for line in lines:
        line.no_wrap, line.overflow = True, "ellipsis"
        line.truncate(width, overflow="ellipsis")
    return Group(*lines)


def _row(*pieces: tuple[int, Text]) -> Text:
    """One line with each piece at its column, from left to right."""
    line = Text()
    for column, piece in pieces:
        line.append(" " * (column - line.cell_len)).append_text(piece)
    return line


def _said(text: Any) -> str:
    """Text from outside as one line with nothing in it that a terminal obeys.

    Without U+FE0F, which asks for the colour form of an emoji: Rich counts ⚠ with it as one cell, many terminals draw two."""
    return " ".join(term.inert(str(text)).replace("\ufe0f", "").split())


def _cut(text: str, room: int, style: str = "") -> Text:
    line = Text(text, style=style)
    line.truncate(max(1, room), overflow="ellipsis")
    return line


def _char(fancy: str, plain: str) -> str:
    return fancy if term._encodable(fancy) else plain


def _head(view: RunView, now: float, width: int) -> Text:
    """``Ask before a task is deleted                         run 1:05 · $0.40 of $5.00``"""
    right = Text(f"run {runblock._clock(now)}", style="dim")
    if view.spent_usd:  # never $0.00: an agent that reports no cost has not spent nothing
        right.append(f" · ${view.spent_usd:.2f}" + (f" of ${view.budget_usd:.2f}" if view.budget_usd else ""))
    at = width - MARGIN - right.cell_len
    return _row((MARGIN, _cut(_said(view.goal or view.contract_id) or "Getting ready", at - 2 * MARGIN, "bold")), (at, right))


def _steps(view: RunView, now: float, width: int, still: bool) -> tuple[Text, Text]:
    """The plan of the run with the attempt at the right, and a bar under each step: a light runs under the one it is at."""
    at, dash = runblock.STEPS.index(view.step), _char("━", "=")
    names, bars = Text(" " * MARGIN), Text(" " * MARGIN)
    for index, step in enumerate(runblock.STEPS):
        gap, style = "   " if index else "", "" if index < at else "dim"
        names.append(gap).append(step, style="bold" if index == at else style)
        bars.append(gap)
        light = int(now * 9) % (len(step) + 3) - 3
        for column in range(len(step)):
            lit = index == at and (still or light <= column < light + 3)
            bars.append(dash, style=_ACCENT if lit else style)
    if view.attempt:
        attempt = Text(f"attempt {view.attempt}" + (f" of {view.max_attempts}" if view.max_attempts else ""), style="dim")
        names = _row((0, names), (width - MARGIN - attempt.cell_len, attempt))
    return names, bars


# -- the hand-off ----------------------------------------------------------------------------------------------


@contextmanager
def handing_over(console: Console, text: str) -> Iterator[None]:
    """While a pull request is opened: the owl carries the letter, and nothing of it stays. Without the room for it, a line."""
    if not fits(console):
        with console.status(f"[dim]{term.escape(text)}...[/]"):
            yield
        return
    began, still = time.monotonic(), is_still()

    def picture() -> Group:
        try:
            return Group(*_letter(text, time.monotonic() - began, console.size.width, still))
        except Exception:  # a fault in a picture is no reason to keep the work back
            return Group(Text(f"  {_said(text)}...", "dim"))

    with Live(get_renderable=picture, console=console, refresh_per_second=8, transient=True):
        yield


def _letter(text: str, now: float, width: int, still: bool) -> list[Text]:
    """The owl in the air with the letter, over what is being done."""
    lift = 2 if still else 2 + round(2 * math.sin(now * 2))
    sprite = owl.frame("letter", STILL_AT if still else now, lift=lift)
    sprite = [[None] * owl.COLUMNS] * (owl.height(4) - len(sprite)) + sprite
    lines = [_row((MARGIN, _picture(cells))) for cells in sprite]
    return [Text(), *lines, Text(), _row((MARGIN, _cut(_said(text), width - 2 * MARGIN, "bold")))]


# -- the checks ---------------------------------------------------------------------------------------------


def _posts(view: RunView, width: int) -> tuple[int, list[int]]:
    """The first check on the wire, and the column of each one that is on it: all of them, or the ones around the current one."""
    total, span = len(view.checks), width - 2 * _EDGE
    shown = min(total, span // _CLOSEST + 1)
    first = max(0, min(view.cues.place_to - shown // 2, total - shown))
    return first, [_EDGE + round(index * span / max(1, shown - 1)) for index in range(max(1, shown))]


def _within(index: int, posts: list[int]) -> int:
    return max(0, min(index, len(posts) - 1))


def _wire(view: RunView, width: int, first: int, posts: list[int]) -> Text:
    """``‹ 12 ─── ✓ ─── ✗ ─── ● ─── ○ ─── 8 ›``"""
    dash = _char("─", "-")
    shown = view.checks[first : first + len(posts)]
    after = len(view.checks) - first - len(shown)
    line = Text(" " * MARGIN)
    if first:
        line.append(f"{_char('‹', '<')} {first} ", style="dim")
    for column, check in zip(posts, shown):
        line.append(dash * (column - 1 - line.cell_len), style="dim")
        char, style = term.plain_mark(_state(view, str(check.get("id"))))
        line.append(f" {char} ", style=style)
    tail = f" {after} {_char('›', '>')}" if after else ""
    line.append(dash * (width - MARGIN - len(tail) - line.cell_len) + tail, style="dim")
    return line


def _state(view: RunView, key: str) -> str:
    """The mark of a check: as the replay under way has left it, else as the last verdict did."""
    if view.replay is not None:
        if key == view.running_check:
            return "at"
        verdict = view.replay_verdicts.get(key)
        return runblock.STATE_MARK.get(verdict, "open") if verdict else "wait"
    row = view.verdicts.get(key)
    return runblock.STATE_MARK.get(str(row.get("verdict")), "open") if row else "wait"


# -- the owl, and what stands beside it -----------------------------------------------------------------------


def _area(view: RunView, now: float, width: int, still: bool, first: int, posts: list[int]) -> list[Text]:
    """``AREA`` rows: the owl with its feet on the wire, and on the wider side of it what there is to read."""
    frm, to, way = gestures.replay_place(view, now)
    shown = gestures.gesture(view, now)
    mood, moment = shown.mood, now
    if still:
        mood, moment, way = "test" if mood == "fly" else mood, STILL_AT, float(way > 0)  # 0: a result is held at its own check
    start, end = posts[_within(frm - first, posts)], posts[_within(to - first, posts)]
    centre = round(start + (end - start) * way * way * (3 - 2 * way))
    sprite = owl.frame(mood, moment, shown.left, round(_LIFT * math.sin(math.pi * way)))[-AREA:]
    sprite = [[None] * owl.COLUMNS] * (AREA - len(sprite)) + sprite

    left, right = centre - owl.CENTRE, centre - owl.CENTRE + owl.COLUMNS
    on_the_right = width - right >= left
    column = right + 2 if on_the_right else MARGIN
    room = (width - MARGIN if on_the_right else left - 2) - column
    aside = _aside(view, room)
    aside += [Text()] * (AREA - len(aside))
    rows = []
    for cells, text in zip(sprite, aside):
        picture = _picture(cells)
        rows.append(_row((left, picture), (column, text)) if on_the_right else _row((column, text), (left, picture)))
    return rows


def _picture(cells: Sequence[tuple[str, Style] | None]) -> Text:
    """One row of the owl."""
    picture = Text()
    for cell in cells:
        picture.append(*(cell or (" ", None)))
    return picture


def _aside(view: RunView, room: int) -> list[Text]:
    """What failed in the last verdict, and while the coding agent works its last calls and what it said."""
    if view.replay is not None:  # the owl needs the room, and what the last attempt saw is not this replay's
        return []
    coding = view.actor == "coder"
    lines = _failures(view, room, 2 if coding else 3)
    if coding:
        before = view.calls[:-1] if view.in_call else view.calls  # the one it is inside is the line under the wire
        if lines and before:
            lines.append(Text())
        lines += [_cut(_said(call), room, "dim") for call in before]
        if view.said and len(lines) < AREA:
            if lines and len(lines) < AREA - 1:
                lines.append(Text())
            lines += _wrapped(view, f'"{_said(view.said)}"', room, min(3, AREA - len(lines)))
    return lines


def _failures(view: RunView, room: int, most: int) -> list[Text]:
    """Each check that did not hold, with what the browser saw under it; those after ``most`` are counted."""
    named = {str(check.get("id")): check.get("description") for check in view.checks}
    wrong = [(key, row) for key, row in view.verdicts.items() if row.get("verdict") != "verified"]
    wrong.sort(key=lambda item: item[1].get("verdict") != "refuted")
    lines: list[Text] = []
    for key, row in wrong[:most]:
        char, style = term.plain_mark(runblock.STATE_MARK.get(str(row.get("verdict")), "open"))
        lines.append(Text().append(f"{char} ", style=style).append_text(_cut(_said(named.get(key) or key), room - 2)))
        why = runblock._short_reason(_said(row.get("evidence") or ""))
        if why:
            lines += [Text("  ").append_text(line) for line in _wrapped(view, why, room - 2, 2 if most > 2 or len(wrong) == 1 else 1)]
    if len(wrong) > most:
        lines.append(Text(f"  and {len(wrong) - most} more", style="dim"))
    return lines


def _wrapped(view: RunView, text: str, room: int, most: int) -> list[Text]:
    """``text`` in at most ``most`` dim lines, the last one cut where there is more."""
    lines = [line.plain.rstrip() for line in Text(text).wrap(view.console, room)]
    if len(lines) > most:
        lines[most - 1 :] = [" ".join(lines[most - 1 :])]
    return [_cut(line, room, "dim") for line in lines]


# -- what happens now, and who does it -------------------------------------------------------------------------


def _words(view: RunView, now: float, width: int, post: int) -> list[Text]:
    """Three lines: what happens, who does it, and the turn's counts. Under the check while one is replayed, else at the left."""
    room = width - 2 * MARGIN
    lines = [_happens(view, now, room), _fitted(_who(view, now), room), _counts(view, room)]
    if not _own_check(view):
        return [_row((MARGIN, line)) for line in lines]
    return [_row((max(MARGIN, min(width - MARGIN - line.cell_len, post - line.cell_len // 2)), line)) for line in lines]


def _happens(view: RunView, now: float, room: int) -> Text:
    """The one bold line: the call the agent is inside, the check under replay, the step, or how the verdict went."""
    if view.actor == "coder":
        return _coding(view, now, room)
    if view.actor:
        return _cut(_replayed(view) or _said(view.activity), room, "bold")
    if view.outcome:
        return _cut(view.last_replay, room, "bold green" if view.outcome == "pass" else "bold")
    return _cut("The coding turn is over" if view.attempt else "Getting ready", room, "bold")


def _coding(view: RunView, now: float, room: int) -> Text:
    quiet = now - view.heard_at
    if view.busy:
        age = now - view.busy_since
        clock = f" · {'this call' if view.in_call else 'for'} {term.duration(age)}" if age >= runblock.QUIET_AFTER else ""
        return _cut(_said(view.busy), room - len(clock), "bold").append(clock, style="not bold dim")
    if quiet < runblock.QUIET_AFTER:
        return _cut(_said(view.activity).capitalize(), room, "bold")
    warn = quiet >= runblock.QUIET_WARN_AFTER
    char, style = term.plain_mark("warn")
    clock = f" for {term.duration(quiet)}"
    silent = _cut(f"{char + ' ' if warn else ''}No answer from {_said(view.waited_on)}", room - len(clock), f"bold {style}" if warn else "bold")
    return silent.append(clock)


def _own_check(view: RunView) -> dict[str, Any] | None:
    """The check of this run that is replayed, or that ended last; None for one of an earlier contract and where there is none."""
    replay = view.replay
    if replay is None or replay["aside"]:
        return None
    key = view.running_check if replay["running"] else replay["last"]
    return next((check for check in view.checks if key and str(check.get("id")) == key), None)


def _replayed(view: RunView) -> str:
    """Which check the browser is at, in words; "" where the step says it better: before the first one and before the first turn."""
    replay, check = view.replay, _own_check(view)
    if check is not None:
        return _said(check.get("description") or check.get("id"))
    # Whose checks these are is known once the run has named its own.
    at_one = view.contract_id and replay is not None and not replay["aside"] and (replay["running"] or replay["done"])
    return "A check of an earlier contract" if at_one and view.step == "prove" else ""


def _who(view: RunView, now: float) -> list[tuple[Text, int]]:
    """Who works, in parts: each with how soon it goes when there is no room for all of them (0: never)."""
    since = runblock._clock(now - view.activity_since)
    # The marks on the wire are of that replay until the next one begins.
    marks = [_part(f"last replay: {view.last_replay}", 3)] if view.verdicts and view.last_replay else []
    if view.actor == "coder":
        model = view.coder_model or view.agent.partition(" (")[2].rstrip(")")
        return [_part(view.coder_name(), 0), *([_part(model, 2)] if model else []), _part(f"this turn {since}", 1), *marks]
    if view.actor == "chromium":
        return [_part(view.browser or "Chromium", 0), *_progress(view, since)]
    if view.actor == "contexer":
        if view.in_command:
            return [_part("Contexer", 0), _part("a command of this project", 2), _part(f"this step {since}", 1), *marks]
        agent, model = _said(view.crew.get("agent") or ""), _said(view.crew.get("model") or "")
        name = f"Contexer's {runblock.CREW_NAMES.get(agent, agent)} ({model + ', ' if model else ''}reads only)" if agent else "Contexer"
        return [_part(name, 0), _part(f"this step {since}", 1), *marks]
    return [_part("the last replay" if view.outcome else "Contexer", 0)]


def _progress(view: RunView, since: str) -> list[tuple[Text, int]]:
    """``check 3 of 7 · 1 failed · this replay 0:10``, and ``this step 0:10`` where the browser is at something else."""
    replay = view.replay
    if replay is None or replay["aside"]:
        return [_part(f"this step {since}", 1)]
    done, total, failed = (int(replay[name]) for name in ("done", "total", "failed"))
    at = done + 1 if replay["running"] else done
    parts = []
    if not at:
        parts.append(_part(f"{total} check{'' if total == 1 else 's'} to replay", 0))
    elif at <= total:  # past that a few are replayed once more, and the count is of the first time
        parts.append(_part(f"check {at} of {total}", 0))
    if failed:
        parts.append((Text(f"{failed} failed", style="red not dim"), 0))
    return [*parts, _part(f"this replay {since}", 1)]


def _part(text: str, rank: int) -> tuple[Text, int]:
    return Text(_said(text), style="dim"), rank


def _fitted(parts: list[tuple[Text, int]], room: int) -> Text:
    """The parts in one line. A part there is no room for goes whole; only what must be said is cut."""
    while True:
        line = Text(" · ", style="dim").join(text for text, _ in parts)
        worst = max(rank for _, rank in parts)
        if line.cell_len <= room or not worst:
            line.truncate(room, overflow="ellipsis")
            return line
        parts = [part for part in parts if part[1] != worst]


def _counts(view: RunView, room: int) -> Text:
    """While the coding agent works, ``7 tool calls · 2 files changed · $0.31 · 56.5k tokens in, 108.0k more from cache``: what it has reported."""
    if view.actor != "coder":
        return Text()
    counts, tokens = runblock._counts(view), usage_parts(view.usage)
    while tokens and cell_len(" · ".join([*counts, ", ".join(tokens)])) > room:
        tokens.pop()
    return _cut(" · ".join([*counts, ", ".join(tokens)] if tokens else counts), room, "dim")
