"""A check that opens the page again, or asks the server, does so once the app has saved (#460).

Found through a test that failed once in CI: between the click on "Save" and the ``goto`` after it there was no pause.
With a server that stores after 0.1 s, a wrong app that says "must be more than 0" and stores the 0 all the same passed
the check that is there for it, and a right app failed its first replay. The app here is a page and a server that stores
after a delay; the browser and the checks are real.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast

import pytest
from playwright.async_api import async_playwright

from contexer.observer.network import Unanswered
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import _PENDING_TIMERS_SCRIPT, CheckRunner

pytestmark = pytest.mark.anyio

PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1><p id="b">Loading</p>
<label>Loan amount <input id="a" name="amount" value="8000"></label><button onclick="save()">Save</button><p role="alert" id="m"></p>
<script>
fetch('/loan').then(r => r.json()).then(d => { b.textContent = 'Balance $' + d.amount });
const send = (path = '/loan') => fetch(path, {method: 'POST', body: JSON.stringify({amount: a.value})});
function save() { if (a.value === '0') m.textContent = 'Must be more than 0'; HOW }
MORE
</script>"""
AT_ONCE = "send()"
HOLDS_ONE_OPEN = "fetch('/held'); fetch('/held', {method: 'POST', body: '{}'}); setInterval(() => fetch('/loan'), 200); (function tick() { setTimeout(tick, 400) })();"


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, page: str, stores_after: float) -> None:
        self.page, self.stores_after, self.amount, self.over = page, stores_after, "8000", threading.Event()
        self.opened_at = self.stored_at = 0.0  # the last time the page was asked for, and something was stored
        super().__init__(("127.0.0.1", 0), _App)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A page that is left closes its connections: that is no error here."""


class _App(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, *_args: Any) -> None:
        pass

    def _answer(self, body: str, kind: str = "application/json", status: int = 200, **headers: str) -> None:
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body.encode())), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        if self.path == "/":
            self.server.opened_at = time.monotonic()
        if self.path in ("/held", "/slow"):
            self.server.over.wait(60 if self.path == "/held" else 1.2)
        self._answer(json.dumps({"amount": self.server.amount})) if self.path != "/" else self._answer(self.server.page, "text/html")

    def do_POST(self) -> None:
        sent = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/held":
            self.server.over.wait(60)
        elif self.path != "/first":
            self.server.over.wait(self.server.stores_after)
            self.server.amount = sent.partition("=")[2] or json.loads(sent)["amount"]
            self.server.stored_at = time.monotonic()
        else:
            time.sleep(0.2)
        self._answer("", status=303, Location="/") if self.path == "/form" else self._answer("{}")


@pytest.fixture
def served() -> Iterator[Any]:
    servers: list[_Server] = []

    def serve(how: str = AT_ONCE, stores_after: float = 0.0, more: str = "", page: str = PAGE) -> _Server:
        servers.append(_Server(page.replace("HOW", how).replace("MORE", more), stores_after))
        return servers[-1]

    yield serve
    for server in servers:
        server.over.set()
        server.shutdown()
        server.server_close()


def _check(amount: str, then: dict[str, Any], *expect: dict[str, Any]) -> Check:
    field = {"role": "textbox", "name": "Loan amount"}
    save = {"action": "click", "target": {"role": "button", "name": "Save"}}
    steps = [{"action": "goto", "value": "/"}, {"action": "fill", "target": field, "value": amount}, save, then]
    return Check.model_validate({"steps": steps, "expect": list(expect)})


REOPENED = {"action": "goto", "value": "/"}


def _shows(amount: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": f"Balance ${amount}"}}


async def _run(server: _Server, check: Check, **settings: Any) -> CheckResult:
    """One replay, with no second one: what the first request stored would hide what the replay itself did."""
    runner = CheckRunner(expect_timeout=2.0, action_timeout=10.0, replay_failed=False)
    for name, value in settings.items():
        assert hasattr(runner, name), name
        setattr(runner, name, value)
    [result] = await runner.run(server.url, [("c", check)])
    return result


@pytest.mark.parametrize("stores_after", [0.1, 0.5, 1.5])
async def test_a_wrong_app_that_stores_what_it_refuses_fails_and_a_right_one_passes(served: Any, stores_after: float) -> None:
    wrong, right = await asyncio.gather(
        _run(served(stores_after=stores_after), _check("0", REOPENED, _shows("8000"))),
        _run(served(stores_after=stores_after), _check("9500", REOPENED, _shows("9500"))),
    )
    assert not wrong.passed and not wrong.failed_step, wrong.summary()
    assert right.passed, right.summary()


@pytest.mark.parametrize(
    "how",
    [
        "setTimeout(send, 500)",
        "send('/first').then(() => send())",
        "fetch('/slow').then(() => send())",
        "const f = document.createElement('form'); f.method = 'post'; f.action = '/form'; f.append(a); document.body.append(f); f.submit()",
    ],
    ids=["sent a moment later", "sent after the answer to another", "sent after a question to the server", "sent by the browser, as a form"],
)
async def test_a_save_is_waited_for_however_it_is_sent(served: Any, how: str) -> None:
    server = served(how, stores_after=0.6)
    result = await _run(server, _check("9500", REOPENED, _shows("9500")))
    assert result.passed and server.amount == "9500", result.summary()


async def test_a_save_on_another_server_is_waited_for(served: Any) -> None:
    """The page of one address and the data on another, as with a hosted database: such a request is not the app's own."""
    data = served(stores_after=1.0)
    there = data.url.replace("127.0.0.1", "localhost") + "loan"
    page = served(f"fetch('{there}', {{method: 'POST', mode: 'no-cors', body: JSON.stringify({{amount: a.value}})}})")
    await _run(page, _check("9500", REOPENED, _shows("8000")))
    assert data.amount == "9500" and data.stored_at < page.opened_at


