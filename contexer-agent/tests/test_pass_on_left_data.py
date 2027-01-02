"""A pass after a failure counts only when the data is what the check failed on (issue 366).

Seen in a review of #364: a new list page answered 500 while nothing was stored. A later check added a row, the page's
second replay passed on that row, and the check was called flaky, which counts as passed. The crash was in the code.

So, in a project with no `[app] reset`: a check that fails is replayed before another one can store something, and a pass
after another check stored something is quoted and not counted. Where the data is put back, where no other check sent
anything that can store, and on a static site, everything is as it was: a slow page is still flaky.

The first half is in a real browser against a small server that keeps rows. The second is whole runs with a scripted agent
and a runner that asks over HTTP, as in ``test_stale_server.py``.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn
from contexer.appserver import RunningApp
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.models import Attempt
from contexer.evidence.rundir import RunDir
from contexer.gate.models import ContractOutcome, GateDecision, RunResult
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController, replays
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.routes import load_routes
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier
from tests.fakes import AgentScript, calls, submit
from tests.test_stale_server import EARLIER, GREETS, NEW, _check, _contract, _HttpRunner, _project, _result

pytestmark = pytest.mark.anyio

BY_OTHERS = "passed when replayed on the data the other checks left"

ADD_PAGE = """<!doctype html><link rel="icon" href="data:,"><h1>Add</h1><p id="said"></p>
<button onclick="fetch('/rows', {method: 'POST'}).then(() => { document.querySelector('#said').textContent = 'saved' })">Add</button>
"""
# Shows its rows as they were when it was loaded, so a row that was just added is seen only on the next load.
STALE_PAGE = """<!doctype html><link rel="icon" href="data:,"><h1>Notes</h1><p id="count">%d notes</p>
<button onclick="fetch('/rows', {method: 'POST'})">Add</button>
"""
# Reads its notes over GraphQL, which is sent as a POST; `%s` is the operation.
GRAPH_PAGE = """<!doctype html><link rel="icon" href="data:,"><h1>Loading</h1><script>
fetch("/graphql", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query: "%s" }) })
  .then(() => { document.querySelector("h1").textContent = "Ready"; });
