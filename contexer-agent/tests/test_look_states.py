"""What a look sees beside the page as it stands: the pointer and the keyboard on it, the dark, its frames, where it leads.

And what it does not do twice. In a real Chromium. As in `test_look_measure.py`, each kind of finding has pages that only
look as if they had it, and those matter as much: a false alarm costs more than a miss.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium, close_browser
from contexer.look import measure
from contexer.look import states as states_module
from contexer.look.measure import LookMeter, links_of, measure_pages
from contexer.look.models import Decor, Look, PageFacts, Problem
from contexer.look.paths import MOST_LINKS, followed
from contexer.look.world import World
from contexer.verification.checks import Check, masking
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

ROOT = Path(__file__).resolve().parents[1]
BASE = "body{margin:0;font:16px/1.5 sans-serif;color:#111;background:#fff}button,.b{font:inherit;padding:10px 16px;border:0;background:#224466;color:#fff}"
PIXEL = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
ICON = "<svg width=24 height=24><circle cx=12 cy=12 r=9 /></svg>"
ALL = ["hover", "focus", "dark"]


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _no_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    """What is found is asked here, on a machine that may be busy. The tests of the limits set their own."""
    monkeypatch.setattr(measure, "STATES_SECONDS", 11.0)
    monkeypatch.setattr(measure, "DARK_SECONDS", 11.0)


@pytest.fixture(scope="module")
async def browser() -> AsyncIterator[Any]:
    async with chromium() as started:
        yield started


@pytest.fixture(scope="module")
async def shared(browser: Any) -> AsyncIterator[Any]:
    context = await browser.new_context(viewport={"width": 1280, "height": 800})
    yield await context.new_page()
    await close_browser(context)


@pytest.fixture
async def page(browser: Any) -> AsyncIterator[Any]:
    context = await browser.new_context(viewport={"width": 1280, "height": 800})
    yield await context.new_page()
    await close_browser(context)


def document(html: str, css: str = "", head: str = "") -> str:
    return f"<!doctype html><html lang=en><head><meta charset=utf-8>{head}<style>{BASE}{css}</style></head><body>{html}</body></html>"


async def look_at(page: Any, html: str, css: str = "", *, widths: tuple[int, ...] = (1280,), head: str = "", folder: Path | None = None) -> Look:
    await page.set_content(document(html, css, head))
    look = await LookMeter(folder, widths).measure(page)
    assert look.problem == ""
    return look


async def facts(page: Any, html: str, css: str = "", **how: Any) -> PageFacts:
    return (await look_at(page, html, css, **how)).pages[0]


def when(seen: PageFacts, state: str) -> list[Problem]:
    return [p for p in seen.problems if p.when == state]


def decor(seen: PageFacts, kind: str) -> list[Decor]:
    return [d for d in seen.decor if d.kind == kind]


# -- under the pointer ---------------------------------------------------------------------------------------------

TOO_PALE: dict[str, tuple[str, str, str, str]] = {  # name: (css, html, how the control is described, what was found)
    "a button that turns as pale as its text": ("button:hover{background:#ddd}", "<button>Save</button>", 'button "Save"', "1.35:1"),
    "a link that turns pale": ("a{color:#224466}a:hover{color:#bbb}", "<p>Read <a href=/a>the terms</a></p>", 'link "the terms"', "1.91:1"),
    "a text that fades": ("button:hover{opacity:.3}", "<button>Save</button>", 'button "Save"', "1.71:1"),
    "a slow change, read when it is over": ("button{transition:all 5s ease 2s}button:hover{color:#335577}", "<button>Save</button>", 'button "Save"', "1.29:1"),
    "a rule about what is around the control": ("li{padding:9px}li a{color:#224466}li:hover a{color:#ccc}", "<ul><li><a href=/a>Notes</a></ul>", 'link "Notes"', "1.60:1"),
    "a rule about a group, as a utility library writes it": (
        ".group-hover\\:pale{&:is(:where(.group):hover *){@media (hover:hover){color:#335577}}}",
        "<div class=group><button class='group-hover:pale'>Save</button></div>",
        'button "Save"',
        "1.29:1",
    ),
    "a nested rule": (".b{&:hover{color:#335577}}", "<a class=b href=/a>Save</a>", 'link "Save"', "1.29:1"),
    "a part of the control": ("button:hover span{color:#335577}", "<button><span>Save</span></button>", 'button "Save"', "1.29:1"),
    "a rule for while it is not there": ("button:not(:hover){color:#fff}button{color:#335577}", "<button>Save</button>", 'button "Save"', "1.29:1"),
    "a control of a component": (
        "",
        "<x-go></x-go><script>customElements.define('x-go',class extends HTMLElement{constructor(){super();this.attachShadow({mode:'open'}).innerHTML="
        "'<style>button{background:#246;color:#fff;border:0;padding:9px;transition:color 3s}button:hover{color:#357}</style><button>Send</button>'}})</script>",
        'button "Send"',
        "1.29:1",
    ),
}


@pytest.mark.parametrize("name", TOO_PALE)
async def test_a_text_that_gets_too_pale_under_the_pointer_is_seen(name: str, shared: Any) -> None:
    css, html, element, found = TOO_PALE[name]
    seen = await facts(shared, html, css)
    assert [(p.rule, p.element.describe(), p.found, p.needed, p.when) for p in seen.problems] == [("low-contrast", element, found, "4.5:1", "hover")]
    assert seen.tried == ALL


async def test_the_colours_said_are_those_under_the_pointer(shared: Any) -> None:
    css = "button{background:#246;color:#fff;border:0;padding:9px}button:hover{color:#357}"
    seen = await facts(shared, "<button>Save</button>", css)
    assert [(p.when, p.colours) for p in seen.problems] == [("hover", ["#335577", "#224466"])]


STILL_READ: dict[str, tuple[str, str]] = {  # name: (css, html)
    "a darker button": ("button:hover{background:#112233}", "<button>Save</button>"),
    "a light button that turns dark, text and all": ("button{background:#eee;color:#111;transition:all 4s}button:hover{background:#111;color:#fff}", "<button>Save</button>"),
    "a dark layer that slides under white text": (
        ".s{position:relative;background:#fff;color:#111;z-index:0}.s::before{content:'';position:absolute;inset:0;width:0;background:#111;z-index:-1}.s:hover{color:#fff}.s:hover::before{width:100%}",
        "<button class=s>Save</button>",
    ),
    "a dark layer over a picture": (
        "a{position:relative;display:block;width:300px;height:200px;background:#fff;color:#111}a i{position:absolute;inset:0;background:#000;opacity:0}a span{position:absolute;left:9px;top:9px}"
        "a:hover i{opacity:.8}a:hover span{color:#fff}",
        f"<a href=/a><img src='{PIXEL}' width=300 height=200 alt=Shoes><i></i><span>Shoes for the rain</span></a>",
    ),
    "stars that are filled up to the pointer": (".s{background:none;color:#111}.s:hover~.s{color:#ddd}", "<button class=s>One</button><button class='s t'>Two</button><button class='s u'>Three</button>"),
    "the others, dimmed": ("ul:hover a:not(:hover){color:#ccc}a{color:#111}", "<ul><li><a href=/a>One</a><li><a href=/b class=x>Two</a></ul>"),
    "an underline": ("a{color:#224466;text-decoration:none}a:hover{text-decoration:underline}", "<p>Read <a href=/a>the terms</a></p>"),
    "a button a tenth lighter, as utility classes write it (4.3:1)": ("button{background:#2563eb}button:hover{background:rgb(37 99 235 / .9)}", "<button>Save</button>"),
    "a button a fifth lighter (3.5:1)": ("button{background:#2563eb}button:hover{opacity:.8}", "<button>Save</button>"),
    "a disabled button": ("button:hover{color:#335577}", "<button disabled>Save</button>"),
    "a rule for another kind of screen": ("@media (hover:none){button:hover{color:#335577}}@media print{button:hover{color:#335577}}", "<button>Save</button>"),
    "a style sheet that is switched off": ("", "<style media='(max-width:300px)'>button:hover{color:#335577}</style><button>Save</button>"),
    "a class whose name only looks like the state": (".hover\\:pale{color:#fff}.hover\\:pale:active{color:#335577}", "<button class='hover:pale'>Save</button>"),
    "a text that makes room for a mark": ("button:hover span{opacity:0}", "<button><span>Save</span></button>"),
    "a control behind an open dialog": (
        "main button:hover{color:#335577}",
        "<main><button>Save</button></main><dialog id=d><p>Sure?</p><button>Yes</button></dialog><script>d.showModal()</script>",
    ),
}


@pytest.mark.parametrize("name", STILL_READ)
async def test_a_text_that_can_be_read_under_the_pointer_is_left_alone(name: str, shared: Any) -> None:
    css, html = STILL_READ[name]
    seen = await facts(shared, html, css)
    assert [(p.rule, p.element.describe(), p.found, p.when) for p in seen.problems] == []
    assert seen.tried == ALL


async def test_what_was_pale_before_is_said_once_and_not_of_the_pointer(shared: Any) -> None:
    seen = await facts(shared, "<a href=/a>Terms</a>", "a{color:#bbb;display:block;padding:9px}a:hover{color:#ccc}")
    assert [(p.rule, p.when) for p in seen.problems] == [("low-contrast", "")]


async def test_only_the_widest_page_is_pointed_at(shared: Any) -> None:
    look = await look_at(shared, "<button>Save</button>", "button:hover{color:#335577}", widths=(1280, 375, 768))
    assert [(seen.width, [p.when for p in seen.problems], seen.tried) for seen in look.pages] == [(1280, ["hover"], ALL), (375, [], []), (768, [], [])]


# -- the keyboard on a control -------------------------------------------------------------------------------------

BARE = "*{outline:none}"
# At first nothing is to be seen of it, so that no picture that is taken at once shows it by chance.
PULSE = "@keyframes pulse{0%,80%{box-shadow:none}to{box-shadow:0 0 0 6px #f80}}button{outline:none}button::after{content:'';display:inline-block;width:9px;height:9px}"
NO_FOCUS: dict[str, tuple[str, str, str]] = {  # name: (css, html, how the control is described)
    "the ring taken from everything": (BARE, "<button>Save</button>", 'button "Save"'),
    "the ring taken from the control in use": ("button:focus{outline:0}", "<button>Save</button>", 'button "Save"'),
    "a ring in no colour": ("button:focus{outline:2px solid transparent;outline-offset:2px}", "<button>Save</button>", 'button "Save"'),
    "a ring of no width": ("a:focus-visible{outline:0 solid #246}", "<p>See <a href=/a>the terms</a></p>", 'link "the terms"'),
    "a shadow in no colour": ("button:focus{outline:none;box-shadow:0 0 0 3px rgba(0,0,0,0),0 0 #0000}", "<button>Save</button>", 'button "Save"'),
    "a control that starts from nothing": ("button{all:unset;padding:9px}", "<button>Save</button>", 'button "Save"'),
    "its own style": ("", "<button style='outline:none'>Save</button>", 'button "Save"'),
    "a control that pulses with the keyboard on it and without": (PULSE + "button::after{animation:pulse 1s infinite}", "<button>Save</button>", 'button "Save"'),
    "a control beside something that turns all the time": (
        "@keyframes turn{to{rotate:1turn}}button{outline:none}i{display:inline-block;width:20px;height:4px;background:#246;animation:turn 1s infinite}",
        "<button>Save</button><i></i>",
        'button "Save"',
    ),
    "an animation that takes no time": (PULSE + "button:focus{animation:pulse 0s}", "<button>Save</button>", 'button "Save"'),
    "a box to tick that nobody sees": (
        "input{position:absolute;opacity:0;width:1px;height:1px}label{padding:9px;display:block}i{display:inline-block;width:20px;height:20px;border:1px solid #333}",
        "<label><input type=checkbox><i></i> Remember me</label>",
        'checkbox "Remember me"',
    ),
    "one further down than the screen": (BARE, "<p style='height:3000px'>Long</p><button>Save</button>", 'button "Save"'),
    "a control of a component": (
        "",
        "<x-send></x-send><script>customElements.define('x-send',class extends HTMLElement{constructor(){super();this.attachShadow({mode:'open'}).innerHTML="
        "'<style>button{outline:none;padding:9px}</style><button>Send</button>'}})</script>",
        'button "Send"',
    ),
    "one beside another that shows it": (".x{outline:none}", "<button class=x>Save</button><button>Cancel</button>", 'button "Save"'),
    "one after another whose box is lit": (
        ".f{padding:9px}.f:focus-within{background:#fd8}.f input,.x{outline:none}",
        "<div class=f><input type=checkbox aria-label=A></div><button class=x>Save</button>",
        'button "Save"',
    ),
    "a page made with React, whose root hears of everything": (
        BARE,
        "<div id=root><button>Save</button></div><script>{const r=document.getElementById('root');r._reactListening123=true;r.addEventListener('focusin',()=>{});"
        "r.firstChild['__reactProps$abc']={onClick(){}}}</script>",
        'button "Save"',
    ),
}


@pytest.mark.parametrize("name", NO_FOCUS)
async def test_a_control_that_does_not_show_the_keyboard_is_seen(name: str, shared: Any) -> None:
    css, html, element = NO_FOCUS[name]
    seen = await facts(shared, html, css)
    assert [(p.rule, p.element.describe(), p.when) for p in seen.problems] == [("hidden-focus", element, "focus")]
    assert seen.tried == ALL


SHOWN: dict[str, tuple[str, str]] = {  # name: (css, html)
    "the browser's own ring": ("", "<button>Save</button><a href=/a>Terms</a><select><option>One</select><input type=checkbox aria-label=A><details><summary>More</summary></details>"),
    "the browser's own ring, which it draws whatever its width": ("a{outline-width:0}", "<p>See <a href=/a>the terms</a></p>"),
    "a ring for the keyboard and none for the mouse": ("button:focus{outline:none}button:focus-visible{outline:3px solid #f80}", "<button>Save</button>"),
    "a ring made of a shadow": ("button{outline:none}button:focus{box-shadow:0 0 0 3px #f80}", "<button>Save</button>"),
    "a ring that comes slowly": ("button{outline:none;transition:box-shadow 5s 1s}button:focus{box-shadow:0 0 0 3px #f80}", "<button>Save</button>"),
    "a ring that comes slowly, whatever a sheet says": ("button{outline:none;transition:box-shadow 5s 1s!important}button:focus{box-shadow:0 0 0 3px #f80}", "<button>Save</button>"),
    "a ring that pulses": (PULSE + "button:focus-visible{animation:pulse 1s infinite}", "<button>Save</button>"),
    "a ring that pulses once, and is over when it is looked at": (PULSE + "button:focus{animation:pulse 10ms}", "<button>Save</button>"),
    "a part of it that pulses": (PULSE + "button:focus::after{animation:pulse 1s infinite}", "<button>Save</button>"),
    "the box around it that pulses": (PULSE + ".f{padding:9px}.f:focus-within{animation:pulse 1s infinite}", "<div class=f><button>Save</button></div>"),
    "one that pulses faster": (PULSE + "button::after{animation:pulse 4s infinite}button:focus::after{animation-duration:1s}", "<button>Save</button>"),
    "one that begins to pulse": (PULSE + "button::after{animation:pulse 1s infinite paused}button:focus::after{animation-play-state:running}", "<button>Save</button>"),
    "another border": ("button{outline:0;border:2px solid #246}button:focus{border-color:#f80}", "<button>Save</button>"),
    "another ground": ("button{outline:0}button:focus{background:#112233}", "<button>Save</button>"),
    "an underline": ("a{outline:0;text-decoration:none}a:focus{text-decoration:underline}", "<a href=/a>Terms</a>"),
    "a line drawn under it": (
        "a{outline:0;position:relative}a::after{content:'';position:absolute;left:0;bottom:-3px;height:2px;width:0;background:#246}a:focus::after{width:100%}",
        "<a href=/a>Terms</a>",
    ),
    "a larger control": ("button{outline:0}button:focus{transform:scale(1.1)}", "<button>Save</button>"),
    "another colour of the drawing in it": ("button{outline:0}button:focus svg{fill:#f80}", f"<button aria-label=Close>{ICON}</button>"),
    "the box around it": (".f{display:inline-block;padding:9px}.f button{outline:0}.f:focus-within{background:#fd8}", "<div class=f><button>Save</button></div>"),
    "a bar before it, lit by the box around both": (
        ".f button{outline:0}.bar{height:3px;background:#ccc}.f:focus-within .bar{background:#f80}",
        "<div class=f><div class=bar></div><p>Send it now</p><button>Save</button></div>",
    ),
    "a mark before it, two steps up": (
        ".f a{outline:0}i{display:inline-block;width:9px;height:9px}.f:has(:focus-visible)>i{background:#f80}",
        "<div class=f><i></i><span>Next</span><p><span><a href=/a>Terms</a></span></p></div>",
    ),
    "the box after a hidden one": (
        "input{position:absolute;opacity:0}input+i{display:inline-block;width:20px;height:20px;border:1px solid #333}input:focus+i{border-color:#f80}label{padding:9px;display:block}",
        "<label><input type=checkbox><i></i> Remember me</label>",
    ),
    "the switch after a hidden box, two steps away": (
        ".h{position:absolute;opacity:0}label{padding:9px}.t span{display:inline-block;width:40px;height:20px;background:#ccc}.h:focus-visible~.t span{box-shadow:0 0 0 2px #246}",
        "<div><input class=h type=checkbox id=q><label for=q class=t><span></span> Remember me</label></div>",
    ),
    "a label that looks for it": ("input{position:absolute;opacity:0}label{padding:9px;display:block}label:has(:focus-visible){background:#fd8}", "<label><input type=radio> One</label>"),
    "a field, which shows its caret": (BARE, "<input aria-label=Name><textarea aria-label=Text></textarea><div contenteditable=true role=textbox>Write</div><input type=date aria-label=Day>"),
    "a control the keyboard does not reach": (BARE, "<button tabindex=-1>Save</button><button disabled>Send</button><div role=button>Go</div><div inert><button>Next</button></div>"),
    "a script that draws it": (BARE, "<button>Save</button><script>document.querySelector('button').addEventListener('focus',(e)=>e.target.classList.add('ring'))</script>"),
    "a script that hears of every focus in the page": (BARE, "<button>Save</button><script>document.addEventListener('focusin',()=>{})</script>"),
    "a component that asked for it": (
        BARE,
        "<div id=root><button>Save</button></div><script>{const r=document.getElementById('root');r._reactListening123=true;r.addEventListener('focusin',()=>{});"
        "r.firstChild['__reactProps$abc']={onFocus(){}}}</script>",
    ),
    "a ring that a script takes away while a mouse is used": ("body:not(.with-keys) button:focus{outline:none}", "<button>Save</button>"),
    "the same, written on the page itself": ("[data-input=mouse] :focus{outline:none}", "<script>document.documentElement.dataset.input='mouse'</script><button>Save</button>"),
    "a link for screen readers that shows itself": (
        ".k{position:absolute;left:-9999px;outline:none}.k:focus{left:0}",
        "<a class=k href=#m>Skip to the list</a><h1 id=m>Notes</h1>",
    ),
    "a control behind an open dialog": (
        "main button{outline:none}",
        "<main><button>Save</button></main><dialog id=d><p>Sure?</p><button>Yes</button></dialog><script>d.showModal()</script>",
    ),
}


@pytest.mark.parametrize("name", SHOWN)
async def test_a_control_that_shows_the_keyboard_is_left_alone(name: str, shared: Any) -> None:
    css, html = SHOWN[name]
    seen = await facts(shared, html, css)
    assert [(p.rule, p.element.describe(), p.when) for p in seen.problems] == []
    assert seen.tried == ALL


@pytest.mark.parametrize("colour", ["#000", "#f80", "rgb(0 0 0 / 50%)", "oklch(60% 0.2 0)", "color(srgb 1 0 0)"])
async def test_a_ring_of_any_colour_is_known_without_a_picture(colour: str, shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A picture takes time, and shows nothing of a ring that comes slowly."""
    called = calls(monkeypatch)
    css = f"button{{outline:none}}button:focus{{outline:2px solid {colour}}}a{{outline:none}}a:focus{{box-shadow:0 0 0 2px {colour}}}"
    seen = await facts(shared, "<button>Save</button><a href=/a>Terms</a>", css)
    assert not when(seen, "focus") and "beforeFocus" in called and "samePixels" not in called


