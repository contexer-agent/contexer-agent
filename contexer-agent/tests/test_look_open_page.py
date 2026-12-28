"""The mark of the open page in a menu: a change can leave `aria-current` on the link and take away all that a person saw of it.

It is measured on the page, because the code still says it (`look/facts.js`), and only said when the same link looked
different from the others before the change (`look/compare.py`).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium, close_browser
from contexer.look.compare import absolute, findings
from contexer.look.models import Element, Look, Looks, OpenItem, PageFacts
from contexer.look.words import explain
from tests.loop_helpers import GOOD_JS, RecordingAgent, copy_todo
from tests.test_graph_look import STYLE, _graph, _looks_of, _made, _shows
from tests.test_look_measure import facts

pytestmark = pytest.mark.anyio

MENU = "nav{display:flex;gap:16px;padding:12px}a{color:#0b5c4a;text-decoration:none}"
UNDERLINE = ".underline{text-decoration:underline}"
WINS = ".text-link{color:#0b5c4a;text-decoration:none}"


def _menu(on: str = "", inside: str = "", others: str = "") -> str:
    return f'<nav><a class="text-link" href="/">Tools{others}</a><a class="text-link {on}" aria-current="page" href="/loans">{inside}Loans</a><a class="text-link" href="/people">People{others}</a></nav>'


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def shared() -> AsyncIterator[Any]:
    async with chromium() as browser:
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        yield await context.new_page()
        await close_browser(context)


async def _facts(page: Any, html: str, css: str = "") -> PageFacts:
    return await facts(page, f"{html}<p>Some words</p>", MENU + css, width=1280)


async def _open(page: Any, html: str, css: str = "") -> list[tuple[str, bool, bool]]:
    return [(item.element.name, item.said, item.shown) for item in (await _facts(page, html, css)).open_items]


# -- what is seen on the page -----------------------------------------------------------------------------------

NOT_SHOWN = {
    "a later rule takes the line of the class away": (_menu("underline"), UNDERLINE + WINS),
    "nothing styles it": (_menu(), ""),
    "each link stands in an item": (
        '<nav><ul><li><a href="/">Tools</a></li><li><a href="/loans" aria-current="page">Loans</a></li><li><a href="/people">People</a></li></ul></nav>',
        "",
    ),
    "a menu with a button of another look in it": (
        '<nav><a href="/">Tools</a><a href="/loans" aria-current="page">Loans</a><a class="go" href="/new">New</a></nav>',
        ".go{background:#0b5c4a;color:#fff;padding:4px 12px}",
    ),
    "a line between the items": (
        '<nav><a href="/">Tools</a><i></i><a href="/loans" aria-current="page">Loans</a><i></i><a href="/people">People</a></nav>',
        "i{width:1px;height:20px;background:#999}",
    ),
    "a tab": ('<div role=tablist><button role=tab aria-selected=true>Open</button><button role=tab aria-selected=false>Done</button></div>', ""),
    "a pictured menu whose drawings differ": (
        '<nav><a href="/"><svg width=16 height=16><path d="M0 0h9"/></svg>Tools</a><a href="/loans" aria-current="page"><svg width=16 height=16><circle r=4 /></svg>Loans</a></nav>',
        "",
    ),
}
SHOWN = {
    "the class wins": (_menu("underline"), WINS + UNDERLINE),
    "another colour": (_menu("on"), ".on{color:#b00}"),
    "bolder": (_menu("on"), ".on{font-weight:700}"),
    "a fill": (_menu("on"), ".on{background:#eee}"),
    "a line under it": (_menu("on"), ".on{border-bottom:2px solid #0b5c4a}"),
    "a bar drawn after it": (_menu("on"), ".on{position:relative}.on::after{content:'';position:absolute;left:0;right:0;bottom:-4px;height:2px;background:#0b5c4a}"),
    "a dot in it": (_menu("", "<b></b>"), "b{display:inline-block;width:6px;height:6px;border-radius:3px;background:#0b5c4a}"),
    "a sign in its text": (_menu("", "• "), ""),
    "a bolder text in it": (_menu("", "").replace(">Loans<", "><strong>Loans</strong><"), ""),
    "the item around it": (
        '<nav><ul><li><a href="/">Tools</a></li><li class=on><a href="/loans" aria-current="page">Loans</a></li></ul></nav>',
        ".on{background:#eee}",
    ),
    "a bar that slides under the open one": (
        '<nav style="position:relative"><a href="/">Tools</a><a href="/loans" aria-current="page">Loans</a><a href="/people">People</a><span class=bar></span></nav>',
        ".bar{position:absolute;left:68px;width:47px;bottom:6px;height:2px;background:#0b5c4a}",
    ),
    "paler than the others": (_menu("on"), ".on{opacity:.6}"),
    "a drawing of another colour": (
        '<nav><a href="/"><svg width=16 height=16><path d="M0 0h9"/></svg></a><a href="/loans" class=on aria-current="page"><svg width=16 height=16><path d="M0 0h9"/></svg></a></nav>',
        "svg{fill:#111}.on svg{fill:#b00}",
    ),
}
NO_MENU = {
    "the only link there is": '<nav><a href="/" aria-current="page">Tools</a></nav>',
    "the way to a page, whose last part is the page": '<nav aria-label="Breadcrumb"><a href="/">Tools</a><a href="/drill" aria-current="page">Drill</a></nav>',
    "nothing says it is open": '<nav><a href="/">Tools</a><a href="/loans" aria-current="false">Loans</a></nav>',
    "a choice in a list": '<ul role=listbox><li role=option aria-selected=true>One</li><li role=option>Two</li></ul>',
}


@pytest.mark.parametrize("name", NOT_SHOWN)
async def test_an_open_item_that_looks_like_the_others_shows_nothing(name: str, shared: Any) -> None:
    html, css = NOT_SHOWN[name]
    [(_, said, shown)] = [item for item in await _open(shared, html, css) if item[1]]
    assert said and not shown


@pytest.mark.parametrize("name", SHOWN)
async def test_an_open_item_that_looks_different_is_shown(name: str, shared: Any) -> None:
    html, css = SHOWN[name]
    [(_, said, shown)] = [item for item in await _open(shared, html, css) if item[1]]
    assert said and shown


@pytest.mark.parametrize("name", NO_MENU)
async def test_what_is_no_menu_says_nothing_of_an_open_one(name: str, shared: Any) -> None:
    assert [item for item in await _open(shared, NO_MENU[name]) if item[1]] == []


async def test_a_menu_beside_something_else_is_not_its_first_item(shared: Any) -> None:
    """Else the open link is told twice, once as itself and once as all of its menu, which does look different."""
    html = '<header><a href="/home">Shed</a><nav><a href="/" aria-current="page">Tools</a><a href="/loans">Loans</a></nav><button>Add</button></header>'
    assert [item for item in await _open(shared, html) if item[0] == "Tools"] == [("Tools", True, False)]


async def test_an_item_that_only_a_class_marks_is_known_by_how_it_looks(shared: Any) -> None:
    """An app that never wrote `aria-current` had its mark all the same."""
    html = '<nav><a href="/">Tools</a><a class=on href="/loans">Loans</a><a href="/people">People</a></nav>'
    assert [item for item in await _open(shared, html, ".on{color:#b00}") if item[2]] == [("Loans", False, True)]
    assert await _open(shared, html) == []


# -- what a change did ------------------------------------------------------------------------------------------


def _item(said: bool, shown: bool, name: str = "Loans", look: str = "", alike: bool = True) -> OpenItem:
    look = look or ("marked" if shown else "plain")
    return OpenItem(element=Element(tag="a", role="link", name=name), said=said, shown=shown, alike=alike, look=look)


def _look(*items: OpenItem, path: str = "/loans", widths: tuple[int, ...] = (1280,), scheme: Any = "light") -> Look:
    return Look(path=path, pages=[PageFacts(width=width, height=800, scheme=scheme, elements=20, open_items=list(items)) for width in widths])


def _looks(*items: OpenItem, **more: Any) -> Looks:
    look = _look(*items, **more)
    return Looks(looks=[look], widths=[page.width for page in look.pages])


def _pages(*looks: Look) -> Looks:
    return Looks(looks=list(looks), widths=[1280])


ELSEWHERE = _look(_item(False, False), path="/")  # the same link on a page where it is not the open one


@pytest.mark.parametrize(
    "before",
    [
        _looks(_item(True, True)),  # it said so, and two others looked the same
        _pages(_look(_item(False, True, alike=False)), ELSEWHERE),  # only a class did, and it is plain on another page
    ],
    ids=["it said so before", "only a class did"],
)
def test_a_mark_that_went_is_new(before: Looks) -> None:
    [found] = findings(before, _looks(_item(True, False, look="new plain")))
    assert (found.rule, found.family, found.origin, found.path) == ("lost-mark", "broken", "new", "/loans")
    assert found.elements == ['link "Loans"'] and "Loans" not in explain(found)


GONE = _item(True, False, look="new plain")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (_looks(_item(True, False)), _looks(GONE)),  # the app never had one
        (_looks(), _looks(GONE)),  # nor here, or it was not there to be seen
        (_looks(_item(True, True)), _looks(_item(True, True))),
        (_looks(_item(True, True)), _looks()),  # the menu is folded away, or gone: other rules say that
        (_looks(_item(True, True), path="/"), _looks(GONE)),  # seen on another page only
        (_looks(_item(False, True, "New")), _looks(GONE)),  # another one stood out
        (_looks(_item(True, True), scheme="dark"), _looks(GONE, scheme="dark")),  # light is what is asked
        (_looks(_item(True, True, look="as ever")), _looks(_item(True, False, look="as ever"))),  # the others changed
        (_looks(_item(True, True, alike=False)), _looks(GONE)),  # the one other thing was a button of another look
        (_looks(_item(False, True)), _looks(GONE)),  # a button that always stood out, and nothing says why
        (_pages(_look(_item(False, True, look="as ever")), _look(_item(False, True, look="as ever"), path="/")), _looks(GONE)),
        # It looks different where it is not open, by its picture for example.
        (_looks(_item(True, True)), _pages(_look(GONE), _look(_item(False, False, look="other"), path="/"))),
    ],
)
def test_in_doubt_nothing_is_said(before: Looks, after: Looks) -> None:
    assert findings(before, after) == []


def test_with_nothing_before_there_is_no_mark_to_lose() -> None:
    assert findings(None, _looks(GONE)) == []
    assert findings(None, _looks(GONE), new_app=True) == []
    assert absolute(_looks(GONE)) == []


def test_it_is_said_once_for_all_widths_and_can_be_left_out() -> None:
    widths = (375, 768, 1280)
    before, after = _looks(_item(True, True), widths=widths), _looks(GONE, widths=widths)
    [found] = findings(before, after)
    assert found.widths == [375, 768, 1280] and found.count == 1
    assert findings(before, after, allow=["lost-mark"]) == []


HOME = '<a href="/" aria-current="page">Home</a>'
MAIL = '<nav><a href="/a">Tasks</a><a href="/b" aria-current="page">Messages{}</a><a href="/c">Notes</a></nav>'
TABS = '<div role=tablist><button role=tab aria-selected=true>One</button><button role=tab {0}>Two</button><button role=tab {0}>Three</button></div>'
LIST = '<nav><ul><li><a href="/a">Tasks</a></li><li><a href="/b">Notes</a></li><li><a href="/c" aria-current="page">Mail</a></li></ul></nav>'
SIGNS = (
    '<nav><a href="/" aria-current="page"><svg width=16 height=16><path d="{}"/></svg>Home</a>'
    '<a href="/a"><svg width=16 height=16><path d="M1 1h9v2H1z"/></svg>Find</a><a href="/b"><svg width=16 height=16><path d="M2 2h9v3H2z"/></svg>Me</a></nav>'
)
NEVER_MARKED = {
    "a link was added beside a button": (f"<nav>{HOME}<a class=go href=/up>Sign up</a></nav>", f"<nav>{HOME}<a href=/p>Pricing</a><a class=go href=/up>Sign up</a></nav>", ".go{background:#0b5c4a;color:#fff}", None),
    "the button is plain now": (f"<nav>{HOME}<a class=go href=/up>Sign up</a></nav>",) * 2 + (".go{background:#0b5c4a;color:#fff}", ""),
    "a dot for new mail went": (MAIL.format("<i></i>"), MAIL.format(""), "i{display:inline-block;width:6px;height:6px;background:#b00}", None),
    "the other tabs can be used now": (TABS.format("disabled"), TABS.format(""), "button{color:#111;background:#fff;border:0}button:disabled{opacity:.4}", None),
    "another picture is the mark now": (SIGNS.format("M0 0h9v9H0z"), SIGNS.format("M0 0h9v9H0zM3 3h3v3H3z"), "[aria-current]{color:#b00}", ""),
    "the lines between the items went": (LIST, LIST, "li+li{border-top:1px solid #999}", ""),
    "the line of all but the last went": (LIST, LIST, "a{border-bottom:1px solid #999}li:last-child a{border:0}", ""),
}


@pytest.mark.parametrize("name", NEVER_MARKED)
async def test_a_menu_that_never_marked_the_open_one_loses_nothing(name: str, shared: Any) -> None:
    before, after, css, then = NEVER_MARKED[name]
    was, now = await _facts(shared, before, css), await _facts(shared, after, css if then is None else then)
    assert [item for item in now.open_items if item.said and not item.shown]
    found = findings(_pages(Look(path="/", pages=[was])), _pages(Look(path="/", pages=[now])))
    assert "lost-mark" not in [f.rule for f in found]


PILL = '<div role=tablist style="position:relative">{}<button role=tab aria-selected=true>One</button><button role=tab>Two</button><button role=tab>Three</button></div>'
BAR = '<span style="position:absolute;left:8px;bottom:0;width:30px;height:3px;background:#0b5c4a"></span>'
OPEN_LIST = LIST.replace('<li><a href="/c"', '<li class=on><a href="/c"')
NUMBERS = "<nav>" + "".join(f"<a href='?p={n}'{' aria-current=page' if n == 2 else ''}>{n}</a> " for n in range(1, 6)) + "</nav>"
WRAPPED = '<nav><a href="/" aria-current="page"><span>Home</span></a><a href="/a">Tasks</a><a href="/b">Notes</a></nav>'
LOST = {
    "of the numbers of pages": (NUMBERS, NUMBERS, "a[aria-current]{background:#0b5c4a;color:#fff}", ""),
    "painted around its words": (WRAPPED, WRAPPED, "span{background:#0b5c4a;color:#fff}", ""),
    "painted on the item of the list": (OPEN_LIST, OPEN_LIST, ".on{background:#0b5c4a}", ""),
    "painted on the link": (LIST, LIST, "a[aria-current]{background:#0b5c4a;color:#fff}", ""),
    "a bar that slides under it": (PILL.format(BAR), PILL.format(""), "button{border:0;background:none;padding:8px;font-size:16px}", None),
}


@pytest.mark.parametrize("name", LOST)
async def test_a_mark_that_went_is_named_wherever_it_was_painted(name: str, shared: Any) -> None:
    before, after, css, then = LOST[name]
    was, now = await _facts(shared, before, css), await _facts(shared, after, css if then is None else then)
    found = findings(_pages(Look(path="/", pages=[was])), _pages(Look(path="/", pages=[now])))
    assert ("lost-mark", "new") in [(f.rule, f.origin) for f in found]


STILL_MARKED = {
    "larger": ".on{transform:scale(1.2)}",
    "higher": ".on{transform:translateY(-3px)}",
    "through a filter": ".on{filter:brightness(2)}",
    "rounder": "a{background:#eee}.on{border-radius:12px}",
    "a filled sign of a font": ".on{font-variation-settings:'FILL' 1}",
    "a bar of the menu itself": "nav{position:relative}nav::before{content:'';position:absolute;left:64px;bottom:0;width:50px;height:3px;background:#0b5c4a}",
}


@pytest.mark.parametrize("name", STILL_MARKED)
async def test_whatever_marks_it_is_a_mark(name: str, shared: Any) -> None:
    [(_, _, shown)] = [item for item in await _open(shared, _menu("on"), STILL_MARKED[name]) if item[1]]
    assert shown


async def test_a_page_with_thousands_of_links_is_measured_in_time(shared: Any) -> None:
    links = "".join(f"<a href=/n{n} class=b>Link {n}</a>" for n in range(3000))
    begun = time.monotonic()
    await _facts(shared, f"<div>{links}</div>", ".b{display:inline-block;margin:4px}")
    assert time.monotonic() - begun < 12  # it took 9 s for this menu alone when it was quadratic


async def test_the_pages_of_the_ticket(shared: Any) -> None:
    """Two links only, and before the change nothing but a class said which one is open."""

    def before(first: str, second: str) -> str:
        return f'<nav><a class="{first}" href="/">Tools</a><a class="{second}" href="/loans">Loans</a></nav>'

    on = ".on{color:#b00;text-decoration:underline}"
    after = '<nav><a class="text-link underline" aria-current="page" href="/">Tools</a><a class="text-link" href="/loans">Loans</a></nav>'
    was = _pages(Look(path="/", pages=[await _facts(shared, before("on", ""), on)]), Look(path="/loans", pages=[await _facts(shared, before("", "on"), on)]))
    lost = _pages(Look(path="/", pages=[await _facts(shared, after, UNDERLINE + WINS)]))
    kept = _pages(Look(path="/", pages=[await _facts(shared, after, WINS + UNDERLINE)]))
    assert ("lost-mark", "new") in [(f.rule, f.origin) for f in findings(was, lost)] and "lost-mark" not in [f.rule for f in findings(was, kept)]


# -- in a run ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["repair", "report"])
async def test_a_run_that_loses_the_mark_does_not_end_without_a_word(mode: str, tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    page = (project / "index.html").read_text(encoding="utf-8")
    style = STYLE + "#menu a { color: #1d4ed8; text-decoration: none; font-size: 16px; padding: 8px; }\n"
    wins = "#menu a.on { text-decoration: underline; }\n"

    def with_menu(says: str) -> str:
        links = f'<a class="on" {says} href="/">All tasks</a> <a href="/#done">Done</a> <a href="/#old">Old</a>'
        return page.replace("</footer>", f'</footer>\n    <nav id="menu">{links}</nav><p>All new</p>')

    (project / "index.html").write_text(with_menu('aria-current="page"'), encoding="utf-8")
    (project / "style.css").write_text(style + wins, encoding="utf-8")
    lost = {"index.html": with_menu('aria-current="page"'), "style.css": style + ".on { text-decoration: underline; }\n", "app.js": GOOD_JS}
    agent = RecordingAgent([lost, {"style.css": style + wins}])
    outcome = await _graph(project, agent, look=mode).run(_made(project, {"new": _shows("/", "All new")}))

    assert outcome.terminal == "succeeded", outcome.reason  # how a page looks is never a verdict
    said = [note.explanation for note in _looks_of(outcome) if "which one is open" in note.explanation]
    if mode == "repair":
        assert len(agent.prompts) == 2 and "which one is open" in agent.prompts[1] and said == []
    else:
        assert len(agent.prompts) == 1 and len(said) == 1
