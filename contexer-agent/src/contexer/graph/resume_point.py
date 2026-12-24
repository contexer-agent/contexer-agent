"""Where `contexer run --resume RUN` would continue a stopped run from, in a sentence.

Read from what a resume itself reads: the checkpoint (which node is next), ``turn.json`` (the coding turn
that was under way) and ``stopped.ref``. Nothing is changed: no file is restored, no snapshot is taken, the
record is left where it is. So the sentence is what a resume would do if the files are still as the run
left them; the resume decides when it runs (``engine.py: _prepare_resume``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from contexer.checkpoint import ShadowRepo, SnapshotError
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR
from contexer.graph.baseline_reuse import earlier_runs
from contexer.graph.build import CHECKPOINT_FILE, shape_only
from contexer.graph.context import ASKING_FILE, STOPPED_FILE
from contexer.graph.cut_off import read_turn

# The step a resume begins with, by the node that is next. ``{n}`` is the attempt the state has reached.
_STEPS = {
    "intent": "drafting the checks from the goal",
    "approve": "the approval of the checks",
    "plan": "planning the first turn",
    "baseline": "replaying the earlier checks and running the project's own commands, before the first turn",
    "guard_snapshot": "recording what attempt {n}'s turn changed; it is proven next, not run again",
    "ensure_app": "starting the app to prove attempt {n}",
    "test": "proving attempt {n} in the browser",
    "score": "scoring attempt {n}",
    "review": "the review of attempt {n}",
    "triage": "deciding what to do after attempt {n}",
    "ask_user": "its question about attempt {n}",
    "diagnose": "writing the repair prompt after attempt {n}",
    "finalize": "writing the outcome",
}


def resume_point(project: Path, run_id: str) -> str:
    """What a resume of ``run_id`` would do first; '' for a run that finished or cannot be read."""
    path = project / CONTEXER_DIR / RUNS_DIR / run_id
    checkpoint = path / CHECKPOINT_FILE
    if not checkpoint.is_file():
        return ""
    from langgraph.checkpoint.sqlite import SqliteSaver

    try:
        with SqliteSaver.from_conn_string(str(checkpoint)) as saver:
            snapshot = shape_only(saver).get_state({"configurable": {"thread_id": run_id}})
    except Exception:  # a checkpoint that cannot be read says nothing; `run --resume` explains it when asked
        return ""
    values: Mapping[str, Any] = snapshot.values or {}
    if not values or not snapshot.next:
        return ""
    command = f"`contexer run --resume {run_id}`"
    n = int(values.get("n") or 0)
    node = str(snapshot.next[0])
    step = _STEPS.get(node, node).format(n=n)
    if any(task.interrupts for task in snapshot.tasks):
        return f"{command} asks again: the run was waiting for an answer ({step})."
    if tuple(snapshot.next) != ("coder_turn",):
        return f"{command} continues after the last step that finished, with {step}."
    return f"{command} {_coding_turn(project, path, run_id, values, n + 1)}"


def asking_attempt(run_dir: Path) -> int | None:
    """The attempt whose files a killed run left out of the project, which holds the code as it was found; None for none (#370)."""
    try:
        held = json.loads((run_dir / ASKING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    n = held.get("attempt") if isinstance(held, dict) else None
    return n if isinstance(n, int) and n > 0 else None


def asking_line(project: Path, run_id: str) -> str:
    """What to know of a run that was killed while the project held the code as it was found, or '' for any other."""
    n = asking_attempt(project / CONTEXER_DIR / RUNS_DIR / run_id)
    if n is None:
        return ""
    return (
        f"Run {run_id} was ended while the project held the code as it was found, to replay an earlier check on it. The files of attempt "
        f"{n} were not put back: `contexer restore {run_id} --attempt {n}` does that."
    )


class FilesNotPutBack(Exception):
    """A new run would start on the code as it was found that a killed run left in the project (#370)."""


def left_asking(project: Path) -> str:
    """Why no new run may start here: the newest one that changed files left the code as it was found. '' when it did not.

    A run's first snapshot is taken for the project as it was: its change is measured from that, and it goes back to that.
    An older run is not named: the run after it took the files as they were.
    """
    root = project / CONTEXER_DIR / RUNS_DIR
    newest = next((run for run in earlier_runs(root) if (root / run / CHECKPOINT_FILE).is_file()), None)
    said = asking_line(project, newest) if newest else ""
    if not said:
        return ""
    return (
        f"{said} A new run would take that code for the project's own, so none is started. To go on with that run instead: "
        f"`contexer run --resume {newest}`. To go on without its work: `contexer restore {newest} --attempt 0`."
    )


def started_lean(project: Path, run_id: str) -> dict[str, Any] | None:
    """What run ``run_id`` turned off in its coding agent when it started (``LoopState.lean``); None when it
    was not lean, or cannot be read. `contexer run --resume` asks before it builds the agent: a resumed run
    keeps the set it was started with."""
    checkpoint = project / CONTEXER_DIR / RUNS_DIR / run_id / CHECKPOINT_FILE
    if not run_id.strip() or not checkpoint.is_file():
        return None
    from langgraph.checkpoint.sqlite import SqliteSaver

    try:
        with SqliteSaver.from_conn_string(str(checkpoint)) as saver:
            values = shape_only(saver).get_state({"configurable": {"thread_id": run_id}}).values or {}
    except Exception:  # `run --resume` says what is wrong with the checkpoint when it reads it
        return None
    lean = values.get("lean")
    return dict(lean) if isinstance(lean, dict) else None


def _coding_turn(project: Path, path: Path, run_id: str, values: Mapping[str, Any], n: int) -> str:
    """The run was stopped inside attempt ``n``'s coding turn: is that turn continued, or started again?"""
    record = read_turn(path)
    if record is None or record["n"] != n:
        return f"starts attempt {n}'s coding turn again, from {_began_from(values)}: its agent had not said a session to continue."
    session = f"the {record['agent']} session {record['session_id']}"
    otherwise = "If that session is gone, the turn starts again instead"
    marker = path / STOPPED_FILE
    if not marker.is_file():
        # Killed: nothing was put back, so the turn's files are the ones in the project.
        return f"continues attempt {n}'s coding turn where it was cut off: in {session}, on the files as they are now. {otherwise}."
    written: int | None = None
    try:
        shadow = ShadowRepo(project)
        work, began = shadow.resolve(f"{run_id}/stopped"), shadow.resolve(f"{run_id}/{_began_at(values)}")
        if work is not None and began is not None:
            written = len(shadow.changed_paths(began, work))
    except (OSError, ValueError, SnapshotError):
        pass
    files = "the files it had written" if written is None else f"the {written} file{'' if written == 1 else 's'} it had written"
    return (
        f"continues attempt {n}'s coding turn where it was cut off: in {session}, with {files} "
        f"(`contexer restore {run_id} --stopped` is that work). {otherwise}, and also if files were changed since the stop."
    )


def _began_at(values: Mapping[str, Any]) -> int:
    """The attempt whose files the turn began from; 0 for the project as the run found it."""
    current = values.get("current")
    snapshots = values.get("snapshots") or {}
    return max((int(k) for k, snap in snapshots.items() if snap == current and str(k).isdigit()), default=0)


def _began_from(values: Mapping[str, Any]) -> str:
    at = _began_at(values)
    return f"attempt {at}'s files" if at else "the project as the run found it"