async def test_the_control_in_use_and_what_it_lights_up_are_not_asked_about(page: Any) -> None:
    """A check left the focus there: how the form looks with it is how it looks now, and a second one would change nothing."""
    await page.set_content(document("<form><button>Save</button><button class=c>Cancel</button></form>", "button{outline:none}form:focus-within{background:#fd8}"))
    await page.evaluate("document.querySelector('button').focus()")
    look = await LookMeter(widths=[1280]).measure(page)
    assert [p.element.describe() for p in look.pages[0].problems] == []


async def test_many_that_look_alike_are_one(shared: Any) -> None:
    rows = "".join(f"<li><button class=x>Open {n}</button></li>" for n in range(60))
    seen = await facts(shared, f"<ul>{rows}</ul><footer><button class=x>Top</button></footer>", ".x{outline:none}.x:hover{color:#335577}li,footer{padding:9px}")
    assert Counter(p.when for p in seen.problems) == {"hover": 2, "focus": 2}  # one in the list, one in the footer


# -- nothing of the page runs because of it ------------------------------------------------------------------------

COUNTS = """<script>
window.heard = {};
const hear = (what) => () => { heard[what] = (heard[what] || 0) + 1; };
for (const type of ['mouseover','mouseenter','mousemove','pointerover','pointerenter','pointermove','focus','focusin','blur','focusout','click','mousedown','keydown',
  'transitionrun','transitionstart','transitionend','transitioncancel']) {
  addEventListener(type, hear(type), true); document.addEventListener(type, hear(type), true);
  for (const el of document.querySelectorAll('button, a, .card')) el.addEventListener(type, hear(type));
}
new MutationObserver(hear('written')).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
</script>"""


