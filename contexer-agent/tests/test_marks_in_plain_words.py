"""A flag that no right app passes a check stands on a sentence of the goal, so only a plain one is read (#551, #579).

Two versions looked for words ("first", "before", "only") and listed the exceptions. A review of each found some twenty right
checks that were called impossible, and the drafting model is told to replace such a check. Now a few forms are read word for
word, and another wording says nothing. The first table of each pair is made of what those reviews found.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.filters import HIDDEN_BY_FILTER, _kept_by
from contexer.contract.lint import check_flags
from contexer.contract.marks import keeps_marked, mark_of, puts_first, says_no_other_place
from contexer.contract.owndata import ORDER_AGAINST_GOAL, ORDER_UNSAID
from contexer.contract.sendback import settle
from contexer.verification.checks import Check, Locator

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
    # Said of one item and what happens to it. That is how a fault is reported too, so it is not read.
    ("Clicking 'Pin' puts the entry first.", "Pin"),
    ("Pinning an entry moves it to the top.", "Pin"),
    ("When a note is pinned, it goes to the top of the list.", "Pin"),
    ("'Pin' marks an entry, and it moves to the top.", "Pin"),
    ("Add a new 'Pin' button that moves the entry to the top.", "Pin"),
    ("Pinned entries are still first after a reload.", "Pin"),
    ("When I open the page the pinned entries come first.", "Pin"),
    ("Clicking 'Pin' on an active task moves it to the top.", "Pin"),
    ("I want to pin entries so they show up first.", "Pin"),
    ("I want to pin entries so they show up before the unpinned ones.", "Pin"),
    ("When I pin an entry, it goes to the top.", "Pin"),
    ("Let me pin an entry. It goes to the top.", "Pin"),
    ("Let me pin an entry to the top of the list.", "Pin"),
    ("Let me pin an entry with a 'Pin' button so that it comes first.", "Pin"),
    # The fourth review: another place, a condition, something else of that name, or a report of what is wrong.
    ("Users can like a post. Liked posts show a filled heart at the top right.", "Like"),
    ("Archived projects are shown in a list at the top of the settings page.", "Archive"),
    ("Clicking 'Archive' moves the project to the top of the archive.", "Archive"),
    ("Add a 'Follow' button to each profile. Followed people are shown first in the sidebar.", "Follow"),
    ("Approved comments appear first on the public page, pending ones first in the admin page.", "Approve"),
    ("When I favourite a recipe, a heart appears at the top of the card.", "Favourite"),
    ("When I mark an invoice as paid, it shows the date first and then the amount.", "Mark as paid"),
    ("When a ticket is resolved, it shows up first in the resolved column.", "Resolve"),
    ("Bookmarked pages open at the top.", "Bookmark"),
    ("Booked rooms are shown on top of the map.", "Book"),
    ("Clicking 'Next' moves the next card to the top.", "Next"),
    ("Clicking 'Skip' moves the song to the top of the skipped list.", "Skip"),
    ("Clicking 'Edit' moves the form to the top.", "Edit"),
    ("'Expand' moves the panel to the top.", "Expand"),
    ("Deliver orders first come, first served. Delivered orders are shown last.", "Deliver"),
    ("Paid invoices are shown first when I pick 'Paid first', otherwise unpaid ones are.", "Mark as paid"),
    ("Selected rows are listed at the top of the export.", "Select"),
    ("Show selected filters first, then the products.", "Select"),
    ("Show saved searches at the top.", "Save"),
    ("Show likes at the top of each post.", "Like"),
    ("The page shows votes first and then the title.", "Vote"),
    ("Votes are shown first, then the title of the question.", "Vote"),
    ("Reviews are shown first, details after that.", "Review"),
    ("Comments are shown at the top.", "Comment"),
    ("Orders come first in the menu, then customers.", "Order"),
    ("Reports are at the top of the page.", "Report"),
    ("Likes and comments go first, then the text.", "Like"),
    ("Notes are listed at the top.", "Note"),
    ("Flags are shown first, then the name of the country.", "Flag"),
    ("Stars are shown first and then the review text.", "Star"),
    ("Pins are shown on top of the map.", "Pin"),
    ("Completed steps are shown first in the progress bar.", "Complete"),
    ("Assigned people are shown at the top of the ticket.", "Assign"),
    ("Attached files are shown first, then the message.", "Attach file"),
    ("Tagged people are listed first under the photo.", "Tag"),
    ("If a player is ready, they go first.", "Ready"),
    ("When a player is ready, they move first.", "Ready"),
    ("Checked items are at the top until I press 'Sort'.", "Check"),
    ("Muted chats are never at the top.", "Mute"),
    ("Only when 'Group' is ticked, completed tasks are shown first.", "Complete"),
    ("New comments go to the top, replies go under them.", "Reply"),
    ("When 'Starred first' is on, starred notes come first.", "Star"),
    ("Show done tasks at the top when 'Done first' is ticked.", "Done"),
    ("Pinned notes come first unless a search is on.", "Pin"),
    ("In 'Compact view' pinned notes come first.", "Pin"),
    ("Pinned notes come first in each folder.", "Pin"),
    ("Pinned notes come first only on the start page.", "Pin"),
    ("Pinned notes should not come first.", "Pin"),
    ("Pinned notes are not first.", "Pin"),
    ("I do not want pinned notes to be at the top.", "Pin"),
    ("It is wrong that pinned notes are shown first. They should stay where they are.", "Pin"),
    ("Bug: pinned notes are shown first. They should stay where they are.", "Pin"),
    ("Right now pinned notes are shown first, I want them to stay in place.", "Pin"),
    ("At the moment, completed tasks come first. Leave them where they are instead.", "Complete"),
    ("Fix this: completed tasks are at the top, they should stay in their place.", "Complete"),
    ("Stop this: completed tasks go to the top.", "Complete"),
    ("Today done tasks jump to the top.", "Done"),
    ("When I tick a task it jumps to the top. Remove that.", "Tick"),
    ("When I complete a task it jumps to the top, which is annoying. Keep it where it is.", "Complete"),
    ("When I complete a task, it moves to the top of the 'Done' list.", "Complete"),
    ("When I complete a task, it goes to the top of the page's archive.", "Complete"),
    ("When I complete a task, it goes to the top of the list of completed tasks.", "Complete"),
    ("When I complete a task, it goes to the top of the list on the right.", "Complete"),
    ("'Complete' moves a task to the top of the list below.", "Complete"),
    ("When I archive a note, it moves to the top of the list in the archive.", "Archive"),
    ("Done tasks go to the top of the table on the 'History' page.", "Done"),
    ("Approved requests go to the top of the list of the manager.", "Approve"),
    ("When a task is started, it moves to the top of the list in the 'Doing' column.", "Start"),
    ("Started tasks are shown first in the 'Doing' column.", "Start"),
    ("Assigned tickets come first in my inbox.", "Assign"),
    ("Liked songs are shown first in the 'Library' tab.", "Like"),
    ("Saved recipes are at the top of my page, all others are in the search.", "Bookmark"),
    ("Actual: completed tasks are shown first. Expected: a completed task keeps its place.", "Complete"),
    ("Steps: click 'Complete' on a task. Actual result: the completed tasks are at the top. Expected result: the task stays in its place.", "Complete"),
    ("Fix: when I tick a task, it goes to the top of the list.\nIt has to stay where it is.", "Tick"),
    ("If 'Done first' is ticked, done tasks are shown first.", "Done"),
    ("Paid invoices are shown first in the export.", "Mark as paid"),
    ("Completed tasks are shown first in the history, open tasks first in the list.", "Complete"),
    ("Completed tasks are listed first. They should not be.", "Complete"),
    ("Completed tasks are listed first. Change that.", "Complete"),
    ("Order items are listed first.", "Order"),
]
THE_MARKED_ARE_FIRST = [
    ("Entries have a 'Pin' button and pinned entries come first.", "Pin"),
    ("Pinned entries are at the top, the others below.", "Pin"),
    ("First the pinned entries, then the rest.", "Pin"),
    ("Show first the pinned entries.", "Pin"),
    ("Pinned entries move to the top.", "Pin"),
    ("Pinned entries are listed before unpinned ones.", "Pin"),
    ("Pinned entries are listed before the unpinned entries.", "Pin"),
    ("Completed tasks are listed above the uncompleted ones.", "Complete"),
    ("Pinned entries come first.", "Pin"),
    ("Pinned entries go on top.", "Pin"),
    ("Put pinned entries at the top.", "Pin"),
    ("The pinned ones should always be first.", "Pin"),
    ("Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others.", "Pin"),
    ("Favourites are listed first.", "Add to favourites"),
    ("Done tasks are listed first.", "Mark as done"),
    ("Urgent tasks come first.", "Urgent"),
    ("Show urgent tasks first.", "Make urgent"),
    ("Tasks marked as important are listed at the top.", "Mark as important"),
    ("Entries that I starred are shown above the rest.", "Star"),
    ("Show the starred ones first, then the rest.", "Star"),
    ("Tasks with a note are shown first.", "Add note"),
    ("Pinned entries always stay at the very top of the list.", "Pin"),
    # The goal says that the word is a state: "as fragile", "are overdue".
    ("Add a button on each item to mark it as fragile. Fragile items should be listed before the other items.", "Fragile"),
    ("I want to mark tasks that are overdue. Overdue tasks should be listed before everything else.", "Overdue"),
    ("Add a control to mark a starter as ready to bake. Ready starters should appear at the top of the list.", "Ready to Bake"),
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
    ("the comments", "Comment", False),
    ("only the reviews", "Review", False),
    ("the notes", "Add note", False),
    ("replies only", "Reply", False),
    ("notes only", "Add note", False),
    ("the stars", "Star", False),
    ("the favourites", "Favourite", True),
]
SHOWS_ONLY = [
    ("'Mine' shows only starred by me.", "Mine", "Star"),
    ("'Favourites' shows only favourites of my friends.", "Favourites", "Favourite"),
    ("'Popular' shows only the liked posts of this week.", "Popular", "Like"),
    ("'Top' shows only posts liked more than ten times.", "Top", "Like"),
    ("'Reviews' shows only the reviews.", "Reviews", "Review"),
    ("'Pending' shows only orders to approve.", "Pending", "Approve"),
    ("'Pending' shows only comments waiting to be approved.", "Pending", "Approve"),
    ("'Team' shows only tasks assigned to others.", "Team", "Assign"),
    ("'Open' shows only tasks with no done date.", "Open", "Done"),
    ("'Today' shows only tasks done today.", "Today", "Done"),
    ("'Stars' shows only the stars.", "Stars", "Star"),
    ("'Late' shows only invoices paid late.", "Late", "Mark as paid"),
    ("'Free' shows only rooms not booked yet.", "Free", "Book"),
    ("'Free' shows only rooms that can be booked.", "Free", "Book"),
    ("'Reported' shows only posts reported twice.", "Reported", "Report"),
    ("'With comments' shows only posts with comments from others.", "With comments", "Comment"),
    ("'Notes' shows only the notes.", "Notes", "Add note"),
    ("'Drafts' shows only posts I have yet to publish.", "Drafts", "Publish"),
    ("'Comments only' hides the posts.", "Comments only", "Comment"),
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


@pytest.mark.parametrize(("goal", "toggle", "control"), SHOWS_ONLY)
def test_a_filter_that_shows_only_the_things_themselves_or_some_of_the_marked(goal: str, toggle: str, control: str) -> None:
    assert not keeps_marked(_kept_by(Locator(role="button", name=toggle), goal), control)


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
    chosen = {"action": "select", "target": {"label": "Show"}, "value": "All"}
    escape = {"action": "press", "target": {"label": "Search"}, "value": "Escape"}
    assert _said(goal, [*steps, chosen, _press("Complete", B)], seen) == _said(goal, [*steps, escape, _press("Complete", B)], seen) == []


@pytest.mark.parametrize("role", ["radio", "tab", "button"])
def test_of_two_filters_that_keep_opposites_the_first_may_be_off_again(role: str) -> None:
    goal = "'Done only' shows only the done tasks and 'Open only' shows only the open tasks."
    turn = [{"action": "check" if role == "radio" else "click", "target": {"role": role, "name": name}} for name in ("Done only", "Open only")]
    steps = [*_add(A, B), _press("Done", A)]
    assert _said(goal, [*steps, *turn, _press("Done", B)]) == []
    assert _said(goal, [*steps, *turn[::-1], _press("Done", B)]) == [HIDDEN_BY_FILTER]


def test_what_is_pressed_before_an_item_is_there_gives_it_no_mark() -> None:
    goal = "'Starred only' shows only the starred notes."
    for first in ("Notes", "Get started", "Log in"):
        assert _said(goal, [_press(first), *_add(A), _press("Starred only"), _press("Star", A)]) == [HIDDEN_BY_FILTER], first
    # One that no step adds may be there from then on, and so may what was pressed for it.
    assert _said(goal, [_press("Add sample notes"), _press("Starred only"), _press("Star", "Sample two")]) == []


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


@pytest.mark.parametrize("goal", [
    "Bug: pinned entries are shown first. They should stay where they are.",
    "Actual: pinned entries are shown first. Expected: a pinned entry keeps its place.",
    "When I pin an entry it jumps to the top, which is annoying. Keep it where it is.",
])
def test_a_right_check_for_a_reported_fault_is_not_turned_round(goal: str) -> None:
    """Turned round, it passed in the app that still had the fault and failed in the one without it."""
    right = _check([*_add(A, B, C), _press("Pin", B)], _before(A, B), _before(B, C))
    assert _said(goal, right.model_dump(mode="json", exclude_none=True)["steps"], _before(A, B), _before(B, C)) == []
    turned = right.model_copy(update={"expect": _check([], *MIDDLE).expect})
    assert settle(goal, [("c", "d", right)], [("c", "d", turned)])[0][2] == right


def test_an_order_after_unpin_is_not_left_out_for_an_expectation_that_says_nothing_of_it() -> None:
    wrong = _check([*_add(A, B), _press("Pin", A), _press("Unpin", A)], _before(B, A))
    assert _answered(wrong, {"kind": "visible", "target": _item(A)}) == wrong  # an "Unpin" that does nothing passes that
    said = {"kind": "visible", "target": {"role": "button", "name": "Pin", "within": _item(A)}}
    assert _answered(wrong, said) != wrong
