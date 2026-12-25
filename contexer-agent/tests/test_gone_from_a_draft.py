"""A drafted check expects "Save" to be gone, and the page has "Save profile and spending" all the time (#346).

``tests/test_gone_beside_a_longer_name.py`` is about the replay, which can only doubt such a check. Here the page is known
before anyone approves the check, so it is mended or flagged.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.drafted import as_drafted
from contexer.contract.gone import HOLDS_ITS_NAME, held_all_the_time, without_what_stays
from contexer.contract.lint import check_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.workflow.criteria import page_data
from tests.fakes import AgentScript, submit
from tests.loan_page import OPEN, SAVE, shows

GOAL = 'Each saved loan has an "Edit" button that opens a form with "Save" and "Cancel". Cancel closes the form and changes nothing.'
SEEN = '- main:\n  - heading "Saved loans"\n  - button "Add loan"\n  - button "Save profile and spending"'
CANCEL = {"action": "click", "target": {"role": "button", "name": "Cancel"}}
BOTH = [shows("Balance $8,000")]


def gone(name: str, **more: Any) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"role": "button", "name": name}, **more}


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": steps or [OPEN, CANCEL], "expect": [*expect, *BOTH]})


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_what_cannot_be_gone_is_taken_out_where_the_check_says_the_rest() -> None:
    mended = without_what_stays(GOAL, _check(gone("Save"), gone("Cancel")), SEEN)
    assert [e.describe() for e in mended.expect] == ['button "Cancel" is hidden or absent', 'text "Balance $8,000" is visible']
    count = {"kind": "count", "target": {"role": "button", "name": "Save"}, "max": 0}
    assert len(without_what_stays(GOAL, _check(count, gone("Cancel")), SEEN).expect) == 2


@pytest.mark.parametrize(
    ("check", "goal", "seen"),
    [
        (_check(gone("Save")), GOAL, SEEN),  # nothing else says that the form is closed
        (_check(gone("Save"), gone("Add loan")), GOAL, SEEN),  # and neither does a button of the page
        (_check(gone("Save"), gone("Cancel")), GOAL, None),
        (_check(gone("Save"), gone("Cancel")), GOAL, '- main:\n  - button "Unsave Milk"\n  - button "Save"\n  - heading "Save money"'),
        (_check(gone("Save"), gone("Cancel")), GOAL + ' Take the button "Save profile and spending" away.', SEEN),
        (_check(gone("Save", within={"role": "dialog", "name": "Edit"}), gone("Cancel")), GOAL, SEEN),
        # A "Delete Milk" that is still there is what this check is about.
        (
            _check(gone("Delete"), gone("Cancel"), steps=[{"action": "click", "target": {"role": "button", "name": "Delete Milk"}}, CANCEL]),
            "A task can be deleted.",
            '- button "Delete Milk"',
        ),
    ],
)
def test_a_check_is_left_as_it_is(check: Check, goal: str, seen: str | None) -> None:
    assert without_what_stays(goal, check, seen) == check


def test_with_nothing_else_it_is_flagged_and_goes_back_once() -> None:
    check = _check(gone("Save"))
    [(_expectation, flag)] = held_all_the_time(check, SEEN, GOAL)
    assert 'button "Save profile and spending"' in flag and HOLDS_ITS_NAME in flag
    assert flag in check_flags(check, "Cancel closes the form", seen=SEEN, goal=GOAL) and not held_all_the_time(check, None, GOAL)
    drafts = [("cancel", "Cancel closes the form", check)]
    asked = [note for note in notes(GOAL, drafts, SEEN) if HOLDS_ITS_NAME in note.flag]
    assert len(asked) == 1 and page_data(flag) in ask_text(asked, drafts, page_data)
    better, less, other = _check(gone("Cancel")), _check(), _check(gone("Save profile and spending"))
    steps = _check(gone("Cancel"), steps=[OPEN, SAVE])
    for answer, taken in ((better, True), (less, False), (other, False), (steps, False)):
        [(_id, _said, got)] = settle(GOAL, drafts, [("cancel", "Cancel closes the form", answer)], SEEN)
        assert (got == answer) is taken, answer.describe_lines()


def test_a_contract_that_was_just_drafted_is_mended() -> None:
    criterion = {"id": "cancel", "description": "Cancel closes the form", "verification_method": "interactive_test"}
    contract = Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [{**criterion, "check": _check(gone("Save"), gone("Cancel")).model_dump()}]})
    [made] = as_drafted(contract, SEEN).criteria
    assert made.id == "cancel" and made.check is not None and [e.kind for e in made.check.expect] == ["hidden", "visible"]


@pytest.mark.anyio
async def test_the_intent_agents_checks_are_mended_too() -> None:
    check = {"id": "cancel", "description": "Cancel closes the form", "check": _check(gone("Save"), gone("Cancel")).model_dump(exclude_none=True)}
    model = AgentScript(intent=[submit(behaviours=["Cancel closes the form"], checks=[check])] * 3)
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)
    [made] = [c for c in result.checks if c.id == "cancel"]
    assert [e.kind for e in made.check.expect] == ["hidden", "visible"]
