"""In an app that keeps its data each replay of a check names what it adds anew (#585).

The items an earlier replay added are still there. A check that added "q8k3v alpha" and pressed the button in its row found two
of that name and failed a right app from its second replay on. And one that expects the added item in the list passed on the
item left before, with adding broken. The contract a person approved is not changed, and results speak of its names.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from collections.abc import Collection, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import TCPServer, ThreadingMixIn
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.contract.filters import data_tag
from contexer.gate.session import app_stores, data_stays, tags_in_project
from contexer.graph.facts import failure_words, same_failure
from contexer.verification.checks import Check, CheckResult, Locator
from contexer.verification.models import CriterionResult
from contexer.verification.near import closest
from contexer.verification.ownnames import own_names, put_back, without_tags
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
    """The field takes as many letters as the check types, so a name may not become longer."""
    monkeypatch.setattr(sys.modules[__name__], "PAGE", PAGE.replace('id="name"', f'id="name" maxlength="{len("q9m2x gamma")}"'))
    for _ in range(2):
        [result] = await _play(notes, ADDS)
        assert result.passed and not result.flaky and len(result.own_names["q9m2x"]) == 5, result.summary()


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _add(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": {"label": "Name"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def _check(*steps: dict[str, Any], expect: list[dict[str, Any]], **more: Any) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": expect, **more})


DONE = {"action": "click", "target": {"role": "button", "name": "Done", "within": _item("q8k3v alpha")}}
MARKS = _check(*_add("q8k3v beta"), *_add("q8k3v alpha"), DONE, expect=[
    {"kind": "text", "target": _item("q8k3v alpha"), "contains": "(done)"},
    {"kind": "count", "target": _item("q8k3v"), "min": 2, "max": 2},
])  # fmt: skip
ADDS = _check(*_add("q9m2x gamma"), expect=[{"kind": "visible", "target": _item("q9m2x gamma")}])


async def _play(server: _Server, *checks: Check, stays: bool = True, serves: bool = True, seeded: Collection[str] = ()) -> list[CheckResult]:
    runner = CheckRunner(expect_timeout=2.0)
    runner.data_stays, runner.app_stores = stays, serves  # as gate/session.py sets them: no reset, and an app with a server
    runner.seeded_tags = set(seeded)
    return await runner.run(f"http://127.0.0.1:{server.server_address[1]}", [(f"c{n}", check) for n, check in enumerate(checks, 1)])


def _failed(result: CheckResult) -> str:
    return failure_words(CriterionResult(criterion_id="c1", description="", passed=False, check_result=result))


# -- in a browser, on rows that are kept -------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_that_acts_on_what_it_added_passes_each_time_on_kept_rows(notes: _Server) -> None:
    for _ in range(3):  # a new runner each time, as `contexer verify` has when it is run again
        [marks, adds] = await _play(notes, MARKS, ADDS)
        assert marks.passed and not marks.flaky and adds.passed, (marks.summary(), adds.summary())
        assert 'listitem "q8k3v alpha"' in marks.summary()  # what is said has the names a person approved
        assert set(marks.own_names) == {"q8k3v"} and marks.own_names["q8k3v"] not in marks.summary()

    assert len(notes.rows) == 9 == len({row["name"] for row in notes.rows})
    assert MARKS.steps[0].value == "q8k3v beta"


@pytest.mark.anyio
async def test_checks_that_all_have_one_tag_pass_each_time_on_kept_rows(notes: _Server) -> None:
    # The guide gives a tag as an example, and two of three drafts of a cheap model used that one in every check.
    named = _check(
        {"action": "fill", "target": {"role": "textbox", "name": "Name"}, "value": "q8k3v alpha"}, _add("q8k3v alpha")[1], DONE,
        expect=[{"kind": "text", "target": _item("q8k3v alpha"), "contains": "(done)"}],
    )  # fmt: skip
    other = _check(*_add("q8k3v delta"), expect=[{"kind": "count", "target": _item("q8k3v delta"), "min": 1, "max": 1}])
    for _ in range(3):
        for result in await _play(notes, MARKS, named, other):
            assert result.passed and not result.flaky, result.summary()


@pytest.mark.anyio
async def test_an_app_that_no_longer_adds_does_not_pass_on_what_was_left(notes: _Server) -> None:
    [before] = await _play(notes, ADDS)
    notes.adds = False
    [after] = await _play(notes, ADDS)
    assert before.passed and not after.passed
    assert 'listitem "q9m2x gamma"' in after.summary() + after.missing_target + json.dumps(after.looked_for)


@pytest.mark.anyio
async def test_an_app_that_does_not_mark_fails_each_time(notes: _Server) -> None:
    notes.marks = False
    for _ in range(2):
        [marks] = await _play(notes, MARKS)
        assert not marks.passed and "has to name one" not in marks.summary(), marks.summary()


@pytest.mark.anyio
async def test_one_failure_is_known_again_whatever_the_items_are_called_in_each_replay(notes: _Server) -> None:
    """What `contexer run` asks of a check that failed on the code as it was found as well (#370). The rows become more."""
    wrong = _check(*_add("q8k3v alpha"), expect=[{"kind": "visible", "target": _item("q8k3v alpha (new)")}])
    notes.rows.append({"name": "The text of the whole list is named too, and only its beginning is", "done": False})
    said = [_failed((await _play(notes, wrong))[0]) for _ in range(3)]
    assert same_failure(said[0], said[1]) and same_failure(said[1], said[2]), said


@pytest.mark.anyio
async def test_a_reset_that_leaves_what_a_check_added_fails_no_right_app_and_passes_no_wrong_one(notes: _Server) -> None:
    for _ in range(3):  # the reset puts other data back, and these rows stay (#614)
        for result in await _play(notes, MARKS, ADDS, stays=False):
            assert result.passed and not result.flaky, result.summary()
    notes.adds = False
    [after] = await _play(notes, ADDS, stays=False)
    assert not after.passed


@pytest.mark.anyio
async def test_a_row_the_reset_puts_there_is_looked_for_by_its_own_name(notes: _Server) -> None:
    notes.rows.append({"name": "s4v3n coupon", "done": False})
    finds = _check({"action": "fill", "target": {"label": "Name"}, "value": "s4v3n coupon"}, expect=[{"kind": "visible", "target": _item("s4v3n coupon")}])
    [result] = await _play(notes, finds, stays=False, seeded={"s4v3n"})
    assert result.passed and result.own_names == {}


@pytest.mark.parametrize("repository", [True, False])
def test_a_tag_that_a_file_of_the_project_has_is_no_new_name(tmp_path: Path, repository: bool) -> None:
    if repository:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "seed.sql").write_text("INSERT INTO notes VALUES ('S4V3N coupon');", encoding="utf-8")
    (tmp_path / ".contexer").mkdir()
    (tmp_path / ".contexer" / "one.json").write_text('"q9m2x gamma"', encoding="utf-8")  # the contract itself
    finds = _check({"action": "fill", "target": {"label": "Name"}, "value": "s4v3n coupon"}, expect=[{"kind": "visible", "target": _item("s4v3n coupon")}])
    assert tags_in_project(tmp_path, [finds, ADDS]) == {"s4v3n"}
    assert tags_in_project(tmp_path, []) == set()


