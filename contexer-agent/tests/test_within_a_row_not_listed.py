"""A field of a row that is no list item is not held to one: a ``within`` that names a listitem the page does not have is taken off (#501).

Seen live on BurryAI: the loans of a profile page are plain blocks with no ``listitem`` in them. 14 of 15 drafted checks pressed
"Edit Car loan" and then filled ``spinbutton "Loan amount" in listitem "Car loan"``. The replay refuses that, rightly, but only
after the coding agent has been paid to repair an app that was right. Code takes the ``within`` off before a person reads the draft.
"""

from __future__ import annotations

from typing import Any

from contexer.contract.drafted import mended
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, check, shows

LOAN = {"role": "listitem", "name": "Car loan"}
FIELD = {"role": "spinbutton", "name": "Loan amount"}
ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines], controls=[f'button "Delete {name}"']) for name, *lines in (CAR, STUDENT)]
OUTLINE = ["- main", '  - heading "Saved loans"', '  - button "Save profile and spending"']
SEEN = "\n".join([*OUTLINE, *fact_lines(ROWS, [], GOAL)])
LISTED = "\n".join([OUTLINE[0], "  - list", '    - listitem "Car loan"', *OUTLINE[1:], *fact_lines(ROWS, [], GOAL)])
GO = {"action": "goto", "value": "index.html"}
TYPE = {"action": "fill", "target": {**FIELD, "within": LOAN}, "value": "5000"}
DRAFT = check("edit-car-loan", "Edit of the car loan saves the amount", [GO, OPEN, TYPE, SAVE], [shows("Balance $5,000 | Rate 4.5%")])


def mend(steps: list[dict[str, Any]], expect: list[dict[str, Any]] | None = None, seen: str | None = SEEN) -> Check:
    """The one check of a draft made of ``steps`` and ``expect``, as code mends it."""
    draft = check("edit-car-loan", "Edit of the car loan saves the amount", steps, expect or DRAFT["check"]["expect"])
    [[(_id, _description, made)]] = mended(GOAL, [(draft["id"], draft["description"], Check.model_validate(draft["check"]))], seen)
    return made


def test_a_field_of_a_row_that_is_no_list_item_is_not_held_to_one() -> None:
    """After "Edit Car loan" the field is found by its name, with no list item the page does not have. Where the page has such an
    item, or was cut, or the field comes before the form opens, or the control is one the row already has, nothing changes."""
    made = mend([GO, OPEN, TYPE, SAVE])
    assert made.steps[1].target is not None and made.steps[1].target.name == "Edit Car loan"
    assert made.steps[2].target is not None and made.steps[2].target.within is None
    assert made.steps[2].target.name == "Loan amount" and made.steps[2].value == "5000"
    assert made.expect == Check.model_validate(DRAFT["check"]).expect

    def within_kept(checked: Check, at: int) -> bool:
        target = checked.steps[at].target
        return target is not None and target.within is not None

    assert within_kept(mend([GO, OPEN, TYPE, SAVE], seen=LISTED), 2), "the page has the listitem"
    assert within_kept(mend([GO, OPEN, TYPE, SAVE], seen=SEEN + "\n- ... (1 line left out)"), 2), "the page was cut"
    assert within_kept(mend([GO, OPEN, TYPE, SAVE], seen=None), 2), "no page was read"
    assert within_kept(mend([GO, TYPE, OPEN, SAVE]), 1), "the field comes before the form is open"
    delete = {"action": "click", "target": {"role": "button", "name": "Delete Car loan", "within": LOAN}}
    assert within_kept(mend([GO, OPEN, delete, SAVE]), 2), "a control the row already has"
    named = {"kind": "visible", "target": {"role": "heading", "name": "Saved loans", "within": LOAN}}
    kept = mend([GO, OPEN, TYPE, SAVE], expect=[named])
    assert kept.expect[0].target is not None and kept.expect[0].target.within is not None, "an expectation is left as it is"
    assert kept.steps[2].target is not None and kept.steps[2].target.within is None
