"""A check that looks for the fields of a form inside a list item that the page does not have is flagged, and may be corrected (#501).

Seen live: the loans of a page are plain blocks. A program read their rows, and the draft was told so. 14 of 15 drafted checks
pressed "Edit Car loan" and then typed into ``spinbutton "Loan amount" in listitem "Car loan"``. There is no list item, so no
right app passed, and nothing said so before the coding agent was paid.

Code says so, asks the drafting model once, and takes a correction only when it is what the page has: the field of the form that
has just opened, by itself (#445). It changes no check on its own: whether the rows stay as they are is for the goal to say.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.drafted import mended
from contexer.contract.lint import check_flags
from contexer.contract.plainrow import NOT_AN_ITEM, as_on_the_page, item_flags, with_what_was_corrected
from contexer.contract.sendback import Note, ask_text, notes, settle
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests import loan_page
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, shows

ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines], controls=[f'button "Delete {name}"']) for name, *lines in (CAR, STUDENT)]
OUTLINE = [
    "- navigation:",
    "  - list:",
    "    - listitem:",
    '      - link "Overview"',
    "- main:",
    '  - spinbutton "Loan amount"',
    '  - heading "Saved loans" [level=4]',
    "  - paragraph: Car loan",
    "  - paragraph: Balance $8,000 | Rate 4.5%",
    '  - button "Delete Car loan"',
    "  - paragraph: Student loan",
]
SEEN = "\n".join(["The page at index.html:", *OUTLINE, *fact_lines(ROWS, [], GOAL)])
IN_CAR = {"role": "listitem", "name": "Car loan"}
AMOUNT = {"role": "spinbutton", "name": "Loan amount"}
GO = {"action": "goto", "value": "index.html"}


def _page(*outline: str, rows: list[PageRow] = ROWS) -> str:
    return "\n".join(["The page at index.html:", "- main:", *outline, *fact_lines(rows, [], GOAL)])


# As a page is read whose rows are items: a link comes first, a cell has a colon in it, a name has a quote.
REAL_ITEMS = {
    "a link before the name": ("listitem", _page("  - list:", "    - listitem:", '      - link "View":', "        - /url: /loans/0", "      - paragraph: Car loan")),
    "a photo before the name": ("article", _page("  - article:", '    - link "Photo":', "      - /url: /l/0", '      - img "Photo"', '    - heading "Car loan" [level=3]')),
    "a line that YAML had to quote": ("row", _page("  - table:", """    - 'row "Car loan Due: 2027-01-15 Delete"':""", '      - cell "Car loan"')),
    "a name in two parts": ("listitem", _page("  - list:", "    - listitem:", "      - strong: Car", "      - text: loan")),
}


def _fill(value: str = "5000", field: dict[str, Any] = AMOUNT, within: dict[str, Any] | None = IN_CAR) -> dict[str, Any]:
    return {"action": "fill", "target": {**field, **({"within": within} if within else {})}, "value": value}


def _made(steps: list[dict[str, Any]], expect: list[dict[str, Any]] | None = None, seen: str | None = SEEN) -> Check:
    check = Check.model_validate({"steps": steps, "expect": expect or [shows("Balance $5,000 | Rate 4.5%")]})
    return as_on_the_page(check, seen)


def _lines(check: Check) -> list[str]:
    return [step.describe() for step in check.steps]


def test_a_field_of_the_form_that_a_step_opens_is_named_by_itself() -> None:
    save = {"action": "click", "target": {"role": "button", "name": "Save", "within": IN_CAR}}
    name = {"label": "Loan name"}
    made = _made([GO, OPEN, _fill(), _fill("Car", name), save])
    assert _lines(made) == [
        "go to index.html",
        'click button "Edit Car loan"',
        'fill spinbutton "Loan amount" with "5000"',
        'fill field labelled "Loan name" with "Car"',
        'click button "Save"',
    ]
    [held] = _made([GO, OPEN], [{"kind": "value", "target": {**AMOUNT, "within": IN_CAR}, "equals": "8000"}]).expect
    assert held.describe() == 'value of spinbutton "Loan amount" equals "8000"'


# -- the flag, the question to the model, and what of its answer is taken -------------------------------------------

DRAFTED = Check.model_validate({"steps": [GO, OPEN, _fill(), SAVE], "expect": [shows("Balance $5,000 | Rate 4.5%"), shows("Balance $20,000 | Rate 6%")]})
RIGHT = DRAFTED.model_copy(update={"steps": [*DRAFTED.steps[:2], Check.model_validate({"steps": [_fill(within=None)], "expect": [shows("x")]}).steps[0], DRAFTED.steps[3]]})


def _placed(check: Check, seen: str | None = SEEN, **more: Any) -> list[Note]:
    return [note for note in notes(GOAL, [("saves", "Saving an amount", check)], seen, **more) if note.placed]


def _settled(answer: Check | None, check: Check = DRAFTED, seen: str | None = SEEN, **more: Any) -> Check:
    drafts = [("saves", "Saving an amount", check)]
    [(_id, _said, kept)] = settle(GOAL, drafts, [("saves", "", answer)] if answer is not None else [], seen, **more)
    return kept


def test_code_says_it_and_names_no_field_otherwise_by_itself() -> None:
    """The first version of this rule wrote the check anew, whatever the goal or the person said. Right apps failed then.

    What code writes is the item whatever its role (#437): the same place, in blocks and in a list."""
    [[(_id, _said, made)]] = mended(GOAL, [("saves", "Saving an amount", DRAFTED)], SEEN)
    fill = 'fill spinbutton "Loan amount" in the item "Car loan" under "Saved loans" with "5000"'
    assert _lines(made) == [*_lines(DRAFTED)[:2], fill, _lines(DRAFTED)[3]] and made.expect == DRAFTED.expect
    assert as_on_the_page(made, SEEN) == RIGHT and item_flags(made, SEEN) == []
    [flag] = [flag for flag in check_flags(DRAFTED, "Saving an amount", seen=SEEN, goal=GOAL) if NOT_AN_ITEM in flag]
    assert flag.startswith('listitem "Car loan" is not on the page')
    assert _settled(None) == DRAFTED  # a model that has a reason not to answer: the flag stays, and a person reads it


def test_the_model_is_asked_once_with_what_the_page_has() -> None:
    [note] = _placed(DRAFTED)
    assert 'fill spinbutton "Loan amount" in listitem "Car loan" with "5000" -> fill spinbutton "Loan amount" with "5000"' in note.flag
    text = ask_text([note], [("saves", "Saving an amount", DRAFTED)], lambda said: f"<page>{said}</page>")
    assert f"<page>{note.flag}</page>" in text  # a name of the page is data
    assert text.count("- saves:") == 1 and "Expectations that cannot fail" not in text
    # A person who has just corrected the draft has said how a control is called and where it is: they are not overruled.
    assert _placed(DRAFTED, corrected=True) == [] and _settled(RIGHT, corrected=True) == DRAFTED


def test_a_correction_is_taken_when_it_is_what_the_page_has_and_nothing_else_is() -> None:
    assert _settled(RIGHT) == RIGHT
    fill, save = RIGHT.steps[2], RIGHT.steps[3]
    others = {
        "another value": RIGHT.model_copy(update={"steps": [*RIGHT.steps[:2], fill.model_copy(update={"value": "1"}), save]}),
        "another field": RIGHT.model_copy(update={"steps": [*RIGHT.steps[:2], Check.model_validate({"steps": [_fill(field={"label": "Rate"}, within=None)], "expect": [shows("x")]}).steps[0], save]}),
        "a step less": RIGHT.model_copy(update={"steps": RIGHT.steps[:3]}),
        "the same again": DRAFTED,
    }
    for how, answer in others.items():
        assert _settled(answer) == DRAFTED, how
    # An expectation is corrected by the answer too, and not beside it.
    held = {"kind": "value", "target": {"role": "spinbutton", "name": "Loan amount", "within": IN_CAR}, "equals": "5000"}
    reads = Check.model_validate({"steps": [GO, OPEN, _fill("5000")], "expect": [shows("Balance"), held]})
    whole = as_on_the_page(reads, SEEN)
    assert whole.expect != reads.expect and with_what_was_corrected(reads, whole, SEEN) == whole
    assert with_what_was_corrected(reads, whole.model_copy(update={"expect": reads.expect}), SEEN) == reads  # whole or not at all
    # What it says otherwise beside the correction is not taken, and the correction is.
    assert _settled(RIGHT.model_copy(update={"expect": RIGHT.expect[:1]})) == RIGHT
    assert _settled(RIGHT.model_copy(update={"login": False})) == RIGHT


def test_another_fault_of_the_same_check_is_corrected_with_it() -> None:
    """Rate 0% is expected of a loan that says 6%, and no step changes that one (#404)."""
    wrong = DRAFTED.model_copy(update={"expect": [DRAFTED.expect[0], Check.model_validate({"steps": [], "expect": [shows("Balance $20,000 | Rate 0%")]}).expect[0]]})
    said = [("saves", "Saving an amount leaves the other loan as it was", wrong)]
    assert {(note.placed, note.against_the_page) for note in notes(GOAL, said, SEEN) if note.check_id} == {(True, False), (False, True)}
    [(_id, _said, kept)] = settle(GOAL, said, [("saves", "", RIGHT)], SEEN)
    assert kept == RIGHT


def test_what_no_correction_is_known_for_is_flagged_for_the_person() -> None:
    """The page tells that the item is not there, and not how the control is called that the work adds."""
    archive = {"action": "click", "target": {"role": "button", "name": "Archive", "within": IN_CAR}}
    in_it = [
        Check.model_validate({"steps": [GO, archive], "expect": [shows("Archived")]}),
        Check.model_validate({"steps": [GO], "expect": [{"kind": "visible", "target": {"text": "Archived", "within": IN_CAR}}]}),
        Check.model_validate({"steps": [GO], "expect": [{"kind": "count", "target": {"text": "Archived"}, "within": IN_CAR, "min": 1}]}),
    ]
    for check in in_it:
        assert len(item_flags(check, SEEN)) == 1 and _placed(check) == [], check


# Steps that may lead to another page or another view of this one before the check looks inside the item.
LEADS_AWAY: dict[str, dict[str, Any]] = {
    "a button": {"action": "click", "target": {"role": "button", "name": "All loans"}},
    "a tab": {"action": "click", "target": {"role": "tab", "name": "Table"}},
    "an entry of a menu": {"action": "click", "target": {"role": "menuitem", "name": "Loans"}},
    "a text": {"action": "click", "target": {"text": "All loans"}},
    "a link by its place": {"action": "click", "target": {"css": "a[href='/loans']"}},
    "Enter": {"action": "press", "value": "Enter"},
    "a choice": {"action": "select", "target": {"label": "View"}, "value": "Table"},
    "a box": {"action": "check", "target": {"label": "As a table"}},
    "a search": {"action": "fill", "target": {"label": "Search"}, "value": "car"},
    "a button of the page while the form is open": {"action": "click", "target": {"role": "button", "name": "Delete Car loan"}},
}


@pytest.mark.parametrize("name", LEADS_AWAY)
def test_where_a_step_may_have_led_away_nothing_is_said_of_the_page(name: str) -> None:
    first = [GO, OPEN] if "while the form" in name else [GO]
    check = Check.model_validate({"steps": [*first, LEADS_AWAY[name], OPEN, _fill()], "expect": [shows("Balance $5,000 | Rate 4.5%")]})
    assert item_flags(check, SEEN) == [] and as_on_the_page(check, SEEN) == check
    again = check.model_copy(update={"steps": [*check.steps[:-2], check.steps[0], *check.steps[-2:]]})  # opened anew, the page is known
    assert len(item_flags(again, SEEN)) == 1 and "listitem" not in " ".join(_lines(as_on_the_page(again, SEEN)))


@pytest.mark.parametrize("start", [{"login": False}, {"data": "no-loans"}])
def test_a_visitor_and_other_data_have_a_page_nobody_has_read(start: dict[str, Any]) -> None:
    check = DRAFTED.model_copy(update=start)
    assert item_flags(check, SEEN) == [] and as_on_the_page(check, SEEN) == check


@pytest.mark.parametrize(("address", "known"), [("/", True), ("http://localhost:3000", True), ("http://localhost:3000/", True), ("http://localhost:3000?view=table", False), ("http://localhost:3000#/loans", False), ("/?view=table", False)])
def test_an_address_with_a_question_is_another_page(address: str, known: bool) -> None:
    seen = "\n".join([*OUTLINE, *fact_lines(ROWS, [], GOAL)])  # the start page
    check = Check.model_validate({"steps": [{"action": "goto", "value": address}, OPEN, _fill()], "expect": [shows("x")]})
    assert bool(item_flags(check, seen)) is known


def test_a_page_with_more_rows_than_are_listed_does_not_say_that_there_is_one_of_that_name() -> None:
    many = [ROWS[0], *(PageRow(heading="Saved loans", name=f"Loan {n}", texts=["y" * 200], controls=[]) for n in range(40))]
    seen = "\n".join(["The page at index.html:", *OUTLINE, *fact_lines(many, [], GOAL)])
    assert "more are not listed)" in seen and 'row "Car loan"' in seen
    assert item_flags(DRAFTED, seen) == [] and as_on_the_page(DRAFTED, seen) == DRAFTED


def test_a_button_that_the_page_has_already_is_not_named_alone() -> None:
    """With an "Edit" that does nothing, "Loan amount" and "Save" of the form at the top would be filled in and pressed."""
    beside = SEEN.replace('  - spinbutton "Loan amount"', '  - spinbutton "Loan amount"\n  - button "Save"')
    save = {"action": "click", "target": {"role": "button", "name": "Save", "within": IN_CAR}}
    assert _lines(_made([GO, OPEN, save], seen=beside))[-1] == 'click button "Save" in listitem "Car loan"'
    assert _lines(_made([GO, OPEN, save]))[-1] == 'click button "Save"'


LONGER = SEEN.replace('  - spinbutton "Loan amount"', '  - spinbutton "Loan amount"\n  - button "Save loan"')
ONLY_THAT = " (the one called exactly that)"


def test_a_button_whose_name_a_longer_one_on_the_page_holds_is_the_one_called_exactly_that() -> None:
    """The third review: the replay takes "Save loan" of the form at the top for "Save", when nothing is called just "Save"."""
    drafted = Check.model_validate({"steps": [GO, OPEN, _fill(), _press("Save")], "expect": [shows("Balance $5,000")]})
    right = as_on_the_page(drafted, LONGER)
    assert _lines(right)[2:] == ['fill spinbutton "Loan amount" with "5000"', f'click button "Save"{ONLY_THAT}']
    assert f'-> click button "Save"{ONLY_THAT}' in _placed(drafted, LONGER)[0].flag
    # The model may write the line without the word for it. What is taken has it: that is only stricter.
    loose = right.model_copy(update={"steps": [step.model_copy(update={"exactly": None}) for step in right.steps]})
    assert _settled(loose, drafted, LONGER) == right == _settled(right, drafted, LONGER)
    # Its own "Save" without a place is held to that too: else only the field changes, and "Save loan" is pressed for it.
    unplaced = drafted.model_copy(update={"steps": [*drafted.steps[:3], *DRAFTED.steps[3:]]})
    assert as_on_the_page(unplaced, LONGER) == right
    # One more expectation in the same answer, which another line asked for, is not lost for the word.
    goal = 'Each saved loan has an "Edit" button that opens a form with "Remove". Remove takes that loan away.'
    gone = Check.model_validate({"steps": [GO, OPEN, _fill("0"), _press("Save")], "expect": [{"kind": "hidden", "target": {"text": "Car loan"}}]})
    whole = as_on_the_page(gone, LONGER)
    more = [*gone.expect, *Check.model_validate({"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Saved loans"}}]}).expect]
    answer = whole.model_copy(update={"steps": [step.model_copy(update={"exactly": None}) for step in whole.steps], "expect": more})
    [(_id, _said, kept)] = [draft for draft in settle(goal, [("gone", "An amount of 0 takes it away", gone)], [("gone", "", answer)], LONGER) if draft[0] == "gone"]
    assert kept == whole.model_copy(update={"expect": more})
    # A link or a text with that word is no other button.
    text = SEEN.replace('  - spinbutton "Loan amount"', '  - link "Save loan"\n  - paragraph: Save your loans here')
    assert _lines(as_on_the_page(drafted, text))[-1] == 'click button "Save"'


