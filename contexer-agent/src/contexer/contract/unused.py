"""A field that a form on the goal's page has, and that no check changes (#409).

Seen live: a goal asked to edit a saved loan. The page's form for a loan has a name, an amount, a rate, a payment and a
date, and the drafted checks used all but the date. No check, no question and no note was about it. What was built cannot
change the date, and the run succeeded.

So code compares the fields of the page's forms (``verification/readfacts.py``) with the names the checks use. The drafting
model is told of such a field once and may add a check (``sendback.py``). What is still unused is kept with the contract and
said beside the checks, in the result and in the pull request. It is a note: it fails nothing, adds no check, and does not
say that something is missing, because the goal may not mean that field.

A check changes a field when it types or chooses something in it. That its label is there is no change, and neither is what it
holds: an app may show a field and not save it. A name in a check means the field with the closest name: "Email address" is
not "Address" where the form has both.

It is said only of a form the checks are about: they change one of its fields, and use (change or read) at least two and more
than half. A sign-in, a search and a single field are no such form.

Or they press "Edit" of a row and then type into one field, called as in the page's form for such a row. Seen live: every check
typed the amount of a loan and none anything else, so nothing was said, and the form that was built had the amount only.

When all that the goal orders to change are fields it names ("change the rate of a loan"), only those are meant. One order that
names none ("edit a loan") speaks of the whole. So does every sentence that is no order: a line too many is read and set aside,
and one that is missing is missed by nobody.

A field without a name counts when its type says what it is ("a date field"). Nothing is said when a check types into a field
by a CSS selector, or by a test id no form has: nobody knows which field that is.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence

from pydantic import BaseModel, Field

from contexer.contract.openform import opens_to_edit
from contexer.pagefacts import PageRow, fields_in, rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step

_FEWEST_USED = 2
_MAX_NAMED = 4  # to a person. The model is told of more: it is to change them all.
MAX_ASKED = 20
_MAX_NAME_CHARS = 60
_ASIDE = re.compile(r"\([^()]*\)")
_WORD = re.compile(r"[^\W_]+")
_NUMBER = re.compile(r"\d+")
NAMELESS = re.compile(r"^\((?P<what>an? (?P<kind>\w+) field without a name)\)$")
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_SMALL = frozenset("a an the of in to for and or your optional required".split())
# Words of a heading that do not say what is under it.
_EMPTY = frozenset("my our all every each new add edit change update create manage view show search find filter quick list form details".split())
_SENTENCE = re.compile(r"[^.!?;\n]+")
# An order to change something: "let me change", "to edit", "users can update", "Set". No order is a button called "Edit", "the
# correct amount", "changing the amount" and "when the amount changes".
_ORDER = re.compile(
    r"(?:^\s*|\b(?:to|can|could|may|must|should|me|us|them|people|users?|admins?|please|i)\s+|\b(?:and|or)\s+(?!correct\b|set\b))"
    r"(?:change|edit|update|correct|fix|adjust|modify|set)\b(?P<rest>.*)",
    re.IGNORECASE,
)
_NOT = re.compile(r"\b(?:not|never|without|cannot|no|but|except|unless|besides)\b|n['’]t\b", re.IGNORECASE)
_OF = re.compile(r"\b(?:of|in|on|for|from|with|by|at|using|via|when|where|while|next|so|then|which|that)\b", re.IGNORECASE)
_WHOLE = re.compile(r"\b(?:everything|details|values|fields|data|information)\b", re.IGNORECASE)
_GIVES = ("fill", "select", "upload")  # the steps that put something into a field
_READS = ("value", "checked", "unchecked")
_FIELD_ROLES = frozenset({"textbox", "combobox", "spinbutton", "searchbox", "listbox", "slider"})

# The fields of one form, each with the other names it can be found by.
_Names = Mapping[str, Sequence[str]]


class UnusedField(BaseModel):
    """One field no check changes: the heading its form is under, and its name. All of it is text from the page."""

    form: str
    field: str
    # What else it can be found by: its placeholder, its test id.
    also: list[str] = Field(default_factory=list)
    # The fields of that form whose name holds this one or is held by it: a check that says theirs means theirs.
    beside: list[str] = Field(default_factory=list)

    def names(self) -> _Names:
        return {self.field: self.also, **{name: () for name in self.beside}}


def find_unused(checks: Sequence[Check], seen: str | None, goal: str = "") -> list[UnusedField]:
    """The fields of the forms on the pages the draft read (``seen``) that none of ``checks`` changes."""
    forms = [(group.heading, {name: group.also.get(name, []) for name in group.names if _says_what(name)}) for group in fields_in(seen or "")]
    known = {one for _heading, names in forms for also in names.values() for one in also}
    if any(_not_told(step, known) for check in checks for step in check.steps):
        return []
    found: list[UnusedField] = []
    for heading, names in forms:
        changed, used = _changed(names, checks), _used(names, checks)
        if len(used) < _FEWEST_USED or len(used) * 2 <= len(names):
            if not goal or not _edits_a_row(heading, names, checks, rows_in(seen or "")):
                continue
        if not changed:
            continue
        meant = _named_to_change(goal, heading, names) or set(names)
        for name in names:
            beside = [cut_name(other) for other in names if other != name and _shares(words_of(other), words_of(name))]
            field = UnusedField(form=cut_name(heading), field=cut_name(name), also=[cut_name(one) for one in names[name]], beside=beside)
            if name in meant and name not in changed and field not in found:
                found.append(field)
    return found


def _edits_a_row(heading: str, names: _Names, checks: Sequence[Check], rows: Sequence[PageRow]) -> bool:
    """Whether one of ``checks`` opens a row to change it and types into a field called as one of ``names``.

    The form has to be about what the list is about: "Name" may be a field of a loan and of the person who has it.
    """
    of_the_form = stems(" ".join([heading, *names]))
    called = [words_of(one) for name, also in names.items() for one in (name, *also)]
    for check in checks:
        for at, step in enumerate(check.steps):
            if any(stems(row.heading) & of_the_form for row in opens_to_edit(check, step, rows)):
                typed = [words_of(said) for later in check.steps[at + 1 :] if later.action in _GIVES for said in _said(later.target)]
                if any(_shares(words, one) for words in typed for one in called):
                    return True
    return False


def _named_to_change(goal: str, heading: str, names: _Names) -> set[str]:
    """The fields that ``goal`` orders to change. Empty when it speaks of the whole: "correct a loan" names no field of it."""
    tells, found = telling(heading, names), set[str]()
    for sentence in _SENTENCE.findall(goal):
        order = _ORDER.search(sentence)
        if order is None or _NOT.search(sentence[: order.start("rest")]):
            continue
        rest = _NOT.split(order["rest"], maxsplit=1)[0]
        what = _OF.split(rest, maxsplit=1)[0]
        if _WHOLE.search(what) or not any(words & stems(what) for words in tells.values()):
            return set()
        found |= {name for name, words in tells.items() if words & stems(rest)}
    return found


def telling(heading: str, names: Collection[str]) -> dict[str, set[str]]:
    """For each of ``names``, the words that tell it from the others: not "loan", which is in the heading or in two names."""
    counted = Counter(word for name in names for word in stems(name))
    return {name: {word for word in stems(name) if counted[word] == 1} - stems(heading) for name in names}


def stems(text: str) -> set[str]:
    return {word.rstrip("s") for word in words_of(re.sub(r"['’]s\b", "", text)) - _EMPTY}


def still_unused(fields: Sequence[UnusedField], checks: Sequence[Check]) -> list[UnusedField]:
    """Those of ``fields`` that none of ``checks`` changes: a check added by hand takes its field off."""
    if any(_by_selector(step) for check in checks for step in check.steps):
        return []
    return [field for field in fields if field.field not in _changed(field.names(), checks)]


def tries(check: Check, field: UnusedField, seen: str | None = None) -> bool:
    """Whether ``check`` puts something into ``field`` and expects to see it again: what was typed, in a text or in the field.

    Not a text that the page read for the draft (``seen``) has already: it is there whatever the app does with the field.
    """
    given = [step.value for step in check.steps if step.value and field.field in _meant_by(step, field.names())]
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
    return field.field in _meant_by(step, field.names())


def unused_lines(fields: Sequence[UnusedField], most: int = _MAX_NAMED) -> list[str]:
    """One sentence for each form, with the first ``most`` of its fields."""
    forms: dict[str, list[str]] = {}
    for field in fields:
        nameless = NAMELESS.match(field.field)
        forms.setdefault(field.form, []).append(nameless["what"] if nameless else f'"{field.field}"')
    lines: list[str] = []
    for form, names in forms.items():
        named = [*names[:most], *([f"{len(names) - most} more"] if len(names) > most else [])]
        said = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
        which = f'The form "{form}"' if form else "A form"
        lines.append(f"{which} on the page also has {said}. No check changes {'it' if len(names) == 1 else 'them'}.")
    return lines


def asked_line(fields: Sequence[UnusedField]) -> str:
    """The sentence for ``fields``, all of one form, as the drafting model is told it."""
    return unused_lines(fields, MAX_ASKED)[0]


def cut_name(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= _MAX_NAME_CHARS else said[: _MAX_NAME_CHARS - 1].rstrip() + "…"


def words_of(name: str) -> set[str]:
    nameless = NAMELESS.match(name)
    return {nameless["kind"].casefold()} if nameless else {word.casefold() for word in _WORD.findall(_ASIDE.sub(" ", name))} - _SMALL


def _shares(one: set[str], other: set[str]) -> bool:
    return bool(one and other) and (one <= other or other <= one)


def _says_what(name: str) -> bool:
    """Whether a person can tell from ``name`` which field it is."""
    return bool(words_of(name)) and name != "(a field without a name)"


def _by_selector(step: Step) -> bool:
    return step.action in _GIVES and step.target is not None and bool(step.target.css)


def _not_told(step: Step, known: set[str]) -> bool:
    """Whether ``step`` types into a field that nothing here tells: by a selector, or a test id that is none of ``known``."""
    test_id = step.target.test_id if step.action in _GIVES and step.target is not None else None
    return _by_selector(step) or (bool(test_id) and test_id not in known)


def _used(names: _Names, checks: Sequence[Check]) -> set[str]:
    """Which of ``names`` the ``checks`` type into, choose in or read."""
    found = _changed(names, checks)
    for check in checks:
        for expectation in check.expect:
            if expectation.kind in _READS:
                found |= _meant(expectation.target, names)
    return found


def _changed(names: _Names, checks: Sequence[Check]) -> set[str]:
    """Which of ``names`` the ``checks`` type into or choose in."""
    return {name for check in checks for step in check.steps for name in _meant_by(step, names)}


def _meant_by(step: Step, names: _Names) -> set[str]:
    if step.action not in _GIVES:
        return set()
    dates = {name for name in names if words_of(name) == {"date"} and NAMELESS.match(name)} if _ISO_DATE.search(step.value or "") else set()
    return _meant(step.target, names) or dates


def _meant(target: Locator | None, names: _Names) -> set[str]:
    """Which of ``names`` ``target`` means: the one with the closest name, or several that are as close."""
    best, found = 0, set[str]()
    for said in _said(target):
        words = words_of(said)
        for name, also in names.items():
            for one in (name, *also):
                mine = words_of(one)
                if _folded(one) != _folded(said) and not (mine <= words if NAMELESS.match(one) else _shares(mine, words)):
                    continue
                far = 1 if _folded(one) == _folded(said) else 2 + len(mine ^ words)
                if not found or far < best:
                    best, found = far, {name}
                elif far == best:
                    found.add(name)
    return found


def closest(said: str, names: _Names) -> set[str]:
    """Which of ``names`` a field that is called ``said`` is: the closest one, or several that are as close."""
    return _meant(Locator(label=said), names)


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
