"""A control a check expects to be gone, on a page where another one holds its name all the time (#346).

Seen live twice: a form has "Save" and "Cancel", and the page has always had a button "Save profile and spending". Four
checks of two drafts pressed "Cancel" or "Save" and expected ``button "Save" is hidden``. Where nothing is called exactly
"Save" the longer name is used in its place (``verification/runner.py``, #298), so no app could pass. One run renamed the
other button for it. The other spent its last coding turn on it and ended as failed, with everything else proven.

The draft knows it from the page it was made from, and tells the person who approves the check. The expectation is not taken
out, and no other is put in its place: with "Archive" and "Archive all" the page looks the same, and there it is all that
catches an app that archives nothing. In a run the check is doubted when that is all that failed in it
(``crew/checkfacts.py: held_before``), and a person decides.

But the check can say which one it means: ``"exactly": true`` (``Expectation.exactly``). The model that wrote it is asked once
(``sendback.py``), and nothing but that key is taken from its answer. Not asked, and flagged, where that would let a wrong app
pass: "See plans" and "Upgrade" close their dialog also when nobody was upgraded, and "Upgrade to Pro" in the header is what
says so. So the steps have to end with "Cancel" or the like, or the check has to see something the page did not have before.

And once the page is opened again every form is closed, whatever "Cancel" does. A third of the drafts looked only then. Such a
check gets another one beside it that looks right after the press (``closed_before_a_reload``).

Nothing is said when a step of the check acts on the longer name, or the goal says it: "Delete Milk" that is still there is
what such a check is about, and a goal may take the longer one away. Nor of a count of none: "no Delete button is left"
means those of the rows too.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.openform import free_id, shuts_a_form
from contexer.verification.checks import Check, Expectation, whole_words

# A drafted check: its id, what it is said to prove, and the check (``sendback.py: Drafted``).
_Drafted = tuple[str, str, Check]

HOLDS_ITS_NAME = (
    "and where nothing is called exactly the shorter name the longer one is used in its place, so this cannot hold while that is on the "
    "page. To say that a form is closed, expect one of the form's fields to be gone"
)
ONLY_GONE = (
    "which is not looked at. The one called exactly that goes with its form whatever the app did, and nothing in it says that pressing "
    "it did anything: expect what the page then shows"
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
            if not expectation.exactly:
                found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {HOLDS_ITS_NAME}'))
            elif not may_say_exactly(check, seen):
                found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {ONLY_GONE}'))
            break
    return found


def may_say_exactly(check: Check, seen: str | None) -> bool:
    """Whether ``check`` proves something when only the one called exactly that has to be gone.

    It does when its last step closes the form without saving: then that it is closed is all there is to see. Else it has
    to see a text or a value that the page did not have before. A control does not count: "Edit" is there either way.
    """
    acting = [step for step in check.steps if step.action not in ("goto", "wait")]
    if acting and shuts_a_form(acting[-1]):
        return True
    page = _folded((seen or "").replace('\\"', '"'))
    for expectation in check.expect:
        target = expectation.target
        if expectation.kind in ("hidden", "no_errors") or expectation.max == 0:
            continue
        shown = target.text if target is not None else None
        if any(_folded(said) not in page for said in (shown, expectation.equals, expectation.contains) if said):
            return True
    return False


def closed_before_a_reload(drafts: Sequence[_Drafted]) -> list[list[_Drafted]]:
    """Each of ``drafts``, and beside one that opens the page again after it closed a form a check that does not.

    Only for what is expected to be gone as the one called exactly that. The draft itself stays as it is. Nothing is added
    when a check of ``drafts`` looks there already.
    """
    found = [[draft] for draft in drafts]
    taken = {check_id for check_id, _d, _c in drafts}
    for at, (check_id, description, check) in enumerate(drafts):
        gone = [expectation for expectation in check.expect if expectation.exactly]
        pressed = max((n for n, step in enumerate(check.steps) if shuts_a_form(step)), default=None)
        if not gone or pressed is None or "goto" not in {step.action for step in check.steps[pressed + 1 :]}:
            continue
        steps = check.steps[: pressed + 1]
        if any(other.steps == steps and all(e in other.expect for e in gone) for _i, _d, other in drafts):
            continue
        name = free_id(f"{check_id}-closed", taken)
        taken.add(name)
        said = f"{description.strip().rstrip('.')}: right after {steps[-1].describe()}, before the page is opened again."
        expect = [*gone, *(e for e in check.expect if e.kind == "no_errors")]
        found[at].append((name, said, check.model_copy(update={"steps": steps, "expect": expect})))
    return found


def _folded(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()
