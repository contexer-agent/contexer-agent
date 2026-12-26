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

from pydantic import BaseModel, ConfigDict, Field, model_validator

from contexer.agents.lean import Lean, nothing_off

if TYPE_CHECKING:
    from contexer.procutil import ProcessTree

logger = logging.getLogger(__name__)

TurnStatus =Literal["completed", "failed", "timeout", "budget_exceeded", "cancelled"]

# Progress callback: short human-readable lines ("Editing src/App.tsx"), one per tool call.
ProgressFn = Callable[[str], None]

ProgressKind = Literal["tool", "busy", "idle", "message", "usage", "note", "notice", "session"]


class TokenCounts(BaseModel):
    """The tokens of a turn's model calls, by what they are paid as (issue 241).

    One figure for all of them read as 165.6k tokens for a turn that sent 56.5k fresh, read 108k from the
    cache and wrote 1k. No part is inside another, whatever the agent's own count does (Codex's cached
    input is part of its input; here it is taken out of it), so the four add up to ``total``:

    * ``input``: sent to the model and neither read from a cache nor written to one. The full input price.
    * ``cache_read``: input the provider read from its cache. A fraction of the input price where one is known.
    * ``cache_write``: input the provider wrote to its cache, where the agent says (Anthropic charges more for it).
    * ``output``: what the model wrote, its reasoning included.

    ``calls`` is the number of model calls the counts are of. None: the agent does not say (Codex), never 0.
    """

    model_config = ConfigDict(frozen=True)

    input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    calls: int | None = None

    @property
    def total(self) -> int:
        """Every token: what ``tokens`` has always been."""
        return self.input + self.cache_read + self.cache_write + self.output

    @property
    def sent(self) -> int:
        """What the model was sent: every input token, read from a cache or not. For one call, its size."""
        return self.input + self.cache_read + self.cache_write

    def plus(self, other: TokenCounts) -> TokenCounts:
        calls = None if self.calls is None and other.calls is None else (self.calls or 0) + (other.calls or 0)
        return TokenCounts(
            input=self.input + other.input,
            cache_read=self.cache_read + other.cache_read,
            cache_write=self.cache_write + other.cache_write,
            output=self.output + other.output,
            calls=calls,
        )


class CallWatch:
    """The first and the latest model call of a turn, from the counts so far that ride on its progress.

    An adapter reports a turn's counts after each model call, so what a report added is one call. The first
    one says what a turn found in the provider's cache when it began, which is what tells a session worth
    continuing from one that is not (issue 241, step 5; ``crew/session_cost.py``). Both stay None where no
    one call can be told apart: an agent that does not count its calls (Codex), or calls reported together.
    """

    def __init__(self) -> None:
        self.first: TokenCounts | None = None
        self.last: TokenCounts | None = None
        self._calls = 0
        # The counts when the call before the latest ended. None: not known, so the latest call is not either.
        self._before: TokenCounts | None = TokenCounts(calls=0)
        self._so_far: TokenCounts | None = None

    def see(self, so_far: TokenCounts | None) -> None:
        """Take the turn's counts so far, as a ``Progress`` carried them."""
        if so_far is None or not so_far.calls:
            return
        if so_far.calls < self._calls:  # the count began again: the turn was started a second time
            self.first, self._calls, self._so_far = None, 0, None
        if so_far.calls != self._calls:
            one_more = so_far.calls == self._calls + 1  # more than one: reported together, none can be told apart
            self._before = (self._so_far or TokenCounts(calls=0)) if one_more else None
            self._calls = so_far.calls
        self._so_far = so_far
        before = self._before
        self.last = None if before is None else TokenCounts(
            **{name: max(0, getattr(so_far, name) - getattr(before, name)) for name in _PARTS}, calls=1
        )  # fmt: skip
        if so_far.calls == 1:  # a first message can arrive in pieces, its count growing: the latest is the call
            self.first = self.last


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
    in and out, the ones read from a cache included, and ``usage`` the same tokens by what they are paid as.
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
    usage: TokenCounts | None = None
    # A tool call whose inputs name a path under Contexer's own records (agents/records.py). The adapter says
    # it from the whole input: the line and the target are cut to what a view shows.
    records: bool = False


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


_MAX_COMMAND_CHARS = 200