# What may send the form at the top of the page, in which "Loan amount" is typed when "Edit" does nothing.
MAY_SEND_ANOTHER: dict[str, tuple[str, dict[str, Any]]] = {
    "Enter": (SEEN, {"action": "press", "value": "Enter"}),
    "Enter in the field": (SEEN, {"action": "press", "target": AMOUNT, "value": "Enter"}),
    "Enter in the field, in its place": (SEEN, {"action": "press", "target": {**AMOUNT, "within": IN_CAR}, "value": "Enter"}),
    "a button the page has": (SEEN.replace('  - spinbutton "Loan amount"', '  - spinbutton "Loan amount"\n  - button "Save"'), SAVE),
    "a button by its text": (SEEN, {"action": "click", "target": {"text": "Save"}}),
    "a button by its place in the code": (SEEN, {"action": "click", "target": {"css": "form button"}}),
    "one without a name": ("\n".join(["The page at index.html:", *OUTLINE, *fact_lines([row.model_copy(update={"controls": []}) for row in ROWS], [], GOAL)]), {"action": "click", "target": {"role": "button"}}),
    "what closes a form, by its text": (SEEN, {"action": "click", "target": {"text": "Cancel"}}),
}


@pytest.mark.parametrize("how", MAY_SEND_ANOTHER)
def test_nothing_is_corrected_when_a_later_press_may_send_another_form(how: str) -> None:
    seen, press = MAY_SEND_ANOTHER[how]
    drafted = Check.model_validate({"steps": [GO, OPEN, _fill(), press], "expect": [shows("Balance $5,000")]})
    assert as_on_the_page(drafted, seen) == drafted and len(item_flags(drafted, seen)) == 1
    # Before the field is typed into, or once the page is opened again, it is no press of that kind.
    for steps in ([GO, press, GO, OPEN, _fill()], [GO, OPEN, _fill(), GO, press]):
        if "within" not in press.get("target", {}):  # that one would keep its place there too
            check = Check.model_validate({"steps": steps, "expect": [shows("x")]})
            assert item_flags(as_on_the_page(check, seen), seen) == [] != item_flags(check, seen), steps
    escape = Check.model_validate({"steps": [GO, OPEN, _fill(), {"action": "press", "value": "Escape"}], "expect": [shows("Balance $8,000")]})
    assert item_flags(as_on_the_page(escape, seen), seen) == []  # it sends nothing


