"""A goal that says what emptying a field does, and checks that never empty it (#655).

"Clearing the instructions removes them from the list." None of six drafted checks touched that field, and nobody was
told. A form that leaves an empty field out of what it sends keeps the old text, and passes all the others.

What happens then is not read here. "Clearing the title removes it" is the end of a text in one app and of the whole task in
another, and "do not let clearing the title remove it" of neither: two versions that read it asked for checks no right app
passes. So the sentence of the goal is given back as it is, and only whether a check empties that field is for code to
say. The goal or a check has to treat the word as a field: an invoice is cleared too, and then it is paid.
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
        rf"\bleaving\s+{_A}\s+{_FIELD}\s+(?:empty|blank)\b",
        rf"\b(?:when|if|once)\s+{_A}\s+{_FIELD}\s+(?:is|are)\s+(?:cleared|emptied|left\s+(?:empty|blank))\b",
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
_CLEARS = re.compile(r"^\W*(?:clear|empty|reset|erase)\b(?:\s+(?:the|its)\b)?(?P<what>[^\"'`”’]*)", re.IGNORECASE)
_A_CONTROL = re.compile(r"""["'`“‘](?=(?:clear|empty|reset|erase)\b)([^"'`”’\n]{1,40})""", re.IGNORECASE)
# Words that say, near its name, that something is typed into: "a form with its current name, dose and instructions filled in".
_TYPED = re.compile(r"\b(?:forms?|fields?|box(?:es)?|inputs?|textareas?|typ(?:e|es|ed|ing)|enter(?:s|ed|ing)?|fill(?:s|ed)?|optional|edit(?:s|ed|ing)?|writ(?:e|es|ing)|add(?:s|ing)?|sav(?:e|es|ed|ing)|sets?)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)")
_SMALL = {"the", "a", "an", "your", "my", "its", "optional", "field", "box", "input", "text", "value"}
_MOST = 8  # fields that are looked at: a goal of thousands is none a person wrote
_SAID_CHARS = 200

Saved = Sequence[tuple[str, Check]]


def never_emptied(goal: str, checks: Saved) -> list[Gap]:
    """A gap for each field the goal says is cleared, and that no check empties."""
    controls = [_folded(found[1]) for found in _A_CONTROL.finditer(goal)]
    controls += [_called(step) for _id, check in checks for step in check.steps if step.action == "click"]
    # Runs of blanks are one: each of the patterns would try them from every place.
    parts = _SENTENCE.split(re.sub(r"\n[ \n]*\n", "\n\n", re.sub(r"[^\S\n]+", " ", goal)))
    named: dict[str, str] = {}
    for part in parts:
        for said in _SAID:
            for found in said.finditer(part):
                named.setdefault(_folded(found["field"]), " ".join(part.split()))
    rest = []
    for part in parts:
        for said in _SAID:
            part = said.sub(" ", part)
        rest.append(part)
    return [
        Gap(
            f'{ACROSS}{NOT_EMPTIED} "{field}" does: the goal speaks of it, and no check empties that field',
            f'Add a check that saves a value no other check uses in the field for "{field}", opens the same form again, empties that field (a `fill` with the value ""), '
            f'saves again, and expects what the goal says of that: "{_cut(sentence)}"',
        )
        for field, sentence in list(named.items())[:_MOST]
        if _words(field)
        and not _NO_FIELD.search(field)
        and _is_typed_into(field, rest, checks)
        and not any(_empties_by_itself(name, field) for name in controls)
        and not any(_empties(check, field, goal) for _id, check in checks)
    ]


def _cut(sentence: str) -> str:
    return sentence if len(sentence) <= _SAID_CHARS else sentence[: _SAID_CHARS - 1] + "…"


def _is_typed_into(field: str, rest: Sequence[str], checks: Saved) -> bool:
    """Whether a check fills a field of that name, or the ``rest`` of the goal says that something is typed there."""
    if any(_words(_called(step)) == _words(field) for _id, check in checks for step in check.steps if step.action == "fill"):
        return True
    named = re.compile(rf"\b{re.escape(field)}\b", re.IGNORECASE)
    return any(named.search(part) and _TYPED.search(part) for part in rest)


def _empties_by_itself(control: str, field: str) -> bool:
    """Whether ``control`` is a button that clears: "Clear", or "Clear" with the name of ``field``. Then nothing is typed."""
    found = _CLEARS.match(control)
    return found is not None and (not _words(found["what"]) or _words(found["what"]) == _words(field))


def _empties(check: Check, field: str, goal: str) -> bool:
    """Whether ``check`` empties ``field`` to see what comes of it, and reads something then.

    Not when it cancels then, nor when it does so on the way: it types into other fields, and never put anything in this one.
    """
    if all(e.kind == "no_errors" for e in check.expect):
        return False
    fills = [step for step in check.steps if step.action in ("fill", "select")]
    for at, step in enumerate(fills):
        after = next((_called(one) for one in check.steps[check.steps.index(step) + 1 :] if one.action == "click"), "")
        if re.match(r"\W*(?:cancel|close|dismiss|discard)\b", after):
            continue
        if (step.value or "").strip() or not _is_field(step, field, goal) or any(_same(step, later) and (later.value or "").strip() for later in fills[at + 1 :]):
            continue
        had = any(_same(step, old) and (old.value or "").strip() for old in fills[:at])
        if had or not any((other.value or "").strip() for other in fills):
            return True
    return False


def _same(one: Step, other: Step) -> bool:
    return _called(one) == _called(other)


def _is_field(step: Step, field: str, goal: str) -> bool:
    """Whether ``step`` fills the field the goal calls ``field``: not when the goal has another one of that name.

    A form has its own words ("Directions" for the instructions, "Phone" for the phone number): nobody knows better then.
    """
    name = _called(step)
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
