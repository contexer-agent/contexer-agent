"""An install that did not finish, noted so that the next start makes it again (#360).

A package manager writes into ``node_modules`` from its first second, and a start installs only when that folder is
missing. So whatever ended an install half way (Ctrl+C, its time limit, a kill, a power cut, a registry that said no)
left a folder the next run took for a complete one. An install is noted before it starts, with the process that makes
it. The note ends when the install worked, and when a package manager wrote since that the packages are in place: this
one, before a ``prepare`` script that never works, or the person's own, perhaps because Contexer's hangs here.

The note is a small file in Contexer's per-user folder (``CONTEXER_HOME``) and never in the project, where it could
be committed. One that cannot be written changes nothing: the start then goes by the folder alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from contexer.checkpoint.lock import still_running, this_process
from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import project_key

INSTALLS_DIR = "installs"
# What npm, pnpm and Yarn (1, and later) write into `node_modules` once the packages are in place. Bun writes nothing:
# after an install by hand there, Contexer makes one more.
_FINISHED = (".package-lock.json", ".modules.yaml", ".yarn-integrity", ".yarn-state.yml")


def made(project: Path, install: Callable[[], subprocess.CompletedProcess[bytes]]) -> subprocess.CompletedProcess[bytes]:
    """Run ``install`` with a note that it runs. Whatever cuts it off leaves the note as it is."""
    before = _read(project) if unfinished(project) else None
    whole = before is None and has_packages(project)
    _write(project, {**this_process(), "at": time.time_ns()})
    try:
        ended = install()
    except OSError:  # the package manager could not be started: nothing was written
        _write(project, before)
        raise
    if ended.returncode == 0 or whole:  # over a whole folder: one that is refused (`npm ci` and an old lockfile) changed nothing
        _write(project, None)
    return ended


def has_packages(project: Path) -> bool:
    """Whether ``node_modules`` holds anything: `npm ci` empties it before it asks the registry, and may fail there."""
    try:
        return any((project / "node_modules").iterdir())
    except OSError:
        return False


def unfinished(project: Path) -> bool:
    """Whether the last install Contexer made here did not finish, and no package manager has put the packages in place since."""
    note = _read(project)
    if note is None or _runs_elsewhere(note):
        return False
    for name in _FINISHED:
        try:
            if (project / "node_modules" / name).stat().st_mtime_ns > note["at"]:
                _write(project, None)
                return False
        except OSError:
            continue
    return True


def being_made(project: Path) -> bool:
    """Whether another Contexer (``contexer verify`` beside a run) is installing here now."""
    note = _read(project)
    return note is not None and _runs_elsewhere(note)


def linked_to(project: Path) -> Path | None:
    """The folder ``node_modules`` is a link to: a symlink, or a junction on Windows. None when it is a folder of its own."""
    folder = project.resolve() / "node_modules"
    return folder.resolve() if folder.is_dir() and folder.resolve() != folder else None


def _runs_elsewhere(note: dict[str, Any]) -> bool:
    return note.get("pid") not in (None, os.getpid()) and still_running(note)


def _note(project: Path) -> Path:
    return contexer_home() / INSTALLS_DIR / project_key(project)


def _read(project: Path) -> dict[str, Any] | None:
    """The note, or None when there is none. One with nothing readable in it is as old as the file: the power went as it was written."""
    path = _note(project)
    try:
        written, text = path.stat().st_mtime_ns, path.read_bytes()
    except OSError:
        return None
    try:
        note = json.loads(text)
    except ValueError:
        note = None
    return note if isinstance(note, dict) and isinstance(note.get("at"), int) else {"at": written}


def _write(project: Path, note: dict[str, Any] | None) -> None:
    try:
        if note is None:
            _note(project).unlink(missing_ok=True)
            return
        home_dir()
        _note(project).parent.mkdir(exist_ok=True)
        _note(project).write_text(json.dumps(note), encoding="utf-8")
    except OSError:
        pass