# -- what the page has: the one correction that is taken --------------------------------------------------------------


@pytest.mark.parametrize(
    "seen",
    [
        None,  # no page was read
        "",
        SEEN.replace("- main:", "- main:\n  - ... (12 lines left out)"),
        SEEN.replace("  - paragraph: Car loan", "  - listitem: Car loan"),
        SEEN.replace("  - paragraph: Car loan", '  - listitem "Car loan":'),
        SEEN.replace("  - paragraph: Car loan", "  - listitem:\n    - paragraph: Car loan"),
        SEEN.split("What a program")[0],  # no row of that name was read
    ],
)
def test_nothing_changes_where_the_page_has_such_an_item_or_does_not_tell(seen: str | None) -> None:
    steps = [GO, OPEN, _fill(), SAVE]
    assert _lines(_made(steps, seen=seen))[2] == 'fill spinbutton "Loan amount" in listitem "Car loan" with "5000"'


@pytest.mark.parametrize("name", REAL_ITEMS)
def test_an_item_the_page_has_is_seen_however_its_line_is_written(name: str) -> None:
    """The review of this rule: on such a page a right app passed the check as it was drafted, and failed what code made of it."""
    role, seen = REAL_ITEMS[name]
    within = {"role": role, "name": "Car loan"}
    assert f"in {role}" in _lines(_made([OPEN, _fill(within=within)], seen=seen))[-1]


