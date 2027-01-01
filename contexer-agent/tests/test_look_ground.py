"""What stands behind a text is read from the picture of the page where the style sheets do not tell (`look/ground.py`).

A real Chromium paints each page here. Most of these are about silence: a text nobody can judge is counted and never a
problem, and a wrong "hard to read" costs more than a missed one.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from contexer.browser.launch import chromium, close_browser
from contexer.look import ground, measure
from contexer.look.compare import absolute, findings, items_of, not_measured_again
from contexer.look.ground import Ground, Read, told
from contexer.look.measure import LookMeter
from contexer.look.models import MOST_PER_RULE, Element, Look, Looks, PageFacts, Problem
from contexer.look.world import World

pytestmark = pytest.mark.anyio

BASE = "body{margin:0;font:16px/1.5 sans-serif;color:#111;background:#fff}p,h1{margin:0}"
PIXEL = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
WORDS = "Notes, lists and plans for anyone who likes to keep them in one place."
# A band behind the words of a hero: beside them in the document, and placed under them.
HERO = ".h{position:relative;padding:40px 20px}.b{position:absolute;inset:0;background:#0f6f74}.h p,.h h1{position:relative;color:#2c4a4f}"
BAND = f"<div class=h><div class=b></div><p>{WORDS}</p></div>"
# Letters that leave less than half of their box free. On Linux those of a usual text often do.
DENSE = BAND.replace(WORDS, "MILLIMETRE WIDE LABELS")
BOLD = ".h p{font:600 12px/1.5 sans-serif;letter-spacing:-.5px}"
FAR = "<div style='height:2400px'></div>"
SEND = "<form><label>Name <input name=style></label><input name=parentElement aria-label=Town><button>Send it</button></form>"


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def a_slow_machine_has_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "GROUND_SECONDS", 20.0)
    monkeypatch.setattr(measure, "TURN_SECONDS", 20.0, raising=False)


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


def document(html: str, css: str = "") -> str:
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><style>{BASE}{css}</style></head><body>{html}</body></html>"


async def looked(page: Any, html: str, css: str = "", widths: tuple[int, ...] = (375,), limit: float = 60) -> list[PageFacts]:
    await page.set_content(document(html, css))
    look = await LookMeter(widths=widths, limit=limit).measure(page)
    assert look.problem == ""
    return look.pages


async def facts(page: Any, html: str, css: str = "", width: int = 375) -> PageFacts:
    [seen] = await looked(page, html, css, (width,))
    return seen


def _count_pictures(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The parts of the screen that pictures are taken of from now on."""
    taken: list[Any] = []
    real = ground.picture

    async def counted(world: Any, part: Any) -> str:
        taken.append(part)
        return await real(world, part)

    monkeypatch.setattr(ground, "picture", counted)
    return taken


def pale(seen: PageFacts) -> list[tuple[str, list[str]]]:
    assert {p.rule for p in seen.problems} <= {"low-contrast"}
    return [(p.found, p.colours) for p in seen.problems]


# -- what is hard to read ------------------------------------------------------------------------------------------

