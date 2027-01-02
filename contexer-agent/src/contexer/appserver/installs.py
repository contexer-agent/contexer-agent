"""An install that did not finish, noted so that the next start makes it again (#360).

A package manager writes into ``node_modules`` from its first second, and a start installs only when that folder is
missing. So whatever ended an install half way (Ctrl+C, its time limit, a kill, a power cut, a registry that said no)
left a folder the next run took for a complete one. An install is noted before it starts, with the process that makes
it: another Contexer waits for that. When it ends badly the note stays without a process, as nothing runs any more and
the one that made it may live on for hours (``contexer mcp``). The note ends when the install worked, and when a
package manager wrote since that the packages are in place: this one, before a ``prepare`` script that never works, or
the person's own, perhaps because Contexer's hangs here.

The note is a small file in Contexer's per-user folder (``CONTEXER_HOME``) and never in the project, where it could
be committed. One that cannot be written changes nothing: the start then goes by the folder alone.

In a workspace the packages of an app are often all at its top, where the lockfile is (``top``; None for a project of
its own), and the app's folder has no ``node_modules`` (#336).
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from contexer.appserver.detect import LOCKFILES
from contexer.checkpoint.kept import create
from contexer.checkpoint.lock import still_running, this_process
from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import project_key

INSTALLS_DIR = "installs"
# What npm, pnpm and Yarn (1, and later) write into `node_modules` once the packages are in place. Bun writes nothing:
# after an install by hand there, Contexer makes one more.
_FINISHED = (".package-lock.json", ".modules.yaml", ".yarn-integrity", ".yarn-state.yml")
# What Yarn 2 and later writes beside its lockfile once it has installed. It is not committed.
_YARN_STATE = ".yarn/install-state.gz"
# A project of Yarn without `node_modules` (Plug'n'Play), installed on this computer. `.pnp.cjs` alone can come with a clone.
_PNP = ("yarn.lock", ".pnp.cjs", _YARN_STATE)
# Seconds after which a noted install does not run any more, whatever the note says: more than its limit (devserver.py).
_LONGEST = 1000
# Seconds in which a note with nothing in it is one that is being written.
_BEING_WRITTEN = 5
# How often a note is tried again that another program holds at this moment, a tenth of a second apart.
_TRIES = 5
# How many lockfiles are kept of a workspace, each as it was before Contexer put the one from before the install back.
_KEPT = 5


def made(project: Path, install: Callable[[], subprocess.CompletedProcess[bytes]], top: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    """Run ``install`` with a note that it runs. One that does not work, or is cut off, leaves a note that it did not finish."""
    before = _read(project) if unfinished(project, top) else None
    whole = _packages(project, top) if before is None else {}
    cut_off: dict[str, Any] = {"at": time.time_ns()}
    after: dict[str, Any] | None = cut_off
    try:
        _write(project, {**this_process(), **cut_off})
        ended = install()
        # Over a whole folder, one that is refused at once (`npm ci` and an old lockfile) changes nothing. One that stops at
        # a file another program holds has emptied the rest by then.
        if ended.returncode == 0 and not has_packages(project):
            _write_at(_worked(project), {"at": time.time_ns()})
        if ended.returncode == 0 or (whole and whole == _packages(project, top)):
            after = None
        return ended
    except OSError:  # the package manager could not be started: nothing was written
        after = {"at": before["at"]} if before is not None else None
        raise
    finally:  # its limit and Ctrl+C too: nobody may wait for an install that is over
        _write(project, after)


def has_packages(project: Path) -> bool:
    """Whether ``node_modules`` holds anything: `npm ci` empties it before it asks the registry, and may fail there."""
    try:
        return any((project / "node_modules").iterdir())
    except OSError:
        return False


def installed(project: Path, top: Path | None = None) -> bool:
    """Whether the packages of ``project`` are there: in its own ``node_modules``, or all it asks for at the ``top``.

    At the top there may be the tools of the repository alone, or a package manager that keeps each app's packages in the
    app's folder: then a start would find nothing, so each name in the app's ``package.json`` is looked for. A name says
    nothing of its version, so what is not in the app's folder must also be no older than what asks for it.
    """
    if has_packages(project):
        return True
    there = all(((top or project) / name).exists() for name in _PNP) or (
        top is not None and has_packages(top) and all((top / "node_modules" / name).exists() for name in _asked_for(project))
    )
    return there and not _older_than_asked(project, top or project)


def _older_than_asked(project: Path, top: Path) -> bool:
    """Whether the lockfile at the ``top`` or the app's ``package.json`` changed after the last install, by hand or by Contexer.

    A package manager with nothing to do may leave its own file as it is, and Bun has none: so an install of Contexer that
    worked is noted, and with neither it is the folder that says when.
    """
    installs = _times([*_written_last(top), _worked(project)]) or _times([top / "node_modules"])
    asked = _times([project / "package.json", *(top / name for name in LOCKFILES)])
    return bool(installs and asked) and max(asked) > max(installs)


def _times(paths: list[Path]) -> list[int]:
    found: list[int] = []
    for path in paths:
        try:
            found.append(path.stat().st_mtime_ns)
        except OSError:
            continue
    return found


def _asked_for(project: Path) -> list[str]:
    try:
        package = json.loads((project / "package.json").read_text(encoding="utf-8"))
        return [*(package.get("dependencies") or {}), *(package.get("devDependencies") or {})]
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):  # said where the start is planned
        return []


def _packages(project: Path, top: Path | None) -> dict[str, int]:
    """Each package in ``node_modules``, and the file written last, by when it changed. Not what else a tool keeps there."""
    found: dict[str, int] = {}
    for at in _folders(project, top):
        folder = at / "node_modules"
        for path in [*folder.glob("[!.@]*"), *folder.glob("@*/*"), *_written_last(at)]:
            try:
                found[str(path)] = path.stat().st_mtime_ns
            except OSError:
                continue
    return found


def _folders(project: Path, top: Path | None) -> list[Path]:
    return [project] if top is None else [project, top]


def _written_last(folder: Path) -> list[Path]:
    return [*(folder / "node_modules" / name for name in _FINISHED), folder / _YARN_STATE]


def unfinished(project: Path, top: Path | None = None) -> bool:
    """Whether the last install Contexer made here did not finish, and no package manager has put the packages in place since."""
    note = _read(project)
    if note is None or _runs_elsewhere(note):
        return False
    for path in [path for folder in _folders(project, top) for path in _written_last(folder)]:
        try:
            if path.stat().st_mtime_ns > note["at"]:
                _write(project, None)
                return False
        except OSError:
            continue
    return True


def being_made(project: Path, top: Path | None = None) -> bool:
    """Whether another Contexer (``contexer verify`` beside a run) is installing here now, or for another app of the workspace."""
    note, above = _read(project), _read_at(_note_of_the_top(top)) if top is not None else None
    return (note is not None and _runs_elsewhere(note)) or (above is not None and _runs_elsewhere(above, 2 * _LONGEST))


@contextmanager
def at_the_top(top: Path | None, wait: Callable[[], None]) -> Iterator[None]:
    """Note that an install for an app of the workspace at ``top`` runs, until its lockfile is put back: what another Contexer
    found there meanwhile would be no person's. It can take two installs. ``wait`` is called while another one has the note."""
    if top is None:
        yield
        return
    path = _note_of_the_top(top)
    while (mine := _take(path)) is None:
        wait()
        time.sleep(0.05)
    try:
        yield
    finally:
        _give_back(path, mine)


