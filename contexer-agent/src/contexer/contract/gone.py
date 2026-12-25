"""A control a check expects to be gone, on a page where another one holds its name all the time (#346).

Seen live twice: a form has "Save" and "Cancel", and the page has always had a button "Save profile and spending". Four
checks of two drafts pressed "Cancel" or "Save" and expected ``button "Save" is hidden``. Where nothing is called exactly
"Save" the longer name is used in its place (``verification/runner.py``, #298), so no app could pass. One run renamed the
other button for it. The other spent its last coding turn on it and ended as failed, with everything else proven.

The replay cannot decide this for a check: a dialog's "Upgrade" that did nothing leaves the same page. The draft can, from
the page it was made from. The expectation is taken out when the check also expects another control to be gone that nothing
on the page holds ("Cancel"): that one says the form is closed, and it can hold. Without one the expectation is flagged and
goes back to the drafting model once (``sendback.py``).

Not when a step of the check acts on the longer name, or the goal says it: "Delete Milk" that is still there is what such a
check is about, and a goal may take the longer one away.
"""

from __future__ import annotations

import re

from contexer.verification.checks import Check, Expectation, whole_words

HOLDS_ITS_NAME = "and where nothing is called exactly the shorter name the longer one is used in its place, so this cannot hold while that is on the page"
SAY_WHAT_IS_GONE = (
    "Expect something else of the form to be gone, by a name that no other element of the page holds: another of its buttons, or one of its fields"
)
_NAMED = re.compile(r'^\s*- (\w+) "((?:[^"\\]|\\.)*)"', re.MULTILINE)


def held_all_the_time(check: Check, seen: str | None, goal: str) -> list[tuple[Expectation, str]]:
    """The expectations of ``check`` that a control is gone whose name a longer one on the page holds, each with its flag."""
    found: list[tuple[Expectation, str]] = []
    page = _named_on(seen)
    acted = [_folded(step.target.name) for step in check.steps if step.target is not None and step.target.name]
    for expectation in check.expect if page else ():
        if not _gone(expectation) or expectation.target is None:
            continue
        short, wanted = _folded(expectation.target.name), whole_words(expectation.target.name or "")
        for role, name in page:
            if role != expectation.target.role or _folded(name) == short or not wanted.search(name):
                continue
            if _folded(name) in _folded(goal) or any(said != short and whole_words(said).search(name) for said in acted):
                continue
            found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {HOLDS_ITS_NAME}'))
            break
    return found


def without_what_stays(goal: str, check: Check, seen: str | None) -> Check:
    """``check`` without what cannot be gone, where it says in another way that the same thing is closed."""
    held = [expectation for expectation, _flag in held_all_the_time(check, seen, goal)]
    if not held or not says_what_is_gone(check, seen):
        return check
    return check.model_copy(update={"expect": [e for e in check.expect if e not in held]})


def says_what_is_gone(check: Check, seen: str | None) -> bool:
    """Whether ``check`` expects a control to be gone that the page did not have: one of what the steps opened."""
    page = _named_on(seen)
    return any(
        _gone(e) and e.target is not None and not any(role == e.target.role and whole_words(e.target.name or "").search(name) for role, name in page)
        for e in check.expect
    )


def _named_on(seen: str | None) -> list[tuple[str, str]]:
    """The role and the name of each element of the pages in ``seen`` that has one."""
    return [(role, " ".join(name.replace('\\"', '"').split())) for role, name in _NAMED.findall(seen or "")]


def _gone(expectation: Expectation) -> bool:
    """``hidden``, or a count of none, of a role with a name on the whole page: what the replay looks for by a longer name too."""
    target = expectation.target
    if target is None or not (target.role and target.name) or target.within is not None or expectation.within is not None:
        return False
    return expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)


def _folded(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()
