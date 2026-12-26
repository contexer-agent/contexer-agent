"""The page a person chooses a look by (`look/sheet.py`): it is drawn in a real Chromium and held to Contexer's own rules."""

from __future__ import annotations

import base64
import re
from collections.abc import AsyncIterator
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium, close_browser
from contexer.contract.restyle import Direction
from contexer.look.directions import CURATED, DEVICES, AppWords, colours, own_direction, steps
from contexer.look.measure import LookMeter
from contexer.look.rules import signals
from contexer.look.sheet import sheet
from contexer.look.strays import Colours, StyleValues

pytestmark = pytest.mark.anyio

WORDS = AppWords(
    headings=["Tasks for today", "This week", "Add a task"],
    items=["Water the plants", "Call the landlord about the boiler", "Buy bread"],
    buttons=["Add task", "Clear done"],
    fields=["What needs doing?"],
    links=["All", "Done", "Settings"],
)
HOSTILE = "</style><script>document.title='owned'</script><img src=x onerror=\"document.title='owned'\">"
PIXEL = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
THREES = [CURATED[n : n + 3] for n in range(0, len(CURATED), 3)]


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def browser() -> AsyncIterator[Any]:
    async with chromium() as started:
        yield started


@pytest.fixture
async def page(browser: Any) -> AsyncIterator[Any]:
    context = await browser.new_context(viewport={"width": 1280, "height": 800})
    yield await context.new_page()
    await close_browser(context)


def drawn(*directions: Direction, words: AppWords = WORDS, app_name: str = "Todo", now: str = "") -> str:
    return sheet(directions or CURATED[:3], app_name=app_name, words=words, now=now)


async def opened(page: Any, folder: Path, html: str) -> list[str]:
    """Opened as a person opens it, from a file. What the console says is what the policy refused."""
    said: list[str] = []
    page.on("console", lambda message: said.append(message.text))
    page.on("request", lambda request: said.append(request.url) if not request.url.startswith(("file:", "data:")) else None)
    (folder / "looks.html").write_text(html, encoding="utf-8")
    await page.goto((folder / "looks.html").as_uri())
    return said


# -- the page itself ---------------------------------------------------------------------------------------------------


def test_it_needs_nothing_from_anywhere_and_runs_nothing() -> None:
    html = drawn()

    assert html.startswith("<!doctype html>") and not re.search(r"https?:|<script|@import|url\(|javascript:|\bon\w+=|style=", html)
    [policy] = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    [style] = re.findall(r"<style>(.*?)</style>", html, re.DOTALL)
    assert "default-src 'none'" in policy and "script-src" not in policy and "unsafe-inline" not in policy
    assert f"style-src 'sha256-{base64.b64encode(sha256(style.encode()).digest()).decode()}'" in policy
    assert html == drawn()


def test_they_are_numbered_as_the_terminal_numbers_them() -> None:
    html = drawn(*CURATED[:3])

    at = [html.index(f'<b class="number">{n}</b>') for n in (1, 2, 3)]
    names = [html.index(f">{direction.name}</h2>") for direction in CURATED[:3]]
    assert at == sorted(at) and names == sorted(names) and at[0] < names[0] < at[1] < names[1] < at[2] < names[2]


def test_it_speaks_with_the_apps_own_words_and_says_so_where_it_has_none() -> None:
    html = drawn()
    for word in (*WORDS.headings, *WORDS.items, *WORDS.buttons, *WORDS.fields, "Todo"):
        assert word in html

    bare = drawn(words=AppWords(), app_name="")
    assert "First thing" in bare and "Save" in bare and "your app" in bare


def test_what_a_page_or_a_model_wrote_is_text_and_is_cut() -> None:
    model = CURATED[0].model_copy(update={"name": HOSTILE, "idea": HOSTILE, "source": "model"})
    words = AppWords(headings=[HOSTILE, "x" * 5000], items=[HOSTILE], buttons=[HOSTILE], fields=[HOSTILE], links=[HOSTILE])

    html = drawn(model, words=words, app_name=HOSTILE)

    assert "<script" not in html and "<img" not in html and html.count("</style>") == 1
    assert "x" * 200 not in html


@pytest.mark.parametrize("bad", ["font", "device", "shadow"])
def test_a_value_code_did_not_check_does_not_reach_the_style(bad: str) -> None:
    change = {"font": {"heading_font": "x; } body { display:none"}, "device": {"device": "x } body { display:none"}, "shadow": {"shadow": "0 0 } body { display:none"}}
    html = drawn(CURATED[0].model_copy(update=change[bad]))

    [style] = re.findall(r"<style>(.*?)</style>", html, re.DOTALL)
    assert "body { display:none" not in style


@pytest.mark.parametrize("now", ["https://example.com/a.jpg", "//example.com/a.jpg", "javascript:alert(1)", "../../../etc/a.jpg", "data:text/html,x"])
def test_a_picture_from_elsewhere_is_left_out(now: str) -> None:
    assert "<img" not in drawn(now=now)


# -- drawn -------------------------------------------------------------------------------------------------------------


