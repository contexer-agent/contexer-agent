"""A number that is cleared in a form is saved as 0, and no check tries that (#510).

Seen live, in a run that ended with "Succeeded": clearing "Interest rate (%)" and pressing "Save" changed 6% to 0%. The code was
`Number(rate || 0)`, as such a form is often written, and the app said "Loan updated successfully".

When the fields that no check changes were tried and kept (#446), code clears one number, saves, opens the page again and reads
it. A number nobody typed is a note for a person, and starts no repair: the goal says nothing of an empty field. An app may say
what an empty field means, in any language: then there is no note. And an app may drop an item with an empty quantity, so nothing
is cleared without the `[app] reset` that puts the data back.
"""

from __future__ import annotations

import datetime as dt
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore, otherfields
from contexer.contract.otherfields import FormField, Way, attempt, changed_itself, clearing, says_more, to_clear, way_in
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController, nodes, other_fields
from contexer.graph.other_fields import Tried, cleared_note, lost_line, replays, try_other_fields
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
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


KEY = "tr0ub4dor-and3horse"
AMOUNT, SIX = field("Loan amount", "8000"), field("Interest rate (%)", "6")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# -- which field is cleared, and what is said of it ---------------------------------------------------------------------------


def way() -> Way:
    found = way_in(GOAL, CHECKS)
    assert found is not None
    return found


def picked(*fields: FormField, checks: Sequence[tuple[str, Check]] = CHECKS, kept: Sequence[str] | None = None) -> str:
    one = to_clear(way(), [AMOUNT, *fields], [f.name for f in fields] if kept is None else kept, checks)
    return one.name if one is not None else ""


def test_one_number_that_had_a_value_is_cleared() -> None:
    assert picked(SIX, field("Monthly payment", "150")) == "Interest rate (%)"
    assert picked(field("Rate", "0"), field("Rate two", "0.00"), field("Rate three", "")) == "", "it was 0, or empty"
    assert picked(field("Note", "6", "text"), field("Paid on", "2027-01-15", "date"), field("Kind", "6", "select")) == ""
    assert picked(SIX, kept=[]) == "", "what is typed there is not kept, or that is not known"
    assert picked(field("Monthly payment (0 if deferred)", "150"), field("Rate (optional)", "6")) == "", "the name says what an empty one means"
    assert picked(field("Term (max 10)", "6")) == "Term (max 10)" and picked(field("Rate (required)", "6")) == "Rate (required)"


def test_nothing_is_cleared_that_a_check_empties() -> None:
    empties = Check.model_validate({"steps": [THERE, EDIT, types("Interest rate (%)", ""), SAVE], "expect": [{"kind": "visible", "target": {"text": "Rate 0%"}}]})
    assert picked(SIX) and picked(SIX, checks=[*CHECKS, ("empty", empties)]) == ""


def test_the_save_with_an_empty_field_is_else_the_save_before_it() -> None:
    others = [SIX, field("Note", "Blue", "text")]
    before, made = attempt(way(), others, TODAY), clearing(way(), others, SIX, TODAY)
    assert [step.action for step in made.steps] == ["goto", "click", "fill", "fill", "fill", "click", "wait", "goto", "click"]
    assert [(one.value, two.value) for one, two in zip(before.steps, made.steps, strict=True) if one != two] == [("7", "")]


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
    ("goal", "numbers", "told"),
    [
        (GOAL, [], True),
        (GOAL, ["12", "0.5"], True),
        (GOAL, ["0"], False),  # "Leave empty for 0%"
        (GOAL, ["0.00"], False),
        (f"{GOAL} An empty rate counts as 0.", [], False),
        (f"{GOAL} An amount of 0 is not saved.", [], True),  # it says nothing of the rate
    ],
)
def test_a_number_the_form_or_the_goal_speaks_of_is_no_surprise(goal: str, numbers: list[str], told: bool) -> None:
    rate = SIX.model_copy(update={"numbers": numbers})
    back = [field("Loan amount", "9500"), field("Interest rate (%)", "0")]
    assert (changed_itself(way(), [AMOUNT, rate], rate, back, TODAY, goal) is not None) is told