async def test_a_state_that_is_taken_away_starts_no_transition_of_the_page(page: Any) -> None:
    """The state and what holds the transitions still go one after the other: at once, the page's own transition runs. That
    showed only where no frame came in between, so it is done many times."""
    css = "button{transition:all 1s}button:hover{color:#335577}"
    await page.set_content(document(f"<button>Save</button><button>Send</button>{COUNTS}", css))
    world = await World.of(page)
    plan = (await world.call("facts", measure._options(1280, states=True)))["states"]
    for _ in range(20):
        await world.call("calm", True)
        forced = await states_module._Forced.on(world, plan)
        await forced.set(range(plan["nodes"]), "hover")
        await world.call("facts", measure._options(1280))
        await states_module.release(world)
    await page.wait_for_timeout(100)
    assert await page.evaluate("heard") == {}


@pytest.mark.parametrize("hears_of_focus", [True, False])
async def test_no_script_of_the_page_hears_of_the_pointer_or_the_keyboard(page: Any, hears_of_focus: bool) -> None:
    css = (
        "button,a,.card{transition:all 1s}button:hover{color:#335577}.x{outline:none}.x:hover,.x:focus{color:#fff}.card{width:200px;height:90px;border:1px solid #ccc;border-radius:8px}"
        ".card:hover{transform:translateY(-4px)}a:focus{outline:none}"
    )
    html = f"<button>Save</button><button class=x>Send</button><p>See <a href=/a>the terms</a></p><div class=card>One</div>{COUNTS}"
    if not hears_of_focus:  # a page that listens for it may draw the focus by a script, so nothing is said of it
        html = html.replace("'focus','focusin',", "").replace("'focusout',", "")
    seen = await facts(page, html, css)
    assert Counter(p.when for p in seen.problems) == {"hover": 1, **({} if hears_of_focus else {"focus": 2})} and decor(seen, "hover-move")  # it did look
    assert await page.evaluate("heard") == {}
    assert await page.evaluate("[document.activeElement === document.body, document.querySelectorAll(':hover').length, document.adoptedStyleSheets.length]") == [True, 0, 0]
    assert await page.evaluate("[getComputedStyle(document.querySelector('.card')).transform, getComputedStyle(document.querySelector('button')).color]") == ["none", "rgb(255, 255, 255)"]


async def test_the_page_is_as_it_was_for_the_next_look(page: Any) -> None:
    await page.set_content(document("<button>Save</button><button class=x>Send</button>", "button:hover{color:#335577}.x{outline:none}@media(prefers-color-scheme:dark){body{background:#111}}"))
    before = await page.evaluate("document.documentElement.outerHTML")
    meter = LookMeter()
    first, second = await meter.measure(page), await meter.measure(page)
    assert first.pages == second.pages and len(first.pages) == 4
    assert await page.evaluate("document.documentElement.outerHTML") == before
    assert await page.evaluate("matchMedia('(prefers-color-scheme: dark)').matches") is False


# -- it has a limit --------------------------------------------------------------------------------------------------


async def test_a_page_of_very_many_kinds_of_controls_is_looked_at_in_part_and_in_time(shared: Any) -> None:
    css = "".join(f".k{n}{{outline:none;color:#ff{n:02x}ff}}.k{n}:hover{{color:#335577}}" for n in range(200))
    began = time.monotonic()
    seen = await facts(shared, "".join(f"<button class=k{n}>Open {n}</button>" for n in range(200)), css)
    took = time.monotonic() - began
    print("200 kinds of buttons:", round(took, 2), "s", Counter(p.when for p in seen.problems))
    assert took < measure.PAGE_SECONDS
    found = Counter(p.when for p in seen.problems)
    assert 0 < found["hover"] <= 24 and 0 < found["focus"] <= 24
    assert seen.tried == ["dark"]  # of the others nobody knows


def _kinds(many: int, css: str, tag: str = "button") -> tuple[str, str]:
    """``many`` elements that are each of another kind, with ``css`` for all of them."""
    return "".join(f"<{tag} class='k k{n}'>Open {n}</{tag}> " for n in range(many)), css


LOOKED_AT_IN_PART: dict[str, tuple[tuple[str, str], tuple[str, str], str]] = {  # name: (all of them, one or more too many, the state)
    "texts that get pale": (_kinds(6, ".k:hover{color:#335577}"), _kinds(7, ".k:hover{color:#335577}"), "hover"),
    "controls with a rule for the pointer": (_kinds(24, ".k:hover{background:#112233}"), _kinds(25, ".k:hover{background:#112233}"), "hover"),
    "cards that move": (
        _kinds(8, ".k{width:200px;height:90px;border:1px solid #333}.k:hover{margin-left:4px}", "section"),
        _kinds(9, ".k{width:200px;height:90px;border:1px solid #333}.k:hover{margin-left:4px}", "section"),
        "hover",
    ),
    "controls without the ring": (_kinds(24, ".k{outline:0}.k:focus{background:#112233}"), _kinds(25, ".k{outline:0}.k:focus{background:#112233}"), "focus"),
    "controls that show nothing, each on a screen of its own": (_kinds(3, ".k{outline:0;display:block;margin-bottom:2000px}"), _kinds(4, ".k{outline:0;display:block;margin-bottom:2000px}"), "focus"),
}


@pytest.mark.parametrize("name", LOOKED_AT_IN_PART)
async def test_a_state_that_was_looked_at_in_part_is_not_said_to_be_known(name: str, shared: Any) -> None:
    """Mend one of seven that get pale, and the seventh is seen for the first time: it was there before (compare.py)."""
    whole, cut, state = LOOKED_AT_IN_PART[name]
    assert (await facts(shared, *whole)).tried == ALL
    assert (await facts(shared, *cut)).tried == [one for one in ALL if one != state]


