"""A checkbox that the app hides and draws with its label is ticked where a person clicks: on the label (#517).

Tailwind's toggle is the usual one, and coding agents write it often: an ``sr-only`` input, one pixel large, and beside it
in the same label the switch that everybody sees. The driver aims at the input, and the app's own label lies over it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from contexer.browser.launch import chromium
from contexer.verification.checks import Step
from contexer.verification.runner import CheckRunner, describe_failed_action, locate, short_error

pytestmark = pytest.mark.anyio

# `did`: each press of the mouse, and each time a box changed. Clicks are not counted: one press on a label gives two, the
# second from the browser itself, on the input.
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Loans</title><link rel="icon" href="data:,"><style>
.sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0 }
.toggle { display: inline-flex; position: relative }
.track { width: 44px; height: 24px; border-radius: 12px; background: #ccc }
.sr:checked + .track { background: #06f }
</style></head><body><p>Loans</p><div id="row"></div><script>
window.did = [];
document.addEventListener("mousedown", () => did.push("mouse"), true);
document.addEventListener("change", (e) => did.push(e.target.checked ? "ticked" : "unticked"), true);
</script></body></html>"""

TOGGLE = '<label class="toggle"><input type="checkbox" class="sr"><div class="track"></div><span>Paid</span></label>'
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
    """What a step that has a second and a half fails with, as the check says it."""
    runner.action_timeout = 1.5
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
    ],
    ids=["a toggle", "text first", "aria-label", "label for", "a radio card", "no pointer events", "under its label", "off the page", "by its label", "not shown", "in a row", "far down", "far from its label"],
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


LINK_IN_IT = "<a href=\"#terms\" onclick=\"did.push('opened')\" style=\"display: block; {}\">terms</a>"
BOX = '<input type="checkbox" class="sr" aria-label="I accept the terms">'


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


@pytest.mark.parametrize("action", ["check", "click"])
async def test_a_label_that_is_free_a_moment_later_is_waited_for(runner: CheckRunner, page: Any, action: str) -> None:
    await draw(page, TOGGLE + OVER)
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
        (TOGGLE.replace('class="sr"', 'class="sr" disabled'), "the element is disabled", 0),
        (TOGGLE.replace('class="toggle"', 'class="toggle" style="pointer-events: none"'), None, 0),
    ],
    ids=["covered", "no label", "drawn beside no label", "a box in sight with something over it", "a label that does nothing", "locked", "a label that takes no click"],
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