def _take(path: Path) -> dict[str, Any] | None:
    """Make the note, and that is the test: two that look first do not see each other. None while another Contexer has it.
    Where no note can be made, the install goes on without one."""
    mine = {**this_process(), "at": time.time_ns(), "of": secrets.token_hex(8)}
    for _ in range(_TRIES):
        try:
            home_dir()
            path.parent.mkdir(exist_ok=True)
            create(path, json.dumps(mine).encode())
            break
        except FileExistsError:
            note = _read_at(path)
            if note is None:
                continue
            fresh = "pid" not in note and 0 <= time.time_ns() - note["at"] < _BEING_WRITTEN * 10**9
            if fresh or _runs_elsewhere(note, 2 * _LONGEST):
                return None
            if _read_at(path) == note:  # left by a process that is gone, and still the one that was judged
                with suppress(OSError):
                    path.unlink()
        except OSError:  # Windows: one that is just being deleted
            time.sleep(0.1)
    return mine


def _give_back(path: Path, mine: dict[str, Any]) -> None:
    for _ in range(_TRIES):
        if _read_at(path) != mine:
            return
        try:
            path.unlink()
        except OSError:  # Windows: another Contexer reads it at this moment
            time.sleep(0.1)


def put_back(lockfile: Path, data: bytes, written: int) -> Path | None:
    """Give ``lockfile`` the bytes and the time it had. The copy of what was there, which may be a person's; None for no file.

    It is changed in one step, so it is whole at any moment. Raises OSError, and it is then as it was found.
    """
    path = lockfile.resolve()  # a link stays one
    kept = _keep(lockfile.parent, path) if path.exists() else None
    temporary = path.with_name(f".{path.name}.{os.getpid()}.contexer")
    try:
        create(temporary, data)
        if kept is not None:
            shutil.copymode(path, temporary)
        os.utime(temporary, ns=(written, written))  # else it would look newer than the packages
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return kept


