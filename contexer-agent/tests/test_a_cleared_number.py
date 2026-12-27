"""A number that is cleared in a form is saved as 0, and no check tries that (#510).

Seen live, in a run that ended with "Succeeded": clearing "Interest rate (%)" and pressing "Save" changed 6% to 0%. The code was
`Number(rate || 0)`, as such a form is often written, and the app said "Loan updated successfully".

When the fields that no check changes were tried and kept (#446), code clears one number, saves, opens the page again and reads
it. A number nobody typed is a note for a person, and starts no repair: the goal says nothing of an empty field.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.contract.otherfields import FormField, Way, changed_itself, clearing, speaks_of_empty, to_clear, way_in
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController
from contexer.graph.other_fields import Tried, cleared_note, lost_line, try_other_fields
from contexer.verification.checks import Check
from tests.loop_helpers import fast_runner

GOAL = 'Let me correct a loan I saved: "Edit" opens it in a form, Save keeps the new amount, and it is still there after reloading the page. An empty, zero or negative amount is not saved, and says why.'
TODAY = dt.date(2026, 12, 27)
RATE = '<label>Interest rate (%%) <input type="number" class="rate"></label>'.replace("%%", "%")
NOTE = '<label>Note <input class="note"></label>'
# `KEEP(rate, was)` is what this app stores for the text in its rate field; `SAY(rate)` what it says after a save; `REFUSE(rate)` why it does not save.
PAGE = """<!doctype html><html lang="en"><title>Loans</title><main><h1>Loans</h1><p id="row"></p><button id="edit">Edit Car loan</button><div id="place"></div><p role="status"></p></main><script>
const START = { amount: '8000', rate: '%(rate)s', note: 'Blue' }, KEEP = %(keep)s, SAY = %(say)s, REFUSE = %(refuse)s;
const read = () => ({ ...START, ...JSON.parse(localStorage.getItem('loan') || '{}') }), place = document.getElementById('place'), status = document.querySelector('[role=status]');
const show = () => { document.getElementById('row').textContent = `Car loan Balance $${Number(read().amount).toLocaleString('en-US')} Rate ${read().rate}%%` };
document.getElementById('edit').onclick = () => {
  place.innerHTML = `<div class="edit"><label>Loan amount <input type="number" class="amount"></label>%(fields)s<button class="save">Save</button><button class="cancel">Cancel</button></div>`;
  const loan = read(), fields = Object.keys(START).map((name) => [name, place.querySelector('input.' + name)]).filter(([, el]) => el);
  for (const [name, el] of fields) el.value = loan[name];
  place.querySelector('.cancel').onclick = () => { place.innerHTML = '' };
  place.querySelector('.save').onclick = () => {
    const typed = Object.fromEntries(fields.map(([name, el]) => [name, el.value])), why = 'rate' in typed ? REFUSE(typed.rate) : '';
    if (why) { status.textContent = why; return }
    const kept = { ...loan, ...typed }; if ('rate' in typed) kept.rate = KEEP(typed.rate, loan.rate);
    localStorage.setItem('loan', JSON.stringify(kept)); place.innerHTML = ''; show(); status.textContent = SAY(typed.rate);
  };
};
show();
</script></html>"""
AS_ZERO, AS_TYPED = "(rate) => String(Number(rate || 0))", "(rate) => rate"


def app(keep: str = AS_ZERO, say: str = "() => 'Loan updated successfully'", refuse: str = "() => ''", rate: str = "6", fields: str = RATE + NOTE) -> str:
    return PAGE % {"keep": keep, "say": say, "refuse": refuse, "rate": rate, "fields": fields}


def press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def types(label: str, value: str) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


THERE, EDIT, SAVE = {"action": "goto", "value": "/"}, press("Edit Car loan"), press("Save")
SAVED = Check.model_validate({"steps": [THERE, EDIT, types("Loan amount", "9500"), SAVE], "expect": [{"kind": "visible", "target": {"text": "Balance $9,500"}}]})
CHECKS = [("saves", SAVED)]


def field(name: str, value: str, kind: str = "number", **more: Any) -> FormField:
    return FormField(name=name, kind=kind, value=value, **more)  # type: ignore[arg-type]


AMOUNT, SIX = field("Loan amount", "8000"), field("Interest rate (%)", "6")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# -- which field is cleared, and what is said of it ---------------------------------------------------------------------------


def way() -> Way:
    found = way_in(GOAL, CHECKS)
    assert found is not None
    return found


def picked(*fields: FormField, goal: str = GOAL, checks: Sequence[tuple[str, Check]] = CHECKS, kept: Sequence[str] | None = None) -> str:
    one = to_clear(way(), [AMOUNT, *fields], [f.name for f in fields] if kept is None else kept, checks, goal)
    return one.name if one is not None else ""


def test_one_number_that_had_a_value_is_cleared() -> None:
    assert picked(SIX, field("Monthly payment", "150")) == "Interest rate (%)"
    assert picked(field("Rate", "0"), field("Rate two", "0.00"), field("Rate three", "")) == "", "it was 0, or empty"
    assert picked(field("Note", "6", "text"), field("Paid on", "2027-01-15", "date"), field("Kind", "6", "select")) == ""
    assert picked(SIX, kept=[]) == "", "what is typed there is not kept, or that is not known"
    assert picked(field("Monthly payment (0 if deferred)", "150"), field("Rate (optional)", "6")) == "", "the name says what an empty one means"
    assert picked(field("Term (max 10)", "6")) == "Term (max 10)" and picked(field("Rate (required)", "6")) == "Rate (required)"


def test_nothing_is_cleared_that_a_check_or_the_goal_speaks_of() -> None:
    empties = Check.model_validate({"steps": [THERE, EDIT, types("Interest rate (%)", ""), SAVE], "expect": [{"kind": "visible", "target": {"text": "Rate 0%"}}]})
    assert picked(SIX, checks=[*CHECKS, ("empty", empties)]) == ""
    assert picked(SIX) and picked(SIX, goal=f"{GOAL} An empty rate counts as 0.") == "" == picked(SIX, goal=f"{GOAL} A cleared rate is saved as zero.")


def test_the_check_that_clears_it() -> None:
    made = clearing(way(), SIX)
    assert [step.action for step in made.steps] == ["goto", "click", "fill", "fill", "click", "wait", "goto", "click"]
    assert made.steps[3].value == "" and made.steps[3].target is not None and made.steps[3].target.label == "Interest rate (%)"


@pytest.mark.parametrize(
    ("amount", "rate", "after"),
    [("9500", "0", "0"), ("9500", "0.0", "0.0"), ("9500", "1", "1"), ("9500", "6", ""), ("9500", "", ""), ("9500", "7", ""), ("8000", "0", "")],
    ids=["zero", "zero with a point", "a number of its own", "kept", "empty", "what was typed before", "the save was not taken"],
)
def test_what_came_back(amount: str, rate: str, after: str) -> None:
    back = [field("Loan amount", amount), field("Interest rate (%)", rate)]
    found = changed_itself(way(), [AMOUNT, SIX], SIX, back, TODAY)
    assert (found.after if found is not None else "") == after
    assert changed_itself(way(), [AMOUNT, SIX], SIX, [back[0]], TODAY) is None, "it is not there any more"


@pytest.mark.parametrize(
    ("after", "speaks"),
    [
        ("Rate 0%\nLoan updated successfully", False),
        ("Rate 0%\nThe empty rate was saved as 0", True),
        ("Rate 0%\nInterest rate defaults to 0", True),
        ("Rate 6%\nThe rate is required", True),
        ("Rate 0%\nEmpty the list\nPayment 9,500 | Date not set", False),  # both were there before
    ],
)
def test_an_app_that_says_what_it_makes_of_an_empty_field(after: str, speaks: bool) -> None:
    before = ["Rate 6%\nEmpty the list\nPayment 8,000 | Date not set", "Rate (required)\nEmpty the list"]
    assert speaks_of_empty(before, ["", after]) is speaks


def test_the_note_is_for_a_person_and_masked() -> None:
    from contexer.contract.otherfields import Cleared

    note = cleared_note(Tried(cleared=Cleared("Interest rate (%)", "6", "0")))
    assert note is not None and note.for_person and note.backed and note.severity == "medium" and not lost_line([note])
    for word in ('"Interest rate (%)"', '"6"', '"0"'):
        assert word in note.explanation and word in note.evidence
    hidden = cleared_note(Tried(cleared=Cleared("Plan hunter2", "6", "0")), lambda text: text.replace("hunter2", "***"))
    assert hidden is not None and "hunter2" not in hidden.model_dump_json()
    assert cleared_note(Tried()) is None


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("rate", "came", "replays"),
    [(SIX, "0", 3), (field("Interest rate (%)", "0"), "0", 2), (field("Note", "Blue", "text"), "Blue 2", 2)],
    ids=["a rate of 6", "a rate of 0", "no number field"],
)
async def test_one_replay_more_at_most(rate: FormField, came: str, replays: int) -> None:
    made: list[Check] = []

    async def replay(check: Check, _way: Way) -> list[FormField]:
        made.append(check)
        amount = "8000" if len(made) == 1 else "9500"
        value = {1: rate.value, 2: "7" if rate.value == "6" else "1" if rate.value == "0" else came}.get(len(made), came)
        return [field("Loan amount", amount), rate.model_copy(update={"value": value})]

    found = await try_other_fields(GOAL, CHECKS, replay, today=TODAY)
    assert found.kept == [rate.name] and len(made) == replays
    assert (found.cleared is not None) is (replays == 3)


@pytest.mark.anyio
async def test_a_field_that_loses_its_value_is_not_cleared_too() -> None:
    made: list[Check] = []

    async def replay(check: Check, _way: Way) -> list[FormField]:
        made.append(check)
        typed = len(made) == 3  # without a save: it was in the field
        return [field("Loan amount", "8000" if len(made) == 1 else "9500"), field("Interest rate (%)", "7" if typed else "6")]

    found = await try_other_fields(GOAL, CHECKS, replay, today=TODAY)
    assert found.lost and found.cleared is None and not any(step.value == "" for check in made for step in check.steps)


# -- in a run -----------------------------------------------------------------------------------------------------------------


async def ran(folder: Path, html: str) -> tuple[RunOutcome, ScriptedAgent]:
    project = folder / "loans"
    project.mkdir()
    (project / "index.html").write_text("<!doctype html><title>Loans</title><p>Balance $8,000</p>", encoding="utf-8")
    store, agent = ContractStore(project), ScriptedAgent([{"index.html": html}, {"index.html": html}])
    criterion = {"id": "saves", "description": "Save keeps the new amount", "verification_method": "interactive_test", "check": SAVED.model_dump(mode="json", exclude_none=True)}
    store.save(Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [criterion]}))
    store.approve("loans", by="test")
    return await GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner()).run(store.load("loans")), agent


@pytest.mark.anyio
async def test_a_cleared_rate_that_is_saved_as_zero_is_one_note_and_no_repair(tmp_path: Path) -> None:
    outcome, agent = await ran(tmp_path, app())
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1, outcome.reason
    [note] = outcome.review
    assert '"Interest rate (%)"' in note.explanation and 'it had "6"' in note.explanation and 'saved as "0"' in note.explanation
    assert any('No check changes "Interest rate (%)"' in line for line in outcome.unused_fields), "a new rate is kept, and that is said as before"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "html",
    [
        pytest.param(app(refuse="(rate) => rate ? '' : 'Enter a rate.'"), id="it refuses the empty field"),
        pytest.param(app(keep="(rate, was) => rate || was"), id="it keeps 6"),
        pytest.param(app(keep=AS_TYPED), id="it leaves the field empty"),
        pytest.param(app(say="(rate) => rate ? 'Loan updated' : 'Loan updated. An empty rate is saved as 0%.'"), id="it says what it does"),
    ],
)
async def test_an_app_that_is_right_about_an_empty_field_gets_no_note(tmp_path: Path, html: str) -> None:
    outcome, agent = await ran(tmp_path, html)
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1 and not outcome.review, [note.explanation for note in outcome.review]
