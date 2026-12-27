"""The fields of a form are not looked for inside a list item that the page does not have (#501).

Seen live: the loans of a page are plain blocks. A program read their rows, and the draft was told so. 14 of 15 drafted checks
pressed "Edit Car loan" and then typed into ``spinbutton "Loan amount" in listitem "Car loan"``. There is no list item, so no
right app passed, and nothing said so before the coding agent was paid.

Code takes the ``within`` off, where the page tells it that there is no such item. The step then says what the replay can find:
the field of the form that has just opened (#445).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.drafted import mended
from contexer.contract.plainrow import named_alone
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
    return named_alone(check, seen)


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


def test_both_ways_to_a_check_before_a_person_sees_it_have_the_rule() -> None:
    """``mended`` is what `run` and `contract draft` both call."""
    check = Check.model_validate({"steps": [GO, OPEN, _fill(), SAVE], "expect": [shows("Balance $5,000 | Rate 4.5%")]})
    [[(check_id, _said, made)]] = mended(GOAL, [("saves", "Saving an amount", check)], SEEN)
    assert check_id == "saves" and "listitem" not in " ".join(_lines(made))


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
    drafted = [{"action": "click", "target": {"role": "button", "name": "Edit", "within": within}}, _fill(within=within)]
    assert all(f"in {role}" in line for line in _lines(_made(drafted, seen=seen)))


def test_after_a_press_in_the_form_only_what_belongs_to_the_form_is_named_alone() -> None:
    """The form may be closed then. Alone, "Archive" is the first row's: an app that archives nothing else passed."""

    def press(name: str, row: str = "Student loan") -> dict[str, Any]:
        return {"action": "click", "target": {"role": "button", "name": name, "within": {"role": "listitem", "name": row}}}

    student = {"role": "listitem", "name": "Student loan"}
    start = [GO, press("Edit"), _fill("", within=student), press("Save")]
    assert _lines(_made([*start, press("Archive")]))[-1] == 'click button "Archive" in listitem "Student loan"'
    # The form that refused a value is still open: what was pressed in it before, and what closes it.
    refused = _lines(_made([*start, press("Save"), press("Cancel")]))
    assert refused[1:] == ['click button "Edit Student loan"', 'fill spinbutton "Loan amount" with ""', *['click button "Save"'] * 2, 'click button "Cancel"']
    # Opened again it is a form of that row again. Not a field that the page has outside of it: that one could be meant then.
    again = _lines(_made([*start, press("Edit"), _fill("7", within=student)]))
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

    assert on("/dashboard/profile") == 'fill spinbutton "Loan amount" with "5000"'
    assert "in listitem" in on("/dashboard")  # the start page has them as items
    assert "in listitem" in on("/dashboard/loans")  # nobody has seen that one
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
    again = [GO, OPEN, _press("Save"), _press("Archive"), _press("Save")]
    assert _lines(_made(again))[-2:] == ['click button "Archive" in listitem "Car loan"', 'click button "Save"']
    beside = SEEN.replace('  - spinbutton "Loan amount"', '  - spinbutton "Loan amount"\n  - button "Save"')
    assert _lines(_made(again, seen=beside))[-1] == 'click button "Save" in listitem "Car loan"'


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


def test_the_button_that_opens_the_form_of_such_a_row_has_the_name_of_the_row_in_its_own() -> None:
    """As the drafting model is told to write it, and as the replay looks for it (#435). No other control is renamed: code cannot
    tell a button of the row from one of its form ("Save Car loan"), or one that means something else ("Complete task" of "Task")."""
    edit = {"action": "click", "target": {"role": "button", "name": "Edit", "within": IN_CAR}}
    assert _lines(_made([GO, edit, _fill(), SAVE]))[1:3] == ['click button "Edit Car loan"', 'fill spinbutton "Loan amount" with "5000"']
    for name in ("Archive", "Open", "Rename", "Save", "Complete task"):
        other = {"action": "click", "target": {"role": "button", "name": name, "within": IN_CAR}}
        assert _lines(_made([GO, other]))[1] == f'click button "{name}" in listitem "Car loan"'
    whole = {"action": "click", "target": {"role": "button", "name": "Edit Car loan", "within": IN_CAR}}
    assert _lines(_made([GO, whole, _fill()]))[1:] == ['click button "Edit Car loan"', 'fill spinbutton "Loan amount" with "5000"']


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
        before, after = asyncio.run(CheckRunner(action_timeout=1.0, expect_timeout=1.5).run(server.url, [("before", drafted), ("after", named_alone(drafted, SEEN))]))
    assert not before.passed  # as it was drafted, no app of plain blocks passes
    assert after.passed is right, after
