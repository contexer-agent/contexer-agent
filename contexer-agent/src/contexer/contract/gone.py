"""A control a check expects to be gone, on a page where another one holds its name all the time (#346).

Seen live twice: a form has "Save" and "Cancel", and the page has always had a button "Save profile and spending". Four
checks of two drafts pressed "Cancel" or "Save" and expected ``button "Save" is hidden``. Where nothing is called exactly
"Save" the longer name is used in its place (``verification/runner.py``, #298), so no app could pass. One run renamed the
other button for it. The other spent its last coding turn on it and ended as failed, with everything else proven.

The draft knows it from the page it was made from, and tells the person who approves the check. That is all it does. The
expectation is not taken out, and no model is asked to put another in its place: with "Archive" and "Archive all" the page
looks the same, and there it is all that catches an app that archives nothing. In a run the check is doubted when that is
all that failed in it (``crew/checkfacts.py: held_before``), and a person decides.

Nothing is said when a step of the check acts on the longer name, or the goal says it: "Delete Milk" that is still there is
what such a check is about, and a goal may take the longer one away. Nor of a count of none: "no Delete button is left"
means those of the rows too.
"""

from __future__ import annotations

import re

from contexer.verification.checks import Check, Expectation, whole_words

HOLDS_ITS_NAME = (
    "and where nothing is called exactly the shorter name the longer one is used in its place, so this cannot hold while that is on the "
    "page. To say that a form is closed, expect one of the form's fields to be gone"
)
_NAMED = re.compile(r'^\s*- (\w+) "((?:[^"\\]|\\.)*)"', re.MULTILINE)


def held_all_the_time(check: Check, seen: str | None, goal: str) -> list[tuple[Expectation, str]]:
    """The expectations of ``check`` that a control is gone whose name a longer one on the page holds, each with its flag."""
    found: list[tuple[Expectation, str]] = []
    page = [(role, " ".join(name.replace('\\"', '"').split())) for role, name in _NAMED.findall(seen or "")]
    acted = [_folded(step.target.name) for step in check.steps if step.target is not None and step.target.name]
    for expectation in check.expect if page else ():
        target = expectation.target
        if expectation.kind != "hidden" or target is None or not (target.role and target.name) or target.within or expectation.within:
            continue
        short, wanted = _folded(target.name), whole_words(target.name)
        for role, name in page:
            if role != target.role or _folded(name) == short or not wanted.search(name):
                continue
            if _folded(name) in _folded(goal) or any(said != short and whole_words(said).search(name) for said in acted):
                continue
            found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {HOLDS_ITS_NAME}'))
            break
    return found


def _folded(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()
