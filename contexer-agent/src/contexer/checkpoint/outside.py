"""What the app can load that no snapshot holds: a fingerprint of it, taken around each coding turn (#227).

Snapshots leave out installed packages, env files and local databases (``shadow.py: DEFAULT_EXCLUDES``, and
what the repository ignores), so a change there is in no diff, no review and no commit. A feature patched into
``node_modules/<dep>``, a flag set in ``.env`` or ``prisma db push`` can make the checks pass on files the pull
request leaves out. The fingerprint is cheap: the path, size and modification time of each file, never its
content, and a package folder is one entry, a digest of its files' entries.

A local database is compared by what it holds, as a digest (#373). While a program has a SQLite database in WAL
mode open, a commit goes to the ``-wal`` beside it and the main file stays as it was; and whoever only reads
the database can create that file, empty it, or copy it into the main file on closing. So size and time say
"changed" of a database that was read, and nothing of one that was written. ``_database`` reads the two files
as SQLite does: the main file, with the newest committed copy of each page in the ``-wal`` over it.

A run also keeps what its databases were as each coding turn began and ended (``DATABASES_FILE``), so that
``contexer restore`` can say which of them the turns changed since a snapshot. Contexer's own checks write to a
database too, through the app: that happens between two turns and is not the coding agent's.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import struct
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import BinaryIO, NamedTuple

from contexer.checkpoint.shadow import DATABASES
from contexer.secretfiles import EXAMPLE_ENDINGS

# Folders that hold no file the app loads at run time, or that a snapshot holds: not walked.
_NOT_WALKED = frozenset(
    {".git", ".contexer", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache", ".vercel"}
    | {"dist", "build", "coverage", ".playwright-mcp", "playwright-report", "test-results"}
)
# What one fingerprint may stat; a project with more is fingerprinted up to here.
_MAX_FILES = 300_000
# Paths a sentence names; the rest are counted.
_MAX_NAMED = 6
# A database up to this size, with its -wal, is read whole. A larger one is compared by size and time.
_MAX_READ = 256 * 1024 * 1024
# What SQLite's files begin with (https://www.sqlite.org/fileformat2.html).
_SQLITE = b"SQLite format 3\0"
_WAL = (0x377F0682, 0x377F0683)
# The header's fields about the file and not the data: rollback or WAL mode, two change counters, SQLite's version.
_ABOUT_THE_FILE = ((18, 20), (24, 28), (92, 100))
# In a run's folder: one JSON object a line, the local databases as a coding turn began (`began`, its number) or ended.
DATABASES_FILE = "databases.jsonl"
_MAX_RECORD = 5_000_000


def loadable(name: str) -> bool:
    """An env file (``.env``, ``.env.production``, ``.dev.vars``) or a local database, by its name."""
    low = name.lower()
    if low.endswith(EXAMPLE_ENDINGS):
        return False
    return low.startswith((".env", ".dev.vars")) or low.endswith(DATABASES)


def fingerprint(project: str | Path) -> dict[str, str]:
    """Path in the project -> ``size:mtime`` of each env file, a digest of what each database holds, and
    ``node_modules/<package>`` -> a digest of its files' paths, sizes and times. Folders whose name starts with a
    dot inside ``node_modules`` (``.bin``, ``.vite``, ``.cache``, ``.pnpm``) are a tool's, not a package, and are
    left out."""
    return _look(Path(project), packages=True)


def databases(project: str | Path) -> dict[str, str]:
    """The local databases of :func:`fingerprint` alone, without a look at the installed packages."""
    return _only_databases(_look(Path(project), packages=False))


def _only_databases(found: dict[str, str]) -> dict[str, str]:
    return {path: held for path, held in found.items() if "node_modules/" not in path and path.lower().endswith(DATABASES)}


def _look(root: Path, *, packages: bool) -> dict[str, str]:
    found: dict[str, str] = {}
    budget = [_MAX_FILES]
    for folder, rel in _folders(root, ""):
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name == "node_modules" and _is_dir(entry):
                for name, package in _packages(Path(entry.path), f"{rel}node_modules/") if packages else ():
                    found[name] = _digest(package, budget)
            elif loadable(entry.name) and _is_file(entry):
                database = entry.name.lower().endswith(DATABASES)
                try:
                    found[f"{rel}{entry.name}"] = _database(Path(entry.path)) if database else _by_time(Path(entry.path))
                except OSError:
                    continue
    return found


def changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The paths that appeared, went, or changed between two fingerprints, sorted."""
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def keep_databases(run: Path, found: dict[str, str], *, began: int | None = None) -> None:
    """Write down in the run's folder what the local databases are: as coding turn ``began`` begins, or as one ended.

    ``found`` is a fingerprint; only its databases are kept, as paths and digests. A record that cannot be
    written costs a sentence after a restore, never the run.
    """
    record = {"at": time.time(), **({} if began is None else {"began": began}), "databases": _only_databases(found)}
    with contextlib.suppress(OSError), (run / DATABASES_FILE).open("a", encoding="utf-8") as kept:
        kept.write(json.dumps(record) + "\n")


