"""A field that a form on the goal's page has, and that no check uses (#409).

Seen live: a goal asked to edit a saved loan. The page's form for a loan has a name, an amount, a rate, a payment and a
date, and the drafted checks used all but the date. No check, no question and no note was about it. What was built cannot
change the date, and the run succeeded.

So code compares the fields of the page's forms (``verification/readfacts.py``) with the names the checks use. The drafting
model is told of such a field once and may add a check (``sendback.py``). What is still unused is kept with the contract and
said beside the checks, in the result and in the pull request. It is a note: it fails nothing, adds no check, and does not
say that something is missing, because the goal may not mean that field.

A check uses a field when it types or chooses something in it, or reads what it holds. That its label is there is no use. A
name in a check means the field with the closest name: "Email address" is not "Address" where the form has both.

It is said only of a form the checks are about: they use at least two of its fields, and more than half. A sign-in, a search
and a single field are no such form. A field without a name counts when its type says what it is ("a date field"). Nothing is
said when a check types into a field by a CSS selector, or by a test id no form has: nobody knows which field that is.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence

from pydantic import BaseModel, Field

from contexer.pagefacts import fields_in, rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step

_FEWEST_USED = 2
_MAX_NAMED = 4
_MAX_NAME_CHARS = 60
_ASIDE = re.compile(r"\([^)]*\)")
_WORD = re.compile(r"[^\W_]+")
_NUMBER = re.compile(r"\d+")
_NAMELESS = re.compile(r"^\((?P<what>an? (?P<kind>\w+) field without a name)\)$")
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_SMALL = frozenset("a an the of in to for and or your optional required".split())
_GIVES = ("fill", "select", "upload")  # the steps that put something into a field
_READS = ("value", "checked", "unchecked")
_FIELD_ROLES = frozenset({"textbox", "combobox", "spinbutton", "searchbox", "listbox", "slider"})

# The fields of one form, each with the other names it can be found by.
_Names = Mapping[str, Sequence[str]]


class UnusedField(BaseModel):
    """One field no check uses: the heading its form is under, and its name. All of it is text from the page."""

    form: str
    field: str
    # What else it can be found by: its placeholder, its test id.
    also: list[str] = Field(default_factory=list)
    # The fields of that form whose name holds this one or is held by it: a check that says theirs means theirs.
    beside: list[str] = Field(default_factory=list)

    def _names(self) -> _Names:
        return {self.field: self.also, **{name: () for name in self.beside}}


def find_unused(checks: Sequence[Check], seen: str | None) -> list[UnusedField]:
    """The fields of the forms on the pages the draft read (``seen``) that none of ``checks`` uses."""
    forms = [(group.heading, {name: group.also.get(name, []) for name in group.names if _says_what(name)}) for group in fields_in(seen or "")]
    known = {one for _heading, names in forms for also in names.values() for one in also}
    if any(_not_told(step, known) for check in checks for step in check.steps):
        return []
    found: list[UnusedField] = []
    for heading, names in forms:
        used = _used(names, checks)
        if len(used) < _FEWEST_USED or len(used) * 2 <= len(names):
            continue
        for name in names:
            beside = [_cut(other) for other in names if other != name and _shares(_words(other), _words(name))]
            field = UnusedField(form=_cut(heading), field=_cut(name), also=[_cut(one) for one in names[name]], beside=beside)
            if name not in used and field not in found:
                found.append(field)
    return found


def still_unused(fields: Sequence[UnusedField], checks: Sequence[Check]) -> list[UnusedField]:
    """Those of ``fields`` that none of ``checks`` uses: a check added by hand takes its field off."""
    if any(_by_selector(step) for check in checks for step in check.steps):
        return []
    return [field for field in fields if field.field not in _used(field._names(), checks)]


def tries(check: Check, field: UnusedField, seen: str | None = None) -> bool:
    """Whether ``check`` puts something into ``field`` and expects to see it again: what was typed, in a text or in the field.

    Not a text that the page read for the draft (``seen``) has already: it is there whatever the app does with the field.
    """
    given = [step.value for step in check.steps if step.value and field.field in _meant_by(step, field._names())]
    page = _folded(" ".join([seen or "", *(text for row in rows_in(seen or "") for text in row.texts)])).replace(",", "")
    return any(_shows(expectation, value) and not _whole(_text_of(expectation), page) for value in given for expectation in check.expect)


def _text_of(expectation: Expectation) -> str:
    """What has to be read for ``expectation`` to hold, as the page's text is compared with it."""
    text = expectation.target.text if expectation.kind == "visible" and expectation.target is not None else None
    return _folded(" ".join(one for one in (text, expectation.equals, expectation.contains) if one)).replace(",", "")


