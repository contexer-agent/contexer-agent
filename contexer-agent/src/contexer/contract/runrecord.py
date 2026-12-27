"""What a run's person approved and what was there when it began, kept where its coding agent does not work: outside the project.

A run folder is in the project, and the coding agent's code runs there as the person, so the contract, its
approval and the run's checkpoint can all be rewritten while a run is stopped. A resume that compared the
project's files only with the checkpoint beside them would take a weakened contract as approved (issue 225).

So each run also keeps, under the per-user folder (``CONTEXER_HOME``, by default ``~/.contexer``)::

    runs/<project hash>/<run id>.json   the contract's id, every content hash a person approved in the run,
                                        the digest of the files that define done, the digest of each
                                        measurement of how the pages look, and the commit the run began on
                                        with the paths git ignored then (``checkpoint/ignored.py``) and what
                                        the run's first snapshot left out (``checkpoint/shadow.py: begin``)

written when the run starts, when its checks are approved, when Contexer itself rewrites those files and when
the pages were measured. A resume is refused when the project's copies of what was approved disagree with it
(``graph/engine.py: _prepare_resume``), and it takes no measurement that disagrees (``graph/look.py: _looks``). When
the run has finished, only where it began is kept, for `contexer restore`; `contexer runs prune` removes that with the run.

This is defence in depth, not a sandbox: the agent's code runs as the same user and could write this folder
too. It has to know to, and a project's ``.env`` cannot move it (``config/project.py`` refuses
``CONTEXER_HOME``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from contexer.config.user import contexer_home, home_dir

RECORDS_DIR = "runs"
# A run id is a name (`evidence/rundir.py`: `%Y%m%d-%H%M%S-<4 hex>`), never a path.
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


class RecordError(Exception):
    """A run's record outside the project is there and cannot be read."""


@dataclass
class RunRecord:
    contract_id: str = ""
    # Every content hash a person approved in this run, oldest first (a correction can approve new checks).
    approved: list[str] = field(default_factory=list)
    # The digest of the files that define done, as Contexer last wrote or accepted them.
    guard: dict[str, str] = field(default_factory=dict)
    # The digest of what was measured of the pages, by the file it was written to in the run folder.
    looks: dict[str, str] = field(default_factory=dict)
    # The commit the checkout was on before any agent ran, and what git ignored then. '' for a run of 0.11.1 or earlier.
    start: str = ""
    ignored: list[str] = field(default_factory=list)
    # The files that were in the checkout then and not in git. None: nobody noted it.
    untracked: list[str] | None = None
    # What was in the project and not in the run's first snapshot, and where its junctions led. None: nobody noted it.
    left_out: list[str] | None = None
    links: dict[str, str] = field(default_factory=dict)


def project_key(project: Path) -> str:
    """The folder name for one project: a hash of its resolved path, the same for every spelling of it."""
    resolved = os.path.normcase(str(Path(project).resolve()))
    return hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]


def record_path(project: Path, run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id):
        raise ValueError(f"'{run_id}' is not a run id")
    return contexer_home() / RECORDS_DIR / project_key(project) / f"{run_id}.json"


def read_record(project: Path, run_id: str) -> RunRecord | None:
    """The record of ``run_id``, or None when there is none. One that cannot be read raises :class:`RecordError`."""
    path = record_path(project, run_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        approved = data.get("approved") or []
        guard, looks = data.get("guard") or {}, data.get("looks") or {}
        ignored = data.get("ignored") or []
        untracked, left_out, links = data.get("untracked"), data.get("left_out"), data.get("links") or {}
        lists, tables = (approved, ignored, untracked or [], left_out or []), (guard, looks, links)
        if not all(isinstance(value, list) for value in lists) or not all(isinstance(value, dict) for value in tables):
            raise ValueError("unexpected shape")
        return RunRecord(
            contract_id=str(data.get("contract_id") or ""),
            approved=[str(h) for h in approved],
            guard={str(k): str(v) for k, v in guard.items()},
            looks={str(k): str(v) for k, v in looks.items()},
            start=str(data.get("start") or ""),
            ignored=[str(path) for path in ignored],
            untracked=None if untracked is None else [str(path) for path in untracked],
            left_out=None if left_out is None else [str(path) for path in left_out],
            links={str(path): str(target) for path, target in links.items()},
        )
    except (OSError, ValueError, AttributeError) as exc:
        raise RecordError(f"{path} cannot be read ({type(exc).__name__})") from exc


def keep_start(
    project: Path, run_id: str, start: str, ignored: list[str], untracked: list[str] | None = None,
    left_out: list[str] | None = None, links: dict[str, str] | None = None,
) -> None:  # fmt: skip
    """Note where the run began, before any agent runs. Raises OSError when the record cannot be written."""
    record = _current(project, run_id)
    record.start, record.ignored, record.untracked, record.left_out, record.links = start, ignored, untracked, left_out, links or {}
    _write(project, run_id, record)


def keep_guard(project: Path, run_id: str, guard: dict[str, str]) -> None:
    """Note the files that define done as they are now. Raises OSError when the record cannot be written."""
    record = _current(project, run_id)
    record.guard = dict(guard)
    _write(project, run_id, record)


def keep_look(project: Path, run_id: str, file: str, digest: str) -> None:
    """Note what this run measured and writes to ``file`` of its folder. Raises OSError when the record cannot be written."""
    record = _current(project, run_id)
    record.looks[file] = digest
    _write(project, run_id, record)


def keep_approval(project: Path, run_id: str, contract_id: str, content_hash: str) -> None:
    """Note that a person approved ``content_hash`` of ``contract_id`` in this run. Raises OSError on a failed write."""
    record = _current(project, run_id)
    record.contract_id = contract_id
    if content_hash and content_hash not in record.approved:
        record.approved.append(content_hash)
    _write(project, run_id, record)


def finish(project: Path, run_id: str) -> None:
    """Drop what only a resume reads: a finished run is never resumed. Where it began is still asked for by a restore."""
    try:
        began = read_record(project, run_id)
        if began is not None and began.left_out is not None:
            _write(project, run_id, RunRecord(start=began.start, ignored=began.ignored, left_out=began.left_out, links=began.links))
            return
    except (OSError, RecordError):
        pass
    forget(project, run_id)


def forget(project: Path, run_id: str) -> None:
    """Remove the record of a run whose snapshots are gone."""
    try:
        record_path(project, run_id).unlink(missing_ok=True)
    except OSError:
        pass


def _current(project: Path, run_id: str) -> RunRecord:
    try:
        return read_record(project, run_id) or RunRecord()
    except RecordError:
        # Written over with what this process knows; whatever it held is not trusted by a resume either way.
        return RunRecord()


def _write(project: Path, run_id: str, record: RunRecord) -> None:
    path = record_path(project, run_id)
    home_dir()  # the per-user folder, owner-only when this creates it
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(
        {"project": str(Path(project).resolve()), "run_id": run_id, "contract_id": record.contract_id,
         "approved": record.approved, "guard": record.guard, "looks": record.looks, "start": record.start, "ignored": record.ignored,
         "untracked": record.untracked, "left_out": record.left_out, "links": record.links},
        indent=2,
        sort_keys=True,
    )
    temporary = path.with_suffix(".tmp")
    temporary.write_text(body + "\n", encoding="utf-8")
    os.replace(temporary, path)