async def test_a_request_the_check_makes_itself_waits_too(served: Any) -> None:
    asks = {"action": "request", "value": "GET /loan"}
    result = await _run(served(stores_after=0.5), _check("9500", asks, {"kind": "body", "contains": "9500"}))
    assert result.passed, result.summary()


@pytest.mark.parametrize(
    ("how", "more"),
    [(AT_ONCE, HOLDS_ONE_OPEN), ("send(); navigator.sendBeacon('/held'); setTimeout(() => fetch('/held'), 600)", "")],
    ids=["since it was loaded", "after the save"],
)
async def test_a_page_that_polls_or_holds_a_request_open_is_not_waited_for(served: Any, how: str, more: str) -> None:
    """Neither says anything of what the check did. The limit is a minute here, and is not reached."""
    began = time.monotonic()
    result = await _run(served(how, more=more), _check("9500", REOPENED, _shows("9500")), save_timeout=60.0)
    assert result.passed and result.left_unanswered == [], result.summary()
    assert time.monotonic() - began < 45


async def test_only_a_short_timer_made_until_then_is_waited_for(served: Any) -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        await page.add_init_script(_PENDING_TIMERS_SCRIPT)
        await page.goto(served().url)
        count = "([...given]) => window.__contexerPendingTimers(...given)"
        made = await page.evaluate("() => { setTimeout(() => {}, 1900); setTimeout(() => {}, 1000); return window.__contexerPendingTimers.made() }")
        await page.evaluate("() => { setTimeout(() => {}, 900) }")
        counted = await page.evaluate(f"() => [[], [{made}], [{made}, 1000], [{made - 2}, 1000]].map({count})")
        await browser.close()
    assert counted == [3, 2, 1, 0]


async def test_a_save_with_no_answer_ends_the_wait_and_is_said(served: Any) -> None:
    server = served(stores_after=60.0)
    result = await _run(server, _check("0", REOPENED, _shows("8000")), save_timeout=0.5)
    assert result.passed  # the page does show it: what is not known is what the app does with the request
    assert re.search(r"\(POST /loan had no answer after \d+\.\d s when the check went on: ", result.summary()), result.summary()
    assert len(result.left_unanswered) == 1


async def test_the_page_has_to_be_done_twice_in_a_row() -> None:
    """Between the answer to one request and the next one there is a moment in which nothing is on its way.

    The first look comes after the short pause: a page may start to save only some frames after the click.
    """
    began, looked_at = time.monotonic(), list[float]()
    looks = [["POST /first"], [], ["POST /loan"], [], [], ["never asked for"]]

    class Page:
        async def evaluate(self, _script: str, _given: Any) -> int:
            return 0

        def is_closed(self) -> bool:
            return False

    class Sent:
        def writes(self, _since: float, _mask: Any = str) -> list[str]:
            looked_at.append(time.monotonic() - began)
            return looks.pop(0) if len(looks) > 1 else []

        def reads(self, _since: float, _until: float) -> bool:
            return False

    runner = CheckRunner(settle_ms=300)
    assert await runner._let_it_save(cast(Any, Page()), cast(Any, Sent()), [0.0]) == []
    assert looks == [["never asked for"]] and looked_at[0] >= 0.28


async def test_a_request_sent_just_now_is_not_said_to_have_waited_long() -> None:
    now = [0.0]
    heard: dict[str, Any] = {}
    page = SimpleNamespace(on=lambda event, hears: heard.__setitem__(event, hears))
    sent = Unanswered(cast(Any, page), clock=lambda: now[0])

    class Request:
        post_data_buffer = None

        def __init__(self, method: str, path: str, kind: str = "fetch") -> None:
            self.method, self.url, self.resource_type = method, f"http://127.0.0.1:1{path}?token=abc", kind

    first, second = Request("POST", "/first"), Request("PUT", "/second")
    heard["request"](first)
    now[0] = 9.9
    for asked in (second, Request("GET", "/list"), Request("POST", "/beacon", "ping"), Request("GET", "/events", "eventsource")):
        heard["request"](asked)
    now[0] = 10.0
    assert sent.writes(0.0) == ["POST /first had no answer after 10.0 s", "PUT /second had no answer after 0.1 s"]
    assert sent.writes(9.0) == ["PUT /second had no answer after 0.1 s"]
    assert sent.reads(9.0, 10.0) and not sent.reads(0.0, 9.0) and not sent.reads(9.95, 10.0)
    heard["requestfailed"](first)
    heard["response"](SimpleNamespace(request=second, headers={}, status=200))
    assert sent.writes(0.0) == []


async def test_nothing_is_said_or_waited_for_when_all_was_answered(served: Any) -> None:
    result = await _run(served(), _check("9500", REOPENED, _shows("9500")))
    assert result.passed and result.left_unanswered == [] and "no answer" not in result.summary()
