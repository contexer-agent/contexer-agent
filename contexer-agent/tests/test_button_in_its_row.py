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


async def test_the_result_says_what_was_pressed_and_an_expectation_goes_by_the_whole_name(app_url: str) -> None:
    said = 'the button "Edit" in the row "Car loan" was used'
    log = {"kind": "text", "target": {"test_id": "log"}}
    right = await _checked(app_url, "rows", {**log, "equals": "Car loan 1"}, {"kind": "hidden", "target": TARGET}, first=2.0)
    assert right.passed and said in right.summary(), right.summary()
    wrong = await _checked(app_url, "rows", {**log, "equals": "Home loan 1"}, {"kind": "visible", "target": TARGET})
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