@pytest.mark.parametrize(("kind", "restartable", "stores"), [("dev", True, True), ("static", False, False), ("static", True, True)])
def test_whether_an_app_stores_anything_does_not_ask_for_a_reset(kind: str, restartable: bool, stores: bool) -> None:
    app: Any = SimpleNamespace(kind=kind, restartable=restartable)
    assert app_stores(app) is stores
    assert data_stays(app, None) is stores and data_stays(app, "npm run reset") is False


@pytest.mark.anyio
async def test_in_an_app_without_a_server_the_names_are_those_of_the_contract(notes: _Server) -> None:
    [adds] = await _play(notes, ADDS, stays=False, serves=False)
    assert adds.passed and adds.own_names == {} and [row["name"] for row in notes.rows] == ["q9m2x gamma"]


# -- which names are changed, and which are not ------------------------------------------------------------------------


def _names(check: Check, *beside: Check, stubs: str = "") -> tuple[Check, dict[str, str]]:
    return own_names(check, [check, *beside], stubs=stubs)


def test_a_tag_is_changed_in_all_that_the_check_says() -> None:
    check = _check(
        *_add("q8k3v alpha"),
        {"action": "fill", "target": {"label": "Email"}, "value": "q8k3v.alpha@example.com"},
        {"action": "select", "target": {"label": "Copy of"}, "value": "q8k3v alpha"},
        {"action": "click", "target": {"role": "button", "name": "Delete q8k3v alpha", "within": {"role": "row", "name": "q8k3v alpha"}}},
        {"action": "goto", "value": "/notes/q8k3v-alpha"},
        expect=[
            {"kind": "text", "target": {"text": "Saved q8k3v alpha"}, "contains": "Q8K3V ALPHA"},
            {"kind": "count", "target": {"css": "[data-name='q8k3v alpha']"}, "min": 1},
            {"kind": "url", "matches": "/q8k3v-.*"},
        ],
    )
    own, was = _names(check)
    assert list(was) == ["q8k3v"] and re.fullmatch(r"q8[a-z]\d[a-z]", was["q8k3v"]) and was["q8k3v"] != "q8k3v"
    assert own.model_dump_json() == check.model_dump_json().replace("q8k3v", was["q8k3v"]).replace("Q8K3V", was["q8k3v"].upper())
    assert len({_names(check)[1]["q8k3v"] for _ in range(5)}) > 1  # another one in each replay


