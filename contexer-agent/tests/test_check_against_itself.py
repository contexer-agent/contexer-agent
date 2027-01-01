"""A drafted check that expects something to be there and not there (#609), and one that expects what every page meets (#610).

Both seen live in one draft for a right app: the button "Reopen" in an entry was to be visible and to be there at most 0 times, and
"the resolved entry is hidden" was written as at least 0 of its text.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract.itself import BOTH, EVERY_PAGE, itself_flags
from contexer.contract.lint import check_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.verification.checks import Check

GOAL = 'Each entry gets a button "Mark as resolved". Pressed, the entry says "Resolved" and the button is replaced by "Reopen".'
COLD = {"role": "listitem", "name": "q7k3v cold"}
REOPEN = {"role": "button", "name": "Reopen"}
MARK = {"role": "button", "name": "Mark as resolved"}
THERE = {"kind": "visible", "target": {**REOPEN, "within": COLD}}
GONE = {"kind": "count", "target": REOPEN, "max": 0, "within": COLD}
ANY = {"kind": "count", "target": {"text": "q7k3v cold"}, "min": 0}
NONE = {"kind": "count", "target": {"text": "q7k3v cold"}, "max": 0}


def _check(*expect: dict[str, Any], **more: Any) -> Check:
    return Check.model_validate({"steps": [{"action": "click", "target": {**MARK, "within": COLD}}], "expect": [*expect]} | more)


@pytest.mark.parametrize(
    "pair",
    [
        (THERE, GONE),
        (GONE, THERE),
        (THERE, {"kind": "hidden", "target": {**REOPEN, "within": COLD}}),
        ({"kind": "count", "target": REOPEN, "min": 1, "within": COLD}, GONE),
        ({"kind": "count", "target": REOPEN, "min": 3}, {"kind": "count", "target": REOPEN, "min": 1, "max": 2}),
        ({"kind": "visible", "target": {"text": "Saved"}}, {"kind": "hidden", "target": {"text": "Saved"}}),
        ({"kind": "checked", "target": {"label": "Done"}}, {"kind": "unchecked", "target": {"label": "Done"}}),
    ],
)
def test_two_lines_of_a_check_that_cannot_hold_together_are_flagged(pair: tuple[dict[str, Any], dict[str, Any]]) -> None:
    check = _check(*pair, {"kind": "no_errors"})
    [flag] = [flag for flag in check_flags(check, goal=GOAL) if BOTH in flag]
    assert all(f'"{e.describe()}"' in flag for e in check.expect[:2])


@pytest.mark.parametrize(
    "expect",
    [
        (THERE, {"kind": "count", "target": MARK, "max": 0, "within": COLD}),
        (THERE, {"kind": "count", "target": REOPEN, "max": 0, "within": {"role": "listitem", "name": "q7k3v flu"}}),
        (THERE, {"kind": "count", "target": REOPEN, "max": 1}),
        (THERE, {"kind": "count", "target": REOPEN, "max": 0, "within": {**COLD, "under": "Stopped"}}),
        ({"kind": "visible", "target": {"text": "Saved"}}, {"kind": "count", "target": {"text": "Saved"}, "max": 0}),  # a text is seen and counted otherwise
        ({"kind": "visible", "target": {**REOPEN, "name": "Reopen cold"}}, {"kind": "hidden", "target": REOPEN, "exactly": True}),
        ({"kind": "count", "target": REOPEN, "min": 1}, {"kind": "count", "target": REOPEN, "max": 3}),
        ({"kind": "count", "target": REOPEN, "min": 0, "max": 2},),
        *(({"kind": "hidden", "target": it}, {"kind": "count", "target": it, "min": 1}) for it in ({"css": ".menu"}, {"test_id": "menu"})),  # hidden, and in the page
    ],
)
def test_nothing_is_said_of_lines_that_can_hold_together(expect: tuple[dict[str, Any], ...]) -> None:
    assert itself_flags(_check(*expect)) == []


def test_a_count_that_every_page_meets_is_flagged() -> None:
    [flag] = [flag for flag in check_flags(_check(ANY, THERE), goal=GOAL) if EVERY_PAGE in flag]
    assert flag.startswith('"at least 0 × text "q7k3v cold""')
    assert [flag for flag in check_flags(_check(ANY), goal=GOAL) if EVERY_PAGE in flag]


def test_two_lines_against_each_other_are_for_the_person_and_no_model_chooses_one() -> None:
    """One that is asked can keep the wrong one: then a right app fails, and no flag is left."""
    drafts = [("marks", "Pressing it puts Reopen in its place", _check(THERE, GONE, {"kind": "no_errors"}))]
    assert not [note for note in notes(GOAL, drafts) if BOTH in note.flag]
    both = [("marks", "Pressing it puts Reopen in its place", _check(THERE, GONE, ANY))]
    for answer in (_check(THERE, NONE), _check(GONE, NONE), _check(GONE, {"kind": "visible", "target": {**MARK, "within": COLD}}, NONE)):
        assert settle(GOAL, both, [("marks", "", answer)]) == both
    better = _check(THERE, GONE, NONE)
    assert settle(GOAL, both, [("marks", "", better)])[0][2] == better and BOTH in " ".join(check_flags(better, goal=GOAL))


def test_a_count_that_every_page_meets_comes_back_with_how_many_at_most() -> None:
    drafts = [("hides", "A resolved entry is hidden", _check(ANY, THERE))]
    [note] = [note for note in notes(GOAL, drafts) if EVERY_PAGE in note.flag]
    assert '"max": 0' in ask_text([note], drafts, str)
    for more in ({"kind": "count", "target": ANY["target"], "max": 0}, {"kind": "hidden", "target": ANY["target"]}):
        right = _check(more, THERE)
        assert settle(GOAL, drafts, [("hides", "", right)])[0][2] == right
    for wrong in (_check(THERE), _check({"kind": "count", "target": {"text": "flu"}, "max": 0}, THERE), _check({**ANY, "min": 1}, THERE), _check({**ANY, "max": 99}, THERE), _check({**ANY, "max": 1}, THERE)):
        assert settle(GOAL, drafts, [("hides", "", wrong)]) == drafts


def test_an_answer_that_mends_another_fault_is_kept_and_the_flag_with_it() -> None:
    always = {"kind": "value", "target": {"label": "Note"}, "equals": "q7k3v note"}
    typed = [{"action": "fill", "target": {"label": "Note"}, "value": "q7k3v note"}]
    drafts = [("hides", "A resolved entry is hidden", _check(ANY, THERE, always, steps=typed))]
    assert len(notes(GOAL, drafts)) > 1
    answer = _check(ANY, THERE, steps=typed)
    assert settle(GOAL, drafts, [("hides", "", answer)])[0][2] == answer


def test_an_approved_check_with_such_a_count_is_still_read() -> None:
    assert _check(ANY).expect[0].min == 0
