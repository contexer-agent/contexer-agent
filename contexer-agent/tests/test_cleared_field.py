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
    ],
)
def test_a_check_that_does_not_show_it_closes_nothing(check: dict[str, Any]) -> None:
    assert len(_said(NOT_EMPTIED, renames=RENAMES, check=check)) == 1


def test_a_text_that_was_there_from_the_start_need_not_be_typed_first() -> None:
    clears = {"steps": [GO, EDIT, _type("Instructions", ""), SAVE], "expect": [_none("After meals", ROW), _there("Atorvastatin", ROW)]}
    assert _said(NOT_EMPTIED, clears=clears) == []


@pytest.mark.parametrize(
    ("sentence", "asked"),
    [
        ("If the note is cleared, it is no longer shown on the card.", True),
        ("When the due date is emptied the badge disappears.", True),
        ("Emptying the nickname field and saving it hides the line.", True),
        ("Clearing the list removes every task.", False),
        ("Clearing the search shows all of them.", False),
        ("When the cart is emptied, the total is hidden.", False),
        ("The field is cleared after adding a task.", False),
        ('A "Clear note" button: clearing the note removes it.', False),
        ("Clearing the name is refused.", False),
        ("Clearing completed tasks removes them.", False),
    ],
)
def test_only_a_field_whose_text_goes_is_asked_for(sentence: str, asked: bool) -> None:
    assert bool(_said(NOT_EMPTIED, sentence, renames=RENAMES)) is asked


def test_a_control_that_clears_is_pressed_and_not_typed() -> None:
    assert _said(NOT_EMPTIED, clears={"steps": [GO, EDIT, _press("Clear instructions"), SAVE], "expect": [_none("With food")]}) == []


@pytest.mark.parametrize("words", ["clearing the a ", "when the a ", "clearing the " + "a " * 40, "when the a is cleared "])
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
