"""The block of a run that is redrawn in place: the mascot, the three lanes, the checks.

``runview.py`` keeps what a run has said so far and prints the lines that stay; this draws the block from
it, at every refresh. One lane for each of the three who take part, always in the same place: ``contexer``
guides and checks and never edits the project, the coding agent by its own name writes the code, and
``chromium`` replays the checks. The lane that works is lit; the others say what they wait for. Every clock
is named for what it counts.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from rich.console import Group, RenderableType
from rich.text import Text

from contexer.cli import mascot, stage, term
from contexer.cli.usage import count, usage_parts

if TYPE_CHECKING:
    from contexer.cli.runview import RunView

logger = logging.getLogger(__name__)

# Checks shown one per line before the rest are counted; the ones that failed always come first.
MAX_CHECK_LINES = 12
STATE_MARK = {"verified": "pass", "refuted": "fail", "unverified": "open"}
# The plan of a run. The hand-off happens after the last event, when the block is gone.
STEPS = ("draft", "approve", "build", "prove", "review", "hand off")
# The agent's tool calls in the block: the one it is at and the ones before it.
MAX_CALL_LINES = 3
# Seconds with nothing from the agent before the block says so (less is a pause between two calls),
# and before it says so as a warning. A call that is still running shows its age from the same moment.
QUIET_AFTER = 30.0
QUIET_WARN_AFTER = 180.0
# What an attempt is at once its coding turn is over, for the line that names the attempt.
_STEP_DOING = {"prove": "proving", "review": "reviewing"}
# Under this width the block has no mascot: the plan of the run needs the room.
MASCOT_MIN_WIDTH = 60
# The lines at the top of the block (the mascot stands beside them), and the lanes: one for each actor.
HEAD_LINES = 3
LANES = 3
# What each lane says when it is not the one that works: what its actor is for.
CONTEXER_ROLE = "guides and checks, never edits your code"
CODER_ROLE = "writes the code"
CHROMIUM_ROLE = "replays the checks in a real browser"
# Contexer's own agents as a lane names them. None of them can write a file (crew/).
CREW_NAMES = {"intent": "Intent agent", "planner": "Planner", "triage": "Triage", "diagnoser": "Diagnoser", "reviewer": "Reviewer"}


def draw(view: RunView, now: float) -> RenderableType:
    """The block of ``view``: the stage where the terminal has room for it (``stage.py``), else the lanes."""
    if stage.fits(view.console):
        try:
            return stage.draw(view, now)
        except Exception:  # noqa: BLE001 - a picture never breaks a run; tests/test_stage.py asks the stage itself
            logger.debug("The stage could not be drawn", exc_info=True)
    return _lanes_block(view, now)


def _lanes_block(view: RunView, now: float) -> RenderableType:
    """The block of ``view`` as it is drawn ``now`` seconds into the run: at any height, one row shorter than the terminal.

    A terminal cannot go up into its scrollback. The block is erased from the row under it, so a block as tall
    as the screen has scrolled its top row away by then, and that row stays above the lines that stay (issue
    239). Where there is no room the checks go first, then the older lines under the lane that works, then
    the mascot and the lines beside it; the three lanes go last.
    """
    width = max(30, view.console.width)
    rows = max(1, view.console.size.height - 1)
    lines: list[RenderableType] = list(_head(view, now, width, rows - LANES))
    lines.extend(_lanes(view, now, width, rows - len(lines)))
    room = rows - len(lines)  # what is left of the screen is for the checks
    if room >= 2 or len(view.checks) <= room:
        shown, hidden = _ordered_checks(view, max(1, min(MAX_CHECK_LINES, room - 1)))
        for check in shown:
            lines.append(_check_line(view, check, width))
        if hidden:
            lines.append(Text(f"  … and {hidden} more", style="dim", no_wrap=True, overflow="ellipsis"))
    elif room == 1:
        lines.append(Text(f"  … {len(view.checks)} checks", style="dim", no_wrap=True, overflow="ellipsis"))
    return Group(*lines)


def _head(view: RunView, now: float, width: int, room: int = HEAD_LINES) -> list[Text]:
    """The mascot beside three lines: the plan of the run, the attempt, and the run's clock and money.

    With ``room`` for fewer than three lines there is no mascot (half of one is not drawn) and the first lines only."""
    attempt = Text(no_wrap=True, overflow="ellipsis")
    if view.attempt:
        attempt.append(f"Attempt {view.attempt}", style="bold")
        if view.max_attempts:
            attempt.append(f" of at most {view.max_attempts}", style="dim")
        doing = _STEP_DOING.get(view.step, view.doing)  # "implementing" is how it began, not what it is at now
        if doing:
            attempt.append(f" · {doing}", style="dim")
    else:
        attempt.append(view.goal or "Getting ready", style="dim")
    foot = Text(f"run {term.duration(now)}", style="dim", no_wrap=True, overflow="ellipsis")
    if view.spent_usd:  # never $0.00: an agent that reports no cost has not spent nothing
        foot.append(f" · ${view.spent_usd:.2f}")
        if view.budget_usd:
            foot.append(f" of ${view.budget_usd:.2f}")
    lines = [_plan_line(view, width), attempt, foot]
    if width >= MASCOT_MIN_WIDTH and room >= HEAD_LINES:
        beside = mascot.rows(_mood(view, now), now)
        lines = [Text.assemble(" ", figure, "  ", line) for figure, line in zip(beside, lines)]
    del lines[max(0, room) :]
    for line in lines:
        line.no_wrap, line.overflow = True, "ellipsis"
        line.truncate(width, overflow="ellipsis")
    return lines


def _mood(view: RunView, now: float) -> str:
    """What the mascot's face says (``mascot.MOODS``): who works, how the last verdict went, a model that is silent."""
    if view.actor == "coder":
        quiet = 0.0 if view.busy else now - view.heard_at
        return "asleep" if quiet >= QUIET_WARN_AFTER else "quiet" if quiet >= QUIET_AFTER else "watch"
    if view.actor == "chromium":
        return "prove"
    if view.actor == "contexer":
        return "read"
    return "pass" if view.outcome == "pass" else "fail" if view.outcome else "idle"


