"""Contracts whose checks were approved and have never all passed, kept outside the contract and the project (#319).

An approval says what done means. It does not say the behaviour was ever delivered, and a contract's file cannot
tell the two apart: `contexer run --yes` approves before the coding agent starts, and a run that is stopped puts
the project's files back and leaves the contract. So the first approval of a contract, in a run or with
`contexer contract approve`, leaves a note under the per-user folder (``CONTEXER_HOME``, by default ``~/.contexer``)::

    unproven/<project hash>/<contract id>.json   the content hash that was approved, and a hash of what was
                                                 written about the goal then

and the note goes when a replay passes every check of the contract at that hash. A later run does not hold a
contract that is noted here against its change (``graph/engine.py: _others``).

A contract with no note counts as delivered, and every doubt ends there: a check that is replayed needlessly is
seen, and one that is left out is not. One contract is one file, so two programs at work in a project cannot write
over each other's notes, and a note that cannot be read or written is no note. The one failure on the other side,
a pass whose note cannot be removed, is said to the person.

Notes are of one machine and one project folder: a clone, a moved folder and a CI job have none, so every approved
contract is an earlier one there. This is not a guard. A program that runs as the user, the coding agent's code
too, could write a note and have a later run leave a contract out. The merge gate reads no note and replays every
approved contract, so what such a run broke is still caught there.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from contexer.config.user import contexer_home, home_dir
from contexer.contract.history import approved_in_last_commit
from contexer.contract.models import Contract
from contexer.contract.runrecord import project_key
from contexer.contract.store import ContractError, ContractStore

FOLDER = "unproven"
# A virus scanner or another reader can hold a file for a moment on Windows: how often, and how far apart in seconds.
TRIES, WAIT = 5, 0.05


def note_path(project: Path, contract_id: str) -> Path:
    return contexer_home() / FOLDER / project_key(project) / f"{contract_id}.json"


def note_approval(project: Path, before: Contract, intent: str = "") -> None:
    """``before``, the contract as it is just before its approval: note it when it has never passed.

    A contract nobody approved until now has never been built, so it is noted. One that was approved before and
    changed since stays as it was: noted at its new hash when it was noted, and otherwise taken as delivered.
    ``intent`` is what is written about its goal now (``IntentStore.digest``), for :func:`intent_changed`.
    """
    if before.approval is not None and _noted(project, before.id) != before.approval.sha256:
        return
    path = note_path(project, before.id)  # and no note at all when it cannot be written: a note never ends a run
    note = {"project": str(Path(project).resolve()), "contract": before.id, "sha256": before.content_hash(), "intent": intent}
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        home_dir()  # the per-user folder, owner-only when this creates it
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(note, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        _again(lambda: os.replace(temporary, path))
    except OSError:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def note_passed(project: Path, contracts: Iterable[Contract]) -> str:
    """Every check of each of ``contracts`` passed in a replay. What to say when that could not be recorded, else ''."""
    kept: list[str] = []
    for contract in contracts:
        if _noted(project, contract.id) != contract.content_hash():
            continue
        path = note_path(project, contract.id)
        try:
            _again(lambda path=path: path.unlink(missing_ok=True))
        except OSError:
            kept.append(f"every check of {contract.id} passed and that could not be recorded: until {path} is deleted, later runs do not replay it")
    said = "; ".join(kept)
    return f"{said[0].upper()}{said[1:]}." if said else ""


def never_passed(project: Path, contracts: Sequence[Contract]) -> list[Contract]:
    """The approved ones of ``contracts`` that a run approved and whose checks have never all passed since."""
    return [c for c in contracts if c.status == "approved" and _noted(project, c.id) == c.content_hash()]


def same_goal(project: Path, contracts: Sequence[Contract], goal: str) -> Contract | None:
    """Of :func:`never_passed`, the one approved last for ``goal``, however the goal is spaced."""
    return max(_of_goal(project, contracts, goal), key=lambda c: c.approval.at if c.approval is not None else "", default=None)


def intent_changed(project: Path, contract: Contract, intent: str) -> bool:
    """Whether what is written about the goal of a noted contract is not what it was at its approval."""
    return _read(project, contract.id).get("intent", "") != intent


def drop_replaced(store: ContractStore, contract: Contract) -> list[str]:
    """``contract`` was approved in a run: remove the others of its goal that never passed. What to say about each.

    Call it after the approval is written: a program stopped in between then leaves two approved contracts, not
    none. One the last commit holds approved, or may, is never removed: git would show it as deleted, and the stop
    hook and the merge gate report an approved contract that is gone. That one is named, and is the person's to remove.
    """
    said: list[str] = []
    for old in _others_of_goal(store, contract):
        if not approved_in_last_commit(store.project_dir, old.id):
            try:
                store.remove(old.id)
            except (OSError, ContractError):
                pass  # named below
            else:
                said.append(f"{contract.id} replaces {old.id}, approved for the same goal and never passed: {old.id} was removed.")
                with contextlib.suppress(OSError):  # a note of a contract that is gone says nothing
                    note_path(store.project_dir, old.id).unlink(missing_ok=True)
                continue
        said.append(_still_there(old))
    return said


def left_beside(store: ContractStore, contract: Contract) -> list[str]:
    """What to say after an approval by hand, which removes nothing: each other contract of the goal that never passed."""
    return [_still_there(old) for old in _others_of_goal(store, contract)]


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


def _still_there(old: Contract) -> str:
    return (
        f"{old.id}, approved for the same goal and never passed, is still approved in this project, and the merge gate "
        f"replays it. `contexer contract remove {old.id}` drops it."
    )


def _others_of_goal(store: ContractStore, contract: Contract) -> list[Contract]:
    return _of_goal(store.project_dir, [c for c in store.readable()[0] if c.id != contract.id], contract.goal)


def _of_goal(project: Path, contracts: Sequence[Contract], goal: str) -> list[Contract]:
    words = goal.split()
    return [c for c in never_passed(project, contracts) if c.goal.split() == words]


def _noted(project: Path, contract_id: str) -> str:
    return _read(project, contract_id).get("sha256", "")


def _read(project: Path, contract_id: str) -> dict[str, str]:
    try:
        note = json.loads(note_path(project, contract_id).read_text(encoding="utf-8"))
        return {str(key): str(value) for key, value in note.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def _again(act: Callable[[], object]) -> None:
    for left in range(TRIES - 1, -1, -1):
        try:
            act()
            return
        except OSError:
            if not left:
                raise
            time.sleep(WAIT)
