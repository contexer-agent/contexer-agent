"""The untracked files a commit leaves behind that the committed change seems to need (#305).

The checks are replayed in the working folder. A file there that is in no commit is part of what was
proven and no part of what is pushed, so a branch can pass here and be broken on a clean checkout. Seen on a
real project: the committed navigation linked to a page, and the new client code called two routes, that
were only in the working folder.

The rule is small on purpose, and it reads text only; no import system is resolved. An untracked file counts
when it is

- beside the change: in the folder of a committed file, or below it. The project's top folder is left out:
  a change to ``README.md`` does not make every scratch file in the project a warning;
- named by the change: a quoted string or a Python import on a line the change adds ends in the file's path.
  ``./x`` and ``../x`` are read from the folder of the file that holds them; anything else (``@/lib/x``,
  ``/dashboard/income``, ``pkg.mod``) matches the end of a path. ``page``, ``route``, ``index`` and
  ``__init__`` files stand for their folder, so a link to ``/dashboard/income`` names
  ``app/dashboard/income/page.tsx``.

It can name a file the change does not need and miss one it does (a path built at run time, a route group).
What it says is true either way: the file is in the working folder and not on the branch.

The checks themselves can need a file too (#310): ``contexer.toml`` names the fixture a route is answered from
and the file a sign-in step uploads (``config_files``). The committed contract cannot be replayed anywhere
else while such a file is in no commit. Seen on a real project: ``tests/fixtures/opportunities-search.json``.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from contexer.config.project import ProjectConfig

# How many files a note or a pull request names before "and N more".
MAX_NAMED = 5

_QUOTED = re.compile(r"""["'`]([^"'`\s]{2,300})["'`]""")
_PY_IMPORT = re.compile(r"^\s*(?:from\s+(\.*[\w.]*)\s+import\b|import\s+([\w.]+))")
_NEW_FILE = re.compile(r"^\+\+\+ b/(.+?)\t?$")
# Files that are reached by their folder's name.
_STAND_FOR_FOLDER = frozenset({"index", "page", "route", "__init__"})


def left_behind(diff: str, committed: Sequence[str], untracked: Iterable[str], top: str = "") -> list[str]:
    """Which of ``untracked`` the change is beside or names. Paths are from the repository's root, sorted.

    ``diff`` is the committed change as git prints it, ``committed`` the paths the commit holds, ``top`` the
    project's folder in the repository ("" when it is the root).
    """
    files = sorted(set(untracked))
    if not files:
        return []
    top = top.strip("/")
    folders = {posixpath.dirname(path) for path in committed} - {top, ""}
    found = {path for path in files if any(path.startswith(folder + "/") for folder in folders)}
    exact: dict[str, set[str]] = {}
    by_end: dict[str, set[str]] = {}
    for path in files:
        for key in _keys(path):
            exact.setdefault(key, set()).add(path)
            parts = key.split("/")
            for at in range(len(parts)):
                by_end.setdefault("/".join(parts[at:]), set()).add(path)
    for holder, named in _named(diff):
        if named.startswith(("./", "../")):
            found |= exact.get(posixpath.normpath(posixpath.join(posixpath.dirname(holder), named)), set())
        else:
            found |= by_end.get(named.lstrip("@~").strip("/"), set())
    return sorted(found)


def listed(paths: Sequence[str], limit: int = MAX_NAMED) -> str:
    """``a, b and 3 more``."""
    return ", ".join(paths[:limit]) + (f" and {len(paths) - limit} more" if len(paths) > limit else "")


def left_behind_note(paths: Sequence[str]) -> str:
    """The sentence for the hand-over's note. Empty when nothing was left behind."""
    if not paths:
        return ""
    one = len(paths) == 1
    return (
        f"The checks were replayed in the working folder, which has {len(paths)} untracked file{'' if one else 's'} this "
        f"branch does not have: {listed(paths)}. The change names {'it' if one else 'them'} or sits beside "
        f"{'it' if one else 'them'}, so it may not pass on a clean checkout: commit what the change needs to the branch. "
    )


def config_files(config: ProjectConfig) -> list[str]:
    """The files of the project that ``contexer.toml`` names for the checks, from the project's folder, sorted.

    They are the fixture of each ``[checks.routes]`` line and the file an ``upload`` step of the ``[auth]``
    sign-in sets. Nothing else in the file names a file: ``[app]`` holds commands, and a service's ``cwd`` is
    a folder.
    """
    named = set(config.checks.routes.values())
    if config.auth is not None:
        named |= {step.value for step in config.auth.steps if step.action == "upload" and step.value}
    return sorted(path.strip() for path in named if path.strip())


def checks_need_note(paths: Sequence[str]) -> str:
    """The sentence for the hand-over's note. Empty when git has every file the checks need."""
    if not paths:
        return ""
    one = len(paths) == 1
    return (
        f"The checks need {listed(paths)}, which {'is' if one else 'are'} not in git (contexer.toml names "
        f"{'it' if one else 'them'}), so nobody else can replay them: commit {'it' if one else 'them'}. "
    )


def _keys(path: str) -> set[str]:
    """What a reference to ``path`` can end in: the path, the path without its ending, and its folder for an entry file."""
    folder, name = posixpath.split(path)
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    keys = {path, posixpath.join(folder, stem)}
    if stem in _STAND_FOR_FOLDER and folder:
        keys.add(folder)
    return keys


def _named(diff: str) -> Iterable[tuple[str, str]]:
    """(the file that holds it, the path it names) for each quoted string and Python import on an added line."""
    holder = ""
    for line in diff.splitlines():
        if line.startswith("+++"):
            match = _NEW_FILE.match(line)
            holder = match.group(1) if match else ""
            continue
        if not line.startswith("+"):
            continue
        added = line[1:]
        for quoted in _QUOTED.findall(added):
            if "://" in quoted:  # an address on the web names no file here
                continue
            yield holder, re.split(r"[?#]", quoted, maxsplit=1)[0]
        module = _PY_IMPORT.match(added)
        if module:
            name = module.group(1) or module.group(2) or ""
            dots = len(name) - len(name.lstrip("."))
            rest = name.lstrip(".").replace(".", "/")
            if dots and rest:
                yield holder, ("./" if dots == 1 else "../" * (dots - 1)) + rest
            elif rest:
                yield holder, rest
