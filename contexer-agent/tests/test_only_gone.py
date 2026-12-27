"""A check that says what is gone and not what must still be there passes on an empty page (#381).

"Let me delete a task": add one, press its Delete, expect the row ``hidden``. A page that shows nothing after the press passes
that as well as one that deleted the task. Code says so where the check is read, and asks the model that drafted it once for
what must still be there. It never adds that itself: what has to stay is a part of what the person approves.

The hard part is the answer. A heading was there before the steps, and an expectation that held before proves nothing in every
other check. Here that it is still there is the point.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.gone import EMPTY_LIST, ONLY_SAYS_GONE
from contexer.contract.lint import HELD_BEFORE, approval_flags, check_flags, contract_flags, flag_summary
from contexer.contract.sendback import SAY_WHAT_STAYS, SAY_WHAT_THE_EMPTY_LIST_HAS, ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.fakes import ScriptedChatModel, submit

GOAL = "Let me delete a task"
SEEN = '- main:\n  - heading "Tasks" [level=1]\n  - textbox "New task"\n  - button "Add"\n  - list'
FIELD = {"label": "New task"}
ROW = {"role": "listitem", "name": "q7 milk"}
AGAIN = {"action": "goto", "value": "/"}
NO_ERRORS = {"kind": "no_errors"}


def _types(value: str) -> dict[str, Any]:
    return {"action": "fill", "target": FIELD, "value": value}


def _press(name: str, **where: Any) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **where}}


def _hidden(**target: Any) -> dict[str, Any]:
    return {"kind": "hidden", "target": target}


def _shown(**target: Any) -> dict[str, Any]:
    return {"kind": "visible", "target": target}


ADD = _press("Add")
DELETE = _press("Delete", within=ROW)
STEPS = [_types("q7 milk"), ADD, DELETE]
GONE, NONE = _hidden(text="q7 milk"), {"kind": "count", "target": {"text": "q7 milk"}, "max": 0}
HEADING = _shown(role="heading", name="Tasks")


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": STEPS if steps is None else steps, "expect": list(expect)})


def _flagged(check: Check, seen: str | None = SEEN, goal: str = GOAL) -> bool:
    return ONLY_SAYS_GONE in check_flags(check, "A deleted task is gone", seen=seen, goal=goal)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# -- the flag --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seen", [SEEN, None])
def test_the_four_checks_of_the_issue_are_flagged_and_the_fifth_is_not(seen: str | None) -> None:
    for check in (_check(GONE), _check(GONE, NO_ERRORS), _check(NONE), _check(GONE, NO_ERRORS, steps=[*STEPS, AGAIN])):
        assert check_flags(check, "A deleted task is gone", seen=seen, goal=GOAL) == [ONLY_SAYS_GONE], check
    assert check_flags(_check(GONE, _shown(text="q7 bread")), "A deleted task is gone", seen=seen, goal=GOAL) == []


def test_a_dialog_that_closes_is_flagged_only_where_the_page_behind_it_is_not_looked_at() -> None:
    dialog = _hidden(role="dialog", name="New task")
    steps = [_press("Open"), _press("Cancel")]
    assert not _flagged(_check(dialog, HEADING, steps=steps))
    assert _flagged(_check(dialog, steps=steps)) and _flagged(_check(dialog, _hidden(role="button", name="Cancel"), steps=steps))


@pytest.mark.parametrize(
    "beside",
    [
        HEADING,
        _shown(text="q7 bread"),
        {"kind": "count", "target": {"role": "listitem"}, "min": 1},
        {"kind": "text", "target": {"test_id": "left"}, "equals": "1 left"},
        {"kind": "value", "target": FIELD, "equals": ""},
        {"kind": "checked", "target": {"role": "checkbox", "name": "q7 bread"}},
        {"kind": "url", "contains": "/tasks"},
        {"kind": "status", "equals": "200"},
        # None of these holds where the item it looks in is not there (verification/runner.py).
        {"kind": "count", "target": {"text": "Pinned"}, "within": {"role": "listitem", "name": "q7 bread"}, "max": 0},
        _hidden(text="Pinned", within={"role": "listitem", "name": "q7 bread", "under": "Open"}),
        # What an empty page has for a background, nobody knows.
        {"kind": "css", "target": {"css": "body"}, "property": "background-color", "changed": True},
    ],
)
def test_nothing_is_said_when_the_check_needs_something_else(beside: dict[str, Any]) -> None:
    assert not _flagged(_check(GONE, beside)) and not _flagged(_check(NONE, NO_ERRORS, beside))


@pytest.mark.parametrize(
    "beside",
    [
        # Each of these holds on an empty page too, so it does not say that anything is there.
        {"kind": "text", "target": {"test_id": "left"}, "changed": True},
        {"kind": "count", "target": {"role": "listitem"}, "max": 3},
        _hidden(text="Pinned", within={"role": "listitem", "name": "q7 bread"}),
        _shown(css="body"),
        _shown(role="document"),
    ],
)
def test_what_an_empty_page_or_any_page_has_is_nothing_that_stays(beside: dict[str, Any]) -> None:
    assert _flagged(_check(GONE, beside))


def test_a_check_that_expects_nothing_to_be_gone_is_not_what_this_is_about() -> None:
    assert not _flagged(_check({"kind": "text", "target": {"test_id": "left"}, "changed": True}))
    assert not _flagged(_check(NO_ERRORS)) and not _flagged(_check(HEADING))


@pytest.mark.parametrize(
    "after",
    [
        [_types("q7 bread"), ADD],
        [_types("q7 bread"), ADD, AGAIN],
        [AGAIN],
        [_press("Yes")],
        [{"action": "press", "value": "Enter"}],
        [{"action": "wait", "value": "300"}],
    ],
)
def test_no_step_after_it_is_a_proof_of_the_page(after: list[dict[str, Any]]) -> None:
    """What is expected is read after the last step, and that one may be what emptied the page, though it was used before."""
    assert _flagged(_check(GONE, steps=[*STEPS, *after]))
    assert _flagged(_check(GONE, steps=[{"action": "click", "target": {"role": "link", "name": "Tasks"}}, *STEPS, *after, {"action": "click", "target": {"role": "link", "name": "Tasks"}}]))


def _contract(**checks: Check) -> Contract:
    criteria = [{"id": name, "description": f"What {name} says", "check": check.model_dump(exclude_none=True)} for name, check in checks.items()]
    return Contract.model_validate({"id": "delete", "goal": GOAL, "criteria": criteria})


def test_the_person_reads_what_is_missing_and_nothing_is_refused() -> None:
    contract = _contract(deletes=_check(GONE), keeps=_check(GONE, HEADING))
    assert contract_flags(contract, SEEN) == {"deletes": [ONLY_SAYS_GONE]}
    assert approval_flags(contract, SEEN) == [f"[deletes] {ONLY_SAYS_GONE}"]
    assert flag_summary(1).startswith("1 check is flagged above: it may prove less than it says.")
    assert "empty page" in ONLY_SAYS_GONE and "another row or the heading of the list" in ONLY_SAYS_GONE
    assert "cannot pass" not in ONLY_SAYS_GONE and "no correct app" not in ONLY_SAYS_GONE  # a right app passes it


# -- what goes back to the model, and what may come back --------------------------------------------------------


def _draft(check: Check, name: str = "deletes") -> tuple[str, str, Check]:
    return (name, "A deleted task is gone", check)


def _settled(old: Check, new: Check, goal: str = GOAL, seen: str | None = SEEN) -> bool:
    kept = settle(goal, [_draft(old)], [_draft(new)], seen)
    assert kept in ([_draft(old)], [_draft(new)])
    return kept == [_draft(new)]


def test_it_goes_back_once_with_what_to_add() -> None:
    drafts = [_draft(_check(GONE, NO_ERRORS))]
    [note] = notes(GOAL, drafts, SEEN)
    assert (note.check_id, note.flag, note.ask) == ("deletes", ONLY_SAYS_GONE, SAY_WHAT_STAYS)
    asked = ask_text([note], drafts, lambda text: f"<data>{text}</data>")
    assert ONLY_SAYS_GONE in asked and SAY_WHAT_STAYS in asked and "every expectation as it is, and one more" in asked
    assert "cannot fail" not in asked and '"text":"q7 milk"' in asked
    assert notes(GOAL, [_draft(_check(GONE, HEADING))], SEEN) == []


def test_a_check_that_has_to_come_back_with_other_steps_gets_that_note_alone() -> None:
    """ "The same steps" and "other steps" for one check are two orders that cannot both be followed."""
    goal = 'Tasks can be starred. "Starred only" shows only starred tasks.'
    only = {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}
    drafts = [_draft(_check(GONE, steps=[_types("q7 milk"), ADD, only, _press("Star", within=ROW)]))]
    assert [note.rewrite for note in notes(goal, drafts, SEEN) if note.check_id] == [True]


def _count(least: int, **target: Any) -> dict[str, Any]:
    return {"kind": "count", "target": target, "min": least}


def test_an_answer_that_adds_what_stays_is_taken_though_it_was_there_before() -> None:
    old = _check(GONE, NO_ERRORS)
    for added in (HEADING, _shown(role="heading", name=" tasks "), _count(1, role="heading", name="Tasks"), _shown(role="button", name="Add")):
        assert _settled(old, _check(GONE, NO_ERRORS, added)), added
        assert check_flags(_check(GONE, NO_ERRORS, added), "x", seen=SEEN, goal=GOAL) == []
    assert _settled(_check(GONE), _check(GONE, HEADING, NO_ERRORS))


def test_what_only_holds_others_is_no_answer_though_the_page_has_it() -> None:
    """Seen live: `list "Tasks" is visible` was taken where the list ends empty. It takes no space then, and a right app fails that."""
    old = _check(GONE, NO_ERRORS)
    for role in ("list", "listbox", "table", "grid", "treegrid", "tree", "rowgroup", "group", "region", "menu", "tablist", "feed", "log", "status", "navigation", "form", "option"):
        for page in (f'{SEEN}\n  - {role} "All of them"', f'{SEEN}\n  - {role} "All of them":\n    - listitem: Buy tea'):
            for answer in (_shown(role=role, name="All of them"), _count(1, role=role, name="All of them")):
                assert not _settled(old, _check(GONE, NO_ERRORS, answer), seen=page), (answer, page)
        assert not _settled(old, _check(GONE, NO_ERRORS, _shown(role=role, name="All of them")), GOAL + ' from "All of them"', None), role
    for role in ("heading", "button", "link", "textbox", "searchbox", "combobox", "checkbox", "switch", "radio", "tab", "columnheader"):
        assert _settled(old, _check(GONE, NO_ERRORS, _shown(role=role, name="All of them")), seen=f'{SEEN}\n  - {role} "All of them"'), role
    assert "not the list itself" in SAY_WHAT_STAYS


def test_where_the_page_does_not_say_it_only_the_whole_name_in_quotes_in_the_goal_does() -> None:
    old, mine, tasks = _check(GONE, NO_ERRORS), _check(GONE, NO_ERRORS, _shown(role="heading", name="My list")), _check(GONE, NO_ERRORS, HEADING)
    cut = SEEN + "\n- ... (truncated)"
    quoted = GOAL + ' from "My list"'
    assert _settled(old, tasks, seen=cut)  # that line was not cut away
    for seen in (None, "", cut):
        assert not _settled(old, mine, seen=seen) and not _settled(old, mine, GOAL + " from My list", seen)
        assert _settled(old, mine, quoted, seen) and not _settled(old, mine, GOAL + ' from "My list of tasks"', seen)
    assert not _settled(old, mine, quoted)  # the whole page was read, and it has no such heading


def test_another_item_that_the_check_typed_into_the_same_field_is_still_there() -> None:
    """It was flagged as held before when a step names it, and the good answer was refused for it."""
    tick = {"action": "check", "target": {"role": "checkbox", "name": "q7 bread"}}
    two = [_types("q7 milk"), ADD, _types("q7 bread"), ADD]
    bread = _shown(text="q7 bread")
    for steps in ([*two, DELETE], [*two, tick, DELETE]):
        assert _settled(_check(GONE, steps=steps), _check(GONE, bread, steps=steps))
        assert check_flags(_check(GONE, bread, steps=steps), "x", seen=SEEN, goal=GOAL) == []
    # By the role the check itself finds such an item by, and by no other.
    assert _settled(_check(GONE, steps=[*two, DELETE]), _check(GONE, _shown(role="listitem", name="q7 bread"), steps=[*two, DELETE]))
    assert not _settled(_check(GONE, steps=[*two, DELETE]), _check(GONE, _shown(role="row", name="q7 bread"), steps=[*two, DELETE]))
    # One item was given what a filter keeps, and the other one is what the filter hides.
    star = [*two, _press("Star", within=ROW), {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}]
    assert _settled(_check(_hidden(text="q7 bread"), steps=star), _check(_hidden(text="q7 bread"), _shown(text="q7 milk"), steps=star))


@pytest.mark.parametrize(
    "after",
    [
        [DELETE, _press("Delete", within={"role": "listitem", "name": "q7 bread"})],  # both are deleted
        [_press("Archive q7 bread"), DELETE],
        [_press("Star", within=ROW), {"action": "check", "target": {"role": "checkbox", "name": "Archived only"}}, _press("Delete", within=ROW)],
        [{"action": "fill", "target": {"label": "Search"}, "value": "zzz"}],
        [DELETE, {"action": "fill", "target": {"label": "Search"}, "value": "zzz"}, {"action": "press", "value": "Enter"}],
        [_press("Done")],  # a tab, and nobody knows which of them it shows
    ],
)
def test_another_item_is_not_taken_where_the_same_steps_may_hide_it_too(after: list[dict[str, Any]]) -> None:
    steps = [_types("q7 milk"), ADD, _types("q7 bread"), ADD, *after]
    assert not _settled(_check(GONE, steps=steps), _check(GONE, _shown(text="q7 bread"), steps=steps))


def test_what_was_typed_into_another_field_is_no_other_item() -> None:
    """A tag or a status holds in the name of what the steps press, and the check with it passes on a page with no list."""
    seen = '- main:\n  - heading "Notes"\n  - textbox "Note"\n  - textbox "Tag"\n  - button "Add"\n  - list'

    def note(name: str, tag: str) -> list[dict[str, Any]]:
        return [{"action": "fill", "target": {"label": "Note"}, "value": name}, {"action": "fill", "target": {"label": "Tag"}, "value": tag}, ADD]

    steps, gone, tag = [*note("q7 plan", "work"), *note("q7 cake", "home"), _press("work")], _hidden(text="q7 cake"), _shown(text="work")
    [flag] = check_flags(_check(tag, gone, steps=steps), "x", seen=seen, goal="Pressing a tag shows only the notes with that tag.")
    assert HELD_BEFORE in flag
    assert not _settled(_check(gone, steps=steps), _check(gone, tag, steps=steps), seen=seen)
    # The same field by another of its names is the same field.
    by_role = {"action": "fill", "target": {"role": "textbox", "name": "New task"}, "value": "q7 bread"}
    two = [_types("q7 milk"), ADD, by_role, ADD, DELETE]
    assert _settled(_check(GONE, steps=two), _check(GONE, _shown(text="q7 bread"), steps=two))


def test_a_row_of_the_page_may_be_said_also_when_the_steps_act_on_it() -> None:
    from contexer.pagefacts import PageRow, fact_lines

    def seen(verb: str, after: str = "") -> str:
        rows = [PageRow(heading="Loans", name=name, texts=[name], controls=[f'button "{verb} {name}{after}"']) for name in ("Car loan", "Student loan")]
        controls = [f'\n  - button "{verb} {row.name}{after}"' for row in rows]
        return "\n".join(["- main:" + "".join(controls), *fact_lines(rows, [], GOAL)])

    goal = "Each loan can be deleted. Deleting the Car loan leaves the Student loan."
    press, gone, student = [_press("Delete Car loan")], _hidden(text="Car loan"), _shown(text="Student loan")
    assert check_flags(_check(gone, student, steps=press), "x", seen=seen("Delete"), goal=goal) == []
    # Its button is there by its role; that a text is there, code cannot tell from a text that is not the row.
    assert _settled(_check(gone, steps=press), _check(gone, _shown(role="button", name="Delete Student loan"), steps=press), goal, seen("Delete"))
    assert not _settled(_check(gone, steps=press), _check(gone, student, steps=press), goal, seen("Delete"))
    paid = _check(_hidden(text="Overdue"), _shown(text="Car loan"), steps=[_press("Mark Car loan paid")])
    assert check_flags(paid, "x", seen=seen("Mark", " paid"), goal="A loan can be marked paid, and its Overdue badge goes away.") == []


def test_another_row_of_the_page_is_known_by_its_role_and_by_what_it_says() -> None:
    page = SEEN + ":\n    - listitem:\n      - text: Buy bread\n      - button \"Delete\"\n    - listitem: Buy tea\n  - table:\n    - row \"Car loan $4\""
    old = _check(GONE, NO_ERRORS)
    for item in (_shown(role="listitem", name="Buy bread"), _shown(role="listitem", name="Buy tea"), _shown(role="row", name="Car loan $4")):
        assert _settled(old, _check(GONE, NO_ERRORS, item), seen=page), item
    for item in (_shown(role="listitem", name="Buy"), _shown(role="row", name="Buy tea"), _shown(role="listitem", name="Delete"), _shown(role="button", name="Delete")):
        assert not _settled(old, _check(GONE, NO_ERRORS, item), seen=page), item
    # The row that the steps take away themselves, and one a filter may hide.
    tea, bread = _press("Delete", within={"role": "listitem", "name": "Buy tea"}), _press("Delete", within={"role": "listitem", "name": "Buy bread"})
    drops, stays = _hidden(text="Buy tea"), _shown(role="listitem", name="Buy bread")
    assert _settled(_check(drops, steps=[tea]), _check(drops, stays, steps=[tea]), seen=page)
    assert not _settled(_check(drops, steps=[bread, tea]), _check(drops, stays, steps=[bread, tea]), seen=page)
    only = [_types("q7 milk"), ADD, {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}]
    assert not _settled(_check(GONE, steps=only), _check(GONE, stays, steps=only), seen=page)


def test_what_opened_a_dialog_is_still_there_when_the_dialog_of_that_name_is_closed() -> None:
    dialog, opener = _hidden(role="dialog", name="New task"), _shown(role="button", name="New task")
    steps, seen = [_press("New task"), _press("Cancel")], '- main:\n  - heading "Tasks" [level=1]\n  - button "New task"\n  - list'
    old, goal = _check(dialog, NO_ERRORS, steps=steps), 'A "New task" button opens a dialog with "Cancel"'
    assert _settled(old, _check(dialog, NO_ERRORS, opener, steps=steps), goal, seen)
    assert not _settled(old, _check(dialog, NO_ERRORS, _shown(role="button", name="Cancel"), steps=steps), goal, seen)
    # What goes was on the page, or nobody knows: then what is named after it may go with it.
    listed = SEEN + ':\n    - listitem: Milk\n  - button "Delete Milk"'
    milk, press = _hidden(role="listitem", name="Milk"), [_press("Delete", within={"role": "listitem", "name": "Milk"})]
    for seen in (listed, listed + "\n- ... (truncated)"):
        assert not _settled(_check(milk, steps=press), _check(milk, _shown(role="button", name="Delete Milk"), steps=press), seen=seen)
        assert _settled(_check(milk, steps=press), _check(milk, HEADING, steps=press), seen=seen)
    # The control that did it may be called something else now.
    less = [_press("Show less")]
    page = SEEN + '\n  - button "Show less"\n  - text: The details'
    assert not _settled(_check(_hidden(text="The details"), steps=less), _check(_hidden(text="The details"), _shown(role="button", name="Show less"), steps=less), seen=page)


def test_a_list_that_ends_empty_is_asked_for_its_heading_or_for_the_message_that_says_so() -> None:
    assert "the message" in SAY_WHAT_STAYS and "ends empty" in SAY_WHAT_STAYS and '"role": "heading"' in SAY_WHAT_STAYS
    old, none = _check(GONE, NO_ERRORS), _shown(text="No tasks yet")
    says, asked = SEEN + "\n  - paragraph: No tasks yet", GOAL + '. An empty list says "No tasks yet"'
    assert _settled(old, _check(GONE, NO_ERRORS, none), seen=says)
    assert _settled(old, _check(GONE, NO_ERRORS, none), asked)
    assert _settled(old, _check(GONE, NO_ERRORS, HEADING), asked, says)
    # By a role only where the page has it by that role, and never by one that only holds others.
    for role, page in (("heading", says), ("heading", SEEN), ("status", SEEN + '\n  - status "No tasks yet"')):
        assert not _settled(old, _check(GONE, NO_ERRORS, _shown(role=role, name="No tasks yet")), asked, page), role
    # Nobody says it; it is one of two; the list may have had items before; nobody read the page.
    assert not _settled(old, _check(GONE, NO_ERRORS, none)) and not _settled(old, _check(GONE, NO_ERRORS, none), GOAL + ". Then it says No tasks yet")
    assert not _settled(old, _check(GONE, NO_ERRORS, none), asked + ', and a search with no match "No task found"')
    assert not _settled(old, _check(GONE, NO_ERRORS, none), asked, SEEN + ":\n    - listitem: Buy tea") and not _settled(old, _check(GONE, NO_ERRORS, none), asked, None)
    # An item is left, or the item is only hidden. Also when the message is a heading of the page.
    left = [_types("q7 bread"), ADD, *STEPS]
    only = [_types("q7 milk"), ADD, {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}]
    title = _shown(role="heading", name="No tasks yet")
    for steps in (left, only):
        assert not _settled(_check(GONE, steps=steps), _check(GONE, none, steps=steps), asked, says)
        assert not _settled(_check(GONE, steps=steps), _check(GONE, title, steps=steps), asked, SEEN + '\n  - heading "No tasks yet"')


def test_a_mark_and_the_row_that_was_pressed_are_still_flagged() -> None:
    """What held before is the point only of another row. Of the row that is acted on, or of a mark, it still says nothing."""
    steps = [_types("q7 milk"), ADD, _press("Save q7 milk")]
    [flag] = check_flags(_check(_hidden(role="button", name="Save q7 milk"), _shown(text="q7 milk"), steps=steps), "x", seen=SEEN, goal=GOAL)
    assert HELD_BEFORE in flag
    [mark] = check_flags(_check(_hidden(text="q7 bread"), _shown(text="Save"), steps=steps), "x", seen=SEEN, goal=GOAL)
    assert HELD_BEFORE in mark


@pytest.mark.parametrize(
    "answer",
    [
        _check(HEADING, NO_ERRORS),  # the row may stay now
        _check(GONE, HEADING),  # it no longer looks for errors
        _check(_hidden(text="q9 other"), NO_ERRORS, HEADING),
        _check(GONE, NO_ERRORS, HEADING, steps=[_types("q7 milk"), ADD]),
        _check(GONE, NO_ERRORS, _hidden(text="q9 other")),
        # An empty page, an error page or a sign-in page has these too.
        _check(GONE, NO_ERRORS, {"kind": "url", "contains": "/"}),
        _check(GONE, NO_ERRORS, {"kind": "title", "matches": ".*"}),
        _check(GONE, NO_ERRORS, _shown(css="body")),
        _check(GONE, NO_ERRORS, _shown(role="heading")),
        _check(GONE, NO_ERRORS, {"kind": "count", "target": {"role": "main"}, "min": 1}),
        _check(GONE, NO_ERRORS, {"kind": "text", "target": {"css": "body"}, "matches": ".*"}),
        _check(GONE, NO_ERRORS, {"kind": "css", "target": {"css": "body"}, "property": "display", "equals": "block"}),
        # It is in the name of what the steps press, and goes with the row.
        _check(GONE, NO_ERRORS, _shown(text="Delete")),
        _check(GONE, NO_ERRORS, _shown(role="button", name="Delete")),
        # No right app passes these: it is what has to be gone, or nobody ever said that the page has it.
        _check(GONE, NO_ERRORS, _shown(text="q7 milk")),
        _check(GONE, NO_ERRORS, _shown(role="button", name="Delete q7 milk")),
        _check(GONE, NO_ERRORS, _shown(role="heading", name="Shopping")),
        _check(GONE, NO_ERRORS, HEADING, _shown(text="Nothing to do yet")),
        _check(GONE, NO_ERRORS, HEADING, _hidden(role="button", name="Add")),
        # The words are on the page or in the steps, and no element is called that.
        _check(GONE, NO_ERRORS, _shown(role="heading", name="Task list")),
        _check(GONE, NO_ERRORS, _shown(role="heading", name="New task")),
        _check(GONE, NO_ERRORS, _shown(role="heading", name="Task")),
        _check(GONE, NO_ERRORS, _shown(role="checkbox", name="New task")),
        _check(GONE, NO_ERRORS, _shown(text="Tasks")),
        _check(GONE, NO_ERRORS, _shown(text="2026")),
        # The list may be empty now, and how many there are is not known.
        _check(GONE, NO_ERRORS, _count(1, role="listitem")),
        _check(GONE, NO_ERRORS, _count(5, role="listitem")),
        _check(GONE, NO_ERRORS, _shown(role="listitem")),
        _check(GONE, NO_ERRORS, _count(2, role="heading", name="Tasks")),
        _check(GONE, NO_ERRORS, {**_count(1, role="heading", name="Tasks"), "max": 1}),
        _check(GONE, NO_ERRORS, _count(1, css="main")),
        # More than that it is there.
        _check(GONE, NO_ERRORS, {"kind": "text", "target": {"role": "heading", "name": "Tasks"}, "equals": "Tasks (0)"}),
        _check(GONE, NO_ERRORS, {"kind": "value", "target": FIELD, "equals": ""}),
        _check(GONE, NO_ERRORS, _shown(role="heading", name="Tasks", within={"role": "listitem", "name": "q7 bread"})),
    ],
)
def test_an_answer_that_is_weaker_or_that_a_right_app_fails_is_not_taken(answer: Check) -> None:
    assert not _settled(_check(GONE, NO_ERRORS), answer)


def test_the_page_that_was_read_is_not_the_one_of_every_check() -> None:
    """A name with a number in it may count the items, and a visitor who is signed out may see another page."""
    counted = SEEN.replace('"Tasks"', '"Tasks 3"')
    assert not _settled(_check(GONE), _check(GONE, _shown(role="heading", name="Tasks 3")), seen=counted)
    out = [Check.model_validate({"login": False, "steps": [AGAIN], "expect": [_hidden(role="link", name="Admin"), *more]}) for more in ([], [HEADING])]
    assert not _settled(out[0], out[1])


def test_what_is_named_after_the_thing_that_goes_goes_with_it() -> None:
    """The other buttons of the row are on the page as read, and gone with it."""
    seen = '- main:\n  - heading "Tasks" [level=1]\n  - list:\n    - listitem:\n      - text: Milk\n      - button "Remove Milk"\n      - button "Edit Milk"'
    steps = [{"action": "click", "target": {"role": "button", "name": "Remove Milk"}}]
    for gone in ({"kind": "hidden", "target": {"text": "Milk"}}, {"kind": "count", "target": {"role": "listitem", "name": "Milk"}, "max": 0}):
        old = _check(gone, steps=steps)
        assert not _settled(old, _check(gone, _shown(role="button", name="Edit Milk"), steps=steps), seen=seen)
        assert _settled(old, _check(gone, HEADING, steps=steps), seen=seen)


def test_a_heading_of_another_page_is_not_one_that_stays() -> None:
    """A draft reads several pages, and each is said with its address. A link may lead to any of them."""
    seen = f'{SEEN}\n\nThe page at /archive:\n- main:\n  - heading "Archive" [level=1]\n\nThe app answered /old with the page at /new:\n- main:\n  - heading "News"'
    archive, news = _shown(role="heading", name="Archive"), _shown(role="heading", name="News")

    def at(*addresses: str) -> list[dict[str, Any]]:
        return [*STEPS, *({"action": "goto", "value": address} for address in addresses)]

    for steps, said in ((at(), HEADING), (at("/archive/", "/"), HEADING), (at("/archive"), archive), (at("http://localhost:3000/old"), news), (at("/new"), news)):
        for heading in (HEADING, archive, news):
            assert _settled(_check(GONE, steps=steps), _check(GONE, heading, steps=steps), seen=seen) is (heading == said), (steps[-1], heading)
    link = [*STEPS, {"action": "click", "target": {"role": "link", "name": "Archive"}}]
    for steps in (link, at("/unread")):
        assert not any(_settled(_check(GONE, steps=steps), _check(GONE, heading, steps=steps), seen=seen) for heading in (HEADING, archive))
    signed_in = "Page address: /home (where the app puts a person who has signed in; a check starts at /, so a check about this page begins with a goto to /home)\n"
    sent = "Page address: /home (where the app sent the browser when it opened /; a check starts at /)\n"
    for first, steps, taken in ((signed_in, at(), False), (signed_in, at("/home"), True), (sent, at(), True), (sent, at("/home"), True)):
        assert _settled(_check(GONE, steps=steps), _check(GONE, HEADING, steps=steps), seen=first + SEEN) is taken
    # What a page that was still loading does not show is not known: here only the goal knows it.
    loading = "This page was still loading when it was read: what it shows once it has loaded is not known.\n" + SEEN
    mine = _shown(role="heading", name="My list")
    assert _settled(_check(GONE), _check(GONE, mine), GOAL + ' from "My list"', loading) and not _settled(_check(GONE), _check(GONE, mine), seen=loading)


def test_one_check_never_gets_two_orders_that_cannot_both_be_followed() -> None:
    """ "Change nothing else" and "one more": the older note goes alone (#346), and an answer to it may add what stays all the same."""
    seen = SEEN + '\n  - button "Save profile"'
    steps = [_press("Open"), _press("Cancel")]
    save, exactly = _hidden(role="button", name="Save"), {**_hidden(role="button", name="Save"), "exactly": True}
    old = _check(save, steps=steps)
    [note] = notes(GOAL, [_draft(old)], seen)
    assert "change nothing else" in note.ask and not note.one_more
    assert "one more" not in ask_text([note], [_draft(old)], str)
    assert _settled(old, _check(exactly, steps=steps), seen=seen) and _settled(old, _check(exactly, HEADING, steps=steps), seen=seen)
    assert not _settled(old, _check(exactly, _shown(role="heading", name="Task list"), steps=steps), seen=seen)


def test_a_rewrite_that_ends_a_contradiction_is_not_refused_for_this_flag() -> None:
    goal, seen = "Cards can be hidden and shown again with Hide and Unhide", '- main:\n  - heading "Cards"\n  - button "Hide Card A"'
    hide, unhide = _press("Hide Card A"), _press("Unhide Card A")
    first = _draft(_check(_hidden(role="button", name="Hide Card A"), _shown(role="heading", name="Cards"), steps=[hide]), "hide")
    back = _draft(_check(_shown(role="button", name="Unhide Card A"), steps=[hide, hide]), "back")
    better = _draft(_check(_hidden(role="button", name="Unhide Card A"), steps=[hide, unhide]), "back")
    assert [note.check_id for note in notes(goal, [first, back], seen) if note.rewrite] == ["back"]
    assert settle(goal, [first, back], [better], seen) == [first, better]
    assert check_flags(better[2], "x", seen=seen, goal=goal) == [ONLY_SAYS_GONE]
    # Any other flag that the first one had not still refuses it.
    worse = _draft(_check(_hidden(role="button", name="Unhide Card A"), _shown(text="Hide"), steps=[hide, unhide]), "back")
    assert settle(goal, [first, back], [worse], seen) == [first, back]


def test_every_gap_that_wants_something_that_stays_asks_for_it_by_its_role() -> None:
    """A model that wrote ``text "Cards"`` had its check dropped: "Sort cards" holds that too."""
    show, hides = {"action": "click", "target": {"role": "button", "name": "Show hidden"}}, _press("Hide Card A")
    goal = """Cards can be hidden. A 'Show hidden' toggle shows the hidden cards. A note on a card has "Cancel"."""
    drafts = [
        _draft(_check(_shown(role="button", name="Unhide Card A"), steps=[hides, show]), "shows"),
        _draft(_check(_shown(text="q7 note"), steps=[{"action": "fill", "target": {"label": "Note"}, "value": "q7 note"}, _press("Save")]), "notes"),
    ]
    asks = [note.ask for note in notes(goal, drafts, SEEN) if "still there then" in note.ask]
    assert len(asks) == 3 and all("by its role" in ask for ask in asks)


def test_nothing_is_said_twice_where_the_check_is_told_to_expect_what_the_page_then_shows() -> None:
    exactly = {**_hidden(role="button", name="Save"), "exactly": True}
    check = _check(exactly, steps=[_press("Open"), _types("8111"), _press("Save")])
    [flag] = check_flags(check, "x", seen=SEEN + '\n  - button "Save profile"', goal=GOAL)
    assert "expect what the page then shows" in flag


def test_a_new_check_that_closes_a_gap_is_kept_with_its_flag() -> None:
    """It sees a switch that cannot be turned off. Dropped for the flag, nothing would."""
    show = {"role": "button", "name": "Show hidden"}
    hides, sees = _press("Hide Card A"), _shown(role="button", name="Unhide Card A")
    first = [_draft(Check.model_validate({"steps": [hides, {"action": "click", "target": show}], "expect": [sees]}), "shows")]
    off = {"steps": [hides, *[{"action": "click", "target": show}] * 2], "expect": [_hidden(role="button", name="Unhide Card A")]}
    goal = "A card can be hidden. A 'Show hidden' toggle shows them."
    kept = settle(goal, first, [_draft(Check.model_validate(off), "off")], SEEN)
    assert [name for name, _d, _c in kept] == ["shows", "off"]
    assert check_flags(kept[1][2], "x", seen=SEEN, goal=goal) == [ONLY_SAYS_GONE]


def test_the_drafting_models_are_told_before_they_write() -> None:
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "what must still be there" in plain and "an empty page passes" in plain


# -- a list that is empty then, and is expected to be visible (#476) -------------------------------------------
#
# Seen in a live draft for "a question before a task is removed". The model has the list from the page, where it stands empty.

TODO = (
    '- main:\n  - heading "Todo" [level=1]\n  - textbox "What needs doing?"\n  - button "Add"\n  - list "Tasks"\n  - text: 0 left\n'
    '  - button "Clear completed"\n- [data-testid="remaining-count"] text="0 left"\n- placeholder="What needs doing?"'
)
ASKS = 'Pressing the "×" of a task asks "Remove this task?" with the buttons "Yes, remove" and "Keep it".'
LIST, TITLE = _shown(role="list", name="Tasks"), _shown(role="heading", name="Todo")
LEFT = {"kind": "text", "target": {"test_id": "remaining-count"}, "equals": "0 left"}
ALPHA, NO_ALPHA = {"action": "fill", "target": {"placeholder": "What needs doing?"}, "value": "q7 alpha"}, _hidden(text="q7 alpha")
REMOVES = [ALPHA, ADD, _press("Delete q7 alpha"), _press("Yes, remove")]


def _empty(check: Check, seen: str | None = TODO, goal: str = ASKS) -> bool:
    return any(EMPTY_LIST in flag for flag in check_flags(check, "Yes, remove takes the task off", seen=seen, goal=goal))


def test_a_list_that_ends_empty_and_is_expected_to_be_visible_is_flagged() -> None:
    [flag] = check_flags(_check(NO_ALPHA, LIST, LEFT, NO_ERRORS, steps=REMOVES), "x", seen=TODO, goal=ASKS)
    assert flag == f'"list "Tasks" is visible": {EMPTY_LIST}' and "takes no space" in EMPTY_LIST and "a right app fails" in EMPTY_LIST
    assert _empty(_check(NO_ALPHA, LIST, steps=[*REMOVES, AGAIN])) and _empty(_check(_hidden(role="listitem", name="q7 alpha"), LIST, steps=REMOVES))
    assert _empty(_check(LIST, steps=[]))  # nothing was put in
    assert _empty(_check({"kind": "count", "target": {"role": "listitem"}, "max": 0}, LIST, steps=[ADD]))  # and none is there


@pytest.mark.parametrize(
    ("check", "seen", "goal"),
    [
        # An item is left, or may be: one that is not said to be gone, one that something else put in, one the change puts in.
        (_check(NO_ALPHA, LIST, steps=[{**ALPHA, "value": "q7 bravo"}, ADD, *REMOVES]), TODO, ASKS),
        (_check(LIST, steps=[ALPHA, ADD]), TODO, ASKS),
        (_check(_hidden(role="button", name="Star q7 alpha"), LIST, steps=[ALPHA, ADD, _press("Star q7 alpha")]), TODO, ASKS),
        (_check(LIST, steps=[_press("Load examples")]), TODO, ASKS),
        (_check(LIST, _shown(text="Buy milk"), steps=[]), TODO, ASKS),
        (_check(LIST, _count(1, role="listitem"), steps=[]), TODO, ASKS),
        # The list had items, or text, or nobody knows: no page, a part of one, another page.
        (_check(NO_ALPHA, LIST, steps=REMOVES), TODO.replace('"Tasks"', '"Tasks":\n    - listitem: Buy tea'), ASKS),
        (_check(NO_ALPHA, LIST, steps=REMOVES), TODO.replace('"Tasks"', '"Tasks": All done'), ASKS),
        (_check(NO_ALPHA, LIST, steps=REMOVES), TODO.replace('list "Tasks"', 'list "Projects"'), ASKS),
        (_check(NO_ALPHA, LIST, steps=REMOVES), None, ASKS),
        (_check(NO_ALPHA, LIST, steps=REMOVES), TODO + "\n- ... (truncated)", ASKS),
        (_check(NO_ALPHA, LIST, steps=[*REMOVES, {"action": "goto", "value": "/done"}]), TODO, ASKS),
        # What an empty list says may stand in the list.
        (_check(NO_ALPHA, LIST, steps=REMOVES), TODO, ASKS + ' When no task is left, the list says "Nothing to do yet".'),
        (_check(NO_ALPHA, LIST, _shown(text="All done"), steps=REMOVES), TODO, ASKS),
        # A heading is seen, and a count finds a list of no size.
        (_check(NO_ALPHA, TITLE, steps=REMOVES), TODO, ASKS),
        (_check(NO_ALPHA, _count(1, role="list", name="Tasks"), steps=REMOVES), TODO, ASKS),
    ],
)
def test_a_list_is_not_flagged_where_code_cannot_tell_that_it_is_empty(check: Check, seen: str | None, goal: str) -> None:
    assert not _empty(check, seen, goal)


def test_the_empty_list_goes_back_once_for_its_heading() -> None:
    old = _check(NO_ALPHA, LIST, LEFT, NO_ERRORS, steps=REMOVES)
    for draft in (old, _check(NO_ALPHA, LIST, steps=REMOVES)):  # one note, not two for the same
        [note] = notes(ASKS, [_draft(draft)], TODO)
        assert note.check_id == "deletes" and EMPTY_LIST in note.flag and note.ask == SAY_WHAT_THE_EMPTY_LIST_HAS
        asked = ask_text([note], [_draft(draft)], lambda text: f"<data>{text}</data>")
        assert f"<data>{note.flag}</data>" in asked and "every other expectation as it is" in asked and "cannot fail" not in asked

    def taken(*expect: dict[str, Any], of: Check = old, **more: Any) -> bool:
        return _settled(of, _check(*expect, steps=more.get("steps", REMOVES)), ASKS, TODO)

    assert taken(NO_ALPHA, TITLE, LEFT, NO_ERRORS) and taken(NO_ALPHA, LEFT, NO_ERRORS)
    # It says no longer what stays, it lost something else, it names what the page has not, or it still has the list.
    alone = _check(NO_ALPHA, LIST, NO_ERRORS, steps=REMOVES)
    assert taken(NO_ALPHA, TITLE, NO_ERRORS, of=alone) and not taken(NO_ALPHA, NO_ERRORS, of=alone)
    assert not taken(TITLE, LEFT, NO_ERRORS) and not taken(NO_ALPHA, TITLE, NO_ERRORS) and not taken(NO_ALPHA, TITLE, LEFT, NO_ERRORS, steps=REMOVES[:3])
    for other in (_shown(role="heading", name="Tasks"), _shown(text="Todo"), _shown(role="region", name="Tasks")):
        assert not taken(NO_ALPHA, other, LEFT, NO_ERRORS), other
    # Another note about the same check goes alone, and then the list may not be left out.
    twice = _check(NO_ALPHA, LIST, LEFT, _shown(text="Add"), steps=REMOVES)
    [note] = notes(ASKS, [_draft(twice)], TODO)
    assert _empty(twice) and HELD_BEFORE in note.flag
    assert taken(NO_ALPHA, LIST, LEFT, of=twice) and not taken(NO_ALPHA, TITLE, LEFT, of=twice)


# -- the seeded bug: Delete leads to an empty page ---------------------------------------------------------------

APP = """<!doctype html>
<html><head><meta charset="utf-8"><title>Tasks</title><link rel="icon" href="data:,"></head>
<body>
  <main><h1>Tasks</h1><label>New task <input id="new"></label><button id="add">Add</button><ul id="list" aria-label="All of them"></ul></main>
  <script>
    document.getElementById("add").onclick = () => {
      const li = document.createElement("li");
      li.innerHTML = "<span></span> <button>Delete</button>";
      li.querySelector("span").textContent = document.getElementById("new").value;
      li.querySelector("button").onclick = () => { __DELETE__ };
      document.getElementById("list").append(li);
    };
  </script>
</body></html>
"""


def _site(folder: Path, delete: str) -> Path:
    folder.mkdir()
    (folder / "index.html").write_text(APP.replace("__DELETE__", delete), encoding="utf-8")
    return folder


@pytest.mark.anyio
async def test_the_check_that_is_drafted_after_the_flag_sees_a_delete_that_empties_the_page(tmp_path: Path) -> None:
    first, better = _check(GONE, NO_ERRORS), _check(GONE, NO_ERRORS, HEADING)

    def drafted(check: Check) -> dict[str, Any]:
        return {"id": "deletes", "description": "A deleted task is gone", "check": check.model_dump(exclude_none=True)}

    model = ScriptedChatModel(submit(behaviours=["A task can be deleted"], checks=[drafted(first)]), submit(checks=[drafted(better)]))
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, run_dir=tmp_path)
    [made] = result.checks
    assert made.check == better and len(model.seen) == 2 and SAY_WHAT_STAYS in str(model.seen[1][1].content)

    runner = CheckRunner(action_timeout=20.0, expect_timeout=3.0, replay_failed=False)
    with StaticAppServer(_site(tmp_path / "good", "li.remove();")) as good, StaticAppServer(_site(tmp_path / "bug", 'document.body.innerHTML = "";')) as bug:
        right = await runner.run(good.url, [("first", first), ("deletes", made.check)])
        wrong = await runner.run(bug.url, [("first", first), ("deletes", made.check)])
        [empty] = await runner.run(good.url, [("list", _check(GONE, _shown(role="list", name="All of them")))])
    assert [r.passed for r in right] == [True, True], [r.summary() for r in right]
    assert [r.passed for r in wrong] == [True, False], [r.summary() for r in wrong]
    assert not empty.passed and "takes up no space" in empty.summary()  # what is flagged above (#476): the app is right