def _lanes(view: RunView, now: float, width: int, room: int) -> list[RenderableType]:
    """One lane for each actor, always in this order; under the one that works, what it is at.

    ``  contexer  guides and checks, never edits your code · waiting for opencode``
    (when it works: ``⠹ contexer  Reading the code for the cause · this step 0:12`` and, under it,
    ``      Diagnoser (gpt-5.4, reads only)``)
    ``⠹ opencode  azure/gpt-5.4 · writing the code · this turn 1:05``
    ``      7 tool calls · 2 files changed``
    ``      Read src/app.js``
    ``  chromium  replays the checks in a real browser · idle``

    ``room``: the rows there are. The lines under a lane are the ones that fit beside the three lanes, and
    a terminal with fewer rows than lanes has the lane that works.
    """
    coder = view.coder_name()
    pad = max(len("contexer"), len(coder), len("chromium")) + 2
    under = room - LANES
    if under < 0:
        names = {"contexer": "contexer", "coder": coder, "chromium": "chromium"}
        says = {"contexer": _contexer_says(view, now, coder), "coder": _coder_says(view, now), "chromium": _chromium_says(view)}
        first = sorted(names, key=lambda actor: actor != view.actor)  # the one that works, then the others in their order
        return [_lane(view, names[actor], pad, says[actor], actor == view.actor, width) for actor in first[: max(1, room)]]
    lines: list[RenderableType] = [_lane(view, "contexer", pad, _contexer_says(view, now, coder), view.actor == "contexer", width)]
    if view.actor == "contexer" and view.crew.get("agent") and under:
        # Which of Contexer's own agents, on which model, and that it cannot write a file. On a line of its own:
        # beside a sentence such as "Reading the change before it is handed over" a lane of 80 columns has no room.
        name = CREW_NAMES.get(str(view.crew["agent"]), str(view.crew["agent"]))
        model = str(view.crew.get("model") or "")
        crew = Text(f"      {name} ({model + ', ' if model else ''}reads only)", style="dim", no_wrap=True, overflow="ellipsis")
        crew.truncate(width, overflow="ellipsis")
        lines.append(crew)
    lines.append(_lane(view, coder, pad, _coder_says(view, now), view.actor == "coder", width))
    if view.actor == "coder":
        lines.extend(_turn_lines(view, now, width, under))
    lines.append(_lane(view, "chromium", pad, _chromium_says(view), view.actor == "chromium", width))
    replay = view.replay
    if view.actor == "chromium" and replay is not None and replay["total"] and under:
        done, total, failed = int(replay["done"]), int(replay["total"]), int(replay["failed"])
        progress = Text("      ").append_text(mascot.bar(done, total)).append(f"  {done} of {total} replayed", style="dim")
        if failed:
            progress.append(f" · {failed} failed", style="red")
        progress.append(f" · this replay {_clock(now - view.activity_since)}", style="dim")
        progress.no_wrap, progress.overflow = True, "ellipsis"
        progress.truncate(width, overflow="ellipsis")
        lines.append(progress)
    return lines


