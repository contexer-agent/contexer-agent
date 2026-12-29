"""A step sets a field when the page has dealt with the answers it waits for (#584).

A page empties its field once an item is saved, and fills a form once its values are there. Contexer typed the next value
before that, and the page took it away: a right app failed every check that adds two items, at any usual speed of its server,
and was given to the coding agent to repair. No person types that fast.

The pages here have a button that is off while they save, as most have: the press that follows waits for it, so what was typed
too early is lost on every machine and not only on one of the right speed.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer, ThreadingMixIn
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.verification.runner as runner_module
from contexer.observer.network import Unanswered
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

HEAD = """<!doctype html><title>Notes</title><link rel="icon" href="data:,"><h1>Notes</h1>
<label>Name <input id="name"></label> <button id="save">Save</button> <button id="edit">Edit</button>
<label>Kind <select id="kind"><option>small</option><option>large</option></select></label>
<label><input type="checkbox" id="done"> Done</label><ul id="list" aria-label="Notes"></ul><script>
const $ = (q) => document.querySelector(q);
const send = (path, body) => fetch(path, body === undefined ? {} : {method: "POST", body: JSON.stringify(body)}).then((r) => r.json());
const show = (rows) => $("#list").replaceChildren(...rows.map((name) => { const li = document.createElement("li"); li.textContent = name; return li; }));
const off = async (work) => { $("#save").disabled = true; try { await work(); } finally { $("#save").disabled = false; } };
"""
ADDS = '$("#save").onclick = () => off(async () => { show(await send("/api/add", $("#name").value)); $("#name").value = ""; });'
PAGES = {
    "empties the field when it is saved": ADDS,
    "empties it when the list is read again": """$("#save").onclick = () => off(async () => {
        await send("/api/add", $("#name").value); show(await send("/api/list")); $("#name").value = ""; });""",
    "fills the form when it is opened": """$("#edit").onclick = () => off(async () => { const old = await send("/api/item");
        $("#name").value = old.name; $("#kind").value = "small"; $("#done").checked = false; });
        $("#save").onclick = async () => show(await send("/api/set", `${$("#name").value} ${$("#kind").value} ${$("#done").checked}`));""",
    "fills the form when the page is there": """off(async () => { $("#name").value = (await send("/api/item")).name; });
        $("#save").onclick = async () => show(await send("/api/set", $("#name").value));""",
    "saves once for two presses": """let busy = false; $("#save").onclick = async () => { if (busy) return; busy = true;
        show(await send("/api/add", $("#name").value)); busy = false; };""",
    "asks for something that never comes": 'fetch("/api/never"); ' + ADDS,
    "sends something that is never answered": 'fetch("/api/never", {method: "POST", body: "1"}); ' + ADDS,
    "tells somebody of each press": """$("#save").addEventListener("click", () => fetch("/api/never", {method: "POST", body: "1"}));
        """ + ADDS,
}


class _App(BaseHTTPRequestHandler):
    server: Any

    def _says(self, body: bytes, kind: str = "application/json") -> None:
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self.path.startswith("/api/"):
            return self._says((HEAD + PAGES[self.server.page] + "</script>").encode(), "text/html; charset=utf-8")
        self._answers(None)

    def do_POST(self) -> None:
        self._answers(self.rfile.read(int(self.headers["content-length"])))

    def _answers(self, body: bytes | None) -> None:
        if self.path == "/api/never":
            self.server.over.wait(120)
            return
        time.sleep(self.server.takes)
        rows = self.server.rows
        if self.path == "/api/add":
            rows.append(json.loads(body or b""))
        elif self.path == "/api/set":
            rows[:] = [json.loads(body or b"")]
        self._says(json.dumps({"name": "old"} if self.path == "/api/item" else rows).encode())

    def log_message(self, *_args: object) -> None:
        return None


class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    server_bind = TCPServer.server_bind  # without looking the machine's own name up

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _App)
        self.page, self.takes = "", 0.3
        self.rows: list[str] = []
        self.over = threading.Event()


@pytest.fixture
def notes() -> Iterator[_Server]:
    server = _Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.over.set()
    server.shutdown()
    server.server_close()


def _fill(value: str) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": "Name"}, "value": value}


def _press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def _shown(name: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"role": "listitem", "name": name}}


ADDS_TWO = {"steps": [_fill("q1 one"), _press("Save"), _fill("q1 two"), _press("Save")], "expect": [_shown("q1 one"), _shown("q1 two")]}


async def _play(server: _Server, page: str, check: dict[str, Any], *, runner: CheckRunner | None = None) -> Any:
    server.page = page
    server.rows.clear()
    runner = runner or CheckRunner(replay_failed=False)
    [result] = await runner.run(f"http://127.0.0.1:{server.server_address[1]}", [("it", Check.model_validate(check))])
    return result


@pytest.mark.parametrize("page", ["empties the field when it is saved", "empties it when the list is read again"])
async def test_a_second_item_is_typed_when_the_first_is_saved(notes: _Server, page: str) -> None:
    result = await _play(notes, page, ADDS_TWO)
    assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows


async def test_a_form_is_changed_when_its_values_are_there(notes: _Server) -> None:
    sets = [
        {"action": "select", "target": {"label": "Kind"}, "value": "large"},
        {"action": "check", "target": {"label": "Done"}},
        _fill("q1 new"),
    ]
    for first in sets:  # whichever field is set first, it is not set before the values came
        steps = [_press("Edit"), first, *(step for step in sets if step is not first), _press("Save")]
        result = await _play(notes, "fills the form when it is opened", {"steps": steps, "expect": [_shown("q1 new large true")]})
        assert result.passed and notes.rows == ["q1 new large true"], (first["action"], notes.rows)


async def test_a_field_the_page_fills_by_itself_is_typed_into_after_that(notes: _Server) -> None:
    result = await _play(notes, "fills the form when the page is there", {"steps": [_fill("q1 new"), _press("Save")], "expect": [_shown("q1 new")]})
    assert result.passed and notes.rows == ["q1 new"], notes.rows


async def test_two_presses_in_a_row_are_not_held_back(notes: _Server) -> None:
    """The second press is what such a check is about: it has to come while the app is busy with the first."""
    notes.takes = 1.5
    check = {"steps": [_fill("q1 one"), _press("Save"), _press("Save")], "expect": [{"kind": "count", "target": {"role": "listitem", "name": "q1 one"}, "min": 1, "max": 1}]}
    result = await _play(notes, "saves once for two presses", check)
    assert result.passed and notes.rows == ["q1 one"], notes.rows


@pytest.mark.parametrize("page", ["asks for something that never comes", "sends something that is never answered"])
async def test_what_gets_no_answer_costs_its_limit_twice_in_a_run(notes: _Server, monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    waited: list[float] = []
    waits = CheckRunner._let_it_set_fields

    async def timed(self: CheckRunner, *args: Any) -> None:
        began = time.monotonic()
        await waits(self, *args)
        waited.append(time.monotonic() - began)

    monkeypatch.setattr(runner_module, "READ_BEFORE_TYPING", 2.0)
    monkeypatch.setattr(CheckRunner, "_let_it_set_fields", timed)
    notes.takes, runner = 0.0, CheckRunner(replay_failed=False)
    runner.save_timeout = 60.0  # what the page sent before the check did anything is no save of it
    for _ in range(3):
        result = await _play(notes, page, ADDS_TWO, runner=runner)
        assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows

    # Once in a check, whatever number of fields it sets, and in no check after the second.
    assert [seconds >= 2.0 for seconds in waited] == [True, False, True, False, False, False], waited


async def test_a_save_of_the_check_has_longer_than_a_poll(notes: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page sends two requests at each press, and one of them never has an answer: that one is the check's as well."""
    monkeypatch.setattr(runner_module, "READ_BEFORE_TYPING", 0.0)
    notes.takes, runner = 1.0, CheckRunner(replay_failed=False)
    runner.save_timeout = 4.0
    for _ in range(3):
        result = await _play(notes, "tells somebody of each press", ADDS_TWO, runner=runner)
        assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows


async def test_a_page_that_hangs_or_is_left_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """The step itself says what is wrong with it, in its own time."""

    async def evaluate(_script: str) -> None:
        raise RuntimeError("Execution context was destroyed")

    page = SimpleNamespace(on=lambda *_a: None, evaluate=evaluate, is_closed=lambda: False, main_frame=object())
    await CheckRunner()._let_it_set_fields(page, Unanswered(page), [], set())  # type: ignore[arg-type]