HARD: dict[str, tuple[str, str, str, list[str]]] = {  # name: (css, html, contrast, the two colours on the screen)
    "dark words on a solid band beside them": (HERO, BAND, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "a band that takes no clicks": (HERO + ".b{pointer-events:none}", BAND, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "a band that its parent draws": (
        ".h{position:relative;padding:40px 20px}.h::before{content:'';position:absolute;inset:0;background:#0f6f74}.h p{position:relative;color:#2c4a4f}",
        f"<div class=h><p>{WORDS}</p></div>",
        "1.61:1",
        ["#2c4a4f", "#0f6f74"],
    ),
    "a wave that is drawn": (
        HERO + ".b{background:none;width:100%;height:100%}",
        f"<div class=h><svg class=b preserveAspectRatio=none viewBox='0 0 10 10'><path fill='#0f6f74' d='M0 0H10V10H0z'/></svg><p>{WORDS}</p></div>",
        "1.61:1",
        ["#2c4a4f", "#0f6f74"],
    ),
    "large bold words": (
        HERO + ".h h1{font:900 44px/1.1 'Arial Black',Impact,sans-serif;color:#3d8d91}",
        "<div class=h><div class=b></div><h1>MWM HOME</h1></div>",
        "1.52:1",
        ["#3d8d91", "#0f6f74"],
    ),
    "small thin words": (HERO + ".h p{font:300 11px/1.4 sans-serif}", BAND, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "a card that lets the band through": (
        HERO + ".c{position:relative;background:rgb(255 255 255/.9)}.h p{color:#bbb}",
        f"<div class=h><div class=b></div><div class=c><p>{WORDS}</p></div></div>",
        "1.66:1",
        ["#bbbbbb", "#e7f1f1"],
    ),
    # A form is asked for its fields by their names, so it is read through a stand-in (`facts.js: plain`).
    "beside a form that takes no clicks": (HERO + "form{pointer-events:none;opacity:.5}", BAND + SEND, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "beside a form in a box that is shut off while it is sent": (
        HERO + ".busy{pointer-events:none;opacity:.5}",
        f"{BAND}<div class=busy>{SEND}</div>",
        "1.61:1",
        ["#2c4a4f", "#0f6f74"],
    ),
    "words that are see-through on a band": (HERO + ".h p{color:#000;opacity:.4}", BAND, "1.87:1", ["#094346", "#0f6f74"]),
    "a band under most of the words": (HERO + ".b{left:25%}", BAND, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "a band under narrow bold words": (HERO + BOLD, DENSE, "1.61:1", ["#2c4a4f", "#0f6f74"]),
    "a link that is laid over the card": (
        HERO + ".h a{position:absolute;inset:0}",
        f"<div class=h><div class=b></div><p>{WORDS}</p><a href=/notes aria-label=Notes></a></div>",
        "1.61:1",
        ["#2c4a4f", "#0f6f74"],
    ),
    "in a shadow root": (
        "",
        f"<x-a></x-a><script>document.querySelector('x-a').attachShadow({{mode:'open'}}).innerHTML=`<style>{HERO}p{{margin:0}}</style>{BAND}`</script>",
        "1.61:1",
        ["#2c4a4f", "#0f6f74"],
    ),
    # What a run left behind: a line that lost the colour of its own has that of the card it stands on now.
    "words in the very colour of the card": (
        ".c{position:relative;overflow:hidden;background:#0f6f74;padding:40px 20px;color:#fff}.c::before{content:'';position:absolute;right:-60px;top:-60px;width:200px;height:200px;"
        "border-radius:50%;background:#f2b544;opacity:.35}.c::after{content:'';position:absolute;left:-80px;bottom:-160px;width:200px;height:200px;border-radius:50%;"
        "border:40px solid rgb(255 255 255/.05)}.c div{position:relative;z-index:1}.k{font:700 13px/1.5 sans-serif;letter-spacing:.2em;color:#0f6f74}",
        "<div class=c><div><span class=k>News for members</span></div></div>",
        "1.00:1",
        ["#0f6f74", "#0f6f74"],
    ),
    "words in nearly the colour of the band": (HERO + ".h p{color:#107075}", BAND, "1.01:1", ["#107075", "#0f6f74"]),
    "words a shade off the band": (HERO + ".h p{color:#1a7a7f}", BAND, "1.16:1", ["#1a7a7f", "#0f6f74"]),
    "white words where the band went white": (HERO + ".b{background:#fff;pointer-events:none}.h p{color:#fff}", BAND, "1.00:1", ["#ffffff", "#ffffff"]),
}


@pytest.mark.parametrize("name", HARD)
async def test_a_text_that_is_hard_to_read_on_what_lies_behind_it_is_a_problem_with_both_colours(name: str, shared: Any) -> None:
    css, html, found, colours = HARD[name]
    seen = await facts(shared, html, css)
    assert (pale(seen), seen.unknown_contrast, seen.unread) == ([(found, colours)], 0, [])


async def test_a_faint_gradient_is_one_ground(shared: Any) -> None:
    seen = await facts(shared, f"<p>{WORDS}</p>", "p{background:linear-gradient(#fff,#f4f4f4);color:#ccc}")
    [(found, [ink, behind])] = pale(seen)
    assert ink == "#cccccc" and "#f4f4f4" <= behind <= "#ffffff" and 1.45 <= float(found.removesuffix(":1")) <= 1.6


# -- what can be read ----------------------------------------------------------------------------------------------

READABLE = {
    "dark words on a pale band": (HERO + ".b{background:#cfe8e6}", BAND),
    "narrow bold words in white on a dark band": (HERO + BOLD + ".h p{color:#fff}", DENSE),
    "white words on a dark band": (HERO + ".h p{color:#fff}", BAND),
    "large words that need less": (HERO + ".h h1{font-size:32px;color:#8fc3c6}", "<div class=h><div class=b></div><h1>Notes</h1></div>"),
    "white words on a dark box under the header": (
        "header{position:absolute;top:0;left:0;right:0;padding:16px;color:#fff}.hero{background:#0b1020;height:200px}",
        "<header>Acme</header><section class=hero></section>",
    ),
    "white words on a box in the same cell of a grid": (
        ".h{display:grid}.h>*{grid-area:1/1}.b{background:#0b1020;min-height:200px}p{color:#fff}",
        f"<div class=h><div class=b></div><p>{WORDS}</p></div>",
    ),
    "words on a faint grid of lines": (
        HERO + ".b{background:repeating-linear-gradient(90deg,#e8e8e8 0 1px,#fff 1px 40px)}",
        BAND,
    ),
}


@pytest.mark.parametrize("name", READABLE)
async def test_a_text_that_can_be_read_on_what_lies_behind_it_is_judged_and_no_problem(name: str, shared: Any) -> None:
    css, html = READABLE[name]
    seen = await facts(shared, html, css)
    assert (pale(seen), seen.unknown_contrast, seen.unread) == ([], 0, [])


# -- what nobody can tell ------------------------------------------------------------------------------------------

LAID = ".v{position:absolute;inset:0;background:#0f6f74}"
SLOW = "<div class=h><div class=b></div><p>Slow days</p></div>"
ONE_LINE = HERO + ".h p{white-space:nowrap}"
SHORT = BAND.replace(WORDS, "Notes, lists and plans for anyone")
UNDER_THEM = ONE_LINE + ".h{padding:0;width:max-content}.h p{color:#fff}"  # the band is as high as the one line of words
UNKNOWN = {
    # The words are pale on each of these. A picture may come later or not at all, and a strong gradient is another ground at each letter.
    "a picture behind them": (HERO + ".b{width:100%;height:100%}", f"<div class=h><img class=b src='{PIXEL}' alt=''><p>{WORDS}</p></div>"),
    "a picture that did not come": (HERO + ".b{background:#fff url(/nothing.jpg)}.h p{color:#fff}", BAND),
    "a picture under a band": (HERO + ".h{background:url(/nothing.jpg)}.b{background:rgb(255 255 255/.5)}.h p{color:#fff}", BAND),
    "a film": (HERO + ".b{width:100%;height:100%}", f"<div class=h><video class=b></video><p>{WORDS}</p></div>"),
    "a strong gradient": (HERO + ".b{background:linear-gradient(90deg,#2c4a4f,#9fd0d2)}", BAND),
    "a gradient down the lines": (HERO + ".b{background:linear-gradient(#0f6f74,#fff)}", BAND),
    "stripes": (HERO + ".b{background:repeating-linear-gradient(45deg,#0f6f74 0 9px,#e8f4f4 9px 18px)}", BAND),
    "a band under half of the words": (HERO + ".b{left:50%}", BAND),
    "fine lines of a colour the words are pale on": (HERO + ".b{background:repeating-linear-gradient(90deg,#0f6f74 0 2px,#7fb5b8 2px 3px)}.h p{color:#fff}", BAND),
    "fine lines in the colour of the words": (HERO + ".b{background:repeating-linear-gradient(90deg,#0f6f74 0 3px,#fff 3px 5px)}.h p{color:#fff}", BAND),
    # What the words are lost on is as pale as they are, so how much there is of each colour says nothing: where it lies does.
    "a band that ends under the words": (UNDER_THEM + ".b{background:linear-gradient(#0f6f74 65%,#f8f8f8 65%)}", SHORT),
    "a band that fades out under the words": (UNDER_THEM + ".b{background:linear-gradient(#0f6f74 60%,#fff)}", SHORT),
    "a band that ends in steps under the words": (
        UNDER_THEM + ".b{background:linear-gradient(#0f6f74 60%,#5a9b9f 60% 68%,#86b7b9 68% 76%,#a9cccd 76% 84%,#c6dddd 84% 92%,#e0eceb 92%)}",
        SHORT,
    ),
    "slanted lines in the colour of the words": (UNDER_THEM + ".b{background:repeating-linear-gradient(45deg,#0f6f74 0 8px,#fff 8px 10px)}", SHORT),
    "level lines in the colour of the words": (UNDER_THEM + ".b{background:repeating-linear-gradient(#0f6f74 0 5px,#fff 5px 7px)}", SHORT),
    # The letters are not painted in the colour the style names, or not only.
    "a shadow around the letters": (HERO + ".h p{text-shadow:0 0 3px #fff}", BAND),
    "an outline around the letters": (HERO + ".h p{-webkit-text-stroke:1px #fff}", BAND),
    "a gradient painted into them": (HERO + ".h p{background:linear-gradient(#111,#222);background-clip:text;color:transparent}", BAND),
    "a blend": (HERO + ".h p{mix-blend-mode:difference}", BAND),
    "a filter": (HERO + ".h p{filter:brightness(6)}", BAND),
    "a mask": (HERO + ".h p{mask-image:linear-gradient(#000,transparent)}", BAND),
    "letters of another colour": (ONE_LINE + ".h p::first-line{color:#fff}", SLOW),
    # Each of these has one thing only that tells: a third colour in the letters, letters that are not in the ink, and letters
    # where there can be none.
    "a white line through the letters": (HERO + ".h p{text-decoration:line-through 4px #fff}", BAND),
    "letters half as strong as their colour": (ONE_LINE + ".h p::first-line{color:#196267}", SLOW),
    "white letters that are said to be in the colour of the band": (ONE_LINE + ".h p{color:#0f6f74}.h p::first-line{color:#fff}", SLOW),
    "a faded card in the band's colour": (
        HERO + ".c{position:relative;opacity:.5;background:#fff}",
        f"<div class=h><div class=b></div><div class=c><p>{WORDS}</p></div></div>",
    ),
    # A picture that may not have come takes its colour away with it.
    "a band cut out by a picture": (HERO + ".b{mask-image:url(/wave.svg)}", BAND),
    "a drawing out of another file": (
        HERO + ".b{background:none;width:100%;height:100%}",
        f"<div class=h><svg class=b preserveAspectRatio=none viewBox='0 0 10 10'><rect width=10 height=10 fill='#0f6f74'/><use href='/wave.svg#top'/></svg><p>{WORDS}</p></div>",
    ),
    "a picture that its parent draws": (HERO + ".b{display:none}.h::before{content:'';position:absolute;inset:0;background:#0f6f74 url(/nothing.jpg)}", BAND),
    "a band of its parent's that a picture cuts out": (
        HERO + ".b{display:none}.h::before{content:'';position:absolute;inset:0;background:#0f6f74;mask-image:url(/wave.svg)}",
        BAND,
    ),
    "a picture that is the content of what its parent draws": (HERO + ".h::before{content:url(/nothing.jpg);position:absolute;inset:0;background:#0f6f74}", BAND),
    "a band that is faded together with the words": (HERO + ".h{opacity:.6}", BAND),
}
# Of these the style sheets say that no picture of the page will tell, so none is taken.
NOT_ASKED = [
    "a picture behind them",
    "a picture that did not come",
    "a picture under a band",
    "a film",
    "a shadow around the letters",
    "an outline around the letters",
    "a gradient painted into them",
    "a blend",
    "a filter",
    "a mask",
    "a faded card in the band's colour",
    "a band cut out by a picture",
    "a drawing out of another file",
    "a picture that its parent draws",
    "a band of its parent's that a picture cuts out",
    "a picture that is the content of what its parent draws",
    "a band that is faded together with the words",
]


@pytest.mark.parametrize("name", UNKNOWN)
async def test_a_text_nobody_can_judge_is_counted_and_never_a_problem(name: str, shared: Any) -> None:
    css, html = UNKNOWN[name]
    seen = await facts(shared, html, css)
    assert (pale(seen), seen.unknown_contrast, len(seen.unread)) == ([], 1, 1)


@pytest.mark.parametrize("name", NOT_ASKED)
async def test_a_text_that_no_picture_can_tell_of_has_none_taken(name: str, shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    taken = _count_pictures(monkeypatch)
    css, html = UNKNOWN[name]
    seen = await facts(shared, html, css)
    assert (taken, pale(seen), seen.unknown_contrast) == ([], [], 1)


# The large words of the cover can be read on it, and small ones in the same colour could not.
NOTICE = HERO + LAID + ".h p{color:#fff;font-size:12px}.v{pointer-events:none;background:#7f8c8d;color:#fff;font:400 24px/1 sans-serif;padding:0 12px}"
NOTICED = "<div class=h><div class=b></div><p>Slow days in the summer</p><div class=v>We are away this week and the next one too, and then we are back again in the shop</div></div>"
COVERED = {
    "something that covers them": (HERO + LAID, f"<div class=h><div class=b></div><p>{WORDS}</p><div class=v></div></div>"),
    "a cover that takes no clicks": (HERO + LAID + ".v{pointer-events:none}", f"<div class=h><div class=b></div><p>{WORDS}</p><div class=v></div></div>"),
    "a cover in the colour of the words": (HERO + LAID + ".v{background:#2c4a4f}", f"<div class=h><div class=b></div><p>{WORDS}</p><div class=v></div></div>"),
    "such a cover that takes no clicks": (
        HERO + LAID + ".v{background:#2c4a4f;pointer-events:none}",
        f"<div class=h><div class=b></div><p>{WORDS}</p><div class=v></div></div>",
    ),
    # Its own large words are in the colour of the text below: that is all a picture shows.
    "a cover with words of its own that takes no clicks": (NOTICE, NOTICED),
    "such a cover that says so more strongly": ("@layer a{.v{pointer-events:none!important}}" + NOTICE, NOTICED),
    "such a cover that is a form": (
        "@layer a{.v{pointer-events:none!important}}" + NOTICE,
        NOTICED.replace("<div class=v>", "<form class=v>").replace("shop</div>", "shop<input type=hidden name=style></form>"),
    ),
    "a cover that is shut off": (NOTICE + ".v{pointer-events:auto}", NOTICED.replace("class=v", "class=v inert")),
    "a cover that its parent draws": (HERO + ".h::after{content:'';position:absolute;inset:0;background:#0f6f74;pointer-events:none}.h p{color:#107075}", BAND),
    "a veil": (HERO + LAID + ".v{background:rgb(255 255 255/.8);pointer-events:none}", f"<div class=h><div class=b></div><p>{WORDS}</p><div class=v></div></div>"),
}


@pytest.mark.parametrize("name", COVERED)
async def test_a_text_that_something_covers_is_not_read(name: str, shared: Any) -> None:
    css, html = COVERED[name]
    seen = await facts(shared, html, css)
    assert (pale(seen), seen.unknown_contrast, len(seen.unread)) == ([], 1, 1)


async def test_of_two_slides_on_each_other_only_the_one_on_top_is_read(shared: Any) -> None:
    """The one below has the letters of the other in its box, in its own ink: only the browser knows whose they are."""
    css = ".s{position:relative;height:200px}.s div{position:absolute;inset:0;padding:20px}.s i{position:absolute;inset:0;z-index:-1}.s p{color:#fff;position:relative}"
    slides = f"<div class=s><div style='z-index:1'><i style='background:#0f6f74'></i><p class=one>{WORDS}</p></div><div style='z-index:2'><i style='background:#f2b544'></i><p class=two>{WORDS}</p></div></div>"
    seen = await facts(shared, slides, css)
    assert [(p.element.classes, p.colours) for p in seen.problems] == [(["two"], ["#ffffff", "#f2b544"])]
    assert (seen.unknown_contrast, [one.classes for one in seen.unread]) == (1, [["one"]])


FADING = {
    "words that fade in": "p.style.opacity=(n%40)/40",
    "words that take their colour": "p.style.color=`rgb(${15+n%200},111,116)`",
    "words that come from the side": "p.style.transform=`translateX(${n%60}px)`",
    "a band that changes": "document.querySelector('.b').style.background=`hsl(${n*3%360} 60% 40%)`",
}


@pytest.mark.parametrize("name", FADING)
async def test_a_text_that_is_still_on_its_way_is_no_problem(name: str, page: Any) -> None:
    script = "<script>let n=0;const p=document.querySelector('p');setInterval(()=>{n++;" + FADING[name] + "},16)</script>"
    seen = await facts(page, BAND + script, HERO)
    assert pale(seen) == []


async def test_a_text_that_fades_in_by_a_transition_is_read_as_it_ends(page: Any) -> None:
    css = HERO + ".h p{color:#fff;opacity:0;transition:opacity 5s}.h p.on{opacity:1}"
    seen = await facts(page, BAND + "<script>requestAnimationFrame(()=>requestAnimationFrame(()=>document.querySelector('p').classList.add('on')))</script>", css)
    assert (pale(seen), seen.unknown_contrast) == ([], 0)


# What changes between the moment a page is measured and the one in which its grounds are read. The page is measured at each
# width first, so by then it has been scrolled and given another size.

COMES_IN = "<script>for(const p of document.querySelectorAll('.w')){let n=0;new IntersectionObserver(([e])=>{%s}).observe(p)}</script>"
WHITE_WORDS = HERO + ".h p{color:#fff}"


async def test_words_that_have_gone_again_are_not_judged(page: Any) -> None:
    """They come a moment after their part does, and go when it leaves the screen: to come back they take too long here."""
    script = COMES_IN % "clearTimeout(p.t);if(e.isIntersecting)p.t=setTimeout(()=>p.classList.add('in'),n++?600000:0);else p.classList.remove('in')"
    html = f"{BAND.replace('<p>', '<p class=w>')}{FAR}{BAND.replace(WORDS, 'Slow days in the summer')}{FAR}{script}"
    seen = await looked(page, html, WHITE_WORDS + ".w{opacity:0}.w.in{opacity:1}", (375, 768, 1280))
    assert [pale(one) for one in seen] == [[]] * 3
    assert [[one.name for one in some.unread] for some in seen] == [[WORDS], [WORDS], []]  # the widest is read first


async def test_words_that_come_back_when_they_are_scrolled_to_are_judged_there(page: Any) -> None:
    script = (
        "<script>let n=0;const p=document.querySelector('p');addEventListener('resize',()=>{if(innerWidth===375&&++n===2)p.style.opacity=0});"
        "addEventListener('scroll',()=>{if(scrollY>9)p.style.opacity=1})</script>"
    )
    seen = await looked(page, f"<div style='height:640px'></div>{BAND}{FAR}{script}", WHITE_WORDS, (375, 1280))
    assert [(pale(one), one.unknown_contrast) for one in seen] == [([], 0)] * 2


async def test_words_whose_colour_is_not_there_yet_are_not_judged(page: Any) -> None:
    turns = "<script>let n=0;addEventListener('resize',()=>{if(innerWidth===375&&++n===2)document.querySelector('p').style.color='rgb(255 255 255/0)'})</script>"
    seen = await looked(page, BAND + turns, WHITE_WORDS, (375, 1280))
    assert [(pale(one), one.unknown_contrast) for one in seen] == [([], 1), ([], 0)]


@pytest.mark.parametrize(("then", "found"), [(0.4, ([], 1)), (0.9, ([], 0)), (1, ([], 0))])
async def test_words_that_are_half_way_to_being_seen_are_not_called_pale(then: float, found: Any, page: Any) -> None:
    """They come step by step, and each step takes longer than the look."""
    steps = f"<script>let n=0;const p=document.querySelector('p');addEventListener('resize',()=>{{if(innerWidth===375&&++n===2)p.style.opacity={then}}})</script>"
    [seen, _] = await looked(page, BAND + steps, WHITE_WORDS + ".h p{opacity:.2}", (375, 1280))
    assert (pale(seen), seen.unknown_contrast) == found


@pytest.mark.parametrize(("css", "found"), [
    (".h p{color:#fff;opacity:.15}", ([], 1)),  # it waits for its turn, which may come a moment after it was scrolled to
    (".h p{color:#fff}.w{opacity:.25}", ([], 1)),
    (".h p{color:rgb(255 255 255/.15)}", ([("1.36:1", ["#338589", "#0f6f74"])], 0)),  # a colour somebody chose
    (".h p{color:#fff;opacity:.4}", ([("2.23:1", ["#6fa9ac", "#0f6f74"])], 0)),
])
async def test_words_that_are_hardly_there_wait_for_their_turn(css: str, found: Any, shared: Any) -> None:
    html = f"<div class=h><div class=b></div><div class=w><p>{WORDS}</p></div></div>"
    seen = await facts(shared, html, HERO + ".w{position:relative}" + css)
    assert (pale(seen), seen.unknown_contrast) == found


async def test_words_that_are_clearer_once_they_are_scrolled_to_are_judged(page: Any) -> None:
    script = COMES_IN % "if(e.isIntersecting)p.classList.add('in')"
    seen = await facts(page, f"{FAR}{BAND.replace('<p>', '<p class=w>')}{FAR}{script}", WHITE_WORDS + ".w{opacity:.15;transition:opacity .3s}.w.in{opacity:1}")
    assert (pale(seen), seen.unknown_contrast) == ([], 0)


async def test_other_words_than_those_that_were_measured_are_not_judged(page: Any) -> None:
    """A quote that turns, each on a band of its own: the first can be read, and it is not to be given the colours of the second."""
    turns = (
        "<script>let n=0;addEventListener('resize',()=>{if(innerWidth===375&&++n===2){document.querySelector('p').firstChild.data='Bring a coat and a good book';"
        "document.querySelector('.b').style.background='#d5d7db'}})</script>"
    )
    seen = await looked(page, SLOW + turns, WHITE_WORDS, (375, 1280))
    assert [(pale(one), [text.name for text in one.unread]) for one in seen] == [([], ["Slow days"]), ([], [])]


# A photo that shows late, on a pale ground until then. None of them ever comes here: that is as it is in the moment before.
LATE_PHOTO = {
    "a band that asks for it": (".b.in{background-image:url(/photo.jpg)}", BAND, "b.classList.add('in')"),
    "a band that asks for it by a script": ("", BAND, "b.style.backgroundImage='url(/photo.jpg)'"),
    "a picture that is put in": (".b img{width:100%;height:100%}", BAND, "b.innerHTML='<img src=/photo.jpg alt>'"),
    "a picture that is put in under the pale ground": (".h img{position:absolute;inset:0;width:100%;height:100%}", BAND, "b.insertAdjacentHTML('beforebegin','<img src=/photo.jpg alt>')"),
    "one that the words themselves are given": (".h p.in{background-image:url(/photo.jpg)}", BAND, "b.nextElementSibling.classList.add('in')"),
    "one that its parent draws": (".h.in::after{content:'';position:absolute;inset:0;z-index:0;background:url(/photo.jpg)}.h p{z-index:1}", BAND, "b.parentElement.classList.add('in')"),
    "a drawing that is given one": (".b svg{width:100%;height:100%}", BAND, "b.innerHTML='<svg><image href=/photo.jpg width=100% height=100% /></svg>'"),
    "a picture nobody sees until it has loaded": (
        ".h img{position:absolute;inset:0;width:100%;height:100%;opacity:0;transition:opacity .5s}",
        BAND.replace("<p>", "<img src=/photo.jpg alt onload='this.style.opacity=1'><p>"),
        "",
    ),
    "a picture that is hidden until it has loaded": (
        ".h img{position:absolute;inset:0;width:100%;height:100%;visibility:hidden}",
        BAND.replace("<p>", "<img src=/photo.jpg alt onload=\"this.style.visibility='visible'\"><p>"),
        "",
    ),
}


@pytest.mark.parametrize("name", LATE_PHOTO)
async def test_the_ground_a_photo_will_cover_is_not_the_one_of_the_text(name: str, page: Any) -> None:
    css, html, script = LATE_PHOTO[name]
    watch = f"<script>const b=document.querySelector('.b');new IntersectionObserver(([e],o)=>{{if(e.isIntersecting){{{script};o.disconnect()}}}}).observe(b)</script>" if script else ""

    async def answer(route: Any) -> None:
        if "photo" in route.request.url:
            await route.fulfill(status=404, body="")
        else:
            await route.fulfill(content_type="text/html", body=document(f"{FAR}{html}{FAR}{watch}", WHITE_WORDS + ".b{background:#e5e7eb}" + css))

    await page.route("**/*", answer)
    await page.goto("http://app.test/")
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    assert [(pale(seen), seen.unknown_contrast, len(seen.unread)) for seen in look.pages] == [([], 1, 1)] * 2


DARK_PHOTO = "<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><rect width='64' height='64' fill='#112233'/></svg>"
ONCE = "<script>const b=document.querySelector('.b');new IntersectionObserver(([e],o)=>{if(e.isIntersecting){o.disconnect();(async()=>{%s})()}}).observe(b)</script>"
ASKED_FOR = {  # when the band is scrolled to: what stands behind the words until it has come is not their ground
    "a photo that is put in once it is there": "const i=new Image();i.onload=()=>{b.style.background='url(/photo.svg)'};i.src='/photo.svg'",
    "one that is put in once it is decoded": "const i=new Image();i.src='/photo.svg';await i.decode();b.style.background='url(/photo.svg)'",
    "an image that is put in once it is there": "const i=new Image();i.onload=()=>b.append(i);i.src='/photo.svg';i.style.cssText='width:100%;height:100%'",
    "the address of a photo": "const a=await(await fetch('/data')).text();b.style.background=`url(${a})`",
    "a colour": "b.style.background=await(await fetch('/data')).text()",
    "a colour, asked for as one used to": "const x=new XMLHttpRequest();x.onload=()=>{b.style.background='#112233'};x.open('GET','/data');x.send()",
    "a colour, asked for by a question that is sent": "b.style.background=await(await fetch('/data',{method:'POST',body:'{}'})).text()",
    "a part of the app": "const s=document.createElement('script');s.src='/part.js';document.head.append(s)",
    "nothing, but it waits a moment": "setTimeout(()=>{b.style.background='#112233'},300)",
}


async def _served(page: Any, html: str, css: str, late: float = 0.0) -> None:
    """``html`` as a page of an app that answers everything else after ``late`` seconds."""

    async def answer(route: Any) -> None:
        url = route.request.url
        if url.endswith("/"):
            return await route.fulfill(content_type="text/html", body=document(html, css))
        await asyncio.sleep(late)
        kind = "image/svg+xml" if url.endswith("svg") else "text/javascript" if url.endswith("js") else "text/plain"
        await route.fulfill(content_type=kind, body={"image/svg+xml": DARK_PHOTO, "text/javascript": "b.style.background='#112233'"}.get(kind, "#112233"))

    await page.route("**/*", answer)
    await page.goto("http://app.test/")


@pytest.mark.parametrize(("name", "late"), [(name, late) for name, script in ASKED_FOR.items() for late in ((0.0, 0.25, 0.7) if "src=" in script else (0.0,))])
async def test_what_the_page_asks_for_when_it_is_scrolled_to_is_waited_for(name: str, late: float, page: Any) -> None:
    await _served(page, FAR + BAND + FAR + ONCE % ASKED_FOR[name], WHITE_WORDS + ".b{background:#e5e7eb}", late)
    began = time.monotonic()
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    print(name, late, [(seen.unknown_contrast, seen.cut_short) for seen in look.pages], round(time.monotonic() - began, 2), "s")
    assert [pale(seen) for seen in look.pages] == [[], []]
    # What the page asks its server for gets no answer while it is measured, so nobody can say what will stand there.
    data = "/data" in ASKED_FOR[name]
    assert [(seen.unknown_contrast, seen.cut_short) for seen in look.pages] == [(1, False)] * 2 or not data
    assert time.monotonic() - began < 15  # 20 s for each width are not used up


async def test_what_is_shown_part_by_part_can_wait_for_its_data(page: Any) -> None:
    """It was scrolled to before, because nobody saw it until then: what it asked for at that time is still to come."""
    band = BAND.replace("<div class=h>", "<div class='h w'>")
    script = ONCE % "b.parentElement.style.opacity=1;b.style.background=await(await fetch('/data')).text()"
    await _served(page, FAR + band + FAR + script, WHITE_WORDS + ".b{background:#e5e7eb}.w{opacity:0}")
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    assert [(pale(seen), seen.unknown_contrast) for seen in look.pages] == [([], 1)] * 2


async def test_what_was_read_before_the_page_asked_for_something_is_judged(page: Any) -> None:
    """The words at its top are pale, and the part below them asks for its data. After that nobody can say what a text stands on."""
    second = ONCE.replace("querySelector('.b')", "querySelectorAll('.b')[1]")
    await _served(page, BAND + FAR + BAND + second % ASKED_FOR["a colour"], HERO)
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    assert [(pale(seen), seen.unknown_contrast, seen.cut_short) for seen in look.pages] == [([], 2, False), ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 1, False)]


async def test_a_picture_that_never_comes_does_not_take_more_than_the_time_there_is(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "GROUND_SECONDS", 2.0)
    await _served(page, BAND + FAR + BAND + FAR + ONCE.replace("querySelector('.b')", "querySelectorAll('.b')[1]") % ASKED_FOR["a photo that is put in once it is there"], HERO, 30)
    began = time.monotonic()
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    took = time.monotonic() - began
    assert [(pale(seen), seen.unknown_contrast, seen.cut_short) for seen in look.pages][1] == ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 1, True)
    assert took < 9


NOT_BEHIND_IT = {
    "a picture that has come and changed nothing": "new Image().src='/photo.svg'",
    "the next page, before anybody goes there": "fetch('/next',{headers:{'next-router-prefetch':'1'}})",
    "a word to who counts the visitors": "navigator.sendBeacon('/seen','x')",
}


@pytest.mark.parametrize("name", NOT_BEHIND_IT)
async def test_what_does_not_change_the_page_is_no_reason_to_be_silent(name: str, page: Any) -> None:
    await _served(page, FAR + BAND + FAR + BAND + ONCE % NOT_BEHIND_IT[name], HERO, 0.2)
    look = await LookMeter(widths=[375, 1280], limit=60).measure(page)
    assert [(pale(seen), seen.unknown_contrast) for seen in look.pages] == [([("1.61:1", ["#2c4a4f", "#0f6f74"])] * 2, 0)] * 2


async def test_what_the_page_asked_for_before_anybody_scrolled_is_no_reason_either(page: Any) -> None:
    """It loads its numbers again at each new size, and that is not because of what stands on the screen."""
    await _served(page, BAND + FAR + BAND + "<script>addEventListener('resize',()=>fetch('/data'))</script>", HERO)
    [seen] = (await LookMeter(widths=[375], limit=60).measure(page)).pages
    assert (pale(seen), seen.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])] * 2, 0)


async def test_a_photo_that_does_not_lie_behind_the_text_is_no_reason_to_be_silent(shared: Any) -> None:
    hidden = "<img src=/photo.jpg alt style='position:absolute;inset:0;width:100%;height:100%;opacity:0'>"
    card = f"<div class=h style='background:#fff'>{BAND.removeprefix('<div class=h>')}"  # solid, and above the photo
    beside = f"{BAND}<img src=/photo.jpg alt width=90 height=90 style='opacity:0'>{BAND}"
    loaded = BAND.replace("<p>", f"<img src='{PIXEL}' alt style='position:absolute;inset:0;width:100%;height:100%;opacity:0'><p>")  # shown under the pointer, say
    underlined = BAND.replace("<p>", "<p class=u>") + "<style>.u::after{content:'';position:absolute;left:0;bottom:0;width:100%;height:3px;background:url(/line.svg)}</style>"
    for html in (f"<div style='position:relative'>{hidden}{card}</div>", beside, loaded, underlined):
        seen = await facts(shared, html, HERO)
        assert (pale(seen), seen.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])] * html.count(WORDS), 0), html


