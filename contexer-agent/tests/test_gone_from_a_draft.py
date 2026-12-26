"""A drafted check expects "Save" to be gone, and the page has "Save profile and spending" all the time (#346).

``tests/test_gone_beside_a_longer_name.py`` is about the replay, which can only doubt such a check. Here the page is known
before anyone approves the check, so the person is told. The expectation stays: a page with "Archive" and "Archive all" looks
the same, and there the expectation is all that catches an app that archives nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.drafted import as_drafted
from contexer.contract.gone import HOLDS_ITS_NAME, held_all_the_time
from contexer.contract.lint import check_flags
from contexer.contract.sendback import notes, settle
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from tests.fakes import AgentScript, submit
from tests.loan_page import OPEN, shows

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


def test_the_person_is_told_and_what_can_be_expected_instead() -> None:
    check = _check(gone("Save"), gone("Cancel"))
    [(expectation, flag)] = held_all_the_time(check, SEEN, GOAL)
    assert expectation == check.expect[0]
    assert 'button "Save profile and spending"' in flag and HOLDS_ITS_NAME in flag and "one of the form's fields" in flag
    assert flag in check_flags(check, "Cancel closes the form", seen=SEEN, goal=GOAL)


@pytest.mark.parametrize(
    ("check", "goal", "seen"),
    [
        (_check(gone("Save")), GOAL, None),
        (_check(gone("Save")), GOAL, '- main:\n  - button "Unsave Milk"\n  - button "Save"\n  - heading "Save money"'),
        (_check(gone("Save")), GOAL + ' Take the button "Save profile and spending" away.', SEEN),
        (_check(gone("Save", within={"role": "dialog", "name": "Edit"})), GOAL, SEEN),
        # A "Delete Milk" that is still there is what this check is about.
        (_check(gone("Delete"), steps=[{"action": "click", "target": {"role": "button", "name": "Delete Milk"}}, CANCEL]), "A task can be deleted.", '- button "Delete Milk"'),
        # "No Delete button is left" means those of the rows too.
        (_check({"kind": "count", "target": {"role": "button", "name": "Delete"}, "max": 0}), "The list can be cleared.", '- button "Delete Milk"'),
    ],
)
def test_nothing_is_said_when_it_can_hold(check: Check, goal: str, seen: str | None) -> None:
    assert held_all_the_time(check, seen, goal) == []


def test_no_code_takes_the_expectation_out_and_no_answer_of_a_model() -> None:
    """A model that puts "Zzz is gone" or "Cancel is gone" in its place lets an app pass that a person would have failed."""
    drafts = [("cancel", "Cancel closes the form", _check(gone("Save"), gone("Cancel")))]
    assert not [note for note in notes(GOAL, drafts, SEEN) if HOLDS_ITS_NAME in note.flag]
    for answer in (_check(gone("Cancel")), _check(gone("Zzz"), gone("Cancel")), _check(), _check(gone("Save profile and spending"))):
        assert settle(GOAL, drafts, [("cancel", "Cancel closes the form", answer)], SEEN) == drafts


@pytest.mark.anyio
async def test_both_drafters_keep_it() -> None:
    criterion = {"id": "cancel", "description": "Cancel closes the form"}
    check = _check(gone("Save"), gone("Cancel")).model_dump(exclude_none=True)
    contract = Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [{**criterion, "verification_method": "interactive_test", "check": check}]})
    [made] = as_drafted(contract, SEEN).criteria
    assert made.check is not None and [e.kind for e in made.check.expect] == ["hidden", "hidden", "visible"]
    model = AgentScript(intent=[submit(behaviours=["Cancel closes the form"], checks=[{**criterion, "check": check}])] * 3)
    [intents] = [c for c in (await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)).checks if c.id == "cancel"]
    assert [e.kind for e in intents.check.expect] == ["hidden", "hidden", "visible"]


def test_a_list_that_is_gone_after_a_click_is_expected_to_be_gone() -> None:
    """A page with "Archive all" beside "Archive": all that catches an app that archives nothing is the expectation that is flagged."""
    ask = {"action": "click", "target": {"role": "button", "name": "Archive"}}
    yes = {"action": "click", "target": {"role": "button", "name": "Yes"}}
    check = _check(gone("Archive"), gone("Yes"), steps=[ask, yes])
    goal = 'A report can be archived. "Archive" asks first, with "Yes" and "No".'
    drafts = [("once", "An archived report cannot be archived again", check)]
    seen = '- main:\n  - button "Archive all"'
    assert len(held_all_the_time(check, seen, goal)) == 1
    assert settle(goal, drafts, [("once", "x", _check(gone("Yes"), steps=[ask, yes]))], seen) == drafts