</script>"""
SLOW_PAGE = '<!doctype html><link rel="icon" href="data:,"><h1>%s</h1>%s'


@pytest.fixture
def notes() -> Iterator[SimpleNamespace]:
    """An app that keeps rows: `/list` answers 500 while there are none, and `/slow` is ready on its second load."""
    kept = SimpleNamespace(rows=0, loads=0, url="", asked=[])

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, body: str, status: int = 200) -> None:
            raw = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            kept.asked.append(self.path)
            if self.path == "/list":
                self._answer("<h1>Notes</h1><button>Edit</button>" if kept.rows else "<h1>Server error</h1>", 200 if kept.rows else 500)
            elif self.path == "/slow":
                kept.loads += 1
                self._answer(SLOW_PAGE % (("Loading", "") if kept.loads <= 1 else ("Ready", "<button>Open</button>")))
            elif self.path.startswith("/graph-"):
                self._answer(GRAPH_PAGE % {"/graph-reads": "query { notes { id } }", "/graph-saves": "mutation { add { id } }"}[self.path])
            else:
                self._answer(STALE_PAGE % kept.rows if self.path == "/stale" else ADD_PAGE)

        def do_POST(self) -> None:  # noqa: N802
            kept.rows += 1
            self._answer("ok")

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    kept.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield kept
    server.shutdown()
    server.server_close()


def _of(path: str, *steps: dict[str, Any], expect: dict[str, Any], **more: Any) -> Check:
    return Check.model_validate({"steps": [{"action": "goto", "value": path}, *steps], "expect": [expect], **more})


def _heading(text: str) -> dict[str, Any]:
    return {"kind": "text", "target": {"role": "heading"}, "equals": text}


PRESS_ADD = {"action": "click", "target": {"role": "button", "name": "Add"}}
LISTS = _of("/list", expect=_heading("Notes"))
EDITS = _of("/list", {"action": "click", "target": {"role": "button", "name": "Edit"}}, expect=_heading("Notes"))
ADDS = _of("/", PRESS_ADD, expect={"kind": "text", "target": {"css": "#said"}, "equals": "saved"})
SLOW = _of("/slow", expect=_heading("Ready"))
STALE = _of("/stale", PRESS_ADD, expect={"kind": "text", "target": {"css": "#count"}, "equals": "1 notes"})


class _Counting(CheckRunner):
    def __init__(self, *, stays: bool = True) -> None:
        super().__init__(action_timeout=1.5, expect_timeout=1.0)
        self.data_stays = stays
        self.runs: list[str] = []

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
        self.runs.append(criterion_id)
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)


# -- the second replay of a check, in a browser -------------------------------------------------------------------------


@pytest.mark.parametrize("fails", [LISTS, EDITS], ids=["a wrong text", "a target that is not there"])
async def test_a_page_that_crashes_on_no_data_stays_failed_when_a_later_check_stores_a_row(notes: SimpleNamespace, fails: Check) -> None:
    """The second case is the one that passed: a check that misses its target was replayed only after all the others."""
    runner = _Counting()
    listed, added = await runner.run(notes.url, [("lists", fails), ("adds", ADDS)])

    assert not listed.passed and not listed.flaky
    assert added.passed and added.wrote and notes.rows == 1
    assert runner.runs == ["lists", "lists", "adds"]  # seen again before anything was stored, so both saw the crash


async def test_a_pass_on_the_row_another_check_stored_is_quoted_and_not_counted(notes: SimpleNamespace, tmp_path: Path) -> None:
    """Two checks miss the same button, so the second waits its turn (#261), and by then a row is there."""
    runner = _Counting()
    checks = [("edits", EDITS), ("edits-too", EDITS), ("adds", ADDS), ("other", _of("/", expect=_heading("Bye")))]
    first, second, _added, _other = await runner.run(notes.url, checks, artifacts_dir=tmp_path)

    assert not first.passed and not second.passed and not second.flaky
    assert second.passed_on_left_data and second.other_line() == f"Its other replay {BY_OTHERS}"
    assert second.missing_target == 'button "Edit"'  # what it failed on is what is told, with the picture of that
    assert second.screenshot and Path(second.screenshot).is_file()


async def test_what_the_check_stored_itself_does_not_count(notes: SimpleNamespace) -> None:
    """The limit that is kept: this page is wrong, and a right one that was slow once in a check that signs in looks the same."""
    [result] = await _Counting().run(notes.url, [("stale", STALE)])

    assert result.passed and result.flaky and result.wrote and not result.passed_on_left_data
    assert "0 notes" in result.first_failure  # what a person sees who adds the first row


async def test_a_page_that_is_slow_for_the_first_check_still_passes(notes: SimpleNamespace) -> None:
    """The cost the rule must not have: a right app in a project with no reset. The first misses its target, as a page that
    still loads does, and is seen again at once; the others store rows after it."""
    runner = _Counting()
    slow = _of("/slow", {"action": "click", "target": {"role": "button", "name": "Open"}}, expect=_heading("Ready"))
    opened, added, again = await runner.run(notes.url, [("opens", slow), ("adds", ADDS), ("adds-too", ADDS)])

    assert runner.runs == ["opens", "opens", "adds", "adds-too"]
    assert opened.passed and opened.flaky and 'button "Open"' in opened.first_failure
    assert added.passed and again.passed and not (added.flaky or again.flaky)


async def test_a_page_that_is_slow_after_a_row_was_stored_still_passes(notes: SimpleNamespace) -> None:
    added, slow = await _Counting().run(notes.url, [("adds", ADDS), ("slow", SLOW)])

    assert added.passed and slow.passed and slow.flaky and not slow.wrote  # a row from before its first replay is not a change
    assert not slow.passed_on_left_data


@pytest.mark.parametrize("stays", [True, False], ids=["the data stays", "the data is put back"])
async def test_checks_that_miss_different_targets_cost_one_more_replay_each_where_the_data_stays(notes: SimpleNamespace, stays: bool) -> None:
    """Seen again at once, and once more after all the others: a right page that was slow is not failed for it (#366)."""
    runner = _Counting(stays=stays)
    absent = [(f"c{n}", _of("/", {"action": "click", "target": {"role": "button", "name": f"Absent {n}"}}, expect=_heading("Add"))) for n in range(3)]
    results = await runner.run(notes.url, absent)
    assert not any(r.passed for r in results)
    in_order = ["c0", "c1", "c2"]
    assert runner.runs == (["c0", "c0", "c1", "c1", "c2", "c2", *in_order] if stays else [*in_order, *in_order])


async def test_a_request_a_stub_answers_stores_nothing(notes: SimpleNamespace, tmp_path: Path) -> None:
    (tmp_path / "saved.json").write_text(json.dumps({"status": 200, "body": {"ok": True}}), encoding="utf-8")
    runner = _Counting()
    runner.routes = load_routes(tmp_path, {"/rows": "saved.json"})
    [added] = await runner.run(notes.url, [("adds", ADDS)])
    assert added.passed and added.stubbed and notes.rows == 0 and not added.wrote


class _BusyAtTheEnd(_Counting):
    """The page of the check "looks" is busy for ``ms`` when the check has ended, and has sent a save just before when it ``saves``."""

    def __init__(self, notes: SimpleNamespace, ms: int, *, saves: bool) -> None:
        super().__init__()
        self.notes, self.ms, self.saves = notes, ms, saves

    async def _exercise_until_stuck(self, context: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> Any:
        result, page = await super()._exercise_until_stuck(context, url, criterion_id, *args, **kwargs)
        if criterion_id == "looks":
            rows, save = self.notes.rows, "fetch('/rows', {method: 'POST'});" if self.saves else ""
            await page.evaluate(f"() => {{ setTimeout(() => {{ {save} const end = Date.now() + {self.ms}; while (Date.now() < end) {{}} }}, 0) }}")
            for _ in range(500 if self.saves else 10):
                if self.notes.rows > rows:
                    break
                await asyncio.sleep(0.01)
        return result, page


LOOKS = _of("/", expect=_heading("Add"))


@pytest.mark.parametrize(
    ("ms", "saves", "wrote"),
    [(500, True, True), (500, False, False), (60_000, True, True)],
    ids=["it answers late, and has saved", "it answers late, and has not", "it never answers"],
)
async def test_a_busy_page_is_asked_before_it_is_said_to_have_stored_nothing(notes: SimpleNamespace, ms: int, saves: bool, wrote: bool) -> None:
    """The browser tells of a request from the page's own thread: the server had the row, and the log said nothing of it."""
    [looked] = await _BusyAtTheEnd(notes, ms, saves=saves).run(notes.url, [("looks", LOOKS)])
    assert looked.passed and notes.rows == saves
    assert looked.wrote is wrote


async def test_a_page_that_was_closed_for_not_answering_may_have_stored_something(notes: SimpleNamespace) -> None:
    class _Closed(_Counting):
        async def _exercise_until_stuck(self, context: Any, *args: Any, **kwargs: Any) -> Any:
            result, _page = await super()._exercise_until_stuck(context, *args, **kwargs)
            await context.close()  # as browser/stuck.py does
            return result, None

    [stays] = await _Closed().run(notes.url, [("looks", LOOKS)])
    [put_back] = await _Closed(stays=False).run(notes.url, [("looks", LOOKS)])
    assert stays.wrote and not put_back.wrote  # nobody asks where the data is put back


async def test_a_pass_on_the_row_of_a_page_that_never_answered_is_not_counted(notes: SimpleNamespace) -> None:
    """No answer in time is not "nothing was stored": the page that crashes on no data would pass on that row."""
    checks = [("edits", EDITS), ("edits-too", EDITS), ("looks", LOOKS), ("other", _of("/", expect=_heading("Bye")))]
    _first, second, looked, _other = await _BusyAtTheEnd(notes, 60_000, saves=True).run(notes.url, checks)
    assert looked.passed and not second.passed and second.passed_on_left_data


async def test_a_right_app_with_a_page_that_answers_late_passes_as_before(notes: SimpleNamespace) -> None:
    """Two checks miss a button that is only slow to come. The page between them was busy and stored nothing, and says so."""
    opens = _of("/slow", {"action": "click", "target": {"role": "button", "name": "Open"}}, expect=_heading("Ready"))
    notes.loads = -2  # not ready for the first three loads
    checks = [("opens", opens), ("opens-too", opens), ("looks", LOOKS), ("other", _of("/", expect=_heading("Bye")))]
    _first, second, looked, _other = await _BusyAtTheEnd(notes, 500, saves=False).run(notes.url, checks)
    assert looked.passed and second.passed and second.flaky


async def test_where_the_data_is_put_back_a_pass_is_flaky_as_before(notes: SimpleNamespace) -> None:
    async def put_back(*_: Any) -> None:
        return None

    checks = [("slow", _of("/slow", expect=_heading("Ready"))), ("adds", ADDS)]
    slow, _added = await _Counting(stays=False).run(notes.url, checks, before_each=put_back)
    assert slow.passed and slow.flaky


async def test_a_check_with_data_of_its_own_is_judged_on_that_data(notes: SimpleNamespace) -> None:
    async def put_back(data: str | None = None) -> None:
        notes.rows = 1 if data == "one-row" and notes.asked.count("/list") else notes.rows

    own = EDITS.model_copy(update={"data": "one-row"})
    runner = _Counting()
    edited, _added = await runner.run(notes.url, [("edits", own), ("adds", ADDS)], before_each=put_back)
    assert edited.passed and edited.flaky and not edited.passed_on_left_data
    assert runner.runs == ["edits", "adds", "edits"]  # and in the order of before: no other check changes what it begins with


OTHER = ("other", _of("/", expect=_heading("Bye")))  # fails in its own way, so checks that miss one target are replayed all the same


@pytest.mark.parametrize("at", [1, 2], ids=["its first replay", "its second replay"])
async def test_the_data_another_check_begins_with_is_a_change_like_a_row_it_stores(notes: SimpleNamespace, at: int) -> None:
    """A command of `[app.data]` runs before each replay of its check, so also between the two of a check that waits."""
    given: list[str] = []

    async def put_back(data: str | None = None) -> None:
        if data is not None:
            given.append(data)
            notes.rows = 1 if len(given) == at else 0

    own = ("own", (EDITS if at == 2 else LISTS).model_copy(update={"data": "one-row"}))
    plain = [("edits", EDITS), ("edits-too", EDITS)]
    checks = [own, plain[0], OTHER] if at == 2 else [*plain, own, OTHER]
    results = {r.criterion_id: r for r in await _Counting().run(notes.url, checks, before_each=put_back)}

    waited = results["edits" if at == 2 else "edits-too"]
    assert results["own"].passed and notes.rows == 1 and not any(r.wrote for r in results.values())
    assert not waited.passed and waited.passed_on_left_data


async def test_what_either_replay_stored_was_stored_by_the_check(notes: SimpleNamespace) -> None:
    class _Scripted(_Counting):
        saw = {"first": [(False, True), (True, False)], "last": [(False, False), (True, True)], "neither": [(False, False), (True, False)]}

        async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
            passed, wrote = self.saw[criterion_id][self.runs.count(criterion_id)]
            self.runs.append(criterion_id)
            return CheckResult(criterion_id=criterion_id, passed=passed, wrote=wrote)

    results = await _Scripted().run(notes.url, [(name, LOOKS) for name in _Scripted.saw])
    assert [(r.passed, r.wrote) for r in results] == [(True, True), (True, True), (True, False)]


@pytest.mark.parametrize("before", [True, False], ids=["a save before the look", "only the look"])
async def test_what_a_look_holds_back_is_no_save_and_what_came_before_it_is(notes: SimpleNamespace, before: bool) -> None:
    """`on_judged` holds a save of the page back while it is looked at (look/measure.py): that request never ends."""
    held: list[str] = []

    async def look(_cid: str, _check: Check, page: Any, _folder: Any) -> None:
        async def hold(route: Any) -> None:
            held.append(route.request.method)

        await page.route("**/rows", hold)
        await page.evaluate("() => { fetch('/rows', { method: 'POST' }) }")
        for _ in range(200):
            if held:
                return
            await asyncio.sleep(0.01)

    runner = _Counting()
    runner.on_judged = look
    [looked] = await runner.run(notes.url, [("looks", ADDS if before else LOOKS)])
    assert looked.passed and held == ["POST"] and notes.rows == before
    assert looked.wrote is before


async def test_checks_that_miss_the_same_target_still_cost_one_extra_replay(notes: SimpleNamespace) -> None:
    """#261: thirteen checks that miss one button. Only the first is replayed at once."""
    runner = _Counting()
    absent = _of("/", {"action": "click", "target": {"role": "button", "name": "Export"}}, expect=_heading("Add"))
    results = await runner.run(notes.url, [(f"exports-{n}", absent) for n in range(4)])
    assert not any(r.passed for r in results) and len(runner.runs) == 5


@pytest.mark.parametrize("stores", [False, True], ids=["a query", "a mutation"])
async def test_a_page_that_reads_over_graphql_stores_nothing(notes: SimpleNamespace, stores: bool) -> None:
    [seen] = await _Counting().run(notes.url, [("graph", _of("/graph-saves" if stores else "/graph-reads", expect=_heading("Ready")))])
    assert seen.passed and seen.wrote is stores


async def test_a_check_that_opened_no_page_has_stored_nothing(notes: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTEXER_TEST_NOT_SET", raising=False)
    types = _of("/", {"action": "fill", "target": {"css": "input"}, "value": "${CONTEXER_TEST_NOT_SET}"}, expect=_heading("Add"))
    [result] = await _Counting().run(notes.url, [("types", types)])
    assert "secret(s) not set" in (result.failed_step or "") and notes.asked == [] and not result.wrote


async def test_a_request_step_that_stores_a_row_counts_as_one(notes: SimpleNamespace) -> None:
    posts = Check.model_validate({"steps": [{"action": "request", "value": "POST /rows"}], "expect": [{"kind": "status", "equals": "200"}]})
    [posted] = await _Counting().run(notes.url, [("posts", posts)])
    assert posted.passed and posted.wrote


@pytest.mark.parametrize(
    ("method", "url", "kind", "stores"),
    [
        ("GET", "http://localhost/rows", "fetch", False),
        ("GET", "http://localhost/rows/1/delete", "document", False),  # it may well delete: a limit, said in docs/usage.md
        ("GET", "ws://localhost/live", "websocket", False),  # nor is what goes over a socket seen
        ("OPTIONS", "http://localhost/rows", "fetch", False),
        ("POST", "http://localhost/rows", "fetch", True),
        ("DELETE", "https://abc.supabase.co/rest/v1/rows", "fetch", True),  # a hosted database is where many apps save
        ("POST", "http://localhost/", "document", True),
        ("POST", "https://stats.example.com/hit", "ping", False),
        ("POST", "http://localhost:3000/__nextjs_original-stack-frames", "fetch", False),
    ],
)
def test_what_can_have_stored_something(method: str, url: str, kind: str, stores: bool) -> None:
    from contexer.observer.network import may_store

    assert may_store(method, url, kind) is stores


@pytest.mark.parametrize(
    ("body", "stores"),
    [
        (json.dumps({"query": "query Notes { notes { id } }", "variables": {}}), False),
        (json.dumps({"query": "{ notes { id } }"}), False),
        (json.dumps({"query": "# what the list shows\n\n  fragment Row on Note { id }\nquery { notes { ...Row } }"}), False),
        (json.dumps([{"query": "{ notes { id } }"}, {"query": "query { me { id } }"}]), False),
        (json.dumps({"query": "mutation { add(text: \"x\") { id } }"}), True),
        (json.dumps({"query": "query A { notes { id } }\nmutation B { add { id } }", "operationName": "A"}), True),
        (json.dumps({"query": 'query { find(text: "#") { id } } mutation { add { id } }'}), True),
        (json.dumps([{"query": "{ notes { id } }"}, {"query": "mutation { add { id } }"}]), True),
        (json.dumps({"operationName": "Notes", "extensions": {"persistedQuery": {"version": 1, "sha256Hash": "ab"}}}), True),
        (json.dumps({"query": None, "operationName": "Notes"}), True),
        (json.dumps({"query": "shoes"}), True),  # a search that is kept, or anything else: nothing says it only reads
        (json.dumps({"query": "INSERT INTO notes VALUES ('{}')"}), True),
        (json.dumps({"query": "query shoes"}), True),
        ("query { notes { id } }", True),
        (json.dumps([]), True),
        pytest.param("[" * 100_000, True, id="nested without end"),
        pytest.param(b"\xff\xfe{", True, id="not text"),
        ("", True),
        (None, True),
    ],
)
def test_a_graphql_query_only_reads_when_its_text_says_so(body: str | bytes | None, stores: bool) -> None:
    from contexer.observer.network import may_store

    sent = body.encode() if isinstance(body, str) else body
    assert may_store("POST", "http://localhost/graphql", "fetch", sent) is stores


async def test_what_a_result_says_of_a_check_that_never_met_the_app(notes: SimpleNamespace) -> None:
    """A server that is not up, or a check that could not start, says nothing of the data. A page that crashed on it does."""
    runner = CheckRunner(action_timeout=0.5, replay_failed=False)
    signed_in = _of("/", expect=_heading("Add"), login=True)
    absent = _of("/", {"action": "click", "target": {"role": "button", "name": "Edit"}}, expect=_heading("Add"))
    crash = _of("/list", expect=_heading("Notes"))
    never, missed, crashed = await runner.run(notes.url, [("signed-in", signed_in), ("absent", absent), ("crash", crash)])
    assert never.met_no_app() and not missed.met_no_app() and not crashed.met_no_app()

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{free.getsockname()[1]}/"
    [refused] = await runner.run(closed, [("absent", absent)])
    assert refused.met_no_app(), refused.failed_step
    assert CheckResult(criterion_id="c", passed=False, failed_step="browser launch (no room)", no_browser="It did not start.").met_no_app()
    for told in ("(Timeout 15000ms exceeded.)", "(Page.goto: net::ERR_EMPTY_RESPONSE at http://localhost/)"):  # it may have crashed on the data
        assert not CheckResult(criterion_id="c", passed=False, failed_step=f"navigation to http://localhost/ {told}").met_no_app()


# -- which projects the rule is for ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "reset", "stays"),
    [("static", None, False), ("dev", None, True), ("external", None, True), ("dev", "npm run reset", False)],
)
async def test_the_session_tells_the_runner_whether_data_stays(tmp_path: Path, kind: Any, reset: str | None, stays: bool) -> None:
    from contexer.gate.session import data_stays

    class _Asked(CheckRunner):
        async def run(self, *_: Any, **__: Any) -> list[CheckResult]:
            return [CheckResult(criterion_id="greets", passed=True)]

    project, contract, _earlier = _project(tmp_path)
    runner = _Asked()
    session = VerificationSession(project, RunDir.create(project), verifier=Verifier(llm_provider=None, runner=runner))
    session.reset = reset
    app = RunningApp(url="http://127.0.0.1:9", kind=kind)
    await session.verify(app, [contract])
    assert runner.data_stays is stays and data_stays(app, reset) is stays


# -- whole runs ----------------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


class _Storing(_HttpRunner):
    """The runner without a browser, where the checks of ``stores`` send something that can store a row ("adds", or "adds:2" for
    its second ask), and the asks of ``left`` are those whose second replay the runner itself did not count. An ask of
    ``missing`` ends at a button the page does not have, and one of ``refused`` meets a server that is not up."""

    stores: set[str] = set()
    left: set[str] = set()
    missing: set[str] = set()
    refused: set[str] = set()

    async def run(self, url: str, checks: Any, *args: Any, **kwargs: Any) -> list[CheckResult]:
        self.checks = dict(checks)
        return await super().run(url, checks, *args, **kwargs)

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        seen.got_to = 1  # it met the app's page
        ask = f"{cid}:{type(self).asked.count(cid)}"
        if ask in type(self).missing:
            said = "step 1 'click button \"Edit\"' (not found)"
            seen = CheckResult(criterion_id=cid, passed=False, blocked=True, failed_step=said, missing_target='button "Edit"', got_to=1)
        if ask in type(self).refused:
            seen = CheckResult(criterion_id=cid, passed=False, failed_step=f"navigation to {url} (Page.goto: net::ERR_CONNECTION_REFUSED at {url})")
        seen.wrote = bool({cid, ask} & type(self).stores)
        self._say_what_was_left(cid, self.checks[cid], seen)  # so what a person is told is there, and is in no prompt (#537)
        if ask in type(self).left:
            seen.not_counted()
        return seen


async def _go(
    root: Path,
    turns: list[dict[str, str | None]],
    *,
    stores: set[str],
    failing: set[str] | None = None,
    limited: set[str] | None = None,
    left: set[str] | None = None,
    missing: set[str] | None = None,
    refused: set[str] | None = None,
    second: list[dict[str, str | None]] | None = None,
    model: Any = None,
    order: tuple[str, ...] = ("greets", "adds"),
    extra: str = "",
    rounds: int = 1,
    keeps: str = "new",
    ignored: str = "",
    adds_last: bool = False,
) -> SimpleNamespace:
    """``adds_last``: the check that adds is one of an earlier contract, and runs after "keeps". ``second``: the turns of a second
    coding model, which is due after one repair that did not help."""
    project, _new, earlier = _project(root, extra)
    store = ContractStore(project)
    contract: Contract = _contract(store, NEW, "greets") if adds_last else _contract(store, NEW, *order)
    others = [earlier, _contract(store, "later", "adds")] if adds_last else [earlier]
    if ignored:
        (project / ".gitignore").write_text(ignored, encoding="utf-8")
    (project / "adds.txt").write_text("new", encoding="utf-8")
    (project / "keeps.txt").write_text(keeps, encoding="utf-8")
    asks = {"limited": limited, "failing": failing, "left": left, "missing": missing, "refused": refused}
    named = {"asked": [], "stores": stores, **{what: which or set() for what, which in asks.items()}}
    runner = type("_Runner", (_Storing,), named)
    events: list[str] = []
    agent, stronger = ScriptedAgent(turns), ScriptedAgent(second or [])
    settings = RunSettings(max_repair_rounds=rounds, review=False, **({"escalate_after": 1} if second is not None else {}))
    controller = GraphController(
        project,
        agent,
        settings,
        runner=runner(),
        model=model,
        on_event=lambda _kind, message: events.append(message),
        escalation=stronger if second is not None else None,
    )
    outcome = await controller.run(contract, others)
    return SimpleNamespace(outcome=outcome, said=events, prompts=agent.prompts, second=stronger.prompts)


# Both replays of the check in attempt 1 fail, whatever the app says; it passes in attempt 2.
FAILS_FIRST = {"greets:1", "greets:2"}
NOTHING_CHANGED: list[dict[str, str | None]] = [{"greets.txt": "new"}, {}]


async def test_a_pass_after_a_turn_that_changed_nothing_does_not_count_on_what_was_stored_since(tmp_path: Path) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, failing=FAILS_FIRST)

    assert ran.outcome.terminal != "succeeded", ran.outcome.reason
    second = _result(ran.outcome, 2)
    held = _check(second, GREETS)
    assert not held.passed and held.passed_on_left_data and held.outcomes[0].actual == "HTTP 500"
    assert BY_OTHERS in held.other_line() and second.decision.flaky == []
    assert [m for m in ran.said if GREETS in m and "[app] reset" in m]
    # The person is told what to set. The coding agent, which reads the reasons, is not told to change contexer.toml.
    assert [c for c in second.decision.caveats if "[app] reset" in c]
    assert not [r for r in second.decision.reasons if "contexer.toml" in r]


@pytest.mark.parametrize(
    ("stores", "extra"),
    [(set(), ""), ({"adds:2"}, ""), ({"adds"}, "reset = 'exit 0'\n")],
    ids=["nothing was stored", "stored only after it had passed", "a reset"],
)
async def test_it_is_flaky_as_before_when_no_data_can_have_made_it_pass(tmp_path: Path, stores: set[str], extra: str) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores=stores, failing=FAILS_FIRST, extra=extra)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _result(ran.outcome, 2).decision.flaky == [GREETS]
    assert not [c for c in ran.outcome.caveats if "[app] reset" in c]


