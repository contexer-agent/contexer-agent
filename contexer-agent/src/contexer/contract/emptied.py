"""A goal that says what emptying a field does, and checks that never empty it (#655).

"Clearing the instructions removes them from the list." None of six drafted checks touched that field, and nobody was
told. A form that leaves an empty field out of what it sends keeps the old text, and passes all the others.

What happens then is not read here. "Clearing the title removes it" is the end of a text in one app and of the whole task in
another, and "do not let clearing the title remove it" of neither: two versions that read it asked for checks no right app
passes. So code says only that no check empties that field, and what is to be expected is left to who reads the goal. Nor
is a field that is "left empty" looked for: that is a value the goal refuses, as a rule (``gaps.py: _not_refused``). The goal
or a check has to treat the word as a field: an invoice is cleared too, and then it is paid.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.filters import ACROSS, Gap
from contexer.verification.checks import Check, Step

NOT_EMPTIED = "nothing checks what clearing"
_A = r"(?:the|its|their|a|an|that|this|my|your)"
# What follows the name of a field: none of these is a word of it.
_THEN = (
    r"(?:not|never|no|nor|and|or|but|to|will|would|should|shall|must|can|cannot|may|might|does|do|did|is|are|was|then|also|it|them|[\w]+n['’]t|from|in|on|of|"
    r"removes?|hides?|deletes?|drops?|takes?|shows?|leaves?|resets?|keeps?|brings?|puts?|sets?|turns?|makes?|restores?|gives?|saves?|disables?)\b"
)
_WORD = rf"(?!{_THEN})[\w'’-]{{2,30}}"
_FIELD = rf"(?P<field>{_WORD}(?:\s+{_WORD}){{0,2}})"
_SAID = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:clearing|emptying|blanking)\s+(?:out\s+)?{_A}\s+{_FIELD}(?=\s*,?\s+{_THEN})",
        rf"\b(?:when|if|once)\s+{_A}\s+{_FIELD}\s+(?:is|are)\s+(?:cleared|emptied)\b",
        rf"\b(?:when|if|once)\s+(?:i|you|they|someone|a\s+user|the\s+user)\s+(?:clears?|empty|empties)\s+{_A}\s+{_FIELD}",
    )
)
# What is cleared, and is no field whose text is saved.
_NO_FIELD = re.compile(
    r"\b(?:\w*list|cart|basket|bag|bin|trash|filters?|search|query|history|all|every\w*|completed|selections?|cache|chat|conversations?|cookies|data|tables?|"
    r"boards?|canvas|drawing|calendar|schedule|library|console|browser|storage|logs?|queue|notifications?|items?|tasks?|screen|page|form|session|errors?|"
    r"warnings?|alerts?|checkbox\w*|tick|toggle|switch|invoices?|bills?|debts?|balance|payments?|orders?)\b",
    re.IGNORECASE,
)
_CLEARS = re.compile(r"^\W*(?:clear|empty|reset|erase|remove(?=\s+\w))\b(?:\s+(?:the|its)\b)?(?P<what>[^\"'`”’]*)", re.IGNORECASE)
_A_CONTROL = re.compile(r"""["'`“‘](?=(?:clear|empty|reset|erase)\b)([^"'`”’\n]{1,40})""", re.IGNORECASE)
# Words that say, near its name, that something is typed into: "a form with its current name, dose and instructions filled in".
_TYPED = re.compile(r"\b(?:forms?|fields?|box(?:es)?|inputs?|textareas?|typ(?:e|es|ed|ing)|enter(?:s|ed|ing)?|fill(?:s|ed)?|optional|edit(?:s|ed|ing)?|writ(?:e|es|ing)|add(?:s|ing)?|sav(?:e|es|ed|ing)|sets?)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)")
_SAVES = re.compile(r"\bsav(?:e|es|ed|ing)\b", re.IGNORECASE)
_CANCELS = re.compile(r"\W*(?:cancel|close|dismiss|discard)\b", re.IGNORECASE)
_SMALL = {"the", "a", "an", "your", "my", "its", "optional", "field", "box", "input", "text", "value"}
_NO_CHOICE = re.compile(r"\W*(?:(?:no|none|without)\b.*)?", re.IGNORECASE)
_MOST = 8  # fields that are looked at: a goal of thousands is none a person wrote
_SAYS_NOTHING = ("no_errors", "url", "title")

Saved = Sequence[tuple[str, Check]]


def never_emptied(goal: str, checks: Saved) -> list[Gap]:
    """A gap for each field the goal says is cleared, and that no check empties."""
    controls = [_folded(found[1]) for found in _A_CONTROL.finditer(goal)]
    controls += [_called(step) for _id, check in checks for step in check.steps if step.action == "click"]
    # Runs of blanks are one: each of the patterns would try them from every place.
    rest = re.sub(r"\n\s*\n", "\n\n", re.sub(r"[^\S\n]+", " ", goal))
    named = list(dict.fromkeys(_folded(found["field"]) for said in _SAID for found in said.finditer(rest)))
    for said in _SAID:
        rest = said.sub(" ", rest)
    parts = _SENTENCE.split(rest)
    return [
        Gap(
            f'{ACROSS}{NOT_EMPTIED} "{field}" does: the goal speaks of it, and no check empties that field',
            f'Add a check that saves a value no other check uses in the field for "{field}", opens the same form again, empties that field (a `fill` with the value ""), '
            "saves again, and expects what the goal wants to happen then.",
        )
        for field in named[:_MOST]
        if _words(field)
        and not _NO_FIELD.search(field)
        and _is_typed_into(field, parts, checks)
        and not any(_empties_by_itself(name, field) for name in controls)
        and not any(_empties(check, field, goal) for _id, check in checks)
    ]


def _is_typed_into(field: str, parts: Sequence[str], checks: Saved) -> bool:
    """Whether a check fills a field of that name, or one of the other ``parts`` of the goal says that something is typed there."""
    if any(_words(_called(step)) == _words(field) for _id, check in checks for step in check.steps if step.action == "fill"):
        return True
    named = re.compile(rf"\b{re.escape(field)}\b", re.IGNORECASE)
    return any(named.search(part) and _TYPED.search(part) for part in parts)


def _empties_by_itself(control: str, field: str) -> bool:
    """Whether ``control`` is a button that clears: "Clear", or "Clear" with the name of ``field``. Then nothing is typed."""
    found = _CLEARS.match(control)
    return found is not None and (not _words(found["what"]) or _words(found["what"]) == _words(field))


def _empties(check: Check, field: str, goal: str) -> bool:
    """Whether ``check`` leaves ``field`` empty, presses something other than "Cancel" then, and reads the page."""
    if all(e.kind in _SAYS_NOTHING for e in check.expect):
        return False
    for at, step in enumerate(check.steps):
        if step.action not in ("fill", "select") or not _is_empty(step) or not _is_field(step, field, goal):
            continue
        after = check.steps[at + 1 :]
        if any(later.action == step.action and _called(later) == _called(step) and not _is_empty(later) for later in after):
            continue
        pressed = next((one for one in after if one.action in ("click", "press")), None)
        if pressed is None and not _SAVES.search(goal):
            return True  # what is typed there counts at once
        if pressed is not None and not (pressed.action == "click" and _CANCELS.match(_called(pressed))):
            return True
    return False


def _is_empty(step: Step) -> bool:
    return not (step.value or "").strip() or (step.action == "select" and _NO_CHOICE.fullmatch(step.value or "") is not None)


def _is_field(step: Step, field: str, goal: str) -> bool:
    """Whether ``step`` fills the field the goal calls ``field``: not when the goal has another one of that name.

    A form has its own words ("Directions" for the instructions, "Phone" for the phone number): nobody knows better then.
    """
    name = _called(step)
    if _NO_FIELD.search(name) and not _words(name) & _words(field):
        return False  # a search box is emptied by the way
    if not _words(name) or _words(name) == _words(field):
        return True
    return re.search(rf"\b{re.escape(name)}\b", re.sub(rf"\b{re.escape(field)}\b", " ", _folded(goal))) is None


def _called(step: Step) -> str:
    target = step.target
    return _folded(target.label or target.name or target.placeholder or target.text or "") if target is not None else ""


def _words(text: str) -> set[str]:
    """The words of a name that tell it from another: "Notes (optional)" is "note"."""
    return {word if len(word) < 4 or word.endswith("ss") else word.removesuffix("s") for word in re.findall(r"[^\W_]+", text.casefold())} - _SMALL


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())
