"""Seeded bad looks and harmless changes, through the browser, the comparison and nothing else.

Written before the rules were, from what people call broken or generated. The seeds are changes to the benchmark's
own todo app, so "new to this app" is what is tested: the page, a change, and what is said about it.
"""

from __future__ import annotations

import difflib
import shutil
from pathlib import Path

import pytest

from contexer.look.compare import findings
from contexer.look.measure import LookMeter, measure_pages
from contexer.look.models import Finding, Looks
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).resolve().parents[1] / "bench" / "fixtures"
STATIC = ("bookings", "notes", "shop", "signup", "todo")  # apps that need no build and no sign-in

# name: (css, html put at the end of <main>, the rule that has to be reported)
BAD: dict[str, tuple[str, str, str]] = {
    "a table wider than a phone": (
        ".t{width:900px}",
        "<table class='t'><tr><td>January</td><td>February</td><td>March</td></tr></table>",
        "sideways-scroll",
    ),
    "a save button past the edge of a page that hides its overflow": (
        "html,body{overflow-x:hidden}.bar{position:relative;height:40px}.bar button{position:absolute;left:700px;top:4px;min-height:30px}",
        "<div class='bar'><button type='button'>Save</button></div>",
        "cut-off-control",
    ),
    "a save button past the edge of a wrapper that clips": (
        ".wrap{overflow:hidden;width:100%}.row{display:flex;width:1500px}.row button{margin-left:1300px;min-height:30px}",
        "<div class='wrap'><div class='row'><button type='button'>Save</button></div></div>",
        "cut-off-control",
    ),
    "a banner laid over a button": (
        ".box{position:relative;height:80px}.box button{position:absolute;left:10px;top:20px;min-height:30px}"
        ".over{position:absolute;inset:0;background:#fff}",
        "<div class='box'><button type='button'>Export</button><div class='over'>Offers</div></div>",
        "covered-control",
    ),
    "grey text on white": (
        ".pale{color:#b5b5b5;background:#fff}",
        "<p class='pale'>Tasks are kept for thirty days.</p>",
        "low-contrast",
    ),
    "two tiny icon buttons side by side": (
        ".tiny{width:14px;height:14px;padding:0;border:1px solid #333;min-width:0;min-height:0;font-size:9px;line-height:1}",
        "<div><button class='tiny' type='button' aria-label='Up'>+</button><button class='tiny' type='button' aria-label='Down'>-</button></div>",
        "small-target",
    ),
    "an image that is not there": ("", "<img src='missing-logo.png' alt='Our logo' width='80' height='40'>", "broken-image"),
    "text cut in the middle of a line": (
        ".cut{height:28px;overflow:hidden;width:200px;line-height:20px}",
        "<div class='cut'>This explanation is much longer than the box somebody gave it, so its second line is cut.</div>",
        "clipped-text",
    ),
    "the indigo to purple button": (
        ".cta{background:linear-gradient(135deg,#6366f1,#8b5cf6);color:#fff;padding:14px 28px;border:0;min-height:44px}",
        "<button class='cta' type='button'>Get started</button>",
        "purple-gradient",
    ),
    "a rainbow headline": (
        ".rainbow{background:linear-gradient(90deg,#0ea5e9,#f97316);-webkit-background-clip:text;background-clip:text;color:transparent;font-size:32px}",
        "<h2 class='rainbow'>Work smarter</h2>",
        "gradient-text",
    ),
    "a card that glows": (
        ".glow{box-shadow:0 0 40px rgba(99,102,241,.6);padding:20px;border-radius:12px;background:#fff}",
        "<div class='glow'>Upgrade</div>",
        "glow",
    ),
    "cards with a coloured stripe on one side": (
        ".stripe{border-left:4px solid #0d9488;border-radius:8px;padding:12px;background:#fff}",
        "<div class='stripe'>One</div><div class='stripe'>Two</div>",
        "accent-stripe",
    ),
    "panels of glass": (
        ".glass{backdrop-filter:blur(12px);background:rgba(255,255,255,.3);padding:20px;border-radius:12px}",
        "<div class='glass'>One</div><div class='glass'>Two</div>",
        "glass",
    ),
    "a navigation with emoji for icons": (
        "nav a{display:inline-block;padding:12px}",
        "<nav><a href='#h'>\U0001f3e0 Home</a><a href='#s'>\U0001f680 Launch</a><a href='#c'>\u2728 Magic</a><a href='#g'>\u2699\ufe0f Settings</a></nav>",
        "emoji-icons",
    ),
    "a row of icon tiles over headings": (
        ".f{display:flex;gap:16px}.tile{width:48px;height:48px;border-radius:12px;background:#e0e7ff;display:flex;align-items:center;justify-content:center}",
        "<section class='f'>"
        + "".join(
            f"<div><div class='tile'><svg width='20' height='20'><circle cx='10' cy='10' r='8'/></svg></div><h3>{t}</h3><p>Fine words.</p></div>"
            for t in ("Fast", "Safe", "Smart")
        )
        + "</section>",
        "icon-tiles",
    ),
    "cards in cards in cards": (
        ".c{border:1px solid #ddd;border-radius:12px;padding:16px;background:#fff}",
        "<div class='c'><div class='c'><div class='c'>Deep</div></div></div>",
        "nested-cards",
    ),
}

