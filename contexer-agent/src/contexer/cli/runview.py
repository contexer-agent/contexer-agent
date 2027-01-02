"""What a person sees while ``contexer run`` works.

Two things are drawn from the same events (``graph/context.py: RunEvent``).

**Lines that stay.** One for each attempt, one for what the agent did, one
for the verdict, and under a verdict the checks that did not hold with what
the browser saw. They are printed once and never redrawn, so they read the
same in a terminal, in a CI log and pasted into an issue. The agent's tool
calls are not among them unless ``verbose``: forty lines of "Read file" push
the one line that matters off the screen.

**A block that is redrawn in place**, in a terminal only: the mascot
(``mascot.py``) beside the plan of the run, the attempt and the run's clock;
one lane for each of the three who take part; and every check with its state.
It answers what a person looking up from other work wants to know: is it
still going, who is working, on what, how far is it, what has it cost.

**Three lanes, always in the same place** (issue 233). ``contexer`` guides
and checks and never edits the project: its own agents only read, and the
line under its lane names the one that works and its model. The coding agent, by its own
name, is the only one that writes code: its tool calls are drawn under its
lane, never under Contexer's. ``chromium`` replays the checks. The lane that
works is lit; the others say what they wait for.

**Every clock has a name** (issue 232): ``this step``, ``this turn``,
``this call``, ``this replay``, ``run``. A bare ``0:42`` said nothing about
what it counted.

**While the coding agent works** its lane also says, from the agent's own
events (``graph/turn_events.py``): the tool call it is at and the ones
before it, the last thing it said, its counts so far, and how long it has
sent nothing once that is more than a pause. A timer alone reads the same for
a turn that goes well and for a model that never answers. With ``--plain``
there is no block, so the same facts are lines, each with the agent's name.

**While the browser replays the checks** (issue 234) its lane names the
browser as it reported itself, the check it is at and a bar; each check is
marked as it ends, before the verdict. A line that stays says which browser
replayed how many checks at which address.

The counts are the ones the agent reports: tool calls always, files, tokens
and cost when its stream has them, and nothing in their place when it does
not. Tokens are said by what they are paid as where the agent says the parts
(``usage.py``): sent fresh, read from a cache, written, in how many model
calls. Nothing says how full a model's context is, so the block does not either.

Same rules as the rest of the terminal output (``term.py``): no boxes,
colour for meaning only, one set of marks.

**More than one thread tells the view** (issue 239): the event loop's thread
(every node of the run), the thread that reads a coding agent's stream
(Claude Code and Codex, through ``graph/turn_events.py``), and the main
thread again when Ctrl+C takes the block away. So ``handle``, ``start`` and
``stop`` hold the view's own lock. Rich's refresh thread asks for the block
while it holds the lock of its ``Live``, and a line printed in ``handle``
takes that lock while it holds the view's: the two are taken in both orders.
The drawing therefore never waits for the view (``live_block``): when
another thread is inside ``handle`` it gives the block it drew last, and
the next refresh, an eighth of a second later, draws the new one.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rich.console import Console, RenderableType
from rich.live import Live
from rich.padding import Padding
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from contexer.cli import gestures, runblock, stage, term
from contexer.cli.lastwords import say_why
from contexer.cli.runblock import CREW_NAMES, MAX_CALL_LINES, QUIET_WARN_AFTER, STATE_MARK
from contexer.cli.term import escape
from contexer.cli.usage import count, usage_of, usage_words
from contexer.graph.context import RunEvent

logger = logging.getLogger(__name__)

# Failed checks listed under a verdict in the lines that stay.
MAX_FAILED_LINES = 6
# A tool call in a few words: the agent's name for its tool, as what it does. A tool that is not
# listed keeps its own name.
_CALL_WORDS = {
    "read": "Read",
    "edit": "Edit",
    "multiedit": "Edit",
    "notebookedit": "Edit",
    "patch": "Edit",
    "apply_patch": "Edit",
    "write": "Write",
    "delete": "Delete",
    "bash": "Run",
    "shell": "Run",
    "glob": "Find",
    "grep": "Search for",
    "ls": "List",
    "list": "List",
    "webfetch": "Fetch",
    "websearch": "Search the web for",
    "todowrite": "Update the to-do list",
    "task": "Start a helper",
}


class RunView:
    """Turns a run's events into the lines that stay and the block that is redrawn."""

    def __init__(
        self,
        console: Console,
        *,
        verbose: bool = False,
        project: Path | None = None,
        goal: str = "",
        drafts: bool = False,
        max_attempts: int | None = None,
        budget_usd: float | None = None,
        agent: str = "",
    ) -> None:
        self.console = console
        self.verbose = verbose
        # The coding agent as it describes itself, ``opencode (azure/gpt-5.4)``: its lane is named before its first turn.
        self.agent = agent
        self.coder_model = ""
        # The lane that works now: "contexer", "coder" or "chromium"; "" between two steps.
        self.actor = ""
        # Which of Contexer's own agents works in a step of ``contexer``, and on which model.
        self.crew: dict[str, Any] = {}
        # Whether that step is a command of the project that Contexer runs.
        self.in_command = False
        self.contract_id = ""
        # What the run is for: known from the start, or named by the checks.
        self.goal = " ".join(goal.split())
        # The browser that replays the checks, as it said of itself: ``Chromium 131.0 (headless)``.
        self.browser = ""
        # A replay that is under way: how many checks, how many are behind it, how many of those failed, the
        # one it is at, whether the line that names the browser was printed, which of this run's own checks ended
        # last ("": one of an earlier contract), and whether the browser is at something else for the moment.
        # None: no replay is running.
        self.replay: dict[str, Any] | None = None
        # This run's own checks as the replay under way has left them, by id: passed or not.
        self.replayed: dict[str, bool] = {}
        # How each of those ended: a check that could not be tried did not pass and is no failure.
        self.replay_verdicts: dict[str, str] = {}
        self.running_check = ""
        self.last_replay = ""
        # The outcome of the last verdict, for the mascot's face between two steps.
        self.outcome = ""
        # A run that drafts its checks begins at the first step; one on approved checks begins at build.
        self.step = "draft" if drafts else "build"
        # The ceilings said before the run: the coding agent's turns, and its budget when one is set.
        self.max_attempts = max_attempts
        self.budget_usd = budget_usd
        # What an app that did not start had printed, and the advice with it, as they were last shown.
        self.no_start = ("", "")
        self.project = project
        # Paths in tool calls are shown from here: `Edit src/app.js`, not the whole way from the drive.
        self._roots = _roots(project)
        self.checks: list[dict[str, Any]] = []
        self.earlier_checks = 0
        # Verdicts of the last attempt that was checked, by check id.
        self.verdicts: dict[str, dict[str, Any]] = {}
        self.attempt = 0
        self.doing = ""
        self.activity = ""
        self.activity_since = 0.0
        # What was happening before a project command began, and who did it, to go back to when it ends.
        self._before_command: tuple[str, float, str, dict[str, Any]] = ("", 0.0, "", {})
        # What the mascot's gestures need of the events beside the rest of this view (``gestures.py``).
        self.cues = gestures.Cues()
        self._tab_says = ""
        self.spent_usd = 0.0
        self._turn(None)
        self._started = time.monotonic()
        # How far the run's clock is ahead of this view's: the time a resumed run had used before.
        self._ahead = 0.0
        self._live: Live | None = None
        # Held while an event changes the view or the block is started or taken away; a thread may take it
        # again (Ctrl+C arrives on the main thread, which may be inside ``handle``).
        self._lock = threading.RLock()
        # The block as it was last drawn, for a refresh that comes while another thread changes the view.
        self._drawn: RenderableType = Text("")
        # One spinner for the whole run: a new one at every redraw would always show its first frame.
        self.spinner = Spinner("dots", style="dim")

    # -- events ---------------------------------------------------------------------------------

    def handle(self, event: RunEvent) -> None:
        """One event of the run, from any thread: one at a time."""
        with self._lock:
            self._handle(event)

    def _handle(self, event: RunEvent) -> None:
        # Page text, the agent's words and the app's log are in events: their control characters are shown,
        # never sent to the terminal. The block is made of Text, which does not go through ``escape``.
        event = RunEvent(event.kind, term.inert(event.message), _inert(event.data), event.at, event.log)
        self._ahead = max(self._ahead, event.at - (time.monotonic() - self._started))
        data = event.data
        kind = event.kind
        shown = self._mascot(gestures.gesture, event.at) or gestures.Gesture("idle", event.at)
        if kind == "checks":
            self.checks = list(data.get("checks") or [])
            self.earlier_checks = int(data.get("earlier_checks") or 0)
            self.verdicts = {}
            self.contract_id = str(data.get("contract_id") or "")
            self.goal = " ".join(str(data.get("goal") or "").split())
        elif kind == "attempt-start":
            self.attempt = int(data.get("n") or 0)
            self.max_attempts = data.get("most") or self.max_attempts  # one more for each turn that hung (#434)
            self.doing = str(data.get("doing") or "")
            self.step = "build"
            agent = str(data.get("agent") or self.agent or "the agent")
            self.agent, self.coder_model = agent, str(data.get("model") or "")
            self.outcome, self.replayed, self.replay_verdicts = "", {}, {}
            # Who is waited on while nothing arrives: the model when one is named, else the agent.
            self._turn(event.at, waited_on=str(data.get("model") or agent.split(" (")[0]))
            fresh = " in a fresh session" if data.get("fresh") else ""
            self._line()
            self._line(f"{term.mark('info')} [bold]Attempt {self.attempt}[/] [dim]·[/] {escape(self.doing)}{fresh} with {escape(agent)}")
            self._now("writing the code", event.at, "coder")
        elif kind.startswith("agent") and kind != "agent-done":
            self._agent(event)
        elif kind == "agent-done":
            cost = data.get("cost_usd")
            self.spent_usd = float(data.get("spent_usd") or 0.0)  # the run's total so far, this turn included
            files = int(data.get("files") or 0)
            # The turn's own count of its calls and tokens; an event without them (an older run) has the view's.
            calls = int(data["tool_calls"]) if data.get("tool_calls") is not None else self.tool_calls
            tokens = data.get("tokens") or self.tokens
            # The same tokens by what they are paid as, on a line of their own: beside the rest they are past 80 columns.
            used = usage_words(data.get("usage")) or usage_words(self.usage)
            parts = [f"{files} file{'' if files == 1 else 's'} changed", f"{calls} tool call{'' if calls == 1 else 's'}"]
            if tokens and not used:
                parts.append(f"{count(int(tokens))} tokens")
            parts.append(term.duration(float(data.get("seconds") or 0.0)))
            if cost:
                parts.append(f"${float(cost):.2f}")
            if data.get("status") not in (None, "completed"):
                parts.insert(0, f"[yellow]{escape(str(data.get('status')))}[/]")
            self._line("  " + " [dim]·[/] ".join(parts))
            if used:
                self._line(f"  [dim]{escape(used)}[/]")
            if data.get("status") not in (None, "completed") and data.get("error"):
                # Why the turn did not complete: it was in the trace and in run.json, and not on the screen.
                self._line(f"  {term.mark('warn')} {escape(str(data['error']))}")
            self._turn(None)  # the turn is over; what runs next is not the agent
            self._now("", event.at)
        elif kind == "phase" and data.get("proving"):
            self.step = "prove"
            self.attempt = int(data.get("n") or self.attempt)  # a run resumed here began no attempt
            self._now(f"Proving {data['proving']} checks in Chromium", event.at, "chromium")
            self._begin_replay(int(data["proving"]))
        elif kind == "phase-quiet":
            actor = str(data.get("actor") or "contexer")
            self._now(event.message, event.at, actor, data if actor == "contexer" else None)
            if actor == "chromium" and data.get("proving"):  # the earlier checks, replayed before the first turn
                self._begin_replay(int(data["proving"]))
            elif self.replay is not None:
                self.replay["aside"] = True  # pages are looked at, or a replay of a few checks is about to begin
            if not self.console.is_terminal:
                who = self._crew_name(data)
                self._line(f"  [dim]{escape(f'{who}: ' if who else '')}{escape(event.message)}[/]")
        elif kind in ("browser", "check-start", "check-done"):
            self._replaying(event)
        elif kind == "verdict":
            self._verdict(data)
            self.outcome = str(data.get("outcome") or "")
            self.replayed, self.replay_verdicts, self.running_check = {}, {}, ""  # the verdicts say it from here on
            if data.get("outcome") == "pass":
                self.step = "review"  # what follows a pass; a repair the review asks for begins a new attempt
            self._now("", event.at)
        elif kind in ("strategy", "revert", "review") and event.message:
            self._line(f"  {term.mark('info' if _informational(event) else 'warn')} {escape(event.message)}")
        elif kind == "command-start":
            # A project command the review runs: a test suite can take minutes, and the block says which one.
            # Contexer runs it, not the coding agent: it is drawn in Contexer's lane.
            self._before_command = (self.activity, self.activity_since, self.actor, self.crew)
            self._now(event.message or f"Running {data.get('command')}", event.at, "contexer")
            self.in_command = True
        elif kind == "command":
            self._line(f"  {_command_line(data)}")
            self._now(*self._before_command)
        elif kind == "approved":
            self.step = "build"
            self._line(f"{term.mark('pass')} {escape(event.message)}")
        elif kind == "app" and event.message:
            self._line(f"  [dim]{escape(event.message)}[/]")
            advice = str(event.data.get("advice", ""))
            if (event.log or advice) and (event.log, advice) != self.no_start:  # the same start is tried again at each attempt
                self.no_start = event.log, advice
                say_why(self.console, self.project, event.log, advice)
        elif kind == "end":
            self.step = "hand off"
            # Nothing is happening from here on, so the block does not come back: with the last step still
            # named, the line below started it again, and it stood there until the command stopped it once more.
            self._now("", event.at)
            self.stop()
        self._mascot(gestures.follow, event, shown)
        if kind != "end":
            self._tab(self._far())
        self._refresh()

    def _far(self) -> str:
        """How far the run is, for the terminal's tab: ``prove, 3 of 7``."""
        if self.replay is not None and self.replay["total"]:
            return f"{self.step}, {self.replay['done']} of {self.replay['total']}"
        of = f" of {self.max_attempts}" if self.max_attempts else ""
        return f"{self.step}, attempt {self.attempt}{of}" if self.attempt else self.step

    def _tab(self, text: str) -> None:
        if text != self._tab_says:
            self._tab_says = text
            term.tab(self.console, text)

    def _mascot(self, ask: Callable[..., Any], *about: Any) -> Any:
        """What ``gestures.py`` answers. A fault in it is no reason to lose an event or stop a run: then it is None."""
        try:
            return ask(self, *about)
        except Exception:  # noqa: BLE001 - a picture, never the run
            logger.debug("The mascot's gesture could not be told", exc_info=True)
            return None

    def _turn(self, at: float | None, waited_on: str = "") -> None:
        """A coding turn begins ``at`` seconds into the run, or (None) no turn is running: nothing of the last one is kept."""
        self.turn_since = at
        self.waited_on = waited_on
        self.tool_calls = 0
        # The turn's tool calls as the block words them, the last few.
        self.calls: list[str] = []
        # What the agent is inside or has begun, and since when: a call while that runs (then it is the
        # last of ``calls``), or "Thinking". Empty when the next thing is the model's to send.
        self.busy = ""
        self.busy_since = 0.0
        self.in_call = False
        # The tool of that call, by the agent's own name for it.
        self.tool = ""
        self.said = ""
        self.heard_at = at or 0.0
        # Counts the agent reported for the turn so far. None: it has not said, which is not zero.
        self.files: int | None = None
        self.tokens: int | None = None
        # The same tokens by what they are paid as (cli/usage.py), where the agent says the parts.
        self.usage: dict[str, int] | None = None
        self.turn_cost: float | None = None

    def _agent(self, event: RunEvent) -> None:
        """Something the coding agent reported during its turn (``graph/turn_events.py`` lists the kinds)."""
        data, kind = event.data, event.kind
        if kind == "agent-quiet":
            # The run's own line about a silence, for a log. In a terminal the block says it, from its clock.
            if not self.console.is_terminal:
                warn = float(data.get("seconds") or 0.0) >= QUIET_WARN_AFTER
                self._line(f"  {term.mark('warn')} {escape(event.message)}" if warn else f"    [dim]{escape(event.message)}[/]")
            return
        if kind == "agent-note":
            if self.verbose:
                self._line(f"    [dim]{escape(event.message)}[/]")
            return
        if kind == "agent-notice":
            # What was done to the turn, which the agent's own events do not say: a line that stays.
            self._line(f"  {term.mark('warn')} {escape(event.message)}")
            return
        self.heard_at = event.at
        if data.get("files") is not None:
            self.files = int(data["files"])
        if data.get("tokens") is not None:
            self.tokens = int(data["tokens"])
            self.usage = usage_of(data.get("usage"))  # said with the total, or not at all
        if data.get("cost_usd") is not None:
            self.turn_cost = float(data["cost_usd"])
        log = term.is_plain(self.console)  # --plain has no block: what the agent does and says is a line
        if kind == "agent":
            self.tool_calls += 1
            call = self._call(event.message, data)
            if data.get("running"):
                self.calls.append(call)
                self.busy, self.busy_since, self.in_call = call, event.at, True
                self.tool = str(data.get("tool") or "")
            elif self.in_call:
                self.calls.insert(len(self.calls) - 1, call)  # over already: it goes before the one that still runs
            else:
                self.calls.append(call)
            del self.calls[:-MAX_CALL_LINES]
            # In a log a call carries the name of who made it: the coding agent, never Contexer (issue 233).
            by = f"{escape(self.coder_name())} {term.plain_mark('info')[0]} "
            if self.verbose:
                self._line(f"    [dim]{by}{escape(self._local(event.message))}[/]")
            elif log:
                self._line(f"    [dim]{by}{escape(call)}[/]")
        elif kind == "agent-busy":
            self.busy, self.busy_since, self.in_call = event.message, event.at, False
        elif kind == "agent-idle":
            self.busy, self.in_call = "", False
        elif kind == "agent-says":
            self.said = event.message
            if log:
                self._line(f'    [dim]{escape(self.coder_name())}: "{escape(self.said)}"[/]')

    def _call(self, line: str, data: dict[str, Any]) -> str:
        """A tool call in a few words, ``Run npm test``: from the tool and its target when the event has them, else its line."""
        tool = str(data.get("tool") or "")
        if not tool:
            return self._local(line)
        target = " ".join(self._local(str(data.get("target") or "")).split())
        return f"{_CALL_WORDS.get(tool.lower(), tool)} {target}".strip()

    # -- who works ------------------------------------------------------------------------------

    def coder_name(self) -> str:
        """The coding agent by its own short name, ``opencode``; "coding agent" until the run has named one."""
        return self.agent.split(" (")[0].strip() or "coding agent"

    def _crew_name(self, data: dict[str, Any]) -> str:
        """``Contexer's Planner (gpt-5.4, reads only)`` for a step of Contexer's own agents; '' when the event names none."""
        if data.get("actor") != "contexer" or not data.get("agent"):
            return ""
        name = CREW_NAMES.get(str(data["agent"]), str(data["agent"]))
        model = str(data.get("model") or "")
        return f"Contexer's {name} ({model + ', ' if model else ''}reads only)"

    # -- a replay, check by check (issue 234) -----------------------------------------------------

    def _begin_replay(self, total: int) -> None:
        self.replay = {"total": total, "done": 0, "failed": 0, "running": False, "said": False, "last": "", "aside": False}
        self.replayed, self.replay_verdicts, self.running_check = {}, {}, ""

    def _replaying(self, event: RunEvent) -> None:
        """The browser that was launched, or one check as it starts or ends (``verification/runner.py: ReplayProgress``)."""
        data, kind, replay = event.data, event.kind, self.replay
        own = str(data.get("contract") or "") == self.contract_id
        check = str(data.get("id") or "")
        if kind == "browser":
            named = str(data.get("browser") or "chromium")
            window = "headless" if data.get("headless", True) else "with a window"
            self.browser = f"{named[:1].upper()}{named[1:]} {data.get('version') or ''}".rstrip() + f" ({window})"
            if replay is not None and not replay["said"]:
                # A line that stays: which browser replays how many checks, and where. Once for a replay, though a
                # browser is launched for each contract.
                replay["said"] = True
                count = int(replay["total"])
                at = f" at {escape(str(data['url']))}" if data.get("url") else ""
                self._line(f"  {term.mark('info')} {escape(self.browser)} replays {count} check{'' if count == 1 else 's'}{at}")
            return
        if replay is None:
            return
        if kind == "check-start":
            replay["running"], replay["aside"] = True, False
            self.running_check = check if own else ""
            return
        passed = bool(data.get("passed"))
        verdict = str(data.get("verdict") or ("verified" if passed else "refuted"))  # an older event says only whether it passed
        replay["running"] = False
        replay["done"] += 1
        replay["last"] = check if own else ""
        replay["failed"] += 1 if verdict == "refuted" else 0
        self.running_check = ""
        if own:
            self.replayed[check], self.replay_verdicts[check] = passed, verdict
        if self.verbose:
            described = {str(c.get("id")): str(c.get("description") or c.get("id")) for c in self.checks}
            name = described.get(check, check) if own else f"{data.get('contract')}/{check}"
            flaky = " [dim]·[/] [yellow]flaky[/]" if data.get("flaky") else ""
            took = term.duration(float(data.get("seconds") or 0.0))
            self._line(f"      {term.mark('pass' if passed else 'fail')} {escape(name)} [dim]·[/] {took}{flaky}")

    def _verdict(self, data: dict[str, Any]) -> None:
        rows = list(data.get("checks") or [])
        self.verdicts = {str(row.get("id")): row for row in rows}
        proven = sum(1 for row in rows if row.get("verdict") == "verified")
        failed = sum(1 for row in rows if row.get("verdict") == "refuted")
        unchecked = len(rows) - proven - failed
        passed = data.get("outcome") == "pass"
        self.last_replay = (
            f"{int(data.get('verified') or 0)} of {int(data['total'])} proven" if data.get("total") is not None else f"{proven} of {len(rows)} proven"
        )
        # The count every record of the run gives (GateDecision.proven_count): the checks proven of all that were
        # replayed, earlier ones too. An event without the totals (an older run) has this contract's checks.
        if data.get("total") is not None:
            parts = [f"{int(data.get('verified') or 0)} of {int(data['total'])} checks proven"]
        else:
            parts = [f"{proven} of {len(rows)} checks proven"]
        if failed:
            parts.append(f"{failed} failed")
        if unchecked:
            parts.append(f"{unchecked} could not be checked")
        if data.get("no_check_ran"):
            # "0 of 0 checks proven" with nothing beside it said nothing: the app did not start, or Contexer
            # could not sign in (#286). The reason is the run's own words, cut to one line where it is made.
            parts.append(f"[yellow]{escape(str(data['no_check_ran']))}[/]")
        broke = int(data.get("others_failing") or 0)
        # "Broke" is said of what the state holds as a regression: a check that passed before the first turn.
        # An earlier check that fails without that is said to fail (#304). An older event has no list: as before.
        regressed = min(broke, len(data["regressions"])) if data.get("regressions") is not None else broke
        fails = broke - regressed
        # Earlier checks that failed before the run began: not counted, and said on every verdict, a pass too.
        stale = int(data.get("stale") or 0)
        # Earlier checks that fail and were not judged, not counted: in a run with no replay before its first turn, or
        # because they fail on the code as it was found too, on the data there is now (#370).
        not_judged = int(data.get("not_judged") or 0)
        as_found = min(not_judged, int(data.get("fails_as_found") or 0))
        if regressed:
            parts.append(f"[red]{regressed} earlier check{'' if regressed == 1 else 's'} broke[/]")
        if fails:
            parts.append(f"[red]{fails} earlier check{'s fail' if fails != 1 else ' fails'} (not seen to pass before the run)[/]")
        if stale:
            parts.append(f"[yellow]{stale} earlier check{' was' if stale == 1 else 's were'} already failing before this change[/]")
        for aside, why in ((not_judged - as_found, "no replay before the first turn"), (as_found, "fail{s} on the code as it was found too")):
            if aside:
                parts.append(f"[yellow]{aside} earlier check{'' if aside == 1 else 's'} not judged ({why.format(s='s' if aside == 1 else '')})[/]")
        if not broke and not stale and not not_judged and self.earlier_checks:
            parts.append(f"{self.earlier_checks} earlier checks still pass")
        style = "green" if passed else "red" if (failed or broke) else "yellow"
        self._line(f"  {term.mark('pass' if passed else 'fail' if (failed or broke) else 'open')} [{style}]{parts[0]}[/]" + "".join(f" [dim]·[/] {p}" for p in parts[1:]))
        described = {str(c.get("id")): str(c.get("description") or c.get("id")) for c in self.checks}
        wrong = [row for row in rows if row.get("verdict") != "verified"]
        table = Table.grid()
        table.add_column(width=2, no_wrap=True)
        table.add_column(overflow="fold")
        for row in wrong[:MAX_FAILED_LINES]:
            mark = term.mark(STATE_MARK.get(str(row.get("verdict")), "open"))
            why = str(row.get("evidence") or "").strip()
            left = str(row.get("left_data") or "")  # what may be in the app's data; the end of the run says what to do (#537)
            name = escape(described.get(str(row.get("id")), str(row.get("id"))))
            if term.is_plain(self.console):  # --plain: a check and what the browser saw are one line
                seen = " ".join(why.split())
                said = f"{seen.removesuffix('.')}. {left}" if seen and left else seen or left
                self._line(f"      {mark} {name}" + (f": {escape(said)}" if said else ""))
                continue
            table.add_row(mark, name + (f"\n[dim]{escape(why)}[/]" if why else "") + (f"\n[yellow]{escape(left)}[/]" if left else ""))
        if table.row_count:
            self.console.print(Padding(table, (0, 0, 0, 6), expand=False), highlight=False)
        if len(wrong) > MAX_FAILED_LINES:
            self._line(f"      [dim]and {len(wrong) - MAX_FAILED_LINES} more; all of them are in the report[/]")
        for found in list(data.get("regressions") or [])[:MAX_FAILED_LINES]:
            self._line(f"      {term.mark('fail')} Regression: {escape(str(found.get('check')))}, broken in attempt {found.get('attempt')}")

    def _local(self, text: str) -> str:
        for root in self._roots:
            if root in text:
                # What is left is a path inside the project: written one way on every system.
                text = text.replace(root, "").replace("\\", "/")
        return text

    # -- the lines that stay --------------------------------------------------------------------

    def _line(self, markup: str = "") -> None:
        self.console.print(markup, highlight=False, soft_wrap=False)

    # -- the block that is redrawn ------------------------------------------------------------------

    def _now(self, activity: str, at: float, actor: str = "", crew: dict[str, Any] | None = None) -> None:
        """What is happening from ``at`` on, and in whose lane; ``crew`` names the agent of Contexer's that does it."""
        self.activity, self.activity_since = activity, at
        self.actor, self.crew = (actor if activity else ""), dict(crew or {})
        self.in_command = False
        if self.actor != "chromium":
            self.replay, self.running_check = None, ""  # a replay that sent no verdict (the earlier checks) is over

    def start(self) -> None:
        """Begin drawing the live block. Does nothing where there is no terminal (CI, a pipe)."""
        with self._lock:
            if self._live is None and self.console.is_terminal:
                often = 2 if stage.is_still() else 8  # with nothing that moves only the clock changes
                self._live = Live(_Block(self), console=self.console, refresh_per_second=often, transient=True)
                self._live.start()

    def stop(self) -> None:
        """Take the live block away, for a question to the person or at the end. ``handle`` brings it back."""
        with self._lock:
            self._tab("")
            if self._live is not None:
                # Rich's stop only tells its refresh thread to end. Waiting for it means nothing redraws the
                # block once this returns: the thread never waits for the view (``live_block``), so it cannot hang.
                refresher = getattr(self._live, "_refresh_thread", None)
                self._live.stop()
                self._live = None
                if refresher is not None and refresher is not threading.current_thread():
                    refresher.join(timeout=2.0)

    def _refresh(self) -> None:
        if self._live is None and self.activity:  # before the first attempt too: drafting and planning take time
            self.start()

    def _elapsed(self) -> float:
        """Seconds into the run, by the run's own clock: a resumed run begins where the earlier one stopped."""
        return time.monotonic() - self._started + self._ahead

    def live_block(self, now: float | None = None) -> RenderableType:
        """The block as it would be drawn ``now`` seconds into the run (``runblock.py``).

        It never waits: while another thread is inside ``handle`` it is the block that was drawn last.
        """
        if not self._lock.acquire(blocking=False):
            return self._drawn
        try:
            self._drawn = runblock.draw(self, self._elapsed() if now is None else now)
            return self._drawn
        finally:
            self._lock.release()