async def test_what_the_check_itself_stored_in_an_earlier_attempt_keeps_it_flaky(tmp_path: Path) -> None:
    """The same line as in the runner. The run still says what data the attempt began with, which costs nobody a repair."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"greets"}, failing=FAILS_FIRST)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _result(ran.outcome, 2).decision.flaky == [GREETS]
    assert [c for c in ran.outcome.caveats if "[app] reset" in c and "attempt 2" in c]


async def test_a_check_that_was_not_replayed_stored_nothing(tmp_path: Path) -> None:
    """One that failed before the first turn is not replayed in an attempt: its row is the baseline's, and so is what it stored."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"keeps"}, failing=FAILS_FIRST, keeps="old")

    assert not _check(_result(ran.outcome, 1), f"{EARLIER}/keeps").wrote  # after the last attempt it is replayed once, and stores
    assert _result(ran.outcome, 2).decision.flaky == [GREETS]


async def test_a_pass_on_the_second_try_counts_no_more_than_a_clean_one(tmp_path: Path) -> None:
    """It fails once more in attempt 2 and then passes: a shakier pass on the same data that is not counted for a clean one."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, failing={*FAILS_FIRST, "greets:3"})

    second = _result(ran.outcome, 2)
    assert ran.outcome.terminal != "succeeded" and second.decision.flaky == []
    assert not _check(second, GREETS).passed and _check(second, GREETS).passed_on_left_data


async def test_what_was_stored_in_an_attempt_that_was_undone_is_there_as_well(tmp_path: Path) -> None:
    """Attempt 2 broke a check and its files were put back to those of attempt 1. What it stored was not."""
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {"greets.txt": "wrong", "keeps.txt": "old"}, {}]
    ran = await _go(tmp_path, turns, stores={"adds:2"}, failing=FAILS_FIRST, rounds=2)

    assert ran.outcome.attempts[1].reverted_to == 1
    third = _check(_result(ran.outcome, 3), GREETS)
    assert ran.outcome.terminal != "succeeded" and not third.passed and third.passed_on_left_data


@pytest.mark.parametrize("changed", [".env", "dev.db"])
async def test_a_name_an_undone_attempt_added_may_have_mended_it_and_rows_it_stored_may_not(tmp_path: Path, changed: str) -> None:
    """Its files were put back, and a name in ``.env`` was not: a right app stayed failed. Rows are what hides a crash on empty data."""
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {"greets.txt": "wrong", "keeps.txt": "old", changed: "NAME=1"}, {}]
    ran = await _go(tmp_path, turns, stores={"adds:2"}, failing=FAILS_FIRST, rounds=2, ignored=f"{changed}\n")

    assert ran.outcome.attempts[1].reverted_to == 1 and ran.outcome.attempts[1].outside_changes == [changed]
    third = _check(_result(ran.outcome, 3), GREETS)
    if changed == ".env":
        assert ran.outcome.terminal == "succeeded" and third.passed and not third.flaky, ran.outcome.reason
    else:
        assert ran.outcome.terminal != "succeeded" and not third.passed and third.passed_on_left_data


async def test_a_check_the_app_had_stopped_is_not_put_back_as_failed(tmp_path: Path) -> None:
    """A 429 in attempt 1 says nothing of the check, so its pass in attempt 2 is the first there is."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, limited={"greets:1"}, failing={"adds:1", "adds:2"})
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _check(_result(ran.outcome, 2), GREETS).passed and "failed at first" not in ran.outcome.reason


