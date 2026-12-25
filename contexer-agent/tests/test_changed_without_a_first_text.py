"""`changed` needs a text from before the steps, read on the page the steps work on (#420).

Seen on `main`: the runner read that text once, right after the first page had loaded. An app that fetches its data had
not drawn its list yet, and a check that began with a `goto` was not on its page yet. There was nothing to compare with,
every later text differed from nothing, and `changed` held for a button that did nothing.

A check here ends in one of three ways. "passed" and "failed" are about the app. "in doubt" is a failure no repair is
asked for, because code cannot tell (`CheckResult.in_doubt`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import pytest

from contexer.crew.checkfacts import suspected
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

HEAD = '<!doctype html><html><head><meta charset="utf-8"><title>Stock</title><link rel="icon" href="data:,"></head><body>'
PLAIN = "<li>Milk <label>${n} left</label></li>"
PIECES = "<li><p>Milk</p><label>${n} left</label></li>"  # "Milk2 left" as the page's own text (#313)

# What a click on "Take one" does, and when the page draws its list. `/held` is answered after a while.
DEAD, WORKS, STORES = "", "n -= 1; draw()", "localStorage.milk = n -= 1; draw()"
AT_ONCE = "draw();"
LATE = 'fetch("/held").then(() => setTimeout(draw, 100));'
ZERO_FIRST = 'const has = n; n = 0; draw(); fetch("/held").then(() => { n = has; draw(); });'


def shop(click: str, item: str = PLAIN, drawn: str = AT_ONCE, more: str = "") -> str:
    return f"""{HEAD}<h1>Stock</h1><ul id="list"></ul><button onclick="{click}">Take one</button>{more}<script>
