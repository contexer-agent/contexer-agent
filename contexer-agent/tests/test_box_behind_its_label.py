"""A checkbox that the app hides and draws with its label is ticked where a person clicks: on the label (#517).

Tailwind's toggle is the usual one, and coding agents write it often: an ``sr-only`` input, one pixel large, and beside it
in the same label the switch that everybody sees. The driver aims at the input, and the app's own label lies over it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium
from contexer.verification.checks import Check, Step
from contexer.verification.runner import CheckRunner, describe_failed_action, locate, short_error
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

# `did`: each press of the mouse, and each time a box changed. Clicks are not counted: one press on a label gives two, the
# second from the browser itself, on the input.
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Loans</title><link rel="icon" href="data:,"><style>
.sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0 }
.toggle { display: inline-flex; position: relative }
.track { width: 44px; height: 24px; border-radius: 12px; background: #ccc }
.sr:checked + .track { background: #06f }
.switch { position: relative; display: inline-block; width: 60px; height: 34px }
.switch input { opacity: 0; width: 0; height: 0 }
.slider { position: absolute; inset: 0; background: #ccc }
</style></head><body><p>Loans</p><div id="row"></div><script>
window.did = [];
document.addEventListener("mousedown", () => did.push("mouse"), true);
document.addEventListener("change", (e) => did.push(e.target.checked ? "ticked" : "unticked"), true);
</script></body></html>"""

TOGGLE = '<label class="toggle"><input type="checkbox" class="sr"><div class="track"></div><span>Paid</span></label>'
SWITCH = '<label class="switch"><input type="checkbox" aria-label="Paid"><span class="slider"></span></label>'  # as W3Schools teaches it
PAID: dict[str, Any] = {"role": "checkbox", "name": "Paid"}
OVER = '<div id="over" style="position: fixed; inset: 0"></div>'


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=10.0, expect_timeout=3.0, replay_failed=False)


@pytest.fixture
async def page() -> AsyncIterator[Any]:
    async with chromium() as browser:
        opened = await browser.new_page()
        await opened.set_content(PAGE)
        yield opened


async def draw(page: Any, html: str) -> None:
    await page.evaluate("(html) => { document.getElementById('row').innerHTML = html; }", html)


async def did(page: Any) -> list[str]:
    await page.wait_for_timeout(100)  # what a second click would still set off
    return await page.evaluate("window.did")


def step(action: str, target: dict[str, Any]) -> Step:
    return Step.model_validate({"action": action, "target": target})


async def why_not(runner: CheckRunner, page: Any, done: Step) -> str:
    """What a step that has three seconds fails with, as the check says it. The last of them is the driver's, to say why."""
    runner.action_timeout = 3.0
    with pytest.raises(Exception) as caught:  # noqa: PT011 - each test says which one it is
        await runner.perform(page, done, "http://127.0.0.1")
    assert done.target is not None
    return await describe_failed_action(locate(page, done.target), done, caught.value)


