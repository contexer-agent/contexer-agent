"""What checks type into a field for an amount: no letters (#616), and cents where the sum has to come out even (#617).

The goal, the page and the checks are those of a live draft on a page with two loans.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.amounts import LETTERS, NO_CENTS, two_parts
from contexer.contract.gaps import NOT_CANCELLED, coverage_gaps
from contexer.contract.sendback import notes, settle
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

GOAL = (
    'On the profile page (/dashboard/profile), in "Saved loans", let me record a payment on a loan. Each saved loan has a "Record payment" button that '
    'opens a field "Payment amount" with "Save payment" and "Cancel". Saving takes the amount off the balance of that loan only. An amount that is zero is '
    'not saved and shows "Enter an amount greater than 0.". When the balance is 0, the loan shows "Paid off" and has no "Record payment" button.'
)
CAR, STUDENT = "Balance $8,000 | Rate 4.5%", "Balance $20,000 | Rate 6%"
ROWS = [
    PageRow(heading="Saved loans", name="Car loan", texts=["Car loan", CAR, "Monthly payment $150"], controls=['button "Delete Car loan"']),
    PageRow(heading="Saved loans", name="Student loan", texts=["Student loan", STUDENT, "Deferred"], controls=['button "Delete Student loan"']),
]
SEEN = "\n".join(['- heading "Saved loans" [level=5]', *fact_lines(ROWS, [], GOAL)])
FIELD = {"label": "Payment amount"}
GO = {"action": "goto", "value": "/dashboard/profile"}
CLEAN = {"kind": "no_errors"}


def _press(name: str, item: str = "") -> dict[str, Any]:
    within = {"within": {"role": "listitem", "name": item, "under": "Saved loans"}} if item else {}
    return {"action": "click", "target": {"role": "button", "name": name, **within}}


OPEN, SAVE, CANCEL = _press("Record payment", "Car loan"), _press("Save payment"), _press("Cancel")


def _fill(value: str, field: dict[str, Any] = FIELD) -> dict[str, Any]:
    return {"action": "fill", "target": field, "value": value}


def _sees(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


def _reads(text: str, part: str) -> dict[str, Any]:
    """The same said of a part of the row's text, as a live draft wrote it (#648)."""
    return {"kind": "text", "target": {"text": text}, "contains": part}


def _holds(value: str) -> dict[str, Any]:
    return {"kind": "value", "target": FIELD, "equals": value}


def _pays(*amounts: str, shows: str = "Balance $7,500 | Rate 4.5%") -> dict[str, Any]:
    return {"steps": [GO, *(step for amount in amounts for step in (OPEN, _fill(amount), SAVE))], "expect": [_sees(shows), CLEAN]}


PAYS = _pays("500")
AGAIN = {"steps": [GO, OPEN, _fill("375"), CANCEL, OPEN], "expect": [_holds(""), _sees(CAR), CLEAN]}
CANCELS = {"steps": [GO, OPEN, _fill("375"), CANCEL], "expect": [_sees(CAR), CLEAN]}
TYPES_LETTERS = {"steps": [GO, OPEN, _fill("q7k3v 375"), CANCEL, OPEN], "expect": [{"kind": "hidden", "target": {"text": "q7k3v 375"}}, _sees(CAR), CLEAN]}
CENTS = _pays("5999.90", "2000.10", shows="Paid off")


def _checks(**checks: dict[str, Any]) -> list[tuple[str, Check]]:
    return [(name, Check.model_validate(check)) for name, check in checks.items()]


def _drafts(**checks: dict[str, Any]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", check) for name, check in _checks(**checks)]


def _said(marker: str, goal: str = GOAL, seen: str | None = SEEN, **checks: dict[str, Any]) -> list[Any]:
    return [gap for gap in coverage_gaps(goal, _checks(**checks), seen) if marker in gap.flag]


# -- Cancel, and a field for a number (#616) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "check",
    [AGAIN, CANCELS, {**CANCELS, "expect": [_sees("Balance $8,000")]}, {**CANCELS, "expect": [_reads(CAR, "Balance $8,000")]}],
    ids=["with the form open again", "closed", "a part of the text", "the text contains it"],
)
def test_a_number_that_changed_nothing_in_the_row_is_a_cancel_that_was_checked(check: dict[str, Any]) -> None:
    assert _said(NOT_CANCELLED, pays=PAYS, check=check) == []


