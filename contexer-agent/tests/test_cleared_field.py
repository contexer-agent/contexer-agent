"""A goal that says what clearing a field does is checked (#655), and a count of a text says that it is there (#654).

The goal and the checks are those of a live draft on a page with two medicines.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from contexer.contract.amounts import NO_CENTS
from contexer.contract.emptied import NOT_EMPTIED
from contexer.contract.gaps import EDIT_NOT_CANCELLED, coverage_gaps
from contexer.contract.sendback import notes, settle
from contexer.verification.checks import Check
from tests.test_amounts_in_checks import CAR, OPEN, SEEN, _fill
from tests.test_amounts_in_checks import GO as TO_LOANS
from tests.test_amounts_in_checks import GOAL as LOANS
from tests.test_amounts_in_checks import SAVE as PAY

GOAL = (
    'On the Medicines page, let me correct a medicine. Each medicine in the list has an "Edit" button that opens a form with its current name, dose and '
    'instructions filled in, and the buttons "Save changes" and "Cancel". Clearing the instructions removes them from the list. A name or dose that is empty '
    'or only spaces is not saved and shows "Name and dose are required.". "Cancel" closes the form and changes nothing.'
)
GO = {"action": "goto", "value": "/app/medications"}
ROW = {"role": "listitem", "name": "Atorvastatin", "under": "Current medicines"}


def _press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def _type(field: str, value: str) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": field}, "value": value}


def _there(text: str, within: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": "count", "target": {"text": text}, "min": 1, **({"within": within} if within else {})}


def _none(text: str, within: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": "count", "target": {"text": text}, "max": 0, **({"within": within} if within else {})}


EDIT, SAVE, CANCEL, CLEAN = _press("Edit Atorvastatin"), _press("Save changes"), _press("Cancel"), {"kind": "no_errors"}
RENAMES = {"steps": [GO, EDIT, _type("Name", "q7k3v Cardolol"), _type("Dose", "40 mg"), SAVE], "expect": [_there("q7k3v Cardolol"), _there("40 mg"), _none("Atorvastatin"), CLEAN]}
CANCELS = {"steps": [GO, EDIT, _type("Name", "q7k3v Cardolol"), _type("Dose", "40 mg"), CANCEL], "expect": [_there("Atorvastatin"), _there("20 mg"), _none("q7k3v Cardolol"), CLEAN]}
SHOWS = {"steps": [GO, EDIT, _type("Instructions", "With food"), SAVE], "expect": [_there("With food", ROW), CLEAN]}
CLEARS = {
    "steps": [GO, EDIT, _type("Instructions", "With food"), SAVE, EDIT, _type("Instructions", ""), SAVE, GO],
    "expect": [_none("With food", ROW), _there("Atorvastatin", ROW), CLEAN],
}


def _checks(checks: dict[str, Any]) -> list[tuple[str, Check]]:
    return [(name, Check.model_validate(check)) for name, check in checks.items()]


def _said(marker: str, goal: str = GOAL, seen: str | None = None, **checks: Any) -> list[Any]:
    return [gap for gap in coverage_gaps(goal, _checks(checks), seen) if marker in gap.flag]


def test_a_field_the_goal_says_is_cleared_is_asked_for_and_the_check_that_clears_it_closes_it() -> None:
    [gap] = _said(NOT_EMPTIED, renames=RENAMES, cancels=CANCELS)
    assert '"instructions"' in gap.flag and 'the value ""' in gap.ask and gap.check_id == ""
    assert len(_said(NOT_EMPTIED, renames=RENAMES, shows=SHOWS)) == 1
    assert _said(NOT_EMPTIED, renames=RENAMES, clears=CLEARS) == []
    hidden = {**CLEARS, "expect": [{"kind": "hidden", "target": {"text": "With food"}}, _there("Atorvastatin")]}
    assert _said(NOT_EMPTIED, renames=RENAMES, hidden=hidden) == []


def test_it_goes_back_to_the_drafter_and_the_check_that_comes_is_kept() -> None:
    drafts = [(name, f"What {name} says", check) for name, check in _checks({"renames": RENAMES, "cancels": CANCELS})]
    assert any(NOT_EMPTIED in note.flag for note in notes(GOAL, drafts))
    more = [(name, f"What {name} says", check) for name, check in _checks({"clears": CLEARS})]
    assert [name for name, _d, _c in settle(GOAL, drafts, more)] == ["renames", "cancels", "clears"]


@pytest.mark.parametrize(
    "check",
    [
        {**CLEARS, "expect": [_there("Atorvastatin", ROW), CLEAN]},  # nothing is expected to be gone
        {**CLEARS, "expect": [_none("Bisoprolol"), CLEAN]},  # something else is
        {**CLEARS, "steps": [*CLEARS["steps"][:6], CANCEL]},  # emptied, and not saved
        {**CLEARS, "steps": [GO, EDIT, _type("Name", "With food"), SAVE, EDIT, _type("Name", ""), SAVE]},  # another field
        {**CLEARS, "steps": [GO, EDIT, _type("Instructions", ""), SAVE, EDIT, _type("Instructions", "With food"), SAVE]},  # the other way round
        {**CLEARS, "steps": [GO, EDIT, _type("Instructions", "With food"), CANCEL, EDIT, _type("Instructions", ""), SAVE]},  # it never was there
        {**CLEARS, "steps": [GO, EDIT, _type("Instructions", "With food"), _type("Instructions", ""), SAVE]},
        {**CLEARS, "steps": [GO, EDIT, _type("Instructions", "With food"), SAVE, _press("Edit Bisoprolol"), _type("Instructions", ""), SAVE]},  # another item
        {"steps": [GO, EDIT, _type("Name", "q7k3v"), _type("Instructions", ""), SAVE], "expect": [_none("Atorvastatin")]},  # a new name
        {"steps": [GO, EDIT, _type("Instructions", ""), SAVE], "expect": [_none("Name and dose are required.")]},  # a message
    ],
)
def test_a_check_that_does_not_show_it_closes_nothing(check: dict[str, Any]) -> None:
    assert len(_said(NOT_EMPTIED, seen='- listitem: Atorvastatin 20 mg After meals\n- text: Name and dose are required.', renames=RENAMES, check=check)) == 1


def _clears(value: str, gone: str, field: str = "Instructions") -> dict[str, Any]:
    return {"steps": [GO, EDIT, _type(field, value), SAVE, EDIT, _type(field, ""), SAVE], "expect": [_none(gone), _there("20 mg")]}


@pytest.mark.parametrize(
    "check",
    [
        _clears("2031-07-08", "Jul 8, 2031"),  # as the page writes it
        _clears("4321", "$4,321"),
        _clears("With food", "Instructions: With food"),
        _clears("With food", "Instructions:"),
        _clears("With food", "With food", "Instructions (optional)"),
        _clears("With food", "With food", "Directions"),  # the form has another word for it
        {**CLEARS, "steps": [*CLEARS["steps"][:7], _press("Edit Bisoprolol"), _type("Instructions", "At night"), SAVE]},
        {**CLEARS, "steps": [*CLEARS["steps"], EDIT], "expect": [{"kind": "value", "target": {"label": "Instructions"}, "equals": ""}]},
    ],
)
def test_a_right_check_closes_it_whatever_the_page_writes(check: dict[str, Any]) -> None:
    assert _said(NOT_EMPTIED, renames=RENAMES, check=check) == []


def test_a_text_that_was_there_from_the_start_need_not_be_typed_first() -> None:
    clears = {"steps": [GO, EDIT, _type("Instructions", ""), SAVE], "expect": [_none("After meals", ROW), _there("Atorvastatin", ROW)]}
    assert _said(NOT_EMPTIED, seen="- listitem: Atorvastatin 20 mg After meals", clears=clears) == []
    assert len(_said(NOT_EMPTIED, clears=clears)) == 1  # nobody knows that it was there


FORM = "An Edit form has the fields title, name, note, notes, due date, nickname, email, invoice, debt and instructions. "


@pytest.mark.parametrize(
    ("sentence", "field"),
    [
        ("If the note is cleared, it is no longer shown on the card.", "note"),
        ("When the due date is emptied it disappears.", "due date"),
        ("Emptying the nickname and saving removes it.", "nickname"),
        ("Clearing the note will remove it.", ""),
        ("Clearing the note removes its text from the card.", "note"),
        ("Leaving the note empty removes it.", "note"),
        ("If I clear the note and save, it is gone.", "note"),
        ("- Clearing the **note** removes\n  it from the card", "note"),
    ],
)
def test_the_field_is_named_as_the_goal_names_it(sentence: str, field: str) -> None:
    gaps = _said(NOT_EMPTIED, FORM + sentence, renames=RENAMES)
    assert [f'"{field or "note"}"' in gap.flag for gap in gaps] == [True]


@pytest.mark.parametrize(
    "sentence",
    [
        "Clearing the name does not remove the item.",
        "Clearing the name never removes it.",
        "Clearing the note doesn't delete it.",
        "Clearing the title must not delete it.",
        "If the title is cleared, the Save button is hidden.",
        "When the email is cleared, the error is gone.",
        "Clearing the name hides the suggestions.",
        "Clearing the note removes the error message.",
        "When the due date is cleared, the task is no longer overdue.",
        "When the due date is cleared, it is no longer overdue.",
        "Bug: clearing the note deletes the card.",
        "Clearing the note removes its badge.",
        "Once the invoice is cleared, it disappears.",
        "When a debt is cleared, it disappears from the list.",
        "Clearing the list removes them.",
        "Emptying the trash deletes them for good.",
        "Clearing the search removes it.",
        "When the cart is emptied, it is hidden.",
        "The note is cleared after adding a task.",
        'A "Clear note" button: clearing the note removes it.',
        "Clearing the name is refused.",
        "Clearing the calculator removes them.",  # nothing says that somebody types into it
    ],
)
def test_nothing_is_said_where_it_is_not_the_text_of_a_field_that_goes(sentence: str) -> None:
    assert _said(NOT_EMPTIED, FORM + sentence, renames=RENAMES) == []


def test_a_control_that_clears_the_field_is_pressed_and_another_one_is_no_matter() -> None:
    assert _said(NOT_EMPTIED, clears={"steps": [GO, EDIT, _press("Clear instructions"), SAVE], "expect": [_none("With food")]}) == []
    assert len(_said(NOT_EMPTIED, GOAL + ' "Clear filters" shows all of them.', renames=RENAMES)) == 1


@pytest.mark.parametrize("words", ["clearing the note ", "when the note ", "clearing the " + "note " * 40, "when the note is cleared ", "clearing the note removes it. ", "clearing the note" + " " * 300])
def test_a_long_goal_is_read_in_bounded_time(words: str) -> None:
    goal = (words * (65_000 // len(words) + 1))[:65_000]
    began = time.process_time()
    _said(NOT_EMPTIED, goal, renames=RENAMES)
    assert time.process_time() - began < 10


# -- a count says that a text is there (#654) ------------------------------------------------------------------------


def test_a_cancelled_edit_that_counts_the_old_text_is_one() -> None:
    assert _said(EDIT_NOT_CANCELLED, renames=RENAMES, cancels=CANCELS) == []


@pytest.mark.parametrize("expect", [[_none("Bisoprolol")], [_there("q7k3v Cardolol")], [{"kind": "count", "target": {"text": "Atorvastatin"}, "max": 3}]])
def test_a_count_that_says_nothing_of_the_old_text_is_none(expect: list[Any]) -> None:
    assert len(_said(EDIT_NOT_CANCELLED, renames=RENAMES, cancels={**CANCELS, "expect": expect})) == 1


def test_a_balance_that_is_counted_is_read_too() -> None:
    pays = {"steps": [TO_LOANS, OPEN, _fill("500"), PAY], "expect": [_there("Balance $7,500 | Rate 4.5%")]}
    assert len(_said(NO_CENTS, LOANS, SEEN, pays=pays)) == 1
    assert CAR not in str(pays)
