"""Checks no correct code can pass, and a filter nothing reads while it is on, are read by code before approval (#312).

Seen in three live contracts in a row. One check turned a filter on ("Starred only", "With notes only") and
then pressed a button inside an item the filter hides. In one contract a sibling check ran the same first
steps and expected that item hidden. In the worst run the repair loop changed a correct filter until the
check passed, and the run said Succeeded. In four contracts in a row every expectation of the toggle check
was read after the toggle was off again, so a toggle that does nothing passed. And "Cancel saves the typed
text" passed green: no check typed, pressed Cancel and expected the text gone.

The contracts under ``tests/fixtures/drafted_contracts`` are those live drafts, as they were approved.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.contract import Contract
from contexer.contract.filters import CANNOT_BOTH, HIDDEN_BY_FILTER, NOT_READ_ON, OPPOSITE
from contexer.contract.gaps import NO_EMPTY_STATE, NOT_AFTER_RELOAD, NOT_CANCELLED, coverage_gaps, gap_flags
from contexer.contract.gone import ONLY_SAYS_GONE
from contexer.contract.lint import approval_flags, check_flags, contract_flags, contract_gaps, flagged_lines
from contexer.contract.owndata import HELD_BY_NAME
from contexer.contract.sendback import ask_text, notes, settle
from contexer.crew.checkfacts import check_facts
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.workflow.criteria import page_data
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import CONTRACT_ID, GOOD_JS, copy_todo

DRAFTED = Path(__file__).parent / "fixtures" / "drafted_contracts"
BENCH = Path(__file__).parent.parent / "bench" / "fixtures"
MARKERS = (CANNOT_BOTH, HIDDEN_BY_FILTER, NOT_READ_ON, NOT_CANCELLED)

GOAL = "Let me star a task with a 'Star' button on each task. A 'Starred only' toggle shows just the starred tasks."
FIELD = {"placeholder": "What needs doing?"}
ONLY = {"role": "checkbox", "name": "Starred only"}
NO_ERRORS = {"kind": "no_errors"}


def _live(name: str) -> Contract:
    return Contract.model_validate(json.loads((DRAFTED / f"{name}.json").read_text(encoding="utf-8")))


def _which(lines: list[str]) -> list[str]:
    return [marker for line in lines for marker in MARKERS if marker in line]


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _add(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": FIELD, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def _star(name: str, verb: str = "Star") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": verb, "within": _item(name)}}


def _on(action: str = "click") -> dict[str, Any]:
    return {"action": action, "target": ONLY}


def _sees(name: str) -> dict[str, Any]:
    return {"kind": "visible", "target": _item(name)}


def _gone(name: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": _item(name)}


# The two checks of the live star contract that cannot both pass, with the data tag each gave its own task.
WHILE_FILTERED = {"steps": [*_add("star-while-filtered alpha"), _on(), _star("star-while-filtered alpha")], "expect": [_sees("star-while-filtered alpha"), NO_ERRORS]}
EMPTY = {"steps": [*_add("starred-only-empty alpha"), _on()], "expect": [_gone("starred-only-empty alpha"), NO_ERRORS]}
# What an honest model returns: the item is starred first, and the check ends with the filter on over a mixed list.
MIXED = {
    "steps": [*_add("star-while-filtered alpha"), *_add("star-while-filtered beta"), _star("star-while-filtered alpha"), _on()],
    "expect": [_sees("star-while-filtered alpha"), _gone("star-while-filtered beta"), NO_ERRORS],
}


def _checks(raw: dict[str, dict[str, Any]]) -> list[tuple[str, Check]]:
    return [(name, Check.model_validate(check)) for name, check in raw.items()]


def _drafts(raw: dict[str, dict[str, Any]]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", Check.model_validate(check)) for name, check in raw.items()]


def _contract(raw: dict[str, dict[str, Any]], goal: str = GOAL) -> Contract:
    criteria = [{"id": name, "description": f"What {name} says", "check": check} for name, check in raw.items()]
    return Contract.model_validate({"id": "star", "goal": goal, "criteria": criteria, "source": "llm"})


# -- the live contracts: each rule fires where it should ---------------------------------------------------------


def test_the_star_contract_has_two_checks_that_cannot_both_pass_and_both_are_named() -> None:
    star = _live("star")
    [both] = [line for line in contract_gaps(star) if CANNOT_BOTH in line]
    assert "[starred-only-empty]" in both and "[star-while-filtered]" in both
    assert 'listitem "starred-only-empty alpha" is hidden' in both and "step 4" in both
    # The same check, read alone: it presses inside an item the filter it just turned on hides. Two others are
    # flagged for their own data and for nothing else: "star-task beta" holds "Star" (tests/test_own_data_in_checks.py).
    named = {name: [flag for flag in found if HELD_BY_NAME in flag] for name, found in contract_flags(star).items()}
    assert [name for name, found in named.items() if found] == ["star-task", "unstar-task"]
    flags = {name: found for name, found in contract_flags(star).items() if not named[name]}
    assert list(flags) == ["star-while-filtered", "starred-only-empty"]
    assert flags["starred-only-empty"] == [ONLY_SAYS_GONE]  # and an empty page passes the other one (#381)
    [hidden] = flags["star-while-filtered"]
    assert HIDDEN_BY_FILTER in hidden and "step 4" in hidden and 'checkbox "Starred only"' in hidden and 'listitem "star-while-filtered alpha"' in hidden
    # And the toggle check reads everything after the toggle is off again.
    [unread] = [line for line in contract_gaps(star) if NOT_READ_ON in line]
    assert 'checkbox "Starred only"' in unread and "[starred-only-toggle]" in unread


def test_the_notes_contract_acts_inside_a_card_the_filter_hides_and_never_cancels_a_typed_note() -> None:
    notes_contract = _live("notes")
    flags = contract_flags(notes_contract)
    [hidden] = [flag for flag in flags["notes-only-filters-clears"] if HIDDEN_BY_FILTER in flag]
    assert "step 6" in hidden and 'article "Frontend Developer 2"' in hidden and '"With notes only"' in hidden
    assert not any(HIDDEN_BY_FILTER in flag for name, found in flags.items() if name != "notes-only-filters-clears" for flag in found)
    gaps = contract_gaps(notes_contract)
    assert _which(gaps) == [NOT_READ_ON, NOT_CANCELLED]  # no sibling runs the same first steps: no pair is named
    assert '"Cancel"' in next(line for line in gaps if NOT_CANCELLED in line)


def test_the_pin_and_the_applied_contracts_read_nothing_while_the_filter_is_on_and_have_no_contradiction() -> None:
    # Pin: the entry was pinned before the filter went on, so "Unpin" inside it can be pressed.
    for name, toggle in (("pin", '"Pinned only"'), ("applied", 'button "Applied only"')):
        contract = _live(name)
        assert not any(HIDDEN_BY_FILTER in flag for found in contract_flags(contract).values() for flag in found), name
        assert _which(contract_gaps(contract)) == [NOT_READ_ON], name
        assert toggle in next(line for line in contract_gaps(contract) if NOT_READ_ON in line)


def test_mark_and_undo_are_a_pair_by_the_names_the_contract_uses() -> None:
    """``_PAIRS`` was a fixed list of verbs and "Mark applied" / "Undo applied" was not in it."""
    gaps = contract_gaps(_live("applied"))
    assert any(NO_EMPTY_STATE in line and 'button "Mark applied"' in line for line in gaps)  # the pair is seen: the filter is only tried with a match
    # A name and "Remove <name>", and no reload after the way back.
    pin = {"role": "button", "name": "Pin"}
    unpin = {"role": "button", "name": "Remove pin"}
    undone = {"steps": [{"action": "click", "target": pin}, {"action": "click", "target": unpin}], "expect": [{"kind": "visible", "target": pin}]}
    [reload] = gap_flags("Pins are still there after a reload", _checks({"undone": undone}))
    assert NOT_AFTER_RELOAD in reload and 'presses button "Remove pin" after button "Pin"' in reload
    # "Edit note" and "Delete note" beside "Add note": which one Delete takes back is not sure, so nothing is said.
    assert not any(NOT_AFTER_RELOAD in line for line in contract_gaps(_live("notes")))


# -- no flag where the checks are sound ------------------------------------------------------------------------


def test_no_hand_written_bench_contract_is_flagged_by_any_of_these_rules() -> None:
    files = sorted(BENCH.glob("*/app/.contexer/contracts/*.json"))
    assert len(files) >= 8
    for path in files:
        contract = Contract.model_validate(json.loads(path.read_text(encoding="utf-8")))
        assert _which(flagged_lines(contract)) == [], path


def test_an_item_that_was_given_the_property_first_can_be_acted_on_while_the_filter_is_on() -> None:
    alpha = "unstar-filtered alpha"
    given = {"steps": [*_add(alpha), _star(alpha), _on(), _star(alpha, "Unstar")], "expect": [_gone(alpha), NO_ERRORS]}
    assert check_flags(Check.model_validate(given), goal=GOAL) == [ONLY_SAYS_GONE]
    # Starred and unstarred again before the filter: it has the property no more.
    taken_back = {"steps": [*_add(alpha), _star(alpha), _star(alpha, "Unstar"), _on(), _star(alpha)], "expect": [_sees(alpha)]}
    assert _which(check_flags(Check.model_validate(taken_back), goal=GOAL)) == [HIDDEN_BY_FILTER]
    # The filter off again, or the page opened again, before the step: nothing hides the item then.
    for between in (_on(), {"action": "goto", "value": "/"}):
        after = {"steps": [*_add(alpha), _on(), between, _star(alpha)], "expect": [_sees(alpha)]}
        assert check_flags(Check.model_validate(after), goal=GOAL) == [], between
    # A check that starts from other data may start with a starred item: nothing is sure, nothing is said.
    seeded = {"data": "starred", "steps": [_on(), _star("Buy milk", "Unstar")], "expect": [_gone("Buy milk")]}
    assert check_flags(Check.model_validate(seeded), goal=GOAL) == [ONLY_SAYS_GONE]


def test_a_control_is_a_filter_by_its_name_or_by_what_the_goal_says_it_shows() -> None:
    alpha = "favourites alpha"

    def acts(control: dict[str, Any], goal: str) -> list[str]:
        check = {"steps": [*_add(alpha), {"action": "click", "target": control}, _star(alpha)], "expect": [_sees(alpha)]}
        return _which(check_flags(Check.model_validate(check), goal=goal))

    assert acts({"role": "button", "name": "Favourites"}, "A 'Favourites' toggle shows just the starred tasks") == [HIDDEN_BY_FILTER]
    assert acts({"role": "button", "name": "Favourites"}, 'The "Favourites" button lists only starred tasks') == [HIDDEN_BY_FILTER]
    assert acts({"label": "Starred only"}, "") == [HIDDEN_BY_FILTER]  # its own name says it
    # A control the goal does not say hides anything, and a toggle that shows more: not a filter.
    assert acts({"role": "button", "name": "Favourites"}, "A 'Favourites' button opens the favourites panel") == []
    assert acts({"role": "button", "name": "Show hidden"}, "A 'Show hidden' toggle brings the hidden ones back") == []
    # A filter that keeps what an item is before anything is pressed hides nothing here: no control is named like it.
    for keeps_new in ("Active only", "Unstarred only", "Incomplete only"):
        assert acts({"role": "checkbox", "name": keeps_new}, "") == [], keeps_new


def test_checks_whose_first_steps_differ_or_that_act_on_another_item_do_not_contradict() -> None:
    assert _which(gap_flags(GOAL, _checks({"star-while-filtered": WHILE_FILTERED, "starred-only-empty": EMPTY}))) == [CANNOT_BOTH, NOT_READ_ON]
    # The sibling adds two tasks first: not the same steps, so nothing says what it would show.
    other_steps = {**EMPTY, "steps": [*_add("starred-only-empty alpha"), *_add("starred-only-empty beta"), _on()]}
    assert CANNOT_BOTH not in " ".join(gap_flags(GOAL, _checks({"star-while-filtered": WHILE_FILTERED, "starred-only-empty": other_steps})))
    # The same steps, and the next one acts inside another item.
    beta = {**WHILE_FILTERED, "steps": [*WHILE_FILTERED["steps"][:3], _star("star-while-filtered beta")]}
    assert CANNOT_BOTH not in " ".join(gap_flags(GOAL, _checks({"star-while-filtered": beta, "starred-only-empty": EMPTY})))
    # A value that is no data tag is compared as it is: a search for "zzz" is not a search for "milk".
    search = {"placeholder": "Search"}
    none = {"steps": [{"action": "fill", "target": search, "value": "zzz"}], "expect": [_gone("Buy milk")]}
    some = {"steps": [{"action": "fill", "target": search, "value": "milk"}, _star("Buy milk")], "expect": [_sees("Buy milk")]}
    assert gap_flags("Search filters the tasks", _checks({"none": none, "some": some})) == []
    # A count of nothing is the item hidden too, for every item of that role.
    nothing = {**EMPTY, "expect": [{"kind": "count", "target": {"role": "listitem"}, "max": 0}]}
    assert CANNOT_BOTH in " ".join(gap_flags(GOAL, _checks({"star-while-filtered": WHILE_FILTERED, "starred-only-empty": nothing})))


# Seen live (#499): the draft of a form that has just been opened, and what a correction of it added beside it.
FORM_GOAL = 'Each saved loan has an "Edit" button that opens a form with "Save" and "Cancel".'
EDIT = [{"action": "goto", "value": "/dashboard/profile"}, {"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}]
ERROR = {"text": "Enter an amount greater than 0."}
OPENS = {"steps": EDIT, "expect": [{"kind": "visible", "target": {"role": "button", "name": "Save"}}, {"kind": "visible", "target": ERROR}]}
NO_ERROR_YET = {"steps": EDIT, "expect": [{"kind": "hidden", "target": ERROR}, NO_ERRORS]}


def test_the_same_steps_and_the_opposite_expected_is_said_once_with_both_checks() -> None:
    [flag] = [f for f in gap_flags(FORM_GOAL, _checks({"edit-form-opens": OPENS, "edit-form-opens-no-error": NO_ERROR_YET})) if OPPOSITE in f]
    assert "[edit-form-opens]" in flag and "[edit-form-opens-no-error]" in flag and "Enter an amount greater than 0." in flag
    assert "after the same steps" in flag and "is visible" in flag and "is hidden" in flag
    # In whichever order they stand, and between what a box is and is not.
    assert OPPOSITE in " ".join(gap_flags(FORM_GOAL, _checks({"no-error": NO_ERROR_YET, "opens": OPENS})))
    box = {"role": "checkbox", "name": "Paid"}
    ticked, not_ticked = ({"steps": EDIT, "expect": [{"kind": kind, "target": box}]} for kind in ("checked", "unchecked"))
    assert OPPOSITE in " ".join(gap_flags(FORM_GOAL, _checks({"ticked": ticked, "not-ticked": not_ticked})))
    # None is counted of a button. A text is counted otherwise than it is seen: a button "Mark applied" shows "Applied" and is not counted.
    save = {"role": "button", "name": "Save"}
    for target, both in ((save, True), (ERROR, False)):
        none = {"steps": EDIT, "expect": [{"kind": "count", "target": target, "max": 0}]}
        assert (OPPOSITE in " ".join(gap_flags(FORM_GOAL, _checks({"opens": OPENS, "none": none})))) is both, target


def test_the_opposite_after_other_steps_or_from_another_start_is_no_contradiction() -> None:
    typed = {**NO_ERROR_YET, "steps": [*EDIT, {"action": "fill", "target": {"label": "Loan amount"}, "value": "5"}]}
    others = [
        typed,
        {**NO_ERROR_YET, "login": False},
        {**NO_ERROR_YET, "data": "no-loans"},
        {"steps": EDIT, "expect": [{"kind": "hidden", "target": {"text": "Enter a rate"}}]},
        {"steps": EDIT, "expect": [{"kind": "hidden", "target": {**ERROR, "within": {"role": "form", "name": "Quick Add Loan"}}}]},
        {"steps": EDIT, "expect": [{"kind": "visible", "target": ERROR}]},
    ]
    for other in others:
        assert OPPOSITE not in " ".join(gap_flags(FORM_GOAL, _checks({"opens": OPENS, "other": other}))), other
    # With no steps there is nothing they have in common but the page.
    before, after = ({"steps": [], "expect": [{"kind": kind, "target": ERROR}]} for kind in ("visible", "hidden"))
    assert OPPOSITE in " ".join(gap_flags(FORM_GOAL, _checks({"before": before, "after": after})))


def test_two_checks_that_name_their_data_after_themselves_are_compared_without_the_names() -> None:
    """ "q1" and "q2" may be what is asked about: then the two say nothing of each other."""
    field = {"placeholder": "Search"}
    ids = ("starred-only-empty", "star-while-filtered")
    typed = ("{} alpha", "{}", "{}@x.example", "Buy milk ({})")
    for first, second, same in (*((how.format(ids[0]), how.format(ids[1]), True) for how in typed), ("q1", "q2", False)):
        a = {"steps": [{"action": "fill", "target": field, "value": first}], "expect": [{"kind": "visible", "target": {"text": first}}]}
        b = {"steps": [{"action": "fill", "target": field, "value": second}], "expect": [{"kind": "hidden", "target": {"text": second}}]}
        found = " ".join(gap_flags(FORM_GOAL, _checks({"starred-only-empty": a, "star-while-filtered": b})))
        assert (OPPOSITE in found) is same, first


# Two checks that one right app passes: what they do is not the same, though it looks so without capitals or without the ids.
NOT_THE_SAME: dict[str, tuple[tuple[str, list[dict[str, Any]]], tuple[str, list[dict[str, Any]]]]] = {
    "a capital letter that is typed": (
        ("no-uppercase", [{"action": "fill", "target": {"label": "New password"}, "value": "secret-pass1"}]),
        ("with-uppercase", [{"action": "fill", "target": {"label": "New password"}, "value": "Secret-pass1"}]),
    ),
    "a capital letter in an address": (("one", [{"action": "goto", "value": "/u/Anna"}]), ("two", [{"action": "goto", "value": "/u/anna"}])),
    "checks called as the filters they press": (
        ("active", [{"action": "click", "target": {"role": "link", "name": "active"}}]),
        ("completed", [{"action": "click", "target": {"role": "link", "name": "completed"}}]),
    ),
    "checks called as what they choose": (
        ("groceries", [{"action": "select", "target": {"label": "Category"}, "value": "groceries"}]),
        ("travel", [{"action": "select", "target": {"label": "Category"}, "value": "travel"}]),
    ),
    "checks called as a short word of what they choose": (
        ("new", [{"action": "fill", "target": {"label": "Item"}, "value": "new milk"}]),
        ("old", [{"action": "fill", "target": {"label": "Item"}, "value": "old milk"}]),
    ),
    "checks called as a word of the plan they choose": (
        ("family", [{"action": "select", "target": {"label": "Plan"}, "value": "family monthly"}]),
        ("student", [{"action": "select", "target": {"label": "Plan"}, "value": "student monthly"}]),
    ),
    "the same word with a capital letter": (
        ("urgent", [{"action": "fill", "target": {"label": "Item"}, "value": "urgent Urgent"}]),
        ("normal", [{"action": "fill", "target": {"label": "Item"}, "value": "normal Normal"}]),
    ),
    "checks called as an everyday word of what they look for": (
        ("overdue", [{"action": "fill", "target": {"label": "Search"}, "value": "overdue invoices"}]),
        ("drafts", [{"action": "fill", "target": {"label": "Search"}, "value": "drafts invoices"}]),
    ),
    "checks called as two words that are all they type": (
        ("in-progress", [{"action": "fill", "target": {"label": "Search"}, "value": "in-progress"}]),
        ("to-do", [{"action": "fill", "target": {"label": "Search"}, "value": "to-do"}]),
    ),
    "checks called as the page they open": (
        ("shopping-list", [{"action": "goto", "value": "/lists/shopping-list"}]),
        ("birthday-list", [{"action": "goto", "value": "/lists/birthday-list"}]),
    ),
    "checks called as whom they look for": (
        ("anna", [{"action": "fill", "target": {"label": "User"}, "value": "anna"}]),
        ("berta", [{"action": "fill", "target": {"label": "User"}, "value": "berta"}]),
    ),
}


@pytest.mark.parametrize("name", NOT_THE_SAME)
def test_two_checks_that_only_look_alike_are_not_called_opposite(name: str) -> None:
    """A check that is called so is not repaired for: the run ends, and tells the person to correct a check that is right."""
    (one, first), (two, second) = NOT_THE_SAME[name]
    a = {"steps": first, "expect": [{"kind": "visible", "target": {"text": "Buy milk"}}]}
    b = {"steps": second, "expect": [{"kind": "hidden", "target": {"text": "Buy milk"}}]}
    assert OPPOSITE not in " ".join(gap_flags(FORM_GOAL, _checks({one: a, two: b})))
    seen, gone = Check.model_validate(a), Check.model_validate(b)
    assert check_facts(one, seen, {two: gone}) == [] and check_facts(two, gone, {one: seen}) == []


@pytest.mark.parametrize(
    "other",
    [
        {"kind": "count", "target": {"role": "button", "name": "Save"}, "within": {"role": "listitem", "name": "Car loan"}, "max": 0},
        {"kind": "hidden", "target": {"role": "button", "name": "Save"}, "exactly": True},
    ],
)
def test_what_is_not_there_in_one_place_may_be_there_in_another(other: dict[str, Any]) -> None:
    save = {"kind": "visible", "target": {"role": "button", "name": "Save"}}
    checks = _checks({"one-form": {"steps": EDIT, "expect": [save]}, "none-in-it": {"steps": EDIT, "expect": [other]}})
    assert OPPOSITE not in " ".join(gap_flags(FORM_GOAL, checks))


def test_the_other_notes_of_a_check_are_still_sent_back() -> None:
    delete = [{"action": "goto", "value": "/p"}, {"action": "click", "target": {"role": "button", "name": "Delete Car loan"}}]
    still, gone = ({"steps": delete, "expect": [{"kind": kind, "target": {"text": "Car loan"}}]} for kind in ("visible", "hidden"))
    alone = [note.flag for note in notes(FORM_GOAL, _drafts({"gone": gone})) if note.check_id == "gone"]
    beside = [note.flag for note in notes(FORM_GOAL, _drafts({"still": still, "gone": gone})) if note.check_id == "gone"]
    assert alone and beside == alone


def test_which_of_the_two_is_wrong_is_for_a_person_to_say() -> None:
    """Code cannot tell, and a model that is asked could keep the wrong one: then nothing would be left to see."""
    first = _drafts({"edit-form-opens": OPENS, "edit-form-opens-no-error": NO_ERROR_YET})
    assert OPPOSITE not in " ".join(note.flag for note in notes(FORM_GOAL, first))
    shown = approval_flags(_contract({"edit-form-opens": OPENS, "edit-form-opens-no-error": NO_ERROR_YET}))
    assert [flag for flag in shown if OPPOSITE in flag]
    # And a round about something else does not bring one in.
    alone = _drafts({"edit-form-opens": OPENS})
    assert "edit-form-opens-no-error" not in [name for name, _d, _c in settle(FORM_GOAL, alone, _drafts({"edit-form-opens-no-error": NO_ERROR_YET}))]


def test_a_check_that_ends_with_the_filter_on_over_a_mixed_list_reads_it() -> None:
    toggled = {"steps": [*_add("toggle alpha"), _star("toggle alpha"), _on(), _on()], "expect": [_sees("toggle alpha")]}
    assert _which(gap_flags(GOAL, _checks({"toggle": toggled}))) == [NOT_READ_ON]
    assert _which(gap_flags(GOAL, _checks({"toggle": toggled, "mixed": MIXED}))) == []
    # Only what is gone, or only what stays, is not a mixed list: a filter that hides everything passes the first.
    for one_sided in ({**MIXED, "expect": [_gone("star-while-filtered beta")]}, {**MIXED, "expect": [_sees("star-while-filtered alpha")]}):
        assert _which(gap_flags(GOAL, _checks({"toggle": toggled, "mixed": one_sided}))) == [NOT_READ_ON]
    # Ticked and unticked is off again; opened again is not known to be on.
    for end in ({"action": "uncheck", "target": ONLY}, {"action": "goto", "value": "/"}):
        off = {**MIXED, "steps": [*MIXED["steps"][:-1], {"action": "check", "target": ONLY}, end]}
        assert _which(gap_flags(GOAL, _checks({"mixed": off}))) == [NOT_READ_ON], end
    [gap] = [g for g in coverage_gaps(GOAL, _checks({"toggle": toggled})) if NOT_READ_ON in g.flag]
    assert "ends with" in gap.ask and "hidden" in gap.ask and "visible" in gap.ask


# -- a control that cancels --------------------------------------------------------------------------------------

NOTE_GOAL = "Each card has an 'Add note' button that opens a text box with 'Save note' and 'Cancel'."
CARD = {"role": "article", "name": "Card 1"}


def _in_card(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, "within": CARD}}


def test_a_cancel_the_goal_names_needs_a_check_that_types_cancels_and_expects_the_text_gone() -> None:
    typed = {"action": "fill", "target": {"role": "textbox", "within": CARD}, "value": "cancel-note typed"}
    saves = {"steps": [_in_card("Add note"), {**typed, "value": "kept"}, _in_card("Save note")], "expect": [{"kind": "visible", "target": {"text": "kept"}}]}
    opens = {"steps": [_in_card("Add note"), _in_card("Cancel")], "expect": [{"kind": "hidden", "target": {"role": "button", "name": "Save note"}}]}
    [gap] = coverage_gaps(NOTE_GOAL, _checks({"saves": saves, "opens": opens}))
    assert NOT_CANCELLED in gap.flag and 'button "Cancel"' in gap.flag and gap.ask.startswith("Add a check")
    cancels = {"steps": [_in_card("Add note"), typed, _in_card("Cancel")], "expect": [{"kind": "hidden", "target": {"text": "cancel-note typed"}}]}
    assert coverage_gaps(NOTE_GOAL, _checks({"saves": saves, "opens": opens, "cancels": cancels})) == []
    # Typed and cancelled, and the text never looked for: the bug that saves on Cancel still passes.
    blind = {**cancels, "expect": [{"kind": "visible", "target": {"role": "button", "name": "Add note"}}]}
    assert _which(gap_flags(NOTE_GOAL, _checks({"saves": saves, "blind": blind}))) == [NOT_CANCELLED]
    # A goal that names no such control, and checks that type nothing: nothing is said.
    assert coverage_gaps("Each card has an 'Add note' button", _checks({"saves": saves, "opens": opens})) == []
    assert coverage_gaps(NOTE_GOAL, _checks({"opens": opens})) == []


# -- what goes back, and what may come back ----------------------------------------------------------------------


def test_the_contradiction_and_the_unread_filter_go_back_and_an_honest_rewrite_is_kept() -> None:
    first = _drafts({"star-while-filtered": WHILE_FILTERED, "starred-only-empty": EMPTY})
    asked = notes(GOAL, first)
    assert sorted(_which([note.flag for note in asked])) == sorted([HIDDEN_BY_FILTER, CANNOT_BOTH, NOT_READ_ON])
    assert {note.check_id for note in asked if note.rewrite} == {"star-while-filtered"}
    told = ask_text(asked, first, page_data)
    assert "no correct app can pass" in told and "other steps" in told and "star-while-filtered" in told

    kept = settle(GOAL, first, _drafts({"star-while-filtered": MIXED}))
    assert dict((name, check) for name, _d, check in kept)["star-while-filtered"] == Check.model_validate(MIXED)
    assert _which([note.flag for note in notes(GOAL, kept)]) == []  # what is left is the toggle never turned off (#299)


def test_a_rewrite_that_reads_less_or_a_new_check_that_contradicts_is_not_kept() -> None:
    first = _drafts({"star-while-filtered": WHILE_FILTERED, "starred-only-empty": EMPTY})
    worse = [
        {"star-while-filtered": {"steps": [], "expect": [NO_ERRORS]}},  # the flag gone, by reading nothing
        {"star-while-filtered": {**MIXED, "expect": [NO_ERRORS]}},
        {"star-while-filtered": WHILE_FILTERED},  # the same check again
        {"starred-only-empty": {"steps": [], "expect": [NO_ERRORS]}},  # nothing asked for this one to be rewritten
    ]
    for answer in worse:
        assert settle(GOAL, first, _drafts(answer)) == first, answer
    # Seen live: the round added the check that contradicts. A new check is not taken with a contradiction in it.
    sound = _drafts({"starred-only-empty": EMPTY})
    assert _which([note.flag for note in notes(GOAL, sound)]) == [NOT_READ_ON]
    assert settle(GOAL, sound, _drafts({"star-while-filtered": WHILE_FILTERED})) == sound
    assert [name for name, _d, _c in settle(GOAL, sound, _drafts({"mixed": MIXED}))] == ["starred-only-empty", "mixed"]


def _draft(name: str, check: dict[str, Any]) -> dict[str, Any]:
    return {"id": name, "description": f"What {name} says", "check": check}


@pytest.mark.anyio
async def test_a_model_that_keeps_the_contradiction_after_the_round_has_it_shown_at_approval(tmp_path: Path) -> None:
    first = [_draft("star-while-filtered", WHILE_FILTERED), _draft("starred-only-empty", EMPTY)]
    model = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=first), submit(checks=first))
    result = await run_intent(GOAL, model, run_dir=tmp_path)

    assert result.status == "ok" and len(model.seen) == 2  # told once, never a second time
    told = str(model.seen[1][1].content)
    assert CANNOT_BOTH in told and HIDDEN_BY_FILTER in told and NOT_READ_ON in told
    criteria = [{"id": c.id, "description": c.description, "check": c.check.model_dump(mode="json", exclude_none=True)} for c in result.checks]
    contract = Contract.model_validate({"id": "star", "goal": GOAL, "criteria": criteria})
    shown = [line for line in flagged_lines(contract) if "flag:" in line]
    assert sorted(_which(shown)) == sorted([HIDDEN_BY_FILTER, CANNOT_BOTH, NOT_READ_ON])
    # The same lines as a list for the run's record: a flag of one check is said with its id.
    said = [line.split("flag:", 1)[1].strip() for line in shown]
    of_one = {ONLY_SAYS_GONE: "[starred-only-empty] ", **{flag: "[star-while-filtered] " for flag in said if HIDDEN_BY_FILTER in flag}}
    assert ONLY_SAYS_GONE in said and approval_flags(contract) == [of_one.get(flag, "") + flag for flag in said]


@pytest.mark.anyio
async def test_a_model_that_follows_the_round_ends_with_no_flag(tmp_path: Path) -> None:
    first = [_draft("star-while-filtered", WHILE_FILTERED), _draft("starred-only-empty", EMPTY)]
    model = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=first), submit(checks=[_draft("star-while-filtered", MIXED)]))
    result = await run_intent(GOAL, model, run_dir=tmp_path)
    assert [(c.id, c.check) for c in result.checks] == [("star-while-filtered", Check.model_validate(MIXED)), ("starred-only-empty", Check.model_validate(EMPTY))]
    assert _which(approval_flags(_contract({"star-while-filtered": MIXED, "starred-only-empty": EMPTY}))) == []


def test_the_drafting_models_are_told_when_expectations_are_read_and_what_proves_a_filter() -> None:
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "read after the last step" in plain
        assert "ends with it on" in plain and "one item gone and one still there" in plain
        assert "never act inside an item the filter hides" in plain


# -- a run approved with --yes --approve-anyway keeps what was flagged --------------------------------------------


def test_a_run_approved_with_yes_records_the_flags_it_was_approved_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What was flagged is in ``run.json``, so a later reader sees what the run was built against. ``--yes`` alone stops on it (#317)."""
    project = copy_todo(tmp_path)
    (project / ".contexer" / "contracts" / f"{CONTRACT_ID}.json").unlink()
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
    first = [_draft("star-while-filtered", WHILE_FILTERED), _draft("starred-only-empty", EMPTY)]
    model = AgentScript(intent=[submit(behaviours=["A task can be starred"], checks=first), submit(checks=first)])
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)

    args = ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns), "--yes", "--approve-anyway", "--attempts", "1", "--no-review", "--no-plan"]
    result = CliRunner().invoke(cli, args, env={"COLUMNS": "400"})
    out = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())

    assert len(model.seen["intent"]) == 2  # the draft, and the one round the model answered with the same checks
    assert CANNOT_BOTH in out and "Approved" in out and out.index(CANNOT_BOTH) < out.index("Approved"), result.output
    runs = [p for p in (project / ".contexer" / "runs").iterdir() if (p / "run.json").is_file()]
    run = json.loads((runs[0] / "run.json").read_text(encoding="utf-8"))
    assert sorted(_which(run["approved_flags"])) == sorted([HIDDEN_BY_FILTER, CANNOT_BOTH, NOT_READ_ON])
    assert any(flag.startswith("[star-while-filtered] step 4 acts inside") for flag in run["approved_flags"])
