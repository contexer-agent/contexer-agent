"""What a run says about an approved contract that was never built: the one it finds, and the one it leaves (#319)."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from contexer.cli import term
from contexer.cli.gate_cli import print_checklist
from contexer.cli.term import escape
from contexer.contract import Contract, ContractStore
from contexer.contract.unproven import never_passed, same_goal
from contexer.controller.models import RunOutcome


def use_leftover(console: Console, store: ContractStore, goal: str, *, yes: bool, ask: bool) -> Contract | None:
    """The approved contract of an earlier run of ``goal`` that never passed, when this run is to build that one.

    With ``--yes`` it is used, so one goal never has two approved contracts. At a terminal its checks are shown
    and the person is asked. With neither, nothing is assumed: the run goes on to draft and to ask, as ever.
    """
    found = same_goal(store.project_dir, store.readable()[0], goal)
    if found is None or not (yes or ask):
        return None
    if yes:
        term.note(console, "info", f"Using the checks of {escape(found.id)}: approved for this goal in an earlier run, and never passed.")
        return found
    term.note(console, "info", f"{escape(found.id)} was approved for this goal in an earlier run, and never passed.")
    print_checklist(console, found)
    console.print()
    return found if typer.confirm("Build against these checks? With no, new ones are drafted", default=True) else None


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