def test_two_tags_of_one_check_sort_as_they_did() -> None:
    check = _check(*_add("a1b2c fig"), *_add("a1d2c pear"), *_add("b2c4d nut"), expect=[{"kind": "visible", "target": _item("a1b2c fig")}])
    for _ in range(30):
        was = _names(check)[1]
        assert list(was) == ["a1b2c", "a1d2c", "b2c4d"] and list(was.values()) == sorted({*was.values()})


def test_the_second_item_of_an_order_has_the_tag_too() -> None:
    check = _check(*_add("q8k3v one"), *_add("q8k3v two"), expect=[{"kind": "order", "target": _item("q8k3v two"), "before": _item("q8k3v one")}])
    own, was = _names(check)
    assert own.expect[0].describe() == f'listitem "{was["q8k3v"]} two" stands before listitem "{was["q8k3v"]} one"'


@pytest.mark.parametrize(
    "check",
    [
        _check(*_add("alpha"), expect=[{"kind": "visible", "target": _item("alpha")}]),
        _check(*_add("a4 poster"), expect=[{"kind": "visible", "target": {"role": "option", "name": "a4 portrait"}}]),
        _check({"action": "fill", "target": {"label": "Search"}, "value": "b12 complex"}, expect=[{"kind": "count", "target": {"role": "listitem"}, "max": 1}]),
        _check(*_add("a1 standup"), {"action": "click", "target": {"role": "button", "name": "Book a1"}}, expect=[{"kind": "visible", "target": _item("a1 standup")}]),
        _check(*_add("u1@example.com"), expect=[{"kind": "visible", "target": {"text": "u1@example.com"}}]),
        _check(*_add("K1A0B1"), expect=[{"kind": "visible", "target": {"text": "K1A0B1"}}]),
        _check(*_add("q8k3v alpha"), expect=[{"kind": "visible", "target": _item("q8k3v alpha")}], data="no-notes"),
        _check(*_add("q8k3v alpha"), expect=[{"kind": "text", "target": {"css": "li:first-child"}, "contains": "q8k3v alpha"}]),
        _check(*_add("q8k3v alpha"), expect=[{"kind": "order", "target": _item("q8k3v alpha"), "before": {"css": "li:last-child"}}]),
        _check(*_add("q8k3v alpha"), {"action": "click", "target": {"text": "Pin", "within": {"css": "li:nth-child(2)"}}}, expect=[{"kind": "visible", "target": _item("q8k3v alpha")}]),
    ],
    ids=["no tag", "a size", "a vitamin", "a room", "an account", "a postcode", "data of its own", "the first one", "before the last one", "in the second one"],
)  # fmt: skip
def test_a_check_that_may_mean_something_else_is_played_as_it_is_written(check: Check) -> None:
    own, was = _names(check)
    assert was == {} and own is check


SEES = [{"kind": "visible", "target": _item("q9m2x gamma")}]
SEARCH = {"action": "fill", "target": {"label": "Search"}}


@pytest.mark.parametrize(
    "other",
    [
        _check({"action": "goto", "value": "/"}, expect=SEES),
        _check({**SEARCH, "value": "q9m2x gamma"}, expect=SEES),
        _check({**SEARCH, "value": "q9m2x"}, expect=[{"kind": "count", "target": {"role": "listitem"}, "min": 1, "max": 1}]),
        _check(*_add("q9m2x delta"), {"action": "click", "target": {"role": "button", "name": "Done", "within": _item("q9m2x gamma")}}, expect=[{"kind": "visible", "target": _item("q9m2x delta")}]),
        _check(*_add("q9m2x delta"), {"action": "goto", "value": "/notes/q9m2x-gamma"}, expect=[{"kind": "visible", "target": {"text": "Notes"}}]),
        _check({"action": "request", "value": "POST /api/add?name=q9m2x-zeta"}, expect=[{"kind": "visible", "target": _item("q9m2x zeta")}]),
    ],
    ids=["looks for it", "searches for it", "searches for its tag", "acts on it beside its own", "opens its page", "adds one without typing"],
)  # fmt: skip
def test_a_tag_stays_when_another_check_speaks_of_what_it_did_not_type(other: Check) -> None:
    assert _names(ADDS, other)[1] == {} and _names(other, ADDS)[1] == {}