def _keep(top: Path, path: Path) -> Path:
    home_dir()
    folder = _note(top).with_suffix(".kept")
    folder.parent.mkdir(exist_ok=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    data = path.read_bytes()
    for there in folder.glob(f"*-{path.name}"):  # the same change at each attempt must not push out what a person wrote
        with suppress(OSError):
            if there.read_bytes() == data:
                return there
    kept = folder / f"{time.time_ns()}-{path.name}"
    create(kept, data)  # for its owner only: a registry's address in it can hold a password
    for old in sorted(folder.iterdir())[:-_KEPT]:
        with suppress(OSError):  # a person has it open
            old.unlink()
    return kept


def linked_to(project: Path, top: Path | None = None) -> Path | None:
    """The folder ``node_modules`` is a link to: a symlink, or a junction on Windows. None when it is a folder of its own."""
    folders = [at.resolve() / "node_modules" for at in _folders(project, top)]
    return next((folder.resolve() for folder in folders if folder.is_dir() and folder.resolve() != folder), None)


def _runs_elsewhere(note: dict[str, Any], longest: int = _LONGEST) -> bool:
    young = time.time_ns() - note["at"] < longest * 10**9
    return note.get("pid") not in (None, os.getpid()) and young and still_running(note)


def _note(project: Path) -> Path:
    return contexer_home() / INSTALLS_DIR / project_key(project)


def _note_of_the_top(top: Path) -> Path:
    return _note(top).with_suffix(".top")  # the top can be an app with a note of its own


def _worked(project: Path) -> Path:
    """Written when an install of Contexer worked and left the packages outside the app's folder."""
    return _note(project).with_suffix(".done")


def _read(project: Path) -> dict[str, Any] | None:
    return _read_at(_note(project))


def _read_at(path: Path) -> dict[str, Any] | None:
    """The note, or None when there is none. One with nothing readable in it is as old as the file: the power went as it was written."""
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
    _write_at(_note(project), note)


def _write_at(path: Path, note: dict[str, Any] | None) -> None:
    try:
        if note is None:
            path.unlink(missing_ok=True)
            return
        home_dir()
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(note), encoding="utf-8")
    except OSError:
        pass