@pytest.mark.parametrize(
    "check",
    [
        {**AGAIN, "expect": [_holds(""), CLEAN]},  # an app that saves on Cancel empties the field as well
        {**AGAIN, "expect": [_holds(""), _sees(STUDENT), CLEAN]},  # the other loan
        {**AGAIN, "expect": [_holds(""), _sees("Car loan"), CLEAN]},  # its name says nothing of the balance
        {**AGAIN, "steps": [GO, OPEN, CANCEL, OPEN]},  # nothing was typed
        {**CANCELS, "steps": [GO, _press("Record payment", "Student loan"), *CANCELS["steps"][2:]]},  # typed for the other loan
        {**AGAIN, "steps": [*AGAIN["steps"], _fill("")]},  # emptied by the check itself
        {**CANCELS, "expect": [_sees("Monthly payment $150")]},  # a payment does not change it
        {**CANCELS, "expect": [_sees("Rate 4.5%")]},
        {**CANCELS, "expect": [_reads(CAR, "Rate 4.5%")]},
        {**CANCELS, "expect": [_reads(STUDENT, "Balance $20,000")]},
        *({**CANCELS, "steps": [GO, OPEN, _fill(value), CANCEL]} for value in ("0", "-5", "9000")),  # refused when it is saved too
    ],
)
def test_a_check_that_an_app_passes_which_saves_on_cancel_does_not_count(check: dict[str, Any]) -> None:
    assert len(_said(NOT_CANCELLED, pays=PAYS, check=check)) == 1


def test_where_only_numbers_are_typed_a_number_is_asked_for_and_else_a_text() -> None:
    [gap] = _said(NOT_CANCELLED, pays=PAYS, opens={"steps": [GO, OPEN, CANCEL], "expect": [_sees(CAR)]})
    assert "a number no other check uses" in gap.ask and "letters" in gap.ask and CAR in gap.ask and "[pays]" in gap.ask and "smaller" in gap.ask
    named = {"steps": [GO, _press("Add loan"), _fill("Boat", {"label": "Loan name"}), _fill("900"), SAVE], "expect": [_sees("Boat")]}
    [gap] = _said(NOT_CANCELLED, pays=PAYS, named=named)
    assert "types a text no other check uses" in gap.ask


def test_the_row_is_read_on_the_page_the_check_is_on() -> None:
    """Seen live: the draft had read the dashboard first, which lists the same loans in other words."""
    there = fact_lines([row.model_copy(update={"texts": [row.name, "Balance: $8,000"]}) for row in ROWS], [], GOAL)
    both = "\n".join(["Page address: /dashboard (where the app puts a person who has signed in)", *there, "The page at /dashboard/profile:", SEEN])
    assert _said(NOT_CANCELLED, seen=both, pays=PAYS, cancels=CANCELS) == []
    [gap] = _said(NOT_CANCELLED, seen=both, pays=PAYS)
    assert CAR in gap.ask and "Balance: $8,000" not in gap.ask


def test_letters_in_a_field_that_gets_only_numbers_are_flagged_and_close_nothing() -> None:
    [flagged] = _said(LETTERS, pays=PAYS, letters=TYPES_LETTERS)
    assert flagged.check_id == "letters" and '"q7k3v 375"' in flagged.flag and '"Payment amount"' in flagged.flag
    assert len(_said(NOT_CANCELLED, pays=PAYS, letters=TYPES_LETTERS)) == 1
    assert _said(LETTERS, letters=TYPES_LETTERS) == []  # no check says what the field is for
    assert _said(LETTERS, pays=PAYS, more=_pays("-5"), cents=_pays("1000.50"), empty=_pays("")) == []
    for value in ("$375", "59,90", "1,000"):  # a browser refuses these in a field for numbers too
        assert len(_said(LETTERS, pays=PAYS, sign=_pays(value))) == 1


