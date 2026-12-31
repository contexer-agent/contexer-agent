"""A step finds the element its target is ``within`` again when the page draws that element anew while it waits (#372).

Seen on a live run: "Save" sent the amount, and the page showed its row again when the app had answered. The next
step, ``click button "Edit"`` within ``text "Car loan"``, had looked the row up while the form still stood there, and
waited in it until its time was over. The check said that a button was not there which everybody could see.

The other half of these tests is what the second look must not do: act twice, or act in another row.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, Expectation, Step
from contexer.verification.runner import CheckRunner, ScopeNotOne, describe_failed_action, short_error
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

HEAD = '<!doctype html><html><head><meta charset="utf-8"><title>Loans</title><link rel="icon" href="data:,"></head><body>'
# The page of the live run, made small. While the form is open "Car loan" is a text of its own; the row that comes
# back when the app has answered holds it beside a button.
LOANS = (
    HEAD
    + """<main><div id="row"></div></main><script>
const row = document.getElementById("row"), wait = +(new URLSearchParams(location.search).get("d") || 0);
let amount = 8000;
function view() {
  row.innerHTML = "<div>Car loan<span><button>Edit</button></span></div><p>Balance $" + amount + "</p>";
  row.querySelector("button").onclick = form;
}
function form() {
  row.innerHTML = "<p>Car loan</p><label>Loan amount <input></label><button>Save</button>";
  row.querySelector("input").value = amount;
  row.querySelector("button").onclick = () => {
    const typed = row.querySelector("input").value;
    setTimeout(() => { amount = typed; view(); }, wait);
  };
}
view();
</script></body></html>"""
)

# One row the tests draw as they need it. `did` is everything the page was made to do, in order.
ROW = (
    HEAD
    + """<main id="list"><div id="row"></div></main><input type="file" id="pick" hidden onchange="did.push(this.files[0].name)">
<script>
window.did = [];
const row = document.getElementById("row"), list = document.getElementById("list");
const saving = (inner = "") => { row.innerHTML = "<p>Car loan</p>" + inner; };
const draw = (inner) => { row.innerHTML = "<div>Car loan<span>" + inner + "</span></div>"; };
</script></body></html>"""
)
CAR = {"text": "Car loan"}
EDIT = {"role": "button", "name": "Edit", "within": CAR}
BUTTON = "<button onclick=\\\"did.push('click')\\\">Edit</button>"
SLOW = 5.0  # seconds: the most a step with 1.5 s takes, when the browser stalls


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "march.csv").write_bytes(b"day,amount\n")
    return root


@pytest.fixture
def runner(project: Path) -> CheckRunner:
    """With plenty of time: what takes effect ends when it does, also on a computer so busy that the browser stalls for
    two seconds. A step that is to fail has less of it (``failed``)."""
    return CheckRunner(action_timeout=10.0, expect_timeout=3.0, replay_failed=False, project_root=project)


@pytest.fixture
async def page() -> AsyncIterator[Any]:
    async with chromium() as browser:  # as the product starts it: with the engines the runner asks (rows.py, says.py)
        opened = await browser.new_page()
        await opened.set_content(ROW)
        yield opened


def step(action: str, target: dict[str, Any], value: str | None = None) -> Step:
    return Step.model_validate({"action": action, "target": target, "value": value})


async def later(page: Any, ms: int, script: str) -> None:
    """``script`` runs in the page ``ms`` after now, whatever the step does meanwhile."""
    await page.evaluate("([ms, script]) => { setTimeout(() => (0, eval)(script), ms); }", [ms, script])


async def did(page: Any) -> list[Any]:
    await page.wait_for_timeout(100)  # what a second action would still set off
    return await page.evaluate("window.did")


async def failed(runner: CheckRunner, page: Any, done: Step, *, seconds: float = 1.5) -> tuple[Exception, float]:
    """What a step that has ``seconds`` fails with, and after how long."""
    runner.action_timeout = seconds
    started = time.monotonic()
    with pytest.raises(Exception) as caught:  # noqa: PT011 - each test says which one it is
        await runner.perform(page, done, "http://127.0.0.1")
    return caught.value, time.monotonic() - started


def items(*said: str, row: str = "<li>{said} {button}</li>") -> str:
    """Rows with a button in them, so that no row is called exactly its name. What a button does says whose it is."""
    button = "<button onclick=\"did.push(this.parentNode.textContent.replace('Edit', '').trim())\">Edit</button>"
    return "".join(row.format(said=one, button=button) for one in said)


def between_looks(monkeypatch: pytest.MonkeyPatch, page: Any = None, script: str | None = None) -> None:
    """``script`` runs in the page when a step has looked once for its target, all of the look, and found nothing to act on.

    The step's time counts from there: a look that took two seconds, on a busy computer, would leave none for a second
    one. ``page`` is None for the page a whole check opens."""
    looked = runner_module._Looks.look
    looks = 0

    async def look(step_s: Any, shown: Any, **kwargs: Any) -> Any:
        nonlocal looks
        looks += 1
        if looks == 2 and script is not None:
            await (page or shown).evaluate(script)
        try:
            return await looked(step_s, shown, **kwargs)
        finally:
            if looks == 1:
                step_s.ends = time.monotonic() + step_s.timeout / 1000

    monkeypatch.setattr(runner_module._Looks, "look", look)


def after_the_first_look(monkeypatch: pytest.MonkeyPatch, page: Any, script: str) -> None:
    """``script`` runs in the page as soon as something was looked up in it once, in the middle of a step's first look.

    ``page`` and the step's time as for ``between_looks``."""
    between_looks(monkeypatch)
    looked = runner_module._within
    looks = 0

    async def within(*args: Any, **kwargs: Any) -> Any:
        nonlocal looks
        looks += 1
        seen = await looked(*args, **kwargs)
        if looks == 1:
            await (page or args[0]).evaluate(script)
        return seen

    monkeypatch.setattr(runner_module, "_within", within)


