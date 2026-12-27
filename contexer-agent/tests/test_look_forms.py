"""A form answers ``form.children`` with its field of that name, in every world of the page: a booking form asks for children.

So nothing that ``page.js`` says of a page may depend on what the fields of a form are called. Each test asks the same of two
pages that differ in nothing but the form that the fields belong to: the one that is looked at, or an empty one. There is a
field for every name that a form has of its own, and for some that only another element has. In a real Chromium, and without
``facts.js``, which has a test of its own (``test_look_measure.py``).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from contexer.browser.launch import chromium, close_browser
from contexer.look.world import World

pytestmark = pytest.mark.anyio

# Two ids that a library seems to have counted up, which is no part of the state of a page: so the two pages have the same one.
LOOKED_AT, EMPTY = "f11111", "f22222"
SECONDS = 20.0  # a loop over the parents that comes back to the form never ends

CSS = (
    "body{margin:0;font:16px/1.5 sans-serif}form{display:block;padding:20px;border:1px solid #ccc}input:focus,button:focus{outline:none}"
    ".far{margin-top:1500px}.late{opacity:0}.in{opacity:1}"
)
# Shows a part while it is on the screen, and only then.
SHOWS = """<script>{
  const classes = Object.getOwnPropertyDescriptor(Element.prototype, 'classList').get;
  const eyes = new IntersectionObserver((all) => { for (const one of all) classes.call(one.target).toggle('in', one.isIntersecting); });
  for (const el of document.querySelectorAll('.late')) eyes.observe(el);
}</script>"""
FIELDS = """<script>{
  const names = new Set(['labels', 'type', 'host', 'data', 'value', 'href', 'contentDocument', 'length', 'name']);
  for (let one = document.querySelector('form'); one; one = Object.getPrototypeOf(one)) for (const name of Object.getOwnPropertyNames(one)) names.add(name);
  for (const name of names) {
    const field = document.createElement('%s');
    field.name = name;
    field.hidden = true;
    field.setAttribute('form', '%s');
    document.getElementById('fields').append(field);
  }
}</script>"""
INSIDE = (
    "<h2 id=h>Book a room</h2><div class=field><label for=when>When</label><input id=when></div><div><button type=button id=book>Look</button></div>"
    "<p><a href=/rooms title=All>Rooms</a></p>"
)


def _page(html: str, css: str, kind: str, owner: str) -> str:
    """``html`` with ``FORM`` in it once, where the form that is looked at begins. The fields stand in it, whoever they belong to.

    The other form is where nobody looks: in what a dev server lays over the page.
    """
    form = html.replace("FORM", f"form id={LOOKED_AT}").replace("</form>", "<div hidden id=fields></div></form>")
    other = f"<vite-error-overlay hidden><form id={EMPTY}></form></vite-error-overlay>"
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><style>{CSS}{css}</style></head><body>{form}{other}{FIELDS % (kind, owner)}</body></html>"


async def _keyboard_on(page: Any, world: World) -> Any:
    """What ``states.py`` asks when the keyboard is on the field, and where the controls are."""
    await world._evaluate("void (contexer.kept = { focus: ['when', 'book'].map((id) => document.getElementById(id)) })", "")
    await world.call("beforeFocus")
    await page.focus("#when")
    return [await world.call("lookTheSame"), await world.call("waysTo", [0, 1]), await world.call("onScreen", [0, 1])]


async def _states(page: Any, world: World) -> Any:
    """The state of the page twice, and once more after each of two changes. What it is does not matter, only which are the same."""
    said = [await world.call("found"), await world.call("found")]
    for change in ("document.querySelector('h2').textContent = 'Book a table'", "Element.prototype.setAttribute.call(document.querySelector('form'), 'class', 'x')"):
        await page.evaluate(change)
        said.append(await world.call("found"))
    assert said[0] and len(set(said)) == 3 and said[0] == said[1]
    return said


async def _in_a_frame(page: Any, world: World) -> Any:
    said = [await world.call("found")]
    await page.frames[1].evaluate("document.querySelector('h2').textContent = 'Book a table'")
    said.append(await world.call("found"))
    assert said[0] and said[0] != said[1]
    return said


async def _stands_still(page: Any, world: World) -> Any:
    """Whether it took the time of a page in which something happens, and whether it is another one after that."""
    said = [await world.call("settle", True), await world.call("moved", 0)]
    await page.evaluate("document.querySelector('h2').textContent = 'Book a table'")
    return [*said, await world.call("moved", 0)]


async def _what_waited(page: Any, world: World) -> Any:
    # A scroll timeline has no value before the page was drawn once. A meter waits for that when it measures (`settle`).
    await page.evaluate("new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn)))")
    await world.call("found")
    return await page.evaluate("[...document.querySelectorAll('.late')].map((el) => getComputedStyle(el).opacity).concat(scrollY)")


async def _links(_page: Any, world: World) -> Any:
    return [[link["href"].rpartition("/")[2], link["name"], link["acts"]] for link in await world.call("links")]


async def _dark(page: Any, world: World) -> Any:
    await world.call("asLight")
    await page.emulate_media(color_scheme="dark")
    return await world.call("answersDark")


async def _places(page: Any, world: World) -> Any:
    """The form scrolls, and a frame stands in it."""
    top = "Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop')"
    await page.evaluate(f"{top}.set.call(document.querySelector('form'), 40)")
    await world.call("keepPlaces")
    await page.evaluate(f"{top}.set.call(document.querySelector('form'), 90)")
    await world.call("putBack")
    return await page.evaluate(f"{top}.get.call(document.querySelector('form'))")


Ask = Callable[[Any, World], Awaitable[Any]]
FORM = f"<FORM>{INSIDE}</form>"
MARKED = f"<main><p class=mark>Mark</p>{FORM}<p class=after>After</p></main>"
ASKED: dict[str, tuple[Ask, str, str, Any]] = {  # name: (what is asked, css, html, the answer; ... where the two have to be the same and no more)
    "that it stands still": (_stands_still, "", FORM, [True, False, True]),
    "its state": (_states, "", FORM, ...),
    "the state of a frame": (_in_a_frame, "", FORM, ...),
    "a part of the form that waits": (_what_waited, "", f"<FORM>{INSIDE}<section class='late far'>Later</section></form>{SHOWS}", ["1", 0]),
    "a form that waits": (_what_waited, "", f"<FORM class='late far'>{INSIDE}</form>{SHOWS}", ["1", 0]),
    "a form that waits, with a part that does": (
        _what_waited, "", f"<FORM class='late far'>{INSIDE}<section class='late far'>Later</section></form>{SHOWS}", ["1", "1", 0],
    ),
    "a form that follows the scroll": (
        _what_waited,
        "@keyframes up{from{opacity:0}}.late{opacity:1;animation:up both;animation-timeline:view();animation-range:entry 0% cover 30%}",
        f"<FORM class='late far'>{INSIDE}</form>",
        ["1", 0],
    ),
    "a control that shows nothing": (_keyboard_on, "", MARKED, ...),
    "a form that is lit": (_keyboard_on, "form:focus-within{background:#fd8}", MARKED, ...),
    "a heading of the form that is lit": (_keyboard_on, "form:focus-within h2{color:red}", MARKED, ...),
    "a mark before the form": (_keyboard_on, "main:focus-within .mark{background:#fd8}", MARKED, ...),
    "a mark after the form": (_keyboard_on, "form:focus-within + .after{background:#fd8}", MARKED, ...),
    "the main part that is lit": (_keyboard_on, "main:focus-within{background:#fd8}", MARKED, ...),
    "where it leads": (_links, "", FORM, [["rooms", "Rooms All", False]]),
    "what sends the form": (_links, "", f"<FORM method=post action=/book>{INSIDE}</form>".replace("type=button", ""), [["rooms", "Rooms All", False]]),
    "a link that sends the form": (_links, "", "<FORM method=post action=/x><a href=/y>Yes</a></form>", [["y", "Yes", True]]),
    "a form in a link": (_links, "", "<a href=/rooms>All <FORM aria-label=Search><i>rooms</i></form></a>", [["rooms", "All rooms Search", False]]),
    "a dark screen": (_dark, "@media(prefers-color-scheme:dark){form{background:#111}}", FORM, True),
    "how far a form was scrolled": (_places, "form{height:200px;overflow:auto}", f"<FORM>{INSIDE}<iframe srcdoc='<p>Map</p>'></iframe></form>", 40),
}
SAME: dict[str, list[int]] = {  # which of the two controls look as they did with the keyboard on the first
    "a control that shows nothing": [0], "a form that is lit": [], "a heading of the form that is lit": [], "a mark before the form": [],
    "a mark after the form": [], "the main part that is lit": [],
}  # fmt: skip


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def browser() -> AsyncIterator[Any]:
    async with chromium() as started:
        yield started


async def _answer(browser: Any, name: str, kind: str, owner: str) -> Any:
    ask, css, html, _ = ASKED[name]
    context = await browser.new_context(viewport={"width": 1280, "height": 800})
    try:
        page = await context.new_page()
        if ask is _in_a_frame:
            await page.set_content("<!doctype html><body><iframe width=600 height=400></iframe></body>")
        await page.frames[-1].set_content(_page(html, css, kind, owner))
        async with asyncio.timeout(SECONDS):
            return await ask(page, await World.of(page))
    finally:
        await close_browser(context)


@pytest.mark.parametrize("kind", ["input", "select"])
@pytest.mark.parametrize("name", ASKED)
async def test_what_the_fields_of_a_form_are_called_changes_nothing(name: str, kind: str, browser: Any) -> None:
    plain = await _answer(browser, name, kind, EMPTY)
    if name in SAME:
        assert plain[0] == SAME[name] and all(plain[1]) and len(plain[2]) == 2
    elif ASKED[name][3] is not ...:
        assert plain == ASKED[name][3]
    assert await _answer(browser, name, kind, LOOKED_AT) == plain