async def test_a_page_cannot_answer_more_than_it_is_asked_about_its_listeners(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The question is asked in the page's own world, where the page may have put its own ``map`` in the place of the browser's."""
    answers: list[Any] = []
    send = World.send

    async def heard(self: World, method: str, **given: Any) -> Any:
        said = await send(self, method, **given)
        if given.get("includeCommandLineAPI"):
            answers.append(said["result"].get("value"))
        return said

    monkeypatch.setattr(World, "send", heard)
    lies = "<script>Array.prototype.map = function () { return Array(1000).fill('x'.repeat(1000)); }</script>"
    listens = "<script>document.querySelector('button').addEventListener('focus', () => {})</script>"
    seen = await facts(page, f"<button>Save</button><a href=/a>Terms</a>{listens}{lies}", BARE)
    assert [p.element.describe() for p in seen.problems] == ['link "Terms"'] and seen.tried == ALL
    assert answers == ["00", "10"]  # nothing listens to the size of the window or to its scrolling; the button hears of the keyboard, the link does not


@pytest.mark.parametrize("name", ["children", "parentNode", "shadowRoot", "host"])
async def test_a_field_of_any_name_hides_no_control_that_shows_no_focus(name: str, page: Any) -> None:
    """A form answers ``form.children`` with its field of that name. One named ``parentNode`` was a walk up that never ended."""
    form = f"<form><p><input name={name} aria-label=Seats></p><p><button type=button>Look</button></p></form>"
    seen = await asyncio.wait_for(facts(page, form, "button,input{outline:none}"), 60)
    assert [p.element.name for p in seen.problems if p.rule == "hidden-focus"] == ["Look"] and seen.tried == ALL


async def test_a_state_that_takes_too_long_is_said_and_costs_the_page_nothing(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "STATES_SECONDS", 0.0)
    await shared.set_content(document("<button>Save</button>", "button:hover{color:#335577}@media(prefers-color-scheme:dark){body{background:#111}}"))
    look = await LookMeter(widths=[375, 1280]).measure(shared)
    assert look.problem == "what the pointer and the keyboard change was not looked at: it took longer than 0 s"
    assert [(seen.width, seen.scheme) for seen in look.pages] == [(375, "light"), (1280, "light"), (1280, "dark")]
    assert look.pages[1].tried == ["dark"] and not look.pages[1].problems
    monkeypatch.setattr(measure, "DARK_SECONDS", 0.0)
    look = await LookMeter(widths=[1280]).measure(shared)
    assert look.pages[0].tried == [] and "prefers dark" in look.problem


async def test_an_error_in_it_leaves_the_page_as_it_was_measured(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def breaks(*_: Any) -> None:
        raise RuntimeError("the page is another one now")

    monkeypatch.setattr(states_module, "_focus", breaks)
    await shared.set_content(document("<button>Save</button>", "button{outline:none}button:hover{color:#335577}"))
    [seen] = (look := await LookMeter(widths=[1280]).measure(shared)).pages
    assert seen.tried == ["hover", "dark"] and [p.when for p in seen.problems] == ["hover"]
    assert look.problem == "what the pointer and the keyboard change was not looked at: the page could not be read (RuntimeError)"


async def test_a_style_sheet_nobody_may_read_is_tried_all_the_same(page: Any) -> None:
    async def answer(route: Any) -> None:
        if route.request.url.endswith(".css"):
            await route.fulfill(status=200, content_type="text/css", body="button{outline:none}button:hover{color:#335577}")
        else:
            await route.fulfill(status=200, content_type="text/html", body=document("<button>Save</button>", head="<link rel=stylesheet href='https://cdn.test/a.css'>"))

    await page.route("**/*", answer)
    await page.goto("http://app.test/")
    look = await LookMeter(widths=[1280]).measure(page)
    assert [(p.rule, p.when) for p in look.pages[0].problems] == [("low-contrast", "hover"), ("hidden-focus", "focus")]


# -- cards that move ---------------------------------------------------------------------------------------------------

CARD = ".card{display:inline-block;width:220px;height:120px;margin:9px;border:1px solid #ddd;border-radius:9px;transition:transform .3s}"


async def test_cards_that_move_or_grow_are_facts_and_not_buttons(shared: Any) -> None:
    css = f"{CARD}.card:hover{{transform:translateY(-4px);box-shadow:0 9px 30px #0003}}.big:hover{{scale:1.05}}button:hover{{transform:translateY(-2px)}}.still:hover{{box-shadow:0 9px 30px #0003}}"
    html = "<div class=card>One</div><div class=card>Two</div><a href=/a class='card big'><h3>Three</h3></a><div class='card still' style='transform:none!important'>Four</div><button>Save</button>"
    seen = await facts(shared, html, css)
    # The third is 122 px high: 1.05 times that is 3.05 px more at the top, and 1.05 times 4 px up.
    assert [(d.element.describe(), d.size, d.group) for d in decor(seen, "hover-move")] == [
        ('div "One"', 4, 2),
        ('div "Two"', 4, 2),
        ('link "Three"', pytest.approx(7.25, abs=0.06), 1),
    ]
    assert decor(seen, "hover-move")[0].area == 222 * 122


async def test_a_card_that_stays_where_it_is_does_not_move(shared: Any) -> None:
    css = f"{CARD}.card:hover{{border-color:#246;background:#fafafa}}.more{{height:0;overflow:hidden}}.card:hover .more{{height:60px}}.low{{height:auto}}.g:hover .in{{transform:translateX(4px)}}"
    seen = await facts(shared, "<div class='card low'>One<div class=more>More</div></div><div class=card>Two</div><div class='card g'><span class=in>&rarr;</span></div>", css)
    assert decor(seen, "hover-move") == []


# -- in the dark -------------------------------------------------------------------------------------------------------

DARK = "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}.p{color:#333}}"


async def test_a_page_with_a_dark_mode_is_looked_at_in_it(page: Any, tmp_path: Path) -> None:
    look = await look_at(page, "<h1>Notes</h1><p class=p>Kept</p>", DARK, widths=(375, 1280), folder=tmp_path)
    assert [(seen.width, seen.scheme, seen.tried) for seen in look.pages] == [(375, "light", []), (1280, "light", ALL), (1280, "dark", [])]
    assert [(seen.scheme, [(p.rule, p.element.describe(), p.found) for p in seen.problems]) for seen in look.pages[1:]] == [
        ("light", []),
        ("dark", [("low-contrast", 'p "Kept"', "1.49:1")]),
    ]
    assert {u.value for u in look.pages[2].used if u.prop == "colour"} == {"#111111", "#eeeeee", "#333333"}
    assert set(look.shots) == {375, 1280} and look.dark_shot.endswith("-1280-dark.jpg")
    pictures = [(tmp_path / name).read_bytes() for name in (look.shots[1280], look.dark_shot)]
    assert pictures[0] != pictures[1] and all(picture[:2] == b"\xff\xd8" for picture in pictures)
    assert await page.evaluate("matchMedia('(prefers-color-scheme: dark)').matches") is False


HEARS = "matchMedia('(prefers-color-scheme:dark)').addEventListener('change',(e)=>"
CYCLES = "<h1 id=t>Party</h1><script>{let i=0;(function f(){t.style.color=`hsl(${i++%360} 60% 40%)`;requestAnimationFrame(f)})()}</script>"
ANSWERS = {
    "a slow change of its colours": ("body{transition:all 4s}" + DARK, "<p>Kept</p>"),
    "a slow change, whatever a sheet says": ("body{transition:all 4s!important}" + DARK, "<p>Kept</p>"),
    "colours that move into the dark": ("@keyframes d{to{background:#111;color:#eee}}@media(prefers-color-scheme:dark){body{animation:d 4s forwards}}", "<p>Kept</p>"),
    "a script that draws the page anew": (
        "main{background:#fff}main.d{background:#111;color:#eee}",
        f"<main><p>Kept</p></main><script>{HEARS}{{document.querySelector('main').outerHTML=`<main class=${{e.matches?'d':'l'}}><p>Kept</p></main>`}})</script>",
    ),
    "a style, on a page that changes by itself": (DARK, f"<p>Kept</p>{CYCLES}"),
    "a script, on a page that changes by itself": ("body.d{background:#111;color:#eee}", f"<p>Kept</p>{CYCLES}<script>{HEARS}document.body.classList.toggle('d',e.matches))</script>"),
    "a script": ("body.d{background:#111;color:#eee}", "<p>Kept</p><script>matchMedia('(prefers-color-scheme:dark)').addEventListener('change',(e)=>document.body.classList.toggle('d',e.matches))</script>"),
    "the browser's own dark colours": (":root{color-scheme:light dark}body{background:none;color:unset}", "<p>Kept</p>"),
    "colours that are written in pairs": (":root{color-scheme:light dark}body{background:light-dark(#fff,#111);color:light-dark(#111,#eee)}", "<p>Kept</p>"),
}


@pytest.mark.parametrize("name", ANSWERS)
async def test_a_page_answers_to_the_dark_in_many_ways(name: str, page: Any) -> None:
    css, html = ANSWERS[name]
    look = await look_at(page, html, css)
    assert [seen.scheme for seen in look.pages] == ["light", "dark"]
    assert {u.value for u in look.pages[0].used if u.prop == "colour"} != {u.value for u in look.pages[1].used if u.prop == "colour"}


BY_ITSELF = {
    "a headline that types itself": (
        "",
        "<h1 id=t></h1><p>Kept</p><script>{let i=0;setInterval(()=>{const s=document.createElement('span');s.textContent='abc '[i++%4];t.append(s)},40)}</script>",
    ),
    "a title that goes through the colours": ("", CYCLES),
    "messages that come in at the top": (
        "li:nth-child(odd){color:#a00}",
        "<ul id=t></ul><p>Kept</p><script>{let i=0;setInterval(()=>{const s=document.createElement('li');s.textContent=i++;t.prepend(s)},15)}</script>",
    ),
    "a colour that a script writes into a style sheet": (
        "h1{color:#111}",
        "<h1>Party</h1><script>{const s=document.createElement('style');s.textContent='h1{color:red}';document.head.append(s);let i=0;"
        "(function f(){s.sheet.cssRules[0].style.color=`hsl(${i++%360} 60% 40%)`;requestAnimationFrame(f)})()}</script>",
    ),
}


@pytest.mark.parametrize("name", BY_ITSELF)
async def test_a_page_that_changes_by_itself_has_no_dark_mode(name: str, page: Any) -> None:
    css, html = BY_ITSELF[name]
    look = await look_at(page, html, css)
    assert ([seen.scheme for seen in look.pages], look.pages[0].tried, look.dark_shot) == (["light"], ALL, "")


async def test_a_change_that_comes_when_the_page_is_told_of_the_dark_and_stays_is_no_dark_mode(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A part that was loaded, a message: it comes once, and by chance just then."""
    real = World.call

    async def call(self: World, name: str, argument: Any = None, *, frame: str = "") -> Any:
        said = await real(self, name, argument, frame=frame)
        if name == "asLight":
            await page.evaluate("document.body.classList.add('late')")
        return said

    monkeypatch.setattr(World, "call", call)
    look = await look_at(page, "<p>Kept</p>", ".late{background:#ffd}")
    assert [seen.scheme for seen in look.pages] == ["light"]


async def test_a_page_without_one_is_not_looked_at_again(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    called = calls(monkeypatch)
    look = await look_at(shared, "<p>Kept</p><script>addEventListener('click',()=>{})</script>", "@media(prefers-color-scheme:dark){.nobody{color:red}}")
    assert ([seen.scheme for seen in look.pages], look.pages[0].tried, look.dark_shot) == (["light"], ALL, "")
    assert called.count("look") == 1


# -- frames ------------------------------------------------------------------------------------------------------------

INSIDE = "<style>body{margin:0;font:16px sans-serif;color:#113355;background:#fff}p{color:#bbb}</style><p>Kept</p><div style='width:900px'>Total <button>Pay</button></div>"
FRAMED = {
    "index.html": "<h1>Shop</h1><iframe src=/pay/ width=400 height=300 title=Pay></iframe><iframe src='http://elsewhere.test/' width=300 height=200></iframe>"
    "<iframe src='http://elsewhere.test/count' width=1 height=1></iframe><iframe src=/pay/?hidden style='display:none'></iframe>",
    "pay/index.html": INSIDE + "<iframe src=/deep/ width=200 height=90></iframe>",
    "deep/index.html": "<h2 style='color:#ccc'>Deep</h2>",
}


def site_in(folder: Path, pages: dict[str, str]) -> StaticAppServer:
    for name, html in pages.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(document(html), encoding="utf-8")
    return StaticAppServer(folder)


async def test_the_apps_own_frames_are_part_of_the_page_and_others_are_counted(tmp_path: Path) -> None:
    meter = LookMeter(widths=[1280])
    with site_in(tmp_path / "site", FRAMED) as server:
        await measure_pages(server.url, ["/"], meter)
    [look] = meter.looks
    [seen] = look.pages
    assert look.problem == "" and seen.frames_left_out == 1  # the one of 1 x 1 px is for nobody to see
    # The frame is narrower than what is in it, and scrolls: that is no page that scrolls sideways.
    assert [(p.rule, p.element.describe(), p.element.framed) for p in seen.problems] == [("low-contrast", 'p "Kept"', True), ("low-contrast", 'heading "Deep"', True)]
    colours = {u.value: u for u in seen.used if u.prop == "colour"}
    assert colours["#113355"].element.framed and not colours["#111111"].element.framed
    assert colours["#ffffff"].count >= 3  # the page and its two frames


async def test_a_frame_that_is_written_by_the_page_is_the_apps(page: Any) -> None:
    look = await look_at(page, "<p style='height:2000px'>Long</p><iframe srcdoc=\"<p style='color:#bbb'>Kept</p><p style='height:900px'></p><button>Pay</button>\" width=300 height=200></iframe>")
    assert [(p.rule, p.element.framed) for p in look.pages[0].problems] == [("low-contrast", True)]
    assert await page.evaluate("scrollY") == 0  # to look at the button in it scrolled the page


async def test_a_page_of_frames_is_looked_at_in_part_and_says_so(page: Any) -> None:
    await page.set_content(document("".join(f"<iframe srcdoc='<p>{n}</p>' width=90 height=60></iframe>" for n in range(9))))
    look = await LookMeter(widths=[1280]).measure(page)
    assert look.problem == "it has too many elements, so only a part of it was looked at"
    assert len({u.value for u in look.pages[0].used if u.prop == "size"}) == 1 and look.pages[0].truncated


async def test_what_a_frame_says_is_masked(page: Any) -> None:
    with masking(["orchid-lantern"]):
        look = await look_at(page, "<iframe srcdoc=\"<p style='color:#bbb'>Key orchid-lantern</p>\" width=300 height=200></iframe>")
    assert look.pages[0].problems and "orchid" not in look.model_dump_json()


# -- new decorations -----------------------------------------------------------------------------------------------------


async def test_filled_controls_are_reported_with_their_fill(shared: Any) -> None:
    css = ".g{background:#4f46e5}.l{display:inline-block}.o{background:#fff;color:#111;border:1px solid #ccc}.w{background:linear-gradient(90deg,#4f46e5,#9333ea)}.s{background:rgb(79 70 229 / .2);color:#111}"
    html = (
        "<button class=g>Save</button><a href=/a class='b l g'>Start</a><button>Send</button><button class=o>Cancel</button><button class=w>Buy</button><button class=s>Soft</button>"
        "<p>Read <a href=/b style='background:#ff0'>the terms</a></p><button class=g disabled>Off</button><input type=submit value=Go class='b g'><div class=g>Not one</div>"
        "<button class=g role=switch aria-checked=true style='width:44px;height:24px'></button>"
    )
    seen = await facts(shared, html, css)
    filled = [(d.element.describe(), d.colour, d.group) for d in decor(seen, "filled-control")]
    assert filled == [
        ('button "Save"', (79, 70, 229, 1.0), 3),
        ('link "Start"', (79, 70, 229, 1.0), 3),
        ('button "Send"', (34, 68, 102, 1.0), 1),
        ("input.b.g", (79, 70, 229, 1.0), 3),
    ]


async def test_buttons_as_the_browser_draws_them_have_no_fill_of_the_apps(shared: Any) -> None:
    await shared.set_content("<!doctype html><button>Save</button><input type=button value=Go><a href=/a>Terms</a>")
    look = await LookMeter(widths=[1280]).measure(shared)
    assert decor(look.pages[0], "filled-control") == []


ROW = ".r{display:flex;gap:20px}.r>*{flex:1;padding:16px;border:1px solid #ddd;border-radius:12px}@media(max-width:600px){.r{display:block}}"


def feature(icon: str = ICON, more: str = "", words: str = "Your notes are there on every device you own.") -> str:
    return f"<div>{icon}<h3>Fast sync</h3><p>{words}</p>{more}</div>"


async def test_cards_with_an_icon_a_heading_and_a_sentence_are_counted_where_they_stand_in_a_row(shared: Any) -> None:
    rocket, leads_on = feature("<span>\U0001f680</span>"), feature(more="<a href=/m>Learn more</a>")
    html = f"<section class=r>{feature()}{rocket}{leads_on}</section>"
    look = await look_at(shared, html, ROW, widths=(375, 1280))
    assert decor(look.pages[0], "feature-card") == []  # below each other, on a phone, they are a list
    cards = decor(look.pages[1], "feature-card")
    assert [(d.element.tag, d.group) for d in cards] == [("div", 3)] * 3 and cards[0].area > 20_000


NO_FEATURES = {
    "a grid of products with pictures": f"<section class=r>{feature(f'<img src={PIXEL} width=200 height=150 alt=Shoe>') * 4}</section>",
    "numbers of a dashboard": "<section class=r>" + f"<div>{ICON}<h3>Revenue</h3><p>$45,231.89</p><p>20.1% more than in the last month</p></div>" * 3 + "</section>",
    "two of them": f"<section class=r>{feature() * 2}</section>",
    "a list of settings": "<section>" + f"<div style='display:flex;padding:16px'>{ICON}<div><h3>Mail</h3><p>Tell me when somebody answers a note of mine.</p></div><input type=checkbox></div>" * 4 + "</section>",
    "rows below each other": f"<section>{feature() * 4}</section>",
    "apps to connect": f"<section class=r>{feature(more='<button>Connect</button>') * 3}</section>",
    "articles with no drawing": f"<section class=r>{feature('') * 3}</section>",
    "people": f"<section class=r>{feature(f'<img src={PIXEL} width=48 height=48 alt=Ada>') * 3}</section>",
    "a long list": f"<section class=r style='flex-wrap:wrap'>{feature() * 16}</section>",
    "a menu": f"<nav class=r>{feature() * 3}</nav>",
}


@pytest.mark.parametrize("name", NO_FEATURES)
async def test_what_an_app_lists_are_no_feature_cards(name: str, shared: Any) -> None:
    assert decor(await facts(shared, NO_FEATURES[name], ROW), "feature-card") == []


PILL = ".p{display:inline-block;padding:4px 12px;border-radius:999px;font-size:14px;background:#e0e7ff;color:#223}h1{font-size:56px;margin:16px 0}"
EYEBROWS = {
    "a pill of words": ("<span class=p>New in version 2</span><h1>Notes for everyone</h1>", (224, 231, 255, 1.0), 56),
    "one with an emoji": ("<div><span class=p>\u2728 Introducing</span></div><h1><span>Notes</span></h1>", (224, 231, 255, 1.0), 56),
    "one that leads somewhere": ("<a class=p href=/new>See what is new &rarr;</a><h1>Notes for everyone</h1>", (224, 231, 255, 1.0), 56),
    "one with a link at its end": ("<div class=p>Our next round of funding. <a href=/news>Read more</a></div><h1>Notes</h1>", (224, 231, 255, 1.0), 56),
    "one with only an edge": ("<span class=p style='background:none;border:1px solid #99a'>Now in public beta</span><h1>Notes</h1>", None, 56),
    "one in a small page": ("<span class=p>Now in public beta</span><h1 style='font-size:24px'>Notes</h1>", (224, 231, 255, 1.0), 24),
}


@pytest.mark.parametrize("name", EYEBROWS)
async def test_a_pill_over_the_main_heading_is_seen(name: str, shared: Any) -> None:
    html, colour, size = EYEBROWS[name]
    seen = await facts(shared, f"<main>{html}<p>Words.</p></main>", PILL)
    assert [(d.colour, d.size, d.group) for d in decor(seen, "eyebrow")] == [(colour, size, 1)]


WHERE_IT_STANDS = {  # name: (html, whether it stands at the side)
    "over the first line, as on a product": ("<span class=p>Currently out of stock</span><h1>Trail running shoe</h1>", True),
    "over a short title": ("<span class=p>Vegetarian and gluten free</span><h1>Soup</h1>", True),
    "over a title as wide as it is": ("<span class=p style='width:300px'>Built for modern teams</span><h1 style='width:324px'>Notes for you and for everyone</h1>", True),
    "centred with the text": ("<div style='text-align:center'><span class=p>Built for modern teams</span><h1>Notes for everyone</h1></div>", False),
    "in a link, as a kind of thing is": ("<div style='text-align:center'><a href=/new><span class=p>Announcing version two</span></a><h1>Notes for everyone</h1></div>", True),
    "a link of its own": ("<div style='text-align:center'><span class=p><a href=/new>Announcing version two</a></span><h1>Notes for everyone</h1></div>", True),
    "centred over two lines": ("<div style='text-align:center;width:600px'><span class=p>Built for modern teams</span><h1>Notes for you and for everyone else</h1></div>", False),
    "centred by a flex box": ("<div style='display:flex;flex-direction:column;align-items:center'><span class=p>Built for modern teams</span><h1>Team notes</h1></div>", False),
}


@pytest.mark.parametrize("name", WHERE_IT_STANDS)
async def test_whether_a_pill_stands_centred_over_the_heading_is_seen(name: str, shared: Any) -> None:
    html, aside = WHERE_IT_STANDS[name]
    look = await look_at(shared, f"<main>{html}<p>Words.</p></main>", PILL, widths=(375, 1280))
    assert [[d.aside for d in decor(seen, "eyebrow")] for seen in look.pages] == [[aside], [aside]]


NO_EYEBROW = {
    "a breadcrumb": "<nav><a href=/>Home</a> / <a href=/n>All my notes</a></nav><h1>Notes</h1>",
    "a breadcrumb made of pills": "<nav><a class=p href=/>Back home</a><a class=p href=/n>All my notes</a></nav><h1>Notes</h1>",
    "a way back": "<a class=p href=/n>&larr; All my notes</a><h1>Notes</h1>",
    "the state of the thing": "<span class=p>Open</span><h1>Order 12</h1>",
    "tags": "<span class=p>In stock</span> <span class=p>Free delivery</span><h1>Shoe</h1>",
    "a button": "<button class=p>Add a note</button><h1>Notes</h1>",
    "the kind of an article": "<article style='text-align:center'><span class=p>Food and drink</span><h1>How we bake bread</h1><p>By Ann</p></article>",
    "the kind over an article": "<div style='text-align:center'><span class=p>Food and drink</span><article><h1>How we bake bread</h1></article></div>",
    "a line of text": "<p>New in version 2</p><h1>Notes</h1>",
    "a pill far above it": "<span class=p>Free delivery today</span><div style='height:200px'></div><h1>Notes</h1>",
    "a pill under it": "<h1>Notes</h1><span class=p>New in version 2</span>",
    "a pill over another heading": "<h1>Notes</h1><p>Words.</p><span class=p>New in version 2</span><h2>More</h2>",
}


@pytest.mark.parametrize("name", NO_EYEBROW)
async def test_what_else_stands_over_a_heading_is_no_eyebrow(name: str, shared: Any) -> None:
    assert decor(await facts(shared, f"<main>{NO_EYEBROW[name]}</main>", PILL), "eyebrow") == []


# -- where a page leads ------------------------------------------------------------------------------------------------


def leads(*links: tuple[str, str] | str, at: str = "http://localhost:3000/") -> list[str]:
    found = [(one, "") if isinstance(one, str) else one for one in links]
    return followed([{"href": href if ":" in href.split("/")[0] else f"http://localhost:3000{href}", "name": name, "acts": False} for href, name in found], at)


def test_the_pages_of_the_app_are_followed_each_kind_once() -> None:
    pages = ["/about", "/orders/", "/help.html", "/#/settings", "/caf%C3%A9", "/notes/new", "/About-us/our_team/press", "/app#/orders/new", "/%E8%A8%AD%E5%AE%9A", "/index.php"]
    assert leads("/", "/about#team", *pages[1:], "/orders", "/about") == pages
    assert leads("/notes", "/about", at="http://localhost:3000/notes#top") == ["/about"]  # the page itself is measured already


@pytest.mark.parametrize(
    "link",
    [
        # a number, a hash, a uuid, a mail address, or a token too short to be told from one
        "/notes/12", "/page-2", "/page2", "/n1.html", "/12", "/orders/3f2a9c1e", "/orders/6f1e0c1a-0c5b-4f6e-9d3e-2b7a5f1c9d10", "/s/x7Gh2K", "/s/xGhKdLs", "/#/orders/12",
        "/users/%31%32", "/users/ada%40example.com",
        # what asks for something, and an address of which nobody can say what it is
        "/notes?tab=x", "/#/settings?x=y", "/a/b/c/d", "/a/b#/c/d", "/notes//new", "//evil.example/a", "/.well-known/x", "/~ada", "/a,b", "/a%2Fb", "/a%00b", "/%FF", "/a;b", "/_next/x",
        "/" + "a" * 40, "http://[bad", "http://localhost:3000]/a", "http://localhost:port/a",
    ],
)  # fmt: skip
def test_an_address_that_is_not_plain_words_is_not_followed(link: str) -> None:
    """The page of one order is lost with it. ``/todos/3/complete`` completes it, under a name that no list has."""
    assert leads(link) == []


@pytest.mark.parametrize(
    "link",
    [
        "/v/api/orders", "/api", "/shop/API/orders", "/trpc/a", "/rpc/x", "/rest/items", "/graphql", "/auth/login", "/oidc/end_session", "/connect/endsession", "/session/end", "/sessions",
        "/openid/end", "/token", "/login/github", "/sign-in/google", "/signin/with/google", "/#/auth/x",
    ],
)  # fmt: skip
def test_nothing_is_opened_under_an_api_or_a_sign_in(link: str) -> None:
    assert leads(link) == []
    assert leads("/login", "/sign-in", "/authors", "/connections", "/capital") == ["/login", "/sign-in", "/authors", "/connections", "/capital"]


@pytest.mark.parametrize(
    "word",
    [
        "Log out", "logoutall", "Log me out", "End session", "Abmelden", "Se d\u00e9connecter", "Cerrar sesi\u00f3n", "Desconectarse", "Terminar sess\u00e3o", "Sair", "Esci", "Disconnettiti", "Chiudi sessione",
        "Uitloggen", "Log uit", "Wyloguj si\u0119", "Odhl\u00e1sit", "Logga ut", "Log ud", "Logg ut", "Kirjaudu ulos", "Kijelentkez\u00e9s", "Deconectare",
        "\u0391\u03c0\u03bf\u03c3\u03cd\u03bd\u03b4\u03b5\u03c3\u03b7", "\u0388\u03be\u03bf\u03b4\u03bf\u03c2", "\u0412\u044b\u0439\u0442\u0438", "\u0412\u044b\u0445\u043e\u0434", "\u0412\u0438\u0439\u0442\u0438", "\u0412\u0438\u0445\u0456\u0434",
        "\u0418\u0437\u0445\u043e\u0434", "\u00c7\u0131k\u0131\u015f", "Odjavi se",
    ],
)  # fmt: skip
def test_the_end_of_the_session_is_known_in_the_language_of_the_app(word: str) -> None:
    assert leads(("/bye", word)) == [] and leads("/" + word.replace(" ", "-")) == []


@pytest.mark.parametrize(
    "link",
    [
        "/logout", "/users/sign_out", "/account/sign-out/", "/auth/signOut", "/notes/12/delete", "/notes/delete/12", "/cart/remove/3", "/newsletter/unsubscribe", "/plan/cancel",
        "/reports/export", "/files/7/download", "/checkout", "/products/3/buy", "/password/reset", "/export.php", "/users/12/impersonate", "/api/notes", "/oauth/google",
        "/report.pdf", "/data.csv", "/feed.xml", "/logo.svg", "/app.zip",
        "https://elsewhere.test/a", "http://localhost:8000/admin", "http://ada:secret@localhost:3000/a", "mailto:ada@example.com", "tel:123", "javascript:void(0)",
        "/invite/abc", "/reset/x", "/s/eyJhbGciOi.abc.def", "/share/V1StGXR8_Z5jdHi6B-myT", "/c/9f86d081884c7d659a2feaa0c55ad015", "/users/ada@example.com", "/" + "deep/" * 60,
        ("/session", "Log out"), ("/session/end", "Sign out of all devices"), ("/n/1/x", "Delete"), ("/n/2/x", "Remove this note"), ("/x", "Export as CSV"), ("/y", "Abmelden"),
        ("/z", "L\u00f6schen"), ("/w", "Se d\u00e9connecter"), ("/v", "Cerrar sesi\u00f3n"), ("/basket", "Add to cart"),
        "/todos/complete", "/notifications/read-all", "/invoices/void", "/users/ban", "/basket/loeschen", ("/basket/milk", "\u00d7"), ("/basket/milk", "x"), ("/basket/milk", "\u2715"),
    ],
)  # fmt: skip
def test_what_may_change_something_or_is_no_page_is_not_followed(link: Any) -> None:
    assert leads(link) == []


@pytest.mark.parametrize("link", ["/orders", "/addresses", "/exports-and-imports", "/cancellations", "/resets", "/buyers", "/payments", ("/notes/new", "Add a note"), ("/n", "Logs"), ("/o", "Signs outside")])
def test_a_word_that_only_begins_like_one_of_them_is_a_page(link: Any) -> None:
    assert len(leads(link)) == 1


def test_no_more_than_a_few_links_are_kept_and_no_secret() -> None:
    names = [f"/{chr(97 + n // 26)}{chr(97 + n % 26)}-page" for n in range(200)]
    assert leads(*names) == names[:MOST_LINKS]
    with masking(["wild-orchid", "tulip bulb"]):
        assert leads("/share/wild-orchid/view", "/tulip%20bulb", "/about") == ["/about"]


async def test_the_links_of_a_page_are_read_at_its_first_width(tmp_path: Path) -> None:
    html = (
        "<nav hidden><a href=/hidden>Hidden</a></nav><a href=notes/new#top>First</a><a href=/notes/new>Second</a><a href=/about><b>About</b> us</a><a href=/old download>Old</a>"
        "<a href=/quit data-method=delete>Quit</a><a href=/x aria-label='Log out'><svg></svg></a><a href='http://elsewhere.test/'>Away</a><a>None</a><a href=''>Here</a>"
        "<svg width=9 height=9><a href=/drawn><circle r=9 /></a></svg><a href='http://[bad'>Broken</a>"
    )
    meter = LookMeter(widths=[375, 1280])
    with site_in(tmp_path / "site", {"index.html": html}) as server:
        await measure_pages(server.url, ["/"], meter)
        async with chromium() as browser:
            page = await browser.new_page()
            await page.goto(server.url)
            assert await links_of(page) == ["/notes/new", "/about", "/hidden"]
            await page.close()
            assert await links_of(page) == []
    assert meter.looks[0].links == ["/notes/new", "/about", "/hidden"] and meter.looks[0].problem == ""


MORE_THAN_A_LINK = {
    "a click that a script answers": "<a href=/x onclick='return go()'>X</a>",
    "a press": "<a href=/x onmousedown='go()'>X</a>",
    "htmx": "<a href=/x hx-get=/y>X</a>",
    "htmx, as valid HTML": "<a href=/x data-hx-target='#y'>X</a>",
    "Rails": "<a href=/x data-method=delete>X</a>",
    "Turbo": "<a href=/x data-turbo-method=post>X</a>",
    "a question before it": "<a href=/x data-turbo-confirm='Sure?'>X</a>",
    "Rails, by a script": "<a href=/x data-remote=true>X</a>",
    "Livewire": "<a href=/x wire:click.prevent=go>X</a>",
    "Alpine": "<a href=/x @click.prevent='go()'>X</a>",
    "Alpine, written out": "<a href=/x x-on:click='go()'>X</a>",
    "a file": "<a href=/x download>X</a>",
    "another window": "<a href=/x target=_blank>X</a>",
    "a window with a name": "<a href=/x target=help>X</a>",
    "the form it sends": "<form method=post action=/y><input type=hidden name=id value=3><a href=/x>X</a></form>",
    "the address of the form around it": "<form method=post action=/x><a href=/x>X</a><button>Go</button></form>",
    "a picture that says it": "<a href=/x><img alt='Log out' width=9 height=9></a>",
    "a part that says it": "<a href=/x><i aria-label='Delete'></i></a>",
}


@pytest.mark.parametrize("name", MORE_THAN_A_LINK)
async def test_a_link_that_is_more_than_a_way_to_a_page_is_not_followed(name: str, shared: Any) -> None:
    plain = "<a href=/a target=_self class=x data-discover=true>A</a><form method=post action=/z><a href=/b>B</a><input name=querySelector><button>Go</button></form><form><a href=/c>C</a></form>"
    await shared.goto("about:blank")
    await shared.route("http://app.test/**", lambda route: route.fulfill(body=document(MORE_THAN_A_LINK[name] + plain), content_type="text/html"))
    try:
        await shared.goto("http://app.test/")
        assert await links_of(shared) == ["/a", "/b", "/c"]
    finally:
        await shared.unroute_all()


async def test_every_link_of_a_page_opens_in_another_window_when_its_base_says_so(shared: Any) -> None:
    await shared.route("http://app.test/**", lambda route: route.fulfill(body=document("<a href=/a>A</a><a href=/b target=_self>B</a>", head="<base target=_blank>"), content_type="text/html"))
    try:
        await shared.goto("http://app.test/")
        assert await links_of(shared) == ["/b"]
    finally:
        await shared.unroute_all()


# -- the same state, once ------------------------------------------------------------------------------------------------

OPENS = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "no_errors"}]})
CLICKS = Check.model_validate({"steps": [{"action": "press", "value": "Tab"}], "expect": [{"kind": "no_errors"}]})
NOTES = document(
    "<h1>Notes</h1><p id=left>3 left</p><ul class=phone><li>Milk</ul><input aria-label=New><div id=r1 aria-controls=':r1:'></div>",
    ".phone{display:none}@media(max-width:600px){.phone{display:block}}@media(prefers-color-scheme:dark){body{background:#111;color:#eee}}",
)


