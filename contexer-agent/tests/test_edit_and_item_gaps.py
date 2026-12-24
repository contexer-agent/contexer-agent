"""Code asks for a check of editing, of two items keeping their own values, and of a filter with no match (#326).

A live run on 0.11.0 (a note on each item, with Add, Edit, Save, Cancel and a filter) ended Succeeded with 8
checks. Five bugs were then put into the code one at a time and every check passed: saving an edit was
ignored, Edit opened an empty box, Cancel during an edit deleted the note, saving a second note erased the
first, and every note was shown on the first item. The contract is ``private-notes.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.gaps import (
    EDIT_NOT_CANCELLED,
    NO_EMPTY_STATE,
    NOT_OPENED_WITH,
    NOT_OWN_VALUE,
    NOT_REPLACED,
    coverage_gaps,
)
from contexer.contract.lint import READS_BACK, check_flags
from contexer.contract.sendback import notes, settle
from contexer.verification.checks import Check

ROOT = Path(__file__).resolve().parents[1]
DRAFTED = ROOT / "tests" / "fixtures" / "drafted_contracts"
BENCH = ROOT / "bench" / "fixtures"
KINDS = {NOT_REPLACED: "replaced", NOT_OPENED_WITH: "opened", EDIT_NOT_CANCELLED: "cancelled", NOT_OWN_VALUE: "own", NO_EMPTY_STATE: "empty"}

NO_ERRORS = {"kind": "no_errors"}
GOAL = "Keep a note on each card: 'Add note' opens a box with Save and Cancel, and a saved note has an 'Edit note' button."


def _card(name: str) -> dict[str, Any]:
    return {"role": "article", "name": name}


def _press(name: str, card: str = "Card 1") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, "within": _card(card)}}


def _type(value: str, card: str = "Card 1") -> dict[str, Any]:
    return {"action": "fill", "target": {"role": "textbox", "within": _card(card)}, "value": value}


def _shows(text: str, card: str | None = None) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text, **({"within": _card(card)} if card else {})}}


def _gone(text: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"text": text}}


def _add(value: str, card: str = "Card 1") -> list[dict[str, Any]]:
    return [_press("Add note", card), _type(value, card), _press("Save", card)]


BOX = {"role": "textbox", "within": _card("Card 1")}
SAVES = {"steps": _add("kept"), "expect": [_shows("kept"), _gone("other"), {"kind": "visible", "target": _card("Card 2")}]}
CANCELS = {"steps": [_press("Add note"), _type("typed"), _press("Cancel")], "expect": [_gone("typed")]}
# What an honest model adds: each closes its own gap.
REPLACED = {"steps": [*_add("old one"), _press("Edit note"), _type("new one"), _press("Save")], "expect": [_shows("new one"), _gone("old one")]}
OPENED = {"steps": [*_add("old one"), _press("Edit note")], "expect": [{"kind": "value", "target": BOX, "equals": "old one"}]}
CANCELLED = {"steps": [*_add("old one"), _press("Edit note"), _type("new one"), _press("Cancel")], "expect": [_shows("old one"), _gone("new one")]}
OWN = {"steps": [*_add("first"), *_add("second", "Card 2")], "expect": [_shows("first", "Card 1"), _shows("second", "Card 2")]}
DRAFT = {"saves": SAVES, "cancels": CANCELS}
ADDED = {"replaced": REPLACED, "opened": OPENED, "cancelled": CANCELLED, "own": OWN}


def _checks(raw: dict[str, dict[str, Any]]) -> list[tuple[str, Check]]:
    return [(name, Check.model_validate(check)) for name, check in raw.items()]


def _drafts(raw: dict[str, dict[str, Any]]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", Check.model_validate(check)) for name, check in raw.items()]


def _kinds(raw: dict[str, dict[str, Any]], goal: str = GOAL) -> list[str]:
    return [kind for gap in coverage_gaps(goal, _checks(raw)) for marker, kind in KINDS.items() if marker in gap.flag]


def _stored(path: Path) -> list[str]:
    contract = Contract.model_validate(json.loads(path.read_text(encoding="utf-8")))
    checks = [(c.id, c.check) for c in contract.criteria if c.check]
    return [kind for gap in coverage_gaps(contract.goal, checks) for marker, kind in KINDS.items() if marker in gap.flag]


# -- the live contracts ---------------------------------------------------------------------------------------


def test_the_live_contract_gets_a_gap_for_each_of_the_first_four_bugs_and_for_the_filter() -> None:
    assert _stored(DRAFTED / "private-notes.json") == ["empty", "replaced", "opened", "cancelled", "own"]


@pytest.mark.parametrize(
    ("name", "kinds"),
    [
        # Its checks change a saved note and add two; none reads the box, cancels an edit, or says which card has which note.
        ("notes.json", ["opened", "cancelled", "own"]),
        ("applied.json", ["empty"]),  # as before: "Mark applied" and "Undo applied" are a pair
        ("pin.json", []),  # "a 'Pin' button on each entry": nothing is typed into an entry
        ("star.json", []),
    ],
)
def test_the_other_live_contracts_get_only_what_their_goals_need(name: str, kinds: list[str]) -> None:
    assert _stored(DRAFTED / name) == kinds


def test_no_contract_of_a_benchmark_app_gets_any() -> None:
    paths = sorted(BENCH.glob("*/app/.contexer/contracts/*.json"))
    assert len(paths) >= 8
    assert {path.name: _stored(path) for path in paths if _stored(path)} == {}


# -- each shape -------------------------------------------------------------------------------------------------


def test_each_gap_is_closed_by_the_check_it_asks_for_and_by_no_other() -> None:
    every = ["replaced", "opened", "cancelled", "own"]
    assert _kinds(DRAFT) == every
    for name, check in ADDED.items():
        assert _kinds({**DRAFT, name: check}) == [kind for kind in every if kind != name], name
    assert _kinds({**DRAFT, **ADDED}) == []
    for gap in coverage_gaps(GOAL, _checks(DRAFT)):
        assert gap.ask.startswith("Add a check") and gap.check_id == ""


@pytest.mark.parametrize(
    ("name", "expect"),
    [
        ("replaced", [_shows("new one")]),  # an edit saved beside the old value
        ("replaced", [_gone("old one")]),  # an edit that erases the note
        ("replaced", [NO_ERRORS]),
        ("opened", [{"kind": "visible", "target": BOX}]),  # the live check: an empty box is visible too
        ("opened", [{"kind": "value", "target": BOX, "equals": ""}]),
        ("cancelled", [_gone("new one")]),  # a Cancel that deletes the note
        ("own", [_shows("first"), _shows("second")]),  # both on the first card
        ("own", [_shows("first", "Card 1")]),
        ("own", [_shows("first", "Card 1"), _shows("second", "Card 1")]),
    ],
)
def test_a_check_that_walks_the_steps_and_does_not_read_the_result_closes_nothing(name: str, expect: list[dict[str, Any]]) -> None:
    assert name in _kinds({**DRAFT, name: {**ADDED[name], "expect": expect}})


def test_an_edit_that_is_cancelled_replaces_nothing_and_one_that_types_nothing_cancels_nothing() -> None:
    assert "replaced" in _kinds({**DRAFT, "x": {**CANCELLED, "expect": REPLACED["expect"]}})
    assert "cancelled" in _kinds({**DRAFT, "x": {**CANCELLED, "steps": [*_add("old one"), _press("Edit note"), _press("Cancel")]}})


def test_a_seeded_value_can_be_the_one_that_is_edited() -> None:
    edit = {"steps": [_press("Edit note"), _type("new one"), _press("Save")], "expect": [{"kind": "text", "target": {"test_id": "note"}, "equals": "new one"}]}
    opened = {"steps": [_press("Edit note")], "expect": [{"kind": "value", "target": BOX, "contains": "Call back"}]}
    assert _kinds({**DRAFT, "edit": edit, "opened": opened}) == ["cancelled", "own"]


def test_a_field_opened_again_to_edit_is_not_the_check_reading_back_what_it_typed() -> None:
    assert check_flags(Check.model_validate(OPENED), goal=GOAL) == []
    never_opened = {**OPENED, "steps": OPENED["steps"][:-1]}
    assert check_flags(Check.model_validate(never_opened), goal=GOAL) == [READS_BACK]
    typed_after = {**OPENED, "steps": [*OPENED["steps"], _type("old one")]}
    assert check_flags(Check.model_validate(typed_after), goal=GOAL) == [READS_BACK]


# -- nothing is said where the goal does not need it --------------------------------------------------------------


@pytest.mark.parametrize(
    "goal",
    [
        "Let me keep a note on a card",
        "Edit the landing page so the heading says Welcome",
        "Please edit the footer text",
        "A saved note cannot be edited: there is no edit button",
        "Notes are shown without an Edit button",
        "An 'Edit this page on GitHub' link in the footer",
        "The credit limit is shown in the editor",
    ],
)
def test_a_goal_with_no_edit_and_no_each_gets_none(goal: str) -> None:
    saves = {**SAVES, "expect": [_shows("kept"), {"kind": "visible", "target": _card("Card 2")}]}
    assert _kinds({"saves": saves}, goal) == []


@pytest.mark.parametrize("goal", ["Users can add, edit and delete notes", "Let me edit a note", "A note can be changed with an edit icon"])
def test_a_goal_that_says_a_user_edits_is_asked_for_the_new_value(goal: str) -> None:
    assert "replaced" in _kinds({"saves": SAVES}, goal)


def test_an_edit_control_the_checks_name_is_enough_and_a_cancel_is_asked_for_only_where_one_is_named() -> None:
    offers = {**SAVES, "expect": [_shows("kept"), {"kind": "visible", "target": {"role": "button", "name": "Edit note"}}]}
    assert _kinds({"offers": offers}, "Let me keep a note on a card") == ["replaced", "opened"]
    heading = {**SAVES, "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Edit history"}}]}
    assert _kinds({"heading": heading}, "Let me keep a note on a card") == []


@pytest.mark.parametrize("goal", ["Each result card has a Save button", "Every card shows its title", "A note is saved every time"])
def test_each_is_about_values_only_when_something_is_typed_into_an_item(goal: str) -> None:
    pressed = {"steps": [_press("Save")], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Saved", "within": _card("Card 1")}}, _shows("x", "Card 2")]}
    form = {"steps": [{"action": "fill", "target": {"label": "Title"}, "value": "kept"}, _press("Save")], "expect": [_shows("kept", "Card 1"), _shows("x", "Card 2")]}
    assert _kinds({"pressed": pressed, "form": form}, goal) == []


def test_every_time_is_not_every_item_and_one_known_item_is_not_two() -> None:
    assert "own" not in _kinds({"saves": SAVES}, "A note is saved every time the button is pressed")
    alone = {"saves": {**SAVES, "expect": [_shows("kept")]}}
    assert "own" not in _kinds(alone, "Keep a note on each card")  # nothing names a second card
    seen = '- article "Card 1"\n- article "Card 2"'
    assert any(NOT_OWN_VALUE in gap.flag for gap in coverage_gaps("Keep a note on each card", _checks(alone), seen))


ONLY = {"action": "click", "target": {"role": "checkbox", "name": "With notes only"}}
FILTER_GOAL = "Let me keep a note on a card. A 'With notes only' toggle shows just the cards that have a note."


def test_a_filter_with_no_match_is_asked_for_without_an_opposite_pair() -> None:
    on = {"steps": [*_add("kept"), ONLY], "expect": [{"kind": "visible", "target": _card("Card 1")}, {"kind": "hidden", "target": _card("Card 2")}]}
    off = {"steps": [*_add("kept"), ONLY, ONLY], "expect": [{"kind": "visible", "target": _card("Card 2")}]}
    assert _kinds({"on": on, "off": off}, FILTER_GOAL) == ["empty"]
    none = {"steps": [ONLY], "expect": [{"kind": "count", "target": {"role": "article"}, "max": 0}]}
    assert _kinds({"on": on, "off": off, "none": none}, FILTER_GOAL) == []
    # A switch that filters nothing has no empty state.
    dark = {"action": "click", "target": {"role": "switch", "name": "Dark notes"}}
    themed = {"steps": [*_add("kept"), dark, dark], "expect": [_shows("kept")]}
    assert _kinds({"themed": themed}, "A dark notes switch") == []


# -- the round back to the drafter ---------------------------------------------------------------------------------


def test_the_gaps_go_back_in_one_round_and_the_checks_that_close_them_are_kept() -> None:
    first = _drafts(DRAFT)
    asked = [note.flag for note in notes(GOAL, first)]
    assert all(any(marker in flag for flag in asked) for marker in (NOT_REPLACED, NOT_OPENED_WITH, EDIT_NOT_CANCELLED, NOT_OWN_VALUE))
    kept = settle(GOAL, first, _drafts(ADDED))
    assert [name for name, _d, _c in kept] == [*DRAFT, *ADDED]
    hollow = {name: {**check, "expect": [NO_ERRORS]} for name, check in ADDED.items()}
    assert settle(GOAL, first, _drafts(hollow)) == first
