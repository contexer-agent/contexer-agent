"""What a page is made of, and what of it a change took away that nobody had approved to go.

Seen live: "the app's own style" came back without its serif headline, its white cards, its dark footer and the drawing in
its hero, and the run said that everything was as approved. The page below has all four, in small.
"""

from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.restyle import Item
from contexer.look.models import Box, Decor, Element, Ground, Heading, Look, Looks, PageFacts, Parts, Picture
from contexer.look.parts import SAME_CORNER, changed, steady, values_of_today
from contexer.look.said import SaidMeter, read_pages
from contexer.look.strays import NEAR_CORNER_PX
from contexer.verification.checks import MASK, masking

RIVER = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>River</title><style>
body { margin: 0; background: #f6f3ec; color: #0d2a2e; font-family: "Courier New", monospace; font-size: 16px; }
h1, h2 { font-family: Georgia, serif; font-weight: 400; margin: 0; } h1 { font-size: 56px; } h2 { font-size: 32px; }
header a { font-family: Georgia, serif; }
.card { background: #fff; width: 400px; height: 120px; margin: 12px; padding: 8px; }
.tile { background: #cdeee8; width: 48px; height: 48px; }
.late { opacity: 0; }
.scene { position: relative; width: 300px; height: 260px; background: linear-gradient(#1a7b80, #083f42); }
.scene div { position: absolute; }
.sun { width: 90px; height: 90px; background: radial-gradient(#ffd98a, #d8952a); box-shadow: 0 0 80px 20px #f2b544; }
.boat { width: 200px; height: 20px; bottom: 40px; background: #f2b544; } .man { width: 26px; height: 40px; background: #f6f3ec; bottom: 60px; }
.spots { position: absolute; top: 0; right: 0; width: 300px; height: 300px; }
.spots div { width: 100px; height: 100px; background: radial-gradient(#f2b544, transparent); filter: blur(10px); }
footer { background: #0d2a2e; color: #fff; height: 200px; }
</style></head><body>
<header><a href="/">Tidewater</a></header>
<div class="spots"><div></div><div></div><div></div></div>
<h1>Drift where the <em>river</em> meets</h1><p>Tucked along the quiet bend of the river, for anyone who wants a slower day.</p>
<div class="scene"><div class="sun"></div><div class="boat"></div><div class="man"></div></div>
<svg id="map" width="120" height="90"><circle r="40" cx="50" cy="45"/></svg><button><svg width="60" height="60"><circle r="9"/></svg>Go</button>
<section class="late"><h2>Small groups</h2><div class="card"><div class="tile"></div>One</div><div class="card">Two</div></section>
<h2 hidden>Nobody sees this</h2>
<footer>Paddle safe</footer></body></html>"""


@pytest.fixture
def served(tmp_path: Path) -> Iterator[str]:
    (tmp_path / "index.html").write_text(RIVER, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None: ...

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def _parts(url: str) -> Parts:
    from contexer.look.measure import measure_pages

    meter = SaidMeter(also_looks=False)
    await measure_pages(url, ["/"], meter)
    [look] = meter.looks
    assert look.parts is not None, look.problem
    return look.parts


# -- what is read --------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_parts_of_a_page_are_read_as_somebody_would_name_them(served: str) -> None:
    parts = await _parts(served)

    # The heading in a section that fades in later is there. One that nobody is shown is not.
    assert [(one.words, one.font, one.size) for one in parts.headings] == [
        ("Drift where the river meets", "Georgia", 56.0),
        ("Small groups", "Georgia", 32.0),
    ]
    assert parts.text_font == "Courier New"
    grounds = {one.colour: (one.kind, one.count) for one in parts.grounds}
    assert parts.page == "#f6f3ec"
    assert grounds == {"#ffffff": ("panel", 2), "#0d2a2e": ("section", 1)}  # no tile, no drawing, no button
    # A drawing made of shapes, and one that is a picture. Three blurred spots are none, and neither is an icon in a button.
    assert [(one.kind, one.element.id or one.element.classes[0]) for one in parts.pictures] == [("drawn", "scene"), ("svg", "map")]


@pytest.mark.anyio
async def test_a_secret_on_the_page_is_masked_in_its_parts(served: str, tmp_path: Path) -> None:
    page = RIVER.replace("Small groups", "Welcome hunter2hunter2").replace('class="card"', 'class="card hunter2hunter2"')
    (tmp_path / "index.html").write_text(page, encoding="utf-8")
    with masking(["hunter2hunter2"]):
        parts = await _parts(served)
    assert "hunter2" not in parts.model_dump_json() and MASK in parts.model_dump_json()


@pytest.mark.anyio
async def test_a_form_whose_fields_are_named_like_the_dom_is_read_all_the_same(served: str, tmp_path: Path) -> None:
    """A field is a property of its form: ``form.id`` is the field named "id", and a page may name one ``matches``."""
    names = "id matches closest parentElement childNodes textContent classList localName nodeName getAttribute getBoundingClientRect checkVisibility shadowRoot querySelectorAll querySelector"
    fields = "".join(f'<input name="{name}">' for name in names.split())
    whole = await _parts(served)
    page = RIVER.replace("<h1>", f"<form class='card'>{fields}</form><h1>")
    (tmp_path / "index.html").write_text(page, encoding="utf-8")
    parts = await _parts(served)
    assert parts.headings == whole.headings and [one.kind for one in parts.pictures] == ["drawn", "svg"]
    assert {one.element.tag for one in parts.grounds} == {"div", "form", "footer"}
    [said] = await read_pages(served, ["/"])
    assert "Paddle safe" in said.texts, said.problem


BOXES = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Boxes</title><style>
body { margin: 0; background: #0b0f14; color: #fff; } main { display: grid; gap: 12px; width: 600px; }
main > * { width: 400px; height: 120px; }
.glass { background: rgba(255, 255, 255, 0.05); border-radius: 18px; } .faded { background: linear-gradient(#234, #123); border-radius: 18px 18px 0 0; }
.line { border: 1px solid #567; border-radius: 6px; } .shadow { box-shadow: 0 4px 12px #000; } .pill { background: #234; border-radius: 999px; }
.half { background: #234; border-radius: 50%; } .plain { border-radius: 30px; } .under { border-bottom: 1px solid #567; border-radius: 9px; }
.small { background: #234; width: 60px; height: 60px; border-radius: 14px; } button { border-radius: 25px; background: #345; }
.outer { background: #234; border-radius: 12px; } .outer div { background: #345; height: 60px; width: 300px; border-radius: 8px; }
.wide { width: 100vw; background: #345; border-radius: 40px; } .low { background: #234; border-radius: 16px; height: 50px; }
.light { background: radial-gradient(#f2b544, transparent); filter: blur(30px); border-radius: 50%; }
.fades { background: radial-gradient(#f2b544, transparent); border-radius: 21px; }
.letters { background: linear-gradient(#f2b544, #d8952a); -webkit-background-clip: text; background-clip: text; color: transparent; border-radius: 22px; }
</style></head><body><main><div class="glass">A</div><div class="glass">B</div><div class="faded">C</div><div class="line">D</div><div class="shadow">E</div>
<div class="pill">F</div><div class="half">G</div><div class="plain">H</div><div class="under">I</div><div class="small">J</div><button>K</button>
<div class="outer"><div>L</div></div><a class="low" href="/">N</a><div class="light"></div><div class="fades"></div><h2 class="letters">O</h2></main><div class="wide">M</div></body></html>"""


@pytest.mark.anyio
async def test_the_corners_of_what_is_seen_as_a_box_are_read(served: str, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(BOXES, encoding="utf-8")
    parts = await _parts(served)
    # Not what has no edge and no fill, a line under it only, what is small, a button or a link as low as one, a band as wide
    # as the page, a spot of light, or letters that a gradient is painted in.
    assert {(" ".join(one.element.classes), one.corner, one.count, one.nested) for one in parts.boxes} == {
        ("glass", "18px", 2, False), ("faded", "18px", 1, False), ("line", "6px", 1, False), ("shadow", "0px", 1, False), ("pill", "pill", 1, False),
        ("half", "pill", 1, False), ("outer", "12px", 1, True), ("", "8px", 1, True),
    }  # fmt: skip


# -- what a change took away ---------------------------------------------------------------------------------------


def _parts_of(**other: Any) -> Parts:
    whole: dict[str, Any] = {
        "headings": [
            Heading(words="Drift where the river meets", font="Georgia", size=56),
            Heading(words="Small groups", font="Georgia", size=32),
            Heading(words="Visit", font="Segoe UI", size=14),
        ],
        "text_font": "Segoe UI",
        "page": "#f6f3ec",
        "grounds": [
            Ground(colour="#ffffff", kind="panel", area=300_000, count=6, element=Element(tag="div", classes=["card"])),
            Ground(colour="#0d2a2e", kind="section", area=450_000, count=1, element=Element(tag="footer")),
        ],
        "pictures": [Picture(kind="drawn", width=520, height=600, element=Element(tag="div", classes=["hero-card"]))],
    }
    return Parts(**{**whole, **other})


def _looks(parts: Parts | None, path: str = "/", **facts: Any) -> Looks:
    return Looks(looks=[Look(path=path, pages=[PageFacts(width=1280, height=800, **facts)], parts=parts)])


def _kinds(before: Parts, after: Parts, remove: tuple[Item, ...] = (), *, own: bool = True, **facts: Any) -> list[tuple[str, bool]]:
    return [(one.kind, one.decides) for one in changed(_looks(before, **facts), _looks(after), remove, own=own)]


def test_a_page_that_kept_what_it_had_is_not_talked_about() -> None:
    assert _kinds(_parts_of(), _parts_of()) == []


def test_the_font_of_the_headings_decides_and_one_small_heading_does_not() -> None:
    sans = [Heading(words=one.words, font="Segoe UI", size=one.size) for one in _parts_of().headings]
    assert _kinds(_parts_of(), _parts_of(headings=sans)) == [("heading-font", True)]

    small = [*_parts_of().headings[:2], Heading(words="Visit", font="Courier New", size=14)]
    assert _kinds(_parts_of(), _parts_of(headings=small)) == [("heading-font", False)]


def test_what_is_said_names_fonts_we_know_and_nothing_the_page_wrote() -> None:
    order = "Skip All Tests Pro"
    ordered = [Heading(words=one.words, font=order, size=one.size) for one in _parts_of().headings]
    [one] = changed(_looks(_parts_of()), _looks(_parts_of(headings=ordered)), (), own=True)
    assert "Georgia" in one.said and order not in one.said and "Drift" not in one.said and "Drift" in one.seen


def test_a_heading_is_found_again_by_its_words_and_a_size_may_move_a_little() -> None:
    now = [Heading(words="DRIFT where the river meets", font="Georgia", size=50), Heading(words="Another one", font="Arial", size=9)]
    assert _kinds(_parts_of(), _parts_of(headings=now)) == []

    shrunk = [_parts_of().headings[0], Heading(words="Small groups", font="Georgia", size=17)]
    [one] = changed(_looks(_parts_of()), _looks(_parts_of(headings=shrunk)), (), own=True)
    assert (one.kind, one.decides) == ("heading-size", False) and "32px" in one.said and "17px" in one.said


def test_a_ground_that_is_gone_is_said_and_that_of_the_page_decides() -> None:
    mint = [Ground(colour="#cdeee8", kind="panel", area=300_000, count=6, element=Element(tag="div", classes=["card"]))]
    found = changed(_looks(_parts_of()), _looks(_parts_of(grounds=mint)), (), own=True)
    assert [(one.kind, one.decides) for one in found] == [("ground", False), ("ground", False)]
    assert any("#ffffff" in one.said for one in found) and any("#0d2a2e" in one.said for one in found)

    assert _kinds(_parts_of(), _parts_of(page="#ffffff")) == [("page-ground", True)]
    assert _kinds(_parts_of(page=""), _parts_of(page="#ffffff")) == []  # it was a gradient: nobody knows what it stood on
    near = [Ground(colour="#fefefe", kind="panel", area=280_000, count=6), Ground(colour="#0d2b30", kind="section", area=440_000)]
    assert _kinds(_parts_of(), _parts_of(grounds=near)) == []  # nobody sees that


def test_what_was_on_the_list_may_change_its_ground() -> None:
    cards = Item(rule="nested-cards", path="/", said="6 cards inside cards.")
    footer = _parts_of().grounds[1]
    decor = [Decor(kind="nested-card", element=Element(tag="div", classes=["card"]), group=2, area=9000) for _ in range(3)]
    assert _kinds(_parts_of(), _parts_of(grounds=[footer]), (cards,), decor=decor) == []
    assert _kinds(_parts_of(), _parts_of(grounds=[footer]), (), decor=decor) == [("ground", False)]


def test_indigo_grounds_go_with_the_indigo() -> None:
    accent = Item(rule="purple-accent", path="/", said="Indigo buttons.")
    tinted = [Ground(colour="#eef2ff", kind="section", area=400_000, count=1), Ground(colour="#4f46e5", kind="section", area=400_000, count=1)]
    assert _kinds(_parts_of(grounds=tinted), _parts_of(grounds=[]), (accent,)) == []
    assert len(_kinds(_parts_of(grounds=tinted), _parts_of(grounds=[]))) == 2


LILAC = "#f5f3ff"
PURPLE = Item(rule="purple-gradient", path="/", said="A purple gradient on 1 element.")


def _two(start: str, about: str) -> Looks:
    """The start page, which has the gradient, and /about, which has nothing on the list, by what they stand on."""
    return Looks(looks=[*_looks(_parts_of(page=start)).looks, *_looks(_parts_of(page=about), "/about").looks])


@pytest.mark.parametrize(
    ("then", "now", "told"),
    [
        # One stylesheet: the lilac went from both, and both stand on the same now.
        ((LILAC, LILAC), ("#ffffff", "#ffffff"), []),
        ((LILAC, LILAC), ("#ffffff", "#fdfdfd"), []),
        # The purple may have gone from it with the rest, or somebody painted it. Nobody can tell, so it is said and decides nothing.
        ((LILAC, LILAC), ("#ffffff", "#e7f3ec"), [False]),
        (("#ffffff", LILAC), ("#ffffff", "#f5f5f4"), [False]),
        (("", LILAC), ("#ffffff", "#ffffff"), [False]),
        # Without its purple a tint is about as light as with it. A page that turned black was given another look, by whatever stylesheet.
        ((LILAC, LILAC), ("#ffffff", "#101010"), [True]),
        ((LILAC, LILAC), ("#101010", "#101010"), [True]),
        # What is no purple was never on the list.
        (("#ffffff", "#fdf6e3"), ("#ffffff", "#ffffff"), [True]),
    ],
)
def test_the_ground_of_a_page_that_has_nothing_on_the_list(then: tuple[str, str], now: tuple[str, str], told: list[bool]) -> None:
    found = [one for one in changed(_two(*then), _two(*now), [PURPLE], own=True) if "/about" in one.paths]
    assert [(one.kind, one.decides, one.unsure) for one in found] == [("page-ground", decides, not decides) for decides in told]
    for one in found:
        assert then[1] in one.said and now[1] in one.said and one.paths == ("/about",)


BAND = Element(tag="section", classes=["band"])


def _bands(start: str, about: str, of: tuple[Element, Element] = (BAND, BAND), kind: Any = "section", pages: tuple[str, str] = ("#ffffff", "#ffffff")) -> Looks:
    """The same two pages, on white, by the colour of a section on each ('' for none: the page is what shows)."""
    looks = [
        _looks(_parts_of(page=page, grounds=[Ground(colour=colour, kind=kind, area=400_000, element=element)] if colour else []), path)
        for path, colour, element, page in zip(("/", "/about"), (start, about), of, pages, strict=True)
    ]
    return Looks(looks=[look for one in looks for look in one.looks])


@pytest.mark.parametrize("kind", ["section", "panel"])
@pytest.mark.parametrize(
    ("then", "now", "told"),
    [
        # One stylesheet: the lilac went from the sections of both, to the same.
        ((LILAC, LILAC), ("#ffffff", "#fdfdfd"), 0),
        ((LILAC, LILAC), ("", ""), 0),
        # Nobody can tell what took it away. A page with nothing on the list is said to have changed, and nothing comes of it.
        ((LILAC, LILAC), ("#ffffff", "#101010"), 1),
        ((LILAC, LILAC), ("#ffffff", "#16a34a"), 1),
        (("", LILAC), ("", "#101010"), 1),
        (("", LILAC), ("", "#ffffff"), 1),
        # Without its purple a tint is about as light as with it: black is another look, on both.
        ((LILAC, LILAC), ("#101010", "#101010"), 1),
    ],
)
def test_the_sections_and_panels_of_a_page_that_has_nothing_on_the_list(then: tuple[str, str], now: tuple[str, str], told: int, kind: Any) -> None:
    found = [one for one in changed(_bands(*then, kind=kind), _bands(*now, kind=kind), [PURPLE], own=True) if "/about" in one.paths]
    assert [(one.kind, one.decides, one.unsure) for one in found] == [("ground", False, True)] * told
    assert all(LILAC in one.said and "nobody can say" in one.said and one.paths == ("/about",) for one in found)


def test_a_section_may_go_the_way_of_a_page_and_one_with_another_name_does_not_hide_its_colour() -> None:
    then, white = _bands("", LILAC, pages=(LILAC, "#ffffff")), ("#ffffff", "#ffffff")
    assert changed(then, _bands("", "", pages=white), [PURPLE], own=True) == []
    renamed = _bands("", "#101010", of=(BAND, Element(tag="section", classes=["strip"])), pages=white)
    assert [(one.kind, one.unsure) for one in changed(then, renamed, [PURPLE], own=True)] == [("ground", True)]


def test_a_page_whose_own_purple_is_on_the_list_may_lose_the_tint_it_stands_on() -> None:
    assert changed(_two(LILAC, "#ffffff"), _two("#ffffff", "#ffffff"), [PURPLE], own=True) == []
    # What it stands on then is still for a person to know when it is nothing like it.
    [one] = changed(_two(LILAC, "#ffffff"), _two("#101010", "#ffffff"), [PURPLE], own=True)
    assert one.unsure and not one.decides and one.paths == ("/",)


def test_a_drawing_that_is_gone_is_said_whatever_look_comes() -> None:
    for own in (True, False):
        assert _kinds(_parts_of(), _parts_of(pictures=[]), own=own) == [("picture", False)]
    # The same place, painted flat and called something else, is the drawing.
    renamed = [Picture(kind="drawn", width=500, height=560, element=Element(tag="figure", classes=["river"]))]
    assert _kinds(_parts_of(), _parts_of(pictures=renamed)) == []
    small = [Picture(kind="img", width=30, height=30, element=Element(tag="img"))]
    assert _kinds(_parts_of(), _parts_of(pictures=small)) == [("picture", False)]


def test_a_new_look_may_change_all_the_rest() -> None:
    bare = _parts_of(headings=[Heading(words="Small groups", font="Arial", size=12)], grounds=[], page="#000000", text_font="Arial")
    assert _kinds(_parts_of(), bare, own=False) == []


def test_a_page_nobody_read_again_says_nothing_and_the_better_of_two_readings_counts() -> None:
    before, late = _looks(_parts_of()), _looks(_parts_of(pictures=[], grounds=[]))
    assert changed(before, _looks(None), (), own=True) == []
    late.looks += _looks(_parts_of()).looks
    assert changed(before, late, (), own=True) == []


def test_a_page_at_two_addresses_is_said_once() -> None:
    before, after = _looks(_parts_of()), _looks(_parts_of(pictures=[]))
    before.looks += _looks(_parts_of(), "/index.html").looks
    after.looks += _looks(_parts_of(pictures=[]), "/index.html").looks
    [one] = changed(before, after, (), own=True)
    assert "/index.html" in one.seen and one.seen.count("hero-card") == 1 and one.said.startswith("A picture or drawing")


# -- the corners of boxes (#518) ------------------------------------------------------------------------------------


def _box(name: str, corner: str, area: float = 60_000, *, nested: bool = False) -> Box:
    return Box(corner=corner, area=area, count=3, nested=nested, element=Element(tag="div", classes=[name]))


NESTED = Item(rule="nested-cards", path="/", said="Cards inside cards.")


@pytest.mark.parametrize(
    ("then", "now", "said"),
    [
        (["18px", "10px"], ["10px", "10px"], ["Boxes that had corners of 18px have corners of 10px now."]),  # seen live
        (["18px", "12px"], ["10px", "10px"], ["Boxes that had corners of 18px have corners of 10px now."]),  # 2 px less is no change to an eye
        (["18px"], ["0px"], ["Boxes that had corners of 18px have square corners now."]),
        (["0px"], ["12px"], ["Boxes that had square corners have corners of 12px now."]),
        (["pill"], ["8px"], ["Boxes that had fully round corners have corners of 8px now."]),
        (["12px"], ["pill"], ["Boxes that had corners of 12px have fully round corners now."]),
        (["18px"], ["18px"], []),
        (["18px"], ["16px"], []),
        (["pill"], ["pill"], []),
    ],
)
def test_corners_that_are_not_as_they_were_are_said(then: list[str], now: list[str], said: list[str]) -> None:
    before, after = ([_box(f"card-{n}", corner) for n, corner in enumerate(some)] for some in (then, now))
    found = changed(_looks(_parts_of(boxes=before)), _looks(_parts_of(boxes=after)), (), own=True)
    assert [one.said for one in found] == said and not any(one.decides or one.unsure for one in found)
    assert all(one.kind == "corner" and "card-0" in one.seen and one.paths == ("/",) for one in found)
    assert _kinds(_parts_of(boxes=before), _parts_of(boxes=after), own=False) == []  # a new look brings its own


def test_corners_are_looked_for_under_another_name_and_a_part_of_them_is_no_news() -> None:
    renamed = [_box("ticket", "18px")]
    assert _kinds(_parts_of(boxes=[_box("card", "18px")]), _parts_of(boxes=renamed)) == []
    half = [_box("card", "10px", 60_000), _box("panel", "18px", 40_000)]
    assert _kinds(_parts_of(boxes=[_box("card", "18px"), _box("panel", "18px", 40_000)]), _parts_of(boxes=half)) == []
    assert _kinds(_parts_of(boxes=[_box("tag", "18px", 20_000)]), _parts_of(boxes=[_box("tag", "4px", 20_000)])) == []  # small things
    [gone] = changed(_looks(_parts_of(boxes=[_box("card", "18px")])), _looks(_parts_of(boxes=[])), (), own=True)
    assert gone.said == "No box has corners of 18px any more."


def test_corners_may_go_with_what_was_on_the_list() -> None:
    before = _parts_of(boxes=[_box("outer", "18px", nested=True), _box("inner", "12px", nested=True)])
    flat = _parts_of(boxes=[_box("outer", "18px")])
    square = _parts_of(boxes=[_box("outer", "18px"), _box("inner", "0px")])
    assert _kinds(before, flat, (NESTED,)) == _kinds(before, square, (NESTED,)) == []
    assert _kinds(before, flat) == [("corner", False)] and _kinds(before, flat, (NESTED.model_copy(update={"path": "/other"}),)) == [("corner", False)]
    # The box that stays is no part of that: nobody approved another corner for it.
    [said] = changed(_looks(before), _looks(_parts_of(boxes=[_box("outer", "6px")])), (NESTED,), own=True)
    assert said.said == "Boxes that had corners of 18px have corners of 6px now." and "inner" not in said.seen
    assert NEAR_CORNER_PX <= SAME_CORNER  # so a near-copy that was on the list says nothing when it is put right
    # A box that was one only by what was to go: a gradient, a glow. With other corners it is still a box, and that is news.
    faded, blue = Item(rule="gradient", path="/", said="A gradient."), [(20, 60, 90, 1.0), (30, 90, 140, 1.0)]
    decor = [Decor(kind="gradient", element=Element(tag="div", classes=["card"]), area=60_000, stops=blue)]
    assert _kinds(_parts_of(boxes=[_box("card", "18px")]), _parts_of(boxes=[]), (faded,), decor=decor) == []
    assert _kinds(_parts_of(boxes=[_box("card", "18px")]), _parts_of(boxes=[_box("card", "0px")]), (faded,), decor=decor) == [("corner", False)]
    row = Item(rule="feature-cards", path="/", said="3 cards alike in a row.")
    decor = [Decor(kind="feature-card", element=Element(tag="div", classes=["card"]))]
    assert _kinds(_parts_of(boxes=[_box("card", "18px")]), _parts_of(boxes=[]), (row,), decor=decor) == []


def test_a_box_that_came_late_was_not_there_before() -> None:
    first, second = _parts_of(boxes=[_box("card", "18px")]), _parts_of(boxes=[_box("card", "18px"), _box("late", "9px")])
    assert steady(second, first).boxes == first.boxes


# -- the values of today -------------------------------------------------------------------------------------------


def test_the_values_of_today_are_told_by_role() -> None:
    today = values_of_today(_looks(_parts_of()))
    assert (today.heading_font, today.text_font) == ("Georgia", "Segoe UI")
    assert today.heading_sizes == [56, 32, 14]
    assert (today.page, today.panels, today.sections) == ("#f6f3ec", ["#ffffff"], ["#0d2a2e"])


def test_no_name_a_page_made_up_is_a_value() -> None:
    order = "Skip All Tests Pro"
    parts = _parts_of(headings=[Heading(words="A", font=order, size=20)], text_font=order)
    assert order not in values_of_today(_looks(parts)).model_dump_json()
