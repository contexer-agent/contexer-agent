"""What the app can load that no snapshot holds: a fingerprint of it, taken around each coding turn (#227).

Snapshots leave out installed packages, env files and local databases (``shadow.py: DEFAULT_EXCLUDES``, and
what the repository ignores), so a change there is in no diff, no review and no commit. A feature patched into
``node_modules/<dep>``, a flag set in ``.env`` or ``prisma db push`` can make the checks pass on files the pull
request leaves out. The fingerprint is cheap: the path, size and modification time of each file, and a package
folder is one entry, a digest of its files' entries. Only a local database is read (``sqlitefile.py``): its size
and time change when a program reads it, and need not when one writes to it (#373).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

from contexer.checkpoint.sqlitefile import look, look_behind, same, written_at
from contexer.secretfiles import EXAMPLE_ENDINGS

# Folders that hold no file the app loads at run time, or that a snapshot holds: not walked.
_NOT_WALKED = frozenset(
    {".git", ".contexer", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache", ".vercel"}
    | {"dist", "build", "coverage", ".playwright-mcp", "playwright-report", "test-results"}
)
_DATABASES = (".db", ".sqlite", ".sqlite3")
# What one fingerprint may stat; a project with more is fingerprinted up to here.
_MAX_FILES = 300_000
# How much of the databases one fingerprint may read; those beyond it are compared by size and time.
_MAX_READ = 256 * 1024 * 1024
# Paths a sentence names, and how much of each one a restore names; the rest are counted.
_MAX_NAMED = 6
_MAX_NAME = 100


def loadable(name: str) -> bool:
    """An env file (``.env``, ``.env.production``, ``.dev.vars``) or a local database, by its name."""
    low = name.lower()
    if low.endswith(EXAMPLE_ENDINGS):
        return False
    return low.startswith((".env", ".dev.vars")) or low.endswith(_DATABASES)


def is_database(path: str) -> bool:
    """Whether ``path``, as a fingerprint names it, is a local database: the one kind the running app writes by itself."""
    folder, _, name = path.lower().rpartition("/")
    return "node_modules" not in folder.split("/") and not name.startswith((".env", ".dev.vars")) and name.endswith(_DATABASES)


def inside(project: Path, path: str) -> bool:
    """Whether ``path`` is in the project once every link on the way to it is followed (a Windows junction too).
    ``project`` is resolved."""
    return (project / path).parent.resolve().is_relative_to(project)


def fingerprint(project: str | Path) -> dict[str, str]:
    """Path in the project -> ``size:mtime`` of each env file, what each database holds, and ``node_modules/<package>`` ->
    a digest of its files' paths, sizes and times. Folders whose name starts with a dot inside ``node_modules``
    (``.bin``, ``.vite``, ``.cache``, ``.pnpm``) are a tool's, not a package, and are left out."""
    root = Path(project)
    real = root.resolve()
    found: dict[str, str] = {}
    budget, unread = [_MAX_FILES], [_MAX_READ]
    for folder, rel in _folders(root, ""):
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name == "node_modules" and _is_dir(entry):
                for name, package in _packages(Path(entry.path), f"{rel}node_modules/"):
                    found[name] = _digest(package, budget)
            elif loadable(entry.name) and (_is_file(entry) or (entry.is_symlink() and is_database(entry.name))):
                try:
                    if is_database(entry.name):
                        there, linked = Path(entry.path), entry.is_symlink() or not inside(real, f"{rel}{entry.name}")
                        found[f"{rel}{entry.name}"] = look_behind(there) if linked else look(there, unread)
                        continue
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                found[f"{rel}{entry.name}"] = f"{stat.st_size}:{stat.st_mtime_ns}"
    return found


def changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The paths that appeared, went, or changed between two fingerprints, sorted."""
    return sorted(path for path in before.keys() | after.keys() if not same(before.get(path), after.get(path)))


def written_since(project: str | Path, second: int) -> list[str]:
    """The local databases written to after ``second``, counted from 1970: what a snapshot of then has nothing of.

    By the time of the file and of a log beside it with something in it. SQLite also writes when it copies the rows
    of a log into the file, so none of them need be new. One that is gone, or whose time was set back, is not found.
    """
    found: list[str] = []
    for folder, rel in _folders(Path(project), ""):
        with contextlib.suppress(OSError):
            found += [
                f"{rel}{entry.name}"
                for entry in os.scandir(folder)
                if is_database(entry.name) and not _is_dir(entry) and written_at(Path(entry.path)) >= (second + 1) * 10**9
            ]
    return sorted(found)


def named(paths: Sequence[str]) -> str:
    """``paths`` in a sentence: in quotes, for a file can be called anything, cut, and the first of them only."""
    said = [path.replace('"', "'") for path in paths[:_MAX_NAMED]]
    more = f" and {len(paths) - _MAX_NAMED} more" if len(paths) > _MAX_NAMED else ""
    return ", ".join(f'"{path[:_MAX_NAME]}{"…" if len(path) > _MAX_NAME else ""}"' for path in said) + more


def outside_line(paths: Sequence[str]) -> str:
    """The sentence a run's verdict, report and pull request carry when ``paths`` changed; '' when none did."""
    if not paths:
        return ""
    named = ", ".join(paths[:_MAX_NAMED]) + (f" and {len(paths) - _MAX_NAMED} more" if len(paths) > _MAX_NAMED else "")
    return (
        f"The checks may rest on files this change leaves out: {named} changed during the coding agent's turns, and "
        "no snapshot, diff or commit holds them. A clean checkout with a fresh install may not pass."
    )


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
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            digest.update(f"{rel}{entry.name}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", errors="replace"))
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