async def test_a_page_has_stood_still_since_it_was_settled_and_not_since_that_began(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real, settled, calm = World.call, 0.0, []

    async def call(world: World, name: str, *given: Any, **more: Any) -> Any:
        nonlocal settled
        answer = await real(world, name, *given, **more)
        if name == "settle":
            settled = time.monotonic()
        elif name == "readTexts":
            calm.append((answer["ms"], (time.monotonic() - settled) * 1000))
        return answer

    monkeypatch.setattr(World, "call", call)
    # It writes into itself at each new size: to settle takes a tenth of a second more then. The page knows it a moment before
    # Python does, two milliseconds on a Mac of the CI.
    await looked(page, BAND + "<script>addEventListener('resize',()=>{document.body.title=innerWidth})</script>", WHITE_WORDS, (375, 1280))
    assert len(calm) == 2 and all(ms <= since + 50 for ms, since in calm), calm


# -- where on the page ---------------------------------------------------------------------------------------------


async def test_a_text_further_down_is_scrolled_to_and_the_page_is_put_back(page: Any) -> None:
    html = f"<div class=bar>Contexer</div>{FAR}<div class=in>{BAND.replace('<p>', '<p id=in>')}{FAR}</div>{FAR}{BAND}{FAR}"
    css = HERO + ".bar{position:sticky;top:0;z-index:9;height:70px;background:#0f6f74;color:#fff}.in{height:300px;overflow:auto}"
    await page.set_content(document(html, css))
    before = await page.evaluate("document.documentElement.outerHTML")
    look = await LookMeter(widths=[375], limit=60).measure(page)
    assert [pale(seen) for seen in look.pages] == [[("1.61:1", ["#2c4a4f", "#0f6f74"])] * 2]
    assert await page.evaluate("[scrollY, document.querySelector('.in').scrollTop, document.adoptedStyleSheets.length]") == [0, 0, 0]
    assert await page.evaluate("document.documentElement.outerHTML") == before


async def test_a_text_behind_a_bar_at_the_foot_of_the_screen_is_read_once_it_is_scrolled_to(shared: Any) -> None:
    html = f"<div style='height:690px'></div>{BAND}{FAR}<div class=bar>We use cookies</div>"
    seen = await facts(shared, html, HERO + ".bar{position:fixed;bottom:0;left:0;right:0;height:160px;background:#222;color:#fff}")
    assert (pale(seen), seen.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 0)


AT_THE_FOOT = "<div style='height:700px'></div>"
ON_THE_WAY = {
    # At the foot of the screen the band is still in the colour of the words.
    "a band that takes its colour while it is scrolled to": (
        "@keyframes in{from{background:#2c4a4f}to{background:#fff}}.b{animation:in linear both;animation-timeline:view();animation-range:cover 0% cover 40%}",
        f"{AT_THE_FOOT}{BAND}{FAR}",
        "",
    ),
    # One layer lies behind the whole page, and a script gives it the colour of the section in the middle of the screen.
    "a layer that takes the colour of each section": (
        ".b{display:none}.l{position:fixed;inset:0;z-index:-1;background:#2c4a4f}",
        f"<div class=l></div>{AT_THE_FOOT}{BAND}{FAR}",
        "const l=document.querySelector('.l'),h=document.querySelector('.h');addEventListener('scroll',()=>{l.style.background=h.getBoundingClientRect().top<innerHeight*0.6?'#fff':'#2c4a4f'})",
    ),
}


@pytest.mark.parametrize("name", ON_THE_WAY)
async def test_a_text_is_pale_only_where_it_is_read(name: str, page: Any) -> None:
    """At the foot of the screen a text may stand still on a ground that nobody reads it on."""
    css, html, script = ON_THE_WAY[name]
    seen = await facts(page, f"{html}<script>{script}</script>", HERO + css)
    assert (pale(seen), seen.unknown_contrast) == ([], 0)


async def test_a_pale_text_at_the_foot_of_the_screen_is_still_one_in_the_middle_of_it(page: Any) -> None:
    seen = await facts(page, f"{AT_THE_FOOT}{BAND}{FAR}", HERO)
    assert (pale(seen), seen.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 0)
    last = await facts(page, f"<div style='height:1500px'></div>{BAND}", HERO)  # the page ends there, so that is where it is read
    assert (pale(last), last.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 0)


async def test_words_nobody_sees_further_down_are_found(shared: Any) -> None:
    seen = await facts(shared, f"{FAR}{BAND}{FAR}", HERO + ".h p{color:#0f6f74}")
    assert (pale(seen), seen.unknown_contrast) == ([("1.00:1", ["#0f6f74", "#0f6f74"])], 0)


async def test_words_that_are_written_from_right_to_left_are_read_like_any_other(shared: Any) -> None:
    html = BAND.replace(WORDS, "ملاحظات وقوائم وخطط لكل من يحب أن يحتفظ بها في مكان واحد").replace("<div class=h>", "<div class=h dir=rtl>")
    assert pale(await facts(shared, html, HERO)) == [("1.61:1", ["#2c4a4f", "#0f6f74"])]
    seen = await facts(shared, html, HERO + ".h p{color:#fff}")
    assert (pale(seen), seen.unknown_contrast) == ([], 0)


FAR_OFF = ".skip{position:absolute;left:-9999px}"
SKIP = "<a class=skip href=#main>Skip to the words</a>"
STARTS_AT_THE_RIGHT = {  # and there is more of it to the left: what the page scrolls by is counted from the right, a picture is not
    "a link nobody sees until it is asked for": (f"html{{direction:rtl}}{FAR_OFF}", SKIP),
    "with what lies to the side cut off": (f"html{{direction:rtl}}body{{overflow-x:hidden}}{FAR_OFF}", SKIP),
    "cut off by the page as well": (f"html{{direction:rtl}}html,body{{overflow-x:hidden}}{FAR_OFF}", SKIP),
    "cut off and not to be scrolled to": (f"html{{direction:rtl}}html,body{{overflow-x:clip}}{FAR_OFF}", SKIP),
    "written on the body": (f"body{{direction:rtl}}{FAR_OFF}", SKIP),
    "a menu that waits beside the page": (
        "html{direction:rtl}html,body{overflow-x:hidden}.menu{position:absolute;top:0;left:-100%;width:100%;height:600px;background:#fff}",
        "<nav class=menu><a href=/x>Prices</a></nav>",
    ),
    "wider than the screen": ("html{direction:rtl}", "<div style='width:1800px;height:9px'></div>"),
    "lines that go from the right to the left": ("html{writing-mode:vertical-rl}", "<div style='width:2500px'></div>"),
    "a zoomed page": (f"html{{direction:rtl;zoom:1.2}}{FAR_OFF}", SKIP),
}


@pytest.mark.parametrize("name", STARTS_AT_THE_RIGHT)
async def test_a_page_that_starts_at_its_right_end_is_read_where_the_text_is(name: str, shared: Any) -> None:
    """Each has white words on the band, which are read as white on white when the picture is of another part of the page."""
    css, beside = STARTS_AT_THE_RIGHT[name]
    two = f"<div class=h><div class=b></div><p>{WORDS}</p><p style='color:#fff'>Words that anybody can read on it</p></div>"
    seen = await facts(shared, two + beside + ("" if "vertical" in css else FAR + two), HERO + css)
    low = [(p.element.name[:5], p.found, p.colours) for p in seen.problems if p.rule == "low-contrast"]
    assert low == [("Notes", "1.61:1", ["#2c4a4f", "#0f6f74"])] * (1 if "vertical" in css else 2)
    assert (seen.unread, seen.unknown_contrast) == ([], 0)


async def test_a_picture_that_cannot_be_of_the_text_judges_nothing(browser: Any) -> None:
    """A phone shows a wide page smaller than it is, and then a picture is not of the place that was asked for."""
    context = await browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True)
    try:
        page = await context.new_page()
        await page.set_content(document(BAND + "<div style='width:1500px;height:9px'></div>" + FAR + BAND, WHITE_WORDS + "html{direction:rtl}"))
        [seen] = (await LookMeter(widths=[375], limit=60).measure(page)).pages
    finally:
        await close_browser(context)
    assert [p.found for p in seen.problems if p.rule == "low-contrast"] == []
    assert (len(seen.unread), seen.unknown_contrast, seen.no_picture) == (2, 2, True)


