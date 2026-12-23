"""What an independent review found in the rules for edits (#326).

A check the drafter wrote as asked was thrown away, ordinary goals got a line they did not need, and a field
that still held what the check typed counted as opened by an edit.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from contexer.contract.filters import NOT_READ_ON
from contexer.contract.gaps import (
    EDIT_NOT_CANCELLED,
    NOT_CANCELLED,
    NOT_OPENED_WITH,
    NOT_REPLACED,
    coverage_gaps,
    open_gaps,
)
from contexer.contract.lint import READS_BACK, check_flags
from contexer.contract.sendback import settle
from contexer.verification.checks import Check

EDIT_GAPS = (NOT_REPLACED, NOT_OPENED_WITH, EDIT_NOT_CANCELLED)
FIELD = {"label": "Note"}
GOAL = "Users can add, edit and delete notes"


def _click(name: str, **within: Any) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **within}}


def _fill(value: str, target: dict[str, Any] = FIELD) -> dict[str, Any]:
    return {"action": "fill", "target": target, "value": value}


def _shows(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


def _gone(text: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"text": text}}


def _holds(value: str, target: dict[str, Any] = FIELD) -> dict[str, Any]:
    return {"kind": "value", "target": target, "equals": value}


def _drafts(raw: dict[str, dict[str, Any]]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", Check.model_validate(check)) for name, check in raw.items()]


def _edit_gaps(goal: str, *checks: dict[str, Any]) -> list[str]:
    found = coverage_gaps(goal, [(f"c{n}", Check.model_validate(check)) for n, check in enumerate(checks)])
    return [marker for gap in found for marker in EDIT_GAPS if marker in gap.flag]


SAVED = [_fill("old one"), _click("Save")]
SAVES = {"steps": SAVED, "expect": [_shows("old one")]}
REPLACED = {"steps": [*SAVED, _click("Edit"), _fill("new one"), _click("Save")], "expect": [_shows("new one"), _gone("old one")]}
OPENED = {"steps": [*SAVED, _click("Edit")], "expect": [_holds("old one")]}


# -- 1 and 2: a check that closes what was asked is kept -----------------------------------------------------------


def _kept(goal: str, drafts: dict[str, dict[str, Any]], answer: dict[str, dict[str, Any]]) -> list[str]:
    return [name for name, _d, _c in settle(goal, _drafts(drafts), _drafts(answer))]


def test_the_check_that_was_asked_for_is_kept_though_it_names_a_control_nothing_named_before() -> None:
    assert _edit_gaps(GOAL, SAVES) == [NOT_REPLACED]
    assert _kept(GOAL, {"saves": SAVES}, {"replaced": REPLACED}) == ["saves", "replaced"]


@pytest.mark.parametrize("order", [("replaced", "opened"), ("opened", "replaced")])
def test_a_check_for_the_gap_another_answer_reveals_is_kept_in_either_order(order: tuple[str, str]) -> None:
    both = {"replaced": REPLACED, "opened": OPENED}
    assert _kept(GOAL, {"saves": SAVES}, {name: both[name] for name in order}) == ["saves", "replaced", "opened"]


def test_a_valid_cancel_check_is_kept_though_it_reveals_the_other_edit_gaps() -> None:
    goal = "A note has a box with Save and 'Cancel'"
    cancels = {
        "steps": [*SAVED, _click("Edit"), _fill("typed only"), _click("Cancel")],
        "expect": [_gone("typed only"), _shows("old one")],
    }
    assert any(NOT_CANCELLED in gap.flag for gap in coverage_gaps(goal, [("saves", Check.model_validate(SAVES))]))
    assert _kept(goal, {"saves": SAVES}, {"cancels": cancels}) == ["saves", "cancels"]


def test_a_check_that_only_renames_a_gap_closes_nothing() -> None:
    # The gap is said of "an edit" before and of 'button "Edit"' after: the same gap in other words.
    names_it = {"steps": SAVED, "expect": [_shows("old one"), {"kind": "visible", "target": {"role": "button", "name": "Edit"}}]}
    assert _kept(GOAL, {"saves": SAVES}, {"names-it": names_it}) == ["saves"]
    goal = "A note has a box with Save and 'Cancel'"
    names_cancel = {"steps": SAVED, "expect": [_shows("old one"), {"kind": "visible", "target": {"role": "button", "name": "Cancel"}}]}
    assert _kept(goal, {"saves": SAVES}, {"names-cancel": names_cancel}) == ["saves"]


ITEM = {"role": "listitem", "name": "alpha"}
ONLY = {"role": "checkbox", "name": "Starred only"}
STAR_GOAL = "Let me star a task. A 'Starred only' toggle shows just the starred tasks."
ADDS = [_fill("alpha", {"label": "Task"}), _click("Add")]
IMPOSSIBLE = {"steps": [*ADDS, {"action": "click", "target": ONLY}, _click("Star", within=ITEM)], "expect": [{"kind": "visible", "target": ITEM}]}


def test_a_rewrite_is_not_held_to_a_gap_it_only_reveals() -> None:
    stars = {
        "steps": [*ADDS, _click("Star", within=ITEM), _click("Edit", within=ITEM), {"action": "click", "target": ONLY}],
        "expect": [{"kind": "visible", "target": ITEM}],
    }
    [(_name, _said, check)] = settle(STAR_GOAL, _drafts({"stars": IMPOSSIBLE}), _drafts({"stars": stars}))
    assert check == Check.model_validate(stars)


def test_a_rewrite_that_loses_what_the_old_check_covered_is_still_refused() -> None:
    # Only this check pressed the filter twice and read the page: the rewrite no longer turns it off.
    twice = [{"action": "click", "target": ONLY}] * 2
    old = {"steps": [*ADDS, *twice, {"action": "click", "target": ONLY}, _click("Star", within=ITEM), {"action": "click", "target": ONLY}], "expect": [{"kind": "visible", "target": ITEM}]}
    lost = {"steps": [*ADDS, _click("Star", within=ITEM), {"action": "click", "target": ONLY}], "expect": [{"kind": "visible", "target": ITEM}]}
    first = _drafts({"stars": old})
    assert settle(STAR_GOAL, first, _drafts({"stars": lost})) == first


def test_a_check_that_only_joins_the_list_in_a_gap_closes_nothing() -> None:
    # "[a] does not end with it on" and "[a], [b] do not end with it on" are one gap.
    on = {"action": "click", "target": ONLY}
    first = {"steps": [*ADDS, _click("Star", within=ITEM), on, on], "expect": [{"kind": "visible", "target": ITEM}]}
    more = {"steps": [_fill("beta", {"label": "Task"}), _click("Add"), _click("Star", within={**ITEM, "name": "beta"}), on, on], "expect": [_shows("beta")]}
    before = [gap.flag for gap in coverage_gaps(STAR_GOAL, [("first", Check.model_validate(first))])]
    assert any(NOT_READ_ON in flag for flag in before)
    assert _kept(STAR_GOAL, {"first": first}, {"more": more}) == ["first"]


def test_a_check_of_a_profile_edit_can_close_its_gap() -> None:
    goal = "Users can fill in a bio, and an 'Edit profile' button opens it again"
    bio = {"label": "Bio"}
    saves = {"steps": [_fill("I paint", bio), _click("Save")], "expect": [_shows("I paint")]}
    opened = {"steps": [*saves["steps"], _click("Edit profile")], "expect": [_holds("I paint", bio)]}
    assert NOT_OPENED_WITH in _edit_gaps(goal, saves)
    assert _kept(goal, {"saves": saves}, {"opened": opened}) == ["saves", "opened"]


def test_the_new_checks_are_no_more_than_the_gaps_asked_about_and_those_first_revealed() -> None:
    # Each closes the gap the one before it opened and opens another: 30 came back, and 30 were kept.
    grown: dict[str, dict[str, Any]] = {}
    for n in range(30):
        name = f"Tag{n} only"
        on = {"action": "click", "target": {"role": "checkbox", "name": name}}
        before = {"action": "click", "target": {"role": "checkbox", "name": f"Tag{n - 1} only"}}
        grown[f"c{n}"] = {"steps": [*SAVED, *([before, before] if n else [_click("Edit"), _fill("new one"), _click("Save")]), on], "expect": REPLACED["expect"]}
    asked = coverage_gaps(GOAL, [("saves", Check.model_validate(SAVES))])
    first = open_gaps(GOAL, [("saves", Check.model_validate(SAVES)), ("c0", Check.model_validate(grown["c0"]))])
    kept = _kept(GOAL, {"saves": SAVES}, grown)
    assert "c0" in kept and len(kept) - 1 <= len(asked) + sum(first.values()) < 10


# -- 3: silence where the goal does not need it --------------------------------------------------------------------


@pytest.mark.parametrize(
    "goal",
    [
        "Fix the edit form so that the save button is aligned right",
        "Show the last edit date under each post",
        "A page with video editing tips",
        "List our photo editing services",
        "Add an edit history page",
        "Remove the edit button from archived posts",
        "Hide the Edit button for guests",
        "The list is read-only; editing happens in the admin app",
        "Nobody can edit a closed ticket",
        "Show a tooltip that explains who can edit a shared board",
    ],
)
def test_ordinary_uses_of_edit_get_no_gap(goal: str) -> None:
    assert _edit_gaps(goal, SAVES) == []


@pytest.mark.parametrize("goal", ["Comments can be edited for 5 minutes", "Add, edit and delete recipes", "Each row has an Edit link", "Add a way to edit an event's date in the calendar", "Users can **edit** notes", "Each contact has a 'Edit contact' link", "When editing a note, the old text is there"])
def test_other_ways_to_say_a_user_edits_get_the_gap(goal: str) -> None:
    assert NOT_REPLACED in _edit_gaps(goal, SAVES)


# -- 4: a control that must not be there ---------------------------------------------------------------------------


def test_a_check_that_expects_edit_gone_names_no_edit() -> None:
    edit = {"role": "button", "name": "Edit"}
    for gone in ({"kind": "hidden", "target": edit}, {"kind": "count", "target": edit, "max": 0}):
        assert _edit_gaps("Guests cannot change a note", {**SAVES, "expect": [_shows("old one"), gone]}) == []
    offered = {**SAVES, "expect": [{"kind": "visible", "target": edit}]}
    assert NOT_REPLACED in _edit_gaps("Keep a note", offered)
    # Nothing is typed by any check: Edit is only a control on the way.
    assert _edit_gaps("Align the form", {"steps": [_click("Edit")], "expect": [_shows("Save")]}) == []


# -- 5: a field the check itself still holds -----------------------------------------------------------------------

SEARCH = {"label": "Search"}


@pytest.mark.parametrize(
    ("steps", "expect"),
    [
        ([_fill("milk", SEARCH), _click("Edit milk")], _holds("milk", SEARCH)),
        ([_fill("milk", SEARCH), {"action": "press", "value": "Enter"}, _click("Edit milk")], _holds("milk", SEARCH)),
        ([_fill("kept"), _click("Edit profile")], _holds("kept")),
        ([{"action": "select", "target": {"label": "Sort by"}, "value": "date"}, _click("Add item"), _click("Edit item")], _holds("date", {"label": "Sort by"})),
        ([_fill("kept"), _click("Edit note")], _holds("kept")),  # never saved
        ([_fill("kept"), _click("Cancel"), _click("Edit note")], _holds("kept")),
        ([_fill("kept"), _click("Clear"), _click("Edit note")], _holds("kept")),
        ([_fill("kept"), _click("Delete milk"), _click("Edit note")], _holds("kept")),
    ],
)
def test_a_field_no_saved_edit_filled_is_the_check_reading_itself_back(steps: list[dict[str, Any]], expect: dict[str, Any]) -> None:
    check = {"steps": steps, "expect": [expect]}
    assert check_flags(Check.model_validate(check), goal=GOAL) == [READS_BACK]
    assert NOT_OPENED_WITH in _edit_gaps(GOAL, SAVES, check)


@pytest.mark.parametrize(
    "steps",
    [
        [_fill("kept"), _click("Save"), _click("Edit note")],
        [_fill("kept"), _click("Add"), _click("Edit")],
        [_fill("kept"), {"action": "press", "value": "Enter"}, _click("Edit kept")],
        [_fill("kept"), _click("Save"), _click("Edit profile")],
        [_fill("kept"), _click("Create"), _click("Edit team")],
        [_fill("kept"), _click("Track"), _click("Edit")],
        [_fill("kept"), _click("Schedule"), _click("Edit page")],
        [_fill("kept"), _click("Share"), _click("Rename")],
        [_fill("kept"), _click("Save"), _click("Delete milk"), _click("Edit kept")],
    ],
)
def test_a_saved_field_opened_again_by_its_own_edit_is_read(steps: list[dict[str, Any]]) -> None:
    check = {"steps": steps, "expect": [_holds("kept")]}
    assert check_flags(Check.model_validate(check), goal=GOAL) == []
    assert NOT_OPENED_WITH not in _edit_gaps(GOAL, SAVES, check)


# -- 7: a long goal -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("unit", ["edit ", "'edit' ", "no edit ", "can edit, ", "not a private ", "\n", "can a, "])
def test_a_long_goal_is_read_in_a_moment(unit: str) -> None:
    goal = unit * (40_000 // len(unit))
    began = time.perf_counter()
    _edit_gaps(goal, SAVES)
    assert time.perf_counter() - began < 5