@pytest.mark.parametrize("missing", [FAILS_FIRST, {*FAILS_FIRST, "greets:3"}], ids=["it passes at once", "it passes on the second try"])
async def test_a_crash_that_is_seen_as_a_button_that_is_not_there_is_held_as_well(tmp_path: Path, missing: set[str]) -> None:
    """The script of a list ends on no rows, so its "Edit" is missing: a step that could not act is no "refuted" check."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, missing=missing)

    assert ran.outcome.terminal == "needs_human" and GREETS in ran.outcome.reason, ran.outcome.reason
    assert "set [app] reset in contexer.toml" in ran.outcome.reason and _check(_result(ran.outcome, 2), GREETS).passed_on_left_data


@pytest.mark.parametrize(
    ("stores", "missing", "refused"), [(set(), FAILS_FIRST, set()), ({"adds"}, set(), FAILS_FIRST)], ids=["nobody saved", "no server answered"]
)
async def test_a_button_that_was_missing_once_is_flaky_when_no_data_can_have_brought_it(
    tmp_path: Path, stores: set[str], missing: set[str], refused: set[str]
) -> None:
    """A check that met a server that was not up never looked at the data."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores=stores, missing=missing, refused=refused)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _result(ran.outcome, 2).decision.flaky == [GREETS]