FAR_DOWN = "<div style='height:6000px'></div>"
SET_OFF = {
    "a picture that is not there": "<img loading=lazy src='/gone.png' alt=Desk width=90 height=90>",
    "a picture that is too wide": "<img loading=lazy src='/wide.svg' alt=Desk>",
    "a list that grows": "<div id=l></div><i id=s style='display:block;height:9px'></i><script>new IntersectionObserver(([e])=>{if(e.isIntersecting)"
    "l.insertAdjacentHTML('beforeend','<p style=\"color:#ddd;width:3000px\">One more</p>')}).observe(s)</script>",
}


@pytest.mark.parametrize("name", SET_OFF)
async def test_what_the_scrolling_sets_off_is_not_said_of_the_page(name: str, page: Any) -> None:
    """Before the change there may have been no such text, so nobody scrolled: at the next width it would look new."""

    async def answer(route: Any) -> None:
        if route.request.url.endswith(".svg"):
            wide = "<svg xmlns='http://www.w3.org/2000/svg' width='1900' height='90'><rect width='1900' height='90' fill='#0a0'/></svg>"
            await route.fulfill(content_type="image/svg+xml", body=wide)
        elif route.request.url.endswith(".png"):
            await route.fulfill(status=404, body="")
        else:
            await route.fulfill(content_type="text/html", body=document(f"<h1>Notes</h1>{FAR_DOWN}{BAND}{SET_OFF[name]}{FAR_DOWN}", HERO))

    await page.route("**/*", answer)
    await page.goto("http://app.test/")
    look = await LookMeter(widths=[375, 768, 1280], limit=60).measure(page)
    assert [(seen.width, pale(seen), seen.unknown_contrast) for seen in look.pages] == [(width, [("1.61:1", ["#2c4a4f", "#0f6f74"])], 0) for width in (375, 768, 1280)]
    assert page.viewport_size["width"] == 1280  # it is left as it was


