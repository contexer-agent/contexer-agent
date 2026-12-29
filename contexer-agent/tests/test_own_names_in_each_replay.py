"""In an app that keeps its data each replay of a check names what it adds anew (#585).

The items an earlier replay added are still there. A check that added "q8 alpha" and pressed the button in its row found two
of that name and failed a right app from its second replay on. And one that expects the added item in the list passed on the
item left before, with adding broken. The contract a person approved is not changed, and results speak of its names.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer, ThreadingMixIn
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult
from contexer.verification.ownnames import own_names, put_back
from contexer.verification.runner import CheckRunner

PAGE = """<!doctype html><title>Notes</title><link rel="icon" href="data:,"><h1>Notes</h1>
<label>Name <input id="name"></label> <button id="add">Add</button><ul id="list" aria-label="Notes"></ul><script>
const $ = (q) => document.querySelector(q);
const send = (path, body) => fetch(path, {method: "POST", body: JSON.stringify(body)}).then((r) => r.json());
const show = (rows) => $("#list").replaceChildren(...rows.map((row, at) => {
  const li = document.createElement("li"), done = document.createElement("button");
  done.textContent = row.done ? "Undo" : "Done"; done.onclick = async () => show(await send("/api/done", at));
  li.append(row.name + (row.done ? " (done) " : " "), done); return li;
}));
$("#add").onclick = async () => { show(await send("/api/add", $("#name").value)); $("#name").value = ""; };
send("/api/all", "").then(show);
</script>"""


class _App(BaseHTTPRequestHandler):
    server: Any

    def _says(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._says(PAGE.encode(), "text/html; charset=utf-8")

    def do_POST(self) -> None:
        said, rows = json.loads(self.rfile.read(int(self.headers["content-length"]))), self.server.rows
        if self.path == "/api/add" and self.server.adds:
            rows.append({"name": said, "done": False})
        elif self.path == "/api/done" and self.server.marks:
            rows[said]["done"] = not rows[said]["done"]
        self._says(json.dumps(rows).encode(), "application/json")

    def log_message(self, *_args: object) -> None:
        return None


class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    server_bind = TCPServer.server_bind  # without looking the machine's own name up

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _App)
        self.rows: list[dict[str, Any]] = []
        self.adds = self.marks = True


@pytest.fixture
def notes() -> Iterator[_Server]:
    server = _Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.anyio
async def test_a_short_field_does_not_fail_a_right_app(notes: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """The field takes eight letters, as many as the check types. The longer name is cut off there, so the next one is as long."""
    monkeypatch.setattr(sys.modules[__name__], "PAGE", PAGE.replace('id="name"', 'id="name" maxlength="8"'))
    check = _check(*_add("q9 gamma"), expect=[{"kind": "visible", "target": {"role": "listitem", "name": "q9 gamma"}}])
    for _ in range(2):
        [result] = await _play(notes, check)
        assert result.passed and len(result.own_names["q9"]) == 2, result.summary()


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _add(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": {"label": "Name"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def _check(*steps: dict[str, Any], expect: list[dict[str, Any]], **more: Any) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": expect, **more})


DONE = {"action": "click", "target": {"role": "button", "name": "Done", "within": _item("q8 alpha")}}
MARKS = _check(*_add("q8 beta"), *_add("q8 alpha"), DONE, expect=[
    {"kind": "text", "target": _item("q8 alpha"), "contains": "(done)"},
    {"kind": "count", "target": _item("q8"), "min": 2, "max": 2},
])  # fmt: skip
ADDS = _check(*_add("q9 gamma"), expect=[{"kind": "visible", "target": _item("q9 gamma")}])


async def _play(server: _Server, *checks: Check, stays: bool = True) -> list[CheckResult]:
    runner = CheckRunner(expect_timeout=2.0)
    runner.data_stays = stays
    return await runner.run(f"http://127.0.0.1:{server.server_address[1]}", [(f"c{n}", check) for n, check in enumerate(checks, 1)])


# -- in a browser, on rows that are kept -------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_that_acts_on_what_it_added_passes_each_time_on_kept_rows(notes: _Server) -> None:
    for _ in range(3):  # a new runner each time, as `contexer verify` has when it is run again
        [marks, adds] = await _play(notes, MARKS, ADDS)
        assert marks.passed and not marks.flaky and adds.passed, (marks.summary(), adds.summary())
        assert 'listitem "q8 alpha"' in marks.summary()  # what is said has the names a person approved
        assert set(marks.own_names) == {"q8"} and marks.own_names["q8"] not in marks.summary()

    assert len(notes.rows) == 9 == len({row["name"] for row in notes.rows})
    assert MARKS.steps[0].value == "q8 beta"


@pytest.mark.anyio
async def test_an_app_that_no_longer_adds_does_not_pass_on_what_was_left(notes: _Server) -> None:
    [before] = await _play(notes, ADDS)
    notes.adds = False
    [after] = await _play(notes, ADDS)
    assert before.passed and not after.passed
    assert 'listitem "q9 gamma"' in after.summary() + after.missing_target + json.dumps(after.looked_for)


@pytest.mark.anyio
async def test_an_app_that_does_not_mark_fails_each_time(notes: _Server) -> None:
    notes.marks = False
    for _ in range(2):
        [marks] = await _play(notes, MARKS)
        assert not marks.passed and "has to name one" not in marks.summary(), marks.summary()


@pytest.mark.anyio
async def test_with_a_reset_the_names_are_those_of_the_contract(notes: _Server) -> None:
    [adds] = await _play(notes, ADDS, stays=False)
    assert adds.passed and adds.own_names == {} and [row["name"] for row in notes.rows] == ["q9 gamma"]


# -- which names are changed, and which are not ------------------------------------------------------------------------


def _names(check: Check, *beside: Check, stubs: str = "") -> tuple[Check, dict[str, str]]:
    return own_names(check, [check, *beside], stubs=stubs)


def test_a_tag_is_changed_in_what_is_typed_and_in_what_is_looked_for() -> None:
    check = _check(
        *_add("q8 alpha"),
        {"action": "fill", "target": {"label": "Email"}, "value": "q8.alpha@example.com"},
        {"action": "select", "target": {"label": "Copy of"}, "value": "q8 alpha"},
        {"action": "click", "target": {"role": "button", "name": "Delete q8 alpha", "within": {"role": "row", "name": "q8 alpha"}}},
        expect=[{"kind": "text", "target": {"text": "Saved q8 alpha"}, "contains": "q8 alpha"}, {"kind": "count", "target": _item("q8"), "min": 1}],
    )
    own, was = _names(check)
    assert list(was) == ["q8"] and re.fullmatch(r"q8[a-z]\d[a-z]", was["q8"])
    assert own.model_dump_json() == check.model_dump_json().replace("q8", was["q8"])
    assert _names(check)[1] != was or _names(check)[1] != was  # another one in each replay


def test_two_checks_that_add_under_one_tag_are_each_given_their_own() -> None:
    other = _check(*_add("q8 delta"), expect=[{"kind": "visible", "target": _item("q8 delta")}])
    assert _names(ADDS, other)[1] and _names(other, MARKS)[1]


@pytest.mark.parametrize(
    "check",
    [
        _check(*_add("alpha"), expect=[{"kind": "visible", "target": _item("alpha")}]),
        _check(*_add("Q3 report"), expect=[{"kind": "visible", "target": _item("Q3 report")}]),
        _check(*_add("q3 report"), expect=[{"kind": "visible", "target": {"role": "heading", "name": "Q3"}}]),
        _check(*_add("q3 report"), {"action": "click", "target": {"role": "button", "name": "q3"}}, expect=[{"kind": "visible", "target": _item("q3 report")}]),
        _check(*_add("q3 report"), {"action": "fill", "target": {"label": "q3"}, "value": "yes"}, expect=[{"kind": "visible", "target": _item("q3 report")}]),
        _check(*_add("a1"), expect=[{"kind": "visible", "target": {"text": "a1"}}]),
        _check(*_add("a1 + b2"), expect=[{"kind": "visible", "target": {"text": "a1 + b2"}}]),
        _check(*_add("q8 alpha"), expect=[{"kind": "visible", "target": {"css": "[data-name='q8 alpha']"}}]),
        _check(*_add("q8 alpha"), expect=[{"kind": "visible", "target": {"test_id": "note-q8-alpha"}}]),
        _check(*_add("q8 alpha"), expect=[{"kind": "text", "target": {"role": "list"}, "matches": "q8 .*"}]),
        _check(*_add("q8 alpha"), expect=[{"kind": "url", "contains": "/notes/q8-alpha"}]),
        _check(*_add("q8 alpha"), {"action": "goto", "value": "/notes/q8-alpha"}, expect=[{"kind": "visible", "target": {"text": "q8 alpha"}}]),
        _check(*_add("q8 alpha"), expect=[{"kind": "visible", "target": _item("q8 alpha")}], data="no-notes"),
    ],
    ids=["no tag", "a word of the app", "a word of the app beside it", "a button", "a field", "all it types", "a formula", "css", "a test id", "a pattern", "an address", "a page it opens", "data of its own"],
)  # fmt: skip
def test_a_check_that_may_mean_something_else_is_played_as_it_is_written(check: Check) -> None:
    own, was = _names(check)
    assert was == {} and own is check


def test_a_tag_that_another_check_or_a_stub_speaks_of_stays() -> None:
    looks = _check(expect=[{"kind": "visible", "target": _item("q9 gamma")}])
    assert _names(ADDS, looks)[1] == {} and _names(ADDS, stubs='{"rows": ["q9 gamma"]}')[1] == {}


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("q8 alpha", {"kind": "text", "target": {"role": "status"}, "contains": "8 characters"}),
        ("q8 alpha", {"kind": "visible", "target": {"text": "92 left"}}),
        ("q8 " + "a" * 77, {"kind": "visible", "target": {"role": "alert"}}),
    ],
)
def test_the_length_stays_where_the_app_may_count_it(typed: str, expected: dict[str, Any]) -> None:
    own, was = _names(_check(*_add(typed), expect=[expected]))
    assert re.fullmatch(r"[a-z]\d", was["q8"]) and was["q8"] != "q8" and len(own.steps[0].value or "") == len(typed)


def test_a_number_in_the_name_itself_is_no_length() -> None:
    _own, was = _names(_check(*_add("q8 Aspirin 20 mg"), expect=[{"kind": "visible", "target": _item("q8 Aspirin 20 mg")}]))
    assert len(was["q8"]) == 5


def test_a_list_sorted_by_name_stays_as_the_check_expects_it() -> None:
    check = _check(*_add("b2 pear"), *_add("a1 fig"), expect=[{"kind": "text", "target": {"role": "list"}, "contains": "a1 fig b2 pear"}])
    for short in (False, True):
        for _ in range(30):
            _own, was = own_names(check, [check], short=short)
            assert was["a1"] < was["b2"] and all((len(own) == 2) is short for own in was.values())


def test_what_a_result_says_has_the_names_that_were_approved() -> None:
    said = CheckResult(criterion_id="c1", passed=False, failed_step='step 3 (no listitem "k3x7 alpha")', ui_at_failure="- listitem: K3X7 ALPHA\n- text: k3x70")
    told = put_back(said, {"q8": "k3x7"})
    assert told.failed_step == 'step 3 (no listitem "q8 alpha")' and told.ui_at_failure == "- listitem: Q8 ALPHA\n- text: k3x70"
    assert told.own_names == {"q8": "k3x7"} and put_back(said, {}) is said