def quoted_command(command: str, mask: Callable[[str], str]) -> str:
    """A command a model wrote, as it can be put between double quotes: masked, then one line, then cut.

    In that order: a masker knows a secret only whole, so a key the cut goes through would be kept in part.
    """
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in mask(command)).split()).replace('"', "'")
    return flat if len(flat) <= _MAX_COMMAND_CHARS else f"{flat[: _MAX_COMMAND_CHARS - 1].rstrip()}…"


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
    # The same tokens by what they are paid as, and the model calls they are of; `tokens` is their sum. None:
    # the agent did not say, a run.json from before issue 241, or a resumed Codex thread whose earlier parts
    # were not kept.
    usage: TokenCounts | None = None
    # The input tokens of the turn's largest single model call, cached ones included (`TokenCounts.sent`):
    # a sum over six calls does not show the one that was sent everything again. None: the agent counts a
    # turn and not its calls (Codex), or a run.json from before this was kept.
    largest_call: int | None = None
    # The turn's first model call and its last one, each on its own (`calls` is 1), kept by the run from the
    # counts the adapter reports while the turn runs (CallWatch). The first says what the turn read from the
    # provider's cache when it began; the last, how much the session holds now. None: no one call was told apart.
    first_call: TokenCounts | None = None
    last_call: TokenCounts | None = None
    files_touched: list[str] = Field(default_factory=list)
    permission_denials: list[str] = Field(default_factory=list)
    # The tool calls of the turn that named a path under Contexer's own records (.contexer/runs, .contexer/shadow.git),
    # refused or not: the run counts them from what the adapter reported while the turn ran (#301).
    records_read: int = 0
    # Sentences of the agent, said while it worked or in its last message, that doubt a check ("this weakens the
    # feature"): kept by the run from a phrase list (graph/doubt.py), masked. A remark to show, never a verdict.
    doubts: list[str] = Field(default_factory=list)
    # Why Contexer ended the turn before the agent said it was done, other than the time limit (which is
    # the status `timeout`): "its model sent nothing for 4m 00s". Empty when the agent ended its own turn.
    stopped_early: str = ""
    # The command that turn was ended for, when it was one that did not end (#324). An adapter gives it whole and
    # as it is, and nowhere else: the run knows the secrets, masks and cuts it (`quoted_command`), and only then
    # puts it into `error` and `stopped_early`.
    stopped_command: str = ""

    @model_validator(mode="after")
    def _total_of_the_parts(self) -> AgentTurn:
        if self.tokens is None and self.usage is not None:
            self.tokens = self.usage.total
        return self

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
    # The provider whose key the agent needs, as OpenCode names it (``config/project.py: for_a_coding_agent``). None: not known.
    key_of: str | None = None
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
        call_timeout: float = 0.0,
    ) -> AgentTurn:
        """Run ``prompt``; continue ``session_id`` if given, else start fresh.

        ``timeout`` ends a turn however busy the agent is. ``silence_timeout`` is for a turn in which the
        agent sends nothing at all: after that many seconds with no sign of it the turn may be ended early,
        with an error that names the model and the time (0: never). An adapter acts on it only where it can
        tell a silent model from an agent inside a long command; one that cannot leaves the turn to ``timeout``.
        ``call_timeout`` is the seconds one shell command may run when it names no timeout of its own (0: commands
        are not timed). An adapter acts on it only where it sees a command begin and end and what it asked for.
        """

    def describe(self) -> str:
        return self.name

    def lacks(self, said: str) -> str:
        """For a turn that failed and ``said`` why: the names of ``.env`` the agent was not given, as a sentence, or ''."""
        from contexer.config.project import keys_hint

        return keys_hint(said, self.key_of)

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

    def turn_counts(self, resumed: str | None, session: str | None, counts: TokenCounts | None) -> TokenCounts | None:
        """The part of ``counts``, a session's running counts, that this turn added: :meth:`turn_cost` for each part.

        The parts are kept beside the session's total, under the session and the part's name, so they are saved
        and carried with it. None when the session's total before this turn is known and its parts are not (a
        run kept by a Contexer from before issue 241): the turn's parts cannot be told from the session's.
        Asked before :meth:`turn_cost`, which keeps the session's new total.
        """
        if counts is None:
            return None
        now = {name: float(getattr(counts, name)) for name in _PARTS}
        before: dict[str, float | None] = {name: self._last.get(f"{resumed}#{name}") if resumed else 0.0 for name in _PARTS}
        unknown = resumed is not None and resumed in self._last and any(value is None for value in before.values())
        if session:
            self._last.update({f"{session}#{name}": value for name, value in now.items()})
        if unknown:
            return None
        if any(now[name] < (before[name] or 0.0) for name in _PARTS):
            return counts  # the session started counting again: taken whole, as its total is
        return TokenCounts(**{name: int(now[name] - (before[name] or 0.0)) for name in _PARTS}, calls=counts.calls)


# The parts of a TokenCounts that a session's running count is kept by.
_PARTS = ("input", "cache_read", "cache_write", "output")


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
