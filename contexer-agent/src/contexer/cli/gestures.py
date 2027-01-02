"""Which gesture the mascot makes, and at which check it is: read from a run's own events (issue 625).

``follow`` is called by the run view for each event, inside ``RunView.handle``, and keeps the little that the
view's own attributes do not say (``Cues``). ``gesture`` and ``replay_place`` are asked at every refresh, from
Rich's thread: they only read, never wait, and give the same answer for the same ``now``.

**What is going on** gives the gesture for as long as it lasts: a call that runs, a thought, an agent of
Contexer's own, a project command, a check under replay, the last verdict. **What is already over** when it is
reported (a call some adapters send only then, files put back, how a check went) is shown for a ``MOMENT``. A
tool or an agent that no table here knows is ``idle``: never a guess.

**Which comes first**, when two things want to be shown within ``HOLD`` seconds:

1. A failure. It is shown at once, and only another failure takes its place before ``HOLD`` is over.
2. How a check or the run ended otherwise: at once, unless a result is held. It is then held itself.
3. A check that begins: at once, unless 1 or 2 is held.
4. Everything else waits until the gesture before it was shown for ``HOLD``, and then the newest is shown.
   What is over and waited is still shown, before what goes on by then.

``idle``, ``quiet`` and ``asleep`` are held for nothing. The flight to a check ends ``FLIGHT`` seconds after the
check began, also when the mascot left later because a result was held; a check that ends or begins while it
is in the air has it there at once. So it is never more than one flight behind the run.

Agents say that a call began and when all of them are over, not which one ended: of calls that run side by side
the one that began last is shown until then.

A check of an earlier contract has no place on the wire: the mascot tests while it runs and makes no gesture of how
it ended, which would stand over the mark of a check of this run that ended another way.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from contexer.cli import runblock  # the module, not its names: it may import this one

if TYPE_CHECKING:
    from contexer.cli.runview import RunView
    from contexer.graph.context import RunEvent

# Every mood there is. ask, letter and glad are for the approval and the hand-off, which no event of a run tells of.
MOODS = (
    "idle", "draft", "ask", "think", "read", "search", "write", "run", "quiet", "asleep",
    "fly", "test", "pass", "fail", "puzzle", "back", "review", "letter", "warn", "glad",
)  # fmt: skip
# Seconds a gesture is shown at least.
HOLD = 0.6
# Seconds something that was over when it was reported is shown, when nothing else begins.
MOMENT = 1.5
# Seconds from the start of a check until the mascot is there. Longer than HOLD: a result is seen before it leaves.
FLIGHT = 0.9

# The tools of Claude Code, Codex and OpenCode, by their names in lower case. Codex reads and searches with its shell.
_TOOLS = {
    "read": "read",
    "webfetch": "read",
    "glob": "search",
    "grep": "search",
    "ls": "search",
    "list": "search",
    "websearch": "search",
    "codesearch": "search",
    "edit": "write",
    "multiedit": "write",
    "notebookedit": "write",
    "patch": "write",
    "apply_patch": "write",
    "write": "write",
    "delete": "write",
    "bash": "run",
    "shell": "run",
}
_CREW = {"intent": "draft", "planner": "read", "triage": "puzzle", "diagnoser": "puzzle", "reviewer": "review"}
# A verdict that needs a person is neither green nor red: the mascot holds up its one yellow sign.
_VERDICTS = {"pass": "pass", "fail": "fail", "error": "fail", "needs_action": "warn"}
# How a check ended. One that could not be tried, or that passed only on its second replay, is neither: it is puzzled.
_ENDED = {"verified": "pass", "refuted": "fail"}
_RESULTS = ("pass", "fail", "puzzle")
_RESTING = ("idle", "quiet", "asleep")
# The events whose gesture does not wait behind an ordinary one.
_FIRST = ("check-start", "check-done", "verdict")


@dataclass(frozen=True)
class Gesture:
    """What the mascot does, since which second of the run, and whether it faces left."""

    mood: str
    since: float
    left: bool = False


@dataclass
class Cues:
    """What ``follow`` keeps of the events for the two readers. Only ``follow`` changes it."""

    # What is going on, and since when.
    doing: str = "idle"
    since: float = 0.0
    # Something that was over when it was reported: from when until when it is shown.
    moment: Gesture | None = None
    moment_ends: float = 0.0
    # The gesture that was shown when something else came too early: it goes on until HOLD is over.
    held: Gesture | None = None
    # The way on the wire of checks: between which two, when the mascot leaves and when it is there.
    place_from: int = 0
    place_to: int = 0
    leaves: float = 0.0
    arrives: float = 0.0
    # The checks are approved: nobody drafts. Files were put back: the last verdict is of other files.
    approved: bool = False
    undone: bool = False


def gesture(view: RunView, now: float) -> Gesture:
    """What the mascot does ``now`` seconds into the run. The order of precedence is at the top of this module."""
    shown = _shown(view, now)
    # The clock of a refresh can be a little behind the event it is drawn after.
    return replace(shown, since=min(shown.since, now))


def _shown(view: RunView, now: float) -> Gesture:
    cues, free_from = view.cues, 0.0
    if cues.held is not None:
        free_from = cues.held.since + HOLD
        if now < free_from:
            return cues.held
    if cues.moment is not None and now >= cues.moment.since:
        if now < cues.moment_ends:
            return cues.moment
        free_from = max(free_from, cues.moment_ends)
    going_on = _going_on(view, now)
    return replace(going_on, since=max(going_on.since, free_from))


def replay_place(view: RunView, now: float) -> tuple[int, int, float]:
    """Where the mascot is on the wire: the index in ``view.checks`` it comes from, the one it goes to, and
    how much of the way is behind it, 0 to 1. Standing still is 1.0. With no checks both are 0, which is then no
    index of ``view.checks``."""
    cues = view.cues
    if now >= cues.arrives:
        return cues.place_from, cues.place_to, 1.0
    if now <= cues.leaves:
        return cues.place_from, cues.place_to, 0.0
    return cues.place_from, cues.place_to, (now - cues.leaves) / (cues.arrives - cues.leaves)


def follow(view: RunView, event: RunEvent, shown: Gesture) -> None:
    """Keep what ``event`` means for the mascot, once the view has taken it in. ``shown``: its gesture just before."""
    cues, at = view.cues, event.at
    if event.kind in ("approved", "phase-quiet"):
        cues.approved = event.kind == "approved"
    if event.kind in ("verdict", "attempt-start"):
        cues.undone = False
    doing, moment = _doing(view), _moment(view, event)
    if moment == "back":
        cues.undone = True
        doing = _doing(view)
    begins = doing != cues.doing or (event.kind == "check-start" and doing == "test")
    if begins:
        cues.doing, cues.since = doing, at
    if moment or begins:
        _show(cues, moment, doing, at, shown, event.kind in _FIRST)
    _move(view, event, at)


def _show(cues: Cues, moment: str, doing: str, at: float, shown: Gesture, first: bool) -> None:
    """Something new at ``at``: whether the gesture of before is held, and what becomes of a moment.
    ``first``: it is one of the things that do not wait (points 1 to 3 at the top of this module)."""
    new = moment or doing
    wait = shown.mood != new and at < shown.since + HOLD and not _at_once(shown.mood, new, first)
    cues.held = shown if wait else None
    if moment:
        cues.moment = Gesture(moment, shown.since + HOLD if wait else at)
        cues.moment_ends = cues.moment.since + MOMENT
    elif cues.moment is None or doing == "idle":
        return  # nothing else began: a moment has its whole time
    elif first:
        cues.moment = None
    else:
        cues.moment_ends = min(cues.moment_ends, cues.moment.since + HOLD)


def _at_once(shown: str, new: str, first: bool) -> bool:
    """Whether ``new`` takes the place of ``shown`` before that was held."""
    if shown in _RESTING or new == "fail":
        return True
    return first and shown not in _RESULTS


def _move(view: RunView, event: RunEvent, at: float) -> None:
    """The mascot's way on the wire after ``event``: to a check that begins, and at once to one that ended."""
    cues = view.cues
    if event.kind in ("checks", "attempt-start"):  # a new replay begins at the first one
        cues.place_from = cues.place_to = 0
        cues.leaves = cues.arrives = at
        return
    if event.kind not in ("check-start", "check-done") or view.replay is None:
        return
    to = _index(view, event)
    if to is None:
        return
    before, after, way = replay_place(view, at)
    here = before if way == 0.0 else after
    # A result that is held is seen at its own check: the mascot leaves when it was.
    leaves = max(at, cues.held.since + HOLD) if cues.held is not None and cues.held.mood in _RESULTS else at
    flies = event.kind == "check-start" and to != here and not 0.0 < way < 1.0
    cues.place_from, cues.place_to, cues.leaves = here if leaves > at or flies else to, to, leaves
    cues.arrives = at + FLIGHT if flies else leaves


