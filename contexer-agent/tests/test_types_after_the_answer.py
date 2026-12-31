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

from contexer.observer.network import Unanswered
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio


class _Sent(SimpleNamespace):
    """A request without a browser: it is itself, as Playwright's is."""

    __hash__ = object.__hash__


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
    "saves once for two presses": """let busy = false; $("#save").onclick = async () => { if (busy) return send("/api/pressed", ""); busy = true;
        show(await send("/api/add", $("#name").value)); busy = false; };""",
    "opens another page when it is saved": """$("#save").onclick = async () => { await send("/api/add", $("#name").value); location.href = "/edit"; };""",
    "shows what is found for each letter": """$("#name").oninput = async () => show(await send("/api/find", $("#name").value));""",
    "asks for its list all the time": """let n = 0; setInterval(() => send(`/api/list?since=${++n}`), 500); $("#save").onclick = () => off(async () => {
        await send("/api/add", $("#name").value); show(await send("/api/list")); $("#name").value = ""; });""",
    "has no server and plays that it saves": """const saved = []; $("#save").onclick = () => off(async () => { const name = $("#name").value;
        await new Promise((done) => setTimeout(done, 400)); saved.push(name); show(saved); $("#name").value = ""; });""",
    "asks again and again": """const again = () => send("/api/list").then(() => setTimeout(again, 200)); again(); """ + ADDS,
    "asks for something that never comes": 'fetch("/api/never"); ' + ADDS,
    "sends something that is never answered": 'fetch("/api/never", {method: "POST", body: "1"}); ' + ADDS,
    # A long poll: it has its answer when somebody saves, and is sent again at once. "Saved it" goes after a while.
    "is told when something is saved": """(async () => { for (;;) await send("/api/news"); })(); const says = document.createElement("p"); document.body.append(says);
        $("#save").onclick = () => off(async () => { show(await send("/api/add", $("#name").value)); $("#name").value = ""; says.textContent = "Saved it";
        setTimeout(() => says.textContent = "", 5000); });""",
    # The same as some libraries send it: as a POST, at an address of the visit.
    "is told so at an address of its own": '(async () => { for (;;) await send("/api/visit/" + Math.random().toString(36).slice(2) + "7/news", ""); })(); ' + ADDS,
    "writes its answer word by word": """$("#save").onclick = async () => { const li = document.createElement("li"); li.textContent = "Answering"; $("#name").value = "";
        $("#list").append(li); await (await fetch("/api/words", {method: "POST", body: "1"})).text(); li.textContent = "Answered"; };""",
    # Its first answer is slow, as of a server that has just started. That makes no long poll of it.
    "reads its list again when it is saved": """const list = () => send("/api/notes"); list().then(show); $("#save").onclick = () => off(async () => {
        await send("/api/add", $("#name").value); show(await list()); $("#name").value = ""; });""",
    # A server that was still starting refuses the first one, late, and the page sends the same again at once.
    "sends a save again that was refused": """$("#save").onclick = () => off(async () => { const again = () => fetch("/api/slow", {method: "POST", body: JSON.stringify($("#name").value)});
        let said = await again(); if (said.status === 503) { await said.text(); said = await again(); } show(await said.json()); $("#name").value = ""; });""",
    "asks for all at one address": """const ask = (body) => send("/api/graph", body); ask({list: true}).then(show); $("#save").onclick = () => off(async () => {
        show(await ask({add: $("#name").value})); $("#name").value = ""; });""",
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
        if self.path == "/api/add":
            time.sleep(self.server.body_takes)
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/edit":
            time.sleep(0.6)
            return self._says((HEAD + PAGES["fills the form when the page is there"] + "</script>").encode(), "text/html; charset=utf-8")
        if not self.path.startswith("/api/"):
            return self._says((HEAD + PAGES[self.server.page] + "</script>").encode(), "text/html; charset=utf-8")
        self._answers(None)

    def do_POST(self) -> None:
        self._answers(self.rfile.read(int(self.headers["content-length"])))

    def _answers(self, body: bytes | None) -> None:
        rows = self.server.rows
        if self.path == "/api/never" or (self.path == "/api/add" and self.server.hangs):
            self.server.over.wait(120)
            return
        if self.path.endswith("/news"):
            with self.server.saved:
                self.server.saved.wait(60)
            return self._says(b"[]")
        if self.path == "/api/words":
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.send_header("connection", "close")
            self.end_headers()
            for _ in range(25):
                self.wfile.write(b"word ")
                self.wfile.flush()
                time.sleep(0.2)
            self.close_connection = True
            return
        if self.path in ("/api/notes", "/api/graph"):
            time.sleep(1.2 if self.server.asked else 3.2)
            self.server.asked = True
            rows.extend(value for key, value in json.loads(body or b"{}").items() if key == "add")
            return self._says(json.dumps(rows).encode())
        if self.path == "/api/slow":
            time.sleep(2.2 if not self.server.asked else 0.2 if rows else 3.0)
            if not self.server.asked:
                self.server.asked = True
                self.send_response(503)
                self.send_header("content-length", "0")
                return self.end_headers()
            rows.append(json.loads(body or b""))
            return self._says(json.dumps(rows).encode())
        if self.path == "/api/pressed":
            self.server.pressed.set()
        elif self.path == "/api/add" and self.server.until_pressed:
            self.server.pressed.wait(15)
        elif self.path == "/api/find":  # the more letters, the sooner
            time.sleep(1.0 if len(json.loads(body or b"")) == 1 else 0.0)
            return self._says(json.dumps(["for one letter" if len(json.loads(body or b"")) == 1 else "for the word"]).encode())
        time.sleep(1.2 if "?since=" in self.path else self.server.takes)  # a new one is sent before that
        if self.path == "/api/add":
            rows.append(json.loads(body or b""))
            with self.server.saved:
                self.server.saved.notify_all()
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
        self.page, self.takes, self.body_takes = "", 0.3, 0.0
        self.hangs = self.until_pressed = self.asked = False
        self.rows: list[str] = []
        self.over, self.pressed, self.saved = threading.Event(), threading.Event(), threading.Condition()


