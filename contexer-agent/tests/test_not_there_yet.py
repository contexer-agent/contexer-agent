"""That something is not shown is judged once the page is drawn, not while it still loads (#325).

A page that has drawn nothing yet holds nothing, so "is hidden" was true at once and counted as proven. Seen live: a check
opened a page again and expected `button "Save"` to be gone, while the page showed only that it loads. The app here is a
page and a server that answers late; the browser and the checks are real.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult, Expectation
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

PAGE = """<!doctype html><title>Items</title><h1>Items</h1><button onclick="act()">Go</button><p id="said"></p><ul id="list"></ul><script>
const draw = (...names) => { list.innerHTML = names.map((n) => `<li>${n}</li>`).join('') };
let act = () => {};
SCRIPT
</script>"""
WRONG = "draw('Wrong item', 'Wrong item', 'Wrong item')"
LOADS = "fetch('/late').then((r) => r.json()).then(() => WRONG)"


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, script: str, answers_after: float) -> None:
        self.page, self.answers_after, self.over = PAGE.replace("SCRIPT", script), answers_after, threading.Event()
        super().__init__(("127.0.0.1", 0), _App)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A page that is left closes its connections: that is no error here."""


class _App(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, *_args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if self.path.startswith("/late"):
            self.server.over.wait(self.server.answers_after)
        wrong = PAGE.replace("SCRIPT", WRONG)
        page = {"/": self.server.page, "/late-page": wrong, "/in-parts": wrong}.get(self.path)
        body = (page or (WRONG if self.path == "/late.js" else json.dumps({}))).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if page else "text/javascript" if self.path == "/late.js" else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.path == "/in-parts":  # the beginning at once, the list when it is ready
            begins = body.index(b"<script>")
            self.wfile.write(body[:begins])
            self.wfile.flush()
            self.server.over.wait(self.server.answers_after)
            body = body[begins:]
        self.wfile.write(body)


@pytest.fixture
def served() -> Iterator[Any]:
    servers: list[_Server] = []

    def serve(script: str, answers_after: float = 0.0) -> str:
        servers.append(_Server(script.replace("LOADS", LOADS).replace("WRONG", WRONG), answers_after))
        return f"http://127.0.0.1:{servers[-1].server_port}/"

    yield serve
    for server in servers:
        server.over.set()
        server.shutdown()
        server.server_close()


ITEM = {"text": "Wrong item"}
GONE = {"kind": "hidden", "target": ITEM}
GO = {"action": "click", "target": {"role": "button", "name": "Go"}}


async def _run(url: str, *expect: dict[str, Any], steps: tuple[dict[str, Any], ...] = (), **settings: Any) -> CheckResult:
    runner = CheckRunner(replay_failed=False)
    for name, value in settings.items():
        assert hasattr(runner, name), name
        setattr(runner, name, value)
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": list(expect)})
    [result] = await runner.run(url, [("c", check)])
    return result


@pytest.mark.parametrize("absent", [GONE, {"kind": "count", "target": ITEM, "max": 0}, {"kind": "count", "target": ITEM, "max": 2}], ids=["hidden", "none", "at most two"])
@pytest.mark.parametrize(
    ("script", "steps"),
    [("WRONG", ()), ("setTimeout(() => WRONG, 1500)", ()), ("LOADS", ()), ("act = () => { LOADS }", (GO,))],
    ids=["at once", "a moment later", "from the server", "from the server, after a click"],
)
async def test_what_the_page_shows_a_moment_later_is_seen(served: Any, script: str, steps: tuple[Any, ...], absent: dict[str, Any]) -> None:
    result = await _run(served(script, 1.5), absent, steps=steps)
    assert not result.passed and not result.failed_step, result.summary()


@pytest.mark.parametrize("script", ["WRONG; setTimeout(() => draw(), 1500)", "WRONG; fetch('/late').then(() => draw())"], ids=["by itself", "when the server answered"])
async def test_what_the_page_takes_away_a_moment_later_is_gone(served: Any, script: str) -> None:
    result = await _run(served(script, 1.5), GONE)
    assert result.passed and result.not_done == "", result.summary()


async def test_a_message_that_goes_away_is_seen_before_the_page_is_waited_for(served: Any) -> None:
    """What must appear is looked for first, whatever the order in the check."""
    script = "act = () => { said.textContent = 'Deleted'; setTimeout(() => { said.textContent = '' }, 900); fetch('/late') }"
    result = await _run(served(script, 1.5), GONE, {"kind": "visible", "target": {"text": "Deleted"}}, steps=(GO,))
    assert result.passed, result.summary()
    assert [o.description for o in result.outcomes] == ['text "Wrong item" is hidden or absent', 'text "Deleted" is visible']


async def test_it_is_read_once_more_at_the_end(served: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing said that the page was not done, and it draws the item while the errors are waited for."""

    async def draws(self: CheckRunner, page: Any) -> None:
        await page.evaluate(WRONG)

    monkeypatch.setattr(CheckRunner, "_wait_for_quiet", draws)
    result = await _run(served(""), GONE, {"kind": "hidden", "target": {"text": "Another"}}, {"kind": "no_errors"})
    assert [o.passed for o in result.outcomes] == [False, True, True], result.summary()


@pytest.mark.parametrize(
    ("late", "expect"),
    [
        ("said.textContent = 'Wrong'", {"kind": "text", "target": {"css": "#said"}, "equals": ""}),
        ("said.textContent = 'Wrong'", {"kind": "text", "target": {"css": "#said"}, "matches": "^(?!.*Wrong)"}),
        ("box.checked = true", {"kind": "unchecked", "target": {"role": "checkbox"}}),
        ("field.value = 'Wrong'", {"kind": "value", "target": {"role": "textbox"}, "equals": ""}),
    ],
    ids=["an empty text", "a text that does not say it", "a box that is not ticked", "an empty field"],
)
async def test_what_a_page_shows_before_its_data_is_no_proof_either(served: Any, late: str, expect: dict[str, Any]) -> None:
    fields = "document.body.insertAdjacentHTML('beforeend', '<label>Done<input type=checkbox id=box></label><label>Name<input id=field></label>');"
    result = await _run(served(f"{fields} fetch('/late').then(() => {{ {late} }})", 1.5), expect)
    assert not result.passed and not result.failed_step, result.summary()


@pytest.mark.parametrize(
    "script",
    ["location.href = '/late-page'", "setTimeout(() => { location.href = '/late-page' }, 200)", "location.href = '/in-parts'", "import('/late.js')"],
    ids=["another page", "another page, a moment later", "a page that comes in parts", "code that is loaded late"],
)
async def test_what_the_click_opens_is_waited_for(served: Any, script: str) -> None:
    """The server takes its time for it: what is shown until then proves nothing about it.

    Another page needs no rule here: until it is there, the browser answers no question about the one before.
    """
    result = await _run(served(f"act = () => {{ {script} }}", 5.0), GONE, steps=(GO,))
    assert not result.passed and not result.failed_step, result.summary()


async def test_a_frame_that_is_loaded_is_not_the_page_opened_again(served: Any) -> None:
    """What the page asked before is still on its way."""
    frame = "const frame = document.createElement('iframe'); frame.src = '/quick'; setTimeout(() => document.body.append(frame), 100)"
    result = await _run(served(f"LOADS; {frame}", 5.0), GONE)
    assert not result.passed and not result.failed_step, result.summary()


async def test_what_a_page_asked_that_was_left_is_not_waited_for(served: Any) -> None:
    result = await _run(served("if (!sessionStorage.been) { sessionStorage.been = 1; fetch('/late') }", 60.0), GONE, steps=({"action": "goto", "value": "/"},))
    assert result.passed and result.not_done == "", result.summary()


@pytest.mark.parametrize(
    ("script", "says"),
    [
        ("fetch('/late')", "GET /late had no answer after "),
        ("setInterval(() => { said.textContent += '.' }, 20)", "it had not stopped changing after "),
        ("act = () => { location.href = '/in-parts' }", "it was still loading after "),
    ],
    ids=["a request with no answer", "a page that never stops changing", "a page that never comes to its end"],
)
async def test_a_page_that_is_never_done_ends_the_wait_and_that_is_said(served: Any, script: str, says: str) -> None:
    result = await _run(served(script, 60.0), GONE, steps=(GO,), drawn_timeout=1.0)
    assert result.passed and f"(judged before the page was done: {says}" in result.summary(), result.summary()


async def test_a_page_that_only_goes_on_changing_is_not_waited_for_to_the_end(served: Any) -> None:
    result = await _run(served("setInterval(() => { said.textContent += '.' }, 20)"), GONE, drawn_timeout=60.0)
    assert result.passed and "it had not stopped changing after " in result.not_done
    assert float(result.not_done.split()[-2]) < 30


async def test_what_the_page_asked_is_masked(served: Any) -> None:
    runner = CheckRunner(replay_failed=False, secrets=["correct-horse-battery"])
    runner.drawn_timeout = 0.5
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [GONE]})
    for before in ("", "a/" * 50):  # the second is cut in the middle of the secret
        [result] = await runner.run(served(f"fetch('/late/{before}correct-horse-battery')", 60.0), [("c", check)])
        assert "GET /late/" in result.not_done and "correct" not in result.not_done, result.not_done


@pytest.mark.parametrize(
    ("expect", "blank"),
    [
        (GONE, True),
        ({"kind": "count", "target": ITEM, "max": 3}, True),
        ({"kind": "count", "target": ITEM, "min": 0, "max": 3}, True),
        ({"kind": "count", "target": ITEM, "min": 1, "max": 3}, False),
        ({"kind": "visible", "target": ITEM}, False),
        ({"kind": "checked", "target": ITEM}, False),
        ({"kind": "unchecked", "target": ITEM}, True),
        ({"kind": "text", "target": ITEM, "contains": "x"}, False),
        ({"kind": "text", "target": ITEM, "matches": "^[^x]*$"}, True),
        ({"kind": "text", "target": ITEM, "matches": "^[^x]*$", "changed": True}, False),
        ({"kind": "url", "matches": "^(?!.*/login)"}, True),
        ({"kind": "body", "matches": "^[^x]*$"}, False),
        ({"kind": "no_errors"}, False),
        ({"kind": "order", "target": ITEM, "by": "text", "direction": "ascending"}, False),
    ],
)
def test_which_expectations_a_blank_page_satisfies(expect: dict[str, Any], blank: bool) -> None:
    assert Expectation.model_validate(expect).holds_on_a_blank_page() is blank


async def test_a_poller_and_a_clock_cost_little(served: Any) -> None:
    script = "setInterval(() => fetch('/quick'), 300); setInterval(() => { document.title = Date.now() }, 100)"
    began = time.monotonic()
    result = await _run(served(script), GONE, drawn_timeout=60.0)
    assert result.passed and result.not_done == "", result.summary()
    assert time.monotonic() - began < 45


async def test_a_check_that_expects_nothing_to_be_gone_is_not_held_up(served: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*_a: Any) -> str:
        raise AssertionError("not needed")

    monkeypatch.setattr(CheckRunner, "_until_drawn", never, raising=True)
    result = await _run(served(""), {"kind": "visible", "target": {"text": "Items"}}, {"kind": "count", "target": {"role": "button"}, "min": 1})
    assert result.passed, result.summary()