def _index(view: RunView, event: RunEvent) -> int | None:
    """Where the event's check is in ``view.checks``. None: it is of an earlier contract, which has no place on the wire."""
    if str(event.data.get("contract") or "") != view.contract_id:
        return None
    check = str(event.data.get("id") or "")
    return next((index for index, one in enumerate(view.checks) if str(one.get("id")) == check), None)


def _moment(view: RunView, event: RunEvent) -> str:
    """The gesture of something that was over when it was reported; "" when the event is not that."""
    if event.kind == "revert":
        return "" if event.data.get("put_back") is False else "back"
    if event.kind == "check-done" and view.replay is not None and _index(view, event) is not None:
        verdict = event.data.get("verdict")
        if not verdict:  # an older event says only whether it passed
            return "pass" if event.data.get("passed") else "fail"
        return "puzzle" if event.data.get("flaky") else _ENDED.get(verdict, "puzzle")
    if event.kind == "agent" and not event.data.get("running"):
        return _TOOLS.get(str(event.data.get("tool") or "").lower(), "")
    return ""


def _doing(view: RunView) -> str:
    """The gesture of what is going on, from what the view holds. The clock's part is in ``_going_on``."""
    if view.actor == "coder":
        return _TOOLS.get(view.tool.lower(), "idle") if view.in_call else "think" if view.busy else "idle"
    if view.actor == "chromium":
        replay = view.replay  # none, or set aside: the browser does something else than replay the checks, a double click say
        return "test" if replay is None or replay["running"] or replay["aside"] else "idle"
    if view.actor == "contexer":
        agent = "" if view.cues.approved else str(view.crew.get("agent") or "")
        return "run" if view.in_command else _CREW.get(agent, "idle")
    return "idle" if view.cues.undone else _VERDICTS.get(view.outcome, "idle")


def _going_on(view: RunView, now: float) -> Gesture:
    """What is going on ``now``, with what only the clock says: a flight that is not over, a model that is silent."""
    cues = view.cues
    if cues.doing == "test" and cues.place_from != cues.place_to:
        if now < cues.arrives:
            return Gesture("fly", cues.leaves, left=cues.place_to < cues.place_from)
        return Gesture("test", max(cues.since, cues.arrives))
    if view.actor == "coder" and not view.busy:
        for mood, after in (("asleep", runblock.QUIET_WARN_AFTER), ("quiet", runblock.QUIET_AFTER)):
            if now - view.heard_at >= after:
                return Gesture(mood, view.heard_at + after)
    return Gesture(cues.doing, cues.since)