def changed_since(project: Path, runs: Path, run: str, attempt: int | None, taken: float) -> list[str]:
    """The local databases that coding turns changed since a snapshot of ``run`` and that are not as they were then.

    The snapshot is the one after ``attempt`` (0: before the first turn), or else the one ``taken`` at that time.
    A turn's end is the next thing any run wrote down, so a turn that was killed is compared with what the next
    one found, and the last one with what is there now.
    """
    try:
        kept = sorted((record for folder in runs.iterdir() for record in _records(folder)), key=lambda record: record.at)
    except OSError:
        return []
    if not kept:
        return []
    now = databases(project)
    first: dict[str, str | None] = {}  # each database a turn changed, as the first of those turns found it
    for record, following in zip(kept, [*kept[1:], None], strict=True):
        if record.began is None:
            continue
        before_it = record.began <= attempt if attempt is not None and record.run == run else record.at < taken
        if not before_it:
            for path in changed(record.databases, following.databases if following is not None else now):
                first.setdefault(path, record.databases.get(path))
    return sorted(path for path, was in first.items() if was != now.get(path))


class _Kept(NamedTuple):
    run: str
    at: float
    began: int | None
    databases: dict[str, str]


def _records(folder: Path) -> Iterator[_Kept]:
    """One run's lines of ``DATABASES_FILE``. A coding agent's shell can write there, so each is held to its shape."""
    path = folder / DATABASES_FILE
    try:
        if _size(path) > _MAX_RECORD:
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        try:
            said = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(said, dict):
            continue
        at, began, found = said.get("at"), said.get("began"), said.get("databases")
        if not isinstance(at, int | float) or not isinstance(began, int | None) or not isinstance(found, dict):
            continue
        if all(isinstance(held, str) for held in found.values()):
            yield _Kept(folder.name, at, began, {path: held for path, held in found.items() if _is_a_path_here(path)})


def _is_a_path_here(path: str) -> bool:
    return path.isprintable() and path.lower().endswith(DATABASES) and ".." not in path.split("/")


def outside_line(paths: Sequence[str]) -> str:
    """The sentence a run's verdict, report and pull request carry when ``paths`` changed; '' when none did."""
    if not paths:
        return ""
    return (
        f"The checks may rest on files this change leaves out: {some(paths)} changed during the coding agent's turns, and "
        "no snapshot, diff or commit holds them. A clean checkout with a fresh install may not pass."
    )


def some(paths: Sequence[str]) -> str:
    """``paths`` in a sentence: the first of them, and how many more there are."""
    return ", ".join(paths[:_MAX_NAMED]) + (f" and {len(paths) - _MAX_NAMED} more" if len(paths) > _MAX_NAMED else "")


# -- a database, as SQLite reads it ----------------------------------------------------------------------------


def _database(path: Path) -> str:
    """A digest of what a program that opens this database now would find in it.

    A ``-shm`` is an index of the ``-wal``, and reading writes to it. A ``-journal`` holds the pages as they were
    before a write that is not committed; a commit is in the main file. Neither says anything of its own.
    """
    wal = Path(f"{path}-wal")
    logged = _size(wal)
    if _size(path) + logged > _MAX_READ:
        return _by_time(path) + (f" {_by_time(wal)}" if logged else "")
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as main, wal.open("rb") if logged else contextlib.nullcontext() as log:
        size, pages, newest = _committed(log) if log is not None else (0, 0, {})
        for number in range(1, pages + 1):
            source, start = (log, newest[number]) if log is not None and number in newest else (main, (number - 1) * size)
            source.seek(start)
            page = source.read(size)
            digest.update(page if number > 1 else _data_alone(page))
        if not pages:
            digest.update(_data_alone(main.read(1024 * 1024)))
            while part := main.read(1024 * 1024):
                digest.update(part)
    return digest.hexdigest()


