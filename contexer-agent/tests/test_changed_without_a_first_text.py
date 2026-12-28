"""`changed` needs a text from before the steps, read on the page the steps work on (#420).

Seen on `main`: the runner read that text once, right after the first page had loaded. An app that fetches its data had
not drawn its list yet, and a check that began with a `goto` was not on its page yet. There was nothing to compare with,
every later text differed from nothing, and `changed` held for a button that did nothing.

A check here ends in one of three ways. "passed" and "failed" are about the app. "in doubt" is a failure no repair is
asked for, because code cannot tell (`CheckResult.in_doubt`).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import pytest
from playwright.async_api import Page

from contexer.crew.checkfacts import suspected
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner, SignInError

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


def check(*steps: dict[str, Any], expect: dict[str, Any] | list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": expect if isinstance(expect, list) else [expect or text()]})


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


async def test_what_changes_while_a_check_only_waits_is_compared_with_before_the_wait(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    perform = CheckRunner._perform

    async def step(self: CheckRunner, page: Any, step: Any, url: str) -> None:
        await perform(self, page, step, url)
        if step.action == "wait":
            await page.evaluate("document.querySelector('p').textContent = 'Welcome'")

    monkeypatch.setattr(CheckRunner, "_perform", step)
    pages = {"index": HEAD, "once": HEAD + "<p>Loading the shop</p>"}
    wait = {"action": "wait", "value": "10"}
    checks = {"waited for": check(goto("once"), wait, expect=text({"css": "p"})), "not waited for": check(goto("once"), expect=text({"css": "p"}))}
    assert await verdicts(runner, pages, checks) == {"waited for": "passed", "not waited for": "failed"}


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


@pytest.mark.parametrize(("does", "ends"), [(DEAD, "failed"), (WORKS, "passed")], ids=["dead", "works"])
async def test_a_page_that_is_drawn_between_two_looks(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch, does: str, ends: str) -> None:
    """The step waits for its button, and the list comes with it: it is not there because of the click."""
    runner.first_text_timeout = 0.2
    read, made = CheckRunner._read_or_none, 0

    async def look(self: CheckRunner, page: Any, *args: Any) -> str | None:
        nonlocal made
        text, made = await read(self, page, *args), made + 1
        if made == 1:
            await page.evaluate("document.body.innerHTML = window.all; draw()")
        return text

    monkeypatch.setattr(CheckRunner, "_read_or_none", look)
    page = shop(does, drawn="window.all = document.body.innerHTML; document.body.innerHTML = 'Loading';")
    assert await verdicts(runner, {"index": page}, {"it": check(TAKE)}) == {"it": ends}


async def test_a_target_that_never_comes_is_waited_for_once(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """The look before the step waits for what the step acts on, and the step does not wait again. It says what it says without a look."""
    runner.action_timeout = 0.5
    perform, done = CheckRunner._perform, []

    async def step(self: CheckRunner, page: Any, step: Any, url: str) -> None:
        done.append(step.action)
        await perform(self, page, step, url)

    monkeypatch.setattr(CheckRunner, "_perform", step)
    rows = "<h2>Now</h2><ul><li>Eggs 1</li><li>Eggs 2</li></ul><h2>Later</h2><ul><li>Tea</li></ul>"
    button = {"role": "button", "name": "Take one"}
    targets = {
        "on the page": button,
        "in a row that is not there": {**button, "within": {"role": "listitem", "name": "Bread"}},
        "in one of several rows": {**button, "within": {"role": "listitem", "name": "Eggs"}},
        "in a row under another heading": {**button, "within": {"role": "listitem", "name": "Tea", "under": "Now"}},
        "in a row that has none": {**button, "within": {"role": "listitem", "name": "Tea"}},
    }
    expects = {"changed": text(), "plain": {"kind": "visible", "target": MILK}}
    checks = {f"{name}: {how}": check({"action": "press", "value": "Escape"}, {"action": "click", "target": target}, expect=expect) for name, target in targets.items() for how, expect in expects.items()}
    seen = await results(runner, {"index": HEAD + rows}, checks)
    said = {name: result.model_dump(include={"failed_step", "blocked", "missing_target", "near", "not_told", "refused_item"}) for name, result in seen.items()}
    for name in targets:
        assert said[f"{name}: changed"] == said[f"{name}: plain"] and "step 2" in said[f"{name}: plain"]["failed_step"], name
    assert done == ["press", "press", "click"] * len(targets)


async def test_a_list_that_is_drawn_again_has_not_gone(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """The click only has the page fetch its list again: it is away for a moment and says what it said."""
    probe = CheckRunner._probe

    async def look(self: CheckRunner, page: Any, *args: Any) -> tuple[bool, str]:
        seen = await probe(self, page, *args)
        await page.evaluate("draw()")
        return seen

    monkeypatch.setattr(CheckRunner, "_probe", look)
    assert await verdicts(runner, {"index": shop("document.querySelector('li').remove()")}, {"dead": check(TAKE)}) == {"dead": "failed"}


async def test_a_list_that_comes_and_goes_has_not_gone(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is fetched again all the time, and away at every other look. The time to come back is over at the first one."""
    runner.first_text_timeout = 0.0
    probe = CheckRunner._probe

    async def look(self: CheckRunner, page: Any, *args: Any) -> tuple[bool, str]:
        seen = await probe(self, page, *args)
        await page.evaluate("document.querySelector('li') ? document.querySelector('li').remove() : draw()")
        return seen

    monkeypatch.setattr(CheckRunner, "_probe", look)
    assert await verdicts(runner, {"index": shop(DEAD)}, {"dead": check(TAKE)}) == {"dead": "failed"}


