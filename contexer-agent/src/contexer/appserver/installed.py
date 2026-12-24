"""Whether the packages in ``node_modules`` are the ones the project's package files ask for.

A start used to install only when ``node_modules`` was missing. A run installs too when a coding turn changed a package
file, but a run can end between the change and the install, or while it holds the code as it was found with that code's
packages (``graph/found_code.py``). The next start then ran the new files with the old packages.

So each install is noted in ``.contexer/installed.json``: what the package files asked for, and whether it was done. The
note says nothing once somebody else has installed: every package manager here but bun writes a record of its own into
``node_modules``, and one that changed since the note is newer than it. With no note a start does as it always did.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
from typing import Any

# The files that say which packages there are: a change to one asks for an install.
DEPENDENCY_FILES = {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"}

NOTE = Path(".contexer") / "installed.json"

# What of package.json an install reads. A script or a version that changed asks for none.
_ASKS_FOR = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
    "overrides",
    "resolutions",
    "workspaces",
    "pnpm",
    "packageManager",
)
# What npm, pnpm and yarn write into node_modules when they are done.
_RECORDS = (".package-lock.json", ".modules.yaml", ".yarn-integrity", ".yarn-state.yml")


def install_due(project: Path) -> bool:
    """Whether a start has to install first: nothing is there, an install was cut off, or it was for other package files."""
    if not (project / "node_modules").is_dir():
        return True
    try:
        note = json.loads((project / NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    files, records = (note.get("files"), note.get("records")) if isinstance(note, dict) else (None, None)
    if not isinstance(files, dict) or not isinstance(records, dict):
        return False
    if any(records.get(name) != at for name, at in _records(project).items()):
        return False  # somebody installed since
    # A lock file that only one of the two has is no other package: an install may write one, and a snapshot may lack it.
    return note.get("done") is not True or any(name in files and files[name] != digest for name, digest in _asked_for(project).items())


def note_install(project: Path, *, done: bool) -> None:
    """Note an install that begins (``done=False``) or that worked. A note that cannot be written never fails a start."""
    from contexer.contract.store import ContractError, ensure_contexer_dir  # both import what imports this package
    from contexer.evidence.rundir import write_whole

    note = {"done": done, "files": _asked_for(project), "records": _records(project)}
    with contextlib.suppress(OSError, ContractError):
        ensure_contexer_dir(project)
        write_whole(project / NOTE, json.dumps(note, indent=2, sort_keys=True))


def _asked_for(project: Path) -> dict[str, str]:
    """Each package file in the project's root -> a digest of what it asks for."""
    found: dict[str, str] = {}
    for name in sorted(DEPENDENCY_FILES):
        try:
            held = (project / name).read_bytes()
        except OSError:
            continue
        if name == "package.json":
            held = _asks_for(held)
        found[name] = hashlib.sha256(held).hexdigest()
    return found


def _asks_for(package_json: bytes) -> bytes:
    try:
        held: Any = json.loads(package_json)
    except ValueError:
        return package_json
    if not isinstance(held, dict):
        return package_json
    return json.dumps({key: held[key] for key in _ASKS_FOR if held.get(key)}, sort_keys=True).encode()


def _records(project: Path) -> dict[str, int]:
    """Each record a package manager left in ``node_modules`` -> when it was written."""
    found: dict[str, int] = {}
    for name in _RECORDS:
        with contextlib.suppress(OSError):
            found[name] = (project / "node_modules" / name).stat().st_mtime_ns
    return found
