"""A draft that looks inside a ``listitem`` which the page has as plain blocks is written to look inside the ``item`` (#437).

The checks are those of the live run: 11 looked inside ``listitem "Car loan"`` of a page whose loans are blocks, and none could run.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.drafted import as_drafted, mended
from contexer.contract.models import Contract
from contexer.contract.plainrow import NOT_AN_ITEM, as_items, as_on_the_page, item_flags
from contexer.contract.samename import items_there_several_times
from contexer.contract.sendback import notes, settle
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.verification.models import AcceptanceCriterion

GOAL = 'On the profile page, each saved loan has a "Record payment" button that opens a form in that row. When the balance reaches 0 the row says "Paid off" and the button is gone.'
CAR = ("Car loan", "Balance $8,000 | Rate 4.5%", "Monthly payment $150")
STUDENT = ("Student loan", "Balance $20,000 | Rate 6%", "Deferred or grace period")
ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *more], controls=[f'button "Delete {name}"']) for name, *more in (CAR, STUDENT)]
OUTLINE = [
    "- main:", '  - heading "Profile" [level=3]', '  - textbox "Loan name"', '  - button "Add loan"', '  - heading "Saved loans" [level=5]', "  - text: 2 total",
    "  - paragraph: Car loan", "  - paragraph: Balance $8,000 | Rate 4.5%", '  - button "Delete Car loan"', "  - paragraph: Student loan",
    "  - paragraph: Balance $20,000 | Rate 6%", '  - button "Delete Student loan"', '  - button "Save profile"',
]  # fmt: skip


def page(outline: list[str] = OUTLINE, rows: list[PageRow] = ROWS) -> str:
    return "\n".join(["The page at /dashboard/profile:", *outline, *fact_lines(rows, [], GOAL)])


SEEN = page()
GO = {"action": "goto", "value": "/dashboard/profile"}
SAVE = {"action": "click", "target": {"role": "button", "name": "Save payment"}}
AMOUNT = {"action": "fill", "target": {"label": "Payment amount"}, "value": "8000"}
RECORD = {"role": "button", "name": "Record payment"}


def scope(name: str = "Car loan", role: str = "listitem", **more: Any) -> dict[str, Any]:
    return {"role": role, "name": name, **more}


def press(within: dict[str, Any]) -> dict[str, Any]:
    return {"action": "click", "target": {**RECORD, "within": within}}


def drafted(steps: list[dict[str, Any]], *expect: dict[str, Any], **more: Any) -> Check:
    return Check.model_validate({"steps": steps, "expect": list(expect) or [{"kind": "visible", "target": {"text": "Balance $7,500 | Rate 4.5%"}}], **more})


UNDER = scope(under="Saved loans")
GONE = [{"kind": "count", "target": {"text": "Paid off"}, "within": scope(), "min": 1}, {"kind": "count", "target": RECORD, "within": scope(), "max": 0}]
LIVE = {
    "a payment lowers the balance": drafted([GO, press(UNDER), AMOUNT, SAVE]),
    "a paid loan says so": drafted([GO, press(UNDER), AMOUNT, SAVE], *GONE),
    "and after a reload": drafted([GO, press(UNDER), AMOUNT, SAVE, GO], *GONE),
    "the other loan stays": drafted([GO, press(scope()), AMOUNT, SAVE], {"kind": "visible", "target": {**RECORD, "within": scope("Student loan")}}),
}


def mend(check: Check, seen: str | None = SEEN, goal: str = GOAL) -> Check:
    [[(_id, _said, made)]] = mended(goal, [("pays", "A payment", check)], seen)
    return made


def scopes(check: Check) -> list[Any]:
    targets = [step.target for step in check.steps] + [e.target for e in check.expect]
    return [w for w in [*(t.within for t in targets if t is not None), *(e.within for e in check.expect)] if w is not None]


@pytest.mark.parametrize("name", LIVE)
def test_the_live_drafts_look_inside_the_item_and_have_no_flag(name: str) -> None:
    assert item_flags(LIVE[name], SEEN)
    made = mend(LIVE[name])
    named = scopes(made)
    assert named and all((w.role, w.under) == ("item", "Saved loans") for w in named), made
    assert item_flags(made, SEEN) == []
    assert mend(made) == made


def test_the_contract_a_person_reads_has_it_too() -> None:
    made = AcceptanceCriterion(id="a", description="A paid loan says so", verification_method="interactive_test", check=LIVE["a paid loan says so"])
    contract = as_drafted(Contract(id="c", goal=GOAL, criteria=[made]), SEEN)
    [check] = [c.check for c in contract.criteria if c.check is not None]
    assert 'click button "Record payment" in the item "Car loan" under "Saved loans"' in [step.describe() for step in check.steps]


ITEMS = [line.replace("  - paragraph: Car loan", "  - listitem: Car loan").replace("  - paragraph: Student loan", "  - listitem: Student loan") for line in OUTLINE]
AS_DRAFTED: dict[str, tuple[str | None, str]] = {
    "the page has the list item": (page(ITEMS), GOAL),
    "no page was read": (None, GOAL),
    "a part was left out": (page([*OUTLINE, "  - ... (12 lines left out)"]), GOAL),
    "no row was read": (page(rows=[]), GOAL),
    "two rows of that name": (page(rows=[*ROWS, *ROWS]), GOAL),
    "rows without a heading": (page(rows=[row.model_copy(update={"heading": ""}) for row in ROWS]), GOAL),
    "two headings of that text": (page([*OUTLINE, '  - heading "Saved loans" [level=2]']), GOAL),
    "the goal asks for a table": (SEEN, "Show the saved loans as a table with a Record payment button in each row."),
    "the goal asks for list items": (SEEN, "Make the saved loans a semantic list, so that screen readers count them."),
}


@pytest.mark.parametrize("why", AS_DRAFTED)
def test_where_the_page_has_it_or_does_not_tell_the_draft_stays(why: str) -> None:
    seen, goal = AS_DRAFTED[why]
    for check in LIVE.values():
        assert mend(check, seen, goal) == check


def test_a_check_is_changed_whole_or_not_at_all() -> None:
    """One that also expects the row to be a list item says what the work is to make of it."""
    check = drafted([GO, press(scope())], {"kind": "visible", "target": scope()})
    assert mend(check) == check
    assert any(NOT_AN_ITEM in flag for flag in item_flags(check, SEEN))


def test_a_row_of_another_page_or_of_somebody_signed_out_is_left_alone() -> None:
    other = drafted([GO, press(scope()), {"action": "goto", "value": "/loans"}], {"kind": "visible", "target": {"text": "Paid off", "within": scope()}})
    first, last = scopes(mend(other))
    assert (first.role, last.role) == ("item", "listitem")
    for more in ({"login": False}, {"data": "no-loans"}):
        check = drafted([GO, press(scope())], **more)
        assert mend(check) == check


def test_a_heading_that_the_draft_names_otherwise_is_not_put_right() -> None:
    check = drafted([GO, press(scope(under="Old loans"))])
    assert mend(check) == check


def test_the_fields_of_a_form_are_still_asked_about() -> None:
    edit = {"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}
    amount = {"action": "fill", "target": {"role": "spinbutton", "name": "New amount", "within": scope()}, "value": "5000"}
    made = mend(drafted([GO, edit, amount, {"action": "click", "target": {"role": "button", "name": "Save"}}]))
    [note] = [note for note in notes(GOAL, [("edits", "Editing", made)], SEEN) if note.placed]
    assert 'in the item "Car loan" under "Saved loans"' in note.flag and NOT_AN_ITEM not in note.flag
    fill = made.steps[2]
    assert fill.target is not None
    right = made.model_copy(update={"steps": [*made.steps[:2], fill.model_copy(update={"target": fill.target.model_copy(update={"within": None})}), made.steps[3]]})
    [(_id, _said, kept)] = settle(GOAL, [("edits", "Editing", made)], [("edits", "", right)], SEEN)
    assert kept == as_on_the_page(made, SEEN)
    assert [step.describe() for step in kept.steps[2:]] == ['fill spinbutton "New amount" with "5000"', 'click button "Save" (the one called exactly that)']


def test_an_item_that_a_model_wrote_itself_is_counted_as_any_other() -> None:
    twice = "\n".join(["The page at /dashboard/profile:", "- main:", '  - heading "Saved loans" [level=5]', "  - list:", *["    - listitem: Car loan"] * 2])
    check = drafted([GO, press(scope(role="item", under="Saved loans"))])
    assert list(items_there_several_times(check, twice).values()) == [2]
    assert as_items(check, SEEN, GOAL) == check


def test_a_check_that_counts_list_items_without_a_name_keeps_its_flag() -> None:
    """The page has no list item, and only the work can make one: the flag on the row says just that."""
    for role in ("listitem", "row", "article"):
        for more in ({"kind": "count", "target": {"role": role}, "min": 2}, {"kind": "count", "target": RECORD, "within": {"role": role}, "min": 1}):
            check = drafted([GO, press(scope())], *GONE, more)
            assert mend(check) == check, more
            assert any(NOT_AN_ITEM in flag for flag in item_flags(check, SEEN))


@pytest.mark.parametrize("goal", [
    "Show the loans in table rows with a Record payment button", "Show loans in tabular form", "Change the div rows to li elements", "Turn saved loans into cards, each an article",
    "Make each loan a table row", "Render saved loans as <ul> items", "Put the saved loans in an HTML table", "Convert the saved loans to a table",
])
def test_a_goal_that_says_what_the_rows_are_to_be_keeps_the_role(goal: str) -> None:
    assert mend(LIVE["a paid loan says so"], goal=goal) == LIVE["a paid loan says so"]


@pytest.mark.parametrize("goal", [
    "Add a mailing list signup and a Record payment button", "On the page with a loan list, add Record payment", "Add a Record payment button to a loan in the list"])
def test_a_goal_that_only_speaks_of_a_list_does_not(goal: str) -> None:
    assert all(w.role == "item" for w in scopes(mend(LIVE["a paid loan says so"], goal=goal)))


@pytest.mark.parametrize(("heading", "under"), [
    ("Saved loans (2)", "Saved loans"), ("Saved loans [2]", "Saved loans"), ("Saved loans 2", "Saved loans"), ("2 loans", "loans"),
    ("Week 7", "Week 7"), ("5 Main Street", "5 Main Street"), ("2026 (2)", "2026 (2)"), ("(2)", "(2)"),
])
def test_the_count_in_a_heading_is_left_out(heading: str, under: str) -> None:
    """The work changes it. A number in brackets is one, and another one only when it is how many rows there are."""
    seen = page([line.replace('"Saved loans"', f'"{heading}"') for line in OUTLINE], [row.model_copy(update={"heading": heading}) for row in ROWS])
    draft = drafted([GO, press(scope())], *GONE)
    made = mend(draft, seen)
    assert [(w.role, w.under) for w in scopes(made)] == [("item", under)] * 3
    assert item_flags(made, seen) == [] and mend(made, seen) == made
    for other in (f'  - heading "{under}" [level=2]', f'  - heading "{under} (7)" [level=2]'):
        two = mend(draft, seen.replace("- main:", f"- main:\n{other}", 1))
        assert under == heading or {w.under for w in scopes(two)} == {heading}
