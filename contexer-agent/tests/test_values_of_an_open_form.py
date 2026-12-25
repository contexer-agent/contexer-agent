"""What a form's fields hold is no text of the page, and a draft that expects it as one is sent back (#404, #405).

Seen live: a goal said that "Edit" opens the values of a loan in a form. The draft pressed it and expected the texts
"Car loan", "8000", "4.5", "150" and "2027-01-15". The page writes "$8,000", and a field that holds 8000 is no text, so no
right app could pass. Code moved the other four to a check of the list. What was left asked for one text no form shows: the
coding agent said so and wrote a line into the app for it, and built a form with the amount in it and nothing else.

So such a check goes back to the model once, to read the fields. Code takes the answer only when each value is read from a
field of its own. What is not corrected is flagged, and a person decides.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.contract.lint import check_flags
from contexer.contract.openform import HELD_IN_FIELDS, apart_from_the_form, read_from_fields
from contexer.contract.sendback import ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.pagefacts import PageFields, PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import page_data
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, check, fill, shows

ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines], controls=[f'button "Delete {name}"']) for name, *lines in (CAR, STUDENT)]
FORM = PageFields(
    heading="Quick Add Loan",
    names=["Loan name (e.g. Student Loan)", "Loan amount", "Interest rate (%)", "Monthly payment (0 if deferred)", "(a date field without a name)"],
)
SEEN = "\n".join(["- main", '  - heading "Saved loans"', '  - button "Save profile and spending"', *fact_lines(ROWS, [FORM], GOAL)])
GO = {"action": "goto", "value": "index.html"}
CLEAN = {"kind": "no_errors"}
BUTTONS = [{"kind": "visible", "target": {"role": "button", "name": name}} for name in ("Save", "Cancel")]
VALUES = {"Loan name": "Car loan", "Loan amount": "8000", "Interest rate (%)": "4.5", "Monthly payment": "150", "First payment": "2027-01-15"}
SAID = "Opening one shows that loan's values with Save and Cancel."


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _holds(field: str, value: str, **more: Any) -> dict[str, Any]:
    return {"kind": "value", "target": {"label": field}, "equals": value, **more}


# As the model wrote it, and as it can hold.
AS_TEXT = check("opens", SAID, [GO, OPEN], [*BUTTONS, *(shows(value) for value in VALUES.values()), CLEAN])
AS_FIELDS = check("opens", SAID, [GO, OPEN], [*BUTTONS, *(_holds(*pair) for pair in VALUES.items()), CLEAN])


def _draft(made: dict[str, Any]) -> tuple[str, str, Check]:
    return made["id"], made["description"], Check.model_validate(made["check"])


def _flags(made: dict[str, Any], goal: str = GOAL, seen: str = SEEN) -> list[str]:
    return [flag for flag in check_flags(_draft(made)[2], made["description"], seen=seen, goal=goal) if HELD_IN_FIELDS in flag]


def _with(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return check("opens", SAID, steps or [GO, OPEN], [*BUTTONS, *expect, CLEAN])


def _settled(answer: dict[str, Any]) -> Check:
    [(_id, _said, kept)] = [draft for draft in settle(GOAL, [_draft(AS_TEXT)], [_draft(answer)], SEEN) if draft[0] == "opens"]
    return kept


# -- the rule ------------------------------------------------------------------------------------------


def test_the_values_of_the_open_form_are_flagged_once_and_by_name() -> None:
    [flag] = _flags(AS_TEXT)
    assert all(f'"{value}"' in flag for value in ("8000", "4.5", "150"))
    assert not _flags(AS_FIELDS)


@pytest.mark.parametrize("value", ["8000", "4.5", "150"])
def test_one_value_the_page_writes_otherwise_is_enough(value: str) -> None:
    assert len(_flags(_with(shows(value)))) == 1


@pytest.mark.parametrize("text", ["$8,000", "4.5%", "Balance $8,000 | Rate 4.5%", "Car loan", "2027-01-15", "Payment 150 a month", "20000", "81", "4"])
def test_a_text_as_the_page_writes_it_or_that_is_no_value_of_the_row_is_not(text: str) -> None:
    """"$8,000" is how the list says it, "20000" is the other loan's, and "81" is nobody's."""
    assert not _flags(_with(shows(text)))


def test_nothing_is_said_of_a_text_after_something_was_typed_or_the_form_was_closed() -> None:
    cancel = {"action": "click", "target": {"role": "button", "name": "Cancel"}}
    for more in ([fill("Loan amount", "9000"), SAVE], [cancel], [GO]):
        assert not _flags(_with(shows("8000"), steps=[GO, OPEN, *more]))
    assert not _flags(_with(shows("8000"), steps=[GO]))
    assert _flags(_with(shows("8000"), steps=[GO, OPEN, {"action": "wait", "value": "200"}]))


def test_details_that_are_shown_and_not_edited_are_no_form() -> None:
    goal = 'In "Saved loans", each loan has a "Details" button that shows its amount and its rate below the loan.'
    opened = {"action": "click", "target": {"role": "button", "name": "Details of Car loan"}}
    assert not _flags(check("details", "Details show the amount", [GO, opened], [shows("8000"), CLEAN]), goal=goal)


def test_the_texts_of_the_form_are_not_moved_to_a_check_of_the_list() -> None:
    """Seen live: four of the five were, and nothing asked any more that the form has more than the amount."""
    assert apart_from_the_form(GOAL, [_draft(AS_TEXT)], SEEN) == [[_draft(AS_TEXT)]]
    rows_own = _with(shows(CAR[0]), shows(CAR[1]))  # as the list writes it: the row beside its form, as before
    assert len(apart_from_the_form(GOAL, [_draft(rows_own)], SEEN)[0]) == 2


# -- once to the model, and code decides what comes back --------------------------------------------------


def test_the_model_is_asked_to_read_the_fields_and_its_answer_is_taken() -> None:
    asked = notes(GOAL, [_draft(AS_TEXT)], SEEN)
    [mine] = [note for note in asked if HELD_IN_FIELDS in note.flag]
    assert mine.check_id == "opens" and "`value`" in mine.ask
    said = ask_text(asked, [_draft(AS_TEXT)], page_data)
    assert said.count(mine.flag) == 1 and "cannot fail" not in said.split(mine.flag)[0]
    assert _settled(AS_FIELDS) == _draft(AS_FIELDS)[2]


def _without(expect: list[dict[str, Any]], at: int) -> list[dict[str, Any]]:
    return [e for n, e in enumerate(expect) if n != at]


FIELDS = [_holds(*pair) for pair in VALUES.items()]


@pytest.mark.parametrize(
    ("why", "answer"),
    [
        ("a value is not read any more", _with(*_without(FIELDS, 2))),
        ("the name is not read any more", _with(*_without(FIELDS, 0))),
        ("another value is read", _with(*FIELDS[:1], _holds("Loan amount", "8100"), *FIELDS[2:])),
        ("a part of the value is enough", _with(*FIELDS[:1], {"kind": "value", "target": {"label": "Loan amount"}, "contains": "8000"}, *FIELDS[2:])),
        ("one field cannot hold two values", _with(*FIELDS[:2], _holds("Loan amount", "4.5"), *FIELDS[3:])),
        ("the steps are others", _with(*FIELDS, steps=[GO, OPEN, SAVE])),
        ("the buttons are not looked for any more", check("opens", SAID, [GO, OPEN], [*FIELDS, CLEAN])),
    ],
)
def test_an_answer_that_asks_for_less_is_not_taken(why: str, answer: dict[str, Any]) -> None:
    """The model is asked and not trusted: a check that lost a value would let an app pass that has one field."""
    assert _settled(answer) == _draft(AS_TEXT)[2], why


def test_an_answer_about_something_else_may_read_a_field_twice() -> None:
    """Only the values of an open form each need a field of their own."""
    twice = [_holds("Loan amount", "8100"), {"kind": "value", "target": {"label": "Loan amount"}, "matches": "^81"}, _holds("Loan amount", "8100", timeout_ms=9000)]
    steps = [GO, OPEN, fill("Loan amount", "8100"), SAVE, GO, OPEN]
    old = _draft(check("again", "The amount is saved", steps, [*twice, shows("Car loan"), {"kind": "value", "target": {"label": "Search"}, "equals": "x"}, CLEAN]))
    assert read_from_fields([], old[2])


def test_a_number_that_is_still_a_text_keeps_its_flag() -> None:
    """Whether such an answer is taken or not: none of the values is lost, and a person is told."""
    half = _settled(_with(*FIELDS[:2], shows("4.5"), *FIELDS[3:]))
    assert [flag for flag in check_flags(half, SAID, seen=SEEN, goal=GOAL) if HELD_IN_FIELDS in flag]


def test_a_date_no_field_has_a_name_for_may_stay_a_text() -> None:
    """The date field of the page has no name, so a model may have nothing to call it. The list says that date the same way."""
    answer = _with(*FIELDS[:4], shows("2027-01-15"))
    assert _settled(answer) == _draft(answer)[2]


@pytest.mark.anyio
async def test_the_intent_agents_draft_is_corrected_in_its_one_round() -> None:
    first, corrected = submit(behaviours=["A loan can be corrected"], checks=[AS_TEXT]), submit(checks=[AS_FIELDS])
    model = AgentScript(intent=[first, corrected, corrected])
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)
    [opens] = [c.check for c in result.checks if c.id == "opens"]
    assert opens == _draft(AS_FIELDS)[2]
    ignored = await run_intent(GOAL, AgentScript(intent=[first] * 3), ui_snapshot=SEEN, assume=True)
    [left] = [c for c in ignored.checks if c.id == "opens"]
    assert left.check == _draft(AS_TEXT)[2]  # whole, and flagged where a person approves it
    assert [flag for flag in check_flags(left.check, left.description, seen=SEEN, goal=GOAL) if HELD_IN_FIELDS in flag]


# -- good answers that code refused --------------------------------------------------------------------------

CANCEL = {"action": "click", "target": {"role": "button", "name": "Cancel"}}
_EDITED = check("edited", "An edit is saved", [GO, OPEN, fill("Loan amount", "8100"), SAVE, GO], [shows("Balance $8,100 | Rate 4.5%"), CLEAN])


def _kept(*answers: dict[str, Any]) -> set[str]:
    return {name for name, _d, _c in settle(GOAL, [_draft(_EDITED)], [_draft(answer) for answer in answers], SEEN)} - {"edited"}


@pytest.mark.parametrize("shown", ["Balance $9,102 | Rate 4.5%", "Balance $9102 | Rate 4.5%"])
def test_a_number_the_page_writes_with_commas_is_the_one_that_was_typed(shown: str) -> None:
    """Seen in two of three drafts: "nothing checks that a saved edit replaces the old value" was asked for, the model wrote this
    check, and it was dropped, because "9102" is no part of "$9,102". The draft then kept the flag."""
    gone = {"kind": "hidden", "target": {"text": shown.replace("102", "100")}}
    twice = [GO, OPEN, fill("Loan amount", "9100"), SAVE, OPEN, fill("Loan amount", "9102"), SAVE]
    assert _kept(check("replaces", "The new amount replaces the old one", twice, [shows(shown), gone, CLEAN])) == {"replaces"}
    other = [shows(shown.replace("102", "103")), gone, CLEAN]
    assert _kept(check("replaces", "The new amount replaces the old one", twice, other)) == set()


def test_a_new_check_may_say_that_the_row_is_still_there() -> None:
    """Seen live: the check of "Cancel" was dropped for it, though that is what catches an app that takes the loan away."""
    gone = {"kind": "hidden", "target": {"text": "q4 cancelled loan"}}
    typed = [GO, OPEN, fill("Loan name", "q4 cancelled loan"), CANCEL]
    assert _kept(check("cancel", "Cancel drops what was typed", typed, [gone, shows("Car loan"), shows(CAR[1]), CLEAN])) == {"cancel"}
    other_flag = [gone, shows("Car loan"), {"kind": "attribute", "target": {"role": "main"}, "attribute": "data-invented", "equals": "yes"}, CLEAN]
    assert _kept(check("cancel", "Cancel drops what was typed", typed, other_flag)) == set()


# -- in a browser ------------------------------------------------------------------------------------------


def _page(fields: dict[str, str]) -> str:
    inputs = "".join(f"<label>{name} <input value='{value}'></label>" for name, value in fields.items())
    script = (
        "const car=document.querySelector('#loans .row');const b=document.createElement('button');b.textContent='Edit Car loan';car.append(b);"
        f"b.onclick=()=>{{const f=document.createElement('div');f.innerHTML=\"{inputs}<button>Save</button><button>Cancel</button>\";car.replaceWith(f)}}"
    )
    return loan_page.page(script=script)


@pytest.mark.anyio
async def test_a_right_form_passes_as_fields_and_never_as_texts_and_one_with_the_amount_only_fails(tmp_path: Path) -> None:
    right = loan_page.project(tmp_path / "right", _page(VALUES))
    only = loan_page.project(tmp_path / "only", _page({"Loan amount": "8000"}))
    checks = [("fields", _draft(AS_FIELDS)[2]), ("texts", _draft(AS_TEXT)[2])]
    runner = CheckRunner(expect_timeout=1.0, action_timeout=5.0)
    assert [r.passed for r in await runner.run((right / "index.html").as_uri(), checks)] == [True, False]
    assert [r.passed for r in await runner.run((only / "index.html").as_uri(), checks[:1])] == [False]
