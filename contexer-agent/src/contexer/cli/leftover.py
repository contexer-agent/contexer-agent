"""What a run says about an approved contract that was never built: the one it finds, and the one it leaves (#319)."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from contexer.cli import term
from contexer.cli.gate_cli import print_checklist
from contexer.cli.run_approval import NOBODY_READ_THEM, approve_unseen, say_flagged
from contexer.cli.term import escape
from contexer.contract import Contract, ContractStore
from contexer.contract.kinds import cannot_pass, in_short, none_can_pass
from contexer.contract.store import AUTOMATIC_APPROVAL_UNSEEN, approved_automatically
from contexer.contract.unproven import intent_changed, never_passed, same_goal
from contexer.controller.models import RunOutcome
from contexer.intent.store import IntentStore


def use_leftover(console: Console, store: ContractStore, goal: str, *, yes: bool, ask: bool, anyway: bool = False) -> Contract | None:
    """The approved contract of an earlier run of ``goal`` that never passed, when this run is to build that one.

    With ``--yes`` it is used, so one goal never has two approved contracts. At a terminal its checks are shown
    and the person is asked; checks that ``--yes`` approved were read by nobody, so a yes here approves them in
    the person's name. With neither, nothing is assumed: the run goes on to draft and to ask, as ever. When what
    is written about the goal changed since the approval, the checks are drafted again, and the old contract goes
    when the new one is approved, unless the last commit holds it (``contract/unproven.py: drop_replaced``). So it is with
    ``--yes`` for checks that only ``--yes`` approved and no correct app can pass (#317), unless ``anyway``.
    """
    found = same_goal(store.project_dir, store.readable()[0], goal)
    if found is None or not (yes or ask):
        return None
    if intent_changed(store.project_dir, found, IntentStore(store.project_dir).digest(goal)):
        term.note(
            console,
            "info",
            f"What is written about this goal changed since {escape(found.id)} was approved, and it never passed: its checks are "
            "drafted again, and the new ones take its place once they are approved.",
        )
        return None
    by = found.approval.by if found.approval is not None else ""
    if yes and not anyway and approved_automatically(by) and (never := none_can_pass(cannot_pass(found))):
        term.note(
            console,
            "warn",
            f"{escape(found.id)} was approved for this goal by --yes and never passed, and {escape(never)}: its checks are drafted again, "
            "and the new ones take its place once they are approved.",
        )
        return None
    if yes:
        term.note(
            console,
            "info",
            f"Using the checks of {escape(found.id)}: approved for this goal in an earlier run, and never passed. "
            f"`contexer contract remove {escape(found.id)}` first has new ones drafted.",
        )
        return found
    term.note(console, "info", f"{escape(found.id)} was approved for this goal in an earlier run, and never passed.")
    print_checklist(console, found)
    console.print()
    say_flagged(console, in_short(found))
    unread = approved_automatically(by)
    if unread:
        console.print(f"  {NOBODY_READ_THEM}")
    if not typer.confirm("Build against these checks? With no, new ones are drafted", default=False):
        return None
    if by == AUTOMATIC_APPROVAL_UNSEEN and not approve_unseen(console):
        return None
    return store.approve(found.id) if unread else found


def contract_left(outcome: RunOutcome, contract: Contract | None) -> str:
    """The id of the approved contract that a run which did not succeed leaves in the project, or ''."""
    return contract.id if contract is not None and contract.status == "approved" and outcome.terminal != "succeeded" else ""


def left_line(project: Path, outcome: RunOutcome, contract: Contract | None) -> str:
    """The same as a sentence for the person, with what they can do about it."""
    if contract is None or not contract_left(outcome, contract):
        return ""
    said = f"{contract.id} is approved and still in this project"
    if not never_passed(project, [contract]):
        return f"{said}."
    return (
        f"{said}, and has never passed: a run of the same goal builds against it. "
        f"`contexer contract remove {contract.id}` drops it."
    )