def _whole(said: str, text: str) -> bool:
    """Whether ``text`` has ``said``, and all of a number: "5" is no part of "4.5%", nor "8" of "8000"."""
    return re.search(rf"(?<![\w.]){re.escape(said)}(?!\w|\.\d)", text) is not None


def is_the_field(step: Step, field: UnusedField) -> bool:
    """Whether ``step`` puts something into ``field``, by whatever name the goal's own form has for it."""
    return field.field in _meant_by(step, field._names())


def unused_lines(fields: Sequence[UnusedField]) -> list[str]:
    """One sentence for each form."""
    forms: dict[str, list[str]] = {}
    for field in fields:
        nameless = _NAMELESS.match(field.field)
        forms.setdefault(field.form, []).append(nameless["what"] if nameless else f'"{field.field}"')
    lines: list[str] = []
    for form, names in forms.items():
        named = [*names[:_MAX_NAMED], *([f"{len(names) - _MAX_NAMED} more"] if len(names) > _MAX_NAMED else [])]
        said = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
        which = f'The form "{form}"' if form else "A form"
        lines.append(f"{which} on the page also has {said}. No check uses {'it' if len(names) == 1 else 'them'}.")
    return lines


def _cut(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= _MAX_NAME_CHARS else said[: _MAX_NAME_CHARS - 1].rstrip() + "…"


def _words(name: str) -> set[str]:
    nameless = _NAMELESS.match(name)
    return {nameless["kind"].casefold()} if nameless else {word.casefold() for word in _WORD.findall(_ASIDE.sub(" ", name))} - _SMALL


def _shares(one: set[str], other: set[str]) -> bool:
    return bool(one and other) and (one <= other or other <= one)


def _says_what(name: str) -> bool:
    """Whether a person can tell from ``name`` which field it is."""
    return bool(_words(name)) and name != "(a field without a name)"


def _by_selector(step: Step) -> bool:
    return step.action in _GIVES and step.target is not None and bool(step.target.css)


def _not_told(step: Step, known: set[str]) -> bool:
    """Whether ``step`` types into a field that nothing here tells: by a selector, or a test id that is none of ``known``."""
    test_id = step.target.test_id if step.action in _GIVES and step.target is not None else None
    return _by_selector(step) or (bool(test_id) and test_id not in known)


def _used(names: _Names, checks: Sequence[Check]) -> set[str]:
    """Which of ``names`` the ``checks`` type into, choose in or read."""
    found: set[str] = set()
    for check in checks:
        for step in check.steps:
            found |= _meant_by(step, names)
        for expectation in check.expect:
            if expectation.kind in _READS:
                found |= _meant(expectation.target, names)
    return found


def _meant_by(step: Step, names: _Names) -> set[str]:
    if step.action not in _GIVES:
        return set()
    dates = {name for name in names if _words(name) == {"date"} and _NAMELESS.match(name)} if _ISO_DATE.search(step.value or "") else set()
    return _meant(step.target, names) or dates


def _meant(target: Locator | None, names: _Names) -> set[str]:
    """Which of ``names`` ``target`` means: the one with the closest name, or several that are as close."""
    best, found = 0, set[str]()
    for said in _said(target):
        words = _words(said)
        for name, also in names.items():
            for one in (name, *also):
                mine = _words(one)
                if _folded(one) != _folded(said) and not (mine <= words if _NAMELESS.match(one) else _shares(mine, words)):
                    continue
                far = 1 if _folded(one) == _folded(said) else 2 + len(mine ^ words)
                if not found or far < best:
                    best, found = far, {name}
                elif far == best:
                    found.add(name)
    return found


def _said(target: Locator | None) -> Iterator[str]:
    if target is not None:
        role_name = target.name if target.role in _FIELD_ROLES else None
        yield from (said for said in (target.label, target.placeholder, role_name, target.test_id) if said)


def _shows(expectation: Expectation, value: str) -> bool:
    """Whether ``expectation`` can hold only with ``value`` on the page: the value in it, however a date or a number is written."""
    if expectation.kind not in ("visible", "text", "value"):
        return False
    said = _text_of(expectation)
    if not said:
        return False
    if _whole(_folded(value).replace(",", ""), said):
        return True
    typed = _ISO_DATE.search(value)
    if typed is None:
        return False
    # A date in other words has its day, and the month or the year as a number too.
    year, month, day = (int(n) for n in typed[0].split("-"))
    shown = {int(n) for n in _NUMBER.findall(said)}
    return day in shown and bool(shown & ({year, month} - {day}))


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()
