"""A field that a form on the goal's page has, and that no check uses (#409).

Seen live: a goal asked to edit a saved loan. The page's form for a loan has a name, an amount, a rate, a payment and a
date, and the drafted checks used all but the date. No check, no question and no note was about it. What was built cannot
change the date, and the run succeeded.

So code compares the fields of the page's forms (``verification/readfacts.py``) with the names the checks use. The drafting
model is told of such a field once and may add a check (``sendback.py``). What is still unused is kept with the contract and
said beside the checks, in the result and in the pull request. It is a note: it fails nothing, adds no check, and does not
say that something is missing, because the goal may not mean that field.

It is said only of a form the checks are about: they use at least two of its fields, and more than half. A sign-in, a search
and a single field are no such form. A field without a name counts when its type says what it is ("a date field").
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel

from contexer.pagefacts import fields_in
from contexer.verification.checks import Check

_FEWEST_USED = 2
_MAX_NAMED = 4
_MAX_NAME_CHARS = 60
_ASIDE = re.compile(r"\([^)]*\)")
_WORD = re.compile(r"[^\W_]+")
_NAMELESS = re.compile(r"^\((?P<what>an? (?P<kind>\w+) field without a name)\)$")
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_SMALL = frozenset("a an the of in to for and or your optional required".split())


class UnusedField(BaseModel):
    """One field no check uses: the heading its form is under, and its name. Both are text from the page."""

    form: str
    field: str


def find_unused(checks: Sequence[Check], seen: str | None) -> list[UnusedField]:
    """The fields of the forms on the pages the draft read (``seen``) that none of ``checks`` uses."""
    found: list[UnusedField] = []
    for group in fields_in(seen or ""):
        left = [name for name in group.names if not _is_used(name, checks)]
        used = len(group.names) - len(left)
        if used < _FEWEST_USED or used * 2 <= len(group.names):
            continue
        for name in left:
            field = UnusedField(form=_cut(group.heading), field=_cut(name))
            if name != "(a field without a name)" and field not in found:
                found.append(field)
    return found


def still_unused(fields: Sequence[UnusedField], checks: Sequence[Check]) -> list[UnusedField]:
    """Those of ``fields`` that none of ``checks`` uses: a check added by hand takes its field off."""
    return [field for field in fields if not _is_used(field.field, checks)]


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
    return {word.casefold() for word in _WORD.findall(_ASIDE.sub(" ", name))} - _SMALL


def _is_used(field: str, checks: Sequence[Check]) -> bool:
    """Whether a step or an expectation of ``checks`` names ``field``: one of the two names has all words of the other."""
    nameless = _NAMELESS.match(field)
    kind = nameless["kind"].casefold() if nameless else ""
    mine = {kind} if kind else _words(field)
    for check in checks:
        targets = [step.target for step in check.steps] + [expectation.target for expectation in check.expect]
        named = [name for t in targets if t is not None for name in (t.label, t.placeholder, t.name if t.role else None) if name]
        if any((words := _words(name)) and (mine <= words or (not kind and words <= mine)) for name in named):
            return True
        shown = [e.target.text for e in check.expect if e.target is not None and e.target.text]
        if kind == "date" and any(_ISO_DATE.search(text) for text in [*(step.value or "" for step in check.steps), *shown]):
            return True
        if not kind and len(mine) > 1 and any(mine <= _words(text) for text in shown):
            return True
    return False
