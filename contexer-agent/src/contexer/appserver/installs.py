"""An install that was cut off, noted so that the next start makes it again (#360).

A package manager writes into ``node_modules`` from its first second, and a start installs only when that folder is
missing. So whatever ended an install half way (Ctrl+C, its time limit, a kill, a power cut) left a folder the next
run took for a complete one. An install is noted before it starts, and the note goes when the package manager ended
by itself, whatever it said: an install that fails each time, over a ``prepare`` script say, must not hold back an
app that runs without it.

The note is a small file in Contexer's per-user folder (``CONTEXER_HOME``) and never in the project, where it could
be committed. One that cannot be written changes nothing: the start then goes by the folder alone.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import project_key

INSTALLS_DIR = "installs"


@contextmanager
def noted(project: Path) -> Iterator[None]:
    """Around the install itself: a note that it runs, and how it left ``node_modules`` when it was cut off."""
    _write(project, "")
    try:
        yield
    except OSError:  # the package manager could not be started: nothing was written
        _remove(project)
        raise
    except BaseException:
        _write(project, _modules(project))
        raise
    _remove(project)


def was_cut_off(project: Path) -> bool:
    """Whether the last install Contexer made here was cut off, and nobody has installed since."""
    try:
        left = _note(project).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False
    if left and left != _modules(project):  # Contexer's own command may hang here: a person's install counts
        _remove(project)
        return False
    return True


def _modules(project: Path) -> str:
    """``node_modules`` as it is now, by the time its entries last changed: an install adds or replaces some."""
    try:
        return str((project / "node_modules").stat().st_mtime_ns)
    except OSError:
        return "missing"


def _note(project: Path) -> Path:
    return contexer_home() / INSTALLS_DIR / project_key(project)


def _write(project: Path, left: str) -> None:
    try:
        home_dir()
        _note(project).parent.mkdir(exist_ok=True)
        _note(project).write_text(left, encoding="utf-8")
    except OSError:
        pass


def _remove(project: Path) -> None:
    try:
        _note(project).unlink(missing_ok=True)
    except OSError:
        pass