class _Block:
    """Asks the view for its block at every refresh, so the clocks move while nothing else happens."""

    def __init__(self, view: RunView) -> None:
        self.view = view

    def __rich__(self) -> RenderableType:
        return self.view.live_block()


def _inert(value: Any) -> Any:
    """``value`` with every string in it inert (``term.inert``), however deep: an event's data is plain values."""
    if isinstance(value, str):
        return term.inert(value)
    if isinstance(value, dict):
        return {key: _inert(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_inert(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_inert(item) for item in value)
    return value


def _informational(event: RunEvent) -> bool:
    """Whether a decision of the run is information, not something a person must look at.

    A review's count of notes, a revert to a better attempt, the context that was read, the move triage
    chose and whether a repair continues the session are the run working as designed. Any other ``strategy`` line says something did not
    finish or is not known (an agent that stopped, checks that were already failing): those stay warnings.
    """
    if event.kind == "review":  # a repair it asks for is the run working; a high-severity note is for a person
        return not event.data.get("high")
    if event.kind == "revert":  # back to a better attempt is the run working; back to nothing is not
        return not event.message.startswith("No attempt")
    return "move" in event.data or "sources" in event.data or "session" in event.data or event.data.get("left") == 0  # graph/restyle.py: all gone


def _command_line(data: dict[str, Any]) -> str:
    """``› npm run test passed · 3m 12s``: a project command the review ran, how it ended and how long it took."""
    command = escape(str(data.get("command") or data.get("name") or "a project command"))
    status = str(data.get("status") or "")
    took = term.duration(float(data.get("seconds") or 0.0))
    if status == "passed" and data.get("retried"):  # failed, then passed on the same files (REL-19)
        return f"{term.mark('warn')} {command} failed, then passed with no change: unstable [dim]·[/] {took}"
    if status == "passed":
        return f"{term.mark('info')} {command} passed [dim]·[/] {took}"
    if status == "failed":
        code = data.get("exit_code")
        failed = f"failed with exit code {code}" if code is not None else "failed"
        failed += " twice in a row" if data.get("retried") else ""
        failed += ", as before this change" if data.get("before") in ("failed", "unstable") else ""
        return f"{term.mark('warn')} {command} {failed} [dim]·[/] {took}"
    return f"{term.mark('warn')} {command} did not finish [dim]·[/] stopped after {took}"


def _roots(project: Path | None) -> list[str]:
    """The project folder as an agent may write it, with either kind of slash, longest first."""
    if project is None:
        return []
    base = str(project.resolve())
    forms = {base + "\\", base.replace("\\", "/") + "/", base + "/"}
    return sorted(forms, key=len, reverse=True)