@pytest.mark.parametrize("stores", ["adds", "adds:2"], ids=["in both attempts", "in attempt 2, before that replay"])
async def test_a_429_in_between_does_not_hide_that_the_check_had_failed(tmp_path: Path, stores: str) -> None:
    """Attempt 2 meets the app's rate limit, and the check passes when it is replayed after the others."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={stores}, failing=FAILS_FIRST, limited={"greets:3"})

    second = _check(_result(ran.outcome, 2), GREETS)
    assert ran.outcome.terminal == "needs_human" and "set [app] reset in contexer.toml" in ran.outcome.reason, ran.outcome.reason
    assert not second.passed and second.passed_on_left_data
    assert not [m for m in ran.said if "now passing" in m]


async def test_a_429_in_between_leaves_it_flaky_when_nobody_saved(tmp_path: Path) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"greets"}, failing=FAILS_FIRST, limited={"greets:3"})
    assert ran.outcome.terminal == "succeeded" and _result(ran.outcome, 2).decision.flaky == [GREETS], ran.outcome.reason


async def test_a_429_of_a_check_that_never_failed_is_no_failure(tmp_path: Path) -> None:
    """Another check failed in attempt 1. This one passed there, so what the replay after its 429 shows is all there is."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, limited={"greets:2"}, failing={"adds:1", "adds:2"})
    assert ran.outcome.terminal == "succeeded" and _result(ran.outcome, 2).decision.flaky == [f"{NEW}/adds"], ran.outcome.reason