def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of what is called in the page from now on."""
    called: list[str] = []
    real = World.call

    async def call(self: World, name: str, argument: Any = None, *, frame: str = "") -> Any:
        called.append(name)
        return await real(self, name, argument, frame=frame)

    monkeypatch.setattr(World, "call", call)
    return called


class Checks:
    """Pages as a replay opens them: each check has a context of its own."""

    def __init__(self, browser: Any, meter: LookMeter, folder: Path) -> None:
        self.browser, self.meter, self.folder = browser, meter, folder / "checks" / "add-notes"

    async def judged(self, name: str, check: Check = OPENS, before: str = "", html: str = NOTES) -> Look:
        context = await self.browser.new_context(viewport={"width": 1280, "height": 800})
        try:
            page = await context.new_page()
            await page.set_content(html)
            if before:
                await page.evaluate(before)
            await self.meter.judged(name, check, page, self.folder)
        finally:
            await close_browser(context)
        return next(look for look in self.meter.looks if look.after == f"add-notes/{name}")


@pytest.fixture
def replay(browser: Any, tmp_path: Path) -> Iterator[Checks]:
    yield Checks(browser, LookMeter(tmp_path, [375, 1280]), tmp_path)


async def test_a_page_in_the_same_state_is_not_measured_again(replay: Checks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = await replay.judged("AC-1")
    called = calls(monkeypatch)
    second = await replay.judged("AC-2", CLICKS)
    third = await replay.judged("AC-3", CLICKS)
    assert called == ["found", "found"]
    assert (first.same_as, second.same_as, third.same_as) == ("", "add-notes/AC-1", "add-notes/AC-1")
    assert (first.as_opened, second.as_opened) == (True, False)
    assert (second.path, second.pages, second.shots, second.dark_shot, second.links, second.problem) == (first.path, first.pages, first.shots, first.dark_shot, first.links, "")
    assert len(second.pages) == 3 and len(list((tmp_path / "look").iterdir())) == 3


CHANGES = {
    "a number": "document.querySelector('#left').textContent = '4 left'",
    "a colour": "document.querySelector('#left').style.color = '#123'",
    "what only a phone shows": "document.querySelector('.phone li').textContent = 'Bread'",
    "one more row": "document.querySelector('ul').append(document.createElement('li'))",
    "something typed": "document.querySelector('input').value = 'Milk'",
    "a rule of a style sheet": "document.styleSheets[0].insertRule('h1{color:#123}', document.styleSheets[0].cssRules.length)",
    "the control in use": "document.querySelector('input').focus()",
    "an attribute that a phone's style may ask for": "document.querySelector('ul').dataset.state = 'open'",
}


@pytest.mark.parametrize("what", CHANGES)
async def test_a_page_with_anything_else_in_it_is_another_state(what: str, replay: Checks) -> None:
    await replay.judged("AC-1")
    other = await replay.judged("AC-2", CLICKS, before=CHANGES[what])
    assert other.same_as == "" and len(other.pages) == 3


async def test_what_neither_the_facts_nor_a_picture_has_makes_no_other_state(replay: Checks) -> None:
    await replay.judged("AC-1")
    script = (
        "document.querySelector('#r1').setAttribute('aria-controls', ':r7:'); document.body.append(document.createComment('x'));"
        "document.body.append(Object.assign(document.createElement('input'), { type: 'hidden', value: String(Math.random()) }));"
        "document.head.append(Object.assign(document.createElement('script'), { textContent: '1' })); document.querySelector('h1').className = ''"
    )
    assert (await replay.judged("AC-2", CLICKS, before=script)).same_as == "add-notes/AC-1"
    assert (await replay.judged("AC-3", CLICKS, before="document.body.style.minHeight = '3000px'")).same_as == ""


async def test_what_a_canvas_shows_is_part_of_the_state(replay: Checks) -> None:
    html = document("<canvas width=300 height=150></canvas>")
    draws = "document.querySelector('canvas').getContext('2d').fillRect(0, 0, {}, 90)"
    await replay.judged("AC-1", html=html, before=draws.format(100))
    assert (await replay.judged("AC-2", html=html, before=draws.format(100))).same_as == "add-notes/AC-1"
    assert (await replay.judged("AC-3", html=html, before=draws.format(140))).same_as == ""


async def test_what_a_frame_shows_is_part_of_the_state(replay: Checks) -> None:
    """The facts have what the app's own frames show (measure.py: _with_frames), so two pages that differ in one are two."""
    inner = "<iframe srcdoc='&lt;b&gt;deep&lt;/b&gt;'></iframe>"
    html = document(f"<h1>Notes</h1><iframe srcdoc=\"<p>3 left</p>{inner}\"></iframe>")
    frame = "document.querySelector('iframe').contentDocument"
    await replay.judged("AC-1", html=html)
    assert (await replay.judged("AC-2", html=html)).same_as == "add-notes/AC-1"
    assert (await replay.judged("AC-3", html=html, before=f"{frame}.querySelector('p').textContent = '4 left'")).same_as == ""
    deep = f"{frame}.querySelector('iframe').contentDocument.querySelector('b').style.color = 'red'"
    assert (await replay.judged("AC-4", html=html, before=deep)).same_as == ""