def test_after_a_press_in_the_form_only_what_belongs_to_the_form_is_named_alone() -> None:
    """The form may be closed then. Alone, "Archive" is the first row's: an app that archives nothing else passed."""

    def press(name: str, row: str = "Student loan") -> dict[str, Any]:
        return {"action": "click", "target": {"role": "button", "name": name, "within": {"role": "listitem", "name": row}}}

    student = {"role": "listitem", "name": "Student loan"}
    edit = {"action": "click", "target": {"role": "button", "name": "Edit Student loan"}}
    start = [GO, edit, _fill("", within=student), press("Save")]
    assert _lines(_made([*start, press("Archive")]))[-1] == 'click button "Archive" in listitem "Student loan"'
    # The form that refused a value is still open: what was pressed in it before, and what closes it.
    refused = _lines(_made([*start, press("Save"), press("Cancel")]))
    assert refused[2:] == ['fill spinbutton "Loan amount" with ""', *['click button "Save"'] * 2, 'click button "Cancel"']
    # Opened again it is a form of that row again. Not a field that the page has outside of it: that one could be meant then.
    again = _lines(_made([*start, edit, _fill("7", within=student)]))
    assert again[-2:] == ['click button "Edit Student loan"', 'fill spinbutton "Loan amount" with "7"']
    assert "in listitem" in _lines(_made([*start, _fill("7", within=student)]))[-1]