async def test_the_page_is_told_of_nothing_but_the_scrolling(page: Any) -> None:
    await page.set_content(document(BAND + FAR + BAND, HERO))
    await page.set_viewport_size({"width": 375, "height": 812})
    await page.wait_for_timeout(200)
    await page.evaluate(
        "() => { window.heard = new Set(); for (const t of ['resize','blur','focus','visibilitychange','mousemove','pointermove','transitionrun','beforeprint','selectionchange'])"
        " addEventListener(t, () => heard.add(t), true); visualViewport.addEventListener('resize', () => heard.add('zoom'));"
        " new MutationObserver(() => heard.add('written')).observe(document, { subtree: true, childList: true, attributes: true, characterData: true }); }"
    )
    look = await LookMeter(widths=[375], limit=60).measure(page)
    assert len(pale(look.pages[0])) == 2
    assert await page.evaluate("[...heard]") == []


async def test_each_width_and_the_dark_are_read_for_themselves(page: Any) -> None:
    css = HERO + "@media(max-width:500px){.b{background:#cfe8e6}}@media(prefers-color-scheme:dark){body{background:#111;color:#eee}.b{background:#222}.h p{color:#333}}"
    seen = await looked(page, BAND, css, (375, 1280))
    assert [(one.width, one.scheme, pale(one)) for one in seen] == [
        (375, "light", []),
        (1280, "light", [("1.61:1", ["#2c4a4f", "#0f6f74"])]),
        (1280, "dark", [("1.25:1", ["#333333", "#222222"])]),
    ]
    assert [one.unknown_contrast for one in seen] == [0, 0, 0]


@pytest.mark.parametrize("scale", [2, 1.5])
async def test_a_screen_with_more_pixels_shows_the_same(browser: Any, scale: float) -> None:
    context = await browser.new_context(viewport={"width": 375, "height": 812}, device_scale_factor=scale)
    try:
        seen = await facts(await context.new_page(), BAND + FAR + BAND, HERO)
    finally:
        await close_browser(context)
    assert (pale(seen), seen.unknown_contrast) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])] * 2, 0)


async def test_what_somebody_marked_is_not_read_as_a_band(page: Any) -> None:
    await page.set_content(document(BAND, HERO))
    await page.evaluate("getSelection().selectAllChildren(document.querySelector('p'))")
    [seen] = (await LookMeter(widths=[375], limit=60).measure(page)).pages
    assert (pale(seen), seen.unknown_contrast) == ([], 1)
    # White words, in a page that gives what is marked a pale ground and leaves the letters as they are.
    await page.set_content(document(BAND, WHITE_WORDS + "::selection{background:#ddd}"))
    await page.evaluate("getSelection().selectAllChildren(document.querySelector('p'))")
    [seen] = (await LookMeter(widths=[375], limit=60).measure(page)).pages
    assert (pale(seen), seen.unknown_contrast) == ([], 1)


async def test_the_name_of_a_pale_text_is_masked_like_any_other(shared: Any) -> None:
    from contexer.verification.checks import masking

    with masking(["wild orchid!"]):
        seen = await facts(shared, "<div class=h><div class=b></div><p>The wild orchid! of the day</p></div>", HERO)
    [problem] = seen.problems
    assert "orchid" not in seen.model_dump_json() and problem.element.name


# -- what it costs -------------------------------------------------------------------------------------------------


async def test_a_page_with_no_such_text_has_no_picture_taken(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*_: Any) -> str:
        raise AssertionError("nobody needs one")

    monkeypatch.setattr(ground, "picture", never)
    seen = await facts(shared, f"<h1>Notes</h1><p>{WORDS}</p><img src='{PIXEL}' alt=Desk width=90 height=90>")
    assert (pale(seen), seen.unknown_contrast) == ([], 0)


async def test_a_page_of_five_hundred_such_texts_takes_a_few_pictures_and_says_what_is_left(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    taken = _count_pictures(monkeypatch)
    rows = "".join(f"<div class=h><div class=b></div><p>Row {n} of them all</p></div>" for n in range(500))
    began = time.monotonic()
    seen = await facts(shared, rows, HERO.replace("40px 20px", "10px 20px"))
    took = time.monotonic() - began
    print("500 texts:", len(taken), "pictures,", round(took, 2), "s,", len(seen.problems), "pale,", seen.unknown_contrast, "not judged")
    assert 0 < len(taken) <= 80  # they are what takes the time: the seconds depend on the machine
    # It names 400 of them, all of which are looked at, and as many are a problem as a page can have.
    assert (len(seen.problems), seen.unknown_contrast, seen.unread, seen.cut_short) == (MOST_PER_RULE, 100, [], True)


async def test_every_section_of_a_long_page_is_read(shared: Any) -> None:
    bands = "".join(f"<div class=h style='height:700px'><div class=b></div><p>{WORDS}</p><p style='color:#fff'>Section {n}</p></div>" for n in "abcdefghijkl")
    seen = await facts(shared, bands, HERO)
    assert (pale(seen), seen.unknown_contrast, seen.cut_short) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])] * 12, 0, False)


VEILS = {
    "a veil under a question": "<div style='position:fixed;inset:0;background:rgb(0 0 0/.5)'></div><div class=ask><p>May we keep a cookie?</p></div>",
    "a question that is open over the page": "<dialog class=ask id=d><p>May we keep a cookie?</p></dialog><script>d.showModal()</script>",
}


