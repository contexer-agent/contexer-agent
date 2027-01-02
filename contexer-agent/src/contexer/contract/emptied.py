"""A goal that says what emptying a field does, and checks that never empty it (#655).

"Clearing the instructions removes them from the list." None of six drafted checks touched that field, and nobody was
told. A form that leaves an empty field out of what it sends keeps the old text, and passes all the others.

Only a sentence that names a field and what goes with its text counts. A list, a search or a cart that is cleared is no
field, and a "Clear" that is a control of its own is pressed and not typed: nothing is said of them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.filters import ACROSS, Gap
from contexer.verification.checks import Check, Expectation, Step

NOT_EMPTIED = "nothing checks what clearing"
_A = r"(?:the|its|their|a|an|that|this)"
_FIELD = r"(?P<field>[\w'’-]{2,30}(?:\s+[\w'’-]{1,30}){0,3}?)"
_GOES = r"(?:removes?|hides?|deletes?|drops?|takes?\s+(?:it|them|that|the)\b)"
_IS_GONE = r"(?:(?:is|are)\s+(?:removed|gone|hidden|deleted|dropped|no\s+longer)|disappears?|no\s+longer)"
_SAID = (
    re.compile(rf"\b(?:clearing|emptying|blanking)\s+(?:out\s+)?{_A}\s+{_FIELD}(?:\s+and\s+saving(?:\s+(?:it|them))?)?\s+{_GOES}", re.IGNORECASE),
    re.compile(rf"\b(?:when|if|once)\s+{_A}\s+{_FIELD}\s+(?:is|are)\s+(?:cleared|emptied)\b[^.!?\n]{{0,80}}?\b{_IS_GONE}", re.IGNORECASE),
)
# What is cleared and is no field somebody types a text into that is saved.
_NO_FIELD = re.compile(
    r"\b(?:list|cart|basket|bag|filters?|search|history|all|every\w*|completed|selections?|cache|chat|conversations?|cookies|data|tables?|"
    r"boards?|canvas|browser|storage|logs?|queue|notifications?|messages?|items?|tasks?|screen|page|form|session|error|warning)\b",
    re.IGNORECASE,
)
_CLEARS = re.compile(r"^\W*(?:clear|empty|reset|erase)\b", re.IGNORECASE)
_A_CONTROL = re.compile(r"""["'`“‘](?:clear|empty|reset|erase)\b""", re.IGNORECASE)
_A_FIELD = re.compile(r"\s+(?:field|box|input|text)$")

Saved = Sequence[tuple[str, Check, Sequence[tuple[Step, int]]]]  # what each check puts into fields and saves, and where


def never_emptied(goal: str, saved: Saved) -> list[Gap]:
    """A gap for each field the goal says is cleared, when no check saves it empty and expects its text to be gone."""
    if _A_CONTROL.search(goal) or any(step.action == "click" and _CLEARS.search(_name(step)) for _id, check, _steps in saved for step in check.steps):
        return []
    named = dict.fromkeys(_A_FIELD.sub("", _folded(found["field"])) for said in _SAID for found in said.finditer(goal) if not _NO_FIELD.search(found["field"]))
    return [
        Gap(
            f'{ACROSS}{NOT_EMPTIED} "{field}" does: the goal says what goes then, and no check saves it empty and expects its text to be gone',
            f'Add a check that saves a text no other check uses in the field for "{field}", opens the same form again, empties that field (a `fill` with the value ""), '
            "saves again, and expects that text to be gone. Expect also something of the same item that is still there then.",
        )
        for field in named
        if not any(_empties(check, steps, field) for _id, check, steps in saved)
    ]


def _empties(check: Check, steps: Sequence[tuple[Step, int]], field: str) -> bool:
    """Whether the last thing ``check`` saves in ``field`` is nothing, and it expects what was there to be gone."""
    its = [step for step, _at in steps if _is_field(step, field)]
    if not its or (its[-1].value or "").strip():
        return False
    before = [_folded(step.value or "") for step in its[:-1] if (step.value or "").strip()]
    gone = [_folded(e.target.text or "") for e in check.expect if _is_gone(e) and e.target is not None and (e.target.text or "").strip()]
    # With nothing typed before, the text was there from the start, and is not known here.
    return any(text in value or value in text for text in gone for value in before) if before else bool(gone)


def _is_field(step: Step, field: str) -> bool:
    """Whether ``step`` fills the field the goal calls ``field``. One the check gives no name counts: nobody knows better."""
    name = _name(step)
    return not name or name in field or field in name


def _is_gone(expectation: Expectation) -> bool:
    return expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)


def _name(step: Step) -> str:
    target = step.target
    return _folded(target.label or target.name or target.placeholder or target.text or "") if target is not None else ""


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())
