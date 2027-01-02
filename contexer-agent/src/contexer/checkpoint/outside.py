"""What the app can load that no snapshot holds: a fingerprint of it, taken around each coding turn (#227).

Snapshots leave out installed packages, files that hold secrets and local databases (``shadow.py: DEFAULT_EXCLUDES``, and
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
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path

from contexer.checkpoint.sqlitefile import look, look_behind, same, written_at
from contexer.checkpoint.there import any_length, is_junction_entry
from contexer.oneline import drawn
from contexer.secretfiles import is_secret_file, is_template

# Folders that hold no file the app loads at run time, or that a snapshot holds: not walked.
_NOT_WALKED = frozenset(
    {".git", ".contexer", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache", ".vercel"}
    | {"dist", "coverage", ".playwright-mcp", "playwright-report", "test-results"}
)
# A snapshot holds this one, so a restore puts its files back, except those that hold secrets: only they are looked for.
_ONLY_SECRETS = "build"
_FOR_SECRETS = "\0"  # after the path of a folder that was looked into for them alone (``_walk``)
_DATABASES = (".db", ".sqlite", ".sqlite3")
# What one fingerprint may stat; a project with more is fingerprinted up to here.
_MAX_FILES = 300_000
# How much of the databases one fingerprint may read; those beyond it are compared by size and time.
_MAX_READ = 256 * 1024 * 1024
# What SQLite puts behind a database's name for the files it keeps beside it.
_LOGS = ("-wal", "-shm", "-journal")
# What a tool writes by itself in an ignored place, and nobody loads: these files, and what is in a hidden or a temporary folder.
_BY_A_TOOL = (".log", ".tsbuildinfo", ".pyc", *_LOGS)
_MAX_IGNORED = 20_000
# Paths a sentence names, and how much of each one a restore names; the rest are counted.
_MAX_NAMED = 6
_MAX_NAME = 100


def loadable(name: str) -> bool:
    """A file that holds secrets (``.env``, ``.npmrc``, a key), another env file or a local database, by its name."""
    if is_secret_file(name):
        return True
    low = name.lower()
    if is_template(low):
        return False
    return low.startswith((".env", ".dev.vars")) or low.endswith(_DATABASES)


def is_database(path: str) -> bool:
    """Whether ``path``, as a fingerprint names it, is a local database: the one kind the running app writes by itself."""
    folder, _, name = path.lower().rpartition("/")
    return "node_modules" not in folder.split("/") and not name.startswith((".env", ".dev.vars")) and name.endswith(_DATABASES)


def written_by_the_app(path: str) -> bool:
    """Whether ``path``, named as changed outside the snapshots, is what the running app writes by itself: a local database, or the log
    of one that is told by its bytes (``shadow.py: changed_logs``). A change there is no sign that somebody mended something."""
    return is_database(path) or path.lower().endswith(_LOGS)


def without_rows(changed: Sequence[str], outside: Iterable[str]) -> list[str]:
    """The ``changed`` files of a turn without the databases that only got rows in a log: the log is among those changed ``outside``."""
    got_rows = {path.rpartition("-")[0] for path in outside if path.lower().endswith(_LOGS)}
    return [path for path in changed if path not in got_rows]


def secret_files(project: str | Path) -> dict[str, str]:
    """The part of :func:`fingerprint` that is about files that hold secrets, for the stop hook: a snapshot's id
    does not change when one of them does."""
    return {path: seen for path, seen in fingerprint(project, packages=False).items() if is_secret_file(path)}


def inside(project: Path, path: str) -> bool:
    """Whether ``path`` is in the project once every link on the way to it is followed (a Windows junction too).
    ``project`` is resolved."""
    return (project / path).parent.resolve().is_relative_to(project)


def fingerprint(project: str | Path, packages: bool = True) -> dict[str, str]:
    """Path in the project -> ``size:mtime`` of each secret file and, with ``packages``, what each database holds and ``node_modules/<package>`` ->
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
                for name, package in _packages(Path(entry.path), f"{rel}node_modules/") if packages else ():
                    found[name] = _digest(package, budget)
            elif (loadable if packages and f"/{_ONLY_SECRETS}/" not in f"/{rel}" else is_secret_file)(f"{rel}{entry.name}") and (_is_file(entry) or entry.is_symlink()):
                try:
                    if is_database(entry.name) and not is_secret_file(entry.name):
                        there, linked = Path(entry.path), entry.is_symlink() or not inside(real, f"{rel}{entry.name}")
                        found[f"{rel}{entry.name}"] = look_behind(there) if linked else look(there, unread)
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    seen = f"{stat.st_size}:{stat.st_mtime_ns}"
                except OSError:
                    continue
                if entry.is_symlink():  # `.env -> ../shared/app.env`: what the app reads is behind the link
                    with contextlib.suppress(OSError):
                        seen += f">{entry.stat().st_size}:{entry.stat().st_mtime_ns}"
                found[f"{rel}{entry.name}"] = seen
    return found