@pytest.fixture
def notes() -> Iterator[_Server]:
    server = _Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.over.set()
    with server.saved:
        server.saved.notify_all()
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


async def _play_all(server: _Server, page: str, times: int, runner: CheckRunner) -> list[Any]:
    """The check that adds two, some times in one run, each time with names of its own."""
    server.page = page
    checks = [
        Check.model_validate({"steps": [_fill(f"q{n} one"), _press("Save"), _fill(f"q{n} two"), _press("Save")], "expect": [_shown(f"q{n} one"), _shown(f"q{n} two")]})
        for n in range(times)
    ]
    return await runner.run(f"http://127.0.0.1:{server.server_address[1]}", [(f"it-{n}", check) for n, check in enumerate(checks)])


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
    """The second press is what such a check is about: it has to come while the app is busy with the first, which waits for it here."""
    notes.until_pressed = True
    check = {"steps": [_fill("q1 one"), _press("Save"), _press("Save")], "expect": [{"kind": "count", "target": {"role": "listitem", "name": "q1 one"}, "min": 1, "max": 1}]}
    result = await _play(notes, "saves once for two presses", check)
    assert result.passed and notes.rows == ["q1 one"] and notes.pressed.is_set(), notes.rows


async def test_what_is_typed_twice_into_one_field_is_typed_at_once(notes: _Server) -> None:
    """As two presses are: what such a check finds is an app where the late answer to the first letters wins."""
    check = {"steps": [_fill("a"), _fill("apr")], "expect": [_shown("for the word"), {**_shown("for one letter"), "kind": "hidden"}]}
    result = await _play(notes, "shows what is found for each letter", check)
    assert not result.passed, result.summary()


async def test_the_page_a_script_opens_after_a_save_fills_its_form_first(notes: _Server) -> None:
    check = {"steps": [_fill("q1 one"), _press("Save"), _fill("q1 new"), _press("Save")], "expect": [_shown("q1 new")]}
    result = await _play(notes, "opens another page when it is saved", check)
    assert result.passed and notes.rows == ["q1 new"], notes.rows