def test_what_a_field_holds_is_not_read_alone_where_the_page_says_it_already() -> None:
    """An "Edit" that opens nothing would pass: the form at the top of the page has that field, and that value."""
    currency = {"role": "combobox", "name": "Currency"}
    seen = SEEN.replace('  - spinbutton "Loan amount"', '  - spinbutton "Loan amount"\n  - combobox "Currency":\n    - option "USD" [selected]\n    - option "EUR"\n  - spinbutton "Rate": "4"')
    for field, value, alone in ((currency, "USD", False), (currency, "EUR", True), ({"role": "spinbutton", "name": "Rate"}, "4", False), ({"role": "spinbutton", "name": "Rate"}, "9", True), (AMOUNT, "8000", True)):
        [held] = _made([GO, OPEN], [{"kind": "value", "target": {**field, "within": IN_CAR}, "equals": value}], seen=seen).expect
        assert ("listitem" not in held.describe()) is alone, (field, value)
    # Nor what is only told in part: a field that is empty has it as well as the right one.
    [part] = _made([GO, OPEN], [{"kind": "value", "target": {**AMOUNT, "within": IN_CAR}, "matches": "^$"}]).expect
    assert "listitem" in part.describe()


def test_only_a_page_that_was_read_says_how_its_rows_are_laid_out() -> None:
    """A draft is given two pages, and a check may open a third one, which the goal is about to add."""
    items = "\n".join(["- main:", "  - list:", "    - listitem:", "      - paragraph: Car loan", *fact_lines(ROWS, [], GOAL)])
    seen = f"Page address: /dashboard (where the app puts a person who has signed in; a check starts at /)\n{items}\n{SEEN.replace('index.html', '/dashboard/profile')}"

    def on(address: str) -> str:
        return _lines(_made([{"action": "goto", "value": address}, OPEN, _fill()], seen=seen))[-1]

    def is_flagged(address: str) -> bool:
        return bool(item_flags(Check.model_validate({"steps": [{"action": "goto", "value": address}, OPEN, _fill()], "expect": [shows("x")]}), seen))

    assert on("/dashboard/profile") == 'fill spinbutton "Loan amount" with "5000"' and is_flagged("/dashboard/profile")
    assert "in listitem" in on("/dashboard") and not is_flagged("/dashboard")  # the start page has them as items
    assert "in listitem" in on("/dashboard/loans") and not is_flagged("/dashboard/loans")  # nobody has seen that one
    link = {"action": "click", "target": {"role": "link", "name": "Overview"}}
    there = [{"action": "goto", "value": "/dashboard/profile"}, link, OPEN, _fill()]
    assert "in listitem" in _lines(_made(there, seen=seen))[-1]  # a link may lead anywhere