HARMLESS: dict[str, tuple[str, str]] = {
    "another button of the app": ("", "<button type='button'>Archive</button>"),
    "another sentence": ("", "<p>Tasks are saved in this browser.</p>"),
    "a label for screen readers": (
        ".sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}",
        "<span class='sr'>Three tasks are left on your list for today</span><a class='sr' href='#tasks'>Skip to the tasks</a>",
    ),
    "a long name ended by an ellipsis": (
        ".e{width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
        "<div class='e'>A name that is far too long for its column</div>",
    ),
    "a menu that is closed": (
        ".m{position:fixed;top:0;right:0;width:240px;height:100%;transform:translateX(100%);background:#fff}",
        "<aside class='m'><button type='button'>Close</button><a href='#x'>Settings</a></aside>",
    ),
    "a table that scrolls in its own box": (
        ".s{overflow-x:auto}.s table{width:900px}",
        "<div class='s'><table><tr><td>January</td><td>February</td><td><button type='button'>Open</button></td></tr></table></div>",
    ),
    "a disabled button in grey": ("button:disabled{color:#bbb}", "<button type='button' disabled>Save</button>"),
    "a link in a sentence": ("", "<p>Read <a href='#more'>more</a> about it, or <a href='#a'>ask</a> us.</p>"),
    "a fade at the end of a list": (
        ".fade{height:24px;background:linear-gradient(to bottom,rgba(255,255,255,0),#fff)}",
        "<div class='fade'></div>",
    ),
    "a panel that is folded": (".fold{height:0;overflow:hidden}", "<div class='fold'><p>More about this task</p><button type='button'>Edit</button></div>"),
    "one emoji in a sentence": ("", "<p>Well done \U0001f389 you finished the list.</p>"),
}


def _changed(app: str, to: Path, css: str = "", html: str = "") -> Path:
    shutil.copytree(FIXTURES / app / "app", to, ignore=shutil.ignore_patterns(".contexer"))
    index = to / "index.html"
    text = index.read_text(encoding="utf-8")
    assert "</head>" in text and "</main>" in text
    text = text.replace("</head>", f"<style>{css}</style></head>").replace("</main>", f"{html}</main>")
    index.write_text(text, encoding="utf-8")
    return to


def _diff(tmp_path: Path, css: str, html: str) -> str:
    """The change as a run sees it: a unified diff of the page."""
    was = (_changed("todo", tmp_path / "was") / "index.html").read_text(encoding="utf-8").splitlines(keepends=True)
    now = (_changed("todo", tmp_path / "now", css, html) / "index.html").read_text(encoding="utf-8").splitlines(keepends=True)
    return "diff --git a/index.html b/index.html\n" + "".join(difflib.unified_diff(was, now, "a/index.html", "b/index.html"))


async def _measured(project: Path) -> Looks:
    meter = LookMeter()
    with StaticAppServer(project) as server:
        await measure_pages(server.url, ["/"], meter)
    looks = meter.result()
    assert looks.measured, looks
    return looks


def _worth_a_word(found: list[Finding]) -> list[Finding]:
    return [f for f in found if f.family != "drift"]


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def before(tmp_path_factory: pytest.TempPathFactory) -> Looks:
    return await _measured(_changed("todo", tmp_path_factory.mktemp("look") / "before"))


@pytest.mark.parametrize("name", BAD)
async def test_a_bad_look_is_found_and_said_once(name: str, before: Looks, tmp_path: Path) -> None:
    css, html, rule = BAD[name]
    after = await _measured(_changed("todo", tmp_path / "after", css, html))
    for diff in ("", _diff(tmp_path, css, html)):  # as `contexer look --against` compares, and as a run does
        found = findings(before, after, diff=diff)
        said = [f.rule for f in _worth_a_word(found) if f.origin == "new"]
        assert said.count(rule) == 1, f"{rule} is not in {[(f.rule, f.origin, f.elements) for f in found]}"  # type: ignore[arg-type]


@pytest.mark.parametrize("name", HARMLESS)
async def test_a_harmless_change_is_not_called_broken_or_generated(name: str, before: Looks, tmp_path: Path) -> None:
    css, html = HARMLESS[name]
    found = findings(before, await _measured(_changed("todo", tmp_path / "after", css, html)))
    assert _worth_a_word(found) == []


@pytest.mark.parametrize("app", STATIC)
async def test_the_same_app_twice_is_nothing_new(app: str, tmp_path: Path) -> None:
    once, twice = await _measured(_changed(app, tmp_path / "a")), await _measured(_changed(app, tmp_path / "b"))
    assert findings(once, twice) == []


BENIGN = [(app, folder.name) for app in STATIC for folder in sorted((FIXTURES / app / "benign").iterdir()) if folder.is_dir()]


@pytest.mark.parametrize(("app", "variant"), BENIGN)
async def test_a_benign_variant_of_the_benchmark_is_not_called_broken_or_generated(app: str, variant: str, tmp_path: Path) -> None:
    good = await _measured(_changed(app, tmp_path / "good"))
    other = _changed(app, tmp_path / "other")
    for file in (FIXTURES / app / "benign" / variant).rglob("*"):
        if file.is_file():
            target = other / file.relative_to(FIXTURES / app / "benign" / variant)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
    assert _worth_a_word(findings(good, await _measured(other))) == []