@pytest.mark.parametrize("page", ["reads its list again when it is saved", "asks for all at one address"])
async def test_one_slow_answer_makes_no_long_poll_of_an_address(notes: _Server, page: str) -> None:
    """The next one to it was hardly waited for, in the whole run: the second item was typed while the first was saved."""
    result = await _play(notes, page, ADDS_TWO)
    assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows


@pytest.mark.parametrize("seconds", [0.5, 1.6])
async def test_an_answer_that_comes_in_parts_is_an_answer_when_all_of_it_is_there(notes: _Server, seconds: float) -> None:
    notes.takes, notes.body_takes = 0.0, seconds
    result = await _play(notes, "empties the field when it is saved", ADDS_TWO)
    assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows


async def test_an_answer_in_parts_to_a_save_has_the_time_of_a_save(notes: _Server) -> None:
    notes.takes, notes.body_takes, runner = 0.0, 1.6, CheckRunner(replay_failed=False)
    runner.field_timeout = 0.5
    assert (await _play(notes, "empties the field when it is saved", ADDS_TWO, runner=runner)).passed, notes.rows


async def test_a_save_that_was_refused_and_sent_again_is_no_long_poll(notes: _Server) -> None:
    result = await _play(notes, "sends a save again that was refused", ADDS_TWO)
    assert result.passed and notes.rows == ["q1 one", "q1 two"], notes.rows


@pytest.mark.parametrize(("first", "again", "is_like_it"), [
    (b'[{"id":"7","channel":"/meta/connect","clientId":"8f"}]', b'[{"id":"8","channel":"/meta/connect","clientId":"8f"}]', True),
    (b"<body rid='1573741820' sid='x'/>", b"<body rid='1573741821' sid='x'/>", True),
    (b'{"name":"q1 one"}', b'{"name":"q1 two"}', False), (b'{"name":"note 1"}', b'{"name":"note 2"}', False), (b'{"paid":100}', b'{"paid":200}', False),
])
async def test_a_poll_that_counts_its_messages_is_like_the_last_one(first: bytes, again: bytes, is_like_it: bool) -> None:
    """As CometD and XMPP over HTTP do: each was one that is never answered, and had the time of a save."""
    sent = Unanswered(SimpleNamespace(on=lambda *_a: None))  # type: ignore[arg-type]
    one, other = (sent.like(_Sent(method="POST", url="http://127.0.0.1/cometd", post_data_buffer=body)) for body in (first, again))
    assert (one == other) is is_like_it


@pytest.mark.parametrize("page", ["has no server and plays that it saves", "asks again and again"])
async def test_a_short_timer_of_the_page_is_waited_for_once(notes: _Server, page: str) -> None:
    began = time.monotonic()
    result = await _play(notes, page, ADDS_TWO)
    assert result.passed, result.summary()
    assert time.monotonic() - began < 30


async def test_an_address_that_gave_no_answer_is_waited_for_in_the_next_round(notes: _Server) -> None:
    """`contexer run` plays every attempt with one runner: the app of the next one is another, and may be repaired."""
    runner = CheckRunner(expect_timeout=1.0)
    runner.save_timeout, notes.hangs = 1.0, True
    assert not (await _play(notes, "empties the field when it is saved", ADDS_TWO, runner=runner)).passed
    runner.save_timeout, notes.hangs = 10.0, False
    result = await _play(notes, "empties the field when it is saved", ADDS_TWO, runner=runner)
    assert result.passed and not result.flaky and notes.rows == ["q1 one", "q1 two"], notes.rows


async def test_a_list_the_page_asks_for_all_the_time_is_waited_for_after_a_save(notes: _Server) -> None:
    """There is always one with no answer, and after a save the list is read at the same address."""
    runner = CheckRunner(replay_failed=False)
    results = await _play_all(notes, "asks for its list all the time", 4, runner)
    assert all(result.passed for result in results), [result.summary() for result in results]