OPEN = "Rate 6%\nInterest rate (%)\nSave"  # the page before the save
SAID = [OPEN, "Rate 7%\nLoan updated", "Rate 7%\nLoan updated\nSaved at 10:31", ""]


@pytest.mark.parametrize(
    ("after", "more"),
    [
        (["Rate 0%\nLoan updated", "Rate 0%\nLoan updated\nSaved at 10:32", ""], False),
        (["Rate 0%", "Rate 0.00%\nLoan updated\nSaved at 9:32", ""], False),  # the message came a moment later
        ([OPEN, "Rate 0%\nLoan updated\nSaved at 10:32", ""], False),  # the form was shut a moment later
        (["Rate 0%\nLoan updated. Ohne Zinssatz gilt 0 %.", "Rate 0%\nLoan updated\nSaved at 10:32", ""], True),  # seen for a moment
        (["Rate 0%\nLoan updated", "Rate 0%\nLoan updated\nSaved at 10:32\nInterest-free", ""], True),
        (["Rate 0%\nLoan updated", "Loan updated\nSaved at 10:32", ""], True),  # the row shows no rate any more
        (["Rate 0%\nLoan updated", "Rate 0%\nLoan updated\nSaved at 10:32", "The rate is empty (accepted)"], True),
        (["Rate 0%\nLoan updated", ""], True),  # the page could not be read
    ],
)
def test_an_app_that_says_something_else_after_the_empty_field(after: list[str], more: bool) -> None:
    assert says_more([OPEN, *after], SAID) is more
    assert says_more([OPEN, *after], None)


def test_the_note_is_for_a_person_and_masked() -> None:
    from contexer.contract.otherfields import Cleared

    note = cleared_note(Tried(cleared=Cleared("Interest rate (%)", "6", "0")))
    assert note is not None and note.for_person and note.backed and note.severity == "medium" and not lost_line([note])
    assert note.explanation == '"Interest rate (%)" had "6"; a program cleared it and saved, and it had "0" after the page was opened again.'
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

    put: list[int] = []

    async def put_back() -> None:
        put.append(len(made))

    found = await try_other_fields(GOAL, CHECKS, replay, today=TODAY, put_back=put_back)
    assert found.kept == [rate.name] and len(made) == replays
    assert (found.cleared is not None) is (replays == 3)
    assert put == ([3] if replays == 3 else []), "the data is put back right after the number was cleared"
    made.clear()
    found = await try_other_fields(GOAL, CHECKS, replay, today=TODAY)
    assert found.cleared is None and len(made) == 2, "nothing puts the data back, so nothing is cleared"


@pytest.mark.anyio
async def test_a_step_that_is_taken_again_hides_nothing() -> None:
    """On a slow page the runner takes a step again, and what the page says is read again before it (#482)."""
    now = ["the form"]

    async def text(**_: Any) -> str:
        return now[0]

    page = SimpleNamespace(locator=lambda _css: SimpleNamespace(inner_text=text), evaluate=None)

    async def run(check: Check, look: Any, before: Any) -> Any:
        for step in range(1, len(check.steps) + 1):
            now[0] = "Loan updated" if step > len(check.steps) - 3 else "the form"
            for _ in range(2 if any(one.value == "" for one in check.steps) else 1):
                await before(step, page)
        await look("form", check, page, None)
        return SimpleNamespace(dialogs=[])

    async def fields(_page: Any, _way: Way) -> list[FormField]:
        return [AMOUNT, SIX]

    replay, one = replays(run), way()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(other_fields, "fields_of_the_form", fields)
        assert await replay(attempt(one, [SIX], TODAY), one)
        assert await replay(clearing(one, [SIX], SIX, TODAY), replace(one, clears=True)), "the page said the same both times"


@pytest.mark.anyio
async def test_a_field_that_loses_its_value_is_not_cleared_too() -> None:
    made: list[Check] = []

    async def replay(check: Check, _way: Way) -> list[FormField]:
        made.append(check)
        typed = len(made) == 3  # without a save: it was in the field
        return [field("Loan amount", "8000" if len(made) == 1 else "9500"), field("Interest rate (%)", "7" if typed else "6")]

    found = await try_other_fields(GOAL, CHECKS, replay, today=TODAY, put_back=nothing)
    assert found.lost and found.cleared is None and not any(step.value == "" for check in made for step in check.steps)