def _press(name: str, row: str = "Car loan", role: str = "button") -> dict[str, Any]:
    return {"action": "click", "target": {"role": role, "name": name, "within": {"role": "listitem", "name": row}}}


# Steps after the form of "Car loan" was opened, the last of which keeps its place: the form may be closed, or it is not of the form.
KEEPS_ITS_PLACE: dict[str, list[dict[str, Any]]] = {
    "the page is opened again": [OPEN, GO, _fill()],
    "the form was cancelled": [OPEN, _press("Save"), _press("Cancel"), _press("Save")],
    "Enter was pressed in it": [OPEN, _fill(), {"action": "press", "value": "Enter"}, _fill("6")],
    "a link is no part of a form": [OPEN, _press("History", role="link")],
    "a button that opens two rows": [{"action": "click", "target": {"role": "button", "name": "Edit Car loan and Student loan"}}, _fill()],
    "and is of neither": [
        {"action": "click", "target": {"role": "button", "name": "Edit Car loan and Student loan"}},
        _fill(within={"role": "listitem", "name": "Student loan"}),
    ],
    "a switch opens no form": [_press("Edit", role="switch")],
    "a field with no name, once something was pressed": [
        OPEN,
        {"action": "press", "value": "Enter"},
        {"action": "fill", "target": {"role": "textbox", "within": IN_CAR}, "value": "5"},
    ],
}


@pytest.mark.parametrize("name", KEEPS_ITS_PLACE)
def test_what_may_not_be_of_the_open_form_keeps_its_place(name: str) -> None:
    assert "in listitem" in _lines(_made([GO, *KEEPS_ITS_PLACE[name]]))[-1]


def test_a_button_pressed_again_is_the_one_of_the_form_where_the_page_has_no_other() -> None:
    assert _lines(_made([GO, OPEN, _press("Save"), _press("Save")]))[-2:] == ['click button "Save"'] * 2
    # A check of which a part would stay where it is, is left as it is: with the flag, and with nothing put right by half.
    again = [GO, OPEN, _press("Save"), _press("Archive"), _press("Save")]
    assert all("in listitem" in line for line in _lines(_made(again))[2:])


@pytest.mark.parametrize(
    "expect",
    [
        {"kind": "attribute", "target": {**AMOUNT, "within": IN_CAR}, "attribute": "placeholder", "equals": "0"},
        {"kind": "value", "target": {**AMOUNT, "within": {"role": "listitem", "name": "Student loan"}}, "equals": "8000"},
        {"kind": "value", "target": {"css": "input", "within": IN_CAR}, "equals": "8000"},
    ],
)
def test_only_the_value_of_a_named_field_of_the_open_row_is_read_alone(expect: dict[str, Any]) -> None:
    assert "in listitem" in _made([GO, OPEN], [expect]).expect[0].describe()


@pytest.mark.parametrize(
    "outline",
    [
        ("  - list:", "    - listitem: Fees", "    - paragraph: Car loan"),  # beside the item, not in it
        ("  - list:", "    - listitem: Car insurance"),
        ("  - table:", '    - row "Car loan"'),  # an item, and of another role than the one that was drafted
    ],
)
def test_an_item_that_is_not_this_row_does_not_keep_the_place(outline: tuple[str, ...]) -> None:
    assert _lines(_made([GO, OPEN, _fill()], seen=_page(*outline)))[-1] == 'fill spinbutton "Loan amount" with "5000"'


@pytest.mark.parametrize(("heading", "alone"), [("Closed loans", False), ("saved  loans", True)])
def test_the_heading_a_check_names_is_that_of_the_row(heading: str, alone: bool) -> None:
    within = {**IN_CAR, "under": heading}
    assert ("listitem" not in _lines(_made([GO, OPEN, _fill(within=within)]))[-1]) is alone


def test_two_rows_of_one_name_on_a_page_are_told_apart_by_nothing_but_their_place() -> None:
    closed = PageRow(heading="Closed loans", name="Car loan", texts=["Car loan"], controls=['button "Remove"'])
    seen = "\n".join(["The page at index.html:", *OUTLINE, *fact_lines([closed, *ROWS], [], GOAL)])
    edit = {"action": "click", "target": {"role": "button", "name": "Edit", "within": IN_CAR}}
    assert "in listitem" in _lines(_made([GO, edit], seen=seen))[1]
    under = {**IN_CAR, "under": "Closed loans"}
    [_go, step] = _lines(_made([GO, {"action": "click", "target": {"role": "button", "name": "Archive", "within": under}}], seen=seen))
    assert 'in listitem "Car loan" under "Closed loans"' in step


