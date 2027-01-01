"""A step that presses "Edit Car loan" presses the "Edit" in the row "Car loan" when nothing is called that (#435).

Seen live: the goal said that each loan has an "Edit" button, the draft wrote `button "Edit Car loan"` as the page called the
"Delete Car loan" beside it, and none of the 15 checks could be performed on an app that had what was asked for.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium
from contexer.browser.tools import BrowserSession
from contexer.verification import instead
from contexer.verification.checks import Check, CheckResult, Locator, Step
from contexer.verification.instead import control_in_its_row
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

EDIT = '<button data-of="NAME">Edit</button>'
DELETE = '<button aria-label="Delete NAME">×</button>'
REMOVE = "<button>Delete</button>"


def rows(line: str, *names: str, around: str = "<ul>ROWS</ul>") -> str:
    return "<h1>Loans</h1>" + around.replace("ROWS", "".join(line.replace("NAME", name) for name in names or ("Car loan", "Home loan")))


LINE = f"<li><b>NAME</b> <i>4%</i> {EDIT}</li>"
IN_A_BOX = '<li><div><p>NAME</p><p class="rate">Fixed rate</p></div><div class="actions">BUTTONS</div></li>'
FOUND = {
    "plain blocks": rows(f'<div class="row"><p>NAME</p><span>$5,000</span>{EDIT}{DELETE}</div>', around="<div>ROWS</div>"),
    "a list": rows(LINE),
    "cards": rows(f"<article><h3>NAME</h3><p>Fixed rate</p>{EDIT}{REMOVE}</article>", around="<section>ROWS</section>"),
    "a table": rows(
        f"<tr><td>NAME</td><td>4%</td><td>{EDIT}{REMOVE}</td></tr>", around="<table><tr><th>Name</th><th>Rate</th><th></th></tr>ROWS</table>"
    ),
    "buttons in a box": rows(IN_A_BOX.replace("BUTTONS", EDIT + REMOVE)),
    "buttons that say the row in a box": rows(IN_A_BOX.replace("BUTTONS", EDIT + DELETE)),
    "a list of buttons": rows(IN_A_BOX.replace("BUTTONS", f"<ul><li>{EDIT}</li><li>{REMOVE}</li></ul>")),
    "beside a link that every row has": rows(IN_A_BOX.replace("BUTTONS", f'<a href="#">Details</a>{EDIT}')),
    "an icon": rows(LINE.replace(">Edit<", ' aria-label="Edit"><svg width="9" height="9"></svg><')),
    "one row": rows(IN_A_BOX.replace("BUTTONS", EDIT + REMOVE), "Car loan"),
    "longer names beside it": rows(LINE, "Car loan", "Used Car loan", "Car loan 2"),
    "a message that says the name": rows(LINE) + '<p role="status">Car loan added</p>',
    "a dialog about something else": rows(LINE) + '<div role="dialog"><p>We use cookies</p><button>Accept</button></div>',
}
# In a row that holds things of its own, "Edit" may be theirs.
IN_AN_ITEM = '<li><h3>NAME</h3><div class="part">PART</div></li>'


def files(name: str) -> str:
    return rows(IN_AN_ITEM.replace("PART", name + EDIT)).replace("FILE", "car.pdf", 1).replace("FILE", "home.pdf")


REFUSED = {
    "no such row": rows(LINE, "Boat loan", "Home loan"),
    "only a longer name": rows(LINE, "Used Car loan", "Home loan"),
    "two such rows": rows(LINE, "Car loan", "Home loan", "Car loan"),
    "two lists": rows(LINE) + "<h2>Paid off</h2><ul>" + LINE.replace("NAME", "Car loan") + LINE.replace("NAME", "Boat loan") + "</ul>",
    "two such buttons in the row": rows(LINE.replace(EDIT, EDIT + EDIT)),
    "another button in the row": rows(LINE.replace(">Edit<", ">Edit note<")),
    "a detail of another row": rows(f"<li><b>NAME</b> <span>Car loan</span> {EDIT}</li>", "Lunch", "Bus"),
    "a hidden button": rows(LINE.replace("<button ", '<button style="display: none" ')),
    "a payment in the loan": rows(IN_AN_ITEM.replace("PART", f"<span>12/2026</span> <span>$200</span>{EDIT}")),
    "an entry in the loan": rows(f"<li><h3>NAME</h3><ul><li>12/03 {EDIT}</li></ul></li>"),
    "an amount in the loan": rows(IN_AN_ITEM.replace("PART", f"$200 {EDIT}")),
    "a field in the loan": rows(IN_AN_ITEM.replace("PART", f'<input aria-label="Amount" value="200">{EDIT}')),
    "a picture in the loan": rows(IN_AN_ITEM.replace("PART", f'<img alt="Receipt" width="9" height="9">{EDIT}')),
    "a sign in the loan": rows(IN_AN_ITEM.replace("PART", f'<svg aria-label="Visa" width="9" height="9"></svg>{EDIT}')),
    "a file in the loan": files('<a href="#">FILE</a>'),
    "a file that is a button": files("<button>FILE</button>"),
    "a file in the only loan": rows(IN_AN_ITEM.replace("PART", f'<a href="#">car.pdf</a>{EDIT}'), "Car loan"),
    "a dialog with such a button": rows(LINE) + f'<div role="dialog" aria-label="Car loan"><h2>Car loan</h2>{EDIT}</div>',
    "a panel over the page with such a button": rows(LINE) + f'<div style="position: fixed; top: 0"><h2>Car loan</h2>{EDIT}</div>',
}
TARGET = {"role": "button", "name": "Edit Car loan"}
HEAD = '<!doctype html><html><head><meta charset="utf-8"><title>x</title><link rel="icon" href="data:,"></head><body>'
# A press writes down whose button it was, and how often one was pressed.
SAYS = """<p data-testid="log">nothing</p><script>
let pressed = 0;
document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (button) document.querySelector("[data-testid=log]").textContent = `${button.dataset.of ?? button.textContent} ${++pressed}`;
});
</script>"""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def page() -> AsyncIterator[Any]:
    async with chromium() as browser:
        yield await browser.new_page()


async def _pressed_on(page: Any, body: str) -> str | None:
    """Whose button is told to be meant, or None."""
    await page.set_content(HEAD + body)
    found = await control_in_its_row(page, Locator.model_validate(TARGET))
    return await found[0].get_attribute("data-of") if found else None


async def test_the_button_of_the_one_row_of_that_name_is_meant(page: Any) -> None:
    told = {name: await _pressed_on(page, body) for name, body in FOUND.items()}
    assert told == dict.fromkeys(FOUND, "Car loan")


async def test_in_doubt_no_button_is_meant(page: Any) -> None:
    told = {name: await _pressed_on(page, body) for name, body in REFUSED.items()}
    assert told == dict.fromkeys(REFUSED)


async def test_a_name_is_read_at_each_of_its_spaces(page: Any) -> None:
    await page.set_content(HEAD + rows('<li><b>NAME</b> <i>$4.50</i> <a href="#">Add to cart</a></li>', "Milk 2 l", "Dentist 12/25/2026"))
    for row in ("Milk 2 l", "Dentist 12/25/2026"):
        found = await control_in_its_row(page, Locator(role="link", name=f"Add to cart {row}"))
        assert found and found[1] == f'nothing is called "Add to cart {row}": the link "Add to cart" in the row "{row}" was used'


# -- the step ---------------------------------------------------------------------------------------------------------


async def _step(page: Any, seconds: float = 3.0) -> str:
    step = Step.model_validate({"action": "click", "target": TARGET})
    return await CheckRunner(action_timeout=seconds).perform(page, step, "http://127.0.0.1")


async def _log(page: Any) -> str:
    return await page.get_by_test_id("log").inner_text()


async def test_a_step_presses_it_once_and_says_so(page: Any) -> None:
    await page.set_content(HEAD + rows(LINE) + SAYS)
    assert await _step(page) == 'nothing is called "Edit Car loan": the button "Edit" in the row "Car loan" was used'
    assert await _log(page) == "Car loan 1"


async def test_rows_that_come_late_are_found(page: Any) -> None:
    await page.set_content(HEAD + '<div id="list"></div>' + SAYS)
    await page.evaluate("(rows) => { setTimeout(() => { document.getElementById('list').innerHTML = rows; }, 700); }", rows(LINE))
    assert await _step(page) and await _log(page) == "Car loan 1"


async def test_a_button_that_has_the_whole_name_is_the_one_meant_however_late(page: Any) -> None:
    await page.set_content(HEAD + rows(LINE) + SAYS)
    own = '<button data-of="own">Edit Car loan</button>'
    await page.evaluate("(own) => { setTimeout(() => document.body.insertAdjacentHTML('beforeend', own), 1500); }", own)
    assert not await _step(page, 10.0) and await _log(page) == "own 1"


async def test_a_step_that_means_the_one_called_exactly_that_presses_no_other(page: Any) -> None:
    """``"exactly": true`` (#501) says that a button of that very name is meant."""
    await page.set_content(HEAD + FOUND["a list"] + SAYS)
    step = Step.model_validate({"action": "click", "target": TARGET, "exactly": True})
    with pytest.raises(Exception, match="Timeout 1500ms exceeded"):
        await CheckRunner(action_timeout=1.5).perform(page, step, "http://127.0.0.1")
    assert await _log(page) == "nothing"


async def test_one_that_is_there_and_not_in_sight_is_the_one_meant(page: Any) -> None:
    await page.set_content(HEAD + rows(LINE) + '<button style="display: none">Edit Car loan</button>' + SAYS)
    with pytest.raises(Exception, match="Timeout 500ms"):
        await _step(page, 0.5)
    assert await _log(page) == "nothing"


async def test_a_page_that_does_not_answer_ends_the_step_as_before(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def hangs(*_: Any) -> bool:
        raise TimeoutError("Locator.text_content: Timeout 5000ms exceeded.")

    monkeypatch.setattr("contexer.verification.instead.owns", hangs)
    await page.set_content(HEAD + rows(LINE) + SAYS)
    with pytest.raises(Exception, match="^Locator.click: Timeout 500ms exceeded.$"):
        await _step(page, 0.5)


async def test_two_steps_that_ran_out_of_time_say_the_same(page: Any) -> None:
    """The time is split between the wait and the press, and what was left had decimals: the second replay "failed differently"."""
    covered = '<button>Edit Car loan</button><div style="position: fixed; inset: 0"></div>'
    said = []
    for _ in range(2):
        await page.set_content(HEAD)
        await page.evaluate("(covered) => { setTimeout(() => { document.body.innerHTML = covered; }, 300); }", covered)
        with pytest.raises(Exception, match="exceeded") as caught:
            await _step(page, 1.0)
        said.append(str(caught.value).splitlines()[0])
    assert said == ["Locator.click: Timeout 1000ms exceeded."] * 2


# -- the step that also says which item it is in (#589) ------------------------------------------------------------------

IN_THE_ITEM = {**TARGET, "within": {"role": "listitem", "name": "Car loan"}}
ONE_TEXT = f"<li>NAME: 4% {EDIT}</li>"  # as many small apps write a row


async def _step_in_the_item(page: Any, target: dict[str, Any] = IN_THE_ITEM, seconds: float = 0.7) -> str:
    step = Step.model_validate({"action": "click", "target": target})
    try:
        return await CheckRunner(action_timeout=seconds).perform(page, step, "http://127.0.0.1")
    except Exception as exc:
        return f"failed: {str(exc).splitlines()[0]}"


@pytest.mark.parametrize("body", [
    rows(LINE), rows(ONE_TEXT), rows(IN_A_BOX.replace("BUTTONS", EDIT + REMOVE)), rows(LINE, "Car loan", "Home loan", around="<ul>ROWS</ul><h2>Paid</h2><ul><li>Boat</li></ul>"),
    rows(f"<li><span>NAME: 4%</span><div>{EDIT}{REMOVE}</div></li>"), rows(f"<li><div>NAME: 4% {EDIT}</div></li>"),
    rows(f'<li aria-label="NAME"><i>4%</i> <i>2026</i> {EDIT}</li>'), rows(f'<li><input type="checkbox" aria-label="Paid"> NAME {EDIT}</li>'),
    rows(f"<li>NAME<!-- -->: <!-- -->4<!-- -->% {EDIT}</li>"), rows(f"<li>NAME: -$200 {EDIT}<button>\u00d7</button><a href='#x' aria-label='Delete NAME'>x</a></li>"),
], ids=["a list", "one text", "buttons in a box", "two lists", "one text and a box", "all in a box", "a label", "a box to tick", "as React writes it", "an amount and an icon"])
async def test_the_item_that_the_step_names_has_the_button(page: Any, body: str) -> None:
    """Seen in a draft: `button "Pin q3 alpha"` in the item "q3 alpha", and a "Pin" in each item. Less is guessed than without the item."""
    await page.set_content(HEAD + body + SAYS)
    assert await _step_in_the_item(page) == 'nothing is called "Edit Car loan": the button "Edit" in the row "Car loan" was used'
    assert await _log(page) == "Car loan 1"


@pytest.mark.parametrize("body", [
    rows(LINE.replace(EDIT, EDIT + EDIT)), rows(LINE.replace(">Edit<", ">Edit note<")), rows(LINE.replace(EDIT, "")), rows(LINE.replace("<button ", '<button style="display: none" ')),
    rows(IN_AN_ITEM.replace("PART", f"<span>12/2026</span> <span>$200</span>{EDIT}")),
    rows(f"<li>NAME: 4%<ul><li>12/2026 {EDIT}</li></ul></li>"), rows(LINE, "Boat loan", "Home loan"), rows(LINE, "Car loan", "Car loan"),
    # The only item that has the name in it is another one. A check that deletes "Milk" passed by deleting "Oat Milk".
    rows(ONE_TEXT, "Used Car loan", "Home loan"), rows(LINE, "Used Car loan", "Home loan"), rows(ONE_TEXT, "Car loan 2", "Home loan"),
    rows(ONE_TEXT, "Bank: see Car loan", "Home loan"),
    # "Milk (oat)" and "Milk, oat" are other items than "Milk", and an app whose "Add" does nothing has only them.
    rows(ONE_TEXT, "Car loan (old)", "Home loan"), rows(ONE_TEXT, "Car loan, old", "Home loan"), rows(ONE_TEXT, "Car loan - old", "Home loan"),
    rows(f"<li>NAME: 4% <h4>Payment of May</h4><p>late</p>{EDIT}</li>"), rows(f"<li>NAME: 4% <form><input aria-label='Tag'>{EDIT}</form></li>"),
    # The item is called something else, and "Car loan" is its kind, its folder or the beginning of its name.
    *(rows(f"<li>NAME {EDIT}</li>", "Home loan", around=f"<ul><li>{one}{EDIT}</li>ROWS</ul>") for one in (
        "<a href='#x'>Red one</a> <small>Car loan</small> ", "<button>Red one</button> Car loan ", "Car loan: old ", "<img alt='Red one'> Car loan ", "<h3><a href='#x'>Red one</a></h3><p>Car loan</p>",
    )),
], ids=[
    "two such buttons", "another button", "no button", "a hidden one", "a payment in the item", "an entry in the item", "no such item", "two such items",
    "a longer name", "a longer name in a list", "a second one", "one that speaks of it", "a word in brackets", "a word after a comma", "a word after a dash", "an entry right in the item", "a form in the item",
    "a link beside it", "a button beside it", "a word after a colon", "a picture with a name", "a title that is a link",
])
async def test_in_doubt_nothing_in_the_item_is_pressed(page: Any, body: str) -> None:
    await page.set_content(HEAD + body + SAYS)
    assert (await _step_in_the_item(page)).startswith("failed: ") and await _log(page) == "nothing"


@pytest.mark.parametrize(("name", "body"), [
    ("Order", '<div role="dialog" aria-label="Order"><p>1 pizza</p><button>Edit</button><button>OK</button></div>'),
    ("Draft", '<form aria-label="Draft" onsubmit="return false"><p>Hello</p><button>Edit</button></form>'),
    ("Notes", '<section aria-label="Notes"><input aria-label="New"><button>Edit</button><ul><li>a</li></ul></section>'),
])
async def test_a_dialog_or_a_form_is_no_item(page: Any, name: str, body: str) -> None:
    """Its "Cancel" shuts the dialog "Order", and cancels no order."""
    await page.set_content(HEAD + body + SAYS)
    within = {"role": {"Order": "dialog", "Draft": "form", "Notes": "region"}[name], "name": name}
    said = await _step_in_the_item(page, {"role": "button", "name": f"Edit {name}", "within": within})
    assert said.startswith("failed: ") and await _log(page) == "nothing"


async def test_an_item_that_goes_while_it_is_read_holds_no_step_up(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def gone(*_asked: Any) -> bool:
        await page.evaluate("() => document.querySelector('li').remove()")
        return False

    monkeypatch.setattr(instead, "owns", gone)
    monkeypatch.setattr(instead, "ASK_TIMEOUT_MS", 500, raising=False)
    await page.set_content(HEAD + rows(ONE_TEXT) + SAYS)
    page.set_default_timeout(20_000)
    began = time.monotonic()
    assert (await _step_in_the_item(page)).startswith("failed: ")
    assert time.monotonic() - began < 15


async def test_the_name_has_to_end_in_the_name_of_the_item(page: Any) -> None:
    await page.set_content(HEAD + rows(LINE) + SAYS)
    for other in ("Home loan", "loan"):  # one that is there, and one that is not the whole of the row's name
        said = await _step_in_the_item(page, {**TARGET, "within": {"role": "listitem", "name": other}})
        assert said.startswith("failed: ") and await _log(page) == "nothing", other


async def test_a_button_of_the_whole_name_in_the_item_is_the_one_meant_however_late(page: Any) -> None:
    await page.set_content(HEAD + rows(LINE) + SAYS)
    await page.evaluate("() => { setTimeout(() => document.querySelector('li button').setAttribute('aria-label', 'Edit Car loan'), 700); }")
    assert await _step_in_the_item(page, seconds=5.0) == "" and await _log(page) == "Car loan 1"


# -- the check ---------------------------------------------------------------------------------------------------------

# The names of the buttons, or only a total, come by themselves. No button does anything.
_BY_ITSELF = """<div id="late"></div><script>setTimeout(() => {
  if (NAMES) document.querySelectorAll("li").forEach((row) => row.querySelector("button").setAttribute("aria-label", "Edit " + row.querySelector("b").textContent));
  document.getElementById("late").innerHTML = '<p data-testid="form">2 loans, $95,000</p>';
}, 1200);</script>"""
_OPENS = """<script>document.addEventListener("click", () => document.body.insertAdjacentHTML("beforeend", '<p data-testid="form">Edit the loan</p>'));</script>"""
PAGES = {
    "rows": rows(LINE) + SAYS,
    "opens": rows(LINE) + _OPENS,
    "names": rows(LINE) + _BY_ITSELF.replace("NAMES", "true"),
    "total": rows(LINE) + _BY_ITSELF.replace("NAMES", "false"),
    "disabled": rows(LINE.replace("<button ", "<button disabled ")) + SAYS,
}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    for name, body in {**PAGES, "index": ""}.items():
        (site / f"{name}.html").write_text(f"{HEAD}{body}</body></html>", encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def _checked(url: str, page: str, *expect: dict[str, Any], first: float = 0.4, target: dict[str, Any] = TARGET) -> CheckResult:
    check = {"steps": [{"action": "goto", "value": f"/{page}.html"}, {"action": "click", "target": target}], "expect": list(expect)}
    runner = CheckRunner(expect_timeout=first, replay_failed=False, settle_ms=50)
    [result] = await runner.run(url, [("one", Check.model_validate(check))])
    return result


CHANGED = {"kind": "text", "target": {"test_id": "form"}, "changed": True}


async def test_the_result_says_what_was_pressed_and_an_expectation_of_that_name_means_it_too(app_url: str) -> None:
    said = 'the button "Edit" in the row "Car loan" was used'
    log = {"kind": "text", "target": {"test_id": "log"}}
    right = await _checked(app_url, "rows", {**log, "equals": "Car loan 1"}, {"kind": "visible", "target": TARGET}, first=2.0)
    assert right.passed and said in right.summary(), right.summary()
    wrong = await _checked(app_url, "rows", {**log, "equals": "Home loan 1"}, {"kind": "hidden", "target": TARGET})
    assert not wrong.blocked and said in wrong.failure_report() and [o.passed for o in wrong.outcomes] == [False, False]
    masked = right.masked(lambda text: re.sub("Car loan", "[masked]", text))
    assert "Car loan" not in "".join(masked.used_instead) and masked.used_instead


async def test_a_check_that_names_the_item_too_presses_it_and_says_so(app_url: str) -> None:
    log = {"kind": "text", "target": {"test_id": "log"}, "equals": "Car loan 1"}
    result = await _checked(app_url, "rows", log, first=2.0, target=IN_THE_ITEM)
    assert result.passed and 'the button "Edit" in the row "Car loan" was used' in result.summary(), result.summary()


async def test_one_that_cannot_be_pressed_fails_as_one_of_the_whole_name_would(app_url: str) -> None:
    result = await _checked(app_url, "disabled", {"kind": "visible", "target": {"text": "Car loan"}})
    assert not result.blocked and [o.actual for o in result.outcomes] == ["the element is disabled"], result.summary()
    assert 'the button "Edit" in the row "Car loan" was used' in result.failure_report()


async def test_what_the_press_brings_up_is_a_change(app_url: str) -> None:
    result = await _checked(app_url, "opens", CHANGED, first=2.0)
    assert result.passed and result.used_instead, result.summary()


@pytest.mark.parametrize("page", ["names", "total"])
async def test_what_comes_by_itself_before_the_press_is_no_change(app_url: str, page: str) -> None:
    """The text to compare with is read when the wait for the whole name is over, not when the row is there: "Edit" is dead."""
    result = await _checked(app_url, page, CHANGED)
    assert not result.passed and not result.failed_step, result.summary()
    assert bool(result.used_instead) == (page == "total")


async def test_an_agent_that_presses_it_is_told(app_url: str, tmp_path: Path) -> None:
    async with BrowserSession(app_url, run_dir=tmp_path / "run") as session:
        tools = {tool.name: tool for tool in session.tools()}
        await tools["goto"].ainvoke({"path": "/rows.html"})
        said = str(await tools["click"].ainvoke({"target": TARGET}))
    assert said.startswith("ok: click") and 'the button "Edit" in the row "Car loan" was used' in said


# -- what a check expects of the button that its step pressed ---------------------------------------------------------
#
# Seen in a live draft: a step presses "Record payment Car loan", and then that button is expected to be gone. The step is read as the
# "Record payment" in the row "Car loan". The expectation was not, and held while the button was still there: nothing is called that.

PAY = {"role": "button", "name": "Record payment Car loan"}
ENDS = {"kind": "hidden", "target": PAY}, {"kind": "count", "target": PAY, "max": 0}
_LOANS = """<script>
const key = location.pathname, list = document.getElementById("list");
let loans = JSON.parse(sessionStorage.getItem(key)) || ["Car loan", "Home loan", "Boat loan"].slice(0, COUNT).map((name) => ({ name, paid: false }));
function draw() {
  list.innerHTML = loans.map(({ name, paid }, i) => `ROW`).join("");
  for (const button of list.querySelectorAll("[data-i]")) button.onclick = () => { const i = +button.dataset.i; PRESS; sessionStorage.setItem(key, JSON.stringify(loans)); draw(); };
}
draw();
</script>"""
_ROW = {
    "div": "<div class=row><p class=name>${name}</p><p class=small>$5,000</p>${paid ? '<p class=ok>Paid off</p>' : ''}${SHOWN ? `BUTTON` : ''}</div>",
    "li": "<li><b>${name}</b> <i>$5,000</i> ${paid ? '<em>Paid off</em>' : ''} ${SHOWN ? `BUTTON` : ''}</li>",
}
_PLAIN_BUTTON = "<button data-i=${i}>Record payment</button>"
_NAMED_BUTTON = '<button data-i=${i} aria-label="Record payment ${name}">Record payment</button>'


def loans(tag: str = "div", shown: str = "!paid", press: str = "loans[i].paid = true", button: str = _PLAIN_BUTTON, title: str = "<h2>Saved loans</h2>", count: int = 2) -> str:
    row = _ROW[tag].replace("SHOWN", shown).replace("BUTTON", button)
    return f"{HEAD}<h1>Profile</h1>{title}<div id=list></div>" + _LOANS.replace("ROW", row).replace("PRESS", press).replace("COUNT", str(count)) + "</body></html>"


async def _paid(tmp_path: Path, html: str, *expect: dict[str, Any], target: dict[str, Any] = PAY, again: bool = False) -> CheckResult:
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    go = {"action": "goto", "value": "/index.html"}
    check = Check.model_validate({"steps": [go, {"action": "click", "target": target}, *([go] if again else [])], "expect": list(expect)})
    with StaticAppServer(tmp_path) as server:
        [result] = await CheckRunner(action_timeout=1.5, expect_timeout=0.8, replay_failed=False, settle_ms=50).run(server.url, [("one", check)])
    assert not result.failed_step, result.summary()
    return result


@pytest.mark.parametrize("again", [False, True], ids=["at once", "after a reload"])
@pytest.mark.parametrize("tag", ["div", "li"])
async def test_the_button_that_a_step_pressed_is_gone_only_when_its_row_has_none(tmp_path: Path, tag: str, again: bool) -> None:
    for gone in ENDS:
        right = await _paid(tmp_path, loans(tag), gone, again=again)
        assert right.passed, right.summary()
        stays = await _paid(tmp_path, loans(tag, shown="true"), gone, again=again)
        assert not stays.passed, stays.summary()
        other = await _paid(tmp_path, loans(tag, press="loans[1 - i].paid = true"), gone, again=again)
        assert not other.passed, other.summary()


async def test_one_that_plainly_is_still_there_is_the_apps_fault(tmp_path: Path) -> None:
    result = await _paid(tmp_path, loans(shown="true"), ENDS[0])
    assert not result.passed and not result.in_doubt(), result.summary()


async def test_an_app_that_gives_the_button_the_whole_name_is_judged_by_it(tmp_path: Path) -> None:
    for gone in ENDS:
        right = await _paid(tmp_path, loans(button=_NAMED_BUTTON), gone)
        assert right.passed and not right.used_instead, right.summary()
        stays = await _paid(tmp_path, loans(button=_NAMED_BUTTON, shown="true"), gone)
        assert not stays.passed and not stays.in_doubt(), stays.summary()


async def test_a_row_that_was_deleted_has_no_button(tmp_path: Path) -> None:
    for tag, count in (("li", 1), ("li", 3), ("div", 3)):
        for gone in ENDS:
            right = await _paid(tmp_path, loans(tag, press="loans.splice(i, 1)", count=count), gone)
            assert right.passed, right.summary()
    wrong = await _paid(tmp_path, loans(press="loans.splice(1 - i, 1)", count=3), ENDS[0])
    assert not wrong.passed, wrong.summary()


async def test_without_a_heading_the_button_is_not_told_to_be_gone(tmp_path: Path) -> None:
    for gone in ENDS:
        stays = await _paid(tmp_path, loans(shown="true", title="").replace("<h1>Profile</h1>", ""), gone)
        assert not stays.passed, stays.summary()


async def test_the_step_and_the_expectation_may_both_name_the_item(tmp_path: Path) -> None:
    for within in ({"role": "listitem", "name": "Car loan"}, {"role": "item", "name": "Car loan", "under": "Saved loans"}):
        target = {**PAY, "within": within}
        for gone in ({"kind": "hidden", "target": target}, {"kind": "count", "target": PAY, "within": within, "max": 0}):
            right = await _paid(tmp_path, loans("li"), gone, target=target)
            assert right.passed, right.summary()
            stays = await _paid(tmp_path, loans("li", shown="true"), gone, target=target)
            assert not stays.passed, stays.summary()


async def test_an_item_under_another_heading_is_another_row(tmp_path: Path) -> None:
    """"Car loan" under "Paid loans" still has its button, and the one that was pressed has not."""
    paid = "<h2>Paid loans</h2><ul><li><b>Car loan</b> <i>$0</i> <button>Record payment</button></li><li><b>Home loan</b> <i>$0</i></li></ul>"
    html = loans("li").replace("<div id=list></div>", "<ul id=list></ul>" + paid)
    saved = {"role": "item", "name": "Car loan", "under": "Saved loans"}
    for under, passes in (("Saved loans", True), ("Paid loans", False)):
        for gone in ({"kind": "hidden", "target": {**PAY, "within": {**saved, "under": under}}}, {"kind": "count", "target": PAY, "within": {**saved, "under": under}, "max": 0}):
            result = await _paid(tmp_path, html, gone, target={**PAY, "within": saved})
            assert result.passed is passes, result.summary()


async def test_an_item_that_says_all_in_one_text_is_read_by_the_role_it_has(tmp_path: Path) -> None:
    """A line "Car loan: 4%" is no row by the rule of the rows, so the item is found as the step says it."""
    within = {"role": "listitem", "name": "Car loan"}
    target, button = {**PAY, "within": within}, "`<li>${name}: 4% ${SHOWN ? `BUTTON` : ''}</li>`"
    made = button.replace("BUTTON", _PLAIN_BUTTON)

    def one_text(shown: str, press: str, draw: str = "") -> str:
        html = loans("li", press=press, count=3)
        begin, end = html.index("`<li>"), html.index("</li>`") + len("</li>`")
        return (html[:begin] + made.replace("SHOWN", shown) + html[end:]).replace("function draw() {", "function draw() { " + draw)

    loading = 'if (loans.some((loan) => loan.paid)) { list.innerHTML = "<p>Loading...</p><button disabled>Record payment</button>"; return; }'
    for gone in ({"kind": "hidden", "target": target}, {"kind": "count", "target": PAY, "max": 0}):
        for html, passes in (
            (one_text("!paid", "loans[i].paid = true"), True), (one_text("true", "loans[i].paid = true"), False),
            (one_text("true", "loans.splice(i, 1)"), True), (one_text("true", "loans[i].paid = true", loading), False),
        ):  # fmt: skip
            result = await _paid(tmp_path, html, gone, target=target)
            assert result.passed is passes, result.summary()


async def test_it_is_still_seen_when_that_is_sure(tmp_path: Path) -> None:
    seen = {"kind": "visible", "target": PAY}
    assert (await _paid(tmp_path, loans(shown="true"), seen)).passed
    gone = await _paid(tmp_path, loans(), seen)
    assert not gone.passed and not gone.in_doubt(), gone.summary()


async def test_another_button_that_no_step_pressed_goes_by_its_name_as_before(tmp_path: Path) -> None:
    result = await _paid(tmp_path, loans(), {"kind": "hidden", "target": {"role": "button", "name": "Record payment Home loan"}})
    assert result.passed, result.summary()


# -- what a second review found: right apps that failed, and wrong ones that passed ------------------------------------------


def drawn(html: str, before: str) -> str:
    """``html`` of :func:`loans`, which does ``before`` each time it draws its list."""
    return html.replace("function draw() {", "function draw() { " + before)


_COUNTS = {
    "in brackets": "`Saved loans (${open})`",
    "in a badge": "`Saved loans <span>${open}</span>`",
    "before the word": "`${open} loans`",
}


@pytest.mark.parametrize("tag", ["div", "li"])
@pytest.mark.parametrize("where", _COUNTS)
async def test_a_heading_that_counts_its_rows_is_the_same_after_the_press(tmp_path: Path, where: str, tag: str) -> None:
    title = f"const open = loans.filter((loan) => !loan.paid).length; document.querySelector('h2').innerHTML = {_COUNTS[where]};"
    for press in ("loans[i].paid = true", "loans.splice(i, 1)"):
        right = await _paid(tmp_path, drawn(loans(tag, press=press, count=3), title), ENDS[0])
        assert right.passed, right.summary()
    stays = await _paid(tmp_path, drawn(loans(tag, shown="true", count=3), title), ENDS[0])
    assert not stays.passed, stays.summary()
    other = await _paid(tmp_path, drawn(loans(tag, press="loans[1 - i].paid = true", count=3), title), ENDS[0])
    assert not other.passed, other.summary()


async def test_a_number_that_is_no_count_stays_in_the_heading(tmp_path: Path) -> None:
    """After the press the page has the next week, where the loans of the same names are others."""
    week = "document.querySelector('h2').textContent = loans.some((loan) => loan.paid) ? 'Week 8' : 'Week 7';"
    result = await _paid(tmp_path, drawn(loans(count=3), week), ENDS[0])
    assert not result.passed and result.in_doubt(), result.summary()


async def test_the_button_is_looked_for_by_the_whole_name_it_was_pressed_by(tmp_path: Path) -> None:
    again = _PLAIN_BUTTON.replace(">Record payment<", ">${paid ? 'Record payment again' : 'Record payment'}<")
    for gone in ENDS:
        for tag in ("div", "li"):
            renamed = await _paid(tmp_path, loans(tag, shown="true", button=again), gone)
            assert renamed.passed, renamed.summary()
        later = "<button>Record payment later</button>"
        right = await _paid(tmp_path, loans(shown="true", button="${paid ? '' : '" + _PLAIN_BUTTON.replace("${i}", "' + i + '") + "'}" + later), gone)
        assert right.passed, right.summary()
        stays = await _paid(tmp_path, loans(shown="true", button=_PLAIN_BUTTON + later), gone)
        assert not stays.passed and not stays.in_doubt(), stays.summary()


@pytest.mark.parametrize("at", [1, 2])
async def test_the_row_need_not_be_the_first_of_its_list(tmp_path: Path, at: int) -> None:
    def second(**more: Any) -> str:
        names = ["Home loan", "Boat loan"]
        names.insert(at, "Car loan")
        return loans(count=3, **more).replace('["Car loan", "Home loan", "Boat loan"]', str(names))

    for gone in ENDS:
        right = await _paid(tmp_path, second(), gone)
        assert right.passed, right.summary()
        stays = await _paid(tmp_path, second(shown="true"), gone)
        assert not stays.passed and not stays.in_doubt(), stays.summary()
        other = await _paid(tmp_path, second(press="loans[0].paid = true"), gone)
        assert not other.passed, other.summary()


def _moved(tag: str, button: str, count: int) -> str:
    """The paid loan goes to a list of its own, and ``button`` is in its row there."""
    html = loans(tag, press="moved.push(loans.splice(i, 1)[0])", count=count).replace("let loans", "const moved = []; let loans")
    row = f"<div class=row><div><p class=name>${{name}}</p><p>Paid off</p></div>{button}</div>"
    return drawn(html.replace("<div id=list></div>", "<div id=list></div><h2>Paid loans</h2><div id=paid></div>"), f"document.getElementById('paid').innerHTML = moved.map(({{ name }}) => `{row}`).join('');")


@pytest.mark.parametrize("tag", ["div", "li"])
async def test_a_button_that_went_with_its_row_to_another_list_is_not_gone(tmp_path: Path, tag: str) -> None:
    for gone in ENDS:
        wrong = await _paid(tmp_path, _moved(tag, "<button>Record payment</button>", 3), gone)
        assert not wrong.passed and wrong.in_doubt(), wrong.summary()
        for count in (2, 3):
            right = await _paid(tmp_path, _moved(tag, "", count), gone)
            assert right.passed, right.summary()


@pytest.mark.parametrize("tag", ["div", "li"])
@pytest.mark.parametrize("now", ["${name} (paid)", "✓ ${name}", "${name}:"])
async def test_a_row_that_went_with_its_button_may_be_called_a_little_differently_there(tmp_path: Path, tag: str, now: str) -> None:
    wrong = await _paid(tmp_path, _moved(tag, "<button>Record payment</button>", 3).replace("<p class=name>${name}</p><p>Paid off</p>", f"<p>{now}</p>"), ENDS[0])
    assert not wrong.passed and wrong.in_doubt(), wrong.summary()
    right = await _paid(tmp_path, _moved(tag, "", 3).replace("<p class=name>${name}</p><p>Paid off</p>", f"<p>{now}</p>"), ENDS[0])
    assert right.passed, right.summary()


async def test_another_row_is_told_by_its_whole_name(tmp_path: Path) -> None:
    """ "Car" is no row that "Cargo" is in, and the row "Car loan 2" is not "Car loan", which is gone."""
    beside = "<button>Delete ${name}</button><button>Record payment</button>"
    wrong = await _paid(tmp_path, _moved("div", beside, 3).replace('"Home loan"', '"Car"').replace('"Boat loan"', '"Loan"'), ENDS[0])
    assert not wrong.passed and wrong.in_doubt(), wrong.summary()
    for tag in ("div", "li"):
        right = await _paid(tmp_path, loans(tag, press="loans.splice(i, 1)", count=3).replace('"Home loan"', '"Car loan 2"'), ENDS[0])
        assert right.passed, right.summary()


async def test_on_a_page_without_that_list_the_same_button_may_be_of_something_else(tmp_path: Path) -> None:
    (tmp_path / "bills.html").write_text(f"{HEAD}<h1>Bills</h1><p>Water</p><button>Record payment</button></body></html>", encoding="utf-8")
    html = loans(press="loans[i].paid = true; location = 'bills.html'")
    for gone in ENDS:
        result = await _paid(tmp_path, html, gone)
        assert not result.passed and result.in_doubt(), result.summary()


async def test_a_button_of_the_whole_name_that_nobody_sees_is_not_the_one_that_is_meant(tmp_path: Path) -> None:
    dialog = "document.body.insertAdjacentHTML('beforeend', '<div style=\"display: none\"><button>Record payment Car loan</button></div>')"
    wrong = await _paid(tmp_path, loans(shown="true", press=dialog), ENDS[0])
    assert not wrong.passed, wrong.summary()
    right = await _paid(tmp_path, loans(press="loans[i].paid = true; " + dialog), ENDS[0])
    assert right.passed, right.summary()