# -- another page after the first text ------------------------------------------------------------------


@pytest.mark.parametrize("drawn", [AT_ONCE, LATE, ZERO_FIRST], ids=["at once", "late", "0 first"])
async def test_the_page_opened_again_is_compared_with_what_it_said(runner: CheckRunner, drawn: str) -> None:
    """To see that the app has kept it. A list that is not drawn again yet has not gone, and a 0 is not what it says."""
    runner.first_text_timeout = 30.0
    pages = {"index": HEAD, "dead": shop(DEAD, drawn=drawn), "forgets": shop(WORKS, drawn=drawn), "stores": shop(STORES, drawn=drawn)}
    checks = {page: check(goto(page), TAKE, goto(page)) for page in ("dead", "forgets", "stores")}
    assert await verdicts(runner, pages, checks) == {"dead": "failed", "forgets": "failed", "stores": "passed"}


async def test_a_text_that_differs_on_another_page_says_nothing_of_the_steps(runner: CheckRunner) -> None:
    pages = {"index": HEAD, "dead": shop(DEAD), "works": shop(WORKS), "list": shop(DEAD), "kept": shop(STORES), "adds": shop("draw()", drawn="")}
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
        # It is read on the page the last step works on when it was not there before, and compared from there.
        "dead, first seen there": check(goto("empty"), click("Nothing"), goto("dead"), TAKE),
        "works, first seen there": check(goto("empty"), click("Nothing"), goto("works"), TAKE),
        "added there": check(goto("empty"), click("Nothing"), goto("adds"), TAKE),
        "works, first seen there, and then another": check(goto("empty"), click("Nothing"), goto("works"), TAKE, goto("other")),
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
        "dead, first seen there": "in doubt",
        "works, first seen there": "passed",
        "added there": "passed",
        "works, first seen there, and then another": "in doubt",
        "dead, there and back": "failed",
        "kept, there and back": "passed",
    }


