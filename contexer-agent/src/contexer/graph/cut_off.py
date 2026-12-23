"""A coding turn that was cut off, and how a resumed run goes on with it (issue 238).

A node writes to the state only by returning, so a turn that never returned (Ctrl+C, a closed terminal, a
killed process) left nothing of itself in the checkpoint: not the session its agent had opened, not the
files it had written. A resume put the files back to the last finished step and sent the same prompt
again, so a turn stopped at minute 9 of 10 was paid for twice.

The turn is therefore written down while it runs. The adapter says its session as soon as it has one
(``agents/base.py: Progress``) and ``TurnSession`` puts it in ``turn.json`` beside the checkpoint. A resume
whose next node is ``coder_turn`` reads it (``cut_off_turn``), and the node goes on with it
(``continue_turn``): the files the turn had written are brought back, the tamper guard looks at them, and
the agent is told in one sentence, in that session, that it was interrupted.

Whatever is in doubt falls back to what a resume did before, and the run says so in a line: a record for
another attempt or another agent, files that changed after the stop, stopped work that touched what
defines done, a session the agent cannot continue or does not stay in.

``turn.json`` and ``stopped.ref`` are in the run folder, where a coding agent's shell can write. What is
read from them is held to a shape before it is used: a session id becomes an argument of the agent's
command line, and a snapshot an argument of git.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from contexer.agents.base import AgentTurn, CodingAgentAdapter
from contexer.crew.transcript import Masker
from contexer.evidence.rundir import write_whole
from contexer.graph.context import TURN_FILE, CutOffTurn, RunContext
from contexer.graph.facts import left_by_a_stop

# What the agent is sent, in the session it was cut off in. One sentence: the job is in that session already.
CONTINUE = (
    "You were interrupted in the middle of this task and the files are as you left them: check what you had "
    "already done, carry on from there, and finish the task."
)
# A session id as the three agents write them (a UUID, `ses_...`), and nothing that reads as an option.
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_AGENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_WHY_CHARS = 200

# Runs one turn of the coding agent: the prompt, and the session to continue (None: a new one).
RunTurn = Callable[[str, str | None], Awaitable[AgentTurn]]


# -- the record of the turn under way ------------------------------------------------------------


def keep_turn(run_path: Path, n: int, agent: str, session_id: str) -> None:
    """Write down the session attempt ``n``'s turn runs in. Called as soon as the adapter says it, on its thread."""
    if not session_id:
        return
    try:
        write_whole(run_path / TURN_FILE, json.dumps({"n": n, "agent": agent, "session_id": session_id}))
    except OSError:
        pass  # the turn goes on; cut off, it starts again on a resume, as it did before


def forget_turn(run_path: Path) -> None:
    with contextlib.suppress(OSError):
        (run_path / TURN_FILE).unlink(missing_ok=True)


