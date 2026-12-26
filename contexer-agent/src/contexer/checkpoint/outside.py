"""What the app can load that no snapshot holds: a fingerprint of it, taken around each coding turn (#227).

Snapshots leave out installed packages, files that hold secrets and local databases (``shadow.py: DEFAULT_EXCLUDES``, and
what the repository ignores), so a change there is in no diff, no review and no commit. A feature patched into
``node_modules/<dep>``, a flag set in ``.env`` or ``prisma db push`` can make the checks pass on files the pull
request leaves out. The fingerprint is cheap: the path, size and modification time of each file, never its
content, and a package folder is one entry, a digest of its files' entries.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

from contexer.secretfiles import is_secret_file, is_template

# Folders that hold no file the app loads at run time, or that a snapshot holds: not walked.
_NOT_WALKED = frozenset(
    {".git", ".contexer", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache", ".vercel"}
    | {"dist", "coverage", ".playwright-mcp", "playwright-report", "test-results"}
)
# A snapshot holds this one, so a restore puts its files back, except those that hold secrets: only they are looked for.
_ONLY_SECRETS = "build"
_DATABASES = (".db", ".sqlite", ".sqlite3")
# What one fingerprint may stat; a project with more is fingerprinted up to here.
_MAX_FILES = 300_000
# Paths a sentence names; the rest are counted.
_MAX_NAMED = 6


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


def secret_files(project: str | Path) -> dict[str, str]:
    """The part of :func:`fingerprint` that is about files that hold secrets, for the stop hook: a snapshot's id
    does not change when one of them does."""
    return {path: seen for path, seen in fingerprint(project, packages=False).items() if is_secret_file(path)}


def inside(project: Path, path: str) -> bool:
    """Whether ``path`` is in the project once every link on the way to it is followed (a Windows junction too).
    ``project`` is resolved."""
    return (project / path).parent.resolve().is_relative_to(project)


def fingerprint(project: str | Path, packages: bool = True) -> dict[str, str]:
    """Path in the project -> ``size:mtime`` of each secret file and database, and (with ``packages``) ``node_modules/<package>`` ->
    a digest of its files' paths, sizes and times. Folders whose name starts with a dot inside ``node_modules``
    (``.bin``, ``.vite``, ``.cache``, ``.pnpm``) are a tool's, not a package, and are left out."""
    root = Path(project)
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
            elif (is_secret_file if f"/{_ONLY_SECRETS}/" in f"/{rel}" else loadable)(f"{rel}{entry.name}") and (_is_file(entry) or entry.is_symlink()):
                try:
                    stat = entry.stat(follow_symlinks=False)
                    seen = f"{stat.st_size}:{stat.st_mtime_ns}"
                except OSError:
                    continue
                if entry.is_symlink():  # `.env -> ../shared/app.env`: what the app reads is behind the link
                    with contextlib.suppress(OSError):
                        seen += f">{entry.stat().st_size}:{entry.stat().st_mtime_ns}"
                found[f"{rel}{entry.name}"] = seen
    return found


def changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The paths that appeared, went, or changed between two fingerprints, sorted."""
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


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
