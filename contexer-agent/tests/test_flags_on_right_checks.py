"""Two flags said that no app can pass a check that a right app passes (#551).

"A filter that works hides it" and "the goal puts what is acted on first" compare the words of the goal with the names of
the controls. A flag goes to the model for the one correction a draft gets, so one that is wrong can make a right check worse.
Each check here passes in a right app, or could; what the flags were made for is still said, in the same words.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.filters import HIDDEN_BY_FILTER, is_filter
from contexer.contract.lint import check_flags
from contexer.contract.owndata import ORDER_AGAINST_GOAL, ORDER_ALREADY, ORDER_UNSAID
from contexer.contract.sendback import notes
from contexer.verification.checks import Check, Locator

Raw = dict[str, Any]
ABOUT = (HIDDEN_BY_FILTER, ORDER_AGAINST_GOAL, ORDER_ALREADY, ORDER_UNSAID)
A, B = "q7k3v alpha", "q7k3v beta"


def _item(name: str) -> Raw:
    return {"role": "listitem", "name": name}


def _press(control: str, item: str = "") -> Raw:
    return {"action": "click", "target": {"role": "button", "name": control, **({"within": _item(item)} if item else {})}}


def _fill(field: str, value: str, by: str = "placeholder") -> Raw:
    return {"action": "fill", "target": {by: field}, "value": value}


def _add(*names: str) -> list[Raw]:
    return [step for name in names for step in (_fill("What needs doing?", name), _press("Add"))]


def _said(goal: str, steps: list[Raw], *expect: Raw) -> list[str]:
    """Which of the flags are said of the check; the drafting model is sent no others."""
    check = Check.model_validate({"steps": steps, "expect": [*(expect or ({"kind": "visible", "target": _item(A)},)), {"kind": "no_errors"}]})
    said = [marker for flag in check_flags(check, goal=goal) for marker in ABOUT if marker in flag]
    assert said or not [note for note in notes(goal, [("c", "", check)]) if any(marker in note.flag for marker in ABOUT)]
    return said


GONE = {"kind": "hidden", "target": _item(A)}
BY_TEXT = {"kind": "order", "target": {"role": "listitem"}}


def _before(first: str, second: str) -> Raw:
    return {"kind": "order", "target": _item(first), "before": _item(second)}


# -- a filter that keeps what an item is as it is added ----------------------------------------------------------


@pytest.mark.parametrize(
    ("goal", "toggle", "control"),
    [
        ("'Active' shows only the tasks that are not completed.", "Active", "Complete"),
        ("'Active' shows only the tasks that aren't completed.", "Active", "Complete"),
        ("'Hide done' shows only the tasks that are not done.", "Hide done", "Done"),
        ("'Hide done' shows only tasks that still need to be done.", "Hide done", "Done"),
        ("'To do' shows just the tasks without a done mark.", "To do", "Done"),
        ("'Unread' shows only the unread letters.", "Unread", "Mark unread"),
        ("An 'Open only' toggle shows just the open tickets.", "Open only", "Open"),
        ("A 'Not pinned only' toggle.", "Not pinned only", "Pin"),
        ("'Mine' shows only the tasks I added.", "Mine", "Complete task"),  # "task" is the thing, not what was done to it
    ],
)
def test_a_new_item_is_not_hidden_by_a_filter_that_keeps_what_was_not_done_yet(goal: str, toggle: str, control: str) -> None:
    assert _said(goal, [*_add(A), _press(toggle), _press(control, A)], GONE) == []


def test_the_last_word_of_a_quoted_name_is_no_filter_of_its_own() -> None:
    goal = "'Hide done' shows only the open tasks. Favourites shows just the starred ones."
    assert is_filter(Locator(role="button", name="Hide done"), goal) and is_filter(Locator(role="button", name="Favourites"), goal)
    assert not is_filter(Locator(role="button", name="Done"), goal)


NOTES = "A 'With notes only' toggle shows just the entries that have a note."


@pytest.mark.parametrize("by", ["placeholder", "label"])
def test_what_is_typed_as_the_item_is_added_may_be_what_the_filter_keeps(by: str) -> None:
    edit = [_press("With notes only"), _press("Edit note", A)]
    assert _said(NOTES, [_fill("Name", A), _fill("Note", "call back", by), _press("Add"), *edit]) == []
    assert _said(NOTES, [_fill("Note", "call back", by), _fill("Name", A), _press("Add"), *edit]) == []
    # The note is another entry's: it was opened there, and nothing is typed into this one.
    other = [*_add(A, B), _press("Add note", B), _fill("Note", "call back", by), _press("Save note")]
    assert _said(NOTES, [*other, _press("With notes only"), _press("Add note", A)]) == [HIDDEN_BY_FILTER]
    assert _said(NOTES, [_press("Add note", B), _fill("Name", A), _fill("Note", "call back", by), _press("Add"), *edit]) == []


def test_what_is_chosen_as_the_item_is_added_may_be_too() -> None:
    goal = "An 'Urgent only' toggle shows just the urgent tasks. 'Make urgent' marks a task."
    urgent = {"action": "check", "target": {"role": "checkbox", "name": "Urgent"}}
    chosen = {"action": "select", "target": {"label": "Kind"}, "value": "Urgent"}
    last = [_press("Urgent only"), _press("Make urgent", A)]
    for how in (urgent, chosen):
        assert _said(goal, [_fill("Name", A), how, _press("Add"), *last]) == []
    assert _said(goal, [*_add(A), *last]) == [HIDDEN_BY_FILTER]


def test_an_item_the_mark_was_set_on_is_known_by_its_name_in_the_control_and_by_a_longer_name() -> None:
    goal = "A 'Pinned only' toggle shows just the pinned entries."
    on = _press("Pinned only")
    assert _said(goal, [*_add(A), _press(f"Pin {A}"), on, _press("Unpin", A)], GONE) == []
    assert _said(goal, [*_add(A), _press("Pin", A), on, _press("Unpin", f"Pinned {A}")], GONE) == []
    # Another item's mark, or a press on the item itself, gives this one nothing; nor does a mark that was taken back.
    assert _said(goal, [*_add(A), _press("Pin", A), _press("Unpin", A), on, _press("Pin", A)]) == [HIDDEN_BY_FILTER]
    assert _said(goal, [*_add(A, B), _press(f"Pin {B}"), on, _press("Pin", A)]) == [HIDDEN_BY_FILTER]
    assert _said(goal, [*_add(A), {"action": "click", "target": _item(A)}, on, _press("Pin", A)]) == [HIDDEN_BY_FILTER]


@pytest.mark.parametrize(
    ("goal", "toggle", "control"),
    [
        ("A 'Starred only' toggle shows just the starred tasks.", "Starred only", "Star"),
        ("'Favourites' shows only the starred tasks.", "Favourites", "Star task"),
        ("'Completed' shows only the completed tasks.", "Completed", "Complete task"),
        ("'Done only' shows the done tasks.", "Done only", "Done"),
        (NOTES, "With notes only", "Add note"),
        ("'Noted' shows just the entries with a note. 'Add note' adds a note.", "Noted", "Add note"),
    ],
)
def test_an_item_that_was_given_nothing_is_still_said_to_be_hidden(goal: str, toggle: str, control: str) -> None:
    assert _said(goal, [*_add(A), _press(toggle), _press(control, A)]) == [HIDDEN_BY_FILTER]


# -- what the goal puts first -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("goal", "control"),
    [
        ("Open tasks are shown first, then the completed ones.", "Complete"),
        ("Open tasks are shown first and the completed ones below.", "Complete"),
        ("A 'Complete' button marks a task completed. Open ones are shown first.", "Complete"),
        ("Clicking 'Complete' puts the open tasks first.", "Complete"),
        ("Tasks still to be completed are listed first.", "Complete"),
        ("New tasks are shown first.", "Complete task"),
        ("Urgent tasks are shown first. 'Complete task' marks a task.", "Complete task"),
        ("Urgent tasks come first, followed by completed tasks.", "Complete"),
        ("Unread letters are shown before the others.", "Mark unread"),
    ],
)
def test_the_goal_puts_something_else_first_than_what_was_acted_on(goal: str, control: str) -> None:
    steps = [*_add(A, B), _press(control, B)]
    assert _said(goal, steps, _before(A, B)) == []
    assert _said(goal, steps, BY_TEXT) == []


PINNED = "Pinned entries are listed first."


def test_a_control_that_is_pressed_twice_may_have_taken_it_back() -> None:
    twice = [*_add(A, B), _press("Pin", B), _press("Pin", B)]
    for expect in (_before(B, A), BY_TEXT):
        assert _said(PINNED, twice, expect) == []
    # Where the check says itself that the mark is off, the order is the one new items have (#601).
    [undecided] = _said(PINNED, twice, _before(A, B))
    assert undecided != ORDER_AGAINST_GOAL and "does not say where those go" in undecided
    # Pressed a third time it is on again, whichever of the two the control does; and each of two items has its own.
    assert _said(PINNED, [*_add(A, B), *[_press("Pin", B)] * 3], _before(A, B)) == [ORDER_AGAINST_GOAL]
    assert _said(PINNED, [*_add(A, B, "q7k3v gamma"), _press("Pin", B), _press("Pin", "q7k3v gamma")], _before(A, B)) == [ORDER_AGAINST_GOAL]
    ticked = {"action": "check", "target": {"role": "checkbox", "name": "Pin", "within": _item(B)}}
    assert _said(PINNED, [*_add(A, B), ticked, ticked], _before(A, B)) == [ORDER_AGAINST_GOAL]


@pytest.mark.parametrize(
    ("goal", "control"),
    [
        (PINNED, "Pin"),
        ("Pinned entries come first, then the rest.", "Pin entry"),
        ("First the pinned entries, then the rest.", "Pin"),
        ("Completed tasks are listed before the others.", "Complete task"),
        ("Done tasks are listed first.", "Mark done"),
        ("Cards with notes are listed first. 'Add note' adds a note.", "Add note"),
    ],
)
def test_an_order_against_what_the_goal_puts_first_is_still_flagged(goal: str, control: str) -> None:
    assert _said(goal, [*_add(A, B), _press(control, B)], _before(A, B)) == [ORDER_AGAINST_GOAL]


def test_what_is_said_of_one_item_is_left_to_the_replay() -> None:
    """The wish and the report of a fault have the same words, and the flag has the check turned round."""
    steps = [*_add(A, B), _press("Pin", B)]
    for goal in ("When I pin an entry, it is shown first.", "Clicking 'Pin' moves the entry to the top.", "When I pin an entry it jumps to the top. I do not want that."):
        assert _said(goal, steps, _before(A, B)) == [], goal