# -- the row comes back while the step waits -------------------------------------------------------


@pytest.mark.parametrize("answers_after", [0, 60, 400])
async def test_the_live_run_s_check_passes_whenever_the_app_answers(tmp_path: Path, runner: CheckRunner, answers_after: int) -> None:
    (tmp_path / "index.html").write_text(LOANS, encoding="utf-8")
    check = Check.model_validate(
        {
            "steps": [
                {"action": "goto", "value": f"/?d={answers_after}"},
                {"action": "click", "target": EDIT},
                {"action": "fill", "target": {"label": "Loan amount"}, "value": "9123"},
                {"action": "click", "target": {"role": "button", "name": "Save"}},
                {"action": "click", "target": EDIT},
            ],
            "expect": [{"kind": "value", "target": {"label": "Loan amount"}, "equals": "9123"}],
        }
    )
    with StaticAppServer(tmp_path) as server:
        [result] = await runner.run(server.url, [("edit-again", check)])
    assert result.passed, result.failure_report()


ACTIONS = {
    "click": ("<button onclick=\"did.push('click')\">Edit</button>", {"role": "button", "name": "Edit"}, None, "click"),
    "fill": ('<label>Amount <input oninput="did.push(this.value)"></label>', {"label": "Amount"}, "9123", "9123"),
    "press": ('<label>Amount <input onkeydown="did.push(event.key)"></label>', {"label": "Amount"}, "Enter", "Enter"),
    "select": (
        '<label>Kind <select onchange="did.push(this.value)"><option>fixed</option><option>variable</option></select></label>',
        {"label": "Kind"},
        "variable",
        "variable",
    ),
    "check": ('<label><input type="checkbox" onchange="did.push(this.checked)"> Paid</label>', {"label": "Paid"}, None, True),
    "uncheck": ('<label><input type="checkbox" checked onchange="did.push(this.checked)"> Paid</label>', {"label": "Paid"}, None, False),
    "hover": ("<button onmouseenter=\"did.push('hover')\">Edit</button>", {"role": "button", "name": "Edit"}, None, "hover"),
    "upload": ('<label>Statement <input type="file" onchange="did.push(this.files[0].name)"></label>', {"label": "Statement"}, "march.csv", "march.csv"),
}


@pytest.mark.parametrize("action", list(ACTIONS))
async def test_every_step_that_takes_a_target_finds_the_row_that_was_drawn_anew(runner: CheckRunner, page: Any, action: str) -> None:
    inner, target, value, seen = ACTIONS[action]
    await page.evaluate("saving()")
    await page.evaluate("([ms, inner]) => { setTimeout(() => draw(inner), ms); }", [300, inner])
    await runner.perform(page, step(action, {**target, "within": CAR}, value), "http://127.0.0.1")
    assert await did(page) == [seen]


