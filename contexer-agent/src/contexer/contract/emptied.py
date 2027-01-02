"""A goal that says what emptying a field does, and checks that never empty it (#655).

"Clearing the instructions removes them from the list." None of six drafted checks touched that field, and nobody was
told. A form that leaves an empty field out of what it sends keeps the old text, and passes all the others.

Only a sentence counts in which the field is emptied and its own text goes: "removes them", and not "removes the error",
which is about something else, nor "does not remove the item". The goal or a check also has to treat the word as a field,
for an invoice is cleared too, and then it is paid. What is missed is not said; a wrong flag brings a check no right app
passes. A check closes the gap when it saves a value in that field, saves the field empty after that and expects the value
to be gone: with nothing saved before, an app that saves nothing at all would pass.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.filters import ACROSS, Gap
from contexer.verification.checks import Check, Expectation, Step

NOT_EMPTIED = "nothing checks what clearing"
_A = r"(?:the|its|their|a|an|that|this|my|your)"
# The words of a field's name. None of them turns the sentence round ("does not remove") or begins another part of it.
_NO_NAME = r"(?:not|never|no|nor|and|or|but|will|would|should|shall|must|can|cannot|may|might|does|do|did|is|are|was|then|also|it|them|[\w]+n['’]t)\b"
_WORD = rf"(?!{_NO_NAME})[\w'’-]{{2,30}}"
_FIELD = rf"(?P<field>{_WORD}(?:\s+{_WORD}){{0,2}}?)"
_SAVED = r"(?:\s*,?\s+and\s+(?:then\s+)?(?:saving|saves?|pressing\s+[\"'“]?save[\"'”]?)(?:\s+(?:it|them|again))?)?"
_ITSELF = r"(?:it|them|(?:its|their|that|the)\s+(?:old\s+)?(?:text|value)|the\s+(?P=field))\b(?!['’])"
_REMOVES = rf"\s*,?\s+(?:(?:will|should|must|also|then)\s+)*(?:removes?|hides?|deletes?|drops?|takes?)\s+{_ITSELF}"
_GONE = r"(?:(?:is|are|gets?)\s+(?:then\s+|also\s+)?(?:removed|gone|hidden|deleted|dropped|taken\s+(?:off|away)|no\s+longer\s+(?:shown|there|listed|visible))|disappears?|goes\s+away)\b"
_GOES = rf"\s*,?\s+(?:then\s+)?(?:it|they|(?:its|their|the)\s+(?:text|value)|the\s+(?P=field))\s+{_GONE}"
_SAID = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:clearing|emptying|blanking)\s+(?:out\s+)?{_A}\s+{_FIELD}{_SAVED}{_REMOVES}",
        rf"\bleaving\s+{_A}\s+{_FIELD}\s+(?:empty|blank){_SAVED}{_REMOVES}",
        rf"\b(?:when|if|once)\s+{_A}\s+{_FIELD}\s+(?:is|are)\s+(?:cleared|emptied|left\s+(?:empty|blank)){_SAVED}{_GOES}",
        rf"\b(?:when|if|once)\s+(?:i|you|they|someone|a\s+user|the\s+user)\s+(?:clears?|empty|empties)\s+{_A}\s+{_FIELD}{_SAVED}{_GOES}",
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
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_SMALL = {"the", "a", "an", "your", "my", "its", "optional", "field", "box", "input", "text", "value"}
_MOST = 8  # fields that are looked at: a goal of thousands is none a person wrote
_NOTHING = re.compile(r"^\s*(?:|[-–—]+|(?:no|none|without)\b.*)\s*$", re.IGNORECASE)

Saved = Sequence[tuple[str, Check, Sequence[tuple[Step, int]]]]  # what each check puts into fields and saves, and where


def never_emptied(goal: str, saved: Saved, seen: str | None = None) -> list[Gap]:
    """A gap for each field whose text the goal says goes when it is cleared, and that no check clears that way."""
    controls = [_folded(found[1]) for found in _A_CONTROL.finditer(goal)]
    controls += [_called(step) for _id, check, _steps in saved for step in check.steps if step.action == "click"]
    named, rest = list(dict.fromkeys(_folded(found["field"]) for said in _SAID for found in said.finditer(goal))), goal
    for said in _SAID:
        rest = said.sub("\n", rest)
    fields = [
        field
        for field in named[:_MOST]
        if not _NO_FIELD.search(field) and _is_typed_into(field, rest, saved) and not any(_empties_by_itself(name, field) for name in controls)
    ]
    return [
        Gap(
            f'{ACROSS}{NOT_EMPTIED} "{field}" does: the goal says its text is gone then, and no check saves it empty and expects that',
            f'Add a check that saves a value no other check uses in the field for "{field}", opens the same form again, empties that field (a `fill` with the value ""), '
            "saves again, and expects that value to be gone. Expect also, inside the same item, something of it that is still there then.",
        )
        for field in fields
        if not any(_empties(check, steps, field, goal, seen) for _id, check, steps in saved)
    ]


def _is_typed_into(field: str, rest: str, saved: Saved) -> bool:
    """Whether a check fills a field of that name, or the ``rest`` of the goal says that something is typed there."""
    if any(_words(_called(step)) == _words(field) for _id, check, _steps in saved for step in check.steps if step.action == "fill"):
        return True
    named = re.compile(rf"\b{re.escape(field)}\b", re.IGNORECASE)
    return any(named.search(part) and _TYPED.search(part) for part in _SENTENCE.split(rest))


def _empties_by_itself(control: str, field: str) -> bool:
    """Whether ``control`` is a button that clears: "Clear", or "Clear" with the name of ``field``. Then nothing is typed."""
    found = _CLEARS.match(control)
    return found is not None and (not _words(found["what"]) or _words(found["what"]) == _words(field))


def _empties(check: Check, steps: Sequence[tuple[Step, int]], field: str, goal: str, seen: str | None) -> bool:
    """Whether ``check`` saves a value in ``field``, then saves it empty, and expects the value to be gone."""
    its = [(step, at) for step, at in steps if _is_field(step, field, goal)]
    for number, (step, at) in enumerate(its):
        where = _item(check, step, at)
        if not _is_empty(step) or any(_item(check, later, its_at) == where and not _is_empty(later) for later, its_at in its[number + 1 :]):
            continue
        before = [old.value or "" for old, its_at in its[:number] if not _is_empty(old) and _item(check, old, its_at) in (where, None)]
        if any(_goes(e, before[-1:], field, check, goal, seen) for e in check.expect):
            return True
    return False


def _goes(expectation: Expectation, before: Sequence[str], field: str, check: Check, goal: str, seen: str | None) -> bool:
    """Whether ``expectation`` holds only when the text of ``field`` is gone: ``before`` is what the check saved in it, if anything."""
    target = expectation.target
    if expectation.kind == "value":
        return bool(before) and expectation.equals is not None and not expectation.equals.strip() and target is not None and _words(_named(target.label, target.name, target.placeholder)) == _words(field)
    if target is None or not (expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)):
        return False
    gone = _folded(target.text or target.name or "")
    if not gone:
        return bool(before)  # by its place in the page: nobody can tell here what stands there
    if before:
        return gone in _folded(before[0]) or _folded(before[0]) in gone or _same_numbers(before[0], gone) or _words(gone) == _words(field)
    # A text that was there from the start: on the page that was read, and nothing the check typed or the goal quotes.
    typed = [_folded(step.value or "") for step in check.steps if step.action == "fill"]
    others = any(step.action == "fill" and (step.value or "").strip() for step in check.steps)
    return seen is not None and gone in _folded(seen) and not others and gone not in typed and f'"{gone}' not in _folded(goal)


def _same_numbers(typed: str, shown: str) -> bool:
    """Whether ``shown`` may be ``typed`` as the page writes it: "Jul 8, 2031" for 2031-07-08, "$4,321" for 4321."""
    numbers = [{int(one) for one in re.findall(r"\d{1,18}", text.replace(",", "") if re.search(r"\d,\d{3}", text) else text)} for text in (typed, shown)]
    return bool(numbers[1]) and numbers[1] <= numbers[0]


def _item(check: Check, step: Step, at: int) -> str | None:
    """Which item ``step`` writes to: the element it is in, or the "Edit" pressed last before it; None when nothing says it."""
    if step.target is not None and step.target.within is not None:
        return str(step.target.within)
    upto = next((number for number, one in enumerate(check.steps[:at]) if one is step), at)
    pressed = [str(one.target) for one in check.steps[:upto] if one.action == "click" and re.match(r"\W*(?:edit|rename|change)\b", _called(one))]
    return pressed[-1] if pressed else None


def _is_field(step: Step, field: str, goal: str) -> bool:
    """Whether ``step`` fills the field the goal calls ``field``.

    One with no name, or with one the goal does not have ("Directions" for the instructions), counts: nobody knows better.
    """
    name = _words(_called(step))
    if not name or name == _words(field):
        return True
    return not name & _words(field) and not name <= _words(goal)


def _is_empty(step: Step) -> bool:
    return not (step.value or "").strip() or (step.action == "select" and _NOTHING.match(step.value or "") is not None)


def _called(step: Step) -> str:
    return _named(step.target.label, step.target.name, step.target.placeholder, step.target.text) if step.target is not None else ""


def _named(*names: str | None) -> str:
    return _folded(next((name for name in names if name), ""))


def _words(text: str) -> set[str]:
    """The words of a name that tell it from another: "Notes (optional)" is "note"."""
    return {word if len(word) < 4 or word.endswith("ss") else word.removesuffix("s") for word in re.findall(r"[^\W_]+", text.casefold())} - _SMALL


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())
