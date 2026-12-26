"""Two fields of one name, and the check has just opened the form of one of them (#445).

Seen live: a page has "Quick Add Loan" with a field "Loan amount", and "Edit" opens a form with the same field further down. The
check pressed "Edit", typed 0 into "Loan amount" and pressed "Save". The 0 went into the first field on the page, the loan
was saved as it was, and a right app got a coding turn, which renamed the other form's field.

A person who presses "Edit" types into the form that opens. So of several elements with the name a step uses, the one that came
last is taken. When none came later than the others, the first is used, as before.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from contexer.controller.prompts import repair_prompt
from contexer.crew.diagnoser import Failure, _seen, fix_prompt
from contexer.verification.checks import Check, CheckResult
from contexer.verification.opened import NOTES_WHAT_COMES, came_last
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.test_gone_beside_a_longer_name import run_result, todo

ADD = """<section><h2>Quick add</h2><input placeholder="Loan amount" type="number" id="new"><input placeholder="Search">
<button onclick="say('Added ' + document.getElementById('new').value)">Save</button></section>"""
FORM = """<div class="edit"><label>Loan amount <input type="number" class="amount" value="8000"></label>
<button onclick="save(this)">Save</button><button onclick="shut()">Cancel</button><p role="alert"></p></div>"""
LIST = '<h2>Saved loans</h2><p id="balance">Balance $8,000</p><button onclick="edit()">Edit Car loan</button><div id="place"></div>'
SCRIPT = """
const say = (t) => { document.getElementById('said').textContent = t };
const place = () => document.getElementById('place');
function edit() { place().innerHTML = FORM }
function shut() { place().innerHTML = '' }
function save(button) {
  const amount = Number(button.closest('.edit').querySelector('.amount').value);
  if (CHECKED && !(amount > 0)) { button.closest('.edit').querySelector('[role=alert]').textContent = 'Enter an amount greater than 0.'; return }
  document.getElementById('balance').textContent = 'Balance $' + amount.toLocaleString('en-US'); shut();
}
"""
PAGES = {
    "loans": (ADD + LIST, "const CHECKED = true;" + SCRIPT),
    "saves-zero": (ADD + LIST, "const CHECKED = false;" + SCRIPT),
    # The form is on the page from the start, and "Edit" only shows it.
    "shown": (
        ADD + LIST.replace('<div id="place">', f'<div id="place" hidden>{FORM}'),
        "const CHECKED = true;" + SCRIPT + "edit = () => { place().hidden = false }; shut = () => { place().hidden = true };",
    ),
    # It comes a moment after the click.
    "slow": (ADD + LIST, "const CHECKED = true;" + SCRIPT + "edit = () => setTimeout(() => { place().innerHTML = FORM }, 250);"),
    # A key opens it.
    "by-key": (ADD + LIST, "const CHECKED = true;" + SCRIPT + "document.addEventListener('keydown', (e) => { if (e.key === 'F2') edit() });"),
    # The page makes an event of its own, and draws a second field of the name after it. Nobody has pressed anything.
    "noisy": (ADD + '<div id="later"></div>', "const CHECKED = true;" + SCRIPT + "dispatchEvent(new Event('pointerdown')); setTimeout(() => { document.getElementById('later').innerHTML = FORM }, 50);"),
    # A field of the name in a shadow tree, there from the start.
    "shadow": (
        '<div id="host"></div>' + LIST,
        "const CHECKED = true;" + SCRIPT + "document.getElementById('host').attachShadow({ mode: 'open' }).innerHTML = '<input type=number aria-label=\"Loan amount\">';",
    ),
    # Everything is drawn anew by the click: every element is a new one.
    "drawn-again": (
        f'<div id="all">{ADD}{LIST}</div>',
        "const CHECKED = true;" + SCRIPT + "const all = document.getElementById('all'), was = all.innerHTML; edit = () => { all.innerHTML = was; place().innerHTML = FORM };",
    ),
    "rows": (
        '<ul id="rows"><li>Milk <button onclick="this.parentElement.remove()">Delete</button></li></ul><button onclick="add()">Add</button>',
        "function add() { const li = document.createElement('li'); li.innerHTML = 'Bread <button onclick=\"this.parentElement.remove()\">Delete</button>'; document.getElementById('rows').append(li) }",
    ),
    # Each row can be edited where it is, with a field and a button named like those that add one.
    "rows-with-fields": (
        '<div><input placeholder="Title" id="new"><button onclick="add()">Save</button></div><ul id="rows"></ul>',
        """function add() { const li = document.createElement('li'), box = document.getElementById('new'); li.innerHTML = '<span></span><input placeholder="Title"><button>Save</button>';
        li.firstChild.textContent = 'Kept ' + box.value; box.value = ''; document.getElementById('rows').append(li) }""",
    ),
}
AMOUNT = {"role": "spinbutton", "name": "Loan amount"}
MESSAGE = {"kind": "visible", "target": {"text": "Enter an amount greater than 0."}}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    for name, (body, script) in PAGES.items():
        held = f"<script>const FORM = {FORM!r}.replaceAll('\\n', '');{script}</script>"
        (site / f"{name}.html").write_text(f'<!doctype html><title>Loans</title><main>{body}<p id="said"></p></main>{held}', encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=5.0, expect_timeout=3.0, replay_failed=False)


def press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def types(value: str, target: dict[str, str] = AMOUNT) -> dict[str, Any]:
    return {"action": "fill", "target": target, "value": value}


def shows(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


async def ran(runner: CheckRunner, url: str, page: str, steps: list[dict[str, Any]], *expect: dict[str, Any]) -> CheckResult:
    there = {"action": "goto", "value": f"/{page}.html"}
    [result] = await runner.run(url, [("zero", Check.model_validate({"steps": [there, *steps], "expect": list(expect)}))])
    return result


EDIT, SAVE, CANCEL = press("Edit Car loan"), press("Save"), press("Cancel")


@pytest.mark.anyio
@pytest.mark.parametrize("page", ["loans", "shown"])
async def test_a_step_types_into_the_form_it_opened_and_presses_its_button(runner: CheckRunner, app_url: str, page: str) -> None:
    result = await ran(runner, app_url, page, [EDIT, types("0"), SAVE], MESSAGE, shows("Balance $8,000"))
    assert result.passed, result.summary()
    assert any("Loan amount" in said and "the one that came last was used" in said for said in result.ambiguous)  # never in silence


@pytest.mark.anyio
@pytest.mark.parametrize(("page", "opens"), [("by-key", {"action": "press", "value": "F2"}), ("shadow", EDIT)])
async def test_a_key_opens_it_and_a_field_in_a_shadow_tree_is_an_old_one(runner: CheckRunner, app_url: str, page: str, opens: dict[str, Any]) -> None:
    result = await ran(runner, app_url, page, [opens, {"action": "wait", "value": "200"}, types("0"), SAVE], MESSAGE)
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_an_app_that_saves_zero_fails(runner: CheckRunner, app_url: str) -> None:
    assert not (await ran(runner, app_url, "saves-zero", [EDIT, types("0"), SAVE], MESSAGE)).passed


@pytest.mark.anyio
async def test_it_stays_the_form_of_the_check_after_a_refusal(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "loans", [EDIT, types("0"), SAVE, types("9100"), SAVE], shows("Balance $9,100"))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_value_is_read_from_the_form_that_opened(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "loans", [EDIT], {"kind": "value", "target": AMOUNT, "equals": "8000"})
    assert result.passed, result.summary()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "steps",
    [
        [types("12"), SAVE],  # no form was opened
        [EDIT, CANCEL, types("12"), SAVE],  # it is closed again
        [EDIT, {"action": "goto", "value": "/loans.html"}, types("12"), SAVE],  # and another page knows nothing of it
    ],
)
async def test_the_form_that_was_always_there_is_used_when_no_other_is_open(runner: CheckRunner, app_url: str, steps: list[dict[str, Any]]) -> None:
    result = await ran(runner, app_url, "loans", steps, shows("Added 12"))
    assert result.passed and not result.ambiguous, result.summary()


@pytest.mark.anyio
async def test_when_all_of_them_are_new_the_first_is_used_as_before(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "drawn-again", [EDIT, types("12"), SAVE], shows("Added 12"))
    assert result.passed and "the first was used" in result.ambiguous[0], result.summary()


@pytest.mark.anyio
async def test_an_event_the_page_makes_itself_is_no_press(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "noisy", [{"action": "wait", "value": "300"}, types("12"), SAVE], shows("Added 12"))
    assert result.passed and "the first was used" in result.ambiguous[0], result.summary()


@pytest.mark.anyio
async def test_a_button_of_a_new_row_is_no_button_of_a_form(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "rows", [press("Add"), press("Delete")], {"kind": "hidden", "target": {"text": "Milk"}}, shows("Bread"))
    assert result.passed and "the first was used" in result.ambiguous[0], result.summary()


TITLE = {"placeholder": "Title"}


@pytest.mark.anyio
@pytest.mark.parametrize("titles", [("Milk", "Bread"), ("Milk", "Bread", "Eggs")])
async def test_a_row_that_was_just_added_is_no_form_that_opened(runner: CheckRunner, app_url: str, titles: tuple[str, ...]) -> None:
    """The check goes on in the form it adds with: its field, and then its button."""
    steps = [step for title in titles for step in (types(title, TITLE), SAVE)]
    result = await ran(runner, app_url, "rows-with-fields", steps, *(shows(f"Kept {title}") for title in titles))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_form_opened_after_the_other_one_was_used(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "loans", [types("12"), SAVE, EDIT, types("0"), SAVE], MESSAGE, shows("Added 12"))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_button_belongs_to_the_form_that_was_typed_in(runner: CheckRunner, app_url: str) -> None:
    """With the edit form open, the check goes back to the other form: its "Save" is the one that is meant."""
    result = await ran(runner, app_url, "loans", [EDIT, types("milk", {"placeholder": "Search"}), SAVE], shows("Added"))
    assert result.passed and "the first was used" in result.ambiguous[0], result.summary()


@pytest.mark.anyio
async def test_a_form_that_came_a_moment_after_the_press(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "slow", [EDIT, {"action": "wait", "value": "500"}, types("0"), SAVE], MESSAGE, shows("Balance $8,000"))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_busy_page_is_waited_for_and_a_field_that_left_is_not(app_url: str) -> None:
    """Seen at full load (#469): the answer took 1.35 s, that counted as "not known", and the 0 went into the other form."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        await page.add_init_script(NOTES_WHAT_COMES)
        await page.goto(f"{app_url}loans.html")
        await page.get_by_role("button", name="Edit Car loan").click()
        fields = [page.get_by_role("spinbutton", name="Loan amount").nth(i) for i in range(2)]
        await page.evaluate("setTimeout(() => { const until = performance.now() + 1500; while (performance.now() < until); }, 0)")
        assert await came_last(page, fields) is fields[1]
        # With one gone the places of the others have moved, so the answer would name the wrong one.
        assert await came_last(page, [page.locator("#gone"), *fields]) is None
        await page.get_by_role("button", name="Cancel").click()
        began = time.monotonic()
        assert await came_last(page, fields) is None
        assert time.monotonic() - began < 10
        await browser.close()


@pytest.mark.anyio
async def test_a_field_with_another_name_is_not_taken_for_it(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "loans", [EDIT, types("milk", {"placeholder": "Search"})], {"kind": "value", "target": {"placeholder": "Search"}, "equals": "milk"})
    assert result.passed and not result.ambiguous, result.summary()


def test_the_coding_agent_is_told_which_of_them_was_used() -> None:
    """Without it the agent looks for a fault in code that is right."""
    said = 'the step on spinbutton "Loan amount" matched 2 elements on the page; the first was used'
    result = CheckResult(criterion_id="complete-decrements", passed=False, missing_target='text "Enter an amount"', ambiguous=[said, "b", "c", "a fourth"])
    prompt = repair_prompt(todo(), run_result({"complete-decrements": result}), doubted={}, repeated=[], reverted_from=None)
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [MESSAGE]})
    request = fix_prompt([Failure(title="zero", check=check, result=result)])
    for shown in (prompt, request, _seen(result)):  # the repair, the fix request, the Diagnoser
        assert said in shown and "the check may have used the wrong one" in shown and "a fourth" not in shown
    assert "wrong one" not in _seen(result.model_copy(update={"ambiguous": []}))