async def test_a_page_the_app_goes_to_is_its_answer(runner: CheckRunner) -> None:
    """What was not there and is there now has changed, wherever the app went with it. A button that does nothing leads nowhere."""
    search = HEAD + """<input aria-label="Search"><button onclick="CLICK">Go</button><ul></ul><script>
const at = () => '?q=' + document.querySelector('input').value;
const draw = () => { const q = new URLSearchParams(location.search).get('q'); document.querySelector('ul').innerHTML = q ? `<li>${q} 2 left</li>` : ''; };
draw();
</script>"""
    form = HEAD + '<button onclick="CLICK">Save</button>'
    says = "document.body.append(Object.assign(document.createElement('p'), {role: 'status', textContent: 'Saved'}))"
    does = {
        "search, the word in the address": (search, "history.pushState({}, '', at()); draw()", "passed"),
        "search, a page of its own": (search, "location.search = at()", "passed"),
        "search, dead": (search, DEAD, "failed"),
        "search, the word is lost": (search, "history.pushState({}, '', '?q='); draw()", "failed"),
        "save, to the list": (form, "localStorage.milk = 2; location.href = '/list'", "passed"),
        "save, dead": (form, DEAD, "failed"),
        "save, the row is lost": (form, "location.href = '/list'", "failed"),
        "one page, a message at another address": (form, f"history.pushState({{}}, '', '#/done'); {says}", "passed"),
        "one page, no message": (form, "history.pushState({}, '', '#/done')", "failed"),
    }
    # A text that was read before goes along to another page and is compared there.
    badge = '<b data-testid="badge">{}</b>'
    pages = {"index": HEAD, "list": HEAD + "<ul></ul><script>if (localStorage.milk) document.querySelector('ul').innerHTML = '<li>Milk 2 left</li>';</script>"}
    pages |= {"adds": HEAD + badge.format(0) + "<button onclick=\"location.href = '/cart'\">Add</button>", "cart": HEAD + badge.format(1)}
    checks = {"the badge goes along": check(goto("adds"), click("Add"), expect=text({"test_id": "badge"}))}
    for n, (name, (page, clicked, _)) in enumerate(does.items()):
        pages[f"p{n}"] = page.replace("CLICK", clicked)
        steps = [{"action": "fill", "target": {"label": "Search"}, "value": "Milk"}, click("Go")] if page is search else [click("Save")]
        checks[name] = check(goto(f"p{n}"), *steps, expect=text({"role": "status"}) if name.startswith("one page") else text())
    checks["save, to the list, and what it says"] = check(goto("p4"), click("Save"), expect=text(contains="2 left"))
    assert await verdicts(runner, pages, checks) == {
        "the badge goes along": "passed", **{name: ends for name, (_, _, ends) in does.items()}, "save, to the list, and what it says": "passed",
    }  # fmt: skip


def stock(does: str = "", more: str = "") -> str:
    """An app with its list at "/", and at every other address a page with a Save."""
    return HEAD + """<div></div><script>
const draw = () => { document.querySelector("div").innerHTML = location.pathname === "/"
  ? `<h1>Stock</h1><ul><li>Milk ${localStorage.n ?? 2} left</li></ul><p data-testid="count">${localStorage.c ?? 3} items</p><button>Sort</button>`
  : `<h1>Edit</h1>MORE<button onclick="DOES">Save</button>`; };
draw();
</script>""".replace("DOES", does).replace("MORE", more)


STORED = "localStorage.n = 5; localStorage.c = 2; "


