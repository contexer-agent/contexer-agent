"""What a check expects to be gone: a control whose name another one on the page holds all the time (#346), and nothing else (#381).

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

The second is a check that says what is gone and nothing that must still be there: a page that is empty after "Delete" passes
it as well as one that deleted the row (``only_says_gone``). It is flagged, and the model that wrote it is asked once for one
expectation more. Code adds none: what has to stay is a part of what the person approves. Steps are no proof of the page,
because what is expected is read after the last one, and that may be the one that emptied it: "Yes" after "Delete", a search, a
switch pressed again. One case is plain: the check deletes the thing by name and then uses a control again that it had used before.

And what such a check has to say, "the other row is still there", held before the steps like all that stays. ``lint.py`` flags
a text that held before, so it asks here whether the text names another item (``another_stays``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.coverage import names_of, needs_its_target
from contexer.contract.filters import is_gone
from contexer.contract.openform import free_id, shuts_a_form
from contexer.pagefacts import rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step, holds, whole_words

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
ONLY_SAYS_GONE = (
    "everything it expects holds on an empty page too: it says what is gone, and not what must still be there, such as another row or the "
    "heading of the list"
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


# What takes a thing away for good. Not "Hide" or "Close": a later step may be the one that did it.
_REMOVES = re.compile(r"^\W*(?:delete|remove)\b", re.IGNORECASE)


def only_says_gone(check: Check) -> bool:
    """Whether ``check`` expects something to be gone, and an empty page passes all else that it expects (#381)."""
    reads = [expectation for expectation in check.expect if expectation.kind != "no_errors"]
    gone = [expectation for expectation in reads if is_gone(expectation)]
    return bool(gone) and all(holds_on_an_empty_page(expectation) for expectation in reads) and not _page_was_used_after(check, gone)


def holds_on_an_empty_page(expectation: Expectation) -> bool:
    """Whether ``expectation`` holds where the app shows nothing. False when that is not known: an address, a title, a style."""
    target = expectation.target
    if target is None or expectation.kind == "css":
        return False
    if is_any_page(target) and expectation.kind in ("visible", "count"):
        return True
    if expectation.within is not None or (target.within is not None and target.within.under):
        return False  # it fails where the item it looks in is not there (verification/runner.py)
    return not needs_its_target(expectation)


def is_any_page(target: Locator) -> bool:
    """Whether ``target`` is the page itself, which an error page has too."""
    return target.role == "document" or (target.css or "").strip().lower() in ("body", "html", ":root", "*")


def _page_was_used_after(check: Check, gone: Sequence[Expectation]) -> bool:
    """Whether a step after the ones that took all of ``gone`` away uses a control that the check had used before them.

    Such a control is a part of the page, so the page was there again. A new one may belong to the question "Delete" asks.
    """
    taken = [[at for at, step in enumerate(check.steps) if _removes(step, expectation)] for expectation in gone]
    if not all(taken):
        return False
    before = [step.target for step in check.steps[: min(at[0] for at in taken)] if step.target is not None]
    return any(step.target in before for step in check.steps[max(at[-1] for at in taken) + 1 :])


def _removes(step: Step, gone: Expectation) -> bool:
    """Whether ``step`` presses a "Delete" that names what is ``gone``, or that is inside it."""
    target = step.target
    if step.action != "click" or target is None or gone.target is None or not _REMOVES.match(target.name or target.text or target.label or ""):
        return False
    return any(holds(gone.target, said) for said in names_of(target))


def another_stays(check: Check, expectation: Expectation, seen: str | None) -> bool:
    """Whether the text ``expectation`` looks for is the name of another item than the one ``check`` expects to be gone.

    An item is a row of the page, or what the check itself typed. That it held before the steps is then the point: an app that
    takes away too much fails it. Not so of a mark, or of the very item that is acted on.
    """
    said = _folded(expectation.target.text if expectation.target is not None else "")
    gone = [name for other in check.expect if is_gone(other) for part in (other.target, other.within) for name in names_of(part)]
    if not said or not gone or any(said in _folded(name) for name in gone):
        return False
    typed = [step.value for step in check.steps if step.action == "fill"]
    return said in {_folded(name) for name in [*typed, *(row.name for row in rows_in(seen or ""))]}


def _folded(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()
