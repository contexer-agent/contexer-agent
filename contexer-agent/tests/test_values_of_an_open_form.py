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
from contexer.contract.openform import HELD_IN_FIELDS, apart_from_the_form, beside_the_form, opens_to_edit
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


def _mug(*said: str, outline: tuple[str, ...] = (), names: tuple[str, ...] = ("Name", "Price")) -> str:
    """A page of another kind: products, one of them with the texts ``said``, and what ``outline`` adds to the page."""
    row = PageRow(heading="Products", name="Blue mug", texts=["Blue mug", *said], controls=['button "Delete Blue mug"'])
    return "\n".join(["- main", '  - heading "Products"', *outline, *fact_lines([row], [PageFields(heading="Add product", names=list(names))], MUG)])


MUG = 'Each product in "Products" has an "Edit" button that opens its values in a form with "Save" and "Cancel".'
OPEN_MUG = {"action": "click", "target": {"role": "button", "name": "Edit Blue mug"}}


@pytest.mark.parametrize(
    ("said", "typed"),
    [
        ("Price €8,000", "8000"),
        ("Price 8.000 €", "8000"),
        ("Price 1.234,56 €", "1234.56"),
        ("Price 49,90 €", "49.90"),
        ("Price 49,90 €", "49.9"),
        ("Price 1 200 €", "1200"),
        ("Price 120 EUR", "120"),
        ("Price CHF 120", "120"),
        ("Discount 15 %", "15"),
        ("Interest 4.125%", "4.125"),
    ],
)
def test_a_number_is_known_however_a_country_writes_it(said: str, typed: str) -> None:
    assert len(_flags(_with(shows(typed), steps=[GO, OPEN_MUG]), MUG, _mug(said))) == 1


@pytest.mark.parametrize(("said", "text"), [("Price 8.000 €", "8.000"), ("12 in stock | $12", "12"), ("Size 12", "12"), ("Made in 2019", "2019")])
def test_a_number_the_page_writes_just_so_is_not_flagged(said: str, text: str) -> None:
    """It is on the page as that text, or nobody can tell whether "8.000" is typed or read."""
    assert not _flags(_with(shows(text), steps=[GO, OPEN_MUG]), MUG, _mug(said))


def test_what_a_name_says_opens_nothing() -> None:
    """A row that is called "Change of address" is not edited by the button that deletes it, nor one whose name another one's holds."""
    rows = [PageRow(heading="Tasks", name=name, texts=[name, "Fee $80"]) for name in ("Change of address", "Invoice", "Update invoice")]
    deleted, done, edited = ({"action": "click", "target": {"role": "button", "name": name}} for name in ("Delete Change of address", "Complete Update invoice", "Edit Update invoice"))
    made = [_draft(check("x", "x", [step], [shows("80")]))[2] for step in (deleted, done, edited)]
    assert [[row.name for row in opens_to_edit(one, one.steps[0], rows)] for one in made] == [[], [], ["Update invoice"]]
    seen = "\n".join(["- main", *fact_lines(rows, [], "")])
    assert not _flags(check("x", "x", [deleted], [shows("80")]), "", seen) and _flags(check("x", "x", [edited], [shows("80")]), "", seen)


def test_the_flag_says_what_is_true_of_each_value() -> None:
    """An app that keeps the row in sight beside its form has "$150" on the page, and the text "150" is found in it."""
    [flag] = _flags(_with(shows("150")))
    assert "no app" not in flag and "only in" in flag


