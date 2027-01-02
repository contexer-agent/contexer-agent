"""What a local database holds, told from the outside: a digest that reading the database does not change (#373).

In WAL mode a commit goes to the ``-wal`` beside the database and the main file stays as it was, for as long as a
program has it open. Whoever only reads the database can create that file, empty it, or copy it into the main file
on closing. So size and time say "changed" of a database that was read, and nothing of one that was written.

What a log is worth is for SQLite to say: a checksum, a commit that was cut short, the journal of a writer that was
killed. A database with a log beside it is therefore copied into a temporary folder, for this user alone and gone
afterwards, where SQLite opens and closes the copy, which leaves everything that counts in its main file. The
project's own files are only read. Where that cannot be done, size and time are what there is, and of a database
behind a link they are all that is looked at: it can lie outside the project.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import sqlite3
import stat
import struct
import tempfile
from pathlib import Path

# What SQLite's files begin with (https://www.sqlite.org/fileformat2.html).
STARTS_WITH = b"SQLite format 3\0"
_JOURNAL = bytes.fromhex("d9d505f920a163d7")
# The header's fields about the file and not the data: rollback or WAL mode, two change counters, SQLite's version.
_ABOUT_THE_FILE = ((18, 20), (24, 28), (92, 100))
# Between the size and time of a database and the digest of what it holds.
_HOLDS = " holds "
# How often a database that is written while it is copied is copied.
_TRIES = 3


def look(path: Path, left: list[int]) -> str:
    """The size and time of a database and, while there is that much ``left`` to read, a digest of what it holds.

    Raises OSError when it is not there.
    """
    held, found = "", _files(path)
    for _ in range(_TRIES):
        size = sum(size for size, _time in found.values())
        if size > left[0]:
            break
        with contextlib.suppress(OSError, sqlite3.Error, struct.error):  # kept to itself by a program, or not SQLite's
            held = _held(path, found, left[0])
        read, found = found, _files(path)
        if found == read:
            left[0] -= size if held else 0
            break
        held = ""  # written meanwhile: what was read may be half of a change
    seen = " ".join(f"{size}:{time}" for beside, (size, time) in found.items() if beside != "-journal")
    return f"{seen}{_HOLDS}{held}" if held else seen


def look_behind(path: Path) -> str:
    """``look`` for a database behind a link: sizes and times, of the link too. None of its bytes is read."""
    seen = ""
    with contextlib.suppress(OSError):  # it leads nowhere
        seen = " ".join(f"{size}:{time}" for size, time in _files(path).values())
    if not path.is_symlink():  # a folder on the way to it is the link
        return seen
    link = os.lstat(path)
    return f"{link.st_size}:{link.st_mtime_ns}" + (f">{seen}" if seen else "")


def written_at(path: Path) -> int:
    """When a database or a log beside it was last written to, in nanoseconds since 1970; 0 when it is not there."""
    try:
        return max(time for _size, time in _files(path).values())
    except OSError:
        return 0


def same(one: str | None, other: str | None) -> bool:
    """Whether two looks at one path found the same: by digest when both have one, else by size and time."""
    if one is None or other is None:
        return one is other
    (seen, _, held), (seen_then, _, held_then) = one.partition(_HOLDS), other.partition(_HOLDS)
    return held == held_then if held and held_then else seen == seen_then


def _files(path: Path) -> dict[str, tuple[int, int]]:
    """Size and time of the database, or of the file a link leads to, and of each log beside that with something in it."""
    found: dict[str, tuple[int, int]] = {}
    path = Path(os.path.realpath(path)) if path.is_symlink() else path
    for beside in ("", "-wal", "-journal"):
        try:
            there = os.lstat(f"{path}{beside}")  # not a folder's listing: on Windows it lags behind an open file
        except OSError:
            if not beside:
                raise
            continue
        if not beside or (stat.S_ISREG(there.st_mode) and there.st_size):
            found[beside] = (there.st_size, there.st_mtime_ns)
    return found


def _held(path: Path, files: dict[str, tuple[int, int]], most: int) -> str:
    if len(files) == 1:
        return _digest(path)
    with tempfile.TemporaryDirectory(prefix="contexer-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "copy.db"
        for beside in files:
            shutil.copyfile(f"{path}{beside}", f"{copy}{beside}")
        if "-journal" in files and not _is_of_this_file_alone(Path(f"{copy}-journal"), most):
            return ""  # size and time have to do
        connection = sqlite3.connect(copy)
        try:
            connection.execute("pragma schema_version").fetchone()  # a journal is played back at the first read
        finally:
            connection.close()  # and a -wal goes into the main file as the last program closes it
        return "" if "-wal" in _files(copy) else _digest(copy)


def _is_of_this_file_alone(journal: Path, most: int) -> bool:
    """Whether playing ``journal`` back touches one database of at most ``most`` bytes and no other file.

    The journal of a commit to several databases ends with the name of a file they share, which SQLite removes, and
    each journal says how large its database was, which SQLite makes it again.
    """
    with journal.open("rb") as raw:
        magic, pages, _sector, page = struct.unpack(">8s8x3I", raw.read(28))
        raw.seek(-len(_JOURNAL), os.SEEK_END)
        return raw.read() != _JOURNAL and (magic != _JOURNAL or pages * page <= most)


def _digest(path: Path) -> str:
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as main:
        start = bytearray(main.read(100))
        if start.startswith(STARTS_WITH) and len(start) == 100:
            for here, there in _ABOUT_THE_FILE:
                start[here:there] = bytes(there - here)
        digest.update(start)
        while part := main.read(1024 * 1024):
            digest.update(part)
    return digest.hexdigest()