def test_the_round_takes_a_check_with_a_number_and_refuses_one_with_letters() -> None:
    first = _drafts(pays=PAYS, cents=CENTS)
    assert any(NOT_CANCELLED in note.flag for note in notes(GOAL, first, SEEN))
    assert [name for name, _d, _c in settle(GOAL, first, _drafts(letters=TYPES_LETTERS), SEEN)] == ["pays", "cents"]
    assert [name for name, _d, _c in settle(GOAL, first, _drafts(cancels=CANCELS), SEEN)] == ["pays", "cents", "cancels"]
    # One that was drafted with letters goes back, and may come back with a number.
    drafted = _drafts(pays=PAYS, cents=CENTS, cancel=TYPES_LETTERS)
    assert [note.check_id for note in notes(GOAL, drafted, SEEN) if LETTERS in note.flag] == ["cancel"]
    assert dict((name, check) for name, _d, check in settle(GOAL, drafted, _drafts(cancel=CANCELS), SEEN))["cancel"] == Check.model_validate(CANCELS)
    less = {**CANCELS, "expect": [CLEAN]}
    assert dict((name, check) for name, _d, check in settle(GOAL, drafted, _drafts(cancel=less), SEEN))["cancel"] == Check.model_validate(TYPES_LETTERS)


# -- cents (#617) ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["Letters are refused too.", "Numbers only.", "It must be a number.", "It must be numeric.", "Invalid amounts are refused."])
def test_a_goal_that_says_what_comes_of_letters_may_have_them_typed(said: str) -> None:
    assert _said(LETTERS, f"{GOAL} {said}", pays=PAYS, letters=TYPES_LETTERS) == []


@pytest.mark.parametrize(("number", "words"), [("1984", "Dune"), ("90210", "SW1A 1AA"), ("5551234", "555-1234"), ("1001", "A-17")])
def test_a_field_that_got_a_number_once_is_no_field_for_amounts(number: str, words: str) -> None:
    field = {"label": "Title"}
    adds = {name: {"steps": [GO, _press("Add"), _fill(value, field), SAVE], "expect": [_sees(value)]} for name, value in (("one", number), ("two", words))}
    assert _said(LETTERS, **adds) == []