@pytest.mark.parametrize(
    "other",
    [
        MARKS,
        _check(*_add("q9m2x delta"), expect=[{"kind": "visible", "target": _item("q9m2x delta")}]),
        _check(*_add("q9m2x gamma"), {"action": "goto", "value": "/notes/q9m2x-gamma"}, expect=[{"kind": "visible", "target": {"text": "Q9M2X GAMMA"}}]),
        _check({"action": "fill", "target": {"role": "textbox", "name": "Name *"}, "value": "q9m2x gamma"}, _add("")[1], expect=SEES),
        _check(*_add("q9m2x delta"), *_add("q9m2x zeta"), expect=[{"kind": "count", "target": _item("q9m2x"), "min": 2, "max": 2}]),
        _check({"action": "fill", "target": {"label": "Tag"}, "value": "q9m2x urgent"}, _add("")[1], expect=[{"kind": "visible", "target": {"text": "q9m2x urgent"}}]),
    ],
    ids=["another tag", "an item of its own", "one of the same name", "the field named otherwise", "all of its own", "another kind of item"],
)  # fmt: skip
def test_checks_with_one_tag_have_names_of_their_own_when_each_types_what_it_speaks_of(other: Check) -> None:
    assert _names(ADDS, other)[1] and _names(other, ADDS)[1]


def test_what_a_check_says_of_its_own_item_is_its_own_affair_beside_a_check_with_no_tag() -> None:
    odd = _check(*_add("q9m2x gamma"), expect=[{"kind": "visible", "target": {"text": "No. 7: q9m2x, gamma ray"}}, {"kind": "visible", "target": {"text": "id q9m2x"}}])
    assert _names(odd, MARKS)[1]


def test_a_tag_that_a_stub_has_stays() -> None:
    assert _names(ADDS)[1] and _names(ADDS, stubs='{"rows": ["q9m2x gamma"]}')[1] == {}


# -- what is said of it, and read from it ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "told"),
    [
        ('step 3 (no listitem "q8b7d alpha")', 'step 3 (no listitem "q8k3v alpha")'),
        ("- listitem: Q8B7D ALPHA\n- text: Q8b7d Alpha", "- listitem: Q8K3V ALPHA\n- text: Q8k3v Alpha"),
        ("GET /api/search?q=milk%20q8b7d 500", "GET /api/search?q=milk%20q8k3v 500"),
        ("an older one: q8t9v alpha", "an older one: q8t9v alpha"),
    ],
)
def test_what_a_result_says_has_the_names_that_were_approved(said: str, told: str) -> None:
    result = CheckResult(criterion_id="c1", passed=False, failed_step=said)
    back = put_back(result, {"q8k3v": "q8b7d"})
    assert back.failed_step == told and back.own_names == {"q8k3v": "q8b7d"} and put_back(result, {}) is result


def test_two_names_are_put_back_each_as_its_own() -> None:
    said = CheckResult(criterion_id="c1", passed=False, failed_step="q8b7d, q8k3v")
    assert put_back(said, {"q8k3v": "q8b7d", "q8m2x": "q8k3v"}).failed_step == "q8k3v, q8m2x"


def test_of_the_items_earlier_replays_left_one_is_named_as_close() -> None:
    page = [{"role": "listitem", "name": f"{tag} alpha"} for tag in ("q8b7d", "q8t9v", "q8k3v")] + [{"role": "listitem", "name": "Milk"}]
    near = closest(Locator(role="listitem", name="q8k3v alpha (new)"), page)
    assert near == ['a listitem "q8k3v alpha"', 'a listitem "Milk"'], near


def test_the_tag_is_still_a_tag_where_drafts_are_read() -> None:
    assert data_tag("adds", ADDS) == ["q9m2x"] and without_tags("Delete q9m2x gamma, Q9M2X") == "Delete q9 gamma, Q9"
