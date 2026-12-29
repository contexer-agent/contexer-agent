"""A click that was made is done, however long the server takes for the page it opens (#482).

The driver waits for that page within the click's own 3 s, so a check on a right app failed when the next page needed 4 s,
and a repair looked for a link that was there. A `goto` has 15 s for the same page. The server and the browser are real;
the limits are shorter here.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast

import pytest

from contexer.observer.network import Unanswered
from contexer.verification.checks import EXPECT_TIMEOUT, Check, CheckResult
from contexer.verification.runner import CheckRunner, _was_made

pytestmark = pytest.mark.anyio

HOME = """<!doctype html><title>Home</title><h1>Home</h1><a href="/next">Reports page</a>
<form action="/next"><label>Search <input name="q"></label><button>Send</button></form>
<label><input type="checkbox" onchange="location.href = '/next'">All</label>
<button onclick="setTimeout(() => { location.href = '/next' }, 300)">Later</button>
<button onclick="setTimeout(() => { location.href = '/drawn' }, 300)">Drawn</button>
<button onclick="setTimeout(() => { location.href = '/parts' }, 300)">Parts later</button>
<button onclick="document.title = 'Clicked'">Nothing</button> <a href="/file">Export</a> <a href="/again">Again</a> <a href="/endless">Feed</a> <a href="/parts">Parts</a>
<a href="/next/SECRET">Private</a>
<button onclick="const frame = document.createElement('iframe'); frame.src = '/next'; document.body.append(frame)">Frame</button>
<div style="position: relative; width: 200px; height: 40px"><button onclick="location.href = '/next'">Covered</button>
<div style="position: absolute; inset: 0; background: #eee"></div></div>"""
DRAWN = "<h1>Reports</h1><script>setTimeout(() => { document.body.innerHTML += '<label>Month <input></label>' }, 2000)</script>"
SECRET = "correct-horse-battery"
NEXT = """<!doctype html><title>Reports</title><h1>Reports</h1><label><input type="checkbox" checked>All</label>
<label>Month <input onkeydown="if (event.key == 'Enter') document.querySelector('h1').textContent = 'Saved'"></label>
<label><input type="checkbox">Paid</label>"""
ROWS = """<!doctype html><title>List</title><h1>Opened TIMES times</h1><ul><li>Bike <a href="/next/list">Open</a>
<label><input type="checkbox" TICKED onchange="location.href = '/next/list'">Done</label>
<label><input type="checkbox" onchange="location.href = '/next/list'">Lost</label>
<label><input type="checkbox" TICKED style="position: absolute; width: 1px; height: 1px; opacity: 0" onchange="location.href = '/next/list'">Drawn</label></li></ul>"""

# A list whose buttons do not say their row (#435), and a page that opens a moment after a press.
LOANS = """<!doctype html><title>Loans</title><h1>Loans</h1><button onclick="setTimeout(() => { location.href = '/next/WHERE' }, 300)">Later</button>
<ul><li><b>Car loan</b> <a href="/next/list">Open</a> <button onclick="document.title = 'Wrong page'">Edit</button></li>
<li><b>Home loan</b> <a href="/next">Open</a> <button>Edit</button></li></ul>"""
SAVES = "onclick=\"document.querySelector('h1').textContent = 'Saved'\""
EDITS = {"named": f"<title>Loans</title><h1>Reports</h1><button {SAVES}>Edit Car loan</button>",
         "in_rows": f"<title>Loans</title><h1>Reports</h1><ul><li><b>Car loan</b> <button {SAVES}>Edit</button></li><li><b>Home loan</b> <button>Edit</button></li></ul>"}
EDITS["named_late"] = EDITS["in_rows"].replace("'Saved'", "'Too early'") + "<script>setTimeout(() => { document.body.append(document.createElement('button')); " \
    "const late = document.body.lastChild; late.textContent = 'Edit Car loan'; late.onclick = () => { document.querySelector('h1').textContent = 'Saved' } }, 1000)</script>"


@pytest.fixture
def slow() -> Iterator[Callable[..., str]]:
    """A server that answers "/next" after the seconds given, or whose first page leads to the one of another server."""
    over, servers = threading.Event(), list[ThreadingHTTPServer]()

    def serve(seconds: float, leads_to: str = "") -> str:
        opened: list[str] = []

        class App(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:
                asked = self.path.startswith(("/next", "/endless", "/drawn", "/parts"))
                opened.extend([self.path] if self.path == "/next/list" else [])
                over.wait(seconds if self.path.startswith("/next") else {"/again": 1.0, "/drawn": seconds or 0.5}.get(self.path, 0.0))
                home = HOME.replace("'/next'", f"'{leads_to}/next'").replace("SECRET", "a/" * 48 + SECRET)
                body = (DRAWN if self.path == "/drawn" else NEXT if asked else "<script>location.href = '/again'</script>" if self.path == "/again" else home).encode()
                if self.path.endswith(("/list", "/times")):
                    body = ROWS.replace("TIMES", str(len(opened))).replace("TICKED", "checked" if opened else "").encode()
                where = self.path.rpartition("/")[2]
                if self.path.startswith("/loans/"):
                    body = LOANS.replace("WHERE", where).encode()
                elif where in EDITS:
                    body = EDITS[where].encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body) + (self.path == "/endless")))
                    if self.path == "/file":
                        self.send_header("Content-Disposition", "attachment; filename=loans.html")
                    self.end_headers()
                    first = 40 if self.path == "/parts" else len(body)  # not the heading yet
                    self.wfile.write(body[:first])
                    self.wfile.flush()
                    over.wait(4.0 if self.path == "/parts" else 0.0)
                    self.wfile.write(body[first:])
                    self.wfile.flush()
                    over.wait(600.0 if self.path == "/endless" else 0.0)  # one byte is still missing
                except OSError:
                    pass  # the browser is gone

        servers.append(ThreadingHTTPServer(("127.0.0.1", 0), App))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}"

    yield serve
    over.set()
    for server in servers:
        server.shutdown()
        server.server_close()


LINK, SEND, LATER, COVERED, NOTHING, FRAME, EXPORT, AGAIN, PRIVATE, FEED, DRAWS, PARTS, PARTS_LATER = (
    {"action": "click", "target": {"role": role, "name": name}}
    for role, name in (("link", "Reports page"), ("button", "Send"), ("button", "Later"), ("button", "Covered"), ("button", "Nothing"),
                       ("button", "Frame"), ("link", "Export"), ("link", "Again"), ("link", "Private"), ("link", "Feed"), ("button", "Drawn"), ("link", "Parts"), ("button", "Parts later"))
)
ENTER = {"action": "press", "target": {"label": "Search"}, "value": "Enter"}
TICK = {"action": "check", "target": {"role": "checkbox", "name": "All"}}
ENTER_MONTH = {"action": "press", "target": {"label": "Month"}, "value": "Enter"}
BIKE = {"role": "listitem"}
THE_LIST = {"action": "goto", "value": "/list"}
A_MOMENT = {"action": "wait", "value": "600"}
MONTH = {"action": "fill", "target": {"label": "Month"}, "value": "May"}
HERE = {"kind": "visible", "target": {"role": "heading", "name": "Home"}}
REPORTS = {"kind": "visible", "target": {"role": "heading", "name": "Reports"}}


async def _run(url: str, *steps: dict[str, Any], expect: dict[str, Any] = REPORTS, opens_within: float = 15.0, shows_within: float = EXPECT_TIMEOUT) -> CheckResult:
    runner = CheckRunner(replay_failed=False, action_timeout=2.5, expect_timeout=shows_within, navigation_timeout=opens_within, secrets=[SECRET])
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": [expect]})
    [result] = await runner.run(url, [("c", check)])
    return result


@pytest.mark.parametrize("steps", [(LINK,), (SEND,), (ENTER,), (TICK,), (LATER, A_MOMENT), (LATER,)], ids=["a link", "a form", "Enter", "a box", "a moment later", "while the next step looks"])
@pytest.mark.parametrize("then", [(), (MONTH,)], ids=["looked at", "used"])
async def test_the_page_a_step_opens_has_the_time_of_a_goto(slow: Callable[..., str], steps: tuple[Any, ...], then: tuple[Any, ...]) -> None:
    filled = {"kind": "value", "target": {"label": "Month"}, "equals": "May"}  # the step was made, on the page that came
    result = await _run(slow(4.0), *steps, *then, expect=filled if then else REPORTS)
    assert result.passed, result.summary()


def _in_the_list(action: str, name: str, *, in_a_row: bool = False) -> dict[str, Any]:
    target = {"role": "link" if action == "click" else "checkbox", "name": name}
    return {"action": action, "target": {**target, "within": BIKE} if in_a_row else target}


def _opened(url: str) -> str:
    """How often the app was asked for the page: "Opened 1 times"."""
    with urllib.request.urlopen(f"{url}/times", timeout=20) as answer:
        return re.findall("<h1>(.+?)</h1>", answer.read().decode())[0]


@pytest.mark.parametrize("step", [_in_the_list("click", "Open"), _in_the_list("click", "Open", in_a_row=True), _in_the_list("check", "Done"), _in_the_list("check", "Done", in_a_row=True),
                                  _in_the_list("check", "Drawn"), {**_in_the_list("check", "Drawn"), "action": "click"}],
                         ids=["a link", "a link in a row", "a box", "a box in a row", "a box its label draws", "a click on such a box"])
async def test_a_click_is_made_once_though_the_next_page_has_the_same_link(slow: Callable[..., str], step: dict[str, Any]) -> None:
    url = slow(4.0)
    result = await _run(url, THE_LIST, step, expect={"kind": "visible", "target": {"role": "heading", "name": "Opened 1 times"}})
    assert result.passed and _opened(url) == "Opened 1 times", result.summary()


GONE = {"kind": "hidden", "target": {"role": "heading", "name": "Opened 0 times"}}


@pytest.mark.parametrize("step", [_in_the_list("click", "Open"), _in_the_list("check", "Done")], ids=["a link", "a box"])
async def test_a_click_is_made_once_when_the_check_is_about_something_that_goes(slow: Callable[..., str], step: dict[str, Any]) -> None:
    """For such a check the step looks at the page first, and what is left of its time is said as the whole of it (#435)."""
    url = slow(4.0)
    result = await _run(url, THE_LIST, step, expect=GONE)
    assert result.passed and _opened(url) == "Opened 1 times", result.summary()


async def test_a_box_of_the_page_on_its_way_is_ticked_when_the_check_is_about_something_that_goes(slow: Callable[..., str]) -> None:
    result = await _run(slow(4.0), LATER, {"action": "check", "target": {"role": "checkbox", "name": "Paid"}}, expect={**HERE, "kind": "hidden"})
    assert result.passed, result.summary()


async def test_the_button_of_a_row_is_pressed_once_when_it_opens_a_slow_page(slow: Callable[..., str]) -> None:
    """Nothing is called "Open Car loan": the "Open" in that row is meant (#435)."""
    url, press = slow(4.0), {"action": "click", "target": {"role": "link", "name": "Open Car loan"}}
    result = await _run(url, {"action": "goto", "value": "/loans/named"}, press, expect={"kind": "visible", "target": {"role": "heading", "name": "Opened 1 times"}})
    assert result.passed and _opened(url) == "Opened 1 times", result.summary()
    assert 'the link "Open" in the row "Car loan" was used' in str(result.model_dump()), result


@pytest.mark.parametrize(("where", "seconds"), [("named", 4.0), ("in_rows", 4.0), ("named_late", 4.0)])
async def test_a_button_of_the_page_on_its_way_has_the_time_of_a_step_to_come(slow: Callable[..., str], where: str, seconds: float) -> None:
    """Only then is the "Edit" in the row taken for the "Edit Car loan" that is meant."""
    press = {"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}
    result = await _run(slow(seconds), {"action": "goto", "value": f"/loans/{where}"}, LATER, press, expect={"kind": "visible", "target": {"role": "heading", "name": "Saved"}})
    assert result.passed, result.summary()
    assert ("nothing is called" in str(result.model_dump())) is (where == "in_rows"), result


AN_ITEM = {"kind": "visible", "target": {"role": "listitem"}}


@pytest.mark.parametrize(
    ("seconds", "in_a_row", "expect"),
    [(4.0, False, AN_ITEM), (0.0, False, AN_ITEM), (4.0, True, AN_ITEM), (0.0, True, AN_ITEM), (4.0, False, GONE)],
    ids=["a slow page", "a fast page", "a slow page, in a row", "a fast page, in a row", "a slow page, and the check is about something that goes"],
)
async def test_a_box_that_the_next_page_shows_without_its_tick_gets_no_second_click(slow: Callable[..., str], seconds: float, in_a_row: bool, expect: dict[str, Any]) -> None:
    url = slow(seconds)
    result = await _run(url, THE_LIST, _in_the_list("check", "Lost", in_a_row=in_a_row), expect=expect)
    assert not result.passed and "step 3" in result.summary() and "clicked it, but it stayed unchecked" in result.summary(), result.summary()
    assert _opened(url) == "Opened 1 times"


async def test_a_key_for_a_field_of_the_page_on_its_way_is_pressed_there(slow: Callable[..., str]) -> None:
    result = await _run(slow(4.0), LATER, ENTER_MONTH, expect={"kind": "visible", "target": {"role": "heading", "name": "Saved"}})
    assert result.passed, result.summary()


async def test_a_step_whose_page_leaves_while_it_looks_is_tried_on_the_next(slow: Callable[..., str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The driver was told to act for the step before, and not yet for this one."""
    perform, left = CheckRunner._perform, list[str]()

    async def leaves(self: CheckRunner, page: Any, step: Any, base_url: str) -> None:
        if step.action == "press" and not left:
            await asyncio.sleep(0.6)  # the page that the step before opens is on its way by now
            left.append(page.url)
            raise RuntimeError("Locator.count: Execution context was destroyed, most likely because of a navigation")
        await perform(self, page, step, base_url)

    monkeypatch.setattr(CheckRunner, "_perform", leaves)
    result = await _run(slow(1.5), LATER, ENTER_MONTH, expect={"kind": "visible", "target": {"role": "heading", "name": "Saved"}})
    assert left and result.passed, result.summary()


WAITED = "Locator.{}: Timeout 1500ms exceeded.\nCall log:\n  - waiting for get_by_role(\"button\", name=\"Add\")\n"
CLICKED = WAITED.format("click") + "    - performing click action\n    - click action done\n    - waiting for scheduled navigations to finish\n"
SAYS_SO = WAITED.format("click") + "    - locator resolved to <button title=\"click action done\">click action done</button>\n  - attempting click action\n"


@pytest.mark.parametrize(("action", "said", "begun", "made"), [
    ("click", CLICKED, True, True),
    ("click", CLICKED.split("    - click action done")[0], True, None),
    ("click", WAITED.format("click"), True, False),
    ("click", SAYS_SO, True, False),
    ("click", "Locator.click: Execution context was destroyed", True, None),
    ("click", "Locator.count: Execution context was destroyed", False, False),
    ("press", WAITED.format("press") + "  - elementHandle.press(\"Enter\")\n", True, True),
    ("press", WAITED.format("press"), True, False),
    ("check", "Locator.check: Clicking the checkbox did not change its state\n" + CLICKED, True, None),
    ("fill", WAITED.format("fill"), True, False),
    ("upload", "Locator.set_input_files: Timeout 1500ms exceeded.", True, None),
], ids=["clicked", "clicking", "looked for", "the page says so", "the page went", "before the click", "pressed", "no field to press in", "no tick", "no field", "a file"])
def test_what_the_driver_says_of_a_step(action: str, said: str, begun: bool, made: bool | None) -> None:
    """Whether it was made. What the page says is in the driver's log too, and decides nothing; None: it cannot be told."""
    assert _was_made(action, Exception(said), begun) is made


@pytest.mark.parametrize("then", [(), (MONTH,)], ids=["looked at", "used"])
async def test_a_page_that_does_not_come_is_named(slow: Callable[..., str], then: tuple[Any, ...]) -> None:
    began = time.monotonic()
    result = await _run(slow(600.0), LINK, *then, opens_within=3.0)
    assert result.summary().startswith("""Could not perform step 2 'click link "Reports page"' (the page it opens did not come within 3 s: GET /next had no answer)"""), result.summary()
    assert not result.missing_target and not result.near and not result.blocked and "closest" not in result.summary()
    assert time.monotonic() - began < 40


async def test_a_box_whose_page_does_not_come_ends_too(slow: Callable[..., str]) -> None:
    """Nobody answers what the box says while that page is on its way, and the driver sets no limit to the question."""
    result = await asyncio.wait_for(_run(slow(600.0), TICK, opens_within=3.0), timeout=60)
    assert "(the page it opens did not come within 3 s: GET /next had no answer)" in result.summary(), result.summary()


@pytest.mark.parametrize("step", [EXPORT, FRAME], ids=["a file", "a frame"])
async def test_what_opens_no_page_is_not_waited_for(slow: Callable[..., str], step: dict[str, Any]) -> None:
    result = await _run(slow(600.0), step, A_MOMENT, expect=HERE)
    assert result.passed, result.summary()


@pytest.mark.parametrize("then", [(), (MONTH,)], ids=["looked at", "used"])
async def test_a_page_that_opens_itself_again_and_again_ends(slow: Callable[..., str], then: tuple[Any, ...]) -> None:
    began = time.monotonic()
    result = await _run(slow(0.0), AGAIN, *then, opens_within=5.0)
    assert not result.passed and time.monotonic() - began < 60, result.summary()


async def test_a_page_that_came_while_a_step_looked_has_the_time_of_a_step(slow: Callable[..., str]) -> None:
    """It came with less time left for the step than it needs to draw its field."""
    result = await _run(slow(0.0), DRAWS, MONTH, expect={"kind": "value", "target": {"label": "Month"}, "equals": "May"})
    assert result.passed, result.summary()


@pytest.mark.parametrize("step", [PARTS, PARTS_LATER, {"action": "goto", "value": "/parts"}], ids=["a click", "a moment after the click", "a goto"])
@pytest.mark.parametrize("then", [(), (MONTH,)], ids=["looked at", "used"])
async def test_a_page_that_comes_in_parts_is_waited_for(slow: Callable[..., str], step: dict[str, Any], then: tuple[Any, ...]) -> None:
    """Its first bytes are there at once, and what the check is about 4 s later: longer than a step or an expectation waits."""
    result = await _run(slow(0.0), step, *then)
    assert result.passed, result.summary()


@pytest.mark.parametrize("shows", [True, False], ids=["with the heading", "without it"])
async def test_a_look_that_began_on_the_page_before_says_nothing_of_the_one_that_came(slow: Callable[..., str], monkeypatch: pytest.MonkeyPatch, shows: bool) -> None:
    """On a busy computer one look took 10 s: it began before the page came, and ended when the time to look again was over."""
    probe, looks = CheckRunner._probe, list[bool]()

    async def busy(self: CheckRunner, page: Any, *args: Any) -> tuple[bool, str]:
        seen = await probe(self, page, *args)
        if not looks:
            await page.evaluate("setTimeout(() => { location.href = '/next' }, 0)")
            while not page.url.endswith("/next"):
                await page.wait_for_timeout(50)
            await asyncio.sleep(self.expect_timeout + 0.5)  # it is here for longer than an expectation waits
        looks.append(seen[0])
        return seen

    monkeypatch.setattr(CheckRunner, "_probe", busy)
    wanted = REPORTS if shows else {"kind": "visible", "target": {"role": "heading", "name": "Invoices"}}
    result = await _run(slow(1.0), expect=wanted)
    assert result.passed is shows and looks == [False, shows], result.summary()  # one more look, and no third


def test_from_when_a_look_is_about_the_page_that_is_open() -> None:
    now, told = [0.0], dict[str, Callable[[Any], None]]()
    page = SimpleNamespace(on=told.__setitem__, main_frame="main")
    sent = Unanswered(page, lambda: now[0])  # type: ignore[arg-type]

    def at(moment: float, event: str, what: Any) -> None:
        now[0] = moment
        told[event](what)

    at(1.0, "framenavigated", "main")  # an address that a script writes: nothing more comes
    assert sent.came_since(1.0) and not sent.came_since(1.1)
    at(2.0, "request", SimpleNamespace(resource_type="document", frame="main", method="GET", url="http://app/next"))
    assert sent.came_since(9.0)  # on its way
    at(3.0, "framenavigated", "main")
    assert sent.came_since(9.0)  # its first bytes
    at(4.0, "domcontentloaded", page)
    assert sent.came_since(4.0) and not sent.came_since(4.1)
    at(5.0, "domcontentloaded", page)
    assert not sent.came_since(4.1)  # the end of a page that was here before


class _Request(SimpleNamespace):
    __hash__ = object.__hash__  # as the driver's own: each is another one


ASKED = _Request(resource_type="document", frame="main", method="GET", url="http://app/next")


def _on_its_way() -> tuple[Unanswered, Callable[[float, str, Any], None], list[float]]:
    """A page whose link was clicked at 1.0; its answer is told by the events that follow."""
    now, told = [0.0], dict[str, Callable[[Any], None]]()
    sent = Unanswered(SimpleNamespace(on=told.__setitem__, main_frame="main"), lambda: now[0])  # type: ignore[arg-type]

    def at(moment: float, event: str, what: Any) -> None:
        now[0] = moment
        told[event](what)

    at(1.0, "request", ASKED)
    return sent, at, now


def test_a_page_whose_answer_has_ended_is_on_its_way_until_it_is_open() -> None:
    """On a busy computer the browser opens it a while after its last byte. A look in between was the verdict on the page before."""
    sent, at, now = _on_its_way()
    other = _Request(resource_type="fetch", frame="main", method="GET", url="http://app/list")
    for event, what in (("response", SimpleNamespace(request=other, status=204)), ("requestfailed", other), ("requestfinished", other)):
        at(1.1, event, what)  # of the page that is left
    now[0] = 6.5
    assert sent.coming() == ("GET /next", 1.0)
    at(6.6, "response", SimpleNamespace(request=ASKED, status=200))
    at(6.7, "requestfinished", ASKED)
    now[0] = 7.0
    assert sent.came_since(7.0) and sent.coming() == ("GET /next", 1.0)
    at(7.5, "framenavigated", "main")
    assert sent.coming() is None and sent.in_parts  # it is open, and not built yet
    at(8.0, "domcontentloaded", None)
    assert sent.came_since(8.0) and not sent.came_since(8.1)


@pytest.mark.parametrize("told", [
    [("response", SimpleNamespace(request=ASKED, status=204)), ("requestfinished", ASKED)],
    [("response", SimpleNamespace(request=ASKED, status=205))],
    [("response", SimpleNamespace(request=ASKED, status=200)), ("requestfinished", ASKED), ("download", None)],
    [("download", None)],
    [("requestfailed", ASKED)],
], ids=["no content", "reset content", "a file after its answer", "a file", "it failed"])
def test_an_answer_that_opens_no_page_is_not_waited_for(told: list[tuple[str, Any]]) -> None:
    sent, at, _now = _on_its_way()
    for event, what in told:
        at(2.0, event, what)
    assert sent.coming() is None and not sent.came_since(1.5)


def test_an_answer_that_opens_nothing_for_another_reason_is_waited_for_a_few_seconds() -> None:
    sent, at, now = _on_its_way()
    at(2.0, "requestfinished", ASKED)
    now[0] = 6.9
    assert sent.coming()
    now[0] = 7.1
    assert sent.coming() is None and not sent.came_since(2.0) and not sent.in_parts
    at(8.0, "request", ASKED)  # asked for again
    now[0] = 14.0
    assert sent.coming() == ("GET /next", 8.0)
    at(15.0, "requestfinished", ASKED)
    at(60.0, "framenavigated", "main")  # an address that a script writes, much later: no page to be built
    assert not sent.in_parts and sent.coming() is None


async def test_what_the_page_that_comes_draws_later_has_the_time_of_an_expectation(slow: Callable[..., str]) -> None:
    """The page comes 4.3 s after the click and draws its field 2 s later: too late for 5 s from the click, with 3 s to spare from the page."""
    result = await _run(slow(4.0), DRAWS, expect={"kind": "visible", "target": {"label": "Month"}}, shows_within=5.0)
    assert result.passed, result.summary()


class _Again:
    """A page that opens another whenever it is looked at: the next has just been asked for, or has just begun to come."""

    def __init__(self, asked: bool) -> None:
        self.asked, self.in_parts = asked, not asked

    def coming(self, _mask: Any) -> tuple[str, float] | None:
        return ("GET /again", time.monotonic()) if self.asked else None

    @property
    def came_at(self) -> float:
        return time.monotonic()


@pytest.mark.parametrize("asked", [True, False], ids=["asked for", "in parts"])
async def test_a_page_that_always_opens_another_is_not_followed_for_ever(asked: bool) -> None:
    runner, page, sent = CheckRunner(navigation_timeout=0.5), SimpleNamespace(is_closed=lambda: False), _Again(asked)
    waits = asyncio.ensure_future(runner._page_is_here(cast(Any, page), cast(Any, sent)))
    done, _ = await asyncio.wait({waits}, timeout=20)
    waits.cancel()
    assert done and waits.result() == ""


async def test_a_page_that_is_here_and_never_comes_to_its_end_is_used(slow: Callable[..., str]) -> None:
    result = await _run(slow(0.0), FEED, MONTH, opens_within=4.0)
    assert result.passed, result.summary()


async def test_the_address_is_masked_before_it_is_cut(slow: Callable[..., str]) -> None:
    result = await _run(slow(600.0), PRIVATE, opens_within=1.0)
    assert "GET /next/a/" in result.summary() and "correct" not in result.summary(), result.summary()


async def test_nothing_is_typed_on_another_site_that_comes_late(slow: Callable[..., str]) -> None:
    """The step looked for its field while that page was on its way, and is tried again when it is there."""
    result = await _run(slow(0.0, slow(4.0)), LATER, MONTH)
    assert not result.passed and "(the page left the app for " in result.summary(), result.summary()


async def test_a_goto_after_the_click_goes_on(slow: Callable[..., str]) -> None:
    """The check opens another page itself: the one the click asked for has its time, and is then left."""
    result = await _run(slow(600.0), LINK, {"action": "goto", "value": "/"}, expect=HERE, opens_within=3.0)
    assert result.passed, result.summary()


async def test_a_covered_button_still_fails_as_a_click(slow: Callable[..., str]) -> None:
    result = await _run(slow(0.0), COVERED)
    assert not result.passed and "takes effect" in result.summary() and "did not come" not in result.summary(), result.summary()


async def test_a_click_that_opens_nothing_fails_what_is_expected_of_it(slow: Callable[..., str]) -> None:
    result = await _run(slow(0.0), NOTHING)
    assert not result.passed and not result.failed_step and result.summary().startswith("expected heading"), result.summary()
