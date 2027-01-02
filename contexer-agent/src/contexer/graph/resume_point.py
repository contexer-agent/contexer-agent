"""Where `contexer run --resume RUN` would continue a stopped run from, in a sentence.

Read from what a resume itself reads: the checkpoint (which node is next), ``turn.json`` (the coding turn
that was under way) and ``stopped.ref``. Nothing is changed: no file is restored, no snapshot is taken, the
record is left where it is. So the sentence is what a resume would do if the files are still as the run
left them; the resume decides when it runs (``engine.py: _prepare_resume``).

And whether a run may start at all where another was killed while the project held the code as it was found
(``settle_left_asking``, which takes the mark of that run away once it is no longer true), and what a run that
starts says of one that was killed before it (``left_by_a_kill``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from contexer.checkpoint import ShadowRepo, SnapshotError
from contexer.checkpoint.outside import named
from contexer.contract.store import CONTEXER_DIR
from contexer.controller.shared import LOCK_FILES
from contexer.evidence.rundir import RUNS_DIR
from contexer.graph.baseline_reuse import earlier_runs
from contexer.graph.build import CHECKPOINT_FILE, shape_only
from contexer.graph.context import ASKING_FILE, STOPPED_FILE
from contexer.graph.cut_off import read_turn
from contexer.graph.saved_meanwhile import asking_mark

# The step a resume begins with, by the node that is next. ``{n}`` is the attempt the state has reached.
_STEPS = {
    "intent": "drafting the checks from the goal",
    "reading": "its question about which reading of the goal is meant",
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
    try:
        return _read_point(project, path, run_id)
    except Exception:  # one that cannot be read, or holds anything else (an agent can write it), says nothing; `run --resume` explains it
        return ""


def _read_point(project: Path, path: Path, run_id: str) -> str:
    from langgraph.checkpoint.sqlite import SqliteSaver

    with SqliteSaver.from_conn_string(str(path / CHECKPOINT_FILE)) as saver:
        snapshot = shape_only(saver).get_state({"configurable": {"thread_id": run_id}})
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
    n = asking_mark(run_dir).get("attempt")
    return n if isinstance(n, int) and n > 0 else None


def _finished(run_dir: Path) -> bool:
    """Whether the run reached its own end, so that what the project holds is what its outcome says.

    A run that was stopped, went on and was killed still has the ``run.json`` of the stop ("cancelled"): that is no end.
    """
    try:
        ended = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(ended, dict) and bool(ended.get("terminal")) and ended["terminal"] not in ("cancelled", "internal_error")


def asking_line(project: Path, run_id: str) -> str:
    """What to know of a run that was killed while the project held the code as it was found, or '' for any other."""
    folder = project / CONTEXER_DIR / RUNS_DIR / run_id
    n = asking_attempt(folder)
    if n is None or _finished(folder):
        return ""
    if isinstance(left := asking_mark(folder).get("left"), list):
        return (
            f"Run {run_id} put the code as it was found into the project, to compare the attempt with it. The files of attempt {n} are back, "
            f"except {named([str(path) for path in left])}, which a program had open: `contexer restore {run_id} --attempt {n}` puts back all of that attempt."
        )
    return (
        f"Run {run_id} was ended while the project held the code as it was found, to compare the attempt with it. The files of attempt "
        f"{n} were not put back: `contexer restore {run_id} --attempt {n}` does that."
    )


class FilesNotPutBack(Exception):
    """A new run would start on the code as it was found that a killed run left in the project (#370)."""


def left_asking(project: Path, resumed: str = "") -> str | None:
    """The newest run that changed files, when it was killed while the project held the code as it was found; None when not.

    An older run is not named: the run after it took the files as they were. Nor is the one to be ``resumed``: that resume
    puts its files back (``engine.py: _prepare_resume``).
    """
    root = project / CONTEXER_DIR / RUNS_DIR
    newest = next((run for run in earlier_runs(root) if (root / run / CHECKPOINT_FILE).is_file()), None)
    return newest if newest and newest != resumed and asking_line(project, newest) else None


def settle_left_asking(project: Path, resumed: str = "", *, look_only: bool = False) -> str:
    """Before a run starts, or ``resumed`` goes on, where a killed one may have left the code as it was found (#370).

    Raises :class:`FilesNotPutBack` while the files are as that kill left them: the new run's first snapshot is taken for
    the project as it was, so its change would be measured from that code and it would go back to that code. Once
    somebody has changed one of those files, or put them back by hand, the project is theirs again: the marker is taken
    away, and the answer is the line that says so. '' when there is nothing to say. ``look_only`` changes nothing.
    """
    run = left_asking(project, resumed)
    if run is None:
        return ""
    n = asking_attempt(project / CONTEXER_DIR / RUNS_DIR / run)
    if _as_the_kill_left_them(ShadowRepo(project, run), run, n):
        other = f"Run {resumed} would go on from that code" if resumed else "A new run would take that code for the project's own"
        raise FilesNotPutBack(
            f"{asking_line(project, run)} {other}, so it is not started. To go on with run {run} instead: "
            f"`contexer run --resume {run}`. To go on without its work: `contexer restore {run} --attempt 0`. Each of these keeps files "
            f"made since, and names those it puts back. To go on from the files as they are now, delete "
            f"{CONTEXER_DIR}/{RUNS_DIR}/{run}/{ASKING_FILE}."
        )
    if look_only:
        return ""
    (project / CONTEXER_DIR / RUNS_DIR / run / ASKING_FILE).unlink(missing_ok=True)
    return (
        f"Run {run} was ended while the project held the code as it was found, and that is not what the project holds now. So this run takes the "
        f"files as they are; `contexer restore {run} --attempt {n}` still has the attempt that run was in."
    )


def left_by_a_kill(project: Path, resumed: str = "") -> str:
    """What a run that starts, or ``resumed`` that goes on, says of a run before it that was killed; '' when there is nothing to say.

    Asked under the run lock and before the first snapshot, so a run with a checkpoint and no outcome is not one that works
    (#269). Only the newest run is named: an older one's files were taken as they were by the run after it. Raises
    what :func:`settle_left_asking` raises. Nothing is put back: what differs may be the person's own work since.
    """
    if said := settle_left_asking(project, resumed):
        return said
    root = project / CONTEXER_DIR / RUNS_DIR
    run = next((run for run in earlier_runs(root) if (root / run / CHECKPOINT_FILE).is_file()), "")
    if not run or run == resumed or (root / run / "run.json").is_file():
        return ""
    said = f"Run {run} was ended before it finished."
    changed: list[str] = []
    try:
        shadow = ShadowRepo(project, run)
        if (found := shadow.resolve(f"{run}/0")) is not None:
            changed = shadow.changed_paths(found, shadow.snapshot())
    except (OSError, SnapshotError):
        pass  # a damaged snapshot of that run is no reason to refuse this one
    if resume_point(project, run):
        said += f" To go on with it, stop this run and use `contexer run --resume {run}`."
    if changed:
        files = "1 file is not as it found it" if len(changed) == 1 else f"{len(changed)} files are not as it found them"
        said += (
            f" {files}, any change of your own since then among them: {named(changed)}. `contexer restore {run} --attempt 0` puts "
            f"the project back as it found it and undoes your own changes too; `contexer restore {run} --undo` brings them back."
        )
    return said


def _as_the_kill_left_them(shadow: ShadowRepo, run: str, n: int | None) -> bool:
    """Whether every file that attempt ``n`` changed is still as it was found, or as the attempt had it, and not all are the latter.

    Some of each is a kill while the files were being replaced. A file that is neither was changed by somebody since. What
    the app wrote while the checks ran (its data in a file) says nothing: it writes that on either code. Nor does a lock
    file beside other files: the install made for the question, on the package files of that code, may have written it.
    """
    found, turn, held = (shadow.resolve(f"{run}/{name}") for name in ("0", n, "asked"))
    if found is None or held is None:
        return False  # with its snapshots gone no command could put anything back, and no run would ever start
    changed = set(shadow.changed_paths(found, held))
    turned = changed - set(shadow.changed_paths(turn, held)) if turn is not None else changed
    turned = turned or changed
    code = {path for path in turned if Path(path).name not in LOCK_FILES}
    now = shadow.snapshot()
    not_found, not_held = ((code or turned) & set(shadow.changed_paths(of, now)) for of in (found, held))
    return bool(not_held) and not (code & not_found & not_held)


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