# -- on the page --------------------------------------------------------------------------------------------------------------


async def nothing() -> None: ...


async def tried(folder: Path, html: str, check: Check = SAVED, emptied: bool = True) -> Tried:
    """The tries of a run on the page ``html``, each in a browser of its own, as the data is put back before each.

    ``emptied``: one of them saved with an empty field and got to its end. One that did not says nothing either.
    """
    (folder / "index.html").write_text(html, encoding="utf-8")
    whole = list[bool]()
    with StaticAppServer(folder) as server:

        async def run(made: Check, on_judged: Any, before: Any) -> CheckResult:
            runner = CheckRunner(action_timeout=20)  # on a busy machine a save that comes late is given up, and nothing is said
            runner.on_judged, runner.before_step = on_judged, before
            [result] = await runner.run(server.url, [("form", made)])
            whole.extend([result.passed] if any(step.value == "" for step in made.steps) else [])
            return result

        found = await try_other_fields(GOAL, [("saves", check)], replays(run), today=TODAY, put_back=nothing)
    assert whole == ([True] if emptied else [])
    return found


def rate_field(label: str = "Interest rate (%)", hint: str = "", more: str = "") -> str:
    return f'<label>{label} <input type="number" class="rate" {more}></label>{hint}{NOTE}'


# The form is shut when the server has answered: at once for a rate, and later for none.
SLOW = app().replace("place.innerHTML = ''; show(); status.textContent = SAY(typed.rate);", "setTimeout(() => { place.innerHTML = ''; show(); status.textContent = SAY(typed.rate) }, typed.rate ? 0 : 400);")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("html", "after"),
    [
        pytest.param(app(), "0", id="it is saved as 0 and nothing is said"),
        pytest.param(app(say="() => { setTimeout(() => location.reload(), 50); return 'Loan updated' }"), "0", id="the page is loaded again after a save"),
        pytest.param(SLOW, "0", id="the server answers late"),
        pytest.param(app(fields=rate_field(more='min="1"')), "0", id="a rate of at least 1"),
        pytest.param(app(fields=RATE + NOTE.replace("Note", "Note (0 if none)")), "0", id="the label of another field has a 0"),
        pytest.param(app(fields=RATE.replace("(%)", "(plan B0, % a year)") + NOTE), "0", id="the 0 is part of a word"),
        pytest.param(app(refuse="(rate) => rate ? '' : 'Enter a rate.'"), "", id="it refuses the empty field"),
        pytest.param(app(keep="(rate, was) => rate || was"), "", id="it keeps 6"),
        pytest.param(app(keep=AS_TYPED), "", id="it leaves the field empty"),
        pytest.param(app(fields=rate_field(hint="<small>0% for a family loan.</small>")), "", id="a hint has the 0"),
        pytest.param(app(keep="(rate) => rate || '5'", fields=rate_field(hint="<small>The default is 5%.</small>")), "", id="a hint has the 5"),
        pytest.param(app(fields=rate_field(more='placeholder="0"')), "", id="the placeholder is 0"),
        pytest.param(app(keep="(rate) => rate || '5'", fields=rate_field("Interest rate (%), usually 5")), "", id="the label has the 5"),
        pytest.param(app(say="(rate) => rate ? 'Loan updated' : 'Loan updated. No rate entered, using 0%.'"), "", id="it says so"),
        pytest.param(app(say="(rate) => rate ? 'Loan updated' : 'Loan updated. This loan is interest-free now.'"), "", id="it says what it means"),
        pytest.param(app(say="(rate) => rate ? 'Gespeichert' : 'Gespeichert. Ohne Zinssatz gilt 0 %.'"), "", id="it says so in German"),
        pytest.param(app(say="(rate) => { if (!rate) alert('0 %'); return 'Loan updated' }"), "", id="it says so in a box"),
    ],
)
async def test_what_an_app_makes_of_the_empty_field(tmp_path: Path, html: str, after: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if "location.reload" in html:  # on a busy machine the page may not be back yet in one of the two saves, and then nothing is said
        monkeypatch.setattr(otherfields, "_STORES_MS", "4000")
    found = await tried(tmp_path, html)
    assert (found.cleared.after if found.cleared is not None else "") == after
    assert not found.lost


@pytest.mark.anyio
@pytest.mark.parametrize(
    "drawn",
    [rate_field(hint="<small>Leave empty for an interest-free loan.</small>"), rate_field(hint="<small>Optional</small>"), rate_field(more='placeholder="None"')],
    ids=["leave empty", "optional", "none"],
)
async def test_a_number_that_may_be_empty_is_not_cleared(tmp_path: Path, drawn: str) -> None:
    """The form says that an empty one is fine, and what the app makes of it is then its own affair."""
    found = await tried(tmp_path, app(fields=drawn), emptied=False)
    assert found.cleared is None and not found.lost and "Interest rate (%)" in found.kept


@pytest.mark.anyio
async def test_a_number_the_app_rounds_is_not_cleared(tmp_path: Path) -> None:
    """What became of the new rate is not known, so what becomes of none says nothing."""
    found = await tried(tmp_path, app(keep="(rate) => String(Math.round(Number(rate || 0) / 5) * 5)"), emptied=False)
    assert found.cleared is None and not found.lost and found.not_told == ["Interest rate (%)"]


IN_A_DIALOG = app().replace('<div class="edit">', '<dialog class="edit">').replace("</button></div>`;", "</button></dialog>`; place.firstChild.showModal();")
SAVES_WHEN_LEFT = app().replace("place.querySelector('.save').onclick", "place.querySelector('.edit').onchange").replace("place.innerHTML = ''; show(); status", "show(); status")
ENTER = {"action": "press", "target": {"label": "Loan amount"}, "value": "Enter"}
IN_A_ROW = """<!doctype html><title>Loans</title><table><thead><tr><th>Loan</th><th>Loan amount</th><th>Interest rate (%)</th><th></th></tr></thead><tbody><tr id="one"></tr></tbody></table><script>
const one = document.getElementById('one'), read = () => JSON.parse(localStorage.getItem('loan') || '{"amount": 8000, "rate": 6}'), field = (name, value) => `<td><input type="number" aria-label="${name}" value="${value}"></td>`;
const show = () => { const loan = read(); one.innerHTML = `<td>Car loan</td><td>Balance $${loan.amount.toLocaleString('en-US')}</td><td>${loan.rate}</td><td><button>Edit Car loan</button></td>`;
  one.querySelector('button').onclick = () => { one.innerHTML = `<td>Car loan</td>${field('Loan amount', loan.amount)}${field('Interest rate (%)', loan.rate)}<td><button>Save</button></td>`;
    one.querySelector('button').onclick = () => { const [amount, rate] = [...one.querySelectorAll('input')].map((el) => Number(el.value)); localStorage.setItem('loan', JSON.stringify({ amount, rate })); show() } } };
show();
</script>"""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("html", "saves"),
    [pytest.param(IN_A_DIALOG, SAVE, id="a dialog"), pytest.param(SAVES_WHEN_LEFT, ENTER, id="each field is saved when it is left"), pytest.param(IN_A_ROW, SAVE, id="a row of a table")],
)
async def test_the_form_may_be_anywhere(tmp_path: Path, html: str, saves: dict[str, Any]) -> None:
    assert html != app()
    check = Check.model_validate({**SAVED.model_dump(mode="json", exclude_none=True), "steps": [THERE, EDIT, types("Loan amount", "9500"), saves]})
    found = await tried(tmp_path, html, check)
    assert found.cleared is not None and (found.cleared.before, found.cleared.after) == ("6", "0")