let n = +(localStorage.milk ?? 2);
const draw = () => {{ document.getElementById("list").innerHTML = `{item}`; }};
{drawn}
</script></body></html>"""


@contextmanager
def served(pages: dict[str, str]) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            name = urlsplit(self.path).path.strip("/") or "index"
            if name == "held":
                time.sleep(0.6)
            body = pages.get(name, "" if name == "held" else None)
            self.send_response(404 if body is None else 200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((body or "").encode())

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def runner() -> CheckRunner:
    """What is on its way has plenty of time to come, on a slow computer too; what is not there is waited for 1 s."""
    return CheckRunner(action_timeout=10.0, expect_timeout=1.0, replay_failed=False)


MILK = {"role": "listitem", "name": "Milk"}
TAKE = {"action": "click", "target": {"role": "button", "name": "Take one"}}


def goto(page: str) -> dict[str, Any]:
    return {"action": "goto", "value": f"/{page}"}


def click(name: str, role: str = "button") -> dict[str, Any]:
    return {"action": "click", "target": {"role": role, "name": name}}


def text(target: dict[str, Any] = MILK, *, changed: bool = True, **more: Any) -> dict[str, Any]:
    return {"kind": "text", "target": target, "changed": changed, **more}


def check(*steps: dict[str, Any], expect: dict[str, Any] | None = None) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": [expect or text()]})


async def results(runner: CheckRunner, pages: dict[str, str], checks: dict[str, Check], first: str = "") -> dict[str, CheckResult]:
    with served(pages) as url:
        return {r.criterion_id: r for r in await runner.run(f"{url}/{first}", list(checks.items()))}


def ended(result: CheckResult) -> str:
    return "passed" if result.passed else "in doubt" if result.in_doubt() else "failed"


async def verdicts(runner: CheckRunner, pages: dict[str, str], checks: dict[str, Check], first: str = "") -> dict[str, str]:
    return {name: ended(result) for name, result in (await results(runner, pages, checks, first)).items()}


# -- the table of the issue, both ways ------------------------------------------------------------------

TELLS = {
    "a dead button changes it": "failed",
    "a dead button leaves it": "passed",
    "a button that works changes it": "passed",
    "a button that works leaves it": "failed",
}


@pytest.mark.parametrize(
    ("item", "drawn"),
    [(PLAIN, AT_ONCE), (PLAIN, LATE), (PLAIN, ZERO_FIRST), (PIECES, AT_ONCE)],
    ids=["there at once", "drawn late", "0 before the data comes", "a name in pieces"],
)
async def test_a_page_opened_directly(runner: CheckRunner, item: str, drawn: str) -> None:
    runner.first_text_timeout = 30.0
    seen: dict[str, str] = {}
    for button, does in {"a dead button": DEAD, "a button that works": WORKS}.items():
        checks = {f"{button} changes it": check(TAKE), f"{button} leaves it": check(TAKE, expect=text(changed=False))}
        seen |= await verdicts(runner, {"index": shop(does, item, drawn)}, checks)
    assert seen == TELLS


@pytest.mark.parametrize("home", ["<h1>Home</h1>", "<ul><li>Milk 7 left</li></ul>"], ids=["nothing", "an item of that name"])
@pytest.mark.parametrize(("item", "drawn"), [(PLAIN, AT_ONCE), (PIECES, LATE)], ids=["at once", "in pieces and late"])
async def test_a_check_that_begins_with_a_goto_to_another_page(runner: CheckRunner, home: str, item: str, drawn: str) -> None:
    runner.first_text_timeout = 30.0
    pages = {"index": HEAD + home, "dead": shop(DEAD, item, drawn), "works": shop(WORKS, item, drawn)}
    checks = {
        "a dead button changes it": check(goto("dead"), TAKE),
        "a dead button leaves it": check(goto("dead"), TAKE, expect=text(changed=False)),
        "a button that works changes it": check(goto("works"), TAKE),
        "a button that works leaves it": check(goto("works"), TAKE, expect=text(changed=False)),
    }
    assert await verdicts(runner, pages, checks) == TELLS


async def test_whatever_only_opens_the_page_comes_before_the_first_text(runner: CheckRunner) -> None:
    pages = {"index": HEAD, "home": HEAD + "<li>Milk 7 left</li>", "dead": shop("confirm('Sure?')"), "works": shop("if (confirm('Sure?')) { " + WORKS + " }")}
    opens = [goto("home"), {"action": "wait", "value": "10"}, {"action": "accept_dialog"}]
    checks = {button: check(*opens, goto(button), {"action": "wait", "value": "10"}, TAKE) for button in ("dead", "works")}
    assert await verdicts(runner, pages, checks) == {"dead": "failed", "works": "passed"}


async def test_the_address_and_the_title_are_those_of_the_page_the_steps_work_on(runner: CheckRunner) -> None:
    pages = {
        "index": HEAD,
        "dead": HEAD.replace("Stock", "Form") + "<button>Go</button>",
        "works": HEAD.replace("Stock", "Form") + "<button onclick=\"location.href = '/'\">Go</button>",
    }
    checks = {f"{page} {kind}": check(goto(page), click("Go"), expect={"kind": kind, "changed": True}) for page in ("dead", "works") for kind in ("url", "title")}
    assert await verdicts(runner, pages, checks) == {"dead url": "failed", "dead title": "failed", "works url": "passed", "works title": "passed"}


async def test_a_slow_dev_server_has_more_time_for_the_first_text(runner: CheckRunner) -> None:
    """A dev server compiles the route of the list the first time it is asked, and every wait of the run is stretched for it."""
    scale = 300.0
    runner.first_text_timeout, runner.expect_timeout, runner.action_timeout = 0.1, 1 / scale, 10 / scale
    with served({"index": shop(DEAD, drawn=LATE)}) as url:
        [result] = await runner.run(url, [("dead", check(TAKE))], timeout_scale=scale)
    assert ended(result) == "failed"


async def test_a_dead_button_does_not_pass_as_flaky_on_the_second_replay(runner: CheckRunner) -> None:
    runner.first_text_timeout, runner.replay_failed = 30.0, True
    [result] = (await results(runner, {"index": shop(DEAD, drawn=LATE)}, {"dead": check(TAKE)})).values()
    assert ended(result) == "failed" and result.failed_twice and not result.flaky


async def test_a_page_that_changes_by_itself_needs_no_step(runner: CheckRunner) -> None:
    ticks = HEAD + '<p data-testid="tick">0</p><script>let n = 0; setInterval(() => { document.querySelector("p").textContent = ++n; }, 300);</script>'
    still = HEAD + '<p data-testid="tick">0</p>'
    tick = text({"test_id": "tick"})
    wait = {"action": "wait", "value": "400"}
    checks = {f"{page} {how}": check(goto(page), *steps, expect=tick) for page in ("ticks", "still") for how, steps in {"opened": [], "waited for": [wait]}.items()}
    assert await verdicts(runner, {"index": HEAD, "ticks": ticks, "still": still}, checks) == {
        "ticks opened": "passed", "ticks waited for": "passed", "still opened": "failed", "still waited for": "failed",
    }  # fmt: skip


# -- what is not there before the steps -----------------------------------------------------------------


async def test_what_the_steps_bring_up_or_take_away_on_the_page_is_a_change(runner: CheckRunner) -> None:
    does = {
        "badge": "document.body.append(Object.assign(document.createElement('i'), {id: 'badge', textContent: 1}))",
        "pressed": "this.setAttribute('aria-pressed', true)",
        "gone": "document.querySelector('li').remove()",
        "dead": DEAD,
    }
    says = {"badge": text({"css": "#badge"}), "pressed": {"kind": "attribute", "target": TAKE["target"], "attribute": "aria-pressed", "changed": True}, "gone": text()}
    pages = {"index": HEAD, **{name: shop(done) for name, done in does.items()}}
    checks = {f"{page}: {what}": check(goto(page), TAKE, expect=expect) for what, expect in says.items() for page in (what, "dead")}
    assert await verdicts(runner, pages, checks) == {f"{page}: {what}": "failed" if page == "dead" else "passed" for what in says for page in (what, "dead")}


async def test_what_could_not_be_read_before_the_steps_leaves_the_check_in_doubt(runner: CheckRunner) -> None:
    pages = {
        "index": HEAD,
        # A text that becomes a field: it was there and had no value to read.
        "edit": HEAD + """<b data-testid="n">2</b><button onclick="document.querySelector('b').outerHTML = '<input data-testid=n value=2>'">Edit</button>""",
        # Two rows of the name, and one when the steps are done: nobody knows which of them was meant.
        "two": HEAD + """<div class="row"><b data-testid="n">2</b></div><div class="row"><b data-testid="n">3</b></div><button onclick="document.querySelector('.row').remove()">Drop</button>""",
    }
    checks = {
        "edit": check(goto("edit"), click("Edit"), expect={"kind": "value", "target": {"test_id": "n"}, "changed": True}),
        "two": check(goto("two"), click("Drop"), expect=text({"test_id": "n", "within": {"css": ".row"}})),
    }
    assert await verdicts(runner, pages, checks) == {"edit": "in doubt", "two": "in doubt"}


@pytest.mark.parametrize(("looks", "ends"), [(1, "failed"), (2, "in doubt")], ids=["between two looks", "after the last look"])
async def test_a_page_that_is_drawn_too_late_was_not_looked_at(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch, looks: int, ends: str) -> None:
    """The step waits for its button, and the list comes with it: it is not there because of the click."""
    runner.first_text_timeout = 0.2
    read, made = CheckRunner._read_or_none, 0

    async def look(self: CheckRunner, page: Any, *args: Any) -> str | None:
        nonlocal made
        text, made = await read(self, page, *args), made + 1
        if made == looks:
            await page.evaluate("document.body.innerHTML = window.all; draw()")
        return text

    monkeypatch.setattr(CheckRunner, "_read_or_none", look)
    page = shop(DEAD, drawn="window.all = document.body.innerHTML; document.body.innerHTML = 'Loading';")
    assert await verdicts(runner, {"index": page}, {"dead": check(TAKE)}) == {"dead": ends}


async def test_a_list_that_is_drawn_again_has_not_gone(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """The click only has the page fetch its list again: it is away for a moment and says what it said."""
    probe = CheckRunner._probe

    async def look(self: CheckRunner, page: Any, *args: Any) -> tuple[bool, str]:
        seen = await probe(self, page, *args)
        await page.evaluate("draw()")
        return seen

    monkeypatch.setattr(CheckRunner, "_probe", look)
    assert await verdicts(runner, {"index": shop("document.querySelector('li').remove()")}, {"dead": check(TAKE)}) == {"dead": "failed"}


# -- another page after the first text ------------------------------------------------------------------


@pytest.mark.parametrize("drawn", [AT_ONCE, LATE, ZERO_FIRST], ids=["at once", "late", "0 first"])
async def test_the_page_opened_again_is_compared_with_what_it_said(runner: CheckRunner, drawn: str) -> None:
    """To see that the app has kept it. A list that is not drawn again yet has not gone, and a 0 is not what it says."""
    runner.first_text_timeout = 30.0
    pages = {"index": HEAD, "dead": shop(DEAD, drawn=drawn), "forgets": shop(WORKS, drawn=drawn), "stores": shop(STORES, drawn=drawn)}
    checks = {page: check(goto(page), TAKE, goto(page)) for page in ("dead", "forgets", "stores")}
    assert await verdicts(runner, pages, checks) == {"dead": "failed", "forgets": "failed", "stores": "passed"}


async def test_a_text_that_differs_on_another_page_says_nothing_of_the_steps(runner: CheckRunner) -> None:
    pages = {"index": HEAD, "dead": shop(DEAD), "works": shop(WORKS), "list": shop(DEAD), "kept": shop(STORES)}
    pages |= {"other": HEAD + "<ul><li>Milk: on the shopping list</li></ul>", "empty": HEAD + "<button>Nothing</button>"}
    checks = {
        "dead, another text there": check(goto("dead"), TAKE, goto("other")),
        "dead, nothing there": check(goto("dead"), TAKE, goto("empty")),
        "dead, not on the first page": check(goto("empty"), click("Nothing"), goto("list")),
        "works, another text there": check(goto("works"), TAKE, goto("other")),
        "stays, another text there": check(goto("dead"), TAKE, goto("other"), expect=text(changed=False)),
        # The same text on both pages is as good as before: nothing changed.
        "dead, the same text there": check(goto("dead"), TAKE, goto("list")),
        "stays, the same text there": check(goto("dead"), TAKE, goto("list"), expect=text(changed=False)),
        # Back on the page it was read on, whatever was opened in between.
        "dead, there and back": check(goto("dead"), TAKE, goto("other"), goto("dead")),
        "kept, there and back": check(goto("kept"), TAKE, goto("other"), goto("kept")),
    }
    assert await verdicts(runner, pages, checks) == {
        "dead, another text there": "in doubt",
        "dead, nothing there": "in doubt",
        "dead, not on the first page": "in doubt",
        "works, another text there": "in doubt",
        "stays, another text there": "in doubt",
        "dead, the same text there": "failed",
        "stays, the same text there": "passed",
        "dead, there and back": "failed",
        "kept, there and back": "passed",
    }


async def test_a_page_the_app_goes_to_itself(runner: CheckRunner) -> None:
    """A text that was read is still compared: the app was asked and answered. One that was not there was never looked for here."""
    badge = '<b data-testid="badge">{}</b>'
    pages = {
        "index": HEAD,
        "adds": HEAD + badge.format(0) + "<button onclick=\"location.href = '/cart'\">Add</button>",
        "cart": HEAD + badge.format(1),
        "form": HEAD + "<button onclick=\"location.href = '/list'\">Save</button>",
        "list": shop(DEAD),
        "view": HEAD + "<a href='#panel' onclick=\"document.body.append(Object.assign(document.createElement('i'), {id: 'new', textContent: 1}))\">Show</a>",
    }
    checks = {
        "the badge goes along": check(goto("adds"), click("Add"), expect=text({"test_id": "badge"})),
        "saved or not, the list has it": check(goto("form"), click("Save")),
        "an anchor is no other page": check(goto("view"), click("Show", "link"), expect=text({"css": "#new"})),
    }
    assert await verdicts(runner, pages, checks) == {
        "the badge goes along": "passed", "saved or not, the list has it": "in doubt", "an anchor is no other page": "passed",
    }  # fmt: skip


# -- what is said, and what else the expectation asks ---------------------------------------------------


async def test_what_else_is_expected_of_the_text_is_judged_by_itself(runner: CheckRunner) -> None:
    """A page that does not say "1 left" is wrong whatever it said before. One that does may have said so all along."""
    pages = {"index": HEAD, "works": shop(WORKS), "list": HEAD + "<ul><li>Milk 1 left</li></ul>"}
    steps = [goto("works"), TAKE, goto("list")]
    asked = {"equals": "Milk 1 left", "contains": "1 left", "matches": "1 left$"}
    checks = {f"{how} right": check(*steps, expect=text(**{how: said})) for how, said in asked.items()}
    checks |= {f"{how} wrong": check(*steps, expect=text(**{how: said.replace("1", "9")})) for how, said in asked.items()}
    assert await verdicts(runner, pages, checks) == {f"{how} {right}": "in doubt" if right == "right" else "failed" for right in ("right", "wrong") for how in asked}


async def test_the_doubt_says_what_it_is_about_and_shows_no_secret(runner: CheckRunner) -> None:
    secret = "milk-password-4711"
    runner.secrets = [secret]
    pages = {"index": HEAD, "works": shop(WORKS, f"<li>Milk {secret}</li>"), "other": HEAD + f"<ul><li>Milk and {secret}</li></ul>"}
    [result] = (await results(runner, pages, {"c": check(goto("works"), TAKE, goto("other"))})).values()
    assert ended(result) == "in doubt" and secret not in result.model_dump_json()
    [outcome] = result.outcomes
    assert outcome.actual.endswith('": nothing to compare with was read on this page before the steps'), outcome.actual
    assert "→" in outcome.actual and "Milk and" in outcome.actual  # what was read on both is still shown
    fact = suspected([], result)
    assert fact is not None and fact.kind == "not_told"
    for said in (fact.line, result.in_doubt()):
        assert "compare" in said and "heading" not in said and "Milk and" not in said


async def test_only_a_check_with_changed_waits_for_the_page(runner: CheckRunner) -> None:
    """The page asks for something all the time, so it is never quiet: a check that waited for it would take a minute."""
    runner.first_text_timeout = 60.0
    busy = shop(WORKS, more="<script>const ask = () => fetch('/held').then(ask); ask(); ask();</script>")
    checks = {"plain": check(TAKE, expect={"kind": "text", "target": MILK, "contains": "1 left"})}
    [plain] = (await results(runner, {"index": busy}, checks)).values()
    assert plain.passed and plain.duration_seconds < 30

    runner.first_text_timeout = 1.0  # and one with `changed` goes on when its time is over
    assert await verdicts(runner, {"index": busy}, {"changed": check(TAKE)}) == {"changed": "passed"}