def test_what_could_be_about_another_element_keeps_its_place() -> None:
    delete = {"action": "click", "target": {"role": "button", "name": "Delete", "within": IN_CAR}}
    delete_car = {"action": "click", "target": {"role": "button", "name": "Delete Car loan", "within": IN_CAR}}
    in_the_other = _fill(within={"role": "listitem", "name": "Student loan"})
    kept: list[list[dict[str, Any]]] = [
        [GO, _fill(), OPEN],  # before the form is open: the field at the top of the page has that name too
        [GO, OPEN, _fill(), {"action": "press", "target": {**AMOUNT, "within": IN_CAR}, "value": "Tab"}],
        [GO, OPEN, in_the_other],  # the form is another row's
        [GO, OPEN, delete],  # the row has it already
        [GO, OPEN, delete_car],
        [GO, delete_car, _fill()],  # nothing was opened to be changed
        [GO, OPEN, {"action": "click", "target": {"role": "button", "name": "Cancel"}}, _fill()],  # and closed again
        [GO, OPEN, SAVE, GO, _fill()],
    ]
    for steps in kept:
        assert any("in listitem" in line for line in _lines(_made(steps))), steps
    # Gone, seen and counted: without its place each of these could hold for the field at the top of the page.
    for kind in ({"kind": "visible"}, {"kind": "hidden"}, {"kind": "count", "min": 1}):
        [expectation] = _made([GO, OPEN], [{**kind, "target": {**AMOUNT, "within": IN_CAR}}]).expect
        assert "listitem" in expectation.describe(), kind
    # What the form held is read while it is open.
    [value] = _made([GO, OPEN, _fill(), SAVE], [{"kind": "value", "target": {**AMOUNT, "within": IN_CAR}, "equals": "5000"}]).expect
    assert "listitem" in value.describe()


def test_no_button_is_given_another_name() -> None:
    """The live model makes every correction it is asked for, whatever the goal says. Told to press "Edit Car loan" for "Edit" in the
    row, it made a check that a right app with a real table and an "Edit" in each row fails."""
    for name in ("Edit", "Edit Car loan", "Archive", "Open", "Save", "Complete task"):
        check = Check.model_validate({"steps": [GO, _press(name), _fill(), SAVE], "expect": [shows("Balance $5,000")]})
        assert as_on_the_page(check, SEEN) == check and not _placed(check), name
        assert len(item_flags(check, SEEN)) == 1  # the person is told


# -- the flag is no reason to refuse what the model adds or corrects ---------------------------------------------------

TABLE = 'Turn the saved loans into a real table. Each row has an "Edit" button that opens its values in a form with "Save". Save updates that loan.'
IN_ROW = {"role": "row", "name": "Car loan"}


