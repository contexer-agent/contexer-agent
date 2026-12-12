"""Checks that pass whatever the code does, found by reading the check.

A check is proof only if it could have failed. Seen in a live run, four of eight drafted checks could not:
one typed into a box, cleared it and expected the box to be empty; one selected three sort orders and
expected the last to be selected; one pressed a chip twice and expected it not to be pressed; one typed a
filter, pressed "Clear filters" and expected the box to be empty, and never looked at the empty state it was
written for. They were shown for approval like any other check.

Whether a check has one of these shapes is a question about its steps and its expectations, so code answers
it and no model is asked. A flag is said beside the check wherever checks are read before approval. It does
not block: a person may know that reading a field back is the point. The rule is narrow on purpose, and a
check that reads anything else its steps could change gets no flag. Neither does a field the app empties
(type a task, press Enter, expect the box to be empty: that fails when the app does not clear it), nor a
page load that expects no errors under a description that says just that (``coverage.py`` calls it an
honest smoke check, and takes out the ones whose description claims more).
"""

from __future__ import annotations

import re

from contexer.contract.coverage import about_loading_or_errors, smoke_check
from contexer.contract.models import Contract
from contexer.verification.checks import Check, Expectation, Step

READS_BACK = "it only reads back what its own steps typed or selected, so it passes whatever the app does with that"
UNDONE = "its steps put the control back as it began and it reads only that control, so nothing the steps did in between is looked at"
ONLY_NO_ERRORS = "it expects only that nothing errors, so it passes whatever the page shows"

# The states a press switches on and a second press switches off.
_TOGGLE_ATTRIBUTES = {"aria-pressed", "aria-checked", "aria-expanded", "aria-selected", "data-state"}
_PRESSES = {"click", "check", "uncheck"}
# A control whose own name says it puts things back: pressing it after typing is the release of the press.
_PUTS_BACK = re.compile(r"\b(clear|reset|undo)\b", re.IGNORECASE)
# How a flag line starts wherever a check is described, in the column of `do:` and `expect:`.
FLAG_LABEL = "flag:   "


def check_flags(check: Check, description: str = "") -> list[str]:
    """Why ``check`` may pass whatever the code does; empty when it reads anything its steps could change.

    ``description`` is what the check is said to prove. A bare page load that expects no errors is not
    flagged under a description that claims only that.

    ``no_errors`` reads nothing of what a goal describes, so it is left out before the others are looked at:
    every expectation that is left must be one of the shapes for the check to be flagged.
    """
    reads = [e for e in check.expect if e.kind != "no_errors"]
    if not reads:
        honest = smoke_check(check) and bool(description.strip()) and about_loading_or_errors(description)
        return [] if honest else [ONLY_NO_ERRORS]
    if all(_reads_back(check.steps, e) for e in reads):
        return [READS_BACK]
    if all(_reads_back(check.steps, e) or _undone(check.steps, e) for e in reads):
        return [UNDONE]
    return []


def _reads_back(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` holds for the very text the last ``fill`` or ``select`` on its target gave."""
    if expectation.kind not in ("value", "text") or expectation.changed is not None:
        return False
    given = [s.value for s in steps if s.action in ("fill", "select") and s.target == expectation.target]
    return bool(given) and given[-1] is not None and expectation.compare(given[-1])


def _undone(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` reads a control the steps changed and put back themselves.

    Pressed an even number of times and asked for its state; or typed into, then a control named for clearing
    is pressed, and the field is expected to be empty. A field the app empties on its own is not this.
    """
    on_target = [s for s in steps if s.target is not None and s.target == expectation.target]
    state = expectation.kind in ("checked", "unchecked") or (
        expectation.kind == "attribute" and (expectation.attribute or "").lower() in _TOGGLE_ATTRIBUTES
    )
    if state:
        presses = sum(1 for s in on_target if s.action in _PRESSES)
        return presses >= 2 and presses % 2 == 0
    typed = [n for n, s in enumerate(steps) if s.action == "fill" and s.target == expectation.target and (s.value or "").strip()]
    if expectation.kind != "value" or not typed:
        return False
    put_back = any(s.action == "click" and _PUTS_BACK.search(_name(s)) for s in steps[typed[-1] + 1 :])
    expects_empty = expectation.equals is not None and not expectation.equals.strip()
    only_that = expectation.contains is None and expectation.matches is None and expectation.changed is None
    return put_back and expects_empty and only_that


def _name(step: Step) -> str:
    """What the control a step acts on is called, by whichever way the step finds it."""
    target = step.target
    if target is None:
        return ""
    return " ".join(str(v) for v in (target.name, target.text, target.label, target.test_id) if v)


def contract_flags(contract: Contract) -> dict[str, list[str]]:
    """The flagged checks of ``contract``: criterion id -> its flags. A check with none is not in it."""
    found = {c.id: check_flags(c.check, c.description) for c in contract.criteria if c.check is not None}
    return {criterion: flags for criterion, flags in found.items() if flags}


def flagged_lines(contract: Contract) -> list[str]:
    """``Contract.describe_lines`` with each flag on a ``flag:`` line under the check it is about."""
    lines: list[str] = []
    for criterion in contract.criteria:
        lines.append(f"[{criterion.id}] {criterion.description} ({'check' if criterion.check else 'judged'})")
        if criterion.check is not None:
            lines.extend(f"    {line}" for line in criterion.check.describe_lines())
            lines.extend(f"    {FLAG_LABEL}{flag}" for flag in check_flags(criterion.check, criterion.description))
    return lines


def flag_summary(count: int) -> str:
    """What is said where the decision is made, when ``count`` checks are flagged; '' for none."""
    if count <= 0:
        return ""
    which = "1 check is flagged" if count == 1 else f"{count} checks are flagged"
    return f"{which} above: it may prove less than it says. Approving approves the checks as they are; e edits them."