# -- in a run -----------------------------------------------------------------------------------------------------------------


async def ran(folder: Path, html: str) -> tuple[RunOutcome, ScriptedAgent, list[str]]:
    """The run, its coding agent, and what became of the data: a line for each time the data was put back."""
    project = folder / "loans"
    project.mkdir()
    (project / "index.html").write_text("<!doctype html><title>Loans</title><p>Balance $8,000</p>", encoding="utf-8")
    log = folder / "resets.txt"
    (project / "reset.py").write_text(f"open({str(log)!r}, 'a').write('put back\\n')", encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nreset = '\"{sys.executable}\" reset.py'\n", encoding="utf-8")
    store, agent = ContractStore(project), ScriptedAgent([{"index.html": html}, {"index.html": html}])
    criterion = {"id": "saves", "description": "Save keeps the new amount", "verification_method": "interactive_test", "check": SAVED.model_dump(mode="json", exclude_none=True)}
    store.save(Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [criterion]}))
    store.approve("loans", by="test")
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner()).run(store.load("loans"))
    return outcome, agent, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.anyio
async def test_a_cleared_rate_that_is_saved_as_zero_is_one_note_and_no_repair(tmp_path: Path) -> None:
    outcome, agent, put_back = await ran(tmp_path, app())
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1, outcome.reason
    assert any('No check changes "Interest rate (%)"' in line for line in outcome.unused_fields), "a new rate is kept, and that is said as before"
    [note] = outcome.review
    assert '"Interest rate (%)" had "6"' in note.explanation and 'it had "0"' in note.explanation
    assert put_back


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("reset", "problem", "expected"),
    [("reset it", None, ["read", "save", "clear", "put back"]), ("reset it", f"`reset it --key {KEY}` hung", ["read", "save", "clear", "put back"]), (None, None, ["read", "save"])],
    ids=["a reset", "a reset that fails", "no reset"],
)
async def test_the_data_is_put_back_right_after_a_number_was_cleared(monkeypatch: pytest.MonkeyPatch, reset: str | None, problem: str | None, expected: list[str]) -> None:
    """An app may drop an item with an empty quantity: without a reset nothing is cleared, and with one it is gone again at once."""
    done, said = list[str](), list[str]()

    async def text(**_: Any) -> str:
        return "Loan updated"

    page = SimpleNamespace(locator=lambda _css: SimpleNamespace(inner_text=text))

    async def alone(_ctx: Any, _contract: Any, check: Check, _folder: str, _why: str, _say: str, look: Any, before: Any) -> Any:
        done.append("clear" if any(step.value == "" for step in check.steps) else "save" if any(step.action == "fill" for step in check.steps) else "read")
        for step in range(1, len(check.steps) + 1):
            await before(step, page)
        await look("form", check, page, None)
        return SimpleNamespace(dialogs=[])

    async def fields(_page: Any, _way: Way) -> list[FormField]:
        return [field("Loan amount", "8000" if done[-1] == "read" else "9500"), field("Interest rate (%)", {"read": "6", "save": "7", "clear": "0"}[done[-1]])]

    class Session:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        async def put_data_back(self, _app: Any) -> str | None:
            done.append("put back")
            return problem

    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setattr(nodes, "_replay_alone", alone)
    monkeypatch.setattr(nodes, "VerificationSession", Session)
    monkeypatch.setattr(other_fields, "fields_of_the_form", fields)
    ctx: Any = SimpleNamespace(
        elapsed=lambda: 0.0, settings=SimpleNamespace(wall_clock=60.0), runner=None, app=SimpleNamespace(url="http://localhost:1"), project=None, run=None,
        event=lambda _kind, message, **_k: said.append(message), config=lambda: SimpleNamespace(app=SimpleNamespace(reset=reset)),
    )  # fmt: skip
    criterion = {"id": "saves", "description": "d", "verification_method": "interactive_test", "check": SAVED.model_dump(mode="json", exclude_none=True)}
    found = SimpleNamespace(notes=[])
    kept = await nodes._other_fields(ctx, {}, Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [criterion]}), found)
    assert done == expected
    # That the data is not what it was is the first thing to read of a run, and no line below a "Succeeded".
    hung = [note for note in found.notes if "hung" in note.explanation]
    assert len(hung) == (problem is not None) and found.notes[: len(hung)] == hung and len(found.notes) - len(hung) == (reset is not None)
    assert all(note.for_person and note.source == "form" and note.backed for note in found.notes)
    assert "`reset it --key ••••••` hung" in hung[0].explanation if hung else kept
    assert KEY not in repr([found.notes, kept, said])