# What a lane says, in parts: each with how soon it goes when the terminal has no room for all of them
# (0: never). A part that is dropped is dropped whole: "waiting for claude-…" says less than nothing.
_Part = tuple[Text, int]


def _lane(view: RunView, name: str, pad: int, parts: list[_Part], working: bool, width: int) -> RenderableType:
    """A lane's line: its actor's name, then what it does. The one that works has the spinner; the others are dim."""
    room = width - 3 - pad  # the spinner or the mark, a space, and a column to spare
    kept = list(parts)
    while sum(len(text) for text, _ in kept) + 3 * (len(kept) - 1) > room:
        worst = max(rank for _, rank in kept)
        if not worst:
            break  # only what must be said is left: that is cut, with an ellipsis
        del kept[max(index for index, (_, rank) in enumerate(kept) if rank == worst)]
    says = Text()
    for index, (text, _) in enumerate(kept):
        says.append(" · " if index else "", style="dim")
        says.append_text(text)
    line = Text(name.ljust(pad), style="bold" if working else "dim")
    if working:
        line.append_text(says)
    else:
        line.append(says.plain, style="dim")
    line.no_wrap, line.overflow = True, "ellipsis"
    line.truncate(width - 3, overflow="ellipsis")
    if working and view.console.is_terminal:
        view.spinner.update(text=line)
        return view.spinner
    char, style = term.plain_mark("info") if working else (" ", "")
    return Text(f"{char} ", style=style).append_text(line)


def _contexer_says(view: RunView, now: float, coder: str) -> list[_Part]:
    if view.actor != "contexer":
        waits = coder if view.actor == "coder" else "chromium" if view.actor == "chromium" else ""
        return [(Text(CONTEXER_ROLE), 0)] + ([(Text(f"waiting for {waits}"), 1)] if waits else [])
    return [(Text(view.activity), 0), (Text(f"this step {_clock(now - view.activity_since)}", style="dim"), 1)]


def _coder_says(view: RunView, now: float) -> list[_Part]:
    if view.actor != "coder":
        return [(Text(CODER_ROLE), 0), (Text("idle" if view.attempt else "not started"), 1)]
    model = view.coder_model or (view.agent.split(" (", 1)[1].rstrip(")") if " (" in view.agent else "")
    parts: list[_Part] = [(Text(model, style="dim"), 2)] if model else []
    parts.append((Text(view.activity), 0))
    parts.append((Text(f"this turn {_clock(now - view.activity_since)}", style="dim"), 0))
    return parts