async def test_an_app_that_goes_back_to_where_the_check_came_from(runner: CheckRunner) -> None:
    """A Save that stores nothing leads to the list too, and the list says what it said when the check was opened."""
    runner.first_text_timeout = 0.2
    leads = {"load": "location.href = '/'", "one page": "history.pushState({}, '', '/'); draw()"}
    pages = {"index": stock()}
    for how, where in leads.items():
        pages |= {f"{how[:3]}-dead": stock(where), f"{how[:3]}-works": stock(STORED + where)}
    # Found by a search what the first page lists too: at another address, so the search did it.
    pages["search"] = HEAD + "<button onclick=\"document.querySelector('ul').innerHTML = '<li>Milk 2 left</li>'\">Save</button><ul></ul>"
    save, count = click("Save"), {"test_id": "count"}
    does = {
        "save, dead": ([goto("loa-dead"), save], text(), "failed"),
        "save, works": ([goto("loa-works"), save], text(), "passed"),
        "save in one page, dead": ([goto("one-dead"), save], text(), "failed"),
        "save in one page, works": ([goto("one-works"), save], text(), "passed"),
        "delete, dead": ([goto("loa-dead"), save], text(count), "failed"),
        "delete, works": ([goto("loa-works"), save], text(count), "passed"),
        "cancel, right": ([goto("loa-dead"), save], text(changed=False), "passed"),
        "cancel, wrong": ([goto("loa-works"), save], text(changed=False), "failed"),
        "save, dead, and a step on the list": ([goto("loa-dead"), save, click("Sort")], text(), "failed"),
        "save, dead, and the list opened again": ([goto("loa-dead"), save, goto("")], text(), "failed"),
        "search": ([goto("search"), save], text(), "passed"),
    }
    seen = await results(runner, pages, {name: check(*steps, expect=expect) for name, (steps, expect, _) in does.items()})
    assert {name: ended(result) for name, result in seen.items()} == {name: ends for name, (_, _, ends) in does.items()}
    # It is not said to have come up: a coding agent would look for what is wrong with that.
    assert seen["save, dead"].outcomes[0].actual == '"Milk 2 left" → "Milk 2 left"'


@pytest.mark.parametrize(
    ("leads", "more"),
    [("location.href = '/?saved=1'", ""), ("history.pushState({}, '', '/#saved'); draw()", ""), ("location.href = '/'", "<ol><li>Stock</li><li>Milk</li></ol>")],
    ids=["another query", "another hash", "a breadcrumb on the page with the button"],
)
async def test_an_app_that_may_have_gone_back_there_is_left_to_a_person(runner: CheckRunner, leads: str, more: str) -> None:
    """A search at "/?q=Milk" finds what "/" lists, and a Save that stores nothing leads to "/?saved=1". They look the same."""
    runner.first_text_timeout = 0.2
    pages = {"index": stock(), "dead": stock(leads, more), "works": stock(STORED + leads, more)}
    save = click("Save")
    checks = {
        "dead": check(goto("dead"), save),
        "works": check(goto("works"), save),
        "stays": check(goto("dead"), save, expect=text(changed=False)),
        # A right sign-in that leads home is one too: only the address and the title are known to be others.
        "heading": check(goto("dead"), save, expect=text({"role": "heading"})),
        "plainly wrong": check(goto("dead"), save, expect=text(contains="5 left")),
    }
    seen = await results(runner, pages, checks)
    assert {name: ended(result) for name, result in seen.items()} == {
        "dead": "in doubt", "works": "passed", "stays": "in doubt", "heading": "in doubt", "plainly wrong": "failed",
    }  # fmt: skip
    fact = suspected([], seen["dead"])
    assert fact is not None and fact.kind == "not_told"
    for said in (seen["dead"].outcomes[0].actual, fact.line):
        assert "the page the check came from said the same before the steps" in said and "heading" not in said


async def test_a_sign_in_that_leads_to_what_was_not_there(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {"login": HEAD + "<button onclick=\"location.href = '/home'\">Sign in</button>", "stays": HEAD + "<button>Sign in</button>", "home": HEAD + "<p id=user>Ann</p>"}
    flow = check(click("Sign in"), expect=text({"css": "#user"}))
    with served(pages) as url:
        await runner.sign_in(url, "/login", flow)
        monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.0)
        with pytest.raises(SignInError):
            await runner.sign_in(url, "/stays", flow)


async def test_a_sign_in_on_a_slow_dev_server_has_more_time_for_the_first_text(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    scale = 300.0
    runner.first_text_timeout, runner.expect_timeout, runner.action_timeout = 0.1, 1 / scale, 10 / scale
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1 / scale)
    with served({"login": shop(DEAD, drawn=LATE)}) as url:
        with pytest.raises(SignInError):
            await runner.sign_in(url, "/login", check(TAKE), timeout_scale=scale)


# -- what a step before the last one brings up ----------------------------------------------------------