async def test_a_page_with_a_frame_that_is_shut_off_is_like_no_other(replay: Checks) -> None:
    """The facts have what it shows, and a script in it may have changed that."""
    html = document("<h1>Notes</h1><iframe sandbox=allow-scripts srcdoc='<p>3 left</p>'></iframe>")
    await replay.judged("AC-1", html=html)
    assert (await replay.judged("AC-2", html=html)).same_as == ""


async def test_pictures_that_another_look_shows_are_not_deleted(replay: Checks, tmp_path: Path) -> None:
    first = await replay.judged("AC-1")
    second = await replay.judged("AC-2", CLICKS)
    third = await replay.judged("AC-3", CLICKS)
    again = await replay.judged("AC-1", before=CHANGES["a number"])
    assert [look.after for look in replay.meter.looks] == ["add-notes/AC-1", "add-notes/AC-2", "add-notes/AC-3"]
    # Those that shared its numbers keep them, and the first of them is now the one that was measured.
    assert (again.same_as, second.same_as, third.same_as) == ("", "", "add-notes/AC-2")
    assert second.shots == first.shots != again.shots
    for look in replay.meter.looks:
        assert all((tmp_path / name).is_file() for name in (*look.shots.values(), look.dark_shot))
    # When the last of them goes, its pictures go.
    await replay.judged("AC-2", CLICKS, before=CHANGES["a colour"])
    await replay.judged("AC-3", CLICKS, before=CHANGES["one more row"])
    assert not any((tmp_path / name).exists() for name in (*first.shots.values(), first.dark_shot))
    assert len(list((tmp_path / "look").iterdir())) == 9


