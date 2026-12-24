"""A coding turn as events: what the agent reports while it works, and a line when it reports nothing.

"Agent working" and a clock read the same for a turn that goes well and for a model that never answers.
The adapter says what its agent's own stream says (``agents/base.py: Progress``); here that becomes run
events, so the view, ``--json`` and ``trace.jsonl`` hold the same facts:

* ``agent``: a tool call began. The message is the call's line; the data has ``tool`` and ``target`` when
  the adapter knows them, ``running`` when it will say that the call is over, and ``records`` when the
  call names a path under Contexer's own records (``agents/records.py``).
* ``agent-busy``: the model has begun something that is not a tool call yet ("Thinking").
* ``agent-idle``: what was running or begun is over; the next thing is the model's to send.
* ``agent-says``: one line of what the agent said.
* ``agent-usage``: only the counts changed.
* ``agent-note``: a line for a log (the agent's session id).
* ``agent-notice``: something done to the turn that a person should see (a permission that was refused).
* ``agent-quiet``: the agent has sent nothing for a while, with ``model`` and ``seconds``.

``files``, ``tokens`` and ``cost_usd`` ride on any of the first five when the agent's stream has them, and
with ``tokens`` its parts in ``usage`` (``input``, ``cache_read``, ``cache_write``, ``output``, ``calls``:
``agents/base.py: TokenCounts``) when the agent says them apart.

The session a turn runs in (a ``session`` progress) is no event. It goes to ``on_session``, which the run uses
to write it beside the checkpoint while the turn is under way (``cut_off.py``).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from contexer.agents.base import CallWatch, CodingAgentAdapter, Progress, TurnWatcher, span
from contexer.agents.records import names_records
from contexer.crew.transcript import Masker
from contexer.graph.context import RunContext
from contexer.graph.doubt import MAX_AGENT_DOUBTS, doubt_sentences

# Seconds with nothing from the coding agent before the run says so, and between two such lines after that.
QUIET_AFTER = 30.0
QUIET_EVERY = 30.0
# How often the silence is measured.
QUIET_TICK = 5.0
# What the agent said, kept to one line of this length: enough to follow it, not its whole answer.
QUOTE_CHARS = 300


class TurnEvents:
    """Passes on what the coding agent reports during one turn, and says when it has reported nothing.

    A terminal shows a silence from its own clock (``cli/runview.py``). A CI log and ``--json`` have no
    clock, so the run says it: after ``QUIET_AFTER`` seconds, then every ``QUIET_EVERY`` while it lasts.
    Nothing is said while the agent is inside a call it announced, or the model has begun to answer: a
    long command is not a silent model.
    """

    def __init__(self, ctx: RunContext, coder: CodingAgentAdapter, on_session: Callable[[str], None] | None = None) -> None:
        self.ctx = ctx
        # Told the session the turn runs in, as soon as the agent has one (a ``session`` progress).
        self._on_session = on_session
        # Who is waited on: the model when Contexer chose one, else the agent by its name.
        self.model = coder.model or coder.name
        self.watcher = TurnWatcher(self.tell)
        # What the agent says can quote a page or a file; the secrets the run knows are not passed on.
        self._mask = Masker(ctx.secrets()).text
        self._mask_cut = Masker(ctx.secrets()).cut_text  # the adapter cuts a call's target, and knows no secret
        self._heard = time.monotonic()
        self._busy = False
        # The turn's first model call and its latest, from the counts that ride on what is reported (issue 241).
        self.calls = CallWatch()
        # The tool calls that named a path under Contexer's own records, refused or not (#301). The adapter marks
        # a call from its whole input; a line from an adapter that sends only lines is read as it is.
        self.records_read = 0
        # What the agent said that doubts a check, as it was said and masked (#250): the run shows it beside the result.
        self.doubts: list[str] = []

    def tell(self, progress: Progress) -> None:
        """One thing the agent reported. Called from the adapter, for Claude Code and Codex on its reader thread."""
        self._heard = time.monotonic()
        self.calls.see(progress.usage)
        if progress.kind == "session":
            # Not an event: it is for the run, which keeps it in case the turn is cut off (graph/cut_off.py).
            if self._on_session is not None and progress.session_id:
                self._on_session(progress.session_id)
            return
        counts: dict[str, Any] = {
            name: value
            for name, value in (("files", progress.files), ("tokens", progress.tokens), ("cost_usd", progress.cost_usd))
            if value is not None
        }
        if progress.usage is not None:
            counts["usage"] = progress.usage.model_dump()
        if progress.kind == "tool":
            # A call that is not running was over when it was reported; one that began before it may still run.
            self._busy = self._busy or progress.running
            # A command line can hold a key or a password, and `--plain` prints every call: masked like the rest.
            target = self._mask_cut(progress.target) if progress.target else ""
            call: dict[str, Any] = {name: value for name, value in (("tool", progress.tool), ("target", target)) if value}
            if progress.running:
                call["running"] = True
            if progress.records or names_records(progress.text, progress.target):
                self.records_read += 1
                call["records"] = True
            self.ctx.event("agent", self._mask_cut(progress.text), **call, **counts)
        elif progress.kind == "busy":
            self._busy = True
            self.ctx.event("agent-busy", self._mask(progress.text), **counts)
        elif progress.kind == "idle":
            self._busy = False
            self.ctx.detail("agent-idle", **counts)
        elif progress.kind == "message":
            if len(self.doubts) < MAX_AGENT_DOUBTS:  # from the whole message: the event below keeps one line of it
                self.doubts += doubt_sentences(self._mask(progress.text))[: MAX_AGENT_DOUBTS - len(self.doubts)]
            said = " ".join(self._mask(progress.text).split())
            if len(said) > QUOTE_CHARS:
                said = said[: QUOTE_CHARS - 1].rstrip() + "…"
            if said:
                self.ctx.event("agent-says", said, **counts)
        elif progress.kind == "usage":
            if counts:
                self.ctx.detail("agent-usage", **counts)
        elif progress.text:
            self.ctx.event("agent-notice" if progress.kind == "notice" else "agent-note", self._mask_cut(progress.text))

    async def say_when_quiet(self) -> None:
        """Runs beside the turn, and is cancelled when the turn ends."""
        said = 0.0  # how long the silence had lasted when it was last said
        while True:
            await asyncio.sleep(QUIET_TICK)
            quiet = time.monotonic() - self._heard
            if self._busy or quiet < QUIET_AFTER:
                said = 0.0
            elif quiet - said >= QUIET_EVERY:
                said = quiet
                self.ctx.event("agent-quiet", f"no answer from {self.model} for {span(quiet)}", seconds=round(quiet), model=self.model)
