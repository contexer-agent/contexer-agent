"""The paths git ignored when a run began: files of the person's, which no pull request, no patch and no snapshot holds.

Paths, not rules: the coding agent can edit an ignore file, or use `git add -f`. The list is made before any agent runs and
nothing is added to it later. What a run makes itself is on it only when its folder was ignored as a whole.

Two repositories are asked. What the person's own ignores is for the hand-over. What the snapshot repository leaves out is
for the snapshots: all of that, and what `shadow.py: DEFAULT_EXCLUDES` names, some of which the person's may have (`dist/`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Iterable
from itertools import pairwise
from pathlib import Path

from contexer.procutil import AS_STORED, REPOSITORY_TOKENS, run_to_the_end

# `Seed.csv` and `seed.csv` are one file there, and `git add -f SEED.CSV` stages it by that name.
_ONE_CASE = sys.platform in ("win32", "darwin")


def ignored_now(folder: Path, ask: Callable[..., str] | None = None) -> list[str] | None:
    """What git ignores in ``folder``, named from there; a folder has a slash at its end. None when git cannot say.

    ``ask`` runs git in the snapshot repository; without it, the person's own repository is asked.
    """
    question = ("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
    listed = ask(*question) if ask is not None else _git(folder, *question)
    if listed is None:
        return None
    paths = sorted(path for path in listed.split("\0") if path)
    # git also names a folder in which it ignores each file by itself, and then those files. A new file there is the run's.
    return [path for path, after in pairwise([*paths, ""]) if not (path.endswith("/") and after.startswith(path))]


def left_out_now(folder: Path, ask: Callable[..., str] | None = None) -> list[str] | None:
    """What a run that begins now leaves out: what git ignores in ``folder``, and each repository of its own in it, whole.

    Of such a repository git records the commit it is on, and says of no file in it that it is ignored.
    """
    ignored = ignored_now(folder, ask)
    question = ("ls-files", "--cached", "--others", "--exclude-standard", "--stage", "-z")
    listed = ask(*question) if ask is not None else _git(folder, *question)
    if ignored is None or listed is None:
        return None
    # One that git has is `160000 <commit> 0<tab>lib`, one it does not have is `lib/`, and any other new file has no slash there.
    lines = listed.split("\0")
    inside = [line.partition("\t")[2] + "/" for line in lines if line.startswith("160000 ")] + [line for line in lines if line.endswith("/")]
    return sorted({*ignored, *inside})


def untracked_now(root: Path, under: str = "") -> list[str] | None:
    """The files in the checkout that git does not have and does not ignore, named from its root. None when git cannot say."""
    listed = _git(root, "ls-files", "--others", "--exclude-standard", "--full-name", "-z", "--", under or ".")
    return None if listed is None else [path for path in listed.split("\0") if path]


def before_a_run(project: Path) -> tuple[str, list[str], list[str]] | None:
    """The commit the project's repository is on, what a run leaves out of it, and what is there and not in git. None without a
    repository or a commit."""
    found = _git(project, "rev-parse", "--show-toplevel", "HEAD")
    top, _, commit = (found or "").strip().rpartition("\n")
    ignored, untracked = (left_out_now(Path(top)), untracked_now(Path(top))) if top else (None, None)
    return None if ignored is None or untracked is None else (commit, ignored, untracked)


def among(ignored: Iterable[str], paths: Iterable[str]) -> dict[str, str]:
    """Those of ``paths`` that are on the list, or in a folder on it -> that file or folder, in the letters of the path."""
    listed = {fold(path) for path in ignored}
    folders: dict[str, str] = {"": ""}  # a folder -> the one on the list that it is, or is in: each is looked up once

    def on_it(folder: str) -> str:
        if folder not in folders:
            folders[folder] = on_it(folder.rpartition("/")[0]) or (f"{folder}/" if fold(f"{folder}/") in listed else "")
        return folders[folder]

    found: dict[str, str] = {}
    for path in paths if listed else ():
        by = on_it(path.rstrip("/").rpartition("/")[0]) or (path if fold(path) in listed else "")
        if by:
            found[path] = by
    return found


def fold(path: str) -> str:
    """``path`` in letters that are the same for every spelling of one file."""
    return path.casefold() if _ONE_CASE else path


def _git(folder: Path, *args: str) -> str | None:
    env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_TOKENS} | AS_STORED
    try:
        out = run_to_the_end(["git", "-c", "core.fsmonitor=false", *args], cwd=folder, env=env, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", errors="replace") if out.returncode == 0 else None