async def test_an_upload_through_a_button_finds_the_row_too_and_opens_one_file_chooser(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("saving()")
    await later(page, 300, "draw('<button onclick=\"did.push(1); pick.click()\">Attach</button>')")
    target = {"role": "button", "name": "Attach", "within": CAR}
    await runner.perform(page, step("upload", target, "march.csv"), "http://127.0.0.1")
    assert await did(page) == [1, "march.csv"]


async def test_a_disabled_control_whose_row_is_drawn_anew_is_used_once_it_can_be(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("saving('<button disabled>Edit</button>')")
    await later(page, 300, f'draw("{BUTTON}")')
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["click"]


async def test_a_covered_control_whose_row_is_drawn_anew_is_used_once_the_cover_is_gone(runner: CheckRunner, page: Any) -> None:
    cover = '<div id="cover" style="position:fixed;inset:0;background:#fff8"></div>'
    await page.evaluate("saving('<button onclick=\"did.push(0)\">Edit</button>')")
    await page.evaluate("(cover) => document.body.insertAdjacentHTML('beforeend', cover)", cover)
    await later(page, 300, f'draw("{BUTTON}")')
    await later(page, 600, "document.getElementById('cover').remove()")
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["click"]


async def test_a_row_the_page_uses_again_for_another_item_is_not_acted_in(runner: CheckRunner, page: Any) -> None:
    """A list that keeps its elements by position: the row that was "Car loan" is "Boat loan" once the data is back."""
    row = '<li><b></b><button disabled onclick="did.push(this.parentElement.firstChild.textContent)">Edit</button></li>'
    await page.evaluate("(row) => { list.innerHTML = '<ul>' + row + row + '</ul>'; }", row)
    names = "(a, b, off) => document.querySelectorAll('li').forEach((li, i) => { li.firstChild.textContent = [a, b][i]; li.lastChild.disabled = off; })"
    await page.evaluate(f"({names})('Car loan', 'Boat loan', true)")
    await later(page, 300, f"({names})('Boat loan', 'Car loan', false)")
    target = {"role": "button", "name": "Edit", "within": {"role": "listitem", "name": "Car loan"}}
    await runner.perform(page, step("click", target), "http://127.0.0.1")
    assert await did(page) == ["Car loan"]


async def test_a_page_that_is_loaded_again_under_the_step_is_waited_for(tmp_path: Path, runner: CheckRunner) -> None:
    """A form that is posted: the whole page goes, and the looks fall on a page that is on its way."""
    script = (
        "<script>const back = sessionStorage.getItem('saved');"
        "document.querySelector('main').innerHTML = back ? '<div>Car loan<span><button>Edit</button></span></div>' : '<p>Car loan</p><button>Save</button>';"
        "document.querySelector('button').onclick = () => { if (back) { document.querySelector('output').textContent = 'open'; return; }"
        " sessionStorage.setItem('saved', '1'); setTimeout(() => location.reload(), 250); };</script>"
    )
    (tmp_path / "index.html").write_text(HEAD + "<main></main><output data-testid=form></output>" + script + "</body></html>", encoding="utf-8")
    check = Check.model_validate(
        {
            "steps": [{"action": "click", "target": {"role": "button", "name": "Save"}}, {"action": "click", "target": EDIT}],
            "expect": [{"kind": "text", "target": {"test_id": "form"}, "equals": "open"}],
        }
    )
    with StaticAppServer(tmp_path) as server:
        [result] = await runner.run(server.url, [("reload", check)])
    assert result.passed, result.failure_report()


async def test_a_row_and_then_its_control_that_come_late_have_the_time_they_had(runner: CheckRunner, page: Any) -> None:
    """A cold dev server: the row is there after most of a step's time, its button after more of it. That passed."""
    runner.action_timeout = 8.0  # with three seconds and more to spare at both, for a browser that stalls
    await later(page, 4800, "list.innerHTML = '<section aria-label=Loans></section>'")
    await later(page, 8800, f'document.querySelector("section").innerHTML = "{BUTTON}"')
    await runner.perform(page, step("click", {"role": "button", "name": "Edit", "within": {"role": "region", "name": "Loans"}}), "http://127.0.0.1")
    assert await did(page) == ["click"]


# -- the reason stays the one that helps ------------------------------------------------------------


async def test_a_row_that_is_gone_for_good_is_what_the_step_says(tmp_path: Path, runner: CheckRunner) -> None:
    script = "<script>setTimeout(() => { document.querySelector('main').innerHTML = '<div>Home loan<span><button>Edit</button></span></div>'; }, 700)</script>"
    (tmp_path / "index.html").write_text(HEAD + "<main><p>Car loan</p><button disabled>Edit</button></main>" + script + "</body></html>", encoding="utf-8")
    check = Check.model_validate({"steps": [{"action": "click", "target": EDIT}], "expect": [{"kind": "visible", "target": {"label": "Loan amount"}}]})
    with StaticAppServer(tmp_path) as server:
        runner.action_timeout = 3.0
        [result] = await runner.run(server.url, [("gone", check)])
    assert not result.passed and result.blocked
    assert result.failed_step == "step 1 'click button \"Edit\" in text \"Car loan\"' (no text \"Car loan\" on the page to look in)"
    assert result.missing_target == 'text "Car loan"'


async def test_a_row_that_is_there_twice_for_good_is_refused_with_the_reason_it_had(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("saving()")
    await later(page, 200, f'draw("{BUTTON}"); row.innerHTML += row.innerHTML')
    exc, took = await failed(runner, page, step("click", EDIT), seconds=12.0)  # refused after a third of it, far from when it is over
    assert isinstance(exc, ScopeNotOne) and not exc.missing
    assert str(exc) == 'text "Car loan" matched 2 elements on the page; "within" has to name one'
    assert await did(page) == [] and took < 10.0


@pytest.mark.parametrize(
    "passing",
    [
        "<div role=dialog class=gone><h2>Edit Car loan</h2><button>Save</button></div>",
        "<div><span class=gone>Car loan $8000 was saved</span></div>",
        "<p role=status class=gone>Car loan $8000 was saved</p>",
    ],
    ids=["a dialog", "a message in its own place", "a message beside the row"],
)
async def test_what_names_the_row_and_is_no_row_of_its_list_comes_and_goes(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch, passing: str
) -> None:
    """For a moment two elements hold the name. A step that began then failed at once."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", passing + items("Car loan $8000", row="<p>{said} {button}</p>"))
    after_the_first_look(monkeypatch, page, "document.querySelector('.gone').remove()")
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["Car loan $8000"]


@pytest.mark.parametrize(
    ("drawn", "says"),
    [
        ("saving('<i>Nothing to edit</i>')", "Locator.click: Timeout 1500ms exceeded."),
        ("saving('<button disabled>Edit</button>'); list.replaceChildren(...row.childNodes)", "Locator.click: Timeout 1500ms exceeded."),
    ],
)
async def test_the_words_of_a_step_whose_time_ran_out_are_the_driver_s(runner: CheckRunner, page: Any, drawn: str, says: str) -> None:
    await page.evaluate(drawn)
    exc, took = await failed(runner, page, step("click", {"role": "button", "name": "Edit", "within": {"css": "main"}}))
    assert short_error(exc) == says
    assert 1.4 < took < SLOW


async def test_a_control_that_stays_disabled_or_covered_says_so(tmp_path: Path, runner: CheckRunner) -> None:
    (tmp_path / "index.html").write_text(
        HEAD + '<section aria-label="Off"><button disabled>Edit</button></section><section aria-label="Under"><button>Edit</button></section>'
        '<div style="position:fixed;inset:0"></div></body></html>',
        encoding="utf-8",
    )
    expect = [{"kind": "visible", "target": {"label": "Loan amount"}}]
    checks = [
        (name, Check.model_validate({"steps": [{"action": "click", "target": {"role": "button", "name": "Edit", "within": {"role": "region", "name": name}}}], "expect": expect}))
        for name in ("Off", "Under")
    ]
    with StaticAppServer(tmp_path) as server:
        runner.action_timeout = 1.5
        off, under = await runner.run(server.url, checks)
    assert off.outcomes[0].actual == "the element is disabled" and not off.blocked
    assert under.outcomes[0].actual == "another element of the page covered it" and not under.blocked


async def test_a_wrong_kind_of_element_is_said_at_once_and_in_the_words_it_had(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("draw('<button>Edit</button>')")
    alone, _took = await failed(runner, page, step("fill", {"role": "button", "name": "Edit"}, "9123"), seconds=10.0)
    exc, took = await failed(runner, page, step("fill", EDIT, "9123"), seconds=10.0)  # so that at once is far from when it is over
    said, said_alone = (short_error(one).partition(".")[2] for one in (exc, alone))  # after "Locator." or "ElementHandle."
    assert said == said_alone and "is not an <input>" in said and took < 5.0


# -- nothing is done twice --------------------------------------------------------------------------


async def test_a_click_whose_page_is_slow_to_open_is_not_made_again(runner: CheckRunner, page: Any) -> None:
    """The time runs out after the click went through: that is no reason to look again and click once more."""
    asked: list[str] = []
    clicks: list[int] = []
    answer = threading.Event()

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name http.server asks for
            asked.append(self.path)
            if self.path == "/loans/1":
                answer.wait(10)
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write((HEAD + "<main><div>Car loan<span><a href='/loans/1' onclick='clicked()'>Open</a></span></div></main></body></html>").encode())
            except OSError:
                pass

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        await page.expose_function("clicked", lambda: clicks.append(1))
        await page.goto(f"http://127.0.0.1:{server.server_port}/")
        exc, took = await failed(runner, page, step("click", {"role": "link", "name": "Open", "within": CAR}))
        await asyncio.sleep(0.5)
    finally:
        answer.set()
        server.shutdown()
        server.server_close()
    assert len(clicks) == 1 and asked.count("/loans/1") == 1
    assert short_error(exc) == "Locator.click: Timeout 1500ms exceeded." and took < SLOW


async def test_a_click_that_keeps_the_page_busy_past_the_time_is_not_made_again(runner: CheckRunner, page: Any) -> None:
    """The click went through and the button is still there to be clicked, so a second look would find it."""
    await page.evaluate("draw('<button>Edit</button>')")
    await page.evaluate(
        "() => { document.querySelector('button').onclick = () => { did.push('click'); const began = Date.now(); while (Date.now() - began < 2000); }; }"
    )
    exc, took = await failed(runner, page, step("click", EDIT))
    await asyncio.sleep(1.0)  # the page is free again, and what was sent to it meanwhile has arrived
    assert await did(page) == ["click"]
    assert short_error(exc) == "Locator.click: Timeout 1500ms exceeded." and took < SLOW


async def test_a_click_that_draws_its_own_row_anew_is_made_once(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("draw('<button>Edit</button>')")
    await page.evaluate(
        "() => { const again = () => { document.querySelector('button').onmousedown = () => did.push('down');"
        " document.querySelector('button').onclick = () => { did.push('click'); draw('<button>Edit</button>'); again(); }; }; again(); }"
    )
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["down", "click"]


# A box the app ticks: a click draws the row at once as it was, and once more when the app has answered.
BOX = """(ticks) => {
  const box = (on) => {
    draw('<input type="checkbox" aria-label="Paid"' + (on ? " checked" : "") + ">");
    document.querySelector("span input").onclick = () => { did.push("click"); box(on); setTimeout(() => box(ticks), 300); };
  };
  box(false);
}"""


# The same for a box in a row and for one on the page (#387).
WHERE = pytest.mark.parametrize("where", [{"within": CAR}, {}], ids=["in a row", "on the page"])


@WHERE
async def test_a_box_that_is_drawn_anew_before_it_is_ticked_is_clicked_once(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    await page.evaluate(BOX, True)
    await runner.perform(page, step("check", {"label": "Paid", **where}), "http://127.0.0.1")
    assert await did(page) == ["click"]
    assert await page.locator("span input").is_checked()


@WHERE
async def test_a_box_the_app_never_ticks_is_clicked_once_and_fails(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    await page.evaluate(BOX, False)
    exc, took = await failed(runner, page, step("check", {"label": "Paid", **where}))
    assert short_error(exc) == "Locator.check: Clicking the checkbox did not change its state" and took < SLOW
    assert await did(page) == ["click"]


@pytest.mark.parametrize(
    ("action", "box"),
    [
        ("check", '<input type="checkbox" checked>'),
        ("check", '<input type="checkbox" checked disabled>'),
        ("check", '<input type="checkbox" checked style="display:none"><i>on</i>'),
        ("check", '<input type="radio" checked disabled>'),
        ("uncheck", '<input type="checkbox" disabled>'),
    ],
    ids=["ticked", "ticked and locked", "ticked and drawn by its label", "chosen and locked", "unticked and locked"],
)
@WHERE
async def test_a_box_that_is_as_wanted_is_left_alone_whether_or_not_it_can_be_clicked(
    runner: CheckRunner, page: Any, action: str, box: str, where: dict[str, Any]
) -> None:
    await page.evaluate("(box) => { draw('<label>' + box + ' Paid</label>'); document.querySelector('label').onclick = () => did.push('click'); }", box)
    started = time.monotonic()
    await runner.perform(page, step(action, {"label": "Paid", **where}), "http://127.0.0.1")
    assert time.monotonic() - started < 5.0
    assert await did(page) == []


@WHERE
@pytest.mark.parametrize("ticked", [True, False])
async def test_a_box_that_waits_for_the_answer_is_read_until_the_time_is_over(runner: CheckRunner, page: Any, ticked: bool, where: dict[str, Any]) -> None:
    """The page holds the box as it was and ticks the same box when the app has answered, or never does."""
    await page.evaluate(
        "(ticked) => { draw('<label><input type=checkbox> Paid</label>'); const box = document.querySelector('input');"
        " box.onclick = (e) => { did.push('click'); e.preventDefault(); setTimeout(() => { box.checked = ticked; }, 400); }; }",
        ticked,
    )
    done = step("check", {"label": "Paid", **where})
    if ticked:
        await runner.perform(page, done, "http://127.0.0.1")
    else:
        exc, took = await failed(runner, page, done)
        assert short_error(exc) == "Locator.check: Clicking the checkbox did not change its state" and 1.4 < took < SLOW
    assert await did(page) == ["click"]


@WHERE
@pytest.mark.parametrize("target", [{"label": "Paid"}, {"text": "Paid"}])
async def test_a_chosen_radio_is_not_clicked_to_unchoose_it(runner: CheckRunner, page: Any, target: dict[str, Any], where: dict[str, Any]) -> None:
    await page.evaluate("draw('<label><input type=radio checked onclick=\"did.push(1)\"> Paid</label>')")
    exc, took = await failed(runner, page, step("uncheck", {**target, **where}), seconds=10.0)
    assert await did(page) == []
    assert "uncheck: Cannot uncheck radio button" in short_error(exc) and took < 5.0


async def test_a_box_that_comes_late_has_the_time_of_the_step(runner: CheckRunner, page: Any) -> None:
    await later(page, 1500, "draw('<label><input type=checkbox onclick=\"did.push(1)\"> Paid</label>')")
    await runner.perform(page, step("check", {"label": "Paid"}), "http://127.0.0.1")
    assert await did(page) == [1]


@WHERE
async def test_a_box_that_goes_away_with_its_click_was_clicked_and_not_read(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    await page.evaluate("draw('<label><input type=checkbox onclick=\"did.push(1); draw(1)\"> Paid</label>')")
    done = step("check", {"label": "Paid", **where})
    exc, took = await failed(runner, page, done, seconds=3.0)
    assert short_error(exc) == "Locator.check: Timeout 3000ms exceeded." and took < SLOW + 1.5 and await did(page) == [1]
    assert await describe_failed_action(page.locator("main"), done, exc) == "clicked it, and after that it could not be read"


# What the click does besides: the name says what the next click does, the box goes with its banner, a dialog hides the page.
RENAMED = "did.push(1); this.setAttribute('aria-label', 'Unselect')"


@WHERE
@pytest.mark.parametrize(
    "box",
    [
        f'<input type=checkbox aria-label=Paid onclick="{RENAMED}">',
        f'<button role=switch aria-checked=false aria-label=Paid onclick="{RENAMED}; this.setAttribute(\'aria-checked\', \'true\')">On</button>',
        '<input type=checkbox aria-label=Paid onclick="did.push(1); this.style.display = \'none\'">',
        '<input type=checkbox aria-label=Paid onclick="did.push(1); document.querySelector(\'main\').setAttribute(\'aria-hidden\', \'true\')">',
    ],
    ids=["another name", "a switch with another name", "hidden", "behind a dialog"],
)
async def test_the_box_that_was_clicked_is_the_one_that_is_read(runner: CheckRunner, page: Any, box: str, where: dict[str, Any]) -> None:
    runner.action_timeout = 5.0
    await page.evaluate("(box) => draw(box)", box)
    role = "switch" if "switch" in box else "checkbox"
    await runner.perform(page, step("check", {"role": role, "name": "Paid", **where}), "http://127.0.0.1")
    assert await did(page) == [1]


@pytest.mark.parametrize("ticks", [True, False], ids=["it is ticked", "it is not, and moves to the end"])
async def test_another_box_that_has_the_name_now_is_not_read(runner: CheckRunner, page: Any, ticks: bool) -> None:
    """The first "Done" is clicked. Then the other is the first of that name: unticked in a right app, ticked in a wrong one."""
    then = "this.setAttribute('aria-label', 'Not done')" if ticks else "event.preventDefault(); this.parentNode.parentNode.append(this.parentNode)"
    first, second = f'<input type=checkbox aria-label=Done onclick="did.push(1); {then}">', f"<input type=checkbox aria-label=Done {'' if ticks else 'checked'}>"
    await page.evaluate("(rows) => { list.innerHTML = rows; }", f"<ul><li>Milk {first}</li><li>Bread {second}</li></ul>")
    done = step("check", {"role": "checkbox", "name": "Done"})
    if ticks:
        runner.action_timeout = 5.0
        await runner.perform(page, done, "http://127.0.0.1")
    else:
        exc, _took = await failed(runner, page, done)
        assert short_error(exc) == "Locator.check: Clicking the checkbox did not change its state"
    assert await did(page) == [1]


@WHERE
async def test_a_click_that_something_took_before_it_landed_is_made_again(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    """The pointer that comes to the box brings something over it for a moment. The page saw no click, so none was made."""
    await page.evaluate(
        "() => { draw('<label><input type=checkbox onclick=\"did.push(1)\"> Paid</label>'); let once = true;"
        " document.querySelector('span input').onmouseover = () => { if (!once) return; once = false; const over = document.createElement('div');"
        " over.style = 'position:fixed;inset:0'; document.body.append(over); setTimeout(() => over.remove(), 200); }; }"
    )
    await runner.perform(page, step("check", {"label": "Paid", **where}), "http://127.0.0.1")
    assert await did(page) == [1]
    assert await page.locator("span input").is_checked()


@WHERE
async def test_a_box_in_the_label_of_a_radio_button_is_no_radio_button(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    await page.evaluate("draw('<label><input type=radio checked> Pro <input type=checkbox checked aria-label=Yearly onclick=\"did.push(1)\"></label>')")
    await runner.perform(page, step("uncheck", {"role": "checkbox", "name": "Yearly", **where}), "http://127.0.0.1")
    assert await did(page) == [1]


@WHERE
async def test_a_box_that_is_drawn_anew_before_its_click_is_looked_up_again(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    """Locked while the page loads. The step waits for it, and the page draws another in its place that can be clicked."""
    await page.evaluate("draw('<label><input type=checkbox disabled> Paid</label>')")
    await later(page, 700, "draw('<label><input type=checkbox onclick=\"did.push(1)\"> Paid</label>')")
    await runner.perform(page, step("check", {"label": "Paid", **where}), "http://127.0.0.1")
    assert await did(page) == [1]


@WHERE
async def test_what_a_box_said_stands_when_the_page_is_too_busy_to_say_it_again(runner: CheckRunner, page: Any, where: dict[str, Any]) -> None:
    """It was read, and not ticked. The last question gets no answer in time, which does not make it a box nobody could read."""
    await page.evaluate("draw('<label><input type=checkbox onclick=\"did.push(1); event.preventDefault()\"> Paid</label>')")
    await later(page, 2500, "const ends = Date.now() + 3500; while (Date.now() < ends);")
    done = step("check", {"label": "Paid", **where})
    exc, _took = await failed(runner, page, done, seconds=4.0)
    assert await describe_failed_action(page.locator("span input"), done, exc) == "clicked it, but it stayed unchecked"
    assert await did(page) == [1]


async def test_what_is_no_box_is_said_of_the_step_that_was_asked_for(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("draw('<button aria-label=Paid>Edit</button>')")
    exc, _took = await failed(runner, page, step("check", {"label": "Paid"}))
    assert short_error(exc).startswith("Locator.check: ") and "Not a checkbox" in short_error(exc)


async def test_a_box_that_cannot_be_clicked_fails_with_the_whole_time_of_the_step(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("draw('<label><input type=checkbox disabled> Paid</label>')")
    exc, took = await failed(runner, page, step("check", {"label": "Paid"}))
    assert short_error(exc) == "Locator.check: Timeout 1500ms exceeded." and 1.4 < took < SLOW


# -- and nothing is done in another row -------------------------------------------------------------


OTHER = '<div>Car loan (closed)<span><button onclick="did.push(0)">Edit</button></span></div>'


async def test_a_longer_name_that_stood_beside_the_row_is_not_taken_when_the_row_goes(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wrong app drops the row while the step waits for its button. What is left holds the name, and is another loan."""
    await page.evaluate("saving('<button disabled>Edit</button>')")
    await page.evaluate("(other) => list.insertAdjacentHTML('beforeend', other)", OTHER)
    between_looks(monkeypatch, page, "row.innerHTML = ''")
    exc, _took = await failed(runner, page, step("click", EDIT))
    assert await did(page) == []
    assert isinstance(exc, ScopeNotOne) and str(exc) == 'no text "Car loan" on the page to look in'


@pytest.mark.parametrize(
    ("role", "name", "drawn"),
    [
        ("listitem", "Milk", "<ul>" + items("Milk", "Milk shake") + "</ul>"),
        ("listitem", "Milk", "<ul>" + items("Milk", "Milk shake", row='<li style="display:contents">{said} {button}</li>') + "</ul>"),
        ("listitem", "Milk 2 pcs", "<ul>" + items("<b>Milk</b><i>2 pcs</i>", "<b>Milk</b><i>2 pcs of shake</i>") + "</ul>"),
        ("row", "Milk", "<table>" + items("Milk", "Milk shake", row="<tr><td>{said}</td><td>{button}</td></tr>") + "</table>"),
    ],
    ids=["li", "li without a box", "li with its name in pieces", "tr"],
)
async def test_the_longer_neighbour_of_a_row_with_a_button_is_not_taken_when_the_row_goes(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch, role: str, name: str, drawn: str
) -> None:
    """The name fits both rows, so the step waits. A wrong app then drops the one that is called just that."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", drawn)
    between_looks(monkeypatch, page, "document.querySelector('li, tr').remove()")
    exc, _took = await failed(runner, page, step("click", {"role": "button", "name": "Edit", "within": {"role": role, "name": name}}))
    assert await did(page) == []
    assert isinstance(exc, ScopeNotOne) and exc.missing and str(exc) == f'no {role} "{name}" on the page to look in'


@pytest.mark.parametrize(
    ("within", "drawn"),
    [
        ({"role": "listitem", "name": "Milk"}, "<ul>" + items("Milk (1)", "Milk shake (3)") + "</ul>"),
        ({"role": "listitem", "name": "Loan"}, "<ul>" + items("Loan A", "Loan B") + "</ul>"),
        ({"role": "row", "name": "Milk"}, "<table>" + items("Milk (1)", "Milk shake (3)", row="<tr><td>{said}</td><td>{button}</td></tr>") + "</table>"),
        ({"text": "Milk"}, "<ul>" + items("Milk (1)", "Milk shake (3)", row="<li><div>{said} {button}</div></li>") + "</ul>"),
        ({"text": "Milk"}, items("Milk (1)", "Milk shake (3)", row="<div>{said} {button}</div>")),
        ({"role": "listitem", "name": "Milk"}, "<ul>" + items("<b>Milk</b> 1 l", "<b>Milk</b> 2 l") + "</ul>"),
        ({"role": "listitem", "name": "Milk"}, "<ul>" + items("Milk", "Milk") + "</ul>"),
        ({"css": "li"}, "<ul>" + items("Milk", "Bread") + "</ul>"),
    ],
    ids=["li", "a filter", "tr", "a text in an li", "a text in a div", "both called so", "the same words", "no name"],
)
async def test_the_row_that_is_left_of_several_in_one_list_is_refused(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch, within: dict[str, Any], drawn: str
) -> None:
    """The check fits two rows, and one goes: dropped by a wrong app, or left out by a filter. The other one is not the
    row that is meant because it is alone now, and a step that began a moment earlier was refused for the two."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", drawn)
    after_the_first_look(monkeypatch, page, "(document.querySelector('li, tr') || list.firstChild).remove()")
    exc, _took = await failed(runner, page, step("click", {"role": "button", "name": "Edit", "within": within}))
    assert await did(page) == []
    assert isinstance(exc, ScopeNotOne) and not exc.missing
    assert str(exc).endswith("matched 2 rows of one list, and one is left; write the whole name of the one that is meant")


async def test_an_added_item_that_the_app_drops_again_fails_the_check(
    tmp_path: Path, runner: CheckRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole check on the wrong app: the step pressed "Done" of the item that was there before, and that held."""
    script = (
        "<script>let done = 0; const list = document.querySelector('ul');"
        "const add = (said) => { list.insertAdjacentHTML('afterbegin', '<li>' + said + ' <button>Done</button></li>');"
        " list.firstChild.querySelector('button').onclick = () => { document.querySelector('p').textContent = ++done + ' done'; }; };"
        "add('Milk shake'); document.getElementById('add').onclick = () => add(document.querySelector('input').value);</script>"
    )
    page = "<label>New item <input></label><button id=add>Add</button><p>0 done</p><ul></ul>"
    (tmp_path / "index.html").write_text(HEAD + page + script + "</body></html>", encoding="utf-8")
    check = Check.model_validate(
        {
            "steps": [
                {"action": "fill", "target": {"label": "New item"}, "value": "Milk"},
                {"action": "click", "target": {"role": "button", "name": "Add"}},
                {"action": "click", "target": {"role": "button", "name": "Done", "within": {"role": "listitem", "name": "Milk"}}},
            ],
            "expect": [{"kind": "visible", "target": {"text": "1 done"}}],
        }
    )
    between_looks(monkeypatch, None, "document.querySelector('ul').firstChild.remove()")
    with StaticAppServer(tmp_path) as server:
        runner.action_timeout = 1.5
        [result] = await runner.run(server.url, [("dropped", check)])
    assert not result.passed and result.blocked
    assert (result.failed_step or "").endswith('(no listitem "Milk" on the page to look in)')


@pytest.mark.parametrize(
    "drawn",
    [
        "<ul><li id=gone>Milk was added</li>" + items("Milk") + "</ul>",
        "<ul><li id=gone hidden>Milk</li>" + items("Milk, 2 litres") + "</ul>",
        "<ul><li id=gone style='visibility:hidden'>Milk</li>" + items("Milk, 2 litres") + "</ul>",
        "<ul><li id=gone style='height:0;overflow:hidden'>Milk</li>" + items("Milk, 2 litres") + "</ul>",
        "<ul><li id=gone style='height:0;overflow:hidden'>Milk (1)</li>" + items("Milk, 2 litres") + "</ul>",
    ],
    ids=["a message that names it", "a template nobody sees", "one kept out of sight", "one folded away", "a longer one folded away"],
)
async def test_what_is_no_neighbour_does_not_keep_a_step_from_its_row(runner: CheckRunner, page: Any, drawn: str) -> None:
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", drawn)
    await later(page, 300, "document.getElementById('gone').remove()")
    await runner.perform(page, step("click", {"role": "button", "name": "Edit", "within": {"role": "listitem", "name": "Milk"}}), "http://127.0.0.1")
    assert len(await did(page)) == 1


async def test_the_element_is_taken_after_everything_that_is_read_before_the_act(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A list that keeps its elements by position gives them to other items, here while the step notes what the check
    expects to be gone. The element the look saw is the other loan's by then."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", "<ul>" + items("Car loan", "Boat loan") + "</ul>")

    async def noted(*args: Any) -> None:
        await page.evaluate("[...document.querySelectorAll('li')].forEach((li, i) => { li.firstChild.data = ['Boat loan ', 'Car loan '][i]; })")

    monkeypatch.setattr(runner, "_note_holders", noted)
    await runner.perform(page, step("click", {"role": "button", "name": "Edit", "within": {"role": "listitem", "name": "Car loan"}}), "http://127.0.0.1")
    assert await did(page) == ["Car loan"]


async def test_a_longer_name_that_comes_with_the_form_is_no_other_row(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("saving(); row.insertAdjacentHTML('afterbegin', '<h2>Change Car loan</h2>')")
    await later(page, 300, f'draw("{BUTTON}")')
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["click"]


async def test_the_row_that_stood_under_an_open_dialog_of_its_name_is_the_one_meant(runner: CheckRunner, page: Any) -> None:
    """The form is a dialog called "Car loan" over the list, and closes when the app has answered."""
    await page.evaluate(f'draw("{BUTTON}"); list.insertAdjacentHTML("beforeend", "<div role=dialog><h2>Car loan</h2><button>Save</button></div>")')
    await later(page, 300, "document.querySelector('[role=dialog]').remove()")
    await runner.perform(page, step("click", EDIT), "http://127.0.0.1")
    assert await did(page) == ["click"]


async def test_a_control_with_a_longer_name_is_not_taken_for_one_that_went_away(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    longer = '<button onclick="did.push(0)">Delete all</button>'
    await page.evaluate("(longer) => draw('<button disabled>Delete</button>' + longer)", longer)
    between_looks(monkeypatch, page, f"draw({json.dumps(longer)})")
    exc, _took = await failed(runner, page, step("click", {"role": "button", "name": "Delete", "within": CAR}))
    assert await did(page) == [] and short_error(exc) == "Locator.click: Timeout 1500ms exceeded."


async def test_of_two_rows_the_one_that_is_drawn_first_is_not_taken(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two loans in two lists have the name, so the check cannot say which. For a moment the page has drawn only one."""
    one = '<section><div>Car loan<span><button onclick="did.push({n})">Edit</button></span></div></section>'
    await page.evaluate("(both) => { row.innerHTML = both; }", one.format(n=1) + one.format(n=2))
    between_looks(monkeypatch, page, "const second = row.lastChild; second.remove(); setTimeout(() => row.append(second), 100)")
    exc, _took = await failed(runner, page, step("click", EDIT))
    assert await did(page) == [] and isinstance(exc, ScopeNotOne) and not exc.missing


# -- an item under a heading (#350) --------------------------------------------------------------------

UNDER = {"role": "listitem", "name": "Milk", "under": "To buy"}
DONE = {"role": "button", "name": "Edit", "within": UNDER}


def two_lists(bought: str, to_buy: str) -> str:
    return f"<section><h2>Bought</h2><ul>{bought}</ul></section><section><h2>To buy</h2><ul id=buy>{to_buy}</ul></section>"


async def test_an_item_under_a_heading_is_found_again_when_it_is_drawn_anew(runner: CheckRunner, page: Any) -> None:
    """The form stands in the item while the app saves. The item of that name in the other list is never taken."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", two_lists(items("Milk"), "<li>Milk <input></li>"))
    await later(page, 300, "document.getElementById('buy').innerHTML = `<li>Milk <button onclick=\"did.push('to buy')\">Edit</button></li>`")
    await runner.perform(page, step("click", DONE), "http://127.0.0.1")
    assert await did(page) == ["to buy"]


async def test_the_same_words_twice_in_the_other_list_do_not_keep_a_step_from_the_item(runner: CheckRunner, page: Any) -> None:
    """They are two rows of one list that the name fits, and not of the list the check names."""
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", two_lists(items("Milk", "Milk"), items("Milk")))
    await runner.perform(page, step("click", DONE), "http://127.0.0.1")
    assert await did(page) == ["Milk"]


@pytest.mark.parametrize("beside", ["Milk shake", "Milk"])
async def test_the_item_that_is_left_under_the_heading_is_not_taken_for_the_one_that_went(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch, beside: str
) -> None:
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", two_lists("", items("Milk", beside)))
    after_the_first_look(monkeypatch, page, "document.querySelector('#buy li').remove()")
    exc, _took = await failed(runner, page, step("click", DONE))
    assert await did(page) == [] and isinstance(exc, ScopeNotOne) and exc.missing is (beside != "Milk")


async def test_one_that_is_left_of_two_under_the_heading_is_a_check_in_doubt(
    tmp_path: Path, runner: CheckRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check never said which of the two it means, so no repair is asked for, whatever the page shows by then."""
    (tmp_path / "index.html").write_text(HEAD + two_lists("", items("Milk", "Milk")) + "</body></html>", encoding="utf-8")
    after_the_first_look(monkeypatch, None, "document.querySelector('#buy li').remove()")
    check = Check.model_validate({"steps": [{"action": "click", "target": DONE}], "expect": [{"kind": "visible", "target": {"text": "To buy"}}]})
    with StaticAppServer(tmp_path) as server:
        runner.action_timeout = 1.5
        [result] = await runner.run(server.url, [("left", check)])
    assert not result.passed and result.not_told and result.refused_item


async def test_a_first_value_in_an_item_under_a_heading_is_waited_for(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("(drawn) => { list.innerHTML = drawn; }", two_lists("", ""))
    await later(page, 300, "document.getElementById('buy').innerHTML = '<li>Milk <b data-testid=left>2 l</b></li>'")
    changed = Expectation.model_validate({"kind": "text", "target": {"test_id": "left", "within": UNDER}, "changed": True})
    assert await runner._read_or_none(page, changed) == "2 l"


# -- what main reads and waits for beside a step ----------------------------------------------------------


async def test_a_control_in_a_row_says_under_which_other_words_a_person_reads_it(tmp_path: Path, runner: CheckRunner) -> None:
    """A step inside an element is read for that like any other (shown_name.py)."""
    (tmp_path / "index.html").write_text(HEAD + "<div>Car loan <button aria-label='Edit loan'>Change</button></div></body></html>", encoding="utf-8")
    click = {"action": "click", "target": {"role": "button", "name": "Edit loan", "within": CAR}}
    check = Check.model_validate({"steps": [click], "expect": [{"kind": "visible", "target": {"text": "Car loan"}}]})
    with StaticAppServer(tmp_path) as server:
        [result] = await runner.run(server.url, [("named", check)])
    assert result.passed and [(two.label, two.shown) for two in result.two_names] == [("Edit loan", "Change")]


@pytest.mark.parametrize("signs_in", [True, False])
@pytest.mark.parametrize("action", ["click", "press"])
async def test_a_step_in_a_row_says_whether_it_is_one_of_a_sign_in(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch, action: str, signs_in: bool
) -> None:
    told: list[bool] = []
    act = runner_module._act

    async def acts(*args: Any, **options: Any) -> None:
        told.append(options["signs_in"])
        await act(*args, **options)

    monkeypatch.setattr(runner_module, "_act", acts)
    runner.signs_in = signs_in
    await page.evaluate(f'draw("{BUTTON}")')
    await runner.perform(page, step(action, EDIT, "Enter" if action == "press" else None), "http://127.0.0.1")
    assert told == [signs_in] and await did(page) == ["click"]


# -- what an expectation reads ----------------------------------------------------------------------


async def test_what_is_compared_with_later_is_read_in_the_row_as_it_is_drawn_now(
    runner: CheckRunner, page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`changed` compares with a value read before the steps. Read in a row that was just replaced it was nothing, and
    everything differs from nothing: `changed` held for an app that changed nothing."""
    await page.evaluate("list.innerHTML = '<p>Car loan</p>'")
    after_the_first_look(monkeypatch, page, "list.innerHTML = '<div>Car loan <b data-testid=owed>$8000</b></div>'")  # the first data comes in
    changed = Expectation.model_validate({"kind": "text", "target": {"test_id": "owed", "within": CAR}, "changed": True})
    before = await runner._read_or_none(page, changed)
    assert before == "$8000"
    outcome = await runner.evaluate(page, changed, before)
    assert not outcome.passed


async def test_an_expectation_looks_its_scope_up_at_every_read(runner: CheckRunner, page: Any) -> None:
    await page.evaluate("saving()")
    await later(page, 300, "draw('<b data-testid=owed>$9123</b>')")
    owed = Expectation.model_validate({"kind": "text", "target": {"test_id": "owed", "within": CAR}, "equals": "$9123"})
    assert (await runner.evaluate(page, owed)).passed