def _chromium_says(view: RunView) -> list[_Part]:
    replay = view.replay
    if view.actor != "chromium" or replay is None:
        return [(Text(CHROMIUM_ROLE), 0), (Text("last replay: " + view.last_replay if view.last_replay else "idle"), 1)]
    done, total = int(replay["done"]), int(replay["total"])
    at = min(total, done + 1) if replay["running"] else done
    doing = f"replaying check {at} of {total}" if at else f"{total} check{'' if total == 1 else 's'} to replay"
    return [(Text(view.browser or "starting the browser", style="dim"), 1), (Text(doing), 0)]


def _counts(view: RunView) -> list[str]:
    """The turn's counts so far, for the line under its lane: only the ones the agent has reported."""
    counts: list[str] = []
    if view.tool_calls:
        counts.append(f"{view.tool_calls} tool call{'' if view.tool_calls == 1 else 's'}")
    if view.files:
        counts.append(f"{view.files} file{'' if view.files == 1 else 's'} changed")
    if view.tokens and not usage_parts(view.usage):  # an agent that says one figure; the parts have their own line
        counts.append(f"{count(view.tokens)} tokens")
    if view.turn_cost:
        counts.append(f"${view.turn_cost:.2f}")
    return counts


def _usage_line(view: RunView, width: int) -> str:
    """The turn's tokens so far by what they are paid as, for the line under its counts; "" when the agent has not said.

    ``      56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls``

    A terminal with no room for all of it drops whole parts from the end, the model calls first: what went in
    and what came from the cache are the last to go."""
    parts = usage_parts(view.usage)
    while len(parts) > 1 and 6 + len(", ".join(parts)) > width:
        parts.pop()
    return "      " + ", ".join(parts) if parts else ""


def _turn_lines(view: RunView, now: float, width: int, most: int = 2 * MAX_CALL_LINES) -> list[Text]:
    """Under the coding agent's lane: its counts, its last calls, the one it is at, what it said, and its silence.

    ``      7 tool calls · 2 files changed``
    ``      56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls``
    ``      Read src/app.js``
    ``    › Run npm test · this call 45s``
    ``      "I'll add a delete button to every row…"``

    And when nothing is running and nothing has arrived for a while, as the last line:
    ``      no answer from azure/gpt-5.4 for 2m 10s``, with the mark of a warning after three minutes.

    With room for ``most`` lines only, the ones that go first are the oldest calls, then its tokens and what it
    said, then its counts: what it is at now, and that its model is silent, are the last to go.
    """
    # Each line with how soon it goes when there is no room (the highest first).
    ranked: list[tuple[int, Text]] = []
    counts = _counts(view)
    if counts:
        ranked.append((2, Text("      " + " · ".join(counts), style="dim")))
    used = _usage_line(view, width)
    if used:
        ranked.append((3, Text(used, style="dim")))
    # The call it is inside is the marked line; a thought takes the place of the oldest call.
    before = view.calls[:-1] if view.in_call else view.calls[-(MAX_CALL_LINES - 1) :] if view.busy else view.calls
    for age, call in zip(range(len(before), 0, -1), before):
        last = age == 1 and not view.busy  # nothing runs: the call that ended last is what the agent is at
        ranked.append((0 if last else 3 + age, Text(f"      {call}", style="dim")))
    if view.busy:
        char, style = term.plain_mark("info")
        line = Text()  # no style of its own: what the agent is at is the one line here that is not dim
        line.append(f"    {char} ", style=style)
        line.append(view.busy)
        age = now - view.busy_since
        if age >= QUIET_AFTER:  # under that every call would carry a clock
            line.append(f" · this call {term.duration(age)}", style="dim")
        ranked.append((0, line))
    if view.said:
        ranked.append((3, Text(f'      "{_cut(view.said, max(10, width - 8))}"', style="dim")))  # the indent and the two marks
    quiet = now - view.heard_at
    if not view.busy and quiet >= QUIET_AFTER:
        text = f"no answer from {view.waited_on} for {term.duration(quiet)}"
        if quiet >= QUIET_WARN_AFTER:
            char, style = term.plain_mark("warn")
            ranked.append((1, Text(f"    {char} {text}", style=style)))
        else:
            ranked.append((1, Text(f"      {text}", style="dim")))
    while len(ranked) > max(0, most):
        del ranked[max(range(len(ranked)), key=lambda index: ranked[index][0])]
    lines = [line for _, line in ranked]
    for line in lines:
        line.no_wrap, line.overflow = True, "ellipsis"
        line.truncate(width, overflow="ellipsis")
    return lines