async def test_a_check_that_is_replayed_in_the_same_state_keeps_its_look(replay: Checks, tmp_path: Path) -> None:
    first = await replay.judged("AC-1")
    await replay.judged("AC-2", CLICKS)
    again = await replay.judged("AC-1")
    assert (again.same_as, again.pages, again.shots) == ("", first.pages, first.shots)
    assert replay.meter.looks[1].same_as == "add-notes/AC-1"
    assert all((tmp_path / name).is_file() for name in again.shots.values())


async def test_a_look_that_is_not_whole_or_has_no_name_is_not_used_for_another(replay: Checks, page: Any) -> None:
    replay.meter.limit = 0.0
    assert (await replay.judged("AC-1")).problem
    replay.meter.limit = 12.0
    assert (await replay.judged("AC-2")).same_as == ""
    meter = LookMeter(widths=[1280])
    await page.set_content(NOTES)
    assert [(await meter.measure(page)).same_as for _ in range(2)] == ["", ""]


# -- what waits until somebody scrolls to it ---------------------------------------------------------------------------

SCREEN = "<section style='height:900px'><h1>Notes</h1></section>"
WATCHES = "<script>const o=new IntersectionObserver((all)=>all.forEach((e)=>{%s}),{threshold:.2});document.querySelectorAll('.r').forEach((el)=>o.observe(el))</script>"
HIDDEN = "html{scroll-behavior:smooth}section{padding:20px}.r{opacity:0;transform:translateY(40px);transition:all .8s}.in{opacity:1;transform:none}.pale{color:#bbb}"
REVEALED: dict[str, tuple[str, str]] = {  # name: (css, html); three parts below the first screen, each with one text that is too pale
    "by a class": (HIDDEN, "<section class=r><p class=pale>Part</p><p style='height:900px'></p></section>" * 3 + WATCHES % "if(e.isIntersecting)e.target.classList.add('in')"),
    "by a class that goes again": (HIDDEN, "<section class=r><p class=pale>Part</p><p style='height:900px'></p></section>" * 3 + WATCHES % "e.target.classList.toggle('in',e.isIntersecting)"),
    "by an inline style": (
        "p{height:700px}.pale{color:#bbb}",
        "<section class=r style='opacity:0;transform:translateY(40px)'><p class=pale>Part</p></section>" * 3
        + WATCHES % "if(e.isIntersecting){e.target.style.transition='opacity 1s';e.target.style.opacity='1';e.target.style.transform='none'}",
    ),
    "by a script that draws each step, and hides it again": (
        "p{height:700px}.pale{color:#bbb}",
        "<section class=r style='opacity:0'><p class=pale>Part</p></section>" * 3
        + WATCHES % "const s=e.target.style;clearInterval(e.target.t);if(!e.isIntersecting)s.opacity=0;else e.target.t=setInterval(()=>{s.opacity=Math.min(1,+s.opacity+.1)},16)",
    ),
    "by an animation that follows the scroll": (
        "@keyframes up{from{opacity:0;transform:translateY(40px)}}.r{animation:up both;animation-timeline:view();animation-range:entry 0% cover 30%}p{height:700px}.pale{color:#bbb}",
        "<section class=r><p class=pale>Part</p></section>" * 3,
    ),
    "one after the other": (
        HIDDEN + ".r:nth-child(3){transition-delay:1s}.r:nth-child(4){transition-delay:2s}",
        "".join("<section class=r><p class=pale>Part</p></section>" for _ in range(3)) + WATCHES % "if(e.isIntersecting)e.target.classList.add('in')",
    ),
    "one after the other, by a clock": (
        HIDDEN,
        "<section class=r><p class=pale>Part</p></section>" * 3
        + "<script>const all=[...document.querySelectorAll('.r')];new IntersectionObserver((s,o)=>{if(s[0].isIntersecting)all.forEach((el,i)=>setTimeout(()=>el.classList.add('in'),i*120))}).observe(all[0])</script>",
    ),
    "parts of a part": (
        HIDDEN,
        "<section class=r><h2>More</h2>" + "<div class=r><p class=pale>Part</p><p style='height:900px'></p></div>" * 3 + "</section>" + WATCHES % "if(e.isIntersecting)e.target.classList.add('in')",
    ),
    "in an app whose page is a box that scrolls": (
        HIDDEN + "body{overflow:hidden}main{height:100vh;overflow-y:auto}",
        f"<main>{SCREEN}" + "<section class=r><p class=pale>Part</p><p style='height:900px'></p></section>" * 3 + "</main>" + WATCHES % "if(e.isIntersecting)e.target.classList.add('in')",
    ),
}