def _committed(log: BinaryIO) -> tuple[int, int, dict[int, int]]:
    """What a ``-wal`` says: the size of a page, how many pages the database has, and where in the file the newest
    committed copy of each page is. No pages: it holds no commit, and the main file is all there is.

    A frame counts while it carries the salts of the header (after a checkpoint the file is written again from
    its top, under new salts, over frames of before) and once a frame that ends a transaction follows it.
    """
    header = log.read(32)
    if len(header) < 32:
        return 0, 0, {}
    magic, _version, size, _checkpoint, *salts = struct.unpack(">6I", header[:24])
    if magic not in _WAL or not 512 <= size <= 65536 or size & (size - 1):
        return 0, 0, {}
    pages, newest, begun = 0, {}, {}
    start = 32
    while len(frame := log.read(24)) == 24:
        number, pages_after, *of = struct.unpack(">4I", frame[:16])
        if of != salts:
            break
        begun[number] = start + 24
        if pages_after:  # the last frame of a transaction
            newest.update(begun)
            pages, begun = pages_after, {}
        start += 24 + size
        log.seek(start)
    return (size, pages, newest) if pages * size <= _MAX_READ else (0, 0, {})


def _data_alone(start: bytes) -> bytes:
    """The first page without the header's fields about the file: they change when a program turns WAL mode on."""
    if not start.startswith(_SQLITE) or len(start) < 100:
        return start
    page = bytearray(start)
    for here, there in _ABOUT_THE_FILE:
        page[here:there] = bytes(there - here)
    return bytes(page)


def _size(path: Path) -> int:
    """How large a file is; 0 when it is not there or is not a file (a pipe would hold whoever opens it)."""
    try:
        found = os.lstat(path)
    except OSError:
        return 0
    return found.st_size if stat.S_ISREG(found.st_mode) else 0


def _by_time(path: Path) -> str:
    """Asked of the file itself: on Windows a folder's listing can lag behind a file that a program has open."""
    found = os.lstat(path)
    return f"{found.st_size}:{found.st_mtime_ns}"


def _folders(root: Path, rel: str) -> Iterator[tuple[Path, str]]:
    """``root`` and every folder under it that is walked, as (folder, its path in the project with a slash)."""
    yield root, rel
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        if entry.name in _NOT_WALKED or entry.name == "node_modules" or not _is_dir(entry):
            continue
        yield from _folders(Path(entry.path), f"{rel}{entry.name}/")


def _packages(modules: Path, rel: str) -> Iterator[tuple[str, Path]]:
    """The package folders of one ``node_modules``: ``left-pad``, and ``@scope/name`` one level down."""
    try:
        entries = sorted(os.scandir(modules), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir():  # a pnpm package is a link to a folder: followed once
            continue
        if entry.name.startswith("@"):
            yield from _packages(Path(entry.path), f"{rel}{entry.name}/")
        else:
            yield f"{rel}{entry.name}", Path(entry.path)


def _digest(package: Path, budget: list[int]) -> str:
    """One package folder as a digest of (path, size, time) of its files. Links inside it are not followed."""
    digest = hashlib.sha1(usedforsecurity=False)
    pending = [(package, "")]
    while pending:
        folder, rel = pending.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if _is_dir(entry):
                pending.append((Path(entry.path), f"{rel}{entry.name}/"))
                continue
            if budget[0] <= 0:
                digest.update(b"(more files than are fingerprinted)")
                return digest.hexdigest()
            budget[0] -= 1
            try:
                found = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            digest.update(f"{rel}{entry.name}\0{found.st_size}\0{found.st_mtime_ns}\n".encode("utf-8", errors="replace"))
    return digest.hexdigest()


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _is_file(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False