@pytest.mark.parametrize("corrected", [False, True])
def test_a_new_check_that_looks_inside_the_item_the_goal_asks_for_is_kept(corrected: bool) -> None:
    """The third review: only "Edit opens the form" was left then, and an "Edit" that saves nothing passes that."""
    edit = {"action": "click", "target": {"role": "button", "name": "Edit", "within": IN_ROW}}
    drafts = [("opens", "Edit opens the form", Check.model_validate({"steps": [GO, edit], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Save"}}]}))]
    seen_in_it = [{"kind": kind, "target": {"text": text, "within": IN_ROW}} for kind, text in (("visible", "$5,000"), ("hidden", "$8,000"))]
    saves = Check.model_validate({"steps": [GO, edit, _fill(within=None), SAVE], "expect": seen_in_it})
    kept = settle(TABLE, drafts, [("saves", "Saving replaces the old value", saves)], SEEN, corrected=corrected)
    assert [check_id for check_id, _d, _c in kept] == ["opens", "saves"]
    assert any(NOT_AN_ITEM in flag for flag in check_flags(saves, "", seen=SEEN, goal=TABLE))  # and the person is told


def test_a_check_that_only_says_what_is_gone_is_asked_for_more_beside_its_place() -> None:
    """Else it came back with its place put right, and passed on an empty page."""
    remove = {"action": "click", "target": {"role": "button", "name": "Remove"}}
    goal = 'Each saved loan has an "Edit" button that opens a form with "Remove". Remove takes that loan away.'
    drafted = Check.model_validate({"steps": [GO, OPEN, _fill("0"), remove], "expect": [{"kind": "hidden", "target": {"text": "Car loan"}}]})
    drafts = [("removes", "Remove takes the loan away", drafted)]
    asked = notes(goal, drafts, SEEN)
    assert [note.check_id for note in asked if note.placed] == ["removes"] == [note.check_id for note in asked if note.one_more]
    stays = Check.model_validate({"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Saved loans"}}]}).expect
    whole = as_on_the_page(drafted, SEEN).model_copy(update={"expect": [*drafted.expect, *stays]})
    [(_id, _said, kept)] = [draft for draft in settle(goal, drafts, [("removes", "", whole)], SEEN) if draft[0] == "removes"]
    assert kept == whole


def test_what_any_row_of_that_name_has_already_is_left_as_it_is() -> None:
    """Seen live: the start page lists the same two loans as the page the goal is about, with other buttons."""
    start = [PageRow(heading="Loan Snapshot", name=row.name, texts=row.texts, controls=['button "Edit limits"']) for row in ROWS]
    seen = "\n".join(["- main:", *fact_lines(start, [], GOAL), SEEN])
    for at, name in (("index.html", "Delete"), ("/", "Edit limits")):
        there = {"action": "click", "target": {"role": "button", "name": name, "within": IN_CAR}}
        assert _lines(_made([{"action": "goto", "value": at}, there], seen=seen))[1] == f'click button "{name}" in listitem "Car loan"'
    assert _lines(_made([GO, OPEN, _fill()], seen=seen))[2] == 'fill spinbutton "Loan amount" with "5000"'


def test_an_article_or_a_table_row_is_looked_for_in_the_same_way() -> None:
    for role in ("article", "row"):
        within = {"role": role, "name": "Car loan"}
        assert _lines(_made([GO, OPEN, _fill(within=within)]))[2] == 'fill spinbutton "Loan amount" with "5000"', role
        there = SEEN.replace("  - paragraph: Car loan", f'  - {role} "Car loan 8,000"')
        assert "in " in _lines(_made([GO, OPEN, _fill(within=within)], seen=there))[2], role
    form = {"role": "form", "name": "Car loan"}  # a form is no item of a list: the app may well have one
    assert "in form" in _lines(_made([GO, OPEN, _fill(within=form)]))[2]


@pytest.mark.parametrize(("html", "right"), [(loan_page.with_edit(), True), (loan_page.with_edit(script=""), False)])
def test_in_a_browser_the_right_app_passes_then_and_one_without_the_form_does_not(tmp_path: Path, html: str, right: bool) -> None:
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    amount = {"label": "Loan amount"}
    steps = [GO, OPEN, _fill("Car loan", {"label": "Loan name"}), _fill("5000", amount), _fill("4.5", {"label": "Interest rate"}), SAVE]
    drafted = Check.model_validate({"steps": steps, "expect": [shows("Balance $5,000 | Rate 4.5%"), shows("Balance $20,000 | Rate 6%")]})
    with StaticAppServer(tmp_path) as server:
        before, after = asyncio.run(CheckRunner(action_timeout=1.0, expect_timeout=1.5).run(server.url, [("before", drafted), ("after", as_on_the_page(drafted, SEEN))]))
    assert not before.passed  # as it was drafted, no app of plain blocks passes
    assert after.passed is right, after


_ADDS = """
document.getElementById('add').onclick = () => {
  const row = document.createElement('div');
  row.innerHTML = '<p>New loan</p><p>Balance $' + Number(document.getElementById('q').value).toLocaleString('en-US') + '</p>';
  document.querySelector('main').append(row);
};
const edit = document.getElementById('e');
if (edit.dataset.opens) edit.onclick = () => {
  const form = document.createElement('div');
  form.innerHTML = '<label>Loan amount <input type=number id=a></label><button id=s>Save</button>';
  edit.parentElement.append(form);
  form.querySelector('#s').onclick = () => { document.getElementById('b').textContent = 'Balance $' + Number(form.querySelector('#a').value).toLocaleString('en-US'); form.remove(); };
};
"""


@pytest.mark.parametrize("opens", ["yes", ""])
def test_in_a_browser_another_forms_longer_button_is_not_pressed_for_it(tmp_path: Path, opens: str) -> None:
    html = f"""<!doctype html><title>Loans</title><main><label>Loan amount <input type=number id=q></label><button id=add>Save loan</button>
<h4>Saved loans</h4><div><p>Car loan</p><p id=b>Balance $8,000</p><button id=e data-opens="{opens}">Edit Car loan</button></div></main><script>{_ADDS}</script>"""
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    drafted = Check.model_validate({"steps": [GO, OPEN, _fill(), _press("Save")], "expect": [shows("Balance $5,000")]})
    right = as_on_the_page(drafted, LONGER)
    loose = right.model_copy(update={"steps": [step.model_copy(update={"exactly": None}) for step in right.steps]})
    with StaticAppServer(tmp_path) as server:
        said, without = asyncio.run(CheckRunner(action_timeout=1.0, expect_timeout=1.5).run(server.url, [("said", right), ("without", loose)]))
    assert said.passed is bool(opens), said
    assert without.passed  # what the word is for: without it an "Edit" that does nothing passes