@pytest.mark.parametrize("name", REVEALED)
async def test_what_shows_only_when_it_is_scrolled_to_is_measured(name: str, page: Any) -> None:
    css, html = REVEALED[name]
    look = await look_at(page, html if "<main>" in html else SCREEN + html, css, widths=(375, 1280))
    assert [[(p.rule, p.element.name, p.found) for p in seen.problems] for seen in look.pages] == [[("low-contrast", "Part", "1.91:1")] * 3] * 2
    assert await page.evaluate("[scrollY, document.querySelector('main')?.scrollTop ?? 0]") == [0, 0]


async def test_a_page_that_adds_to_itself_without_end_is_left_in_time(page: Any) -> None:
    script = (
        "const add=()=>{for(let i=0;i<4;i++){const s=document.createElement('section');s.className='r';s.innerHTML='<p>Part</p><p style=\"height:500px\"></p>';document.body.append(s);o.observe(s)}};"
        "const o=new IntersectionObserver((all)=>all.forEach((e)=>{if(e.isIntersecting&&!e.target.classList.contains('in')){e.target.classList.add('in');add()}}));add()"
    )
    await page.set_content(document(f"{SCREEN}<script>{script}</script>", HIDDEN))
    began = time.monotonic()
    look = await LookMeter(widths=[375, 1280]).measure(page)
    assert time.monotonic() - began < 9
    assert len([seen for seen in look.pages if seen.scheme == "light"]) == 2 and look.pages[0].elements > 10
    assert look.problem == "not every part that shows only when it is scrolled to was looked at"


async def test_a_page_with_nothing_of_the_kind_is_not_scrolled(shared: Any) -> None:
    """Nor one where what is hidden is nothing that waits: a menu, a mark for screen readers, a field nobody sees, the first screen."""
    html = (
        "<h1>Notes</h1><div style='position:fixed;bottom:-90px;opacity:0'>Saved</div><nav style='opacity:0;height:90px'>Menu</nav><div style='height:3000px'>Long</div>"
        "<div style='opacity:0;height:0'>Shut</div><div style='opacity:0;height:90px'></div><p style='display:none;opacity:0'>None</p><footer>End</footer>"
        "<script>window.scrolled=0;addEventListener('scroll',()=>scrolled++,true)</script>"
    )
    look = await look_at(shared, html, widths=(375, 1280))
    assert len(look.pages) == 2 and await shared.evaluate("scrolled") == 0


async def test_a_page_behind_an_open_dialog_is_not_scrolled(page: Any) -> None:
    css, html = REVEALED["by a class"]
    counts = "<dialog id=d><p>Sure?</p><button>Yes</button></dialog><script>d.showModal();window.scrolled=0;addEventListener('scroll',()=>scrolled++,true)</script>"
    look = await look_at(page, SCREEN + html + counts, css)
    assert [p.rule for p in look.pages[0].problems] == [] and await page.evaluate("[scrolled, d.open]") == [0, True]


async def test_what_stays_hidden_is_scrolled_to_once_and_stays_hidden(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    html = "<div style='height:2000px'>Long</div><div class=card>Shoes<p>More</p></div><script>window.scrolled=[];addEventListener('scroll',()=>scrolled.push(scrollY),true)</script>"
    look = await look_at(shared, html, ".card p{opacity:0;color:#bbb}.card:hover p{opacity:1}", widths=(375, 768, 1280))
    assert [seen.problems for seen in look.pages] == [[], [], []]
    assert len(await shared.evaluate("scrolled")) == 2  # there and back


async def test_how_far_a_check_scrolled_makes_no_other_state(replay: Checks) -> None:
    css, html = REVEALED["by a class"]
    revealed = document(SCREEN + html, css)
    first = await replay.judged("AC-1", html=revealed)
    script = "new Promise((done)=>{scrollTo({top:1200,behavior:'instant'});setTimeout(done,300)})"
    second = await replay.judged("AC-2", CLICKS, html=revealed, before=script)
    assert (first.same_as, second.same_as) == ("", "add-notes/AC-1")
    assert [len(seen.problems) for seen in first.pages] == [3, 3]


# -- no longer than it takes -----------------------------------------------------------------------------------------------


async def test_a_page_in_which_nothing_happens_is_measured_once_at_each_width(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    called = calls(monkeypatch)
    look = await look_at(shared, "<h1>Notes</h1><p style='color:#bbb'>Kept</p>", widths=(375, 768, 1280))
    assert all([p.rule for p in seen.problems] == ["low-contrast"] for seen in look.pages)  # a second look would see the same
    assert Counter(called) == {"found": 1, "links": 1, "look": 3, "moved": 3, "asLight": 1, "answersDark": 1, "calm": 1}


LATE = {  # the page answers the new size late, and is right only then
    "a script that waits until the size stays": "let t;addEventListener('resize',()=>{fix(false);clearTimeout(t);t=setTimeout(()=>fix(true),130)})",
    "one that hears of it from the element": "new ResizeObserver(()=>{fix(false);setTimeout(()=>fix(true),130)}).observe(document.body)",
    "one that writes a rule": "const s=document.styleSheets[0];addEventListener('resize',()=>{fix(false);setTimeout(()=>{fix(true)},140)})",
    "an animation, and what comes after it": "addEventListener('resize',()=>{fix(false);const a=p.animate([{opacity:0},{opacity:1}],3000);a.onfinish=()=>fix(true)})",
}


@pytest.mark.parametrize("name", LATE)
async def test_a_page_that_settles_late_is_measured_when_it_has(name: str, page: Any) -> None:
    script = f"const p=document.querySelector('p');const fix=(done)=>{{p.style.color=done?'#224466':'#ccc'}};{LATE[name]}"
    await page.set_content(document(f"<p>Kept</p><script>{script}</script>"))
    look = await LookMeter(widths=[375, 768, 1280]).measure(page)
    assert [[p.rule for p in seen.problems] for seen in look.pages] == [[], [], []]
    assert ["#224466" in {u.value for u in seen.used} for seen in look.pages] == [True] * 3


async def test_a_page_that_waits_for_a_clock_is_not_called_pale(page: Any) -> None:
    """Nothing happens in it for 200 ms, and nothing tells that something will."""
    script = "matchMedia('(max-width:600px)').addEventListener('change',()=>setTimeout(()=>{document.querySelector('p').style.color='#224466'},200))"
    await page.set_content(document(f"<p>Kept</p><script>{script}</script>", "@media(max-width:600px){p{color:#ccc}}"))
    look = await LookMeter(widths=[375]).measure(page)
    assert look.pages[0].problems == [] and "#224466" in {u.value for u in look.pages[0].used}


async def test_a_page_that_moves_after_it_was_measured_is_measured_again(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing says beforehand that it will: the answer comes 60 ms after the frames in which nothing happened."""
    called = calls(monkeypatch)
    script = "matchMedia('(min-width:600px)').addEventListener('change',()=>setTimeout(()=>{document.querySelector('h1').style.color='#224466'},60))"
    await page.set_content(document(f"<h1>Notes</h1><script>addEventListener('resize',()=>0);{script}</script>"))
    look = await LookMeter(widths=[375, 1280]).measure(page)
    assert [next(u.value for u in seen.used if u.role == "text") for seen in look.pages] == ["#224466", "#224466"]
    assert called.count("look") > 2


async def test_a_header_that_folds_while_the_page_is_scrolled_is_no_reason_to_begin_again(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    called = calls(monkeypatch)
    script = "addEventListener('scroll',()=>document.querySelector('header').classList.toggle('low',scrollY>10))"
    css = "header{position:sticky;top:0;height:90px;background:#eee;transition:height .3s}.low{height:40px}p{height:2000px}"
    await page.set_content(document(f"<header>Shop</header><p>Long</p><button>Save</button><script>{script}</script>", css))
    look = await LookMeter(widths=[375, 1280]).measure(page)
    assert look.problem == "" and called.count("look") <= 4


async def test_frames_and_waits_of_a_page_that_draws_nothing_end(page: Any) -> None:
    await page.set_content(document("<p>One</p><script>window.requestAnimationFrame=()=>0</script>"))
    began = time.monotonic()
    look = await LookMeter(widths=[375]).measure(page)
    assert look.pages and time.monotonic() - began < 6


async def test_the_facts_are_plain_data(shared: Any) -> None:
    look = await look_at(shared, "<button>Save</button><iframe srcdoc='<p>One</p>'></iframe>", "button{outline:none}button:hover{color:#335577}")
    assert Look.model_validate(json.loads(look.model_dump_json())) == look
    await asyncio.sleep(0)