@pytest.mark.parametrize(
    ("html", "target"),
    [
        (TOGGLE, PAID),
        ('<label class="toggle"><span>Paid</span><input type="checkbox" class="sr"><div class="track"></div></label>', PAID),
        ('<label class="toggle"><input type="checkbox" class="sr" aria-label="Paid"><div class="track"></div></label>', PAID),
        ('<input type="checkbox" class="sr" id="p"><label for="p" style="display: block; border: 1px solid">Paid</label>', PAID),
        ('<label style="display: block; position: relative"><input type="radio" name="r" class="sr"><div style="padding: 20px">Paid</div></label>', {"role": "radio", "name": "Paid"}),
        ('<label><input type="checkbox" style="pointer-events: none"> Paid</label>', PAID),
        ('<label class="toggle"><input type="checkbox" style="position: absolute; opacity: 0; z-index: -1"><div class="track"></div>Paid</label>', PAID),
        ('<label class="toggle"><input type="checkbox" style="position: absolute; left: -9999px"><div class="track"></div>Paid</label>', PAID),
        (TOGGLE, {"label": "Paid"}),
        ('<label class="toggle"><input type="checkbox" style="display: none"><div class="track"></div>Paid</label>', {"label": "Paid"}),
        (f"<ul><li>Car {TOGGLE}</li><li>Bike {TOGGLE}</li></ul>", {**PAID, "within": {"role": "listitem", "name": "Bike"}}),
        (f'<div style="height: 3000px"></div>{TOGGLE}', PAID),
        ('<div style="height: 3000px"></div><label class="toggle" style="position: static"><input type="checkbox" style="position: absolute; top: -9999px; left: -9999px"><div class="track"></div>Paid</label>', PAID),
        (TOGGLE.replace('class="sr"', 'class="sr" data-testid="paid"'), {"test_id": "paid"}),
        (SWITCH, PAID),
        (f"<ul><li>Car {SWITCH}</li><li>Bike {SWITCH}</li></ul>", {**PAID, "within": {"role": "listitem", "name": "Bike"}}),
        ('<input type="checkbox" id="p" style="position: absolute; clip: rect(0, 0, 0, 0); pointer-events: none"><p>Choose</p><label for="p">Paid</label>', PAID),
        ('<input type="checkbox" id="p" style="visibility: hidden"><p>Choose</p><label for="p">Paid</label>', {"label": "Paid"}),
        (f'<div style="zoom: 2.5; padding: 100px 0 0 200px">{TOGGLE}</div>', PAID),
        (TOGGLE.replace("<label ", '<label role="button" '), PAID),
        ('<label class="toggle"><input type="checkbox" class="sr"><a style="display: block; padding: 10px">Paid</a></label>', PAID),
        ('<label class="toggle"><input type="checkbox" class="sr"><span role="button" style="padding: 10px">Paid</span></label>', PAID),
    ],
    ids=["a toggle", "text first", "aria-label", "label for", "a radio card", "no pointer events", "under its label", "off the page", "by its label", "not shown", "in a row", "far down", "far from its label",
         "by its test id", "no size", "no size, in a row", "cut to nothing", "kept unseen", "enlarged", "a label called a button", "a link that leads nowhere", "text called a button"],
)
@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_box_that_its_label_draws_is_ticked_with_one_real_click(runner: CheckRunner, page: Any, html: str, target: dict[str, Any], action: str) -> None:
    await draw(page, html)
    await runner.perform(page, step(action, target), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


async def test_the_box_of_the_row_is_the_one_that_is_ticked(runner: CheckRunner, page: Any) -> None:
    await draw(page, f"<ul><li>Car {TOGGLE}</li><li>Bike {TOGGLE}</li></ul>")
    await runner.perform(page, step("check", {**PAID, "within": {"role": "listitem", "name": "Bike"}}), "http://127.0.0.1")
    assert await page.evaluate("[...document.querySelectorAll('#row input')].map((box) => box.checked)") == [False, True]


async def test_it_is_unticked_too_and_left_alone_when_it_is_as_wanted(runner: CheckRunner, page: Any) -> None:
    await draw(page, TOGGLE.replace('class="sr"', 'class="sr" checked'))
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == []
    await runner.perform(page, step("uncheck", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "unticked"]


@pytest.mark.parametrize(("action", "ticked"), [("check", True), ("uncheck", False)])
async def test_a_box_between_ticked_and_not_is_left_alone_when_it_is_as_wanted(runner: CheckRunner, page: Any, action: str, ticked: bool) -> None:
    """A press on "select all" would tick every row."""
    await draw(page, TOGGLE)
    await page.evaluate("(ticked) => { const box = document.querySelector('#row input'); box.checked = ticked; box.indeterminate = true; }", ticked)
    await runner.perform(page, step(action, PAID), "http://127.0.0.1")
    assert await did(page) == []


SMOOTH = "<style>:root { scroll-behavior: smooth }</style>"  # Bootstrap 5 has it
LONG = '<div style="height: 8000px"></div>'


@pytest.mark.parametrize("html", [f"{LONG}<label><input type='checkbox'> Paid</label>", LONG + TOGGLE, LONG + SWITCH], ids=["a box in sight", "a toggle", "no size"])
@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_page_that_scrolls_smoothly_is_not_waited_for(runner: CheckRunner, page: Any, html: str, action: str) -> None:
    runner.action_timeout = 3.0
    await draw(page, SMOOTH + html + '<div style="height: 500px"></div>')
    await runner.perform(page, step(action, PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


COVERED_BOX = """<label style="position: relative; display: inline-block; padding-left: 30px">
<input type="checkbox" style="position: absolute; left: 0; top: 0; width: 20px; height: 20px; margin: 0">
<span style="position: absolute; left: 0; top: 0; width: 22px; height: 22px; background: #ccc"></span>Paid</label>"""


@pytest.mark.parametrize("html", [TOGGLE, COVERED_BOX, "<label><input type='checkbox'> Paid</label>"], ids=["a toggle", "a box under its own drawing", "a box in sight"])
async def test_what_a_bar_covers_is_scrolled_from_under_it(runner: CheckRunner, page: Any, html: str) -> None:
    bar = '<div style="position: fixed; top: 0; left: 0; right: 0; height: 90px; background: #eee; z-index: 9">Loans</div>'
    await draw(page, f'{bar}<div style="height: 1000px"></div><div id="here">{html}</div><div style="height: 3000px"></div>')
    await page.evaluate("() => { scrollTo(0, scrollY + document.getElementById('here').getBoundingClientRect().y - 30); }")
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


async def test_a_page_that_is_busy_while_it_scrolls_is_waited_for(runner: CheckRunner, page: Any) -> None:
    await draw(page, f'<div style="height: 3000px"></div>{TOGGLE}')
    await page.evaluate("() => { addEventListener('scroll', () => { const until = performance.now() + 700; while (performance.now() < until); }); }")
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


async def test_a_page_whose_scripts_replace_what_the_browser_has(runner: CheckRunner, page: Any) -> None:
    await draw(page, TOGGLE)
    await page.evaluate("() => { Array.prototype.entries = function () { return this.slice(); }; }")  # as Prototype.js does
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


LINK_IN_IT = "<a href=\"#terms\" onclick=\"did.push('opened')\" style=\"display: block; {}\">terms</a>"
BOX = '<input type="checkbox" class="sr" aria-label="I accept the terms">'


@pytest.mark.parametrize("text", ["Paid", "<b>Paid</b>", '<a href="#terms">Paid</a>'], ids=["a text", "an element", "a link"])
async def test_the_label_of_a_web_component_holds_what_the_page_puts_into_it(runner: CheckRunner, page: Any, text: str) -> None:
    await draw(page, f"<x-box>{text}</x-box>")
    await page.evaluate("""() => { document.querySelector("x-box").attachShadow({ mode: "open" }).innerHTML = `
        <label style="display: inline-block; border: 1px solid"><input type="checkbox" aria-label="Paid" style="position: absolute; opacity: 0; pointer-events: none"><slot></slot></label>`; }""")
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await page.evaluate("[document.querySelector('x-box').shadowRoot.querySelector('input').checked, location.hash]") == [True, ""]
    assert await did(page) == ["mouse"]


@pytest.mark.parametrize("action", ["check", "click"])
@pytest.mark.parametrize(
    "label",
    [
        f"<label class=\"toggle\">{BOX}<div class=\"track\"></div>{LINK_IN_IT.format('padding: 0 60px')}<button onclick=\"did.push('pressed')\">Help</button></label>",
        f"<label style=\"display: block; position: relative\">{BOX}{LINK_IN_IT.format('height: 60px')}<div style=\"height: 40px\">I accept</div></label>",
        f"<label style=\"display: block; position: relative; border-top: 40px solid\">{BOX}<div style=\"height: 20px\">I accept</div>{LINK_IN_IT.format('height: 40px')}</label>",
    ],
    ids=["in the middle", "above the text", "under it and a thick border"],
)
async def test_a_link_in_the_label_is_not_opened(runner: CheckRunner, page: Any, label: str, action: str) -> None:
    await draw(page, label)
    await runner.perform(page, step(action, {"role": "checkbox", "name": "I accept the terms"}), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


@pytest.mark.parametrize("html", [TOGGLE, COVERED_BOX], ids=["a toggle", "a box under its own drawing"])
@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_label_that_is_free_a_moment_later_is_waited_for(runner: CheckRunner, page: Any, html: str, action: str) -> None:
    await draw(page, html + OVER)
    await page.evaluate("() => { setTimeout(() => document.getElementById('over').remove(), 700); }")
    await runner.perform(page, step(action, PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


async def test_a_box_that_can_be_used_a_moment_later_is_waited_for(runner: CheckRunner, page: Any) -> None:
    await draw(page, TOGGLE.replace('class="sr"', 'class="sr" disabled'))
    await page.evaluate("() => { setTimeout(() => { document.querySelector('#row input').disabled = false; }, 700); }")
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]


async def test_the_tick_that_comes_with_the_answer_is_waited_for(runner: CheckRunner, page: Any) -> None:
    await draw(page, TOGGLE.replace('class="sr"', "class=\"sr\" onclick=\"event.preventDefault(); setTimeout(() => { this.checked = true; }, 600)\""))
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse"]


# What a wrong app looks like: a person cannot tick these either.
@pytest.mark.parametrize(
    ("html", "said", "clicks"),
    [
        (TOGGLE + OVER, "another element of the page covered it", 0),
        ('<input type="checkbox" class="sr" aria-label="Paid"><div class="track"></div>', None, 0),
        ('<div class="toggle"><input type="checkbox" class="sr" aria-label="Paid"><div class="track"></div><span>Paid</span></div>', None, 0),
        ('<label>Paid <input type="checkbox" style="position: relative; width: 40px; height: 40px"></label><div style="position: absolute; left: 0; right: 0; height: 60px; margin-top: -50px; left: 45px">Sale</div>', "another element of the page covered it", 0),
        (TOGGLE.replace('class="toggle"', 'class="toggle" onclick="event.preventDefault()"'), "clicked it, but it stayed unchecked", 1),
        ('<input type="checkbox" id="p" style="position: absolute; left: 100px; top: 100px; margin: 0; width: 1px; height: 1px"><label for="p" onclick="event.preventDefault()">Paid</label>', "clicked it, but it stayed unchecked", 1),
        (TOGGLE.replace('class="sr"', 'class="sr" disabled'), "the element is disabled", 0),
        (TOGGLE.replace('class="toggle"', 'class="toggle" style="pointer-events: none"'), None, 0),
        ('<div style="position: relative"><input type="checkbox" id="p" style="position: absolute; opacity: 0; width: 1px; height: 1px; z-index: -1"><label for="p" style="position: absolute; width: 1px; height: 1px; overflow: hidden">Paid</label><div class="track"></div></div>', None, 0),
        ('<input type="checkbox" class="sr" id="p"><label for="p" style="opacity: 0">Paid</label>', None, 0),
        ('<label style="position: relative; display: inline-block"><input type="checkbox" style="width: 20px; height: 20px; margin: 0"><a href="#terms" style="position: absolute; left: 0; top: 0; width: 30px; height: 30px">i</a><span style="margin-left: 30px">Paid</span></label>', "another element of the page covered it", 0),
        ('<label style="display: block; position: relative; width: 600px; height: 60px"><input type="checkbox" class="sr"><div class="track"></div>Paid</label><div style="position: relative; width: 560px; height: 120px; margin-top: -80px; background: #fff">Cookies</div>', "another element of the page covered it", 0),
    ],
    ids=["covered", "no label", "drawn beside no label", "a box in sight with something over it", "a label that does nothing", "one pixel beside a label that does nothing", "locked", "a label that takes no click",
         "a label nobody sees", "a label one sees through", "a link over the box", "all but the edge covered"],
)
async def test_what_a_person_cannot_tick_is_not_ticked(runner: CheckRunner, page: Any, html: str, said: str | None, clicks: int) -> None:
    await draw(page, html)
    why = await why_not(runner, page, step("check", PAID))
    assert why == said if said else "clicked it" not in why
    assert await did(page) == ["mouse"] * clicks


@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_box_that_is_not_there_is_said_in_the_words_of_the_step(runner: CheckRunner, page: Any, action: str) -> None:
    runner.action_timeout = 1.5
    with pytest.raises(Exception) as caught:  # noqa: PT011
        await runner.perform(page, step(action, PAID), "http://127.0.0.1")
    assert short_error(caught.value) == f"Locator.{action}: Timeout 1500ms exceeded."


# -- whole checks: each looks at the page in more places than the step does -----------------------------------

SAYS = """<p id="says">Open</p><button id="save">Save</button><script>
addEventListener("change", (e) => { document.getElementById("says").textContent = e.target.checked && e.target.ariaLabel === "Paid" ? "Paid now" : "Open"; document.getElementById("save").remove(); });
</script>"""
IN_A_ROW = {**PAID, "within": {"role": "listitem", "name": "Bike"}}
PAGES = {
    "switch": SWITCH + SAYS,
    "row": f"<ul><li>Car {SWITCH}</li><li>Bike {SWITCH}</li></ul>{SAYS}",
    "later": f"<div id='late'></div>{SAYS}<script>setTimeout(() => {{ document.getElementById('late').innerHTML = `{SWITCH}`; }}, 700)</script>",
    "beside": f"<label><input type='checkbox'> Paid in cash</label>{SWITCH}{SAYS}",
    # Whoever asks this page for the labels of a box waits 0.8 s for the answer, each time.
    "slow": f"""<label><input type="checkbox"> Paid in cash</label>{SWITCH}{SAYS}<script>
      const labels = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'labels');
      let asked = false;
      Object.defineProperty(HTMLInputElement.prototype, 'labels', {{ get() {{
        if (!asked) {{
          asked = true;
          setTimeout(() => {{ asked = false; }});
          for (const until = performance.now() + 800; performance.now() < until;);
        }}
        return labels.get.call(this);
      }} }});</script>""",
    "twice": f"<div style='display: none'>{SWITCH}</div>{SWITCH}{SAYS}",
    "nobody": f"<input type='checkbox' aria-label='Paid' style='opacity: 0; width: 0; height: 0'><span class='track'></span>{SAYS}",
}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    for name, html in PAGES.items():
        (site / f"{name}.html").write_text(PAGE.replace('<div id="row"></div>', html), encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def judged(app_url: str, on: str, action: str, target: dict[str, Any], *expect: dict[str, Any], seconds: float = 4.0) -> Any:
    check = Check.model_validate({"steps": [{"action": "goto", "value": f"/{on}.html"}, {"action": action, "target": target}], "expect": list(expect)})
    (result,) = await CheckRunner(action_timeout=seconds, expect_timeout=seconds / 2, replay_failed=False).run(app_url, [("paid", check)])
    return result


TEXT = {"kind": "visible", "target": {"text": "Paid now"}}
GONE = {"kind": "hidden", "target": {"role": "button", "name": "Save"}}


@pytest.mark.parametrize("expect", [TEXT, GONE, {"kind": "checked", "target": PAID}], ids=["a text", "something that goes", "the tick"])
@pytest.mark.parametrize("on", ["switch", "later", "beside", "twice"])
@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_box_that_has_no_size_is_ticked_whatever_the_check_expects(app_url: str, on: str, action: str, expect: dict[str, Any]) -> None:
    result = await judged(app_url, on, action, PAID, expect, TEXT)
    assert result.passed, (result.failed_step, result.outcomes)


@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_page_that_answers_late_has_no_other_box_ticked(app_url: str, action: str) -> None:
    """An answer that did not come was taken for "none is seen by its label", and "Paid in cash" was ticked."""
    result = await judged(app_url, "slow", action, PAID, TEXT, seconds=20.0)
    assert result.passed, (result.failed_step, result.outcomes)


@pytest.mark.parametrize("action", ["check", "click"])
async def test_of_two_boxes_of_one_name_the_one_whose_label_is_in_sight_is_ticked(app_url: str, action: str) -> None:
    """By its label the one in the part that is not shown is found too, and it comes first."""
    result = await judged(app_url, "twice", action, {"label": "Paid"}, TEXT, {"kind": "checked", "target": {"label": "Paid"}})
    assert result.passed, (result.failed_step, result.outcomes)


@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_box_that_has_no_size_is_ticked_in_its_row(app_url: str, action: str) -> None:
    result = await judged(app_url, "row", action, IN_A_ROW, TEXT, GONE, {"kind": "checked", "target": IN_A_ROW})
    assert result.passed, (result.failed_step, result.outcomes)


@pytest.mark.parametrize("expect", [TEXT, GONE], ids=["a text", "something that goes"])
async def test_a_box_that_nothing_draws_is_still_not_ticked(app_url: str, expect: dict[str, Any]) -> None:
    assert not (await judged(app_url, "nobody", "check", PAID, expect)).passed


async def test_a_radio_button_behind_its_label_is_not_unticked(runner: CheckRunner, page: Any) -> None:
    await draw(page, '<label class="toggle"><input type="radio" class="sr" checked><div class="track"></div>Paid</label>')
    runner.action_timeout = 1.5
    with pytest.raises(Exception) as caught:  # noqa: PT011
        await runner.perform(page, step("uncheck", {"role": "radio", "name": "Paid"}), "http://127.0.0.1")
    assert "Cannot uncheck radio button" in short_error(caught.value)
    assert await did(page) == []


async def test_a_box_that_a_person_sees_is_clicked_itself(runner: CheckRunner, page: Any) -> None:
    """Its label is a part of the page like any other then: a wrong app may cover the box with it."""
    await draw(page, "<label onclick=\"if (event.target === this) did.push('label')\"><input type=\"checkbox\"> Paid</label>")
    await runner.perform(page, step("check", PAID), "http://127.0.0.1")
    assert await did(page) == ["mouse", "ticked"]
