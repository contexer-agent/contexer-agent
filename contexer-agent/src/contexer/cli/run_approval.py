"""Asking a person to approve the checks: the one decision in a run that is theirs alone.

Nothing here approves by accident. Only ``y`` approves; a stray word is asked about again; an edit made in
the editor is shown and asked about, never taken as approval. Checks drafted without seeing the app are
asked about twice, and ``--yes`` records that the app was not seen. Where there is no terminal the callers
approve nothing (``cli/run_cli.py``), and ``--yes`` is recorded as not reviewed by a person. ``--yes`` approves no check
that Contexer itself says no correct app can pass (``contract/kinds.py``), unless ``--approve-anyway`` says so as well.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Sequence
from typing import Any

import typer
from rich.console import Console

from contexer.cli import ask_panel, term
from contexer.cli.term import escape
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.kinds import CannotPass, InShort, in_short, named, none_can_pass, why_none
from contexer.contract.lint import FLAG_LABEL, flag_summary
from contexer.contract.store import not_read
from contexer.look.directions import wrong_with

APPROVE_QUESTION = "Approve these checks as the definition of done?"
# Said before the question about checks that only `--yes` had approved: a run of the same goal, a resume with --pr.
NOBODY_READ_THEM = "They were approved by --yes, so nobody read them. With yes you approve them, in your name."
# Asked after a yes to the first, when no page of the app was read before the checks were drafted.
UNSEEN_QUESTION = "These checks were drafted without seeing the app, so what they name is a guess. Approve them anyway?"

# The same, when the app sent the browser to a step somebody has to finish first (gate/grounding.py: Grounding.held).
ELSEWHERE_QUESTION = "These checks were made from another page than the goal is about. Approve them anyway?"


def read_decision(typed: str) -> tuple[str, str]:
    """What a line typed at the approval prompt means: approve, reject, edit, correction (with its text) or unclear.

    Only ``y`` approves. An empty line is a no. One word that is not a key is nothing at all: a sentence is a
    correction, a slip of the finger is not, and it must not cost a redraft.
    """
    text = typed.strip()
    low = text.lower()
    if low in ("y", "yes"):
        return "approve", ""
    if low in ("n", "no", ""):
        return "reject", ""
    if low in ("e", "edit"):
        return "edit", ""
    if len(text.split()) < 2:
        return "unclear", text
    return "correction", text


def _ask_approval(
    console: Console, *, can_correct: bool = True, again: bool = False, question: str = "", checks: Sequence[str] = ()
) -> tuple[str, str]:
    """Show the keys and ask until the answer is one of them, or a sentence where a sentence can be used.

    ``again``: a run that was built against these checks asks about them again, so only y and n are answers.
    ``question`` is asked where more is approved than checks (``deslop_cli.py``). ``checks``: the lines of the list
    above, to read them check by check in a panel where the terminal can show one (``ask_panel.py``). Its answer is
    a typed line like the prompt's, and is judged here. A console that prints nothing showed no checks: that is a no.
    """
    if console.quiet:
        return "reject", ""
    asked = question or APPROVE_QUESTION
    correct = " · or type what to change" if can_correct and not again else ""
    panel_keys = f"y approve · n do not approve{'' if again else ' · e edit'}{correct}"
    first, keys_said = True, False
    while True:
        typed = ask_panel.ask(console, asked, checks, panel_keys, bell=first) if checks else None
        if typed is None:
            if not keys_said:
                console.print(f"  [dim]y approve · n do not approve{'' if again else ' · e edit the checks in your editor'}{correct}[/]")
            checks, keys_said = (), True
            typed = typer.prompt(asked, default="", show_default=False)
        first = False
        kind, text = read_decision(typed)
        if kind == "unclear":
            console.print(f"  '{escape(text)}' is not one of the keys. Nothing was approved.")
        elif again and kind in ("edit", "correction"):
            console.print("  This run was built against these checks, so they are not changed here. `--resume` with --correct \"...\" changes them.")
        elif kind == "correction" and not can_correct:
            console.print("  No model is set up to redraft the checks from a sentence. `e` opens them in your editor.")
        else:
            return kind, text


def approve_unseen(console: Console, question: str = UNSEEN_QUESTION) -> bool:
    """The second question, for checks drafted without seeing the app. Only ``y`` approves; anything else does not.

    Seen in a real run: checks drafted for an app that had not started were approved 44 seconds later, and two
    repair rounds were spent on a button the app never had.
    """
    if console.quiet:
        return False
    ask_panel.forget_typed()  # a y that was typed before this question is no answer to it
    kind, _ = read_decision(typer.prompt(question, default="", show_default=False))
    if kind != "approve":
        console.print("  Not approved: the second answer was not y.")
    return kind == "approve"


def _from_another_page(contract_id: str, warning: str) -> tuple[str, str]:
    """Why checks made from another page than the goal's stay a draft where nobody reads them, and the way on."""
    return (
        f"--yes does not approve checks that were made from another page than the goal is about. {warning}",
        f"read the checks and correct them, then `contexer contract approve {contract_id}` and `contexer run --contract {contract_id}`.",
    )


def no_app_passes(store: ContractStore, contract_id: str, found: list[CannotPass]) -> tuple[str, str]:
    """Why ``--yes`` does not approve checks no correct app can pass (#317), and the ways on. Each check is named, and why."""
    return (
        f"--yes does not approve checks that cannot pass, and {none_can_pass(found)}. {why_none(found)}",
        f"edit {store.path_for(contract_id)}, then `contexer contract approve {contract_id}` and `contexer run --contract {contract_id}`. "
        "A rule can be wrong, for example about an item that is taken back when the server refuses it: when you have read "
        f"{named([check_id for one in found for check_id in one.checks])} and want "
        "them as they are, run again with --yes --approve-anyway.",
    )