def test_a_text_with_its_label_is_the_lists_and_is_looked_for_there() -> None:
    """Whoever wrote "First payment 2027-01-15" was reading the list: a field holds the date alone."""
    draft = _draft(_with(shows("8000"), shows("First payment 2027-01-15")))
    assert [e.describe() for e in beside_the_form(GOAL, draft[2], SEEN)] == ['text "First payment 2027-01-15" is visible']
    opens, kept = apart_from_the_form(GOAL, [draft], SEEN)[0][:2]
    assert _flags({"id": "opens", "description": SAID, "check": opens[2].model_dump(exclude_none=True)}) and kept[0] == "opens-kept"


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
        ("a field holds what is typed, without a comma", _with(*FIELDS[:1], _holds("Loan amount", "8,000"), *FIELDS[2:])),
        ("a value is compared letter by letter", _with(_holds("Loan name", "car loan"), *FIELDS[1:])),
        ("nobody can tell which field a selector finds", _with(*FIELDS[:1], {"kind": "value", "target": {"css": "input[value='8000']"}, "equals": "8000"}, *FIELDS[2:])),
        ("nor one with no name", _with(*FIELDS[:1], {"kind": "value", "target": {"role": "spinbutton"}, "equals": "8000"}, *FIELDS[2:])),
        ("one field in two words is one field", _with(*FIELDS[:2], {"kind": "value", "target": {"role": "spinbutton", "name": "Loan amount"}, "equals": "4.5"}, *FIELDS[3:])),
        ("the steps are others", _with(*FIELDS, steps=[GO, OPEN, SAVE])),
        ("the buttons are not looked for any more", check("opens", SAID, [GO, OPEN], [*FIELDS, CLEAN])),
    ],
)
def test_an_answer_that_asks_for_less_is_not_taken(why: str, answer: dict[str, Any]) -> None:
    """The model is asked and not trusted: a check that lost a value would let an app pass that has one field."""
    assert _settled(answer) == _draft(AS_TEXT)[2], why


def _answered(draft: dict[str, Any], answer: dict[str, Any], goal: str = GOAL, seen: str = SEEN) -> bool:
    """Whether ``answer`` is taken in the place of ``draft``."""
    kept = {name: made for name, _said, made in settle(goal, [_draft(draft)], [_draft(answer)], seen)}
    assert kept["opens"] in (_draft(draft)[2], _draft(answer)[2])
    return kept["opens"] == _draft(answer)[2]


@pytest.mark.parametrize(
    ("held", "taken"),
    [
        (('  - spinbutton "Max price": "1000"',), False),
        (('  - textbox "Max price": 1,000',), False),
        (('  - textbox "Search products":', "    - /placeholder: Max price", "    - text: up to 1000"), False),
        (('  - combobox "Max price":', '    - option "500"', '    - option "1000" [selected]'), False),
        (('  - combobox "Max price":', '    - option "500" [selected]', '    - option "1000"'), True),
        (('  - spinbutton "Max price": "0"', '  - spinbutton "Weight": "1000"'), True),
        ((), True),
    ],
)
def test_a_field_that_held_the_value_before_the_form_was_open_proves_nothing(held: tuple[str, ...], taken: bool) -> None:
    """Found in review: such an answer passes on an app whose "Edit" does nothing. A field of that name that held something
    else is fine: an app may open its values in the form that adds one."""
    text, steps = _with(shows("1000"), steps=[GO, OPEN_MUG]), [GO, OPEN_MUG]
    assert _answered(text, _with(_holds("Max price", "1000"), steps=steps), MUG, _mug("Price $1,000", outline=held)) is taken
    if not taken:  # a label is found by a part of it too
        assert not _answered(text, _with(_holds("price", "1000"), steps=steps), MUG, _mug("Price $1,000", outline=held))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ([shows("8000"), shows("4.5"), shows("150"), shows("2027-01-15")], [*FIELDS[1:4], shows("2027-01-15")]),
        ([shows("Car loan"), shows("8000"), shows("4.5"), shows("150")], [shows("Car loan"), *FIELDS[1:4]]),
        ([shows("8,000"), shows("150")], [_holds("Loan amount", "8000"), FIELDS[3]]),
        ([shows("CAR LOAN"), shows("8000")], [_holds("Loan name", "Car loan"), FIELDS[1]]),
    ],
)
def test_an_answer_that_corrects_what_was_asked_is_taken_whatever_else_is_said_of_the_rest(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> None:
    """Found in review: exactly the numbers the flag names were corrected, and the answer was refused for a flag that was
    there before, or that the text left beside them now gets."""
    assert _answered(_with(*before), _with(*after))


def test_an_answer_that_brings_a_flag_of_its_own_is_not_taken() -> None:
    invented = {"kind": "attribute", "target": {"role": "main"}, "attribute": "data-invented", "equals": "yes"}
    assert not _answered(AS_TEXT, _with(*FIELDS, invented))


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
    for wrong in (shown.replace("102", "103"), shown.replace("$", "$1"), shown.replace("102", "1020"), shown.replace("$9", "$8.9")):
        assert _kept(check("replaces", "The new amount replaces the old one", twice, [shows(wrong), gone, CLEAN])) == set(), wrong


def test_a_new_check_may_say_that_the_row_is_still_there() -> None:
    """Seen live: the check of "Cancel" was dropped for it, though that is what catches an app that takes the loan away."""
    gone = {"kind": "hidden", "target": {"text": "q4 cancelled loan"}}
    typed = [GO, OPEN, fill("Loan name", "q4 cancelled loan"), CANCEL]
    assert _kept(check("cancel", "Cancel drops what was typed", typed, [gone, shows("Car loan"), shows(CAR[1]), CLEAN])) == {"cancel"}
    invented = {"kind": "attribute", "target": {"role": "main"}, "attribute": "data-invented", "equals": "yes"}
    for other_flag in (invented, shows("Loan"), shows("Save")):  # the last two are found in other names of the page
        assert _kept(check("cancel", "Cancel drops what was typed", typed, [gone, shows("Car loan"), other_flag, CLEAN])) == set(), other_flag


def _hidden(text: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"text": text}}


