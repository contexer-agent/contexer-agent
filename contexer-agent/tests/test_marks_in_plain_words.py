"""A flag that no right app passes a check stands on a sentence of the goal, so only a plain one is read (#551, #579).

Two versions looked for words ("first", "before", "only") and listed the exceptions. A review of each found some twenty right
checks that were called impossible, and the drafting model is told to replace such a check. Now a few forms are read word for
word, and another wording says nothing. The first table of each pair is made of what those reviews found.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.filters import HIDDEN_BY_FILTER
from contexer.contract.lint import check_flags
from contexer.contract.marks import keeps_marked, mark_of, puts_first, says_no_other_place
from contexer.contract.owndata import ORDER_AGAINST_GOAL, ORDER_UNSAID
from contexer.contract.sendback import settle
from contexer.verification.checks import Check

Raw = dict[str, Any]

SOMETHING_ELSE_IS_FIRST = [
    # The third review: the mark stands in the sentence, and something else is what comes first.
    ("Completed tasks move to the bottom. The number of completed tasks is shown at the top.", "Complete"),
    ("The done count is shown at the top.", "Done"),
    ("Show done tasks newest first, below the open ones.", "Mark as done"),
    ("Starred mails are shown with the newest first.", "Star"),
    ("The cart is always shown at the top of the page.", "Add to cart"),
    ("'Duplicate' adds a copy to the top of the list.", "Duplicate"),
    ("Clicking 'Duplicate' puts a copy at the top.", "Duplicate"),
    ("'Reply' puts my answer at the top.", "Reply"),
    ("Clicking 'Complete' scrolls to the top.", "Complete"),
    ("When I complete a task, a message appears at the top.", "Complete"),
    ("When I complete a task, the next one moves to the top.", "Complete"),
    ("A progress bar for completed tasks is shown at the top.", "Complete"),
    ("The number of open and completed tasks is shown at the top.", "Complete"),
    ("A 'Starred' tab is shown first, then 'All'.", "Star"),
    ("The 'Done only' checkbox is at the top of the page.", "Done"),
    ("Pinned notes have a pin icon at the top.", "Pin"),
    ("When a card is blocked, it shows the reason first.", "Block"),
    ("Closed bugs are shown last, open bugs first.", "Close"),
    ("Pinned notes come first in the archive. In the list the pinned notes are at the end.", "Pin"),
    ("'Skip' brings the next card to the top.", "Skip"),
    ("'Buy' puts an order at the top of the orders.", "Buy"),
    # Said, and in a form that is not read.
    ("High priority tasks are shown first.", "High priority"),
    ("'Pin' moves an entry to the top of the guestbook.", "Pin"),
    ("Clicking 'Complete' puts the open tasks first.", "Complete"),
    ("Unread letters are shown before the others.", "Mark unread"),
    ("First pin entries, then star them.", "Pin"),
    ("The 'Done' button moves to the top.", "Done"),
    ("Show first how many are pinned.", "Pin"),
    ("Urgent entries are listed first. Let me star an entry with a 'Star entry' button.", "Star entry"),
    ("Urgent stories are listed first. 'Archive story' archives it.", "Archive story"),
    ("Show the oldest task first and let me finish one with a 'Complete task' button.", "Complete task"),
    ("High priority tasks are shown first. Each task has 'High priority' and 'Low priority' buttons.", "Low priority"),
    ("Posts with the most votes come first. Each post has 'Vote up' and 'Vote down' buttons.", "Vote down"),
    ("Important notes come first. Each note has 'Important' and 'Not important' buttons.", "Not important"),
    ("Let me complete a task. Overdue tasks come first and they are shown in red.", "Complete"),
    ("Let me complete a task with a 'Complete' button. Overdue tasks are listed first and it says how late they are.", "Complete"),
    ("First add a 'Star' button to each entry. Then show a counter of the starred ones.", "Star"),
    ("Pressing 'Done' moves a task to the top of the 'Finished' list, which is below the open tasks.", "Done"),
    ("Pinning keeps an entry where it is. When I pin an entry for the first time, a hint is shown.", "Pin"),
    ("Starred contacts show the first name in bold.", "Star"),
    ("Recently added tasks are shown first. Each task has an 'Add note' button.", "Add note"),
    ("The most recently added entry is first. 'Add to cart' puts an entry in the cart.", "Add to cart"),
    ("Latest entries come first. 'Add note' adds a note.", "Add note"),
    ("First add a 'Star' button to each entry. New entries go to the top of the list.", "Star"),
    ("Books are listed first. 'Add to reading list' adds one.", "Add to reading list"),
    ("Star entries first, then archive them.", "Star"),
    ("Let me complete a task and the urgent tasks come first.", "Complete"),
    ("Let me complete a task, urgent tasks come first.", "Complete"),
    ("Do not list pinned entries first.", "Pin"),
    ("Show a counter of pinned entries at the top.", "Pin"),
    ("Ask before archiving. Archived entries are hidden.", "Archive"),
    ("Show the number of done tasks at the top of the page.", "Done"),
    ("Recently completed tasks are shown first.", "Complete"),
    ("Tasks that are not done come first.", "Done"),
    ("Open tasks are shown first, then the completed ones.", "Complete"),
    ("Unread messages are shown first. 'Mark as read' marks one.", "Mark as read"),
    ("Pinned entries are listed first, by name.", "Pin"),
]
THE_MARKED_ARE_FIRST = [
    ("Entries have a 'Pin' button and pinned entries come first.", "Pin"),
    ("Pinned entries are at the top, the others below.", "Pin"),
    ("Clicking 'Pin' puts the entry first.", "Pin"),
    ("Pinning an entry moves it to the top.", "Pin"),
    ("When a note is pinned, it goes to the top of the list.", "Pin"),
    ("First the pinned entries, then the rest.", "Pin"),
    ("Show first the pinned entries.", "Pin"),
    ("'Pin' marks an entry, and it moves to the top.", "Pin"),
    ("Pinned entries move to the top.", "Pin"),
    ("Pinned entries are listed before unpinned ones.", "Pin"),
    ("Pinned entries are listed before the unpinned entries.", "Pin"),
    ("Completed tasks are listed above the uncompleted ones.", "Complete"),
    ("Add a new 'Pin' button that moves the entry to the top.", "Pin"),
    ("Pinned entries are still first after a reload.", "Pin"),
    ("When I open the page the pinned entries come first.", "Pin"),
    ("Clicking 'Pin' on an active task moves it to the top.", "Pin"),
    ("Pinned entries come first.", "Pin"),
    ("Pinned entries go on top.", "Pin"),
    ("Put pinned entries at the top.", "Pin"),
    ("The pinned ones should always be first.", "Pin"),
    ("I want to pin entries so they show up first.", "Pin"),
    ("I want to pin entries so they show up before the unpinned ones.", "Pin"),
    ("Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others.", "Pin"),
    ("When I pin an entry, it goes to the top.", "Pin"),
    ("Let me pin an entry. It goes to the top.", "Pin"),
    ("Let me pin an entry to the top of the list.", "Pin"),
    ("Let me pin an entry with a 'Pin' button so that it comes first.", "Pin"),
    ("Favourites are listed first.", "Add to favourites"),
    ("Done tasks are listed first.", "Mark as done"),
    ("Urgent tasks come first.", "Urgent"),
    ("Show urgent tasks first.", "Make urgent"),
    ("Tasks marked as important are listed at the top.", "Mark as important"),
    ("Entries that I starred are shown above the rest.", "Star"),
    ("Show the starred ones first, then the rest.", "Star"),
    ("Tasks with a note are shown first.", "Add note"),
    ("Pinned entries always stay at the very top of the list.", "Pin"),
]
KEPT = [
    ("the star rating", "Star", False),
    ("the review comments", "Review", False),
    ("order items", "Order", False),
    ("the done tasks", "Done", True),
    ("read only", "Mark as read", True),
    ("to read", "Mark as read", False),
    ("the books I have not read", "Mark as read", False),
    ("the tasks left to complete", "Complete", False),
    ("posts that need a review", "Mark reviewed", False),
    ("needs review", "Review", False),
    ("the requests awaiting approval", "Approve", False),
    ("the invoices to be paid", "Mark paid", False),
    ("the messages that need a reply", "Reply", False),
    ("the tasks except the done ones", "Done", False),
    ("the entries I added", "Add note", False),
    ("unread mail", "Mark read", False),
    ("uncompleted only", "Complete", False),
    ("not done only", "Done", False),
    ("what remains to complete", "Complete", False),
    ("tasks other than done ones", "Done", False),
    ("tickets that nobody has closed", "Close", False),
    ("in stock only", "Out of stock", False),
    ("available only", "Not available", False),
    ("tasks to complete", "Complete", False),
    ("starred only", "Star", True),
    ("with notes only", "Add note", True),
    ("show done only", "Done", True),
    ("only completed tasks", "Complete", True),
    ("the starred tasks", "Star", True),
    ("the tasks that are done", "Mark as done", True),
    ("entries added to favourites", "Add to favourites", True),
    ("favourites only", "Add to favourites", True),
    ("the entries I starred", "Star", True),
    ("the completed tasks when it is on", "Complete", True),
    ("the levels I unlocked with", "Unlock", False),
    ("posts that are published", "Publish", True),
    ("the urgent tasks", "Make urgent", True),
    ("tasks with a note", "Add a note", True),
    ("active coupons", "Activate", False),
]


@pytest.mark.parametrize(("goal", "control"), SOMETHING_ELSE_IS_FIRST)
def test_a_goal_that_puts_something_else_first_or_does_not_say_it_plainly(goal: str, control: str) -> None:
    assert not puts_first(goal, control)


@pytest.mark.parametrize(("goal", "control"), THE_MARKED_ARE_FIRST)
def test_a_goal_that_puts_the_marked_ones_first(goal: str, control: str) -> None:
    assert puts_first(goal, control)


@pytest.mark.parametrize(("kept", "control", "is_the_mark"), KEPT)
def test_what_a_filter_keeps_is_the_mark_only_where_it_says_so(kept: str, control: str, is_the_mark: bool) -> None:
    assert keeps_marked(kept, control) is is_the_mark


def test_what_a_control_makes_of_an_item_is_read_from_its_name() -> None:
    marks = {"Pin": ["pin"], "Pin entry": ["pin"], "Mark as done": ["done"], "Mark done": ["done"], "Add to favourites": ["favourites"], "Make urgent": ["urgent"], "Add a note": ["note"]}
    assert {name: mark_of(name) for name in marks} == marks
    for name in ("Unpin", "Not important", "Low priority", "Vote down", "Move down", "Delete entry", "Add to list", "Mark unread", "★", ""):
        assert mark_of(name) == [], name


def test_a_place_for_new_items_is_said_too() -> None:
    assert says_no_other_place("Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others.", "Pin")
    for more in ("New ones go to the bottom.", "The newest comes next.", "The rest keeps the order it had.", "An entry I just wrote is at the end."):
        assert not says_no_other_place(f"Pinned entries come first. {more}", "Pin"), more


# -- in a check ----------------------------------------------------------------------------------------------------

A, B, C = "q7k3v alpha", "q7k3v beta", "q7k3v gamma"
ABOUT = (HIDDEN_BY_FILTER, ORDER_AGAINST_GOAL, ORDER_UNSAID)


def _item(name: str, role: str = "listitem") -> Raw:
    return {"role": role, "name": name}


def _press(control: str, item: str = "") -> Raw:
    return {"action": "click", "target": {"role": "button", "name": control, **({"within": _item(item)} if item else {})}}


def _fill(field: str, value: str) -> Raw:
    return {"action": "fill", "target": {"label": field}, "value": value}


def _add(*names: str) -> list[Raw]:
    return [step for name in names for step in (_fill("Name", name), _press("Add"))]


def _before(first: str | Raw, second: str | Raw) -> Raw:
    return {"kind": "order", "target": _item(first) if isinstance(first, str) else first, "before": _item(second) if isinstance(second, str) else second}


def _check(steps: list[Raw], *expect: Raw) -> Check:
    return Check.model_validate({"steps": steps, "expect": [*expect, {"kind": "no_errors"}]})


def _said(goal: str, steps: list[Raw], *expect: Raw) -> list[str]:
    return [marker for flag in check_flags(_check(steps, *expect), goal=goal) for marker in ABOUT if marker in flag]


URGENT = {"action": "check", "target": {"role": "checkbox", "name": "Urgent"}}
MIDDLE = (_before(B, A), _before(B, C))
FAVOURITES = "Entries have an 'Add to favourites' button that turns into 'Remove from favourites'. Favourites are listed first."


@pytest.mark.parametrize(
    ("goal", "steps", "expect"),
    [
        ("Tasks can be marked urgent with an 'Urgent' box in the form. Urgent tasks are listed first.", [*_add(A), _fill("Name", B), URGENT, _press("Add"), *_add(C)], MIDDLE),
        ("The task that is due soonest is listed first.", [s for n, day in ((A, "2027-03-02"), (B, "2027-03-01"), (C, "2027-03-03")) for s in (_fill("Name", n), _fill("Due", day), _press("Add"))], MIDDLE),
        ("Show a 'Total' row at the end of the table.", _add("q7k3v milk"), (_before(_item("q7k3v milk", "row"), _item("Total", "row")),)),
        ("The bot repeats what I say under my message.", [_fill("Message", "hello there"), _press("Send")], (_before({"text": "hello there"}, {"text": "You said: hello there"}),)),
        ("Each entry goes to the bottom of the list.", _add(A, B), (_before(A, B),)),
        ("The entry I just wrote is at the top.", _add(A, B), (_before(B, A),)),
        (FAVOURITES, [*_add(A, B), _press("Add to favourites", B), _press("Remove from favourites", B)], (_before(A, B),)),
        ("Completed tasks are listed first. 'Complete' completes one, 'Reopen' takes it back.", [*_add(A, B), _press("Complete", B), _press("Reopen", B)], (_before(A, B),)),
    ],
    ids=["a box in the form", "a date in the form", "a row of the table", "an answer", "the bottom", "the top", "taken back in other words", "reopened"],
)
def test_an_order_that_a_right_app_shows_has_no_flag(goal: str, steps: list[Raw], expect: tuple[Raw, ...]) -> None:
    """Each was played: the right app passes, and one that sorts nothing fails."""
    assert _said(goal, steps, *expect) == []


def test_one_of_a_row_of_filters_takes_the_place_of_the_other() -> None:
    goal = "'Active' shows only the active tasks, 'Completed' shows only the completed tasks and 'All' shows all of them."
    steps = [*_add(A, B), _press("Complete", A), _press("Completed")]
    seen = {"kind": "visible", "target": _item(B)}
    assert _said(goal, [*steps, _press("Complete", B)], seen) == [HIDDEN_BY_FILTER]
    for other in ("All", "Active", "All tasks", "Show all tasks", "Clear filter", "Reset"):
        assert _said(goal, [*steps, _press(other), _press("Complete", B)], seen) == [], other


def test_a_control_for_several_items_may_have_given_this_one_the_mark() -> None:
    goal = "'Done only' shows only the done tasks. 'Done' marks one."
    ticked = {"action": "check", "target": {"role": "checkbox", "name": A}}
    for first in ([_press("Mark all")], [ticked], [ticked, _press("Mark done")], [{"action": "click", "target": {"css": "li:first-child button.done"}}]):
        assert _said(goal, [*_add(A, B), *first, _press("Done only"), _press("Done", A)]) == [], first
    for new in ("Add", "New task"):  # these only make one
        assert _said(goal, [_press(new), *_add(A), _press("Done only"), _press("Done", A)]) == [HIDDEN_BY_FILTER], new


def test_the_field_of_the_name_gives_no_mark() -> None:
    """The field of the best known to-do app says "What needs to be done?"."""
    steps = [_fill("What needs to be done?", A), _press("Add"), _press("Done only"), _press("Done", A)]
    assert _said("A 'Done only' toggle shows just the done tasks.", steps, {"kind": "visible", "target": _item(A)}) == [HIDDEN_BY_FILTER]


PINNED = "Let me pin an entry with a 'Pin' button and take it back with 'Unpin'. Pinned entries come first."


def _answered(old: Check, *expect: Raw) -> Check:
    answer = old.model_copy(update={"expect": _check([], *expect).expect})
    return settle(PINNED, [("c", "d", old)], [("c", "d", answer)])[0][2]


def test_an_order_against_the_goal_may_come_back_turned_round() -> None:
    wrong = _check([*_add(A, B, C), _press("Pin", B)], _before(A, B), _before(B, C))
    assert _answered(wrong, *MIDDLE) == wrong.model_copy(update={"expect": _check([], *MIDDLE).expect})
    assert _answered(wrong, _before(B, A)) == wrong  # what was right is gone


def test_an_order_after_unpin_is_not_left_out_for_an_expectation_that_says_nothing_of_it() -> None:
    wrong = _check([*_add(A, B), _press("Pin", A), _press("Unpin", A)], _before(B, A))
    assert _answered(wrong, {"kind": "visible", "target": _item(A)}) == wrong  # an "Unpin" that does nothing passes that
    said = {"kind": "visible", "target": {"role": "button", "name": "Pin", "within": _item(A)}}
    assert _answered(wrong, said) != wrong
