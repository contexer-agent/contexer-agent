"""The interface every coding agent is driven through.

Contexer rents the coding agent: it hands it a prompt and a working
directory, and gets back what the agent *says* happened. That self-report is
recorded but never trusted as a pass — the verdict comes from Contexer's own
checks against the running app, and the diff from Contexer's own snapshots.
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from contexer.agents.lean import Lean, nothing_off

if TYPE_CHECKING:
    from contexer.procutil import ProcessTree

logger = logging.getLogger(__name__)

TurnStatus =Literal["completed", "failed", "timeout", "budget_exceeded", "cancelled"]

# Progress callback: short human-readable lines ("Editing src/App.tsx"), one per tool call.
ProgressFn = Callable[[str], None]

ProgressKind = Literal["tool", "busy", "idle", "message", "usage", "note", "notice", "session"]


@dataclass(frozen=True)
class Progress:
    """One thing a coding agent reported while a turn runs, as its own stream said it.

    * ``tool``: a tool call began. ``text`` is the line an adapter always sent ("edit app.js"); ``tool``
      and ``target`` are its two halves, for a view that words them itself. ``running`` says the adapter
      will report when the call is over, so until then the agent is known to be inside it.
    * ``busy``: the model has begun something that is not a tool call yet ("Thinking").
    * ``idle``: whatever was running or begun is over; the next thing is the model's to send.
    * ``message``: what the agent said, in ``text``.
    * ``usage``: only the counts changed.
    * ``note``: a line for a log that is none of these (the session's id).
    * ``notice``: something the adapter did to the turn that a person should see (a permission the agent
      asked for and was refused).
    * ``session``: the session this turn runs in, in ``session_id``. An adapter says it as soon as its agent
      has one, not when the turn ends: a turn that is cut off (Ctrl+C, a killed process) returns nothing, and
      the run can continue it only in a session it was told of (issue 238).

    The counts are for the turn so far and ride on any kind. None means the agent's stream has not said:
    never zero. ``files`` are the files its edit tools touched, ``tokens`` every token of its model calls,
    in and out, the ones read from a cache included.
    """

    kind: ProgressKind
    text: str = ""
    tool: str = ""
    target: str = ""
    running: bool = False
    files: int | None = None
    tokens: int | None = None
    cost_usd: float | None = None
    session_id: str = ""


class TurnWatcher:
    """A progress callback that is told everything a turn reports, not only a line per tool call.

    An adapter tells a plain :data:`ProgressFn` what it always did. One of these is told each
    :class:`Progress` whole (see :func:`tell`). A line from an adapter that knows only lines reaches it
    as a tool call.
    """

    def __init__(self, on_progress: Callable[[Progress], None]) -> None:
        self._on_progress = on_progress

    def __call__(self, told: str | Progress) -> None:
        self._on_progress(told if isinstance(told, Progress) else Progress("tool", told))


def tell(on_progress: ProgressFn | None, progress: Progress) -> None:
    """Pass ``progress`` on: whole to a :class:`TurnWatcher`, as its line to a callback that takes lines.

    What the sink does with it can fail (a log that cannot be written, a fault in a view). That is never the
    agent's failure: a turn that completed was once returned as failed, and a reader thread that dies ends the
    agent's process in the middle of its turn. So a sink's error is logged and the turn goes on.
    """
    try:
        if isinstance(on_progress, TurnWatcher):
            on_progress(progress)
        elif on_progress is not None and progress.kind in ("tool", "note", "notice") and progress.text:
            on_progress(progress.text)
    except Exception as exc:
        logger.debug("A progress sink failed (%s); the turn goes on.", exc)


def span(seconds: float) -> str:
    """``45s``, ``2m 10s``: a length of time as the run view writes it."""
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


class AgentTurn(BaseModel):
    """What one agent turn reported. Informational; never a verdict."""

    status: TurnStatus
    session_id: str | None = None
    summary: str = ""
    error: str | None = None
    cost_usd: float | None = None
    duration_seconds: float = 0.0
    num_turns: int | None = None
    tool_calls: int = 0
    # Every token of the turn's model calls, in and out, where the agent says. None: it did not say.
    tokens: int | None = None
    files_touched: list[str] = Field(default_factory=list)
    permission_denials: list[str] = Field(default_factory=list)
    # Why Contexer ended the turn before the agent said it was done, other than the time limit (which is
    # the status `timeout`): "its model sent nothing for 4m 00s". Empty when the agent ended its own turn.
    stopped_early: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "completed"


class CodingAgentAdapter(ABC):
    """Runs one turn of a coding agent in a project directory."""

    name: str = "agent"
    # Whether a turn says what it cost. Where it does not, a dollar budget cannot be enforced and is refused.
    reports_cost: bool = True
    # The model the adapter tells its agent to use. None: the agent's own default, which Contexer does not know.
    model: str | None = None
    # Whether Contexer chooses the agent's model (it passes one on each turn). Only then can a run switch
    # to a second model; an adapter that does not say so is taken not to.
    sets_model: bool = False
    _in_flight: set[ProcessTree] | None = None

    @abstractmethod
    async def run_turn(
        self,
        workdir: Path,
        prompt: str,
        *,
        session_id: str | None = None,
        timeout: float = 900.0,
        budget_usd: float | None = None,
        on_progress: ProgressFn | None = None,
        silence_timeout: float = 0.0,
    ) -> AgentTurn:
        """Run ``prompt``; continue ``session_id`` if given, else start fresh.

        ``timeout`` ends a turn however busy the agent is. ``silence_timeout`` is for a turn in which the
        agent sends nothing at all: after that many seconds with no sign of it the turn may be ended early,
        with an error that names the model and the time (0: never). An adapter acts on it only where it can
        tell a silent model from an agent inside a long command; one that cannot leaves the turn to ``timeout``.
        """

    def describe(self) -> str:
        return self.name

    def session_totals(self) -> SessionTotals | None:
        """What each session had used by its last turn, where the agent reports a session's running total.

        A resumed run is a new process with a new adapter: the run keeps these in its state and carries them
        into the adapter before a turn (issue 209). None: the agent reports each turn on its own.
        """
        return None

    # What a lean run turned off in this agent (agents/lean.py). None: the run is not lean.
    lean: Lean | None = None

    def go_lean(self, workdir: Path, keep_mcp: Sequence[str] = (), *, same_as: Lean | None = None) -> Lean:
        """Turn off, for every turn of this adapter, what a turn Contexer drives cannot use, and say what that was.

        Called once, before the run's first turn, and never during one: the set stays as it is for the whole
        run. ``keep_mcp`` are the MCP servers to leave on. ``same_as`` is a set that was decided already (the
        run's first coding model, or the run this one resumes): the adapter takes its names and looks nothing
        up. An adapter with no switch Contexer has checked turns nothing off and says so; that is this one.
        """
        self.lean = nothing_off(self.name, tuple(keep_mcp), f"Contexer has no checked way to do it for the {self.name} agent")
        return self.lean

    def close(self) -> None:
        """Release anything the adapter started (servers, sessions)."""
        self.stop()

    def stop(self) -> None:
        """Kill any turn still running, so the agent cannot keep editing files after Contexer stops."""
        for tree in list(self._in_flight or ()):
            tree.kill(grace=2)

    def _track(self, tree: ProcessTree) -> None:
        if self._in_flight is None:
            self._in_flight = set()
        self._in_flight.add(tree)

    def _untrack(self, tree: ProcessTree) -> None:
        if self._in_flight is not None:
            self._in_flight.discard(tree)

    def _drive(
        self,
        tree: ProcessTree,
        prompt: str,
        reader: threading.Thread,
        timeout: float,
        finished: Callable[[], bool],
    ) -> bool:
        """Send ``prompt`` to a CLI turn and wait for it within ``timeout``; whether the turn timed out.

        The turn is over when the CLI exits or ``finished()`` says its result arrived, not when its output
        pipe closes: a process the CLI started could hold the pipe for the whole limit, and the turn was
        reported a timeout although its result was in. The tree is tracked before the prompt is written,
        and the prompt is written from a thread of its own: a CLI that does not read its input blocked
        that write with no limit, out of reach of ``stop()``. A result that arrived wins over the limit.
        """
        self._track(tree)
        writer = threading.Thread(target=_write_prompt, args=(tree, prompt.encode("utf-8")), daemon=True)
        try:
            writer.start()
            reader.start()
            deadline = time.monotonic() + timeout
            while tree.poll() is None and not finished() and time.monotonic() < deadline:
                time.sleep(0.1)
            hit_limit = tree.poll() is None and not finished()
            if hit_limit:
                tree.kill()
            else:
                # The result is in: the CLI may still be saving its session (a repair resumes it), so it is
                # given a moment to end on its own before whatever it left running is ended.
                ends = time.monotonic() + _EXIT_GRACE
                while tree.poll() is None and time.monotonic() < ends:
                    time.sleep(0.1)
                tree.kill(grace=5)
            reader.join(5)
            writer.join(2)
        finally:
            self._untrack(tree)
        return hit_limit and not finished()


class SessionTotals:
    """What each session had used by its last turn, so a turn is charged what it added.

    ``claude -p --resume`` reports the session's running total in ``total_cost_usd``, and ``codex exec
    resume`` the thread's tokens so far: taken as the turn's, three turns of $1.06, $1.21 and $1.32 were
    a run of $3.59 that cost $1.32, and a budget ran out early. A total lower than the last one is a
    session that started counting again, and is taken whole: a turn never costs less than nothing.
    """

    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    def so_far(self, session: str | None) -> float:
        """What ``session`` had used by its last turn; 0 for a new session or one this adapter has not run."""
        return self._last.get(session, 0.0) if session else 0.0

    def saved(self) -> dict[str, float]:
        """Every session's total so far, for the run's state."""
        return dict(self._last)

    def carry(self, totals: Mapping[str, object]) -> None:
        """Take the totals a run kept from an earlier process. Anything that is not a session and a number is left out."""
        for session, total in totals.items():
            if session and isinstance(total, (int, float)) and not isinstance(total, bool):
                self._last[session] = float(total)

    def turn_cost(self, resumed: str | None, session: str | None, total: float | None) -> float | None:
        """The part of ``total`` this turn added. ``resumed``: the session the turn continued (None: a new one)."""
        if total is None:
            return None
        before = self._last.get(resumed, 0.0) if resumed else 0.0
        if session:
            self._last[session] = total
        return round(total - before, 6) if total >= before else total


# Seconds a CLI whose result arrived has to exit on its own before its tree is ended.
_EXIT_GRACE = 10.0


def _write_prompt(tree: ProcessTree, data: bytes) -> None:
    """Write the prompt to the CLI's input and close it. A CLI that is ended first breaks the pipe: that is fine."""
    stdin = tree.proc.stdin
    if stdin is None:
        return
    try:
        stdin.write(data)
        stdin.close()
    except (OSError, ValueError):
        pass