def ignored_files(project: str | Path, ignored: Sequence[str]) -> dict[str, str]:
    """Path -> ``size:mtime`` of each file git ignores (``shadow.py: ignored``) that :func:`fingerprint` does not name.

    Not packages, build output and caches, nor what a tool keeps for itself (``_by_a_tool``). Up to ``_MAX_IGNORED`` files; none of them is read.
    """
    found: dict[str, str] = {}
    skipped = _NOT_WALKED.union({"node_modules", _ONLY_SECRETS})

    def enters(name: str) -> bool:
        return name not in skipped and not _by_a_tool(name)

    def files(listed: Iterable[str]) -> Iterator[str]:
        walked: set[str] = set()
        for path in listed:
            if not path.endswith("/"):
                yield path
                continue
            for _folder, rel, entries in _walk(Path(project) / path, path, enters, walked):
                yield from (f"{rel}{entry.name}" for entry in entries if not _is_dir(entry))

    listed = [path for path in ignored if not any(part in skipped or _by_a_tool(part) for part in path.split("/")[:-1])]
    for path in files(listed):
        if len(found) >= _MAX_IGNORED:
            break
        if not loadable(path.rpartition("/")[2]) and not path.lower().endswith(_BY_A_TOOL):
            with contextlib.suppress(OSError):
                stat = (Path(project) / path).lstat()
                found[path] = f"{stat.st_size}:{stat.st_mtime_ns}"
    return found


def files_digest(folder: Path, files: Iterable[str]) -> str:
    """A digest of the path, size and time of ``files`` in ``folder``, which is a repository of its own (``shadow.py: repositories``).

    Not of what :func:`fingerprint` names by itself (files that hold secrets, databases), nor of what a tool writes.
    """
    digest = hashlib.sha1(usedforsecurity=False)
    for path in sorted(files)[:_MAX_FILES]:
        if loadable(path.rpartition("/")[2]) or path.lower().endswith(_BY_A_TOOL):
            continue
        with contextlib.suppress(OSError):
            stat = os.lstat(any_length(folder / path))
            digest.update(f"{path}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", errors="replace"))
    return digest.hexdigest()


def _by_a_tool(folder: str) -> bool:
    """Whether a folder git ignores is a tool's own: a dev server writes its bundle there on every start (``.wrangler/tmp``)."""
    return folder.startswith(".") or folder.lower() in ("tmp", "temp")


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
    """``paths`` in a sentence: in quotes and on one line, for a file can be called anything, cut, and the first of them only."""
    said = [" ".join(drawn(path).splitlines()).replace('"', "'") for path in paths[:_MAX_NAMED]]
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
    for folder, at, _entries in _walk(root, rel, lambda name: name not in _NOT_WALKED and name != "node_modules"):
        yield folder, at


def _walk(root: Path, rel: str, enters: Callable[[str], bool], walked: set[str] | None = None) -> Iterator[tuple[Path, str, list[os.DirEntry[str]]]]:
    """``root`` and every folder under it with a name that ``enters``, as (folder, ``rel`` and its path in ``root``, what is in it).

    A Windows junction is entered like a folder, wherever it leads, and no folder twice: one can lead back to a folder it is in.
    Those come last, so what is in the project is named by its own path. To have been in ``build/``, where only secrets are looked
    for, does not count under another name. ``walked``: the folders that were entered, for more than one walk.
    """
    start = str(root)
    asked = walked is not None  # where ``root`` is once its links are followed: asked at the first link only, as it takes time
    walked = set() if walked is None else walked
    pending = [(root, rel, os.path.realpath(root) if asked else start)]
    links: list[tuple[Path, str]] = []
    while pending or links:
        if pending:
            folder, at, real = pending.pop()
        else:
            if not asked:
                asked, there = True, os.path.normcase(os.path.realpath(root))
                walked = {there + path[len(start) :] for path in walked}
            folder, at = links.pop()
            real = os.path.realpath(folder)
        real_name = os.path.normcase(real)
        only_secrets = f"/{_ONLY_SECRETS}/" in f"/{at}"
        if real_name in walked or (only_secrets and f"{real_name}{_FOR_SECRETS}" in walked):
            continue
        walked.add(f"{real_name}{_FOR_SECRETS}" if only_secrets else real_name)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            entries = []
        yield folder, at, entries
        for entry in entries:
            if not _is_dir(entry) or not enters(entry.name):
                continue
            if is_junction_entry(entry):
                links.append((Path(entry.path), f"{at}{entry.name}/"))
            else:
                pending.append((Path(entry.path), f"{at}{entry.name}/", os.path.join(real, entry.name)))


def _packages(modules: Path, rel: str, scoped: bool = False) -> Iterator[tuple[str, Path]]:
    """The package folders of one ``node_modules``: ``left-pad``, and ``@scope/name`` one level down."""
    try:
        entries = sorted(os.scandir(modules), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir():  # a pnpm package is a link to a folder: followed once
            continue
        if entry.name.startswith("@"):
            if not scoped:  # one in another is no scope, and can be a link back
                yield from _packages(Path(entry.path), f"{rel}{entry.name}/", scoped=True)
        else:
            yield f"{rel}{entry.name}", Path(entry.path)


def _digest(package: Path, budget: list[int]) -> str:
    """One package folder as a digest of (path, size, time) of its files. Symbolic links inside it are not followed."""
    digest = hashlib.sha1(usedforsecurity=False)
    for _folder, rel, entries in _walk(package, "", lambda _name: True):
        for entry in entries:
            if _is_dir(entry):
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
