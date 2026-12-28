"""Whether a folder belongs to the workspace of a folder above it, as that workspace's own list says.

A lockfile at the top of a repository can be for its tooling alone, beside an app that is a project of its own. Only
the list says which: ``packages`` in ``pnpm-workspace.yaml`` for pnpm, ``workspaces`` in ``package.json`` for npm,
yarn and bun. What cannot be read here is no list, and then the folder is not a member.
"""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from pathlib import Path

PNPM_WORKSPACE = "pnpm-workspace.yaml"
# Braces, groups, classes, escapes, a path from the root or out of the workspace: not read here.
_NOT_READ = re.compile(r"[{}()\[\]\\]|^/|^!|\.\.")
# One string of a YAML list: quoted, or plain with nothing in it that YAML gives a meaning.
_YAML_STRING = re.compile(r"""\s*(?:'([^']*)'|"([^"\\]*)"|([A-Za-z0-9_./][\w./*@+-]*))\s*(?:\s#.*)?""")
_YAML_PACKAGES = re.compile(r"""(['"]?)packages\1\s*:(?=\s|$)(.*)""")


def listed_above(project: Path) -> Path | None:
    """The folder above ``project`` whose workspace lists it, for whichever package manager; None when there is none."""
    for folder in folders_above(project):
        try:
            package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            package = None
        if any(lists_folder(folder, package if isinstance(package, dict) else None, manager, project) for manager in ("pnpm", "npm")):
            return folder
    return None


def folders_above(project: Path) -> list[Path]:
    """The folders above ``project`` up to the one that holds ``.git``; none when no folder does."""
    folders = [project, *project.parents]
    top = next((n for n, folder in enumerate(folders) if (folder / ".git").exists()), 0)
    return folders[1 : top + 1]


def lists_folder(top: Path, package_json: dict | None, manager: str, folder: Path) -> bool:
    """Whether the workspace at ``top`` lists ``folder``, read where ``manager`` reads it."""
    patterns = _pnpm_packages(top / PNPM_WORKSPACE) if manager == "pnpm" else _workspaces(package_json)
    return patterns is not None and _included(folder.relative_to(top).parts, patterns)


def _workspaces(package_json: dict | None) -> list[str] | None:
    listed = (package_json or {}).get("workspaces")
    if isinstance(listed, dict):
        listed = listed.get("packages")
    return listed if isinstance(listed, list) and all(isinstance(item, str) for item in listed) else None


def _included(folder: tuple[str, ...], patterns: list[str]) -> bool:
    """Listed by a pattern and left out by none (``!``). A ``!`` pattern that cannot be read may be the one that does."""
    listed = False
    for written in patterns:
        out = written.startswith("!")
        pattern = written.removeprefix("!").removeprefix("./").rstrip("/")
        readable = not _NOT_READ.search(pattern)
        if out and (not readable or _matches(folder, pattern.split("/"))):
            return False
        listed = listed or (not out and readable and _matches(folder, pattern.split("/")))
    return listed


def _matches(folder: tuple[str, ...], pattern: list[str]) -> bool:
    if not pattern:
        return not folder
    if pattern[0] == "**":  # no folder or more
        return any(_matches(folder[n:], pattern[1:]) for n in range(len(folder) + 1) if not any(p.startswith(".") for p in folder[:n]))
    if not folder or (folder[0].startswith(".") and not pattern[0].startswith(".")):
        return False
    return fnmatchcase(folder[0], pattern[0]) and _matches(folder[1:], pattern[1:])


def _pnpm_packages(file: Path) -> list[str] | None:
    """``packages`` of a ``pnpm-workspace.yaml`` that writes it plainly, one string a line or all in ``[ ]``; else None.

    By hand, since Contexer has no YAML library among its own dependencies and needs this one list.
    """
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    starts = [(n, found[2].strip()) for n, line in enumerate(lines) if (found := _YAML_PACKAGES.fullmatch(line))]
    if len(starts) != 1:
        return None
    at, rest = starts[0]
    items: list[str] = []
    if rest and not rest.startswith("#"):
        if flow := re.fullmatch(r"\[(.*)\](?:\s+#.*)?", rest):
            items = [item for item in flow[1].split(",") if item.strip()]
        else:
            return None
    else:
        for line in lines[at + 1 :]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if item := re.fullmatch(r"\s*-\s+(.*)", line):
                items.append(item[1])
            elif line[0].isspace():
                return None
            else:
                break  # the next key
    read = [_YAML_STRING.fullmatch(item) for item in items]
    found = [next((text for text in match.groups() if text is not None), "") for match in read if match is not None]
    return found if len(found) == len(items) and not any(text.isdigit() for text in found) else None
