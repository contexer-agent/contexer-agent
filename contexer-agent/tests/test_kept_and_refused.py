"""Two things a goal says and a draft left out without a word, seen live on one goal (#443, #444).

"The new values are still there after reloading": no check typed a value, saved it, opened the page again and looked. Two
pressed "Save" with nothing typed. "Empty, zero or negative is not saved": one check typed 0. An app that changes only the page,
and one that saves -500, passed them all.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.gaps import gap_flags
from contexer.contract.lint import check_flags
from contexer.contract.sendback import notes, settle
from contexer.verification.checks import Check
from tests.loan_page import GOAL, OPEN, shows

SEEN = "\n".join(
    [
        "- main:",
        '  - heading "Saved loans"',
        "  - paragraph: Car loan",
        "  - paragraph: Balance $8,000 | Rate 4.5%",
        '  - button "Delete Car loan"',
        "  - paragraph: Student loan",
        "  - paragraph: Balance $20,000 | Rate 6%",
        '  - button "Delete Student loan"',
    ]
)
AMOUNT = {"label": "Amount"}
AGAIN = {"action": "goto", "value": "/loans"}
NO_ERRORS = {"kind": "no_errors"}
MESSAGE = shows("Enter an amount greater than 0.")


def press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def types(value: str, **target: str) -> dict[str, Any]:
    return {"action": "fill", "target": target or AMOUNT, "value": value}


def gone(text: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"text": text}}


def check(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": list(expect)})


SAVE, CANCEL = press("Save"), press("Cancel")
SAVED = check([AGAIN, OPEN, types("9500"), SAVE], shows("Balance $9,500 | Rate 4.5%"), gone("Balance $8,000 | Rate 4.5%"))
KEPT = check([AGAIN, OPEN, types("9600"), SAVE, AGAIN], shows("Balance $9,600 | Rate 4.5%"), gone("Balance $8,000 | Rate 4.5%"))
NOTHING_TYPED = check([AGAIN, OPEN, SAVE, AGAIN], shows("Balance $8,000 | Rate 4.5%"), NO_ERRORS)
ZERO = check([AGAIN, OPEN, types("0"), SAVE], MESSAGE)
CANCELLED = check([AGAIN, OPEN, types("7000"), CANCEL], shows("Balance $8,000 | Rate 4.5%"), gone("Balance $7,000 | Rate 4.5%"))
OPENED = check([AGAIN, OPEN], {"kind": "value", "target": AMOUNT, "equals": "8000"})
# As drafted by DeepSeek V4.1.
LIVE = {"after-reload": NOTHING_TYPED, "zero": ZERO, "opens": OPENED, "saves": SAVED, "cancel": CANCELLED}


def gaps(checks: dict[str, Check], goal: str = GOAL, seen: str | None = SEEN) -> list[str]:
    return gap_flags(goal, list(checks.items()), seen)


def kept(checks: dict[str, Check], goal: str = GOAL) -> list[str]:
    return [flag for flag in gaps(checks, goal) if "after the page is opened again" in flag]


def refused(checks: dict[str, Check], goal: str = GOAL) -> list[str]:
    return [flag for flag in gaps(checks, goal) if "is refused" in flag]


# -- a change that is kept ---------------------------------------------------------------------------------------------


def test_a_change_nobody_looks_for_after_a_reload_is_named() -> None:
    [flag] = kept(LIVE)
    assert "[saves]" in flag
    assert kept({**LIVE, "kept": KEPT}) == []


@pytest.mark.parametrize(
    ("goal", "said"),
    [
        ("Notes can be edited, and an edit survives a refresh.", True),
        ("Notes can be edited. Changes persist.", True),
        ("Each loan can be edited; on reload it shows the new amount.", True),
        ("Notes can be edited.", False),
        ("Notes can be edited and the list updates without reloading the page.", False),
        ("Notes can be edited. Nothing has to be remembered: drafts do not persist.", False),
        ('Notes can be edited, and a "Refresh" button loads the list again.', False),
        ('The sign-in form has a "Remember me" box. Notes can be edited.', False),
    ],
)
def test_only_when_the_goal_says_so(goal: str, said: bool) -> None:
    assert bool(kept({"saves": SAVED}, goal)) is said


@pytest.mark.parametrize(
    "look",
    [
        check([AGAIN, OPEN, types("9600"), SAVE, {"action": "wait", "value": "300"}, AGAIN], shows("$9,600")),
        check([AGAIN, OPEN, types("9600"), SAVE, AGAIN, OPEN], {"kind": "value", "target": AMOUNT, "equals": "9600"}),
        check([AGAIN, OPEN, types("9600"), SAVE, {"action": "request", "value": "GET /api/loans"}], {"kind": "body", "contains": "9600"}),
        check([AGAIN, OPEN, types("9600"), {"action": "press", "target": AMOUNT, "value": "Enter"}, AGAIN], shows("$9,600")),
    ],
)
def test_what_counts_as_looking(look: Check) -> None:
    assert kept({**LIVE, "look": look}) == []


@pytest.mark.parametrize(
    "look",
    [
        check([AGAIN, OPEN, types("9600"), AGAIN], shows("$9,600")),  # nothing was saved
        check([AGAIN, OPEN, types("9600"), CANCEL, AGAIN], shows("$9,600")),
        check([AGAIN, OPEN, types("9600"), SAVE, AGAIN], shows("Balance $20,000 | Rate 6%")),
        check([AGAIN, OPEN, types("9600"), SAVE, AGAIN], gone("Balance $8,000 | Rate 4.5%")),  # an empty page says that too
        check([AGAIN, OPEN, types("9600"), SAVE, AGAIN], NO_ERRORS),
    ],
)
def test_what_does_not(look: Check) -> None:
    assert len(kept({**LIVE, "look": look})) == 1


def test_a_refused_value_and_a_search_are_no_change() -> None:
    assert kept({"zero": ZERO, "opens": OPENED}) == []
    search = check([AGAIN, types("milk", label="Search notes"), {"action": "press", "target": {"label": "Search notes"}, "value": "Enter"}], shows("Buy milk"))
    assert kept({"search": search}, "Notes can be searched. Notes are still there after a reload.") == []


def test_the_model_is_asked_once_and_only_such_a_check_is_taken() -> None:
    drafts = [(name, name, made) for name, made in LIVE.items()]
    [note] = [note for note in notes(GOAL, drafts, SEEN) if "after the page is opened again" in note.flag]
    assert note.check_id == "" and "goto" in note.ask
    ids = [name for name, _d, _c in settle(GOAL, drafts, [("kept", "The new amount is there after a reload", KEPT)], SEEN)]
    assert ids == [*LIVE, "kept"]
    for hollow in (NOTHING_TYPED, check([AGAIN, OPEN, types("9600"), SAVE, AGAIN], shows("Balance $20,000 | Rate 6%"))):
        assert [name for name, _d, _c in settle(GOAL, drafts, [("kept", "x", hollow)], SEEN)] == list(LIVE)


# -- "Save" with nothing typed -----------------------------------------------------------------------------------------


def said_of(made: Check, seen: str | None = SEEN) -> list[str]:
    return [flag for flag in check_flags(made, "Edited values are still shown after a reload", seen=seen, goal=GOAL) if "puts nothing into" in flag]


def test_a_save_of_nothing_is_flagged() -> None:
    [flag] = said_of(NOTHING_TYPED)
    assert 'button "Save"' in flag and "does nothing" in flag


@pytest.mark.parametrize(
    ("made", "seen"),
    [
        (NOTHING_TYPED, None),  # what the page had before is not known
        (SAVED, SEEN),
        (check([AGAIN, OPEN, {"action": "check", "target": {"label": "Paid"}}, SAVE], shows("Balance $8,000 | Rate 4.5%")), SEEN),
        (check([AGAIN, OPEN, SAVE], shows("Loan saved")), SEEN),  # the page did not say that before
        (check([AGAIN, OPEN, SAVE], shows("Balance $8,000 | Rate 4.5%"), {"kind": "hidden", "target": AMOUNT}), SEEN),  # that the form closes can fail
        (check([AGAIN, OPEN, SAVE], gone("Balance $8,000 | Rate 4.5%")), SEEN),  # nor does a text that is to go stay by itself
        (check([AGAIN, OPEN, press("Show history")], shows("Balance $8,000 | Rate 4.5%")), SEEN),  # that saves nothing by its name
        (check([AGAIN, OPEN, CANCEL], shows("Balance $8,000 | Rate 4.5%")), SEEN),
        (check([AGAIN, press("Delete Car loan"), press("Confirm")], shows("Student loan")), SEEN),  # the others stay
        (check([AGAIN, OPEN, SAVE, {"action": "request", "value": "GET /api/loans"}], {"kind": "body", "contains": "8000"}), SEEN),
    ],
)
def test_and_nothing_else(made: Check, seen: str | None) -> None:
    assert said_of(made, seen) == []


# -- every value the goal refuses --------------------------------------------------------------------------------------


def test_the_values_no_check_tries_are_named() -> None:
    flags = refused(LIVE)
    assert len(flags) == 2 and "empty" in flags[0] and "negative" in flags[1]
    empty, negative = check([AGAIN, OPEN, types(""), SAVE], MESSAGE), check([AGAIN, OPEN, types("-0.01"), SAVE], MESSAGE)
    assert len(refused({**LIVE, "empty": empty})) == 1 and len(refused({**LIVE, "negative": negative})) == 1
    assert refused({**LIVE, "empty": empty, "negative": negative}) == []


@pytest.mark.parametrize(
    ("goal", "missing"),
    [
        ('An amount that is empty, zero or negative is not saved and shows "Enter an amount".', ["empty", "negative"]),
        ("Blank or zero amounts are rejected.", ["empty"]),
        ("The amount must not be zero, negative or empty.", ["negative", "empty"]),
        ("Reject zero/negative prices.", ["negative"]),
        ("A zero or a negative price is an error.", ["negative"]),
        ("A price of zero is not saved.", []),  # one value, and it is tried
        ("There are no empty, broken or grey cards. Bad input is an error.", []),
        ("Rows that are empty or zero are left out of the sum.", []),  # nobody types those
        ("An empty title is not saved. Zero results show a message.", []),  # two sentences about two things
        ("The list may be empty. A zero or negative price is allowed.", []),
    ],
)
def test_which_goals_name_several(goal: str, missing: list[str]) -> None:
    flags = refused({"zero": ZERO}, goal)
    assert [next(word for word in ("empty", "negative", "zero") if f" {word} " in flag.split(":")[0]) for flag in flags] == missing


def test_a_value_counts_only_when_it_is_saved_and_the_page_is_read() -> None:
    typed_only = check([AGAIN, OPEN, types("-5")], MESSAGE)
    read_nothing = check([AGAIN, OPEN, types("-5"), SAVE], NO_ERRORS)
    elsewhere = check([AGAIN, types("-5", label="Search loans"), SAVE], MESSAGE)
    for made in (typed_only, read_nothing, elsewhere):
        assert len(refused({**LIVE, "negative": made})) == 2


@pytest.mark.parametrize("between", [[CANCEL], [AGAIN], [CANCEL, AGAIN]])
def test_a_value_that_was_given_up_before_the_save_is_not_saved(between: list[dict[str, Any]]) -> None:
    given_up = check([AGAIN, OPEN, types("0"), *between, OPEN, types("9500"), SAVE], shows("Balance $9,500 | Rate 4.5%"))
    assert len(refused({"saves": SAVED, "zero": given_up})) == 3  # "zero" too
    typed_and_left = check([AGAIN, OPEN, types("9500"), *between, OPEN, SAVE, AGAIN], shows("Balance $9,500 | Rate 4.5%"))
    assert kept({"saves": SAVED, "after-reload": typed_and_left}) == kept({"saves": SAVED}) != []


def test_of_two_values_typed_into_one_field_the_last_is_saved() -> None:
    corrected = check([AGAIN, OPEN, types("0"), types("9500"), SAVE], shows("Balance $9,500 | Rate 4.5%"))
    assert len(refused({"saves": SAVED, "zero": corrected})) == 3


def test_all_are_named_when_none_is_tried_and_none_when_no_check_types_anything() -> None:
    assert len(refused({"saves": SAVED})) == 3
    assert refused({"opens": OPENED}) == []


def test_each_missing_value_lets_in_one_check() -> None:
    drafts = [(name, name, made) for name, made in {**LIVE, "kept": KEPT}.items()]
    asked = [note for note in notes(GOAL, drafts, SEEN) if "is refused" in note.flag]
    assert len(asked) == 2 and all("[zero]" in note.ask for note in asked)
    empty, negative = check([AGAIN, OPEN, types(""), SAVE], MESSAGE), check([AGAIN, OPEN, types("-5"), SAVE], MESSAGE)
    again = check([AGAIN, OPEN, types("-6"), SAVE], MESSAGE)
    ids = [name for name, _d, _c in settle(GOAL, drafts, [("e", "empty", empty), ("n", "negative", negative), ("m", "more", again)], SEEN)]
    assert ids == [*LIVE, "kept", "e", "n"]


RECORD = press("Record payment Car loan")
PAY = press("Save payment")
PAID_GOAL = 'A loan has a "Record payment" button. An amount that is empty, zero or negative is not saved and shows "Enter an amount greater than 0.".'
PAID = check([AGAIN, RECORD, types("100"), PAY], shows("Balance $7,900"))


def _empty(untouched: Check, goal: str = PAID_GOAL) -> bool:
    flags = gap_flags(goal, [("paid", PAID), ("untouched", untouched)], SEEN)
    return any("an empty value is refused" in flag for flag in flags)


def test_a_form_that_is_opened_and_saved_untouched_saves_the_empty_value() -> None:
    """Seen live: the draft pressed "Save payment" with nothing typed and read the message, and was told nothing checks it."""
    assert not _empty(check([AGAIN, RECORD, PAY], MESSAGE))


@pytest.mark.parametrize(
    "untouched",
    [
        check([AGAIN, RECORD, PAY], shows("Balance $8,000 | Rate 4.5%")),  # the refusal is not read
        check([AGAIN, RECORD, PAY], gone("Enter an amount greater than 0.")),
        check([AGAIN, RECORD, CANCEL], MESSAGE),  # nothing is saved
        check([AGAIN, PAY], MESSAGE),  # no form was opened
        check([AGAIN, press("Edit Car loan"), PAY], MESSAGE),  # its fields open with values in them
        check([AGAIN, RECORD, types("0"), PAY], MESSAGE),
    ],
    ids=["no message", "message gone", "cancelled", "not opened", "an edit", "a zero"],
)
def test_what_does_not_save_an_empty_field_is_still_told(untouched: Check) -> None:
    assert _empty(untouched)


def test_the_name_of_the_button_that_is_pressed_is_no_message() -> None:
    goal = PAID_GOAL.replace("button.", 'button that opens a form with "Save payment".')
    assert _empty(check([AGAIN, RECORD, PAY], {"kind": "visible", "target": {"role": "button", "name": "Save payment"}}), goal)
