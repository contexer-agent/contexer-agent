"""A drafted check changes one item and expects what it typed in every one (#343)."""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.everyitem import EVERY_ITEM
from contexer.contract.kinds import cannot_pass
from contexer.contract.lint import check_flags
from contexer.contract.sendback import notes, settle
from contexer.verification.checks import Check

GOAL = "Each medicine keeps how many tablets are left"
ARTICLE = {"role": "article"}
CARD = {"role": "article", "name": "Atorvastatin"}
LOAN = {"test_id": "saved-loan-item"}
SAVE = {"role": "button", "name": "Save"}


def _click(name: str, within: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **({"within": within} if within else {})}}


def _fill(label: str, value: str, within: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label, **({"within": within} if within else {})}, "value": value}


def _each(text: str, within: dict[str, Any], **bounds: int) -> dict[str, Any]:
    return {"kind": "count", "target": {"text": text}, "within": within, **(bounds or {"min": 1})}


def _check(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": list(expect)})


def _tablets(steps_in: dict[str, Any], read_in: dict[str, Any]) -> Check:
    return _check([_fill("Tablets left", "12", steps_in), _click("Save", steps_in)], _each("12 left", read_in))


def _loan(steps_in: dict[str, Any], read_in: dict[str, Any]) -> Check:
    return _check([_click("Edit", steps_in), _fill("Amount", "4321"), _click("Save")], _each("4,321", read_in, min=1, max=1))


def _flagged(check: Check, seen: str | None = None, goal: str = GOAL) -> bool:
    return any(EVERY_ITEM in flag for flag in check_flags(check, seen=seen, goal=goal))


def _cards(*names: str) -> str:
    return "- main:\n" + "\n".join(f'  - article "{name}":\n    - heading "{name}" [level=3]\n    - textbox "Tablets left"' for name in names)


TWO = _cards("Atorvastatin", "Metformin")


@pytest.mark.parametrize(
    "check", [_tablets(ARTICLE, ARTICLE), _tablets(CARD, ARTICLE), _loan(LOAN, LOAN), _loan({"css": "li.loan-row"}, {"css": "li.loan-row"})], ids=["any", "named", "test id", "css"]
)
def test_what_is_typed_into_one_and_expected_in_each_is_flagged(check: Check) -> None:
    assert _flagged(check)
    contract = Contract.model_validate({"id": "x", "goal": GOAL, "criteria": [{"id": "c", "description": "It is kept", "check": check}]})
    assert not cannot_pass(contract)  # with one item it passes, so --yes goes on


def test_the_page_says_how_many_there_are() -> None:
    assert _flagged(_tablets(CARD, ARTICLE), TWO)
    assert not _flagged(_tablets(CARD, ARTICLE), _cards("Atorvastatin"))
    added = _check([_fill("Name", "q7 pills"), _click("Add"), *_tablets(CARD, ARTICLE).model_dump(exclude_none=True)["steps"]], _each("12 left", ARTICLE))
    assert _flagged(added, _cards("Atorvastatin"))
    ids = '- main:\n  - text: x\n- [data-testid="loan"] text="a"'
    assert not _flagged(_loan({"test_id": "loan"}, {"test_id": "loan"}), ids)
    assert _flagged(_loan({"test_id": "loan"}, {"test_id": "loan"}), ids + '\n- [data-testid="loan"] text="b"')


FORM = {"test_id": "profile-form"}
RIGHT = {
    "each card has a button": (_check([_click("Save", CARD)], {"kind": "count", "target": SAVE, "within": ARTICLE, "min": 1}), GOAL),
    "after Clear all no card shows a mark": (_check([_fill("Mark", "12", CARD), _click("Clear all")], _each("12", ARTICLE, max=0)), GOAL),
    "none of them shows it": (_check([_fill("Mark", "12", CARD), _click("Undo")], _each("12", ARTICLE, max=0)), GOAL),
    "the same item by name": (_tablets(CARD, CARD), GOAL),
    "the whole page": (_check([_fill("Tablets left", "12", CARD), _click("Save", CARD)], {"kind": "count", "target": {"text": "12 left"}, "min": 1}), GOAL),
    "every item changed": (
        _check([_fill("Left", "12", CARD), _fill("Left", "12", {**CARD, "name": "Metformin"}), _click("Save")], _each("12 left", ARTICLE)),
        GOAL,
    ),
    "a search": (_check([_fill("Search", "milk")], _each("milk", {"role": "listitem"})), GOAL),
    "a search and then a press": (_check([_fill("Search", "milk"), _click("Star", {"role": "listitem"})], _each("milk", {"role": "listitem"})), GOAL),
    "a press and then a filter": (_check([_click("Star", {"role": "listitem"}), _fill("Filter by name", "milk")], _each("milk", {"role": "listitem"})), GOAL),
    "apply to all": (_check([_fill("Price", "12", CARD), _click("Apply to all")], _each("12", ARTICLE)), GOAL),
    "the goal changes all": (_tablets(CARD, ARTICLE), "Changing the count in one card changes it in every card"),
    "a unit every card has": (_check([_fill("Left", "12", CARD)], _each("tablets", ARTICLE)), GOAL),
    "one form of the page": (_check([_fill("Name", "Jo", FORM), _click("Save", FORM)], _each("Jo", FORM)), GOAL),
    "a dialog": (_check([_fill("Name", "Jo", {"role": "dialog"})], _each("Jo", {"role": "dialog"})), GOAL),
    "a new item": (_check([_fill("Name", "q7 pills"), _click("Add")], _each("q7 pills", {"role": "list"})), GOAL),
}


@pytest.mark.parametrize("name", RIGHT)
def test_a_right_check_has_no_such_flag(name: str) -> None:
    check, goal = RIGHT[name]
    assert not _flagged(check, None, goal) and not _flagged(check, TWO, goal)


ALL_OF_THEM = [
    "A discount saved on one card shows on all cards",
    "The discount is global",
    "A discount set on one product appears on every product",
    "A discount on one card goes to the other cards",
    "The whole shop has one discount",
    "All cards share the discount",
    "When one card gets a discount, the rest get it too",
    "Every product shows the same discount",
    "The discount shows on each card",
]


@pytest.mark.parametrize("goal", ALL_OF_THEM)
def test_a_goal_that_wants_it_in_all_has_no_flag(goal: str) -> None:
    lamp = {"role": "article", "name": "Lamp"}
    check = _check([_fill("Discount", "15", lamp), _click("Save", lamp)], _each("15% off", ARTICLE))
    assert _flagged(check) and not _flagged(check, None, goal)


def test_it_is_for_the_person_and_no_answer_reads_less() -> None:
    """Counted in the one card, the check passes an app that shows the discount nowhere else."""
    drafts = [("left", "The number is kept", _tablets(CARD, ARTICLE))]
    assert not [note for note in notes(GOAL, drafts, TWO) if EVERY_ITEM in note.flag]
    assert settle(GOAL, drafts, [("left", "", _tablets(CARD, CARD))], TWO) == drafts


SAVES = 'Each medicine has an "Edit" button that opens its values in a form with "Save". Save updates that medicine.'


def test_a_new_check_that_closes_a_gap_is_kept_with_the_flag() -> None:
    edit = _click("Edit", CARD)
    opens = _check([{"action": "goto", "value": "/"}, edit], {"kind": "visible", "target": SAVE})
    saves = _check([{"action": "goto", "value": "/"}, edit, _fill("Tablets left", "12"), _click("Save")], _each("12 left", ARTICLE), {"kind": "hidden", "target": {"text": "30 left", "within": CARD}})
    assert _flagged(saves, TWO, SAVES)
    kept = settle(SAVES, [("opens", "Edit opens the form", opens)], [("saves", "Saving keeps the number", saves)], TWO)
    assert [check_id for check_id, _said, _check in kept] == ["opens", "saves"]