def read_turn(run_path: Path) -> dict[str, Any] | None:
    """The turn that was under way, as ``keep_turn`` wrote it; None when there is none or it is not in that shape."""
    try:
        record = json.loads((run_path / TURN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    n, agent, session = record.get("n"), record.get("agent"), record.get("session_id")
    if isinstance(n, bool) or not isinstance(n, int) or not isinstance(agent, str) or not isinstance(session, str):
        return None
    if not _AGENT.fullmatch(agent) or not _SESSION.fullmatch(session):
        return None
    return {"n": n, "agent": agent, "session_id": session}


def take_turn(run_path: Path) -> dict[str, Any] | None:
    """Read the record once and remove it, as a resume does with ``stopped.ref``: it is about that one stop."""
    record = read_turn(run_path)
    forget_turn(run_path)
    return record


class TurnSession:
    """Told the session a turn runs in, as soon as its agent says it; keeps it beside the checkpoint.

    While a cut-off turn is continued, the session the agent says must be the one that was cut off
    (``expected``). An agent that cannot find a session may open a new one without a word, and that one
    knows nothing of the job: the sentence it would be sent is not an instruction. So the turn is stopped
    at once, and ``strayed`` says where the agent went.
    """

    def __init__(self, run_path: Path, n: int, coder: CodingAgentAdapter) -> None:
        self.run_path, self.n, self.coder = run_path, n, coder
        self.expected = ""
        self.strayed = ""

    def __call__(self, session_id: str) -> None:
        """Called on the adapter's thread (``turn_events.py``)."""
        if self.expected and session_id != self.expected:
            self.strayed = session_id
            self.coder.stop()
            return
        self.keep(session_id)

    def keep(self, session_id: str) -> None:
        keep_turn(self.run_path, self.n, self.coder.name, session_id)


# -- on a resume: is there a turn to go on with ----------------------------------------------------


def cut_off_turn(
    ctx: RunContext, values: Mapping[str, Any], record: Mapping[str, Any] | None, stopped_work: str, found: str
) -> CutOffTurn | None:
    """The turn the run was stopped in, when this resume can continue it; None when it starts again.

    ``record`` is what ``turn.json`` held, ``stopped_work`` the snapshot an orderly stop took ('' after a
    kill), ``found`` the files as the resume found them.
    """
    n = int(values.get("n") or 0) + 1
    if record is None or record["n"] != n:
        return None  # no session was said for this turn: the agent has nothing of it to continue
    coder = ctx.coder(values, n)
    if record["agent"] != coder.name:
        ctx.event(
            "strategy",
            f"Attempt {n}'s turn was cut off in a session of {record['agent']}, and this resume runs {coder.name}, "
            "which cannot continue it: the turn starts again.",
        )
        return None
    if not stopped_work:
        # Killed: nothing was snapshotted and nothing put back, so the files as they were found are the turn's.
        return CutOffTurn(n=n, session_id=record["session_id"], work=found, kept="--before-resume")
    if not _COMMIT.fullmatch(stopped_work) or ctx.shadow.resolve(f"{ctx.run.run_id}/stopped") != stopped_work:
        return None  # not the snapshot this run's stop took
    if ctx.shadow.changed_paths(left_by_a_stop(values), found):
        # A stop leaves the project at a snapshot. It is not there now: files were changed since, and code
        # cannot tell whose they are, so the stopped work is not laid over them.
        return None
    return CutOffTurn(n=n, session_id=record["session_id"], work=stopped_work, kept="--stopped")


def say_put_back(ctx: RunContext, cut: CutOffTurn) -> None:
    """Say which files the resume put back, when the turn that would have brought them back does not run."""
    if cut.put_back:
        ctx.event("revert", cut.put_back)
        cut.put_back = ""


# -- in the node: go on with it ----------------------------------------------------------------


async def continue_turn(
    ctx: RunContext, current: str, cut: CutOffTurn, session: TurnSession, run: RunTurn
) -> tuple[AgentTurn | None, float]:
    """Go on with the turn the run was stopped in: its files, its session, one sentence.

    Returns the turn. When the turn has to start again instead, returns None and what the try cost; the
    files are then at ``current``, the snapshot the turn began from, as a resume left them before.
    """
    assert ctx.guard is not None
    where = f"`contexer restore {ctx.run.run_id} {cut.kept}`"
    ctx.shadow.restore(cut.work)
    # The guard looks at the files that were brought back before any agent or any check does.
    touched = ctx.guard.restore_if_changed()
    if touched:
        ctx.shadow.restore(current)
        ctx.guard.restore_if_changed()
        ctx.event(
            "strategy",
            f"The work of the turn that was cut off had changed what defines done ({', '.join(touched)}), so it was "
            f"not brought back: attempt {cut.n}'s turn starts again from the last finished step. That work is kept: {where}.",
        )
        say_put_back(ctx, cut)
        return None, 0.0
    written = len(ctx.shadow.changed_paths(current, cut.work))
    cut.put_back = ""  # they are back
    ctx.event(
        "strategy",
        f"Continuing attempt {cut.n}'s turn where it was cut off: in the agent's session {cut.session_id}, "
        f"with the {written} file(s) it had written.",
    )
    session.keep(cut.session_id)  # the resume took the record; a stop in this turn finds it again
    session.expected = cut.session_id
    try:
        turn = await run(CONTINUE, cut.session_id)
    finally:
        session.expected = ""
    if turn.status != "failed" or turn.tool_calls or ctx.shadow.changed_paths(cut.work, ctx.shadow.snapshot()):
        return turn, 0.0
    # It failed without a tool call and without touching a file: the agent could not go on in that session
    # (it is gone, the agent opened another one, or it did not start). Nothing of the try is worth keeping;
    # the work still is.
    ctx.shadow.restore(current)
    forget_turn(ctx.run.path)
    why = " ".join(Masker(ctx.secrets()).cut_text(turn.error or turn.status).split())[:_WHY_CHARS]
    if session.strayed:
        why = f"the agent opened another session, {session.strayed[:80]}, instead of going on in it"
    ctx.event(
        "strategy",
        f"The session of the turn that was cut off could not be continued ({why}), so attempt {cut.n}'s turn "
        f"starts again from the last finished step. What it had written is kept: {where}.",
    )
    return None, turn.cost_usd or 0.0


def continued_prompt(sent: str) -> str:
    """What ``attempt-N/prompt.md`` holds for a turn that was continued: the instruction, then the sentence."""
    return (
        f"{sent}\n\n---\n\nThe run was stopped during this turn. When it was resumed, the agent was sent this in the "
        f"same session:\n\n{CONTINUE}\n"
    )
