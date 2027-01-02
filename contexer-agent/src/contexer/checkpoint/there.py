"""What stands in the project where a file is to be put back.

git makes room by itself: it writes over a file it does not know, and deletes a folder with all that is in it. So a
restore looks here first (``shadow.py: restore``). When the disk does not say what is there, the answer is that something is.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

REPOSITORY = "160000"  # the mode of a repository in the project: git records the commit it is on, and none of its files


def junction(path: Path) -> str | None:
    """Where the Windows junction ``path`` leads, None when it is none. git takes one for a folder of the project."""
    if sys.platform != "win32":
        return None
    try:
        if os.lstat(any_length(path)).st_reparse_tag != stat.IO_REPARSE_TAG_MOUNT_POINT:
            return None
        return os.readlink(any_length(path)).removeprefix("\\\\?\\")
    except FileNotFoundError:
        return None


def is_junction_entry(entry: os.DirEntry[str]) -> bool:
    """:func:`is_junction` for what a folder's listing says already: no further look at the disk."""
    if sys.platform != "win32":
        return False
    return entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT


def junctions_in(root: Path, skip: Collection[str]) -> list[str]:
    """The Windows junctions in the folder ``root``, by their path in it. None is entered, nor a folder called as one of ``skip``."""
    if sys.platform != "win32":
        return []
    found: list[str] = []
    pending = [""]
    while pending:
        at = pending.pop()
        try:
            with os.scandir(any_length(root / at)) as entries:
                for entry in entries:
                    if is_junction_entry(entry):
                        found.append(f"{at}{entry.name}")
                    elif entry.name not in skip and entry.is_dir(follow_symlinks=False):
                        pending.append(f"{at}{entry.name}/")
        except FileNotFoundError:  # gone since it was listed
            continue
    return found


def is_there(path: Path) -> bool:
    """Whether anything stands at ``path``, however long that is. What the disk does not say counts as there."""
    return bool(_kind(path))


def is_junction(path: Path) -> bool:
    """Whether ``path`` is one, or the disk does not say."""
    return _kind(path) in ("junction", "unknown")


def in_the_way(root: Path, files: Mapping[str, tuple[str, str]], held: Callable[[str], bool], foreign: Callable[[str], bool]) -> dict[str, str]:
    """Which of ``files`` (path -> its mode and its blob) git may not write -> what is there instead, or on the way to it.

    ``held``: whether a snapshot has the file at a path as it is now. ``foreign``: whether a folder is a link the run made.
    None of ``files`` is held itself.
    """
    ways: dict[str, str | None] = {}  # a folder -> what is in the way there; None for nothing

    def way(folder: str) -> str | None:
        """'' when the folder is there and is looked into."""
        kind = _kind(root / folder)
        if kind == "folder" or (kind == "junction" and not foreign(folder)):
            return ""
        return None if not kind or (kind == "file" and held(folder)) else folder

    found: dict[str, str] = {}
    for path, (mode, blob) in files.items():
        by: str | None = ""
        for at in (at for at, char in enumerate(path) if char == "/"):
            by = ways[path[:at]] if path[:at] in ways else ways.setdefault(path[:at], way(path[:at]))
            if by != "":
                break
        if by == "" and _blocks(root, path, mode, blob, held):
            by = path
        if by:
            found[path] = by
    return found


def _blocks(root: Path, path: str, mode: str, blob: str, held: Callable[[str], bool]) -> bool:
    kind = _kind(root / path)
    if kind == "folder":
        return mode != REPOSITORY and _holds_more(root, path, held)  # git never touches the files of a repository
    return bool(kind) and not (kind == "file" and _is(root / path, blob))


def _holds_more(root: Path, folder: str, held: Callable[[str], bool]) -> bool:
    """Whether anything under ``folder`` is in no snapshot."""
    try:
        with os.scandir(any_length(root / folder)) as entries:
            names = [f"{folder}/{entry.name}" for entry in entries]
    except OSError:
        return True
    return any(_holds_more(root, name, held) if (kind := _kind(root / name)) == "folder" else bool(kind) and not held(name) for name in names)


def _kind(path: Path) -> str:
    """'folder', 'junction', 'file' (a symlink too), 'unknown' when the disk does not say, and '' when nothing is there."""
    try:
        found = os.lstat(any_length(path))
        if stat.S_ISDIR(found.st_mode):
            return "folder" if junction(path) is None else "junction"
    except FileNotFoundError:
        return ""
    except OSError:
        return "unknown"
    return "file"


def _is(path: Path, blob: str) -> bool:
    """Whether the file is what the blob holds: git names one by a hash of its size and its bytes."""
    try:
        with open(any_length(path), "rb") as file:
            digest = hashlib.new("sha1" if len(blob) == 40 else "sha256", b"blob %d\0" % os.fstat(file.fileno()).st_size)
            while part := file.read(1 << 20):
                digest.update(part)
    except OSError:
        return False
    return digest.hexdigest() == blob


def any_length(path: Path) -> str:
    """``path`` for the system: without this form, Windows says of a path over 260 characters that nothing is there."""
    text = str(path)
    if os.name != "nt" or text.startswith("\\\\?\\"):
        return text
    return f"\\\\?\\UNC\\{text[2:]}" if text.startswith("\\\\") else f"\\\\?\\{text}"