@pytest.mark.parametrize("name", VEILS)
async def test_nobody_scrolls_through_a_page_under_a_veil(name: str, page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """All of it is covered, wherever it is scrolled to, and that is no matter of time. What lies on the veil is read."""
    taken = _count_pictures(monkeypatch)
    ask = ".ask{position:fixed;left:0;right:0;bottom:0;padding:30px;border:0}.ask::before{content:'';position:absolute;inset:0;background:#0f6f74}.ask p{position:relative;color:#2c4a4f}"
    seen = await facts(page, (BAND + FAR) * 9 + VEILS[name], WHITE_WORDS + ask)
    assert (pale(seen), seen.unknown_contrast, seen.cut_short) == ([("1.61:1", ["#2c4a4f", "#0f6f74"])], 9, False)
    assert len(taken) <= 3


async def test_a_bar_that_is_fixed_covers_only_what_lies_under_it(shared: Any) -> None:
    bar = "<div style='position:fixed;left:0;right:0;bottom:0;height:90%;background:#fff'></div>"
    shown = await facts(shared, (BAND + FAR) * 4 + bar, HERO)
    assert (len(shown.problems), shown.unknown_contrast) == (1, 3)  # the first stands above it, and each is scrolled to


async def test_as_much_is_read_as_the_time_allows(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the time a look has in earnest. How far it gets is a matter of the machine: what it has read by then counts."""
    monkeypatch.undo()
    assert measure.GROUND_SECONDS == 3.0
    rows = "".join(f"<div class=h><div class=b></div><p>Row {n} of them all</p></div>" for n in range(60))
    seen = await facts(shared, rows, HERO)
    assert len(seen.problems) + seen.unknown_contrast == 60 and seen.unknown_contrast == len(seen.unread)
    assert seen.cut_short == (seen.unknown_contrast > 0)


@pytest.mark.parametrize("way", ["no picture", "one that is no picture", "a slow one"])
async def test_a_browser_that_gives_no_picture_leaves_the_text_not_judged(way: str, shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def picture(*_: Any) -> str:
        if way == "a slow one":
            await asyncio.sleep(30)
        if way == "no picture":
            raise RuntimeError("Unable to capture screenshot")
        return "aGVsbG8="

    monkeypatch.setattr(ground, "picture", picture)
    monkeypatch.setattr(measure, "GROUND_SECONDS", 0.5)
    began = time.monotonic()
    seen = await facts(shared, BAND + "<p style='color:#ddd'>Pale by its style</p>", HERO)
    assert ([p.found for p in seen.problems], seen.unknown_contrast, len(seen.unread)) == (["1.35:1"], 1, 1)
    assert time.monotonic() - began < 25  # the picture takes 30


async def test_the_grounds_leave_the_other_widths_their_time(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def picture(*_: Any) -> str:
        await asyncio.sleep(30)
        return ""

    monkeypatch.setattr(ground, "picture", picture)
    monkeypatch.setattr(measure, "GROUND_SECONDS", 5.0)
    await shared.set_content(document(BAND, HERO))
    look = await LookMeter(widths=[375, 768, 1280], limit=8).measure(shared)
    assert ([seen.width for seen in look.pages], look.problem) == ([375, 768, 1280], "")
    assert [(seen.unknown_contrast, len(seen.unread), seen.cut_short) for seen in look.pages] == [(1, 1, True)] * 3


async def test_grounds_that_take_long_in_the_dark_do_not_undo_what_was_measured_there(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real = measure.read_grounds

    async def slow(world: World, which: str, *given: Any) -> None:
        await (asyncio.sleep(60) if which.endswith("dark") else real(world, which, *given))

    monkeypatch.setattr(measure, "read_grounds", slow)
    monkeypatch.setattr(measure, "DARK_SECONDS", 8.0)
    [light, dark] = await looked(page, BAND, HERO + "@media(prefers-color-scheme:dark){body{background:#111}}")
    assert (light.cut_short, dark.scheme, dark.unknown_contrast, dark.cut_short, dark.no_picture) == (False, "dark", 1, True, False)
    assert "dark" in light.tried


async def test_a_page_that_goes_away_leaves_its_texts_not_judged(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fails(*_: Any) -> None:
        raise RuntimeError("Execution context was destroyed")

    monkeypatch.setattr(measure, "read_grounds", fails)
    seen = await facts(shared, BAND, HERO)
    assert (pale(seen), seen.unknown_contrast, len(seen.unread)) == ([], 1, 1)
    assert (seen.cut_short, seen.no_picture) == (False, True)  # that was no matter of time


async def test_a_page_that_is_closed_leaves_no_width_that_ran_out_of_time(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def closes(*_: Any) -> None:
        await page.close()
        raise RuntimeError("Target closed")

    monkeypatch.setattr(measure, "read_grounds", closes)
    seen = await looked(page, BAND, HERO, (375, 768, 1280))
    assert [(one.unknown_contrast, len(one.unread), one.cut_short, one.no_picture) for one in seen] == [(1, 1, False, True)] * 3


async def test_an_element_that_cannot_be_read_costs_itself_and_no_other(shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real = measure.read_grounds

    async def with_a_broken_one(world: World, *given: Any) -> None:
        await world.node(
            "(() => { const { texts, through } = contexer.unread.get('375 light'); through.push({}, null); texts[0].el = {}; texts[1].nodes = null; return contexer; })()"
        )
        await real(world, *given)

    monkeypatch.setattr(measure, "read_grounds", with_a_broken_one)
    seen = await facts(shared, "".join(BAND.replace(WORDS, words) for words in ("Slow days", "Long days", "Dark days", "Late days")) + FAR + BAND, HERO)
    assert [one.name for one in seen.unread] == ["Slow days", "Long days"]
    assert ([one.element.name for one in seen.problems], seen.cut_short, seen.no_picture) == (["Dark days", "Late days", WORDS], False, False)


async def test_a_page_has_no_more_pale_texts_than_a_page_can_have(shared: Any) -> None:
    by_style = "".join(f"<p style='color:#ddd'>Pale by its style, {n} of them</p>" for n in range(MOST_PER_RULE - 1))
    seen = await facts(shared, BAND + BAND.replace(WORDS, "Slow days") + by_style, HERO)
    assert (len(seen.problems), len({one.element.name for one in seen.problems} & {WORDS, "Slow days"})) == (MOST_PER_RULE, 1)


async def test_a_text_that_is_read_twice_is_what_it_was_the_second_time() -> None:
    """Part of it was under a bar, and scrolled free of it all of it stands on something else."""

    class World:
        answers = [_read((TEAL, 0.7), covered=0.3, on_top=True, middle=True), _read((WHITE, 1.0), on_top=True, middle=True)]

        async def call(self, name: str, argument: Any = None) -> Any:
            if name == "nextTexts":
                return {"x": 0, "y": 0, "width": 9, "height": 9} if self.answers else None
            return {"found": [self.answers.pop(0).model_dump()], "calm": "1", "ms": 500.0} if name == "readTexts" else "1"

        async def send(self, *_: Any, **__: Any) -> dict[str, Any]:
            screen = {"pageX": 0, "pageY": 0, "clientWidth": 375, "clientHeight": 812}
            return {"data": "", "cssLayoutViewport": screen, "cssVisualViewport": {"scale": 1}}

    found = ground.Grounds()
    await ground.read_grounds(World(), "375 light", found, 5.0)  # type: ignore[arg-type]
    assert (found.low, found.fine) == ({}, {0})


# -- what stays where it is while the page is scrolled --------------------------------------------------------------

LAYER = ".layer{position:fixed;inset:0;z-index:-10;background:#112233}main{color:#fff}section{height:900px;padding:300px 20px;box-sizing:border-box}"
PARTS = "<main><section><h1>First words</h1></section><section><h1>Second words</h1><p>And smaller ones under them</p></section></main>"
BEHIND_ALL = {  # the page is scrolled over it, and at its top it is behind the first screen alone
    "one colour": (LAYER, "<div class=layer></div>"),
    "a faint gradient": (LAYER + ".layer{background:linear-gradient(#112233,#15263a)}", "<div class=layer></div>"),
    "drawn inside of what is fixed": (LAYER + ".layer{background:none}.layer i{position:absolute;inset:0;background:#112233}", "<div class=layer><i></i></div>"),
    "as high as the screen, below a bar": (LAYER + ".layer{top:64px}", "<div class=layer></div>"),
    "one that sticks to the screen": (LAYER + ".layer{position:sticky;top:0;height:100vh;margin-bottom:-100vh}", "<div class=layer></div>"),
}


@pytest.mark.parametrize("name", BEHIND_ALL)
async def test_a_layer_that_stays_on_the_screen_lies_behind_every_part_of_the_page(name: str, shared: Any) -> None:
    css, layer = BEHIND_ALL[name]
    for seen in await looked(shared, layer + PARTS, css, (375, 768, 1280)):
        assert (pale(seen), seen.unknown_contrast) == ([], 0), seen.width


async def test_a_text_that_is_hard_to_read_on_such_a_layer_is_named_with_its_colour(shared: Any) -> None:
    for seen in await looked(shared, "<div class=layer></div>" + PARTS, LAYER + "main{color:#334455}", (375, 1280)):
        named = pale(seen)  # each is looked at for a while, so a busy machine may not get to the last of them
        assert named == [("1.61:1", ["#334455", "#112233"])] * len(named) != [] and len(named) + seen.unknown_contrast == 3


async def test_nobody_can_say_what_is_drawn_on_such_a_layer(shared: Any) -> None:
    seen = await facts(shared, "<canvas class=layer style='width:100%;height:100%'></canvas>" + PARTS, LAYER)
    assert (pale(seen), seen.unknown_contrast) == ([], 3)


STRIPS = {
    "a bar at the head": "top:0;left:0;right:0;height:64px",
    "a question about cookies": "bottom:0;left:0;right:0;height:180px",
    "a button at the side": "right:0;top:45%;width:60px;height:80px",
    "a column beside the words": "left:0;top:0;bottom:0;width:15px",
}


@pytest.mark.parametrize("where", STRIPS.values(), ids=STRIPS)
async def test_what_takes_a_part_of_the_screen_is_no_ground_of_what_is_scrolled_under_it(where: str, shared: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    taken = _count_pictures(monkeypatch)
    seen = await facts(shared, f"<div style='position:fixed;background:#112233;{where}'></div>{FAR}<p style='padding:0 20px;color:#ccc'>{WORDS}</p>{FAR}")
    assert (pale(seen), seen.unknown_contrast, taken) == ([("1.60:1", ["#cccccc", "#ffffff"])], 0, [])


# The layer has the colour of the part that is on the screen: dark behind white words, and pale behind the others.
TURNS = "const l=document.querySelector('.layer'),d=document.querySelector('.d'),dark=()=>{const r=d.getBoundingClientRect();return r.top<400&&r.bottom>400};"
WITH_THE_PART = {
    "when it is scrolled": "addEventListener('scroll',()=>{l.style.background=dark()?'#112233':'#fafafa'})",
    "when the scrolling has stopped": "let t;addEventListener('scroll',()=>{clearTimeout(t);t=setTimeout(()=>{l.style.background=dark()?'#112233':'#fafafa'},250)})",
    "step by step": "let c=250;(function f(){c+=((dark()?17:250)-c)*.04;l.style.background=`rgb(${c|0},${c|0},${c|0})`;requestAnimationFrame(f)})()",
}


@pytest.mark.parametrize("padding", ["300px 20px", "790px 20px 0"], ids=["in the middle of a part", "at the foot of a part"])
@pytest.mark.parametrize("band", ["", "<i class=v></i>"], ids=["alone", "under a faint band"])
@pytest.mark.parametrize("name", WITH_THE_PART)
async def test_a_layer_that_turns_with_each_part_is_read_when_it_has(name: str, band: str, padding: str, page: Any) -> None:
    """The colour is that of the part in the middle of the screen, and there a person reads the words."""
    css = LAYER + f"section{{padding:{padding}}}" + "main{color:#111}.d{color:#fff}.layer{background:#fafafa;transition:background .4s}section{position:relative}.v{position:absolute;inset:0;background:#ffffff08}h1{position:relative;margin:0}"
    parts = "".join(f"<section {'class=d' if n == 'Second' else ''}>{band}<h1>{n} words</h1></section>" for n in ("First", "Second", "Third"))
    seen = await facts(page, f"<div class=layer></div><main>{parts}</main><script>{TURNS}{WITH_THE_PART[name]}</script>", css)
    assert pale(seen) == []


OVER_THE_PAGE = {
    "a faint band": "background:#ffffff08",
    "a glow": "background:radial-gradient(#ffffff10,transparent)",
}


@pytest.mark.parametrize("padding", ["300px 20px", "790px 20px 0"], ids=["in the middle of a part", "at the foot of a part"])
@pytest.mark.parametrize("band", OVER_THE_PAGE.values(), ids=OVER_THE_PAGE)
@pytest.mark.parametrize("name", WITH_THE_PART)
async def test_a_page_that_turns_with_each_part_is_read_when_it_has(name: str, band: str, padding: str, page: Any) -> None:
    """The page itself takes the colour of the part in the middle of the screen, and what lies on it lets that through."""
    css = "body{color:#111;background:#fafafa;transition:background .4s}.d{color:#fff}h1{position:relative;margin:0}.v{position:absolute;inset:0;" + band + "}"
    css += f"section{{position:relative;height:900px;box-sizing:border-box;padding:{padding}}}"
    parts = "".join(f"<section {'class=d' if n == 'Second' else ''}><i class=v></i><h1>{n} words</h1></section>" for n in ("First", "Second", "Third"))
    turns = TURNS.replace("querySelector('.layer')", "body") + WITH_THE_PART[name]
    seen = await facts(page, f"{parts}<script>{turns}</script>", css)
    assert pale(seen) == []


async def test_a_text_that_is_hard_to_read_on_what_lets_the_page_through_is_named(shared: Any) -> None:
    glow = "section{position:relative;height:900px;padding:300px 20px}h1{position:relative}.v{position:absolute;inset:0;background:radial-gradient(#ffffff10,transparent)}"
    seen = await facts(shared, "<section><i class=v></i><h1>First words</h1></section>" * 2, "body{background:#fafafa;color:#ddd}" + glow)
    assert (pale(seen), seen.unknown_contrast) == ([("1.30:1", ["#dddddd", "#fafafa"])] * 2, 0)


# The words stand on the page itself, so the styles say what lies behind them: with the page at its top.
def not_judged(seen: PageFacts) -> list[str]:
    assert len(seen.unread) == seen.unknown_contrast
    return [one.name for one in seen.unread]


THE_PAGE = {"the body": "body", "the root": "html", "a box around all of it": ".all"}
IN_A_PART = {"in the middle of a part": "300px 20px", "at the foot of a part": "790px 20px 0"}


def _turning(name: str, whole: str = "body", padding: str = "300px 20px", *, dark: str = "#fff", others: str = "#111") -> tuple[str, str]:
    """A page of four parts that takes a dark background with the second of them: its elements and its style."""
    css = f"body{{background:none}}{whole}{{background:#fafafa;transition:background .4s}}section{{height:900px;box-sizing:border-box;padding:{padding};color:{others}}}.d{{color:{dark}}}"
    parts = "".join(f"<section {'class=d' if n == 'Second' else ''}><h1>{n} words</h1></section>" for n in ("First", "Second", "Third", "Fourth"))
    turns = TURNS.replace(".layer", whole) + WITH_THE_PART[name] if name else ""
    return f"<div class=all>{parts}</div><script>{turns}</script>", css


@pytest.mark.parametrize("padding", IN_A_PART.values(), ids=IN_A_PART)
@pytest.mark.parametrize("whole", THE_PAGE.values(), ids=THE_PAGE)
@pytest.mark.parametrize("name", WITH_THE_PART)
async def test_words_on_a_page_that_turns_for_them_are_not_called_pale(name: str, whole: str, padding: str, page: Any) -> None:
    seen = await facts(page, *_turning(name, whole, padding))
    assert (pale(seen), not_judged(seen)) == ([], ["Second words"])


async def test_so_they_are_at_every_width_and_in_the_dark(page: Any) -> None:
    html, css = _turning("when it is scrolled")
    html = html.replace("l.style.background=dark()?'#112233':'#fafafa'", "l.classList.toggle('on',dark())")
    css += ".on{background:#112233}@media(prefers-color-scheme:dark){body{background:#101418}section{color:#eee}.on{background:#f4f4f4}.d{color:#111}}"
    seen = await looked(page, html, css, (375, 768, 1280))
    said = [(one.width, one.scheme, pale(one), not_judged(one)) for one in seen]
    assert said == [(375, "light", [], ["Second words"]), (768, "light", [], ["Second words"]), (1280, "light", [], ["Second words"]), (1280, "dark", [], ["Second words"])]


@pytest.mark.parametrize("name", WITH_THE_PART)
async def test_a_part_the_page_does_not_turn_for_keeps_its_pale_words(name: str, page: Any) -> None:
    """The page is still dark when the words after the dark part come onto the screen."""
    seen = await facts(page, *_turning(name, others="#ccc"))
    assert pale(seen) == [("1.53:1", ["#cccccc", "#fafafa"])] * 3


@pytest.mark.parametrize("name", WITH_THE_PART)
async def test_every_text_of_a_part_is_read_and_none_of_the_next_one(name: str, page: Any) -> None:
    """They stand so far apart that each has a screen of its own, and the page is dark still when the next text comes."""
    html, css = _turning(name, padding="0 20px", others="#ccc")
    html = html.replace("<h1>Second words</h1>", "<h1>One</h1><h1>Two</h1><h1>Three</h1>")
    seen = await facts(page, html, css + "h1{padding:120px 0}")
    assert pale(seen) == [("1.53:1", ["#cccccc", "#fafafa"])] * 3


FOLLOWS = {
    "a tenth of the way in each frame": "(function f(){y+=(scrollY-y)*.1;put();requestAnimationFrame(f)})()",
    "in a second": "let a=0,b=0,t=0;addEventListener('scroll',()=>{a=y;b=scrollY;t=performance.now()});(function f(){y=a+(b-a)*(1-(1-Math.min(1,(performance.now()-t)/1000))**3);put();requestAnimationFrame(f)})()",
}


@pytest.mark.parametrize("follows", FOLLOWS.values(), ids=FOLLOWS)
async def test_pale_words_are_not_read_on_what_the_page_goes_through_on_its_way_to_them(follows: str, page: Any) -> None:
    """The page follows the scrolling smoothly, so it is dark for a while before it comes to the part after the dark one."""
    html, css = _turning("", others="#ccc")
    dark = "const p=document.querySelector('.d');let y=0;const put=()=>{const m=y+innerHeight/2;document.body.style.background=p.offsetTop<=m&&p.offsetTop+900>m?'#112233':'#fafafa'};"
    seen = await looked(page, html + f"<script>{dark}{follows}</script>", css.replace("transition:background .4s", ""), (375, 1280))
    assert [[one for one in pale(each) if one[1][0] == "#cccccc"] for each in seen] == [[("1.53:1", ["#cccccc", "#fafafa"])] * 3] * 2


async def test_words_that_are_read_on_a_dark_page_are_not_taken_for_read_on_another(page: Any) -> None:
    html, css = _turning("when it is scrolled")
    seen = await looked(page, html.replace("'#112233'", "(innerWidth>900?'#112233':'#dddddd')"), css, (375, 1280))
    assert [pale(one) for one in seen] == [[("1.04:1", ["#ffffff", "#fafafa"])], []]


async def test_a_page_that_turns_only_where_there_is_room_keeps_its_pale_words_on_a_phone(page: Any) -> None:
    """It has the dark background still when the window gets narrow, and nobody with a phone sees it so."""
    html, css = _turning("when it is scrolled")
    seen = await looked(page, html.replace("()=>{l.style", "()=>{if(innerWidth>900)l.style"), css, (375, 1280))
    assert [pale(one) for one in seen] == [[("1.04:1", ["#ffffff", "#fafafa"])], []]


async def test_a_dark_layer_that_comes_behind_a_part_is_another_background_too(page: Any) -> None:
    html, css = _turning("when it is scrolled", ".layer")
    html = "<i class=layer></i>" + html.replace("l.style.background=dark()?'#112233':'#fafafa'", "l.style.opacity=+dark()")
    seen = await facts(page, html, css + "body{background:#fafafa}.layer{position:fixed;z-index:-1;inset:0;opacity:0;background:#112233}")
    assert (pale(seen), not_judged(seen)) == ([], ["Second words"])


async def test_a_page_that_does_not_turn_keeps_its_findings_and_no_picture_is_taken(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    taken = _count_pictures(monkeypatch)
    html, css = _turning("", others="#ccc")
    seen = await looked(page, html, css, (375, 768, 1280))
    light, white = ("1.53:1", ["#cccccc", "#fafafa"]), ("1.04:1", ["#ffffff", "#fafafa"])
    assert ([pale(one) for one in seen], taken) == ([[light, white, light, light]] * 3, [])


async def test_a_long_page_that_does_not_turn_is_not_scrolled_to_every_pale_text_of_it(page: Any) -> None:
    rows = "".join(f"<h1>Entry {i}</h1><p style='color:#aaa;margin-bottom:300px'>{i} December</p>" for i in range(60))
    seen = await facts(page, rows + "<script>went=[];addEventListener('scroll',()=>went.push(scrollY))</script>")
    assert (len(pale(seen)), len(await page.evaluate("went")) <= 6) == (60, True)


UNMOVED = {
    "nothing is pale": _turning("", dark="#111"),
    "a pale text is on the first screen": ("<p style='color:#ccc'>First words</p>" + FAR, ""),
    "a pale text is in a card": (FAR + "<div style='background:#fff;padding:20px'><p style='color:#ccc'>First words</p></div>" + FAR, "body{background:#eee}"),
    "a pale text is on a page that is no longer than the screen": ("<p style='color:#ccc;margin-top:700px'>First words</p>", ""),
}


@pytest.mark.parametrize("name", UNMOVED)
async def test_a_page_is_not_scrolled_for_this_when(name: str, page: Any) -> None:
    html, css = UNMOVED[name]
    seen = await facts(page, html + "<script>far=0;addEventListener('scroll',()=>{far=Math.max(far,scrollY)})</script>", css)
    assert (len(pale(seen)), await page.evaluate("far")) == (0 if name == "nothing is pale" else 1, 0)


async def test_the_finding_stands_when_the_page_does_not_answer(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever goes wrong while the page is asked, what was measured counts."""
    called = World.call

    async def call(self: World, name: str, *args: Any, **more: Any) -> Any:
        if name == "turned":
            raise RuntimeError("the page went away")
        return await called(self, name, *args, **more)

    monkeypatch.setattr(World, "call", call)
    seen = await facts(page, *_turning("when it is scrolled"))
    assert (pale(seen), seen.unknown_contrast) == ([("1.04:1", ["#ffffff", "#fafafa"])], 0)


async def test_when_the_time_is_over_the_texts_nobody_looked_at_are_not_judged(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page is known to turn, so nobody knows of them. A page that was not seen to turn keeps what was measured."""
    monkeypatch.setattr(measure, "TURN_SECONDS", 0.6)
    parts = "".join(f"<section class=d><h1>Part {i}</h1></section><section><h1 style='color:#ccc'>Light {i}</h1></section>" for i in range(20))
    css = "body{background:#fafafa}section{height:900px;padding:300px 20px;box-sizing:border-box}.d{color:#fff}"
    turns = "addEventListener('scroll',()=>{const m=innerHeight/2;document.body.style.background=[...document.querySelectorAll('.d')].some(e=>{const r=e.getBoundingClientRect();return r.top<=m&&r.bottom>m})?'#112233':'#fafafa'})"
    began = time.monotonic()
    seen = await facts(page, f"<section></section>{parts}<script>{turns}</script>", css)
    took = time.monotonic() - began
    assert not [one for one in pale(seen) if one[1][0] == "#ffffff"]
    assert (len(pale(seen)) + seen.unknown_contrast, seen.unknown_contrast >= 20, took < 6) == (40, True, True)


@pytest.mark.parametrize("only", ["(max-width:900px)", "(prefers-color-scheme:dark)"], ids=["on a phone", "in the dark"])
async def test_words_that_would_be_pale_there_only_are_read_there(only: str, page: Any) -> None:
    """The widest page in the light has nothing to be asked for, so it is not the first one that is shown again."""
    html, css = _turning("when it is scrolled")
    html = html.replace("l.style.background=dark()?'#112233':'#fafafa'", "l.classList.toggle('on',dark())")
    css += f".d{{color:#111}}@media{only}{{.d{{color:#fff}}.on{{background:#112233}}}}"
    seen = await looked(page, html, css, (375, 1280))
    assert [text for one in seen for text in not_judged(one)] == ["Second words"]
    assert [found for one in seen for found in pale(one)] == []


async def test_when_the_time_is_over_before_the_page_was_seen_to_turn_the_findings_stand(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is pale on the widest screen, so nobody has asked the page yet, and at 375 px there is no time to."""
    monkeypatch.setattr(measure, "TURN_SECONDS", 0.0)
    html, css = _turning("when it is scrolled")
    seen = await looked(page, html, css + "@media(min-width:900px){.d{color:#111}}", (375, 1280))
    assert [(pale(one), one.unknown_contrast) for one in seen] == [([("1.04:1", ["#ffffff", "#fafafa"])], 0), ([], 0)]


# What a person does read as it was measured, found by somebody who wrote the pages without a look at the code.
STAY = {
    "it is on the first screen, and the page turns as soon as it is scrolled": ("<p style='position:absolute;top:640px;color:#ccc'>Scroll down</p>" + FAR, "#ccc"),
    "it is several screens long, and the page turns for its middle only": (f"<div style='height:700px'></div><p style='color:#ccc;width:200px'>{'Words of a long text. ' * 250}</p>" + FAR, "#ccc"),
}


@pytest.mark.parametrize("name", STAY)
async def test_pale_words_are_still_named_when(name: str, page: Any) -> None:
    html, _ = STAY[name]
    turns = "addEventListener('scroll',()=>{document.body.style.background=scrollY>80?'#112233':'#fafafa'})"
    for seen in await looked(page, f"{html}<script>{turns}</script>", "body{background:#fafafa}", (375, 1280)):
        assert (pale(seen), seen.unknown_contrast) == ([("1.53:1", ["#cccccc", "#fafafa"])], 0)


# What changes while the page is scrolled and is not what the words stand on, or is no better for them.
ON = "addEventListener('scroll',()=>{document.body.classList.toggle('on',scrollY>300)})"
NEVER_TURNS = {
    "an empty layer fades in": ("<div class=l></div>", ".l{position:fixed;inset:0;opacity:0}.on .l{opacity:1}"),
    "a letter to sign up for opens over it": ("<div class=l>Our letter</div>", ".l{position:fixed;inset:0;z-index:9;display:none;background:#112233}.on .l{display:block}"),
    "a rail at the side is filled": ("<div class=l></div>", ".l{position:fixed;left:0;top:0;bottom:0;width:4px;background:#eee}.on .l{background:#112233}"),
    "a dark picture of the hero fades behind a white page": ("<div class=l></div>", ".l{position:fixed;inset:0;z-index:-1;background:#112233;opacity:0}.on .l{opacity:1}main{background:#fafafa}"),
    "only the margins beside a white page turn": ("", "main{background:#fafafa;max-width:300px;margin:auto}.on{background:#112233}"),
    "the page takes another light colour": ("", ".on{background:#f1f5f9}"),
    "the page takes a faint gradient": ("", ".on{background:linear-gradient(#fff,#f4f4f4)}"),
    "a marker is drawn under the words": ("", ".on p{background:linear-gradient(transparent 60%,#fde68a 60%)}"),
    "a small drawing stays in the middle of the screen": (
        "<svg class=l viewBox='0 0 9 9'><circle cx=4 cy=4 r=4 fill=none stroke='#eee'/></svg>",
        ".l{position:fixed;left:0;top:calc(50vh - 150px);width:300px;height:300px;z-index:-1}",
    ),
}


@pytest.mark.parametrize("name", NEVER_TURNS)
async def test_pale_words_stay_pale_when(name: str, page: Any) -> None:
    layer, css = NEVER_TURNS[name]
    html = f"{layer}<main><div style='height:1500px'></div><p style='color:#ccc'>Pale words</p>{FAR}</main><script>{ON}</script>"
    for seen in await looked(page, html, "body{background:#fafafa}" + css, (375, 1280)):
        assert (pale(seen), seen.unknown_contrast) == ([("1.53:1", ["#cccccc", "#fafafa"])], 0)


WIDE = "position:fixed;inset:0;width:100%;height:100%;z-index:-1;opacity:0"
DRAWN = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='9' height='9'%3E%3Crect width='9' height='9'/%3E%3C/svg%3E"
TURNS_INTO = {
    "a dark gradient": ("", ".on{background:linear-gradient(#112233,#223344)}"),
    "a gradient that is dark at one end": ("", ".on{background:linear-gradient(#fafafa,#112233)}"),
    "a photo": ("", f'.on{{background:url("{DRAWN}")}}'),
    "a photo on a layer of its own": (f'<img class=l src="{DRAWN}">', f".l{{{WIDE}}}.on .l{{opacity:1}}"),
    "a dark layer the pointer goes through": ("<div class=l></div>", f".l{{{WIDE};background:#112233;pointer-events:none}}.on .l{{opacity:1}}"),
}


@pytest.mark.parametrize("name", TURNS_INTO)
async def test_white_words_are_not_called_pale_when_the_page_turns_into(name: str, page: Any) -> None:
    layer, css = TURNS_INTO[name]
    html = f"{layer}<main><div style='height:1500px'></div><p style='color:#fff'>White words</p>{FAR}</main><script>{ON}</script>"
    for seen in await looked(page, html, "body{background:none}html{background:#fafafa}" + css, (375, 1280)):
        assert (pale(seen), not_judged(seen)) == ([], ["White words"])


async def test_when_the_time_is_over_a_text_between_two_that_stay_pale_is_pale(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A list of forty pale dates with one dark part under it: nobody has the time to look at each date."""
    monkeypatch.setattr(measure, "TURN_SECONDS", 2.0)
    rows = "".join(f"<p style='color:#ccc;margin-bottom:380px'>{i} December</p>" for i in range(40))
    html, css = _turning("when it is scrolled")
    for seen in await looked(page, f"<div style='height:900px'></div>{rows}{html}", css, (375, 1280)):
        assert (len([one for one in pale(seen) if one[1][0] == "#cccccc"]), not_judged(seen)) == (40, ["Second words"])


async def test_what_the_light_page_does_says_nothing_of_the_dark_one(page: Any) -> None:
    html, css = _turning("when it is scrolled")
    html = html.replace("l.style.background=dark()?'#112233':'#fafafa'", "l.classList.toggle('on',dark())")
    css += ".on{background:#112233}@media(prefers-color-scheme:dark){body,.on{background:#101418}section{color:#eee}.d{color:#333}}"
    seen = await looked(page, html, css, (1280,))
    assert [(one.scheme, [found[1] for found in pale(one)], not_judged(one)) for one in seen] == [("light", [], ["Second words"]), ("dark", [["#333333", "#101418"]], [])]


async def test_words_that_have_a_dark_half_of_the_page_on_a_wide_screen_only_are_not_called_fine_on_a_phone(page: Any) -> None:
    html, css = _turning("when it is scrolled")
    half = "linear-gradient(90deg,#112233 50%,#fafafa 50%)"
    html = html.replace("l.style.background=dark()?'#112233':'#fafafa'", f"l.style.background=dark()?'{half}':'#fafafa'")
    seen = await looked(page, html, css, (375, 1280))
    assert [(pale(one), not_judged(one)) for one in seen] == [([], ["Second words"])] * 2


async def test_the_page_is_not_scrolled_for_it_before_all_else_is_read(page: Any) -> None:
    """A box that opens when the page is scrolled covers what a picture would have told, also when the page has a look for the dark."""
    html, css = _turning("when it is scrolled")
    over = "<div style='height:200px;background:linear-gradient(#fff,#fdfdfd)'><p style='color:#ccc'>Over a gradient</p></div>"
    box = "<div id=b hidden style='position:fixed;inset:0;background:#fff'>News</div><script>addEventListener('scroll',()=>{if(scrollY>500)b.hidden=false})</script>"
    css += "@media(prefers-color-scheme:dark){body{background:#eee}}"
    seen = await looked(page, over + html + box, css, (1280,))
    assert "Over a gradient" not in not_judged(seen[0])


# -- what the numbers mean -----------------------------------------------------------------------------------------

TEAL, WHITE = (15, 111, 116), (255, 255, 255)


def _read(*grounds: tuple[tuple[int, int, int], float], ink: Any = (44, 74, 79, 1.0), needed: float = 4.5, **more: Any) -> Read:
    return Read(n=0, needed=needed, ink=ink, grounds=[Ground(colour=colour, part=part) for colour, part in grounds], **more)


def test_a_ground_is_the_one_colour_under_most_of_the_text() -> None:
    assert told(_read((TEAL, 1.0))).low
    assert told(_read((TEAL, 0.65), (WHITE, 0.35))).low
    assert told(_read((TEAL, 0.35), ((12, 108, 113), 0.35), (WHITE, 0.3))).low  # two shades nobody tells apart
    for unclear in (_read((TEAL, 0.5), (WHITE, 0.5)), _read((TEAL, 0.5)), _read(), _read((WHITE, 0.8), (TEAL, 0.2))):
        verdict = told(unclear)
        assert not verdict.low and not verdict.fine
    assert told(_read((WHITE, 1.0))).fine


def test_a_text_that_is_pale_on_each_thing_it_crosses_is_pale() -> None:
    """A line in the colour of its card, over a faint ring on that card: half of it has to stand on one colour, and no more."""
    ring, night = (27, 118, 123), (13, 42, 46)
    assert told(_read((TEAL, 0.57), (ring, 0.29), ink=(*TEAL, 1.0))).low
    assert not told(_read((TEAL, 0.55), (WHITE, 0.45))).low
    assert not told(_read((TEAL, 0.4), (night, 0.4))).low  # it is pale on both, and neither is its ground
    # Where no letters are to be seen the browser is asked who is on top, also when that is so on a part of it only.
    assert told(_read((ring, 0.6), (TEAL, 0.4), ink=(*TEAL, 1.0))).hidden and not told(_read((TEAL, 1.0))).hidden


def test_a_contrast_that_is_nearly_enough_is_neither() -> None:
    grey = {"#767676": 118, "#777777": 119, "#7b7b7b": 123, "#808080": 128}
    said = {name: told(_read((WHITE, 1.0), ink=(n, n, n, 1.0))) for name, n in grey.items()}
    assert {name: (one.fine, one.low) for name, one in said.items()} == {
        "#767676": (True, False),
        "#777777": (False, False),
        "#7b7b7b": (False, True),  # 4.23:1
        "#808080": (False, True),
    }


@pytest.mark.parametrize("wrong", [{"ink": (300, 0, 0, 1.0)}, {"needed": 0}, {"ink": (0, 0, 0, 7.0)}, {"grounds": [{"colour": (0, 0, -1), "part": 1.0}]}, {"grounds": [{"colour": (0, 0, 0), "part": 3.0}]}])
def test_numbers_that_cannot_be_are_refused(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Read.model_validate({"n": 0, "needed": 4.5, "ink": (0, 0, 0, 1.0), "grounds": [], **wrong})


# -- compared with the page before -----------------------------------------------------------------------------------

INTRO = Element(tag="p", name=WORDS[:60], classes=["hero-intro"])


def _looks(*problems: Problem, unread: tuple[Element, ...] = ()) -> Looks:
    pages = [PageFacts(width=375, height=812, elements=9, problems=list(problems), unknown_contrast=len(unread), unread=list(unread))]
    return Looks(looks=[Look(path="/", pages=pages)], widths=[375])


LOW = Problem(rule="low-contrast", element=INTRO, found="1.61:1", needed="4.5:1", colours=["#2c4a4f", "#0f6f74"])


def test_a_text_that_was_never_seen_before_is_not_said_to_be_new() -> None:
    """The slide that happened to be on top, or the end of a long page: it may have been as pale before."""
    assert [f.origin for f in findings(_looks(), _looks(LOW))] == ["new"]
    assert [f.origin for f in findings(_looks(unread=(INTRO,)), _looks(LOW))] == ["unclear"]
    assert [f.origin for f in findings(_looks(unread=(Element(tag="p", name="Another"),)), _looks(LOW))] == ["new"]
    named = "diff --git a/a.css b/a.css\n--- a/a.css\n+++ b/a.css\n@@ -1,0 +1 @@\n+.hero-intro { color: #2c4a4f }\n"
    assert [f.origin for f in findings(_looks(unread=(INTRO,)), _looks(LOW), diff=named)] == ["new"]


def test_a_pale_text_that_was_not_seen_again_is_not_gone() -> None:
    before = _looks(LOW)
    [item] = items_of(absolute(before))
    assert not_measured_again([item], _looks(), before=before) == []
    assert not_measured_again([item], _looks(unread=(INTRO,)), before=before) == [item]
    assert not_measured_again([item], _looks(unread=(Element(tag="p", name="Another"),)), before=before) == []


async def test_a_text_that_nearly_had_enough_is_not_new_when_it_has_a_hair_less(page: Any) -> None:
    """4.35:1 is so near to 4.5:1 that nobody said a word; 4.23:1 is not."""
    looks = []
    for grey in ("#797979", "#7b7b7b"):
        await page.set_content(document(BAND, HERO + f".b{{background:#fff}}.h p{{color:{grey}}}"))
        meter = LookMeter(widths=[375], limit=60)
        await meter.measure(page)
        looks.append(meter.result())
    assert [(pale(look.pages[0]), look.pages[0].unknown_contrast, len(look.pages[0].unread)) for one in looks for look in one.looks] == [
        ([], 1, 1),
        ([("4.23:1", ["#7b7b7b", "#ffffff"])], 0, 0),
    ]
    assert [f.origin for f in findings(*looks) if f.rule == "low-contrast"] == ["unclear"]


async def test_a_band_that_became_solid_is_new_with_both_colours(page: Any) -> None:
    looks = []
    for band in ("rgb(15 111 116/.1)", "#0f6f74"):
        await page.set_content(document(BAND, HERO + f".b{{background:{band}}}"))
        meter = LookMeter(widths=[375], limit=60)
        await meter.measure(page)
        looks.append(meter.result())
    [found] = [f for f in findings(*looks) if f.rule == "low-contrast"]
    assert (found.origin, found.said) == ("new", "a text has a contrast of only 1.6:1")
    assert "(#2c4a4f on #0f6f74)" in found.elements[0]