@pytest.mark.parametrize(
    "check",
    [
        {"steps": [GO], "expect": [_sees(CAR), CLEAN]},
        _pays("375", shows=CAR),
        {**TYPES_LETTERS, "steps": [GO, OPEN, _fill("375"), CANCEL], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Saved loans"}}]},
        {"steps": [GO, OPEN, _fill("375")], "expect": [_sees(CAR), CLEAN]},
        {**CANCELS, "steps": [GO, OPEN, _fill("9000"), CANCEL]},
        {**CANCELS, "steps": [GO, OPEN, _fill("$375"), CANCEL]},
    ],
    ids=["nothing typed", "saved", "the balance is not read", "not cancelled", "more than is owed", "a sign"],
)
def test_a_rewrite_of_the_letters_keeps_what_the_check_is_for(check: dict[str, Any]) -> None:
    drafted = _drafts(pays=PAYS, cents=CENTS, cancel=TYPES_LETTERS)
    assert dict((name, c) for name, _d, c in settle(GOAL, drafted, _drafts(cancel=check), SEEN))["cancel"] == Check.model_validate(TYPES_LETTERS)


def test_a_check_that_saves_letters_is_flagged_for_a_person_and_goes_to_no_model() -> None:
    """A rewrite with a number would expect the message of a refusal, and no app could pass it."""
    refused = {"steps": [GO, OPEN, _fill("abc"), SAVE], "expect": [_sees("Enter an amount greater than 0.")]}
    drafted = _drafts(pays=PAYS, cents=CENTS, cancels=CANCELS, refused=refused)
    assert [gap.ask for gap in _said(LETTERS, pays=PAYS, refused=refused)] == [""]
    assert not any(LETTERS in note.flag for note in notes(GOAL, drafted, SEEN))
    number = {**refused, "steps": [GO, OPEN, _fill("375"), SAVE]}
    assert dict((name, c) for name, _d, c in settle(GOAL, drafted, _drafts(refused=number), SEEN))["refused"] == Check.model_validate(refused)


def test_an_amount_that_is_hidden_proves_nothing_where_it_is_taken_off_another() -> None:
    hidden = {**CANCELS, "expect": [{"kind": "hidden", "target": {"text": "375"}}, CLEAN]}
    assert len(_said(NOT_CANCELLED, pays=PAYS, hidden=hidden)) == 1
    # No check says which number a payment changes: then every number of the row is asked for, and counts.
    all_of_it = _pays("8000", shows="Paid off")
    [gap] = _said(NOT_CANCELLED, all=all_of_it)
    assert "each text with a number" in gap.ask and "hidden" not in gap.ask
    assert len(_said(NOT_CANCELLED, all=all_of_it, cancels=CANCELS)) == 1
    assert _said(NOT_CANCELLED, all=all_of_it, cancels={**CANCELS, "expect": [_sees(CAR), _sees("Monthly payment $150")]}) == []


def _page_of(*rows: PageRow) -> str:
    return "\n".join(fact_lines(list(rows), [], GOAL))


def test_a_text_that_stands_twice_on_the_page_says_nothing_of_the_row() -> None:
    twice = ROWS[0].model_copy(update={"texts": ["Car loan", "Original $8,000", "Balance $8,000"]})
    pays = _pays("500", shows="Balance $7,500")
    page = _page_of(twice, ROWS[1])
    assert len(_said(NOT_CANCELLED, seen=page, pays=pays, cancels={**CANCELS, "expect": [_sees("$8,000")]})) == 1
    assert _said(NOT_CANCELLED, seen=page, pays=pays, cancels={**CANCELS, "expect": [_sees("Balance $8,000")]}) == []
    same = ROWS[1].model_copy(update={"texts": ["Student loan", CAR]})
    page = _page_of(ROWS[0], same)
    assert len(_said(NOT_CANCELLED, seen=page, pays=PAYS, cancels=CANCELS)) == 1
    inside = {"kind": "visible", "target": {"text": CAR, "within": {"role": "listitem", "name": "Car loan"}}}
    assert _said(NOT_CANCELLED, seen=page, pays=PAYS, cancels={**CANCELS, "expect": [inside]}) == []


def test_the_row_and_the_field_are_known_however_the_check_says_them() -> None:
    touched = {**CANCELS, "steps": [GO, OPEN, {"action": "click", "target": FIELD}, _fill("375"), CANCEL]}
    by_role = {**CANCELS, "steps": [GO, OPEN, _fill("375", {"role": "spinbutton", "name": "Payment amount"}), CANCEL]}
    for check in (touched, by_role):
        assert _said(NOT_CANCELLED, pays=PAYS, cancels=check) == []
    for other in (PageRow(heading="Saved loans", name="Car loan 10", texts=["Car loan 10", "Balance $90"]), PageRow(heading="Old loans", name="Car loan", texts=["Car loan", "Balance $90"])):
        assert _said(NOT_CANCELLED, seen=_page_of(*ROWS, other), pays=PAYS, cancels=CANCELS) == []
        assert len(_said(NO_CENTS, seen=_page_of(*ROWS, other), pays=PAYS)) == 1
    numbered = ROWS[0].model_copy(update={"texts": ["Car loan", "Invoice #12 | Balance $8,000"]})
    assert len(_said(NO_CENTS, seen=_page_of(numbered, ROWS[1]), pays=_pays("500", shows="Invoice #12 | Balance $7,500"))) == 1


def test_where_a_number_is_added_to_a_list_it_has_to_be_hidden() -> None:
    goal = 'The page has "Add weight" with a field "Weight", "Save" and "Cancel".'
    adds = {"steps": [GO, _press("Add weight"), _fill("72", {"label": "Weight"}), _press("Save")], "expect": [_sees("72 kg")]}
    page = "\n".join(fact_lines([PageRow(heading="Weights", name=f"{n} kg", texts=[f"{n} kg"]) for n in (70, 71)], [], goal))
    [gap] = _said(NOT_CANCELLED, goal, page, adds=adds)
    assert "a number no other check uses" in gap.ask and "to be hidden" in gap.ask and "70 kg" not in gap.ask
    cancels = {"steps": [GO, _press("Add weight"), _fill("64", {"label": "Weight"}), CANCEL], "expect": [{"kind": "hidden", "target": {"text": "64 kg"}}]}
    assert _said(NOT_CANCELLED, goal, page, adds=adds, cancels=cancels) == []


def _left(first: float, *paid: float) -> float:
    for amount in paid:
        first -= amount
    return first


def test_two_amounts_with_cents_are_asked_for_that_a_sum_without_rounding_gets_wrong() -> None:
    [gap] = _said(NO_CENTS, pays=PAYS, all=_pays("8000", shows="Paid off"))
    assert gap.check_id == "" and "[pays]" in gap.ask and '"5999.90"' in gap.ask and '"2000.10"' in gap.ask and "$8,000" in gap.ask
    assert _left(8000, 5999.90, 2000.10) != 0  # the app of the live run leaves this, and says "Balance $0" without "Paid off"


def test_a_balance_that_a_text_contains_is_read_as_well() -> None:
    """A live draft wrote every balance so, got no flag, and an app that does not round passed all of its checks (#648)."""
    pays = {**PAYS, "expect": [_reads("Balance $7,500 | Rate 4.5%", "Balance $7,500"), _reads(STUDENT, "Balance $20,000"), CLEAN]}
    [gap] = _said(NO_CENTS, pays=pays)
    assert "[pays]" in gap.ask and '"5999.90"' in gap.ask
    assert _said(NO_CENTS, pays=pays, cents=CENTS) == []


@pytest.mark.parametrize("whole", ["$100", "$20,000", "€ 7", "$1,234", "$999,999", "£3", "$100.30"])
def test_the_two_amounts_come_to_the_whole_and_a_plain_subtraction_does_not(whole: str) -> None:
    parts = two_parts(Decimal(whole.strip("$€£ ").replace(",", "")))
    assert parts is not None
    number = float(whole.strip("$€£ ").replace(",", ""))
    assert round(float(parts[0]) + float(parts[1]), 2) == number and _left(number, *map(float, parts)) != 0
    assert all("." in part and float(part) > 0 for part in parts)


def test_a_check_with_cents_closes_it_and_one_payment_with_cents_does_not() -> None:
    assert _said(NO_CENTS, pays=PAYS, cents=CENTS) == []
    assert len(_said(NO_CENTS, pays=PAYS, one=_pays("500.25"))) == 1
    assert len(_said(NO_CENTS, pays=PAYS, whole=_pays("5000.00", "3000.00", shows="Paid off"))) == 1
    assert len(_said(NO_CENTS, pays=PAYS, little=_pays("1.50", "2.50", shows="Paid off"))) == 1
    kept = settle(GOAL, _drafts(pays=PAYS, again=AGAIN), _drafts(cents=CENTS), SEEN)
    assert [name for name, _d, _c in kept] == ["pays", "again", "cents"]


def test_the_balance_is_meant_and_no_other_amount_of_the_row() -> None:
    row = ROWS[0].model_copy(update={"texts": ["Car loan", "Monthly payment $150", "Original $10,000 | Balance $8,000"]})
    page = "\n".join(fact_lines([row, ROWS[1]], [], GOAL))
    added = {"steps": [GO, _press("Add loan"), _fill("900", {"label": "Loan amount"}), SAVE], "expect": [_sees("Balance $900")]}
    [gap] = _said(NO_CENTS, seen=page, adds=added, pays=_pays("500", shows="Original $10,000 | Balance $7,500"))
    assert "$8,000" in gap.ask and "[pays]" in gap.ask


@pytest.mark.parametrize(
    "zero",
    [
        "",
        'If the amount is 0, it shows "Enter an amount".',
        "When the balance is 0 or less it is refused.",
        "The rate is 0% at first.",
        'When the stock is 0, the product shows "Sold out".',
    ],
)
def test_nothing_is_said_where_the_goal_says_nothing_of_a_balance_of_0(zero: str) -> None:
    goal = f"{GOAL.split(' When the balance is 0')[0]} {zero}"
    assert _said(NO_CENTS, goal, pays=PAYS) == []


def test_nothing_is_said_of_cents_where_no_check_takes_money_off() -> None:
    assert _said(NO_CENTS, f"{GOAL} Only whole dollars can be paid.", pays=PAYS) == []
    assert _said(NO_CENTS, seen=None, pays=PAYS) == []
    assert _said(NO_CENTS, opens={"steps": [GO, OPEN], "expect": [_sees(CAR)]}) == []
    assert _said(NO_CENTS, pays=_pays("7500")) == []  # the new balance is typed, and nothing is taken off
    for sign in ("¥", ""):
        rows = [row.model_copy(update={"texts": [text.replace("$", sign) for text in row.texts]}) for row in ROWS]
        assert _said(NO_CENTS, seen="\n".join(fact_lines(rows, [], GOAL)), pays=_pays("500", shows=f"Balance {sign}7,500 | Rate 4.5%")) == []


# -- in a browser ------------------------------------------------------------------------------------------------

PAGE = """<h5>Saved loans</h5><ul><li id=car></li><li>Student loan <p>Balance $20,000 | Rate 6%</p></li></ul><script>
let left = 8000
const car = document.getElementById("car")
function draw() {
  car.innerHTML = "Car loan <p>Balance $" + left.toLocaleString("en-US") + " | Rate 4.5%</p>" + (left === 0 ? "<p>Paid off</p>" : "<button>Record payment</button>")
  if (left !== 0) car.querySelector("button").onclick = () => {
    car.innerHTML += "<label>Payment amount <input type=number step=0.01></label><button id=s>Save payment</button><button id=c>Cancel</button>"
    const pay = () => { const paid = Number(car.querySelector("input").value); left = ROUNDED; draw() }
    car.querySelector("#s").onclick = pay
    car.querySelector("#c").onclick = CANCEL
  }
}
draw()
</script>"""
ROUNDS, DOES_NOT = "Math.round((left - paid) * 100) / 100", "left - paid"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("rounded", "cancel", "passed"),
    [(ROUNDS, "draw", {"cents": True, "whole": True, "cancels": True}), (DOES_NOT, "pay", {"cents": False, "whole": True, "cancels": False})],
    ids=["a right app", "one that does not round, and saves on Cancel"],
)
async def test_the_checks_that_are_asked_for_pass_a_right_app_and_fail_a_wrong_one(tmp_path: Path, rounded: str, cancel: str, passed: dict[str, bool]) -> None:
    page = tmp_path / "index.html"
    page.write_text(PAGE.replace("ROUNDED", rounded).replace("CANCEL", cancel), encoding="utf-8")
    here = {"action": "goto", "value": "/index.html"}
    checks = {"cents": CENTS, "whole": _pays("8000", shows="Paid off"), "cancels": CANCELS}
    checks = {name: {**check, "steps": [here, *check["steps"][1:]], "expect": check["expect"][:1]} for name, check in checks.items()}
    with StaticAppServer(tmp_path) as server:
        results = await CheckRunner(action_timeout=2.0, expect_timeout=1.5).run(server.url, _checks(**checks))
    assert {r.criterion_id: r.passed for r in results} == passed, [r.summary() for r in results]