OPEN = click("Open")


async def test_what_an_earlier_step_brought_up_is_compared_with_what_it_said_then(runner: CheckRunner) -> None:
    """A tab that is opened, and then a button that does nothing: the text differs from before the steps, and not by the button.

    "Add, then close the drawer" looks the same to code, and is right. So the same text is a person's to judge, both ways.
    """
    opens = "<button onclick=\"draw()\">Open</button><button onclick=\"document.querySelector('li')?.remove()\">Clear</button>"
    pages = {"index": HEAD, "dead": shop(DEAD, drawn="", more=opens), "works": shop(WORKS, drawn="", more=opens)}
    pages |= {f"to-{page}": HEAD + f"<a href='/{page}-list'>Stock</a>" for page in ("dead", "works")}
    pages |= {"dead-list": shop(DEAD), "works-list": shop(WORKS)}
    pages["drawer"] = shop("draw()", drawn="", more='<button onclick="this.remove()">Close</button>')
    link = click("Stock", "link")
    steps = {
        "tab, dead": ([goto("dead"), OPEN, TAKE], "in doubt", "in doubt"),
        "tab, works": ([goto("works"), OPEN, TAKE], "passed", "failed"),
        "tab, works, and a dead one": ([goto("works"), OPEN, TAKE, OPEN], "passed", "failed"),
        "link, dead": ([goto("to-dead"), link, TAKE], "in doubt", "in doubt"),
        "link, works": ([goto("to-works"), link, TAKE], "passed", "failed"),
        "add, then close": ([goto("drawer"), TAKE, click("Close")], "in doubt", "in doubt"),
        # Not there, there, not there: as before the steps.
        "tab, and gone again": ([goto("dead"), OPEN, click("Clear")], "failed", "failed"),
        "never there": ([goto("dead"), TAKE, TAKE], "failed", "failed"),
    }
    checks = {f"{name}: {how}": check(*does, expect=text(changed=how == "changes")) for name, (does, *_) in steps.items() for how in ("changes", "stays")}
    seen = await results(runner, pages, checks)
    assert {name: ended(result) for name, result in seen.items()} == {
        f"{name}: {how}": ends for name, (_, *both) in steps.items() for how, ends in zip(("changes", "stays"), both, strict=True)
    }  # fmt: skip
    doubted = seen["tab, dead: changes"]
    fact = suspected([], doubted)
    assert fact is not None and fact.kind == "not_told"
    for said in (doubted.outcomes[0].actual, fact.line, doubted.in_doubt()):
        assert "an earlier step brought it up" in said and "nothing to compare" not in said and "heading" not in said