def _says(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


@pytest.mark.parametrize(("page", "shown"), [("is told when something is saved", "Saved it"), ("writes its answer word by word", "Answering")])
async def test_a_request_that_stays_open_does_not_hold_the_next_field_back(notes: _Server, page: str, shown: str) -> None:
    """What the app shows for five seconds after a press is gone when a field waits for a long poll, or for the end of a stream."""
    runner = CheckRunner(replay_failed=False)
    runner.field_timeout = runner.save_timeout = 8.0
    check = Check.model_validate({"steps": [_fill("q1 one"), _press("Save"), _fill("q1 two")], "expect": [_says(shown)]})
    notes.page = page
    results = await runner.run(f"http://127.0.0.1:{notes.server_address[1]}", [(f"it-{n}", check) for n in range(3)])
    assert all(result.passed for result in results), [result.summary() for result in results]


@pytest.mark.parametrize("page", ["asks for something that never comes", "sends something that is never answered", "is told so at an address of its own"])
async def test_what_gets_no_answer_costs_its_limit_twice_in_a_run(notes: _Server, monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    waited: list[float] = []
    waits = CheckRunner._let_it_set_fields

    async def timed(self: CheckRunner, *args: Any) -> str:
        began = time.monotonic()
        said = await waits(self, *args)
        waited.append(time.monotonic() - began)
        return said

    monkeypatch.setattr(CheckRunner, "_let_it_set_fields", timed)
    notes.takes, runner = 0.0, CheckRunner(replay_failed=False)
    runner.save_timeout, runner.field_timeout = 60.0, 3.0  # what the page sent before the check did anything is no save of it
    assert all(result.passed for result in await _play_all(notes, page, 3, runner))

    # Once in a check, whatever number of fields it sets, and only shortly in the checks after the second.
    assert [seconds >= 3.0 for seconds in waited] == [True, False, True, False, False, False], waited


@pytest.mark.parametrize(("seen", "waited"), [(0, 20.0), (1, 2.0), (2, 1.0), (5, 1.0)])
async def test_what_was_seen_twice_to_be_a_long_poll_is_waited_for_least(monkeypatch: pytest.MonkeyPatch, seen: int, waited: float) -> None:
    """Seen once it may have been a slow save that was sent again. The clock here goes on only when the runner sleeps."""
    now = [100.0]

    async def sleeps(seconds: float) -> None:
        now[0] += seconds

    async def evaluate(_script: str, _given: Any) -> list[int]:
        return [0, 0]

    monkeypatch.setattr("contexer.verification.runner.time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr("contexer.verification.runner.asyncio.sleep", sleeps)
    page = SimpleNamespace(on=lambda *_a: None, evaluate=evaluate, is_closed=lambda: False, main_frame=object())
    sent, runner = Unanswered(page, lambda: now[0]), CheckRunner()  # type: ignore[arg-type]
    poll = _Sent(method="POST", url="http://127.0.0.1/api/news", resource_type="fetch", post_data_buffer=b"{}")
    sent._begins(poll)
    runner.save_timeout, runner._long_polls[sent.like(poll)] = 20.0, seen
    assert await runner._let_it_set_fields(page, sent, [100.0], set(), True) == ""  # type: ignore[arg-type]
    assert waited <= now[0] - 100.0 < waited + 0.3


async def test_a_save_of_the_check_has_longer_than_a_poll(notes: _Server) -> None:
    """The page sends two requests at each press, and one of them never has an answer: that one is the check's as well."""
    notes.takes, runner = 1.0, CheckRunner(replay_failed=False)
    runner.save_timeout, runner.field_timeout = 4.0, 0.0
    assert (await _play(notes, "tells somebody of each press", ADDS_TWO, runner=runner)).passed and notes.rows == ["q1 one", "q1 two"], notes.rows


async def test_a_page_that_hangs_or_is_left_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """The step itself says what is wrong with it, in its own time."""

    async def evaluate(_script: str, _given: Any) -> None:
        raise RuntimeError("Execution context was destroyed")

    page = SimpleNamespace(on=lambda *_a: None, evaluate=evaluate, is_closed=lambda: False, main_frame=object())
    assert await CheckRunner()._let_it_set_fields(page, Unanswered(page), [], set(), True) == ""  # type: ignore[arg-type]