async def test_opened_from_a_file_it_shows_the_picture_and_asks_the_network_for_nothing(page: Any, tmp_path: Path) -> None:
    (tmp_path / "look").mkdir()
    (tmp_path / "look" / "001-1280.gif").write_bytes(PIXEL)
    hostile = CURATED[1].model_copy(update={"name": HOSTILE, "idea": HOSTILE})

    said = await opened(page, tmp_path, drawn(CURATED[0], hostile, now="look/001-1280.gif"))

    assert said == []
    assert await page.evaluate("[...document.images].map((i) => i.naturalWidth)") == [1]
    assert "owned" not in await page.title()


@pytest.mark.parametrize("three", THREES, ids=lambda three: ", ".join(d.name for d in three))
async def test_no_direction_breaks_a_rule_of_contexers_own(page: Any, tmp_path: Path, three: tuple[Direction, ...]) -> None:
    await opened(page, tmp_path, drawn(*three))

    look = await LookMeter(widths=[375, 1280]).measure(page)

    assert look.problem == ""
    for seen in look.pages:
        assert not seen.truncated and seen.elements > 100
        assert [(p.rule, p.element.describe(), p.found, p.when) for p in seen.problems] == []
        assert [(s.rule, s.element.describe(), s.detail) for s in signals(seen)] == []
        assert seen.unknown_contrast == 0


async def test_each_is_drawn_with_its_own_values_by_day_and_by_night(page: Any, tmp_path: Path) -> None:
    [first, second, third] = CURATED[:3]
    third = third.model_copy(update={"dark": None})
    await opened(page, tmp_path, drawn(first, second, third))

    def painted(place: str) -> Any:
        return page.eval_on_selector(
            place,
            """(ui) => {
              const hex = (c) => "#" + c.match(/\\d+/g).slice(0, 3).map((n) => (+n).toString(16).padStart(2, "0")).join("");
              const [box, title, main] = [ui, ui.querySelector(".title"), ui.querySelector(".first")].map((el) => getComputedStyle(el));
              return { paper: hex(box.backgroundColor), ink: hex(box.color), title: title.fontSize, font: title.fontFamily, accent: hex(main.backgroundColor) };
            }""",
        )

    for number, direction in ((1, first), (2, second)):
        assert direction.dark is not None
        for board, palette in ((".wide", direction.light), (".narrow", direction.dark)):
            has = await painted(f"#look-{number} {board}")
            wanted = colours(palette)
            assert (has["paper"], has["ink"], has["accent"]) == (wanted["paper"], wanted["ink"], wanted["accent"])
        assert (await painted(f"#look-{number} .wide"))["title"] == f"{steps(direction)['title']}px"
    # A look without a dark mode is shown twice by day: wide, and as a phone has it.
    assert (await painted("#look-3 .narrow"))["paper"] == third.light.paper


async def test_every_device_is_drawn_and_none_adds_or_changes_a_word(page: Any, tmp_path: Path) -> None:
    """The same look with each device in turn: another picture each time, and the same text."""
    looks = [CURATED[-1].model_copy(update={"device": device, "name": f"Device {n}"}) for n, device in enumerate(DEVICES)]
    await opened(page, tmp_path, drawn(*looks))

    text = "(all) => all.map((ui) => ui.innerText.replace(/\\s+/g, ' ').trim())"
    [said] = set(await page.eval_on_selector_all(".wide", text))
    assert "Water the plants" in said and "Add task" in said

    layout = """(all) => all.map((ui) => JSON.stringify([...ui.querySelectorAll("*")].map((el) => {
      const [s, before, after, box, at] = [getComputedStyle(el), getComputedStyle(el, "::before"), getComputedStyle(el, "::after"), el.getBoundingClientRect(), ui.getBoundingClientRect()];
      return [box.x - at.x, box.y - at.y, box.width, box.height, s.backgroundColor, s.borderWidth, s.outlineWidth, before.content, after.content].map(String);
    })))"""
    drawings = await page.eval_on_selector_all(".wide", layout)
    assert len(set(drawings)) == len(DEVICES)


async def test_the_apps_own_style_is_drawn_like_the_others(page: Any, tmp_path: Path) -> None:
    """It has no device, a font that was measured and not chosen, and a colour that had to be repaired."""
    light = Colours(text=["#2b2119", "#8a8178"], surface=["#ffffff", "#f3efe9"], border=["#ddd5ca"], accent=["#38bdf8"])
    own = own_direction(StyleValues(light=light, fonts=["Lora"], sizes=["16px", "14px", "22px", "36px"], corners=["6px"]))
    assert own is not None
    html = drawn(CURATED[0], CURATED[1], own)

    await opened(page, tmp_path, html)
    look = await LookMeter(widths=[375, 1280]).measure(page)

    assert "Your own" in html and html.count("Known by:") == 2
    assert [(p.rule, p.element.describe(), p.found) for seen in look.pages for p in seen.problems] == []
    assert [(s.rule, s.element.describe()) for seen in look.pages for s in signals(seen)] == []