@pytest.mark.parametrize("where", ["behind a link", "together with the button"])
async def test_what_is_still_on_its_way_before_the_last_step(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    """The list has to be fetched. It is looked for once its page is quiet, and once what the step acts on is there."""
    read = CheckRunner._read_or_none

    async def look(self: CheckRunner, page: Any, *args: Any) -> str | None:
        text = await read(self, page, *args)
        self.first_text_timeout = 30.0  # what is not there at first is waited for 1 s, and what is on its way has plenty of time
        return text

    monkeypatch.setattr(CheckRunner, "_read_or_none", look)
    whole = "const all = document.body.innerHTML; const show = () => { document.body.innerHTML = all; draw(); }; document.body.innerHTML = '<button>Open</button>';"
    whole += "document.querySelector('button').onclick = () => fetch('/held').then(show);"
    pages = {"index": HEAD + "<a href='/stock'>Stock</a>", "stock": shop(DEAD, drawn=LATE), "tab": shop(DEAD, drawn=whole)}
    steps = [click("Stock", "link"), TAKE] if where == "behind a link" else [goto("tab"), OPEN, TAKE]
    assert await verdicts(runner, pages, {"dead": check(*steps)}) == {"dead": "in doubt"}


async def test_a_page_behind_a_link_has_the_time_of_the_step_to_draw_what_the_step_acts_on(runner: CheckRunner) -> None:
    runner.first_text_timeout = 0.1
    whole = "const all = document.body.innerHTML; document.body.innerHTML = ''; fetch('/held').then(() => { document.body.innerHTML = all; draw(); });"
    pages = {"index": HEAD + "<a href='/dead'>Dead</a><a href='/works'>Works</a>", "dead": shop(DEAD, drawn=whole), "works": shop(WORKS, drawn=whole)}
    checks = {name: check(click(name, "link"), TAKE) for name in ("Dead", "Works")}
    assert await verdicts(runner, pages, checks) == {"Dead": "in doubt", "Works": "passed"}


# -- what is said, and what else the expectation asks ---------------------------------------------------


async def test_a_doubt_does_not_hide_what_plainly_fails(runner: CheckRunner) -> None:
    """The button does nothing: the text may be right, and "Taken" is not there. That is the code's to repair."""
    pages = {"index": HEAD, "tab": shop(DEAD, drawn="", more='<button onclick="draw()">Open</button>'), "other": HEAD + "<ul><li>Milk, on the shopping list</li></ul>"}
    taken = {"kind": "visible", "target": {"text": "Taken"}}
    there = {"kind": "visible", "target": MILK}
    flows = {"since an earlier step": [goto("tab"), OPEN, TAKE], "another page": [goto("tab"), OPEN, TAKE, goto("other")]}
    checks = {f"{name}, {how}": check(*steps, expect=expect) for name, steps in flows.items() for how, expect in {"one fails": [text(), taken], "one holds": [text(), there], "two in doubt": [text(), text({"css": "li"})]}.items()}
    seen = await results(runner, pages, checks)
    assert {name: ended(result) for name, result in seen.items()} == {f"{name}, {how}": ends for name in flows for how, ends in {"one fails": "failed", "one holds": "in doubt", "two in doubt": "in doubt"}.items()}
    assert all((suspected([], result) is None) == name.endswith("one fails") for name, result in seen.items())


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


async def test_a_page_that_is_never_quiet_is_waited_for_once(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each wait takes its whole time there, and a "Copied!" that stays for a second is gone when it is over."""
    waits: list[str] = []

    async def never(self: Any, state: str = "load", **_: Any) -> None:
        waits.append(state)
        await self.evaluate("document.querySelector('[role=status]')?.remove()")
        raise TimeoutError(state)

    monkeypatch.setattr(Page, "wait_for_load_state", never)
    says = "document.body.append(Object.assign(document.createElement('p'), {role: 'status', textContent: 'Done'}))"
    page = HEAD + "".join(f"<label>F{i} <input></label>" for i in range(5)) + f'<button onclick="{says}">Copy</button>'
    fields = [{"action": "fill", "target": {"label": f"F{i}"}, "value": "x"} for i in range(5)]
    for steps in ([], fields):
        waits.clear()
        assert await verdicts(runner, {"index": page}, {"copy": check(*steps, click("Copy"), expect=text({"role": "status"}))}) == {"copy": "passed"}
        assert waits == ["networkidle"]


async def test_a_page_that_is_never_quiet_is_still_looked_at(runner: CheckRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait for quiet takes all the time there is, and a list that is fetched again all the time is away at one look."""
    monkeypatch.setattr(runner_module, "_BUSY_LOOK_SECONDS", 30.0)
    runner.first_text_timeout = 0.1

    async def never(self: Any, state: str = "load", **_: Any) -> None:
        await asyncio.sleep(0.2)
        raise TimeoutError(state)

    within, looks = runner_module._within, 0

    async def look(page: Any, loc: Any, *patience: Any) -> Any:
        nonlocal looks
        looks += loc.name == "Milk"
        if looks == 3:
            await page.evaluate("draw()")
        return await within(page, loc, *patience)

    monkeypatch.setattr(Page, "wait_for_load_state", never)
    monkeypatch.setattr(runner_module, "_within", look)
    assert await verdicts(runner, {"index": shop("draw()", drawn="")}, {"dead": check(TAKE)}) == {"dead": "failed"}
