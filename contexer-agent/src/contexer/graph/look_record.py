"""What a run measured of the pages, written into its folder, and whether what lies there is still that.

The run folder is in the project, where the coding agent works. A "before" with the change's own faults in it would excuse
them. So the digest of each ``look.json`` is noted outside of the project, and a file that is not the one that was measured
is not used (``contract/runrecord.py`` says what that is worth):

* for a run that is resumed, in its record;
* for a later run that takes the passes of its earlier checks from this one (#261, ``baseline_reuse.py``) and with them how
  the pages looked after those checks, under the per-user folder (``CONTEXER_HOME``).

How the pages look today is measured in every run. To take that from an earlier run was tried: what an app shows is in its
data too, and neither the files nor an ``[app] reset`` say all of that.
"""

from __future__ import annotations

import hashlib
import re
from contextlib import suppress
from pathlib import Path

from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import RecordError, keep_look, project_key, read_record
from contexer.evidence.rundir import write_whole
from contexer.graph.baseline_reuse import MAX_RUNS
from contexer.graph.context import RunContext
from contexer.graph.facts import BASELINE_DIR
from contexer.look.models import Looks

NOTES_DIR = "looks"
_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")


def note_measured(ctx: RunContext, looks: Looks) -> None:
    """Note the digest of how the project looked when this run found it, for :func:`measured_in`. Never fails a run."""
    try:
        home_dir()
        folder = _notes(ctx.project)
        folder.mkdir(parents=True, exist_ok=True)
        write_whole(folder / f"{ctx.run.run_id}.txt", _digest(text_of(looks).encode("utf-8")))
        for old in sorted(folder.glob("*.txt"), reverse=True)[MAX_RUNS:]:  # no run takes anything from an older one
            old.unlink(missing_ok=True)
    except OSError:
        return


def measured_in(ctx: RunContext, run: str, file: str) -> Looks | None:
    """How the project looked when ``run`` found it (``file`` in its baseline), for a run that takes its earlier checks from that one (#261).

    None when nobody noted what that run measured, or its file is another one now.
    """
    if not _RUN_ID.fullmatch(run):
        return None
    try:
        digest = (_notes(ctx.project) / f"{run}.txt").read_text(encoding="utf-8")
        return _read(ctx.run.path.parent / run / BASELINE_DIR / file, digest)
    except (OSError, ValueError):
        return None


def write_noted(ctx: RunContext, name: str, looks: Looks) -> None:
    """Write ``looks`` to ``name`` in the run folder, for :func:`read_noted`. Never fails a run: this process has them in memory.

    The digest comes first. The coding agent can stop the write, and what lies there is then not what was noted.
    """
    text = text_of(looks)
    with suppress(OSError, ValueError):
        keep_look(ctx.project, ctx.run.run_id, name, _digest(text.encode("utf-8")))
    with suppress(OSError):
        (ctx.run.path / name).parent.mkdir(parents=True, exist_ok=True)
        write_whole(ctx.run.path / name, text)


def read_noted(ctx: RunContext, name: str) -> Looks | None:
    """The looks in ``name`` of the run folder, for a run that is resumed. None when they are not what this run measured."""
    try:
        record = read_record(ctx.project, ctx.run.run_id)
        return _read(ctx.run.path / name, record.looks.get(name)) if record is not None else None
    except (OSError, ValueError, RecordError):
        return None


def text_of(looks: Looks) -> str:
    """``looks`` as they are written into a run folder."""
    return looks.model_dump_json(indent=1)


def _read(file: Path, digest: object) -> Looks | None:
    """The looks in ``file`` when they are those with this ``digest``. A line may end in the way of the system it was written on."""
    written = file.read_bytes().replace(b"\r\n", b"\n")
    return Looks.model_validate_json(written) if _digest(written) == digest else None


def _notes(project: Path) -> Path:
    return contexer_home() / NOTES_DIR / project_key(project)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
