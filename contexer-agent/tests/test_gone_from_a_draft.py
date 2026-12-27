"""A drafted check expects "Save" to be gone, and the page has "Save profile and spending" all the time (#346).

``tests/test_gone_beside_a_longer_name.py`` is about the replay, which can only doubt such a check. Here the page is known
before anyone approves the check, so the person is told. The expectation stays: a page with "Archive" and "Archive all" looks
the same, and there the expectation is all that catches an app that archives nothing.

The model that wrote it is asked once whether it means the one called exactly that. Code takes no other answer.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.drafted import as_drafted, mended
from contexer.contract.gone import HOLDS_ITS_NAME, ONLY_SAYS_GONE, held_all_the_time
from contexer.contract.lint import check_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from tests.fakes import AgentScript, submit
from tests.loan_page import OPEN, shows

GOAL = 'Each saved loan has an "Edit" button that opens a form with "Save" and "Cancel". Cancel closes the form and changes nothing.'
SEEN = '- main:\n  - heading "Saved loans"\n  - button "Add loan"\n  - button "Save profile and spending"'
CANCEL = {"action": "click", "target": {"role": "button", "name": "Cancel"}}
BOTH = [shows("Balance $8,000")]


def gone(name: str, **more: Any) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"role": "button", "name": name}, **more}


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": steps or [OPEN, CANCEL], "expect": [*expect, *BOTH]})


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_the_person_is_told_and_what_can_be_expected_instead() -> None:
    check = _check(gone("Save"), gone("Cancel"))
    [(expectation, flag)] = held_all_the_time(check, SEEN, GOAL)
    assert expectation == check.expect[0]
    assert 'button "Save profile and spending"' in flag and HOLDS_ITS_NAME in flag and "one of the form's fields" in flag
    assert flag in check_flags(check, "Cancel closes the form", seen=SEEN, goal=GOAL)


@pytest.mark.parametrize(
    ("check", "goal", "seen"),
    [
        (_check(gone("Save")), GOAL, None),
        (_check(gone("Save")), GOAL, '- main:\n  - button "Unsave Milk"\n  - button "Save"\n  - heading "Save money"'),
        (_check(gone("Save")), GOAL + ' Take the button "Save profile and spending" away.', SEEN),
        (_check(gone("Save", within={"role": "dialog", "name": "Edit"})), GOAL, SEEN),
        # A "Delete Milk" that is still there is what this check is about.
        (_check(gone("Delete"), steps=[{"action": "click", "target": {"role": "button", "name": "Delete Milk"}}, CANCEL]), "A task can be deleted.", '- button "Delete Milk"'),
        # "No Delete button is left" means those of the rows too.
        (_check({"kind": "count", "target": {"role": "button", "name": "Delete"}, "max": 0}), "The list can be cleared.", '- button "Delete Milk"'),
    ],
)
def test_nothing_is_said_when_it_can_hold(check: Check, goal: str, seen: str | None) -> None:
    assert held_all_the_time(check, seen, goal) == []


def test_the_model_is_asked_which_one_it_means() -> None:
    old, new = _check(gone("Save"), gone("Cancel")), _check(gone("Save", exactly=True), gone("Cancel"))
    drafts = [("cancel", "Cancel closes the form", old)]
    [note] = [note for note in notes(GOAL, drafts, SEEN) if HOLDS_ITS_NAME in note.flag]
    assert note.check_id == "cancel" and '"exactly": true' in note.ask and note.against_the_page
    asked = ask_text([note], drafts, lambda text: f"<data>{text}</data>")
    assert f"<data>{note.flag}</data>" in asked  # it quotes a name of the page
    assert settle(GOAL, drafts, [("cancel", "Cancel closes the form", new)], SEEN) == [("cancel", "Cancel closes the form", new)]
    assert held_all_the_time(new, SEEN, GOAL) == [] and check_flags(new, "Cancel closes the form", seen=SEEN, goal=GOAL) == []


NO_ERRORS = {"kind": "no_errors"}
AGAIN = {"action": "goto", "value": "/loans"}


@pytest.mark.parametrize(
    ("last", "asked"),
    [
        ([CANCEL], True),
        ([{"action": "click", "target": {"text": "Close"}}], True),
        ([{"action": "press", "value": "Escape"}], True),
        ([CANCEL, {"action": "wait", "value": "200"}], True),
        ([CANCEL, AGAIN], True),
        ([CANCEL, OPEN], False),  # the form is open again
        ([{"action": "press", "value": "Enter"}], False),
        ([{"action": "click", "target": {"role": "button", "name": "Cancel subscription"}}], False),
    ],
)
def test_after_a_press_that_only_closes_the_form_that_it_is_closed_is_all_there_is_to_see(last: list[dict[str, Any]], asked: bool) -> None:
    check = Check.model_validate({"steps": [OPEN, *last], "expect": [gone("Save"), NO_ERRORS]})
    assert bool([note for note in notes(GOAL, [("cancel", "Cancel closes the form", check)], SEEN) if HOLDS_ITS_NAME in note.flag]) is asked


def _reopened(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": steps or [AGAIN, OPEN, CANCEL, AGAIN], "expect": list(expect)})


def test_a_form_is_closed_whatever_cancel_does_once_the_page_is_opened_again() -> None:
    """So a check that looks right after the press is added, and nothing is taken from the one that was drafted."""
    check = _reopened(gone("Save", exactly=True), gone("Balance"), *BOTH, NO_ERRORS)
    draft = ("cancel", "Cancel closes the form", check)
    [[first, (name, said, added)]] = mended(GOAL, [draft], SEEN)
    assert first == draft and name == "cancel-closed" and "before the page is opened again" in said
    assert added.steps == check.steps[:3] and [e.kind for e in added.expect] == ["hidden", "no_errors"]
    assert added.expect[0] == check.expect[0]
    # Drafts are mended more than once on their way.
    assert mended(GOAL, [first, (name, said, added)], SEEN) == [[first], [(name, said, added)]]


HEADING = {"kind": "visible", "target": {"role": "heading", "name": "Saved loans"}}
# A draft reads the page at "/", and those that the goal names (gate/grounding.py).
PAGES = f'- main:\n  - heading "Welcome"\n\nThe page at /loans:\n{SEEN}'


def _beside(check: Check, seen: str | None = PAGES) -> Check:
    [[_draft, (_name, _said, added)]] = mended(GOAL, [("cancel", "Cancel closes the form", check)], seen)
    return added


def test_the_check_that_is_added_says_too_what_the_draft_says_is_still_there() -> None:
    """Else it passes on an empty page (#381), and what the draft said of the page is lost on the way."""
    save = gone("Save", exactly=True)
    added = _beside(_reopened(save, HEADING, *BOTH, NO_ERRORS))
    assert [e.model_dump(exclude_none=True) for e in added.expect] == [save, HEADING, NO_ERRORS]
    assert check_flags(added, "Cancel closes the form", seen=PAGES, goal=GOAL) == []
    start = {"action": "goto", "value": "/"}
    assert len(_beside(_reopened(save, HEADING, steps=[OPEN, CANCEL, start]), SEEN).expect) == 2  # a check starts at "/"
    # Of another page, or of one that nobody read, code cannot tell: the check keeps its flag.
    elsewhere, link = {"action": "goto", "value": "/profile"}, {"action": "click", "target": {"role": "link", "name": "Loans"}}
    for check, seen in (
        (_reopened(save, HEADING), None),
        (_reopened(save, {"kind": "visible", "target": {"role": "heading", "name": "Your loans"}}), PAGES),
        (_reopened(save, {"kind": "visible", "target": {"role": "heading", "name": "Welcome"}}), PAGES),
        (_reopened(save, HEADING, steps=[OPEN, CANCEL, start]), PAGES),
        (_reopened(save, HEADING, steps=[AGAIN, OPEN, CANCEL, elsewhere]), PAGES),
        (_reopened(save, HEADING, steps=[OPEN, CANCEL, AGAIN]), PAGES),
        (_reopened(save, HEADING, steps=[AGAIN, link, OPEN, CANCEL, AGAIN]), PAGES),
        (_reopened(save, HEADING, steps=[AGAIN, OPEN, CANCEL, AGAIN, link]), PAGES),
    ):
        added = _beside(check, seen)
        assert [e.kind for e in added.expect] == ["hidden"] and check_flags(added, "x", seen=seen, goal=GOAL) == [ONLY_SAYS_GONE], check


@pytest.mark.parametrize(
    "check",
    [
        _reopened(gone("Save"), *BOTH),  # not said to be the one called exactly that: nothing has changed for it
        _reopened(gone("Save", exactly=True), *BOTH, steps=[AGAIN, OPEN, CANCEL]),  # it looks right after the press
        _reopened(gone("Save", exactly=True), *BOTH, steps=[AGAIN, OPEN, CANCEL, {"action": "wait", "value": "300"}]),
        _reopened(gone("Save", exactly=True), *BOTH, steps=[AGAIN, OPEN, {"action": "click", "target": {"role": "button", "name": "Save"}}, AGAIN]),
    ],
)
def test_no_check_is_added_when_there_is_nothing_more_to_see(check: Check) -> None:
    assert [len(parts) for parts in mended(GOAL, [("cancel", "Cancel closes the form", check)], SEEN)] == [1]


SAVE = {"action": "click", "target": {"role": "button", "name": "Save"}}
TYPE = {"action": "fill", "target": {"label": "Amount"}, "value": "8111"}


@pytest.mark.parametrize(
    ("beside", "taken"),
    [
        ([shows("Balance $8,111")], True),
        # What the page said before the steps, a control that is gone and no errors do not say that the press did anything.
        ([shows("Balance $8,000")], False),
        ([gone("Cancel")], False),
        ([{"kind": "hidden", "target": {"text": "Zzz"}}], False),
        ([{"kind": "count", "target": {"text": "Zzz"}, "max": 0}], False),
        ([{"kind": "no_errors"}], False),
        ([], False),
    ],
)
def test_when_the_steps_press_it_the_check_has_to_see_what_that_did(beside: list[dict[str, Any]], taken: bool) -> None:
    """ "See plans" and "Upgrade", with "Upgrade to Pro" still there: the dialog closes also when nobody was upgraded."""
    seen = SEEN + '\n  - text: Balance $8,000'

    def check(expected: dict[str, Any]) -> Check:
        return Check.model_validate({"steps": [OPEN, TYPE, SAVE], "expect": [expected, *beside]})

    old, new = check(gone("Save")), check(gone("Save", exactly=True))
    drafts = [("save", "Save keeps the new amount", old)]
    assert bool([note for note in notes(GOAL, drafts, seen) if HOLDS_ITS_NAME in note.flag]) is taken
    assert settle(GOAL, drafts, [("save", "x", new)], seen) == ([("save", "Save keeps the new amount", new)] if taken else drafts)
    assert len(held_all_the_time(old, seen, GOAL)) == 1
    # One the model wrote so by itself is shown to the person with the reason.
    flags = [flag for _e, flag in held_all_the_time(new, seen, GOAL)]
    assert flags == [] if taken else len(flags) == 1 and "nothing in it says that pressing it did anything" in flags[0]


def test_an_answer_that_changes_anything_else_is_not_taken() -> None:
    old = _check(gone("Save"), gone("Cancel"))
    drafts = [("cancel", "Cancel closes the form", old)]
    for answer in (
        _check(gone("Save", exactly=True)),  # "Cancel" is left out
        _check(gone("Save", exactly=True), gone("Cancel", exactly=True)),  # and here it was not asked about
        _check(gone("Save now", exactly=True), gone("Cancel")),
        _check(gone("Save", exactly=True), gone("Cancel"), steps=[OPEN]),
    ):
        assert settle(GOAL, drafts, [("cancel", "Cancel closes the form", answer)], SEEN) == drafts


def test_no_code_takes_the_expectation_out_and_no_answer_of_a_model() -> None:
    """A model that puts "Zzz is gone" or "Cancel is gone" in its place lets an app pass that a person would have failed."""
    drafts = [("cancel", "Cancel closes the form", _check(gone("Save"), gone("Cancel")))]
    for answer in (_check(gone("Cancel")), _check(gone("Zzz"), gone("Cancel")), _check(), _check(gone("Save profile and spending"))):
        assert settle(GOAL, drafts, [("cancel", "Cancel closes the form", answer)], SEEN) == drafts


@pytest.mark.anyio
async def test_both_drafters_keep_it() -> None:
    criterion = {"id": "cancel", "description": "Cancel closes the form"}
    check = _check(gone("Save"), gone("Cancel")).model_dump(exclude_none=True)
    contract = Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [{**criterion, "verification_method": "interactive_test", "check": check}]})
    [made] = as_drafted(contract, SEEN).criteria
    assert made.check is not None and [e.kind for e in made.check.expect] == ["hidden", "hidden", "visible"]
    model = AgentScript(intent=[submit(behaviours=["Cancel closes the form"], checks=[{**criterion, "check": check}])] * 3)
    [intents] = [c for c in (await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)).checks if c.id == "cancel"]
    assert [e.kind for e in intents.check.expect] == ["hidden", "hidden", "visible"]


def test_a_list_that_is_gone_after_a_click_is_expected_to_be_gone() -> None:
    """A page with "Archive all" beside "Archive": all that catches an app that archives nothing is the expectation that is flagged."""
    ask = {"action": "click", "target": {"role": "button", "name": "Archive"}}
    yes = {"action": "click", "target": {"role": "button", "name": "Yes"}}
    check = _check(gone("Archive"), gone("Yes"), steps=[ask, yes])
    goal = 'A report can be archived. "Archive" asks first, with "Yes" and "No".'
    drafts = [("once", "An archived report cannot be archived again", check)]
    seen = '- main:\n  - button "Archive all"'
    assert len(held_all_the_time(check, seen, goal)) == 1
    assert settle(goal, drafts, [("once", "x", _check(gone("Yes"), steps=[ask, yes]))], seen) == drafts