async def test_what_a_check_stores_when_it_is_replayed_after_a_429_is_no_doubt_of_a_pass_before_it(tmp_path: Path) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds:3"}, failing=FAILS_FIRST, limited={"adds:2"})
    assert ran.outcome.terminal == "succeeded" and _result(ran.outcome, 2).decision.flaky == [GREETS], ran.outcome.reason


async def test_a_check_the_app_stopped_in_both_attempts_did_not_fail(tmp_path: Path) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, limited={"greets:1", "greets:2"}, failing={"adds:1", "adds:2"})
    assert ran.outcome.terminal == "succeeded" and _check(_result(ran.outcome, 2), GREETS).passed, ran.outcome.reason


async def test_what_a_check_stored_in_the_attempt_before_is_not_said_of_this_one(tmp_path: Path) -> None:
    """The row of a refused pass is that of the attempt it failed in. A check that fails now and passes later is not held for it."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds", "greets:2"}, failing=FAILS_FIRST)
    assert _check(_result(ran.outcome, 1), GREETS).wrote and _check(_result(ran.outcome, 2), GREETS).passed_on_left_data
    assert not _check(_result(ran.outcome, 2), GREETS).wrote


async def test_what_a_check_stored_before_it_was_replayed_again_is_stored_still(tmp_path: Path) -> None:
    """ "keeps" stores a row and fails, and passes when it is replayed: its new row is of a replay that stored nothing."""
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"keeps:3"}, failing={*FAILS_FIRST, *KEEPS_FAILS})

    assert _check(_result(ran.outcome, 1), KEEPS).flaky
    assert ran.outcome.terminal == "needs_human" and _check(_result(ran.outcome, 2), GREETS).passed_on_left_data, ran.outcome.reason


async def test_a_pass_after_a_turn_that_changed_a_local_database_is_flaky_as_before(tmp_path: Path) -> None:
    """That may be a migration, and so a fix: the person is told of the database, and the check is not put back."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {"dev.db": "a row"}], stores={"adds"}, failing=FAILS_FIRST, ignored="*.db\n")
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _result(ran.outcome, 2).decision.flaky == [GREETS] and "dev.db" in ran.outcome.reason


# A database that is known by its bytes, and its log with rows the app wrote. Git ignores the log.
_STORE, _ITS_LOG = {"store.db3": "SQLite format 3\0" + "\0" * 100}, {"store.db3-journal": "\0" * 512}


async def test_rows_in_the_log_of_a_database_are_no_repair_either(tmp_path: Path) -> None:
    """The log is named since #390. The app writes it by itself, like the database, so the pass stays flaky."""
    ran = await _go(tmp_path, [{"greets.txt": "new", **_STORE}, {**_ITS_LOG}], stores={"adds"}, failing=FAILS_FIRST, ignored="*-journal\n")
    assert ran.outcome.attempts[1].outside_changes == [*_ITS_LOG]
    assert _result(ran.outcome, 2).decision.flaky == [GREETS] and "store.db3" in ran.outcome.reason, ran.outcome.reason


async def test_rows_an_undone_attempt_left_in_such_a_log_excuse_no_crash(tmp_path: Path) -> None:
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", **_STORE}, {"greets.txt": "wrong", "keeps.txt": "old", **_ITS_LOG}, {}]
    ran = await _go(tmp_path, turns, stores={"adds:2"}, failing=FAILS_FIRST, rounds=2, ignored="*-journal\n")
    assert ran.outcome.attempts[1].reverted_to == 1 and ran.outcome.attempts[1].outside_changes == [*_ITS_LOG]
    third = _check(_result(ran.outcome, 3), GREETS)
    assert ran.outcome.terminal != "succeeded" and not third.passed and third.passed_on_left_data


KEEPS = f"{EARLIER}/keeps"
KEEPS_FAILS = {"keeps:2", "keeps:3"}  # in attempt 1; the first ask is the one before the first turn


@pytest.mark.parametrize(
    ("stores", "counts"), [(set(), True), ({"keeps"}, True), ({"greets"}, True), ({"adds"}, False)], ids=["nobody", "itself", "one before it", "one after it"]
)
async def test_an_earlier_check_that_failed_once_counts_when_no_other_stored_anything_since(tmp_path: Path, stores: set[str], counts: bool) -> None:
    """A stall of a right app cost a repair and a revert, and was said to have passed on data that nobody had left."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}], stores=stores, failing=KEEPS_FAILS, adds_last=True)

    kept, first = _check(_result(ran.outcome, 1), KEEPS), _result(ran.outcome, 1)
    assert (kept.passed, kept.flaky, kept.passed_on_left_data) == (counts, counts, not counts)
    assert first.decision.flaky == ([KEEPS] if counts else [])
    assert bool([m for m in ran.said if BY_OTHERS in m]) is not counts
    if counts:
        assert ran.outcome.terminal == "succeeded" and len(ran.prompts) == 1, ran.outcome.reason


async def test_a_check_before_it_that_was_replayed_twice_may_have_stored_something_after_it(tmp_path: Path) -> None:
    """The second replay of a check that missed its target can come after every other check has run."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}], stores={"adds:2"}, failing={*KEEPS_FAILS, "adds:1"})

    kept = _check(_result(ran.outcome, 1), KEEPS)
    assert not kept.passed and kept.passed_on_left_data


async def test_what_a_passing_check_stored_when_every_check_was_replayed_counts_as_well(tmp_path: Path) -> None:
    """ "adds" is before "greets" and passed. It ran again to prove "keeps", which passes alone, and then the Diagnoser's reading has
    "greets" replayed: on two rows, where it had failed on one."""
    no_cause = submit(
        evidence=[{"file": "greets.txt", "line": 1, "quote": "new"}], found="not_in_code", cause="None.", files=["greets.txt"], instruction="Nothing."
    )
    model = AgentScript(diagnoser=[calls(("read_file", {"path": "greets.txt"})), no_cause] * 3)
    failing = {"greets:1", "greets:2", "greets:3", *KEEPS_FAILS}
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}], stores={"adds"}, failing=failing, model=model, order=("adds", "greets"))

    first = _result(ran.outcome, 1)
    assert _check(first, KEEPS).flaky and _check(first, GREETS).passed_on_left_data
    assert not _check(first, GREETS).passed


