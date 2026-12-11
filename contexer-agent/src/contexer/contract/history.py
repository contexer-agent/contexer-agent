"""The contracts a git commit holds, to see what a change removed or weakened.

An approval is a hash anyone who edits the file can recompute, and a deleted file leaves nothing to compare.
So the gate compares the contracts with the pull request's base, and the stop hook with the last commit: a
contract approved there and gone or no longer approved here is named, never passed over in silence.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from contexer.contract.models import Contract
from contexer.contract.store import ContractStore


def git_root(project_dir: str | Path) -> Path | None:
    """The top of the git work tree that holds ``project_dir``; None when it is not in one or git is missing."""
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=Path(project_dir), capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(top.stdout.strip()).resolve() if top.returncode == 0 and top.stdout.strip() else None


def contracts_at(project_dir: str | Path, ref: str) -> dict[str, Contract]:
    """The readable contracts in the project's contracts folder at ``ref``, by file name (``todo-basics.json``).

    Empty when the project is not in git, ``ref`` does not exist or has no such folder. A file that cannot be
    read as a contract is left out: what it held cannot be named.
    """
    project = Path(project_dir).resolve()
    root = git_root(project)
    if root is None:
        return {}
    try:
        folder = ContractStore(project).root.resolve().relative_to(root).as_posix()
        listed = subprocess.run(
            ["git", "ls-tree", "--name-only", f"{ref}:{folder}"], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if listed.returncode != 0:
        return {}
    found: dict[str, Contract] = {}
    for name in sorted(n.strip() for n in listed.stdout.splitlines()):
        if not name.endswith(".json"):
            continue
        try:
            shown = subprocess.run(
                ["git", "show", f"{ref}:{folder}/{name}"], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30
            )
            if shown.returncode != 0:
                continue
            found[name] = Contract.model_validate(json.loads(shown.stdout))
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    return found


def approved_and_gone(project_dir: str | Path, ref: str) -> list[Contract]:
    """The contracts approved at ``ref`` whose file the project no longer has."""
    store = ContractStore(project_dir)
    return [c for name, c in contracts_at(project_dir, ref).items() if c.status == "approved" and not (store.root / name).exists()]