@pytest.mark.parametrize(
    ("expect", "taken"),
    [
        ([_hidden("9999"), shows("Car loan")], False),  # the page writes "$9,999": passes when "Cancel" saves
        ([_hidden("9999")], False),
        ([shows("Car loan")], False),
        ([_hidden("$9,999"), shows("Car loan")], True),
        ([_hidden("9,999"), shows(CAR[1])], True),
        ([_hidden("19,999"), shows("Car loan")], False),  # another number
    ],
)
def test_what_a_cancelled_number_leaves_is_looked_for_as_the_page_writes_it(expect: list[dict[str, Any]], taken: bool) -> None:
    """Found in review: the name of the row was no reason to refuse a check any more, and was all that closed the gap."""
    typed = [GO, OPEN, fill("Loan amount", "9999"), CANCEL]
    assert _kept(check("cancel", "Cancel drops what was typed", typed, [*expect, CLEAN])) == ({"cancel"} if taken else set())


def test_two_names_that_are_always_there_are_no_proof_that_two_rows_were_archived() -> None:
    goal = 'In "Saved loans", each loan has an "Archive" button that turns into "Unarchive".'
    archive, back = ([{"action": "click", "target": {"role": "button", "name": f"{verb} {name}"}} for name in (CAR[0], STUDENT[0])] for verb in ("Archive", "Unarchive"))
    seen = "\n".join(["- main", *(f'  - button "Archive {name}"' for name in (CAR[0], STUDENT[0])), *fact_lines(ROWS, [], goal)])
    there = [{"kind": "visible", "target": step["target"]} for step in (back[0], archive[0], back[1])]
    drafts = [_draft(check("one", "It is archived", [GO, archive[0]], [there[0]])), _draft(check("back", "It is back", [GO, archive[0], back[0]], [there[1]]))]
    names, controls = [shows(CAR[0]), shows(STUDENT[0])], [there[0], there[2]]
    kept = [{n for n, _d, _c in settle(goal, drafts, [_draft(check("both", "Both are archived", [GO, *archive], [*e, CLEAN]))], seen)} for e in (names, [*names, *controls])]
    assert kept == [{"one", "back"}, {"one", "back", "both"}]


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