async def test_a_check_carried_from_before_the_first_turn_did_not_pass_on_what_was_left(tmp_path: Path) -> None:
    """It fails and is not proven: "its pass may rest on it" was said of a check that had none."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}], stores={"adds"}, keeps="old", left={"keeps:1", "keeps:2"})

    assert ran.outcome.terminal == "succeeded" and "already failing" in ran.outcome.reason
    assert not [c for c in ran.outcome.caveats if "[app] reset" in c]
    assert not [m for m in ran.said if KEEPS in m and "on a later replay" in m]


# -- an attempt in between in which the check did not run (#573) -----------------------------------------------------------------

# In attempt 2 the app answers "greets" with 429. "adds" fails in attempts 1 and 2, twice in each, so the run goes on.
ALL_OF_2 = {"greets:3"}
ADDS_FAILS = {"adds:1", "adds:2", "adds:3", "adds:4"}


async def _stopped_in_between(root: Path, turns: list[dict[str, str | None]], stores: set[str], **more: Any) -> SimpleNamespace:
    failing = {*FAILS_FIRST, *ADDS_FAILS, *more.pop("failing", set())}
    return await _go(root, turns, stores=stores, failing=failing, limited=more.pop("limited", ALL_OF_2), rounds=3, **more)


@pytest.mark.parametrize("stores", ["adds:2", "adds:4", "adds"], ids=["in attempt 1", "in attempt 2", "in each"])
async def test_an_attempt_the_app_stopped_throughout_does_not_hide_the_crash_before_it(tmp_path: Path, stores: str) -> None:
    ran = await _stopped_in_between(tmp_path, [{"greets.txt": "new"}, {}, {}], {stores})

    assert _check(_result(ran.outcome, 2), GREETS).limited and ran.outcome.attempts[1].reverted_to is None
    third = _result(ran.outcome, 3)
    held = _check(third, GREETS)
    assert not held.passed and held.passed_on_left_data and held.outcomes[0].actual == "HTTP 500"
    assert GREETS not in third.decision.flaky
    assert ran.outcome.terminal == "needs_human" and "set [app] reset in contexer.toml" in ran.outcome.reason, ran.outcome.reason
    assert "[app] reset" not in json.dumps(ran.prompts)


async def test_two_attempts_the_app_stopped_hide_it_no_more_than_one(tmp_path: Path) -> None:
    limited = {*ALL_OF_2, "greets:4"}
    ran = await _stopped_in_between(tmp_path, [{"greets.txt": "new"}, {}, {}, {}], {"adds:2"}, limited=limited, failing={"adds:5", "adds:6"})

    assert _check(_result(ran.outcome, 3), GREETS).limited
    assert ran.outcome.terminal == "needs_human" and _check(_result(ran.outcome, 4), GREETS).passed_on_left_data, ran.outcome.reason


@pytest.mark.parametrize("mended_in", [2, 3])
async def test_a_turn_in_between_that_changed_a_file_may_have_mended_it(tmp_path: Path, mended_in: int) -> None:
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {}, {}]
    turns[mended_in - 1] = {"greets.txt": "new\n"}
    ran = await _stopped_in_between(tmp_path, turns, {"adds"})

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _check(_result(ran.outcome, 3), GREETS).passed


async def test_a_local_database_that_changed_while_the_app_stopped_the_check_may_be_what_mended_it(tmp_path: Path) -> None:
    ran = await _stopped_in_between(tmp_path, [{"greets.txt": "new"}, {"dev.db": "a row"}, {}], {"adds"}, ignored="*.db\n")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert GREETS in _result(ran.outcome, 3).decision.flaky
    assert "failed in attempt 1" in _check(_result(ran.outcome, 3), GREETS).flaky_line()
    assert [m for m in ran.said if GREETS in m and "dev.db" in m]


@pytest.mark.parametrize(("stores", "extra"), [(set(), ""), ({"greets:1", "greets:3"}, ""), ({"adds"}, "reset = 'exit 0'\n")], ids=["nobody saved", "only itself", "a reset"])
async def test_a_slow_page_the_app_then_stopped_is_flaky_when_no_data_can_have_made_it_pass(tmp_path: Path, stores: set[str], extra: str) -> None:
    ran = await _stopped_in_between(tmp_path, [{"greets.txt": "new"}, {}, {}], stores, extra=extra)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert "failed in attempt 1" in _check(_result(ran.outcome, 3), GREETS).flaky_line()


async def test_the_last_time_the_check_ran_is_what_counts(tmp_path: Path) -> None:
    """It failed in attempt 1 and passed in attempt 2, when nobody had saved. What was saved in attempt 3, where the app stopped it,
    takes nothing of that away."""
    failing = {*FAILS_FIRST, *ADDS_FAILS, "adds:5", "adds:6"}
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}, {}, {}], stores={"adds:6"}, failing=failing, limited={"greets:4"}, rounds=4)

    assert _check(_result(ran.outcome, 2), GREETS).passed and _check(_result(ran.outcome, 3), GREETS).limited
    assert _check(_result(ran.outcome, 4), GREETS).passed and GREETS not in _result(ran.outcome, 4).decision.flaky


def _ran(contract: Contract, passed: bool) -> RunResult:
    seen = CheckResult(criterion_id="greets", passed=passed, outcomes=[ExpectationOutcome(description="it greets", passed=passed, actual="old")])
    row = CriterionResult(criterion_id="greets", description="d", passed=passed, method="assertion", check_result=seen)
    ran = ContractOutcome(contract=contract, verification=VerificationResult(passed=passed, criteria_results=[row]))
    return RunResult(run_id="r", project_dir=".", started_at="", decision=GateDecision(outcome="pass" if passed else "fail"), contracts=[ran])


@pytest.mark.parametrize(
    ("corrected", "trouble", "second", "last"),
    [
        (False, [], "stopped", (1, [])),
        (True, [], "stopped", None),
        (True, ["GET /greets 500"], "stopped", (1, [])),
        (True, ["GET /greets 500"], "failed", (1, [])),
        (True, ["GET /greets 503 after 20.9 s"], "failed", None),
    ],
    ids=["the same check", "corrected", "corrected after a crash", "a crash, and then only the old expectation", "a stall"],
)
def test_a_check_that_was_corrected_answers_only_for_a_crash_the_old_one_met(
    tmp_path: Path, corrected: bool, trouble: list[str], second: str, last: Any
) -> None:
    """The app stopped the old check in attempt 2, or it failed there, and attempt 3 changed no file."""
    old = _contract(ContractStore(tmp_path), NEW, "greets")
    now = old.model_copy(deep=True)
    if corrected:
        assert now.criteria[0].check is not None
        now.criteria[0].check.expect[0].equals = "newer"
    crashed, stopped = _ran(old, False), _ran(old, False)
    seen = [ran.contracts[0].verification.criteria_results[0].check_result for ran in (crashed, stopped)]  # type: ignore[union-attr]
    assert seen[0] is not None and seen[1] is not None
    seen[0].server_trouble = trouble
    seen[1].rate_limited = ["GET /greets"] if second == "stopped" else []
    # As a run that goes on in another process reads them.
    results = {n: RunResult.model_validate_json(ran.model_dump_json()) for n, ran in {1: crashed, 2: stopped}.items()}
    ctx: Any = SimpleNamespace(contract=now, others=[], unbuilt=[], result=results.get)
    turn = AgentTurn(status="completed")
    attempts = [Attempt(n=n, kind="repair", fresh_session=False, agent=turn, snapshot="", outcome="fail", score=0) for n in (1, 2, 3)]
    state: Any = {"n": 3, "attempts": [a.model_dump(mode="json") for a in attempts]}

    assert replays._last_ran(ctx, state, GREETS) == last


def test_the_line_of_a_check_whose_pass_was_not_counted_names_the_setting() -> None:
    """For a person. What a coding agent is given of it never names contexer.toml."""
    held = CheckResult(criterion_id="lists", passed=False, outcomes=[ExpectationOutcome(description="a list", passed=False, actual="HTTP 500")])
    held.not_counted()
    assert "set [app] reset in contexer.toml" in held.left_data
    assert "[app] reset" not in held.summary() + held.failure_report()


# -- no turn is paid for that has nothing to repair --------------------------------------------------------------------------


async def test_a_run_whose_files_did_not_change_ends_when_only_such_a_pass_is_left(tmp_path: Path) -> None:
    """A right app that was slow once: three more turns were paid for. Attempt 1 is kept, and what is said is of attempt 2."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}, {}, {}], stores={"adds"}, failing=FAILS_FIRST, rounds=3)

    assert len(ran.prompts) == 2 and ran.outcome.terminal == "needs_human"
    assert ran.outcome.best_attempt == 1
    for said in (GREETS, "failed first and passed later", "on data that other checks may have changed", "set [app] reset in contexer.toml"):
        assert said in ran.outcome.reason, ran.outcome.reason
    assert "[app] reset" not in json.dumps(ran.prompts)