def _plan_line(view: RunView, width: int) -> Text:
    """``✓ draft  ✓ approve  › build  · prove  · review  · hand off``: done, the step it is at, to come."""
    at = STEPS.index(view.step)
    line = Text(no_wrap=True, overflow="ellipsis")
    for index, step in enumerate(STEPS):
        char, style = term.plain_mark("pass" if index < at else "info" if index == at else "todo")
        line.append("  " if index else "")
        line.append(f"{char} ", style="bold" if index == at else style)
        line.append(step, style="bold" if index == at else "dim")
    line.truncate(width, overflow="ellipsis")
    return line


def _ordered_checks(view: RunView, limit: int = MAX_CHECK_LINES) -> tuple[list[dict[str, Any]], int]:
    """The checks to list, the ones that did not hold first, and how many are left out. ``limit``: the lines there is room for."""
    order = {"refuted": 0, "unverified": 1}
    ranked = sorted(view.checks, key=lambda c: order.get(str(view.verdicts.get(str(c.get("id")), {}).get("verdict")), 2))
    if len(ranked) <= limit + 1:  # the line that would count what is left out can show the last check instead
        return ranked, 0
    return ranked[:limit], len(ranked) - limit


def _check_line(view: RunView, check: dict[str, Any], width: int) -> Text:
    key = str(check.get("id"))
    row = view.verdicts.get(key)
    verdict = str(row.get("verdict")) if row else ""
    why = _short_reason(str(row.get("evidence") or "")) if row and verdict != "verified" else ""
    if view.replay is not None:
        # A replay is under way: each check is marked as it ends, before the verdict (issue 234). What the
        # last attempt saw is not this replay's, so it is not shown beside a check that waits its turn.
        verdict, why = view.replay_verdicts.get(key, ""), ""
        kind = "info" if key == view.running_check else STATE_MARK.get(verdict, "open") if verdict else "todo"
    else:
        kind = STATE_MARK.get(verdict, "open") if verdict else "todo"
    char, style = term.plain_mark(kind)
    line = Text(f"  {char} ", style=style)
    name = str(check.get("description") or check.get("id"))
    room = max(20, int(width * 0.55)) if why else width  # a failing check keeps room for why it failed
    if len(name) > room:
        name = name[: room - 1].rstrip() + "…"
    line.append(name, style="" if verdict != "verified" else "dim")
    if why:
        line.append(f"  {why}", style="dim")
    line.no_wrap, line.overflow = True, "ellipsis"
    line.truncate(width, overflow="ellipsis")
    return line


def _cut(text: str, room: int) -> str:
    """``text`` in ``room`` characters: whole when it fits, else cut after a word, with an ellipsis."""
    if len(text) <= room:
        return text
    head = text[: room - 1]
    if not text[room - 1].isspace() and " " in head[-20:]:
        head = head.rsplit(" ", 1)[0]  # not in the middle of a word
    return head.rstrip(" ,;:.") + "…"


def _short_reason(evidence: str) -> str:
    """What the browser saw, short enough to sit next to a check: the part after "got" when there is one."""
    text = " ".join(evidence.split())
    head, found, tail = text.rpartition(", got ")
    return f"got {tail}" if found and tail else text


def _clock(seconds: float) -> str:
    """``1:05``: minutes and seconds since something began, for a clock that is named beside it."""
    since = int(max(0.0, seconds))
    return f"{since // 60}:{since % 60:02d}"
