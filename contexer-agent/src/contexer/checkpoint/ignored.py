"""The paths git ignored when a run began: files of the person's, which no pull request and no patch holds.

Paths, not rules: the coding agent can edit an ignore file, or use `git add -f`. The list is made before any agent runs and
nothing is added to it later. What a run makes itself is on it only when its folder was ignored as a whole.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path

from contexer.procutil import REPOSITORY_TOKENS, run_to_the_end

# `Seed.csv` and `seed.csv` are one file there, and `git add -f SEED.CSV` stages it by that name.
_ONE_CASE = sys.platform in ("win32", "darwin")


def ignored_now(folder: Path) -> list[str] | None:
    """What git ignores in ``folder``, named from there; a folder has a slash at its end. None when git cannot say."""
    listed = _git(folder, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
    if listed is None:
        return None
    paths = sorted(path for path in listed.split("\0") if path)
    # git also names a folder in which it ignores each file by itself, and then those files. A new file there is the run's.
    return [path for path, after in pairwise([*paths, ""]) if not (path.endswith("/") and after.startswith(path))]


def before_a_run(project: Path) -> tuple[str, list[str]] | None:
    """The commit the project's repository is on and what git ignores in all of it. None without a repository or a commit."""
    found = _git(project, "rev-parse", "--show-toplevel", "HEAD")
    top, _, commit = (found or "").strip().rpartition("\n")
    ignored = ignored_now(Path(top)) if top else None
    return None if ignored is None else (commit, ignored)


def among(ignored: Iterable[str], paths: Iterable[str]) -> list[str]:
    """Those of ``paths`` that are on the list, or in a folder on it."""
    listed = {_fold(path) for path in ignored}

    def on_it(path: str) -> bool:
        return path in listed or any(path[: at + 1] in listed for at, char in enumerate(path) if char == "/")

    return [path for path in paths if on_it(_fold(path))]


def _fold(path: str) -> str:
    return path.casefold() if _ONE_CASE else path


def _git(folder: Path, *args: str) -> str | None:
    env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_TOKENS}
    try:
        out = run_to_the_end(["git", "-c", "core.fsmonitor=false", *args], cwd=folder, env=env, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", errors="replace") if out.returncode == 0 else None
