"""Contracts a run approved whose checks have never all passed, kept outside the contract and the project (#319).

An approval says what done means. It does not say the behaviour was ever delivered, and a contract's file cannot
tell the two apart: `contexer run --yes` approves before the coding agent starts, and a run that is stopped puts
the project's files back and leaves the contract. So a run notes what it approved here, under the per-user folder
(``CONTEXER_HOME``, by default ``~/.contexer``)::

    unproven/<project hash>.json   the contract's id and the content hash that was approved

and the note goes when a replay passes every check of the contract at that hash. A later run does not hold a
contract that is noted here against its change (``graph/engine.py: _others``).

A contract with no note counts as delivered: one written or approved by hand, one from an earlier version, one
from another machine. A note that cannot be read or written is no note, for the same reason: a check that is
replayed needlessly is seen, and one that is left out is not. The merge gate never asks this module what to replay.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

from contexer.config.user import contexer_home, home_dir
from contexer.contract.models import Contract
from contexer.contract.runrecord import project_key

FOLDER = "unproven"


def notes_path(project: Path) -> Path:
    return contexer_home() / FOLDER / f"{project_key(project)}.json"


def note_approval(project: Path, before: Contract) -> None:
    """A run approves ``before``, the contract as it is just before that: note it when it has never passed.

    A contract nobody approved until now has never been built, so it is noted. One that was approved before and
    changed since stays as it was: noted at its new hash when it was noted, and otherwise taken as delivered.
    """
    notes = _read(project)
    if before.approval is not None and notes.get(before.id) != before.approval.sha256:
        return
    notes[before.id] = before.content_hash()
    _write(project, notes)


def note_passed(project: Path, contracts: Iterable[Contract]) -> None:
    """Every check of each of ``contracts`` passed in a replay. Writes nothing when none of them is noted."""
    notes = _read(project)
    passed = [c.id for c in contracts if notes.get(c.id) == c.content_hash()]
    if passed:
        _write(project, {cid: sha for cid, sha in notes.items() if cid not in passed})


def never_passed(project: Path, contracts: Sequence[Contract]) -> list[Contract]:
    """The approved ones of ``contracts`` that a run approved and whose checks have never all passed since."""
    notes = _read(project)
    return [c for c in contracts if c.status == "approved" and notes.get(c.id) == c.content_hash()]


def same_goal(project: Path, contracts: Sequence[Contract], goal: str) -> Contract | None:
    """Of :func:`never_passed`, the one approved last for ``goal``, however the goal is spaced."""
    words = goal.split()
    same = [c for c in never_passed(project, contracts) if c.goal.split() == words]
    return max(same, key=lambda c: c.approval.at if c.approval is not None else "", default=None)


def not_a_promise_line(contracts: Sequence[Contract]) -> str:
    """What a run says once of the contracts it leaves out, and what a person can do about each. '' for none."""
    if not contracts:
        return ""
    one = len(contracts) == 1
    named = ", ".join(c.id for c in contracts)
    which = contracts[0].id if one else "ID"
    return (
        f"{named} {'was' if one else 'were'} approved and never passed, so {'it is' if one else 'they are'} not taken as "
        f"earlier behaviour to keep: {'its' if one else 'their'} checks are not replayed in this run. "
        f"`contexer run --contract {which}` builds {'it' if one else 'one'}, `contexer contract remove {which}` drops {'it' if one else 'one'}."
    )


def _read(project: Path) -> dict[str, str]:
    try:
        noted = json.loads(notes_path(project).read_text(encoding="utf-8"))["contracts"]
        return {str(cid): str(sha) for cid, sha in noted.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write(project: Path, notes: dict[str, str]) -> None:
    path = notes_path(project)
    try:
        home_dir()  # the per-user folder, owner-only when this creates it
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"project": str(Path(project).resolve()), "contracts": notes}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass
