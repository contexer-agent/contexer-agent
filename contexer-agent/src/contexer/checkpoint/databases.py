"""Which local databases the coding turns changed since a snapshot: what ``contexer restore`` has to say (#373).

No snapshot holds a local database, so a restore leaves it as it is. Each run therefore writes down what the
databases of its project are as every coding turn begins and as it has ended, one JSON object a line::

    databases/<project hash>/<run id>.jsonl

It is under the per-user folder, beside the run records and for their reason (``contract/runrecord.py``): a coding
agent works in the project. Contexer's own checks write to a database too, through the app. That happens between
two turns and is not counted.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path
from typing import NamedTuple

from contexer.checkpoint.outside import changed, databases, fingerprint
from contexer.checkpoint.sqlitefile import same
from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import project_key

# Paths a sentence names, and how much of each; the rest are counted.
_MAX_NAMED = 6
_MAX_NAME = 100


class _Record(NamedTuple):
    run: str
    at: float
    began: int | None  # the number of the coding turn that began then; None when one ended
    found: dict[str, str]


def folder(project: Path) -> Path:
    return contexer_home() / "databases" / project_key(project)


def keep(project: Path, run_id: str, found: dict[str, str], *, began: int | None = None) -> None:
    """Write down the databases of the fingerprint ``found``, as coding turn ``began`` begins or as one ended.

    A record that cannot be written costs a sentence after a restore, never the run.
    """
    with contextlib.suppress(OSError):
        home_dir()  # the per-user folder, owner-only when this creates it
        folder(project).mkdir(parents=True, exist_ok=True)
        with (folder(project) / f"{run_id}.jsonl").open("a", encoding="utf-8") as kept:
            kept.write(json.dumps({"at": time.time(), "began": began, "found": databases(found)}) + "\n")


def forget(project: Path, run_id: str) -> None:
    """Remove the record of a run whose snapshots are gone."""
    with contextlib.suppress(OSError):
        (folder(project) / f"{run_id}.jsonl").unlink(missing_ok=True)


def changed_since(project: Path, run_id: str, attempt: int | None, taken: float) -> list[str]:
    """The databases that coding turns changed since a snapshot of ``run_id`` and that are not as they were then.

    The snapshot is the one after ``attempt`` (0: before the first turn), or else the one ``taken`` at that time.
    A turn's end is the next thing any run wrote down, so a turn that was killed is compared with what the next
    one found, and the last one with what is there now.
    """
    kept = _records(project)
    if not kept:
        return []
    now = databases(fingerprint(project, packages=False))
    first: dict[str, str | None] = {}  # each database a turn changed, as the first of those turns found it
    for record, following in zip(kept, [*(later.found for later in kept[1:]), now], strict=True):
        if record.began is None:
            continue
        if record.began > attempt if attempt is not None and record.run == run_id else record.at >= taken:
            for path in changed(record.found, following):
                first.setdefault(path, record.found.get(path))
    return sorted(path for path, was in first.items() if not same(was, now.get(path)))


def named(paths: list[str]) -> str:
    """``paths`` in a sentence: in quotes, for a file can be called anything, cut, and the first of them only."""
    said = [f'"{path[:_MAX_NAME]}{"…" if len(path) > _MAX_NAME else ""}"' for path in (path.replace('"', "'") for path in paths[:_MAX_NAMED])]
    return ", ".join(said) + (f" and {len(paths) - _MAX_NAMED} more" if len(paths) > _MAX_NAMED else "")


def _records(project: Path) -> list[_Record]:
    """What every run of this project wrote down, oldest first."""
    kept: list[_Record] = []
    for path in folder(project).glob("*.jsonl"):
        with contextlib.suppress(OSError):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):  # half a line: a killed run
                    said = json.loads(line)
                    began = None if said["began"] is None else int(said["began"])
                    kept.append(_Record(path.stem, float(said["at"]), began, {str(k): str(v) for k, v in said["found"].items()}))
    return sorted(kept, key=lambda record: record.at)
