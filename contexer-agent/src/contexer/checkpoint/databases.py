"""A SQLite database and its log as one thing: read at one moment, replaced or removed together.

The newest rows of a database are in the ``-wal`` beside it, and a ``-journal`` takes half a transaction out of it
again. Either file with another state of the database is a damaged database, so ``shadow.py`` reads and writes
them here and not through git, which takes each file at a moment of its own.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import time
from collections.abc import Collection
from pathlib import Path

from contexer.checkpoint.sqlitefile import JOURNAL, STARTS_WITH

LOGS = ("-wal", "-journal")
_ALL = ("", *LOGS, "-shm")  # the last holds no rows: SQLite makes it anew
# What each begins with (https://www.sqlite.org/fileformat2.html, walformat.html). SQLite writes zeros over a journal that is played out.
_LOG_STARTS: dict[str, tuple[bytes, ...]] = {"-wal": (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83"), "-journal": (JOURNAL, bytes(len(JOURNAL)))}
_LOG_STARTS["-shm"] = tuple((3007000).to_bytes(4, order) for order in ("little", "big"))  # as the computer has its numbers
_PART = 1 << 20
# How long a snapshot waits for a moment in which the app does not write.
_PATIENCE = 5.0
# A virus scanner or an indexer has a file open for a moment. An app has its database open for longer.
_RETRIES = (0.0, 0.01, 0.05, 0.1, 0.2)


def is_plain(path: Path) -> bool:
    """A file of its own: no folder and no link."""
    return path.is_file() and not path.is_symlink()


def is_sqlite(path: Path) -> bool:
    """Whether the file begins as every SQLite database does, whatever it is called."""
    try:
        with path.open("rb") as read:
            return read.read(len(STARTS_WITH)) == STARTS_WITH
    except OSError:
        return False


def is_log(path: Path, end: str) -> bool:
    """Whether the file is what SQLite keeps beside a database under a name with ``end``. One without a byte is."""
    for wait in _RETRIES:  # Windows refuses for a moment a log that SQLite is deleting (#431)
        time.sleep(wait)
        try:
            with path.open("rb", buffering=0) as read:  # no more than is asked for: SQLite locks bytes further on in a `-shm`
                start = read.read(8)
        except PermissionError:
            continue
        except OSError:
            return False
        return not start or start.startswith(_LOG_STARTS[end])
    return False


def copy(source: Path, to: Path) -> str | None:
    """Copy ``source`` and return the digest of what was read; None when it is not there."""
    digest = hashlib.sha256()
    try:
        with source.open("rb") as read, to.open("wb") as written:
            while part := read.read(_PART):
                digest.update(part)
                written.write(part)
    except FileNotFoundError:
        return None
    return digest.hexdigest()


def _starts_as(path: Path, digest: str, size: int) -> bool:
    """Whether the first ``size`` bytes of ``path`` are the ones ``digest`` was made of."""
    found = hashlib.sha256()
    try:
        with path.open("rb") as read:
            while size and (part := read.read(min(_PART, size))):
                found.update(part)
                size -= len(part)
    except FileNotFoundError:
        return False
    return size == 0 and found.hexdigest() == digest


def read(path: Path, to: Path, known: Collection[str] = LOGS) -> dict[str, Path] | None:
    """Copy the database ``path`` with its logs, as they are at one moment, into the folder ``to``.

    Returns the copies by what stands behind the name (``""``, ``"-wal"``); a log without a byte is not one of
    them, and what is not in ``known`` is one only when it begins as one. None when there is no database. ``TimeoutError`` when the app writes to it without a pause, and
    ``PermissionError`` when a file stays closed to us. Windows says that for a moment of a log SQLite is deleting (#431).

    SQLite is not asked for a lock, which the app would run into. A file that was the same before and after its
    log was read did not change while it was, and a log that still starts with what was read was not begun anew
    meanwhile. What the app adds to a log during the reading is no fault: SQLite stops at the last whole transaction.
    It is looked at twice at least: a machine that stalled may have spent all of the time on the first look.
    """
    until = time.monotonic() + _PATIENCE
    pause = 0.0
    looks = 0
    while True:
        looks += 1
        refused: PermissionError | None = None
        try:
            copies = {end: to / f"database{end}" for end in ("", *LOGS)}
            digests = {"": copy(path, copies[""])}
            digests |= {log: copy(there, copies[log]) if is_plain(there := beside(path, log)) and (log in known or is_log(there, log)) else None for log in LOGS}
            if digests[""] is None:
                return None
            held = {end: digest for end, digest in digests.items() if digest and (not end or copies[end].stat().st_size)}
            whole = path.stat().st_size == copies[""].stat().st_size if path.is_file() else False
            if whole and all(_starts_as(beside(path, end), digest, copies[end].stat().st_size) for end, digest in held.items()):
                return {end: copies[end] for end in held}
        except PermissionError as exc:
            refused = exc
        if looks > 1 and time.monotonic() >= until:
            raise refused or TimeoutError(f"a program writes to {path.name} without a pause")
        time.sleep(pause)
        pause = min(0.05, pause + 0.003)


def beside(path: Path, end: str) -> Path:
    return path.with_name(path.name + end)


def in_use(path: Path) -> bool:
    """Whether a program has the database open where that keeps a file from being replaced (Windows)."""
    for end in _ALL:
        there = beside(path, end)
        if is_plain(there):
            try:
                _rename(there, there)  # changes nothing; Windows refuses it for a file somebody has open
            except FileNotFoundError:
                continue
            except OSError:
                return True
    return False


def put(path: Path, new: dict[str, Path], known: Collection[str] = _ALL) -> bool:
    """Make the database ``path`` and its logs those in ``new`` (none: remove them). A file beside it that is not in
    ``known``, and does not begin as a log, is no log and stays.

    False, and nothing is changed, when a program has it open where that keeps it from being replaced. Elsewhere
    the program goes on with the files it has open, which have no name any more: SQLite sees that the file under
    the name is another one, and does not write its rows into it.
    """
    mark = f".contexer-{secrets.token_hex(4)}"
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
    ready = [(path.with_name(f"{mark}-new-{path.name}{end}"), beside(path, end)) for end in new]
    aside: list[tuple[Path, Path]] = []
    try:
        for (copied, _), source in zip(ready, new.values(), strict=True):
            shutil.copy(source, copied)  # before anything is moved: a full disk must not leave a project without its database
        try:
            for end in _ALL:
                there = beside(path, end)
                if is_plain(there) and (end in known or is_log(there, end)):
                    away = path.with_name(f"{mark}-old-{there.name}")
                    _rename(there, away)
                    aside.append((away, there))
        except OSError:
            _back(aside)
            return False
        except BaseException:
            _back(aside)
            raise
        placed: list[Path] = []
        try:
            for copied, there in reversed(ready):  # the log first: who opens the database then finds it
                _rename(copied, there)
                placed.append(there)
        except BaseException:
            for there in placed:
                _remove(there)
            _back(aside)
            raise
    finally:
        for copied, _ in ready:
            _remove(copied)
    for away, _ in aside:  # only now: until the new ones stand there, these are the project's database
        _remove(away)
    if not new:
        _remove_empty(path.parent)
    return True


def _back(aside: list[tuple[Path, Path]]) -> None:
    for away, there in reversed(aside):
        try:
            _rename(away, there)
        except OSError as exc:
            raise OSError(f"{there.name} is now called {away.name}, and could not be given its name back: {exc}") from exc


def _remove_empty(folder: Path) -> None:
    """Remove the folders that a removed database leaves empty, as git does; never a link to a folder."""
    while folder.resolve() == folder:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _rename(a: Path, b: Path) -> None:
    for wait in _RETRIES:
        time.sleep(wait)
        try:
            os.rename(a, b)
        except PermissionError:
            continue
        return
    os.rename(a, b)


def _remove(path: Path) -> None:
    for wait in _RETRIES:
        time.sleep(wait)
        try:
            path.unlink(missing_ok=True)
        except PermissionError:
            continue
        return
    path.unlink(missing_ok=True)