def only_yes_approved(store: ContractStore, contract_id: str, found: list[CannotPass]) -> str:
    """What a run without ``--yes`` says of such checks before it pays for a coding turn. It was asked for them by name, so it goes on."""
    return (
        f"Only --yes approved these checks, and {none_can_pass(found)}. {why_none(found)} The run goes on with them. To change them, stop it "
        f"and edit {store.path_for(contract_id)}, then `contexer contract approve {contract_id}`."
    )


def flagged_in(request: dict[str, Any], store: ContractStore | None) -> InShort:
    """What is flagged in the checks a run asks about. A question that an older version left open has a
    number, which leaves out what is wrong between two checks: its contract says which."""
    found = request.get("flagged")
    if isinstance(found, dict):
        return InShort.model_validate(found)
    if store is None:
        return InShort()
    try:
        return in_short(store.load(str(request.get("contract_id") or "")))
    except ContractError:  # what is asked about is shown all the same, and approving it says what is wrong with the file
        return InShort()


def _not_at_a_terminal(contract_id: str) -> tuple[str, str]:
    """Why nothing was approved where no person can read the checks, and the two ways on."""
    return (
        "this is not a terminal, so nobody read the checks",
        f"read them, then `contexer contract approve {contract_id}`. Or pass --yes: "
        "that approves without a reading and is recorded as not reviewed by a person.",
    )


def _not_shown(contract_id: str) -> tuple[str, str]:
    """Why nothing was approved where the output is JSON: nothing above the question was printed, so nobody read it."""
    return (
        "--json prints no checks to read, so nobody was asked about them",
        f"run the same command without --json to read the checks of {contract_id} and answer. Or add --yes: "
        "that approves without a reading and is recorded as not reviewed by a person.",
    )


def _numbered(console: Console, lines: list[str]) -> None:
    """The checks as a numbered list, each check's steps under it. A correction can name a check by its number."""
    number = 0
    for line in lines:
        if line.startswith(" "):
            # A flag is not dimmed like the steps: it says this check may pass whatever the code does.
            style = "yellow" if line.strip().startswith(FLAG_LABEL.strip()) else "dim"
            console.print(f"      [{style}]{escape(line.strip())}[/]", highlight=False)
        else:
            number += 1
            console.print(f"  [dim]{number:>2}[/]  {escape(line)}", highlight=False)


def say_flagged(console: Console, found: InShort) -> None:
    """Where the decision is made: which of the checks above no correct app can pass, and how many are flagged for less. Nothing for none."""
    summary = flag_summary(found.others, found.together)
    if found.cannot_pass:
        first = none_can_pass(found.cannot_pass)
        term.note(console, "warn", escape(f"{first[0].upper()}{first[1:]}: the flag above says why. A coding turn cannot mend that; e edits the checks."))
    if summary:
        term.note(console, "warn", escape(summary))
    if summary or found.cannot_pass:
        console.print()


def _editor_argv(command: str) -> list[str]:
    """``$VISUAL`` or ``$EDITOR`` as a program and its arguments (``code --wait``). No shell reads it."""
    try:
        parts = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return []
    return [part.strip('"') for part in parts] if os.name == "nt" else parts


def _edit_contract(console: Console, store: ContractStore, contract_id: str) -> Contract | None:
    """Open the contract's file in the person's editor. The edited contract, or None when there is none to show.

    The editor is started as a program with the file as its last argument, and no shell reads the command. It
    is the person's own ``VISUAL`` or ``EDITOR``: a project's .env cannot set either (``config/project.py:
    file_may_set``). What comes back is read like any contract file, and one that is not this contract, or has
    no check that can be run, is put back as it was. An edit never approves: the question is asked again.
    """
    path = store.path_for(contract_id)
    argv = _editor_argv(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "")
    if not argv:
        term.note(
            console,
            "warn",
            f"No editor is set. Set EDITOR (for example to `code --wait`) and press e again, or answer n and edit {escape(str(path))}.",
        )
        return None
    try:
        was = store.load(contract_id)
        before = path.read_bytes()
        subprocess.run([*argv, str(path)], check=False)
    except (ContractError, OSError) as exc:
        term.note(console, "fail", f"The editor `{escape(argv[0])}` was not used: {escape(str(exc))}. Nothing changed.")
        return None
    problem = ""
    edited: Contract | None = None
    try:
        edited = store.load(contract_id)
    except ContractError as exc:
        problem = f"it is not a valid contract ({str(exc).splitlines()[0]})"
    if edited is not None and edited.id != contract_id:
        problem = f"its id changed from '{contract_id}' to '{edited.id}'"
    elif edited is not None and not any(c.check for c in edited.criteria):
        problem = "it has no check that can be run"
    elif edited is not None and edited.restyle is not None and (wrong := wrong_with(edited.restyle)):
        problem = f"the look in it cannot be used: {'; '.join(wrong)}"
    elif edited is not None:
        problem = not_read(edited)
    if problem or edited is None:
        path.write_bytes(before)
        term.note(console, "fail", f"The edit was not kept: {escape(problem)}. The contract was put back as it was.")
        return None
    if edited.content_hash() == was.content_hash():
        console.print("  The editor changed no check.")
        return None
    return edited
