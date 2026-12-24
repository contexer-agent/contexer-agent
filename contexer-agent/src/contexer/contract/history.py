"""The contracts a git commit holds, to see what a change removed or weakened.

An approval is a hash anyone who edits the file can recompute, and a deleted file leaves nothing to compare.
So the gate compares the contracts (and ``contexer.toml``) with the pull request's base, which it fetches when
the checkout has none (``gate/definition.py``), and the stop hook with the last commit: a contract approved
there and gone or no longer approved here is named, never passed over in silence.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from contexer.contract.models import Contract
from contexer.contract.store import ContractStore

# git writes paths as UTF-8 on every system. Python reads a program's output in the system's own code page, which on
# Windows is another: a folder named `José` was then one that does not exist. Bytes that are not UTF-8 stay a path.
_UTF_8: dict[str, Any] = {"text": True, "encoding": "utf-8", "errors": "surrogateescape"}


def git_root(project_dir: str | Path) -> Path | None:
    """The top of the git work tree that holds ``project_dir``; None when it is not in one or git is missing."""
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=Path(project_dir), capture_output=True, timeout=30, **_UTF_8
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(top.stdout.strip()).resolve() if top.returncode == 0 and top.stdout.strip() else None


def has_commit(project_dir: str | Path, ref: str) -> bool:
    """Whether ``ref`` names a commit this checkout holds."""
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=Path(project_dir), capture_output=True, timeout=30, **_UTF_8
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.returncode == 0


def remote_branch(project_dir: str | Path, branch: str, remote: str = "origin") -> str | None:
    """``refs/remotes/<remote>/<branch>`` once this checkout holds it, fetching that one ref when it does not; else None.

    A pull request's checkout in CI is one commit deep and has no ref of its base, so a comparison with the
    base found nothing to read and said nothing. The fetch is of the one branch, one commit deep when the
    checkout is already shallow (a whole clone is not made shallow), with whatever credentials the checkout's
    own git has. Nothing git prints is returned or kept: a remote's address can hold a token.
    """
    root = git_root(project_dir)
    if root is None or not branch or branch.startswith("-") or any(c.isspace() or c in ":^~?*[\\" for c in branch):
        return None
    ref = f"refs/remotes/{remote}/{branch}"
    if has_commit(root, ref):
        return ref
    try:
        shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=root, capture_output=True, timeout=30, **_UTF_8)
        depth = ["--depth=1"] if shallow.stdout.strip() == "true" else []
        subprocess.run(
            ["git", "fetch", "--quiet", "--no-tags", *depth, remote, f"+refs/heads/{branch}:{ref}"],
            cwd=root,
            capture_output=True,
            timeout=300,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),  # never wait on a password prompt nobody sees
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return ref if has_commit(root, ref) else None


def file_at(project_dir: str | Path, ref: str, name: str) -> bytes | None:
    """The bytes of the project's file ``name`` (``contexer.toml``) at ``ref``; None when the commit has no such file."""
    project = Path(project_dir).resolve()
    root = git_root(project)
    if root is None:
        return None
    try:
        path = (project / name).relative_to(root).as_posix()
        shown = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return shown.stdout if shown.returncode == 0 else None


def approved_in_last_commit(project_dir: str | Path, contract_id: str) -> bool:
    """Whether the last commit holds this contract with an approval, or may: what cannot be read counts as a yes."""
    project = Path(project_dir).resolve()
    root = git_root(project)
    if root is None:
        return any((folder / ".git").exists() for folder in (project, *project.parents))

    def git(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=30)

    try:
        head = git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        if head.returncode:
            return head.returncode != 1  # 1: there is no commit yet; anything else: git could not tell
        path = ContractStore(project).path_for(contract_id).relative_to(root).as_posix()
        listed = git("ls-tree", "--name-only", "HEAD", "--", path)
        if listed.returncode == 0 and not listed.stdout.strip():
            return False
        shown = git("show", f"HEAD:{path}")
        return shown.returncode != 0 or bool(json.loads(shown.stdout.decode("utf-8-sig")).get("approval"))
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return True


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