@pytest.mark.parametrize("mends", [True, False], ids=["it mends the page", "it finds nothing either"])
async def test_a_second_coding_model_that_was_set_has_its_turn_first(tmp_path: Path, mends: bool) -> None:
    """The crash is in the code, and the first model found nothing to change. A stronger one may."""
    second: list[dict[str, str | None]] = [{"greets.txt": "new\n"} if mends else {}, {}]
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}, {}], stores={"adds"}, failing=FAILS_FIRST, rounds=3, second=second)

    assert len(ran.second) == 1, ran.outcome.reason
    assert ran.outcome.terminal == ("succeeded" if mends else "needs_human")
    assert "[app] reset" not in json.dumps([*ran.prompts, *ran.second])


@pytest.mark.parametrize("limited", [set(), {"greets:3"}], ids=["passed at once", "passed after a 429"])
async def test_a_run_the_second_coding_model_passes_names_the_check_that_was_held(tmp_path: Path, limited: set[str]) -> None:
    second: list[dict[str, str | None]] = [{"greets.txt": "new\n"}]
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, failing=FAILS_FIRST, limited=limited, rounds=3, second=second)
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    [said] = [c for c in ran.outcome.caveats if "[app] reset" in c]
    assert GREETS in said and "earlier attempts had stored" not in said


@pytest.mark.parametrize("limited", [set(), {"greets:3"}], ids=["passed at once", "passed after a 429"])
async def test_a_pass_that_was_held_does_not_count_an_attempt_later_either(tmp_path: Path, limited: set[str]) -> None:
    """The row was stored in attempt 1 alone, as by a page that fills an empty store at its first visit. The turn of the second
    model changed nothing, and the pass after it was counted: no check had stored anything since the attempt before."""
    ran = await _go(tmp_path, [{"greets.txt": "new"}, {}, {}], stores={"adds:1"}, failing=FAILS_FIRST, limited=limited, rounds=3, second=[{}])
    assert len(ran.second) == 1, ran.outcome.reason
    assert ran.outcome.terminal == "needs_human" and "[app] reset" in ran.outcome.reason, ran.outcome.reason


async def test_a_second_coding_model_with_no_round_left_changes_nothing(tmp_path: Path) -> None:
    ran = await _go(tmp_path, NOTHING_CHANGED, stores={"adds"}, failing=FAILS_FIRST, second=[{"greets.txt": "new\n"}])
    assert not ran.second and ran.outcome.terminal == "needs_human" and "set [app] reset in contexer.toml" in ran.outcome.reason


@pytest.mark.parametrize(
    ("turns", "failing", "left"),
    [
        ([{"greets.txt": "new", "adds.txt": "wrong"}, {}, {"adds.txt": "new"}], FAILS_FIRST, set()),
        ([{"greets.txt": "new"}, {"notes.txt": "x"}, {"greets.txt": "new\n"}], {*FAILS_FIRST, "greets:3", "greets:4"}, {"greets:4"}),
    ],
    ids=["another check still fails", "the turn changed a file"],
)
async def test_a_run_goes_on_where_a_turn_may_still_repair_something(
    tmp_path: Path, turns: list[dict[str, str | None]], failing: set[str], left: set[str]
) -> None:
    ran = await _go(tmp_path, turns, stores={"adds"}, failing=failing, left=left, rounds=3)
    assert len(ran.prompts) == 3 and ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert "[app] reset" not in json.dumps(ran.prompts)


async def test_a_first_turn_that_changed_nothing_is_followed_by_one_that_is_told_what_failed(tmp_path: Path) -> None:
    ran = await _go(tmp_path, [{}, {"greets.txt": "new"}], stores={"adds"}, left={"greets:2"})
    assert len(ran.prompts) == 2 and ran.outcome.terminal == "succeeded", ran.outcome.reason


async def test_a_check_named_for_what_was_left_is_not_joined_by_the_line_about_all_of_them(tmp_path: Path) -> None:
    ran = await _go(tmp_path, REPAIRED, stores={"adds"}, left={"greets:2"})
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    [said] = [c for c in ran.outcome.caveats if "[app] reset" in c]
    assert GREETS in said and "earlier attempts had stored" not in said


REPAIRED: list[dict[str, str | None]] = [{"greets.txt": "wrong"}, {"greets.txt": "new"}]


async def test_a_run_that_passes_after_a_repair_says_what_data_its_checks_began_with(tmp_path: Path) -> None:
    """It is said and it decides nothing: the repair may well be right, and a person can tell."""
    ran = await _go(tmp_path, REPAIRED, stores={"adds"})

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    [said] = [c for c in ran.outcome.caveats if "[app] reset" in c]
    assert "attempt 2" in said and "earlier attempts had stored" in said


@pytest.mark.parametrize(
    ("turns", "stores", "extra"),
    [(REPAIRED, set(), ""), (REPAIRED, {"adds"}, "reset = 'exit 0'\n"), ([{"greets.txt": "new"}], {"adds"}, "")],
    ids=["nothing was stored", "a reset", "the first attempt passed"],
)
async def test_nothing_is_said_where_there_is_nothing_to_doubt(
    tmp_path: Path, turns: list[dict[str, str | None]], stores: set[str], extra: str
) -> None:
    ran = await _go(tmp_path, turns, stores=stores, extra=extra)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert not [c for c in ran.outcome.caveats if "[app] reset" in c]
    assert json.dumps(ran.prompts).count("[app] reset") == 0
