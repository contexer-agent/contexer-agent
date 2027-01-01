"""What was saved in the project while it held the code as it was found (#418).

That code is there for some seconds to minutes (``found_code.py``), and after a kill until somebody puts the attempt's files
back. Who works in the project then saves into files that are about to go. So first each file is compared with both: one that is
neither as it was found nor as the attempt has it was written since. It is kept in a snapshot, ``<run>/during-asked-1`` for the
first such time of a run, ``-2`` for the next, so that none writes over another. Then

* a file that neither has, and that is in the way of none, is somebody's from then on (``ShadowRepo.made_meanwhile``): in no later
  snapshot of the run, so in no diff and no hand-over, and no restore removes it or writes over it;
* any other is as in the attempt again, one that was deleted too, and is named with the command that brings it back.

Whether a person or the app wrote a file cannot be told, so the line says so. What no snapshot holds is not in question, and no
restore touches it: logs, build folders, what git ignores, files that hold secrets.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

from contexer.checkpoint import MEANWHILE, ShadowRepo
from contexer.checkpoint.ignored import among, fold
from contexer.checkpoint.outside import named
from contexer.contract.store import CONTEXER_DIR
from contexer.controller.shared import LOCK_FILES
from contexer.evidence.rundir import RUNS_DIR, write_whole
from contexer.graph.context import ASKING_FILE


def asking_mark(run_dir: Path) -> dict[str, Any]:
    """What ``ASKING_FILE`` says; empty when it is not there or cannot be read."""
    try:
        held = json.loads((run_dir / ASKING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def files_are_back(run_dir: Path, left: Sequence[str]) -> None:
    """Take that file away, or let it name what is ``left``: then what is written from now on is no longer saved in that time."""
    if not left:
        (run_dir / ASKING_FILE).unlink(missing_ok=True)
    elif mark := asking_mark(run_dir):
        write_whole(run_dir / ASKING_FILE, json.dumps({**mark, "left": [*left]}))


def keep_saved(shadow: ShadowRepo, run: str, now: str = "") -> int:
    """Before the files of an attempt go back: keep what was saved since the code as it was found was put in. The number of the
    snapshot that has it; 0 when nothing was, or when those files are back already.

    ``now`` is a snapshot of the files as they are, for who has one. A run that was killed in the middle of this does it again.
    """
    mark = asking_mark(shadow.work_tree / CONTEXER_DIR / RUNS_DIR / run)
    found, held = shadow.resolve(f"{run}/0"), shadow.resolve(f"{run}/asked")
    if found is None or held is None or mark.get("left"):
        return 0
    now = now or shadow.snapshot()
    saved = shadow.unlike(now, found, held)
    if mark.get("install", True) and not any(Path(path).name == "package.json" for path in saved):
        saved = {path for path in saved if Path(path).name not in LOCK_FILES}  # the install made for the question writes it
    if not saved:
        return 0
    newest = shadow.times_kept(run)
    last = shadow.resolve(f"{run}/{MEANWHILE}-{newest}")
    if last is not None and not saved & shadow.unlike(now, last):
        return newest
    shadow.keep_meanwhile(run, now, saved, _beside(saved & shadow.paths(now), shadow.paths(found) | shadow.paths(held)))
    return newest + 1


def _beside(paths: Collection[str], known: Collection[str]) -> set[str]:
    """Those of ``paths`` that are in the way of no file of ``known``: not at its path, nor a folder where it has a file."""
    files = {fold(path) for path in known}
    folders = {path[:at] for path in files for at, char in enumerate(path) if char == "/"}
    inside = among([f"{path}/" for path in files], paths)
    return {path for path in paths if path not in inside and fold(path) not in files | folders}


def what_became(shadow: ShadowRepo, run: str, number: int, put: str, as_in: str) -> str:
    """What the restore of the snapshot ``put`` made of what was saved at the time ``number`` of ``run``, and which files made in any
    such time are there, in a line; '' when there is nothing to say. ``as_in`` says which snapshot that is: "in attempt 2".
    """
    found, then = shadow.resolve(f"{run}/0"), shadow.resolve(f"{run}/{MEANWHILE}-{number}")
    kept, gone = shadow.made_there(), list[str]()
    if found is not None and then is not None:
        now, made = shadow.snapshot(), {fold(path) for path in shadow.made_meanwhile}
        stays = made | {fold(path) for path in shadow.unlike(now, put)}  # a program has it open
        gone = sorted(path for path in shadow.unlike(then, found) & shadow.unlike(then, now) if fold(path) not in stays)
    if not kept and not gone:
        return ""
    said = ["While the project held the code as it was found, somebody or the app saved files in it."]
    if kept:
        said.append(f"{named(kept)} {'is kept, and is' if len(kept) == 1 else 'are kept, and are'} no part of the run's change.")
    if gone:
        before = " (a lower number: what was saved the times before)" if number > 1 else ""
        said.append(
            f"{named(gone)} {'is' if len(gone) == 1 else 'are'} as {as_in} again: `contexer restore {run} --{MEANWHILE} {number}` "
            f"brings back what was saved{before}."
        )
    return " ".join(said)
