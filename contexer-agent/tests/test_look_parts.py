"""What a page is made of, and what of it a change took away that nobody had approved to go.

Seen live: "the app's own style" came back without its serif headline, its white cards, its dark footer and the drawing in
its hero, and the run said that everything was as approved. The page below has all four, in small.
"""

from __future__ import annotations

import http.server
import re
import threading
from collections.abc import Iterator
from functools import partial
from importlib.resources import files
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
.wide { width: 100vw; background: #345; border-radius: 40px; } .low { background: #234; border-radius: 32px; height: 64px; }
.light { background: radial-gradient(#f2b544, transparent); filter: blur(30px); border-radius: 50%; }
.fades { background: radial-gradient(#f2b544, transparent); border-radius: 21px; }
.letters { background: linear-gradient(#f2b544, #d8952a); -webkit-background-clip: text; background-clip: text; color: transparent; border-radius: 22px; }
.none { box-shadow: 0 0 rgba(0, 0, 0, 0), 0 0 0 0 rgba(0, 0, 0, 0); border-radius: 23px; } .part { background: #234; border-radius: 8%; }
.worked { background: #234; border-radius: max(0px, min(18px, calc((100vw - 4px - 100%) * 9999))); }
</style></head><body><main><div class="glass">A</div><div class="glass">B</div><div class="faded">C</div><div class="line">D</div><div class="shadow">E</div>
<div class="pill">F</div><div class="half">G</div><div class="plain">H</div><div class="under">I</div><div class="small">J</div><button>K</button>
<div class="outer"><div>L</div></div><a class="low" href="/">N</a><div class="light"></div><div class="fades"></div><h2 class="letters">O</h2>
<div class="none">P</div><div class="part">Q</div><div class="worked">R</div></main><div class="wide">M</div></body></html>"""


@pytest.mark.anyio
async def test_the_corners_of_what_is_seen_as_a_box_are_read(served: str, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(BOXES, encoding="utf-8")
    parts = await _parts(served)
    # Not what has no edge and no fill, a line under it only, what is small, a button, a band as wide as the page, a spot of
    # light, letters that a gradient is painted in, or a corner that is worked out from the size of its box.
    found = sorted((" ".join(one.element.classes), one.corner, one.round) for one in parts.boxes)
    assert found == [
        ("", "8px", False), ("faded", "18px", False), ("glass", "18px", False), ("glass", "18px", False), ("half", "pill", True), ("line", "6px", False),
        ("low", "32px", True), ("outer", "12px", False), ("part", "8%", False), ("pill", "pill", True), ("shadow", "0px", False),
    ]  # fmt: skip
    says = {" ".join(one.element.classes): one.says for one in parts.boxes}
    assert says["outer"] == says[""] and len({one.says for one in parts.boxes}) == len(parts.boxes) - 1  # one letter each
    assert next(one for one in parts.boxes if one.corner == "8%").radius == pytest.approx(9.6)


GROUNDS = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Grounds</title><style>
body { margin: 0; background: #fff; color: #123; } main { width: 700px; } main div { width: 400px; height: 90px; }
.row { background: #eef2f6; } main .low { height: 44px; background: #eef2f6; } main .tag { width: 60px; height: 20px; background: #eef2f6; }
button { width: 400px; height: 90px; border: 0; background: #ffe9c7; } button.small { width: 90px; height: 40px; }
.wrap { background: #fff; } .on { background: linear-gradient(#123, #456); } .on .wrap { width: 300px; height: 80px; }
.spot { filter: blur(40px); } .spot div, .glow { background: #a78bfa; } .glow { filter: blur(40px); }
</style></head><body><main><div class="row" id="trip-1">A</div><div class="row" id="promo-48213377">B</div><div class="row" data-testid="radix-3">C</div>
<div class="low">D</div><div class="tag">E</div><div class="wrap">F</div><div class="on"><div class="wrap">G</div></div>
<button class="card">H</button><button class="small">I</button><div class="spot"><div></div></div><div class="glow"></div></main></body></html>"""


@pytest.mark.anyio
async def test_what_a_ground_stands_on_and_low_ones_are_read(served: str, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(GROUNDS, encoding="utf-8")
    parts = await _parts(served)
    found = [(one.colour, " ".join(one.element.classes), one.element.id, one.count, one.behind) for one in parts.grounds]
    # An id that a library made up is another one the next time. A spot of light is no panel, whoever has the blur.
    assert sorted(found) == [
        ("#eef2f6", "row", "", 2, "#ffffff"), ("#eef2f6", "row", "trip-1", 1, "#ffffff"), ("#ffffff", "wrap", "", 1, ""), ("#ffffff", "wrap", "", 1, "#ffffff"),
    ]  # fmt: skip
    # A card that is a button is no panel to compare. It still has the colour of the card it was.
    assert [(one.colour, one.element.classes, one.area) for one in parts.low] == [("#ffe9c7", ["card"], 400 * 90), ("#eef2f6", ["low"], 400 * 44)]


@pytest.mark.anyio
async def test_a_card_that_stands_in_a_shadow_root_is_read(served: str, tmp_path: Path) -> None:
    """It has no parent element: what holds it is the root."""
    css = "<style>div { width: 400px; height: 90px; background: #eef2f6; border-radius: 9px; }</style>"
    script = f"document.querySelector('main').attachShadow({{mode: 'open'}}).innerHTML = '{css}<div class=\"card\">A</div>'"
    (tmp_path / "index.html").write_text(f"<!doctype html><title>Root</title><main></main><script>{script}</script>", encoding="utf-8")
    parts = await _parts(served)
    assert [(one.colour, one.element.classes) for one in parts.grounds] == [("#eef2f6", ["card"])] and [one.corner for one in parts.boxes] == ["9px"]


@pytest.mark.anyio
async def test_an_id_is_made_up_for_the_parts_when_it_is_for_the_facts(served: str, tmp_path: Path) -> None:
    """What was approved is recognised by it: both have to call an element the same."""
    ids = ["plans", "radix-3", "promo-48213377", ":r1:", "12", "trip-12", "a3f9c1d2e4", "3f2a1b4c-9d8e", "headlessui-menu-1", "_r_4", "feedback"]
    cards = "".join(f'<div class="card" id="{one}"><h2>Plan {n}</h2><p>One of our plans, for a week.</p></div>' for n, one in enumerate(ids))
    css = "div { background: linear-gradient(#234567, #765432); color: #fff; width: 400px; height: 120px; } .card { border: 1px solid #000; }"
    (tmp_path / "index.html").write_text(f"<!doctype html><html lang=en><title>Ids</title><style>{css}</style><body>{cards}</body></html>", encoding="utf-8")
    parts = await _parts(served)
    script = files("contexer.look").joinpath("facts.js").read_text(encoding="utf-8")
    [there] = re.findall(r"const madeUp = \(id\) =>\s*(.*?);\n", script, re.DOTALL)
    [here] = re.findall(r"const madeUp = \(id\) =>\s*(.*?);\n", files("contexer.look").joinpath("parts.js").read_text(encoding="utf-8"), re.DOTALL)
    assert "".join(here.split()) == "".join(there.split())
    assert sorted(one.element.id for one in parts.boxes) == sorted(["plans", "trip-12", "feedback", *[""] * 8])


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


def _panel(name: str, area: float = 300_000, colour: str = "#eef2f6", **other: Any) -> Ground:
    return Ground(**{"colour": colour, "kind": "panel", "area": area, "element": Element(tag="li", classes=name.split())} | other)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ([_panel("row", 320_000)], {"low": [_panel("row", 240_000)]}),  # lower without their icon
        ([_panel("row", 320_000)], {"low": [_panel("line", 240_000)]}),  # and with another class
        ([_panel("trip", 900_000)], {"grounds": [_panel("trip", 200_000)]}),  # nine entries, and two another day
        ([_panel("trip", element=Element(tag="li", id="trip-1", classes=["trip"]))], {"grounds": [_panel("trip", 90_000)]}),  # by its class, not its id
        ([_panel("table")], {"grounds": [_panel("table", 500_000, kind="section")]}),  # as wide as the page without the card around it
        ([_panel("wrap", colour="#ffffff", behind="#ffffff")], {"grounds": []}),  # nobody could see it
        ([_panel("wrap", colour="#fdfdfd", behind="#ffffff")], {"grounds": []}),
    ],
    ids=["lower", "lower and renamed", "fewer", "others", "a section now", "on its own colour", "nearly on its own colour"],
)
def test_panels_that_still_have_their_colour_are_not_said_to_have_lost_it(before: list[Ground], after: dict[str, Any]) -> None:
    assert _kinds(_parts_of(grounds=before), _parts_of(**{"grounds": [], **after})) == []


def test_panels_that_lost_their_colour_are_named_whatever_else_has_it() -> None:
    rows, white = [_panel("row")], _panel("row", colour="#ffffff", behind="#ffffff")
    assert _kinds(_parts_of(grounds=rows), _parts_of(grounds=[white])) == [("ground", False)]
    # A section, a few labels and a part without a name have that colour too, and none of them is what lost it.
    others = [_panel("band", 600_000, kind="section")]
    assert _kinds(_parts_of(grounds=rows), _parts_of(grounds=others, low=[_panel("label", 20_000)])) == [("ground", False)]
    bare = [_panel("")]
    assert _kinds(_parts_of(grounds=bare), _parts_of(grounds=[_panel("", 9_000)])) == [("ground", False)]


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


def _box(name: str, corner: str, area: float = 60_000, *, says: str | None = None, high: float = 200) -> Box:
    """A box as it is read. ``name`` stands in its classes, and is what it says too unless ``says`` is given."""
    size = high / 2 if corner == "pill" else float(corner.removesuffix("px").removesuffix("%"))
    radius = min(size * high / 100 if corner.endswith("%") else size, high / 2)
    element = Element(tag="div", classes=name.split())
    return Box(corner=corner, radius=radius, round=radius >= high / 2, area=area, says=name if says is None else says, element=element)


NESTED = Item(rule="nested-cards", path="/", said="Cards inside cards.")


def _corners(before: list[Box], after: list[Box], remove: tuple[Item, ...] = (), **facts: Any) -> list[str]:
    found = changed(_looks(_parts_of(boxes=before), **facts), _looks(_parts_of(boxes=after)), remove, own=True)
    assert all((one.kind, one.decides, one.unsure, one.paths) == ("corner", False, False, ("/",)) for one in found)
    return [one.said for one in found]


@pytest.mark.parametrize(
    ("then", "now", "said"),
    [
        (["18px", "10px"], ["10px", "10px"], ["Boxes that had corners of 18px have corners of 10px now."]),  # seen live
        (["18px", "12px"], ["10px", "10px"], ["Boxes that had corners of 18px have corners of 10px now."]),  # 2 px less is no change to an eye
        (["18px"], ["0px"], ["Boxes that had corners of 18px have square corners now."]),
        (["0px"], ["12px"], ["Boxes that had square corners have corners of 12px now."]),
        (["pill"], ["8px"], ["Boxes that had fully round corners have corners of 8px now."]),
        (["12px"], ["pill"], ["Boxes that had corners of 12px have fully round corners now."]),
        # Other cards keep the corner, and five large ones that lost it were not named.
        (["18px", "18px", "18px"], ["0px", "18px", "18px"], ["Boxes that had corners of 18px have square corners now."]),
        (["18px"], ["18px"], []),
        (["18px"], ["16px"], []),
        (["pill"], ["pill"], []),
    ],
)
def test_corners_that_are_not_as_they_were_are_said(then: list[str], now: list[str], said: list[str]) -> None:
    before, after = ([_box(f"card-{n}", corner) for n, corner in enumerate(some)] for some in (then, now))
    assert _corners(before, after) == said
    [*found] = changed(_looks(_parts_of(boxes=before)), _looks(_parts_of(boxes=after)), (), own=True)
    assert all("card-0" in one.seen for one in found)
    assert _kinds(_parts_of(boxes=before), _parts_of(boxes=after), own=False) == []  # a new look brings its own


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # Rows that lost an icon or a line of text are lower, and their style was not touched.
        (_box("row", "32px", high=80), _box("row", "32px", high=64)),
        (_box("nav", "32px", high=64), _box("nav", "32px", high=90)),
        (_box("row", "8%", high=230), _box("row", "8%", high=190)),
        (_box("nav", "pill", high=64), _box("nav", "32px", high=64)),  # as round as before
        (_box("nav", "32px", high=80), _box("nav", "pill", high=64)),
        (_box("card", "18px"), None),  # too low to be a box now, a line of a list, or gone with its gradient
        (_box("card", "18px"), _box("other", "4px")),
        (_box("tag", "18px", 20_000), _box("tag", "4px", 20_000)),  # a small thing
    ],
    ids=["lower", "higher", "a part of the height", "a pill in px", "px and then a pill", "no box any more", "another box", "small"],
)
def test_corners_nobody_touched_are_not_said_to_have_changed(before: Box, after: Box | None) -> None:
    assert _corners([before], [after] if after else []) == []


def test_a_box_is_known_by_what_it_says_and_else_by_its_classes() -> None:
    """With Tailwind another corner is another class."""
    eighteen = "Boxes that had corners of 18px have corners of 10px now."
    assert _corners([_box("p-4 rounded-2xl", "18px", says="River walk")], [_box("p-4 rounded-lg", "10px", says="River walk")]) == [eighteen]
    assert _corners([_box("stat", "18px", says="12 at 9:41")], [_box("stat", "10px", says="12 at 9:42")]) == [eighteen]
    assert _corners([_box("card", "18px", says="")], [_box("panel", "10px", says="")]) == []
    # Of two kinds with one class each is compared with its own: one had 4 px all along.
    two = [_box("card", "18px", says="A"), _box("card", "4px", 90_000, says="B")]
    assert _corners(two, [_box("card", "10px", says="A"), _box("card", "4px", 90_000, says="B")]) == [eighteen]
    assert _corners(two, [_box("card", "10px", says="A2"), _box("card", "4px", 90_000, says="B2")]) == [eighteen]
    # A list that shows other rows, and fewer: their corners are as they were.
    rows = [_box("trip", "18px", says=f"Trip {n}") for n in range(9)]
    assert _corners(rows, [_box("trip", "18px", says=f"Trip {n}") for n in (20, 21)]) == []
    # A box and the one in it say the same. The one that goes takes its corner with it.
    both = [_box("ring", "16px", 90_000, says="Plan"), _box("inner", "12px", says="Plan")]
    assert _corners(both, [_box("ring", "16px", 90_000, says="Plan")]) == _corners(both, [_box("inner", "12px", says="Plan")]) == []
    assert _corners(both, [_box("ring", "6px", 90_000, says="Plan")]) == ["Boxes that had corners of 16px have corners of 6px now."]


def test_a_card_that_only_changed_places_has_no_new_corners() -> None:
    """The first of a list is drawn with rounder corners, and another one is the first each time."""
    for first, other in (("trip top", "trip"), ("trip", "trip")):  # by a class of its own, or by its place in the style sheet
        was = [_box(first, "32px", says="River"), _box(other, "18px", says="Hills"), _box(other, "18px", says="Coast")]
        assert _corners(was, [_box(first, "32px", says="Hills"), _box(other, "18px", says="River"), _box(other, "18px", says="Coast")]) == []
        now = [_box(first, "32px", says="Hills"), _box(other, "8px", says="River"), _box(other, "8px", says="Coast")]
        assert "Boxes that had corners of 18px have corners of 8px now." in _corners(was, now)
    # The one highlighted card is a card like the others now: that kind is gone.
    assert _corners(was, [_box("trip", "18px", says=one) for one in ("River", "Hills", "Coast")]) == ["Boxes that had corners of 32px have corners of 18px now."]


def test_a_card_that_was_on_the_list_may_lose_its_corners() -> None:
    cards = [_box("outer", "18px", 300_000, says="Plans, one of them ours"), _box("inner", "12px"), _box("trip", "12px")]
    decor = [Decor(kind="nested-card", element=Element(tag="div", classes=["inner"], id="plan-1"))]
    square = [cards[0], _box("inner", "0px"), cards[2]]
    assert _corners(cards, square, (NESTED,), decor=decor) == []
    said = ["Boxes that had corners of 12px have square corners now."]
    assert _corners(cards, square, decor=decor) == _corners(cards, square, (NESTED.model_copy(update={"path": "/other"}),), decor=decor) == said
    # Not the cards beside it, whatever they all stand in, and it got no other round corners.
    assert _corners(cards, [cards[0], cards[1], _box("trip", "0px")], (NESTED,), decor=decor) == said
    assert _corners(cards, [cards[0], _box("inner", "4px"), cards[2]], (NESTED,), decor=decor) == ["Boxes that had corners of 12px have corners of 4px now."]
    assert NEAR_CORNER_PX <= SAME_CORNER  # so a near-copy that was on the list says nothing when it is put right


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
