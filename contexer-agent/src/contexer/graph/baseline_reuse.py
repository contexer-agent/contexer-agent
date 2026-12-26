"""The baseline of an unchanged commit is not replayed a second time (#261).

Seen on a real project: 95 seconds of every run went to replaying the earlier contracts on the project as it
was found, and a second run on the same commit did it all again.

A baseline that ran leaves ``baseline/reuse.json`` in its run folder: a key, and the earlier checks that
passed. The key is the commit, the earlier contracts' ids and content hashes, ``contexer.toml`` and
Contexer's version. A project has a key only when git says its work tree is that commit: nothing changed and
nothing untracked outside ``.contexer/`` (the contracts there are in the key by their hashes).

Only passes are reused. A check that passed on these files is taken as passing before the first turn, so
it counts against the change if it fails after it: the strict reading. A check that did not pass then is
replayed again, because "it was already failing" takes a failure off the change's account, and that is
never said from memory.

Limit: what git ignores (a local database, ``.env``, ``node_modules``) is not in the key. If one of those
changed and an earlier check would fail now, it is counted as broken by the change, never excused.
``CONTEXER_NO_BASELINE_CACHE=1`` replays everything.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from contexer import __version__
from contexer.contract import Contract
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR
from contexer.graph.facts import BASELINE_DIR

REUSE_FILE = "reuse.json"
OFF_SWITCH = "CONTEXER_NO_BASELINE_CACHE"
# How many earlier runs are looked at, newest first.
MAX_RUNS = 30
_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_GIT_SECONDS = 20


@dataclass(frozen=True)
class Reusable:
    """The earlier checks (``contract/check``) that passed on these files in ``run``, at ``commit``."""

    run: str
    commit: str
    passed: list[str]


def baseline_key(project: Path, others: list[Contract], config: bytes | str | None) -> tuple[str, str] | None:
    """``(key, commit)`` for the baseline of ``project`` as it is, or None when it is not exactly a commit.

    ``config`` is ``contexer.toml`` as the run reads it (None: the project has none).

    None too when the switch is off, git is missing or the folder is no repository: then every run replays.
    """
    if os.environ.get(OFF_SWITCH, "").strip().lower() not in ("", "0", "false", "no"):
        return None
    commit = _git(project, "rev-parse", "--verify", "HEAD")
    status = _git(project, "status", "--porcelain", "--untracked-files=all", "--no-renames")
    prefix = _git(project, "rev-parse", "--show-prefix")  # the project's folder in its repository: "" at the root
    if not commit or status is None or prefix is None:
        return None
    ours = f"{prefix}{CONTEXER_DIR}/"  # git names every path from the repository's root
    for line in status.splitlines():
        path = line[3:].strip().strip('"')
        if path and not path.startswith(ours):
            return None  # the files are not that commit's: nothing seen on it says anything about them
    kept = config.encode("utf-8") if isinstance(config, str) else (config or b"")
    said = {
        "version": __version__,
        "commit": commit,
        "contracts": sorted([contract.id, contract.content_hash()] for contract in others),
        "config": hashlib.sha256(kept.replace(b"\r\n", b"\n")).hexdigest(),
    }
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode("utf-8")).hexdigest(), commit


def find_reusable(project: Path, key: str, own_run: str) -> Reusable | None:
    """The newest earlier run whose baseline has ``key``, with the checks that passed in it; None when there is none."""
    root = project / CONTEXER_DIR / RUNS_DIR
    for run in earlier_runs(root, own_run)[:MAX_RUNS]:
        try:
            kept = json.loads((root / run / BASELINE_DIR / REUSE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(kept, dict) or kept.get("key") != key:
            continue
        passed = kept.get("passed")
        if isinstance(passed, list) and passed and all(isinstance(label, str) for label in passed):
            return Reusable(run=run, commit=str(kept.get("commit") or ""), passed=list(passed))
    return None


def not_judged_since(project: Path, labels: Collection[str], own_run: str) -> dict[str, str]:
    """Those of ``labels``, which fail before a first turn, that an earlier run could not judge -> that run (#370).

    Read from each run's ``run.json``, newest first (``RunOutcome.not_judged_since``). The search for a check ends at the
    first run that names one for it, or that saw it pass before its own first turn. Not at a baseline with ``reused``
    passes: they are from memory, so nobody saw them in that run, and its record does not say which they are. A run
    folder that is gone, as in a new checkout or in CI, says nothing.
    """
    root, open_still, found = project / CONTEXER_DIR / RUNS_DIR, set(labels), {}
    for run in earlier_runs(root, own_run)[:MAX_RUNS]:
        if not open_still:
            break
        try:
            held = json.loads((root / run / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(held, dict):
            continue
        said, before = held.get("not_judged_since"), held.get("baseline")
        said = said if isinstance(said, dict) else {}
        passed = before.get("passed") if isinstance(before, dict) and not before.get("reused") else None
        # The records are in the project, where anything may write: a run is named only when it looks like one.
        named = {label: since for label in open_still & set(said) if isinstance(since := said[label], str) and _RUN_ID.fullmatch(since)}
        found.update(named)
        open_still -= set(named) | {label for label in (passed if isinstance(passed, list) else []) if isinstance(label, str)}
    return found


def earlier_runs(root: Path, own_run: str = "") -> list[str]:
    """The names of the run folders in ``root`` but ``own_run``, newest first."""
    try:
        return sorted((entry.name for entry in root.iterdir() if _RUN_ID.fullmatch(entry.name) and entry.name != own_run), reverse=True)
    except OSError:
        return []


def keep_for_reuse(folder: Path, key: str, commit: str, passed: list[str]) -> None:
    """Write what a later run on the same commit may reuse into the baseline's ``folder``. Never fails a run."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / REUSE_FILE).write_text(json.dumps({"key": key, "commit": commit, "passed": sorted(passed)}, indent=2), encoding="utf-8")
    except OSError:
        return


def _git(project: Path, *args: str) -> str | None:
    """What ``git`` says in ``project``, or None when it fails. It reads only: no file monitor is started, no index is rewritten."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    try:
        done = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", *args],
            cwd=str(project),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip("\n") if done.returncode == 0 else None
