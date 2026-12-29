"""A right app that is slow once is not failed because its check is seen again at once (issue 366).

Where nothing puts the app's data back, a check that missed its target is replayed before another check can store something.
Tried on a data route that a dev server compiles at its first request (7 s): the first replay missed the button that comes with
the data, the second one began at once and met the same wait, and a right app failed that had passed as flaky before.

So the page of the first replay stays open until the app's own server has answered what it was asked, for at most 20 s in one
check and 60 s in a run. Where nothing is open the check is replayed at once.

A page can be late with nothing open: its body comes after the headers, it polls, or its data is on another host. So a check
that missed twice is replayed once more after all the others, as every such check was before, when none of them stored anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

# "Reports" asks for the data and shows a button once it has it; "Wait" asks for what never comes. "Body", "Poll" and "Far" are
# late with no request of the app's own server open. "Save" stores something.
PAGE = """<!doctype html><link rel="icon" href="data:,"><h1>Home</h1><p id="said"></p><div id="view"></div>
<button onclick="ask('/api/reports')">Reports</button><button onclick="ask('/api/never')">Wait</button>
<button onclick="ask('/api/body')">Body</button><button onclick="poll()">Poll</button>
<button onclick="ask('http://api.localhost:' + location.port + '/api/far')">Far</button>
<button onclick="fetch('/api/rows', {method: 'POST'}).then(() => says('saved'))">Save</button>
<script>
const says = (text) => { document.querySelector("#said").textContent = text; };
const show = () => { document.querySelector("#view").innerHTML = "<button onclick=\\"says('exported')\\">Export</button>"; };
const ask = (path) => fetch(path).then((answer) => answer.text()).then(show);
const poll = () => fetch("/api/status").then((answer) => answer.text()).then((said) => said === "ready" ? show() : setTimeout(poll, 200));
</script>
"""


@pytest.fixture
def app() -> Iterator[SimpleNamespace]:
    """An app whose `/api/reports` answers ``slow`` seconds after it was first asked, and at once from then on.

    What "Body", "Poll" and "Far" ask for is there once the app was opened ``opened`` times.
    """
    kept = SimpleNamespace(url="", slow=0.0, ready=None, asked=[], over=threading.Event(), opened=3, there=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        def _late(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Access-Control-Allow-Origin", "*")
            if self.path == "/api/far":
                kept.there.wait(30)
            self.end_headers()
            self.wfile.flush()
            if self.path == "/api/body":
                kept.there.wait(30)
            self.wfile.write(b"ready" if kept.there.is_set() else b"not yet")

        def do_POST(self) -> None:  # noqa: N802
            self.send_response(204)
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            kept.asked.append(self.path)
            if kept.asked.count("/") >= kept.opened:
                kept.there.set()
            if self.path in ("/api/body", "/api/status", "/api/far"):
                with contextlib.suppress(OSError):  # the page was closed
                    self._late()
                return
            if self.path == "/api/never":
                kept.over.wait(60)
            if self.path == "/api/reports":
                kept.ready = kept.ready or time.monotonic() + kept.slow
                kept.over.wait(max(0.0, kept.ready - time.monotonic()))
            raw = b"[]" if self.path.startswith("/api/") else PAGE.encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if self.path.startswith("/api/") else "text/html")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except OSError:  # the page was closed
                pass

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    kept.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield kept
    kept.over.set()
    kept.there.set()
    server.shutdown()
    server.server_close()


def _presses(*names: str, says: str = "exported", before: tuple[dict[str, Any], ...] = ()) -> Check:
    steps = [*before, *({"action": "click", "target": {"role": "button", "name": name}} for name in names)]
    return Check.model_validate({"steps": steps, "expect": [{"kind": "text", "target": {"css": "#said"}, "equals": says}]})


HOME = Check.model_validate({"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Home"}]})


class _Waiting(CheckRunner):
    """Notes which check was run when, and how long the runner waited for an answer before a replay."""

    def __init__(self, *, stays: bool = True) -> None:
        super().__init__(action_timeout=1.5, expect_timeout=1.0)
        self.data_stays = stays
        self.runs: list[str] = []

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
        self.runs.append(criterion_id)
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)

    def waited(self) -> float:
        return runner_module.ANSWER_WAITS - self.answers.left


@pytest.mark.parametrize("scale", [1.0, 1.2], ids=["as it is", "on a dev server"])
async def test_a_right_app_whose_data_comes_late_once_is_flaky_and_not_failed(app: SimpleNamespace, scale: float) -> None:
    app.slow = 8.0
    runner = _Waiting()
    exported, home = await runner.run(app.url, [("export", _presses("Reports", "Export")), ("home", HOME)], timeout_scale=scale)

    assert exported.passed and exported.flaky and 'button "Export"' in exported.first_failure
    assert home.passed and not home.flaky
    assert runner.runs == ["export", "export", "home"]  # still before another check can store something
    assert 0 < runner.waited() < 8.5


async def test_an_app_that_never_answers_costs_the_wait_once_for_each_check_and_stays_failed(
    app: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_module, "ANSWER_WAIT", 1.0)
    monkeypatch.setattr(runner_module, "ANSWER_WAITS", 2.5)
    runner = _Waiting()
    checks = [(name, _presses("Wait", name)) for name in ("One", "Two", "Three", "Four")]
    results = await runner.run(app.url, checks)

    assert not any(r.passed for r in results)
    assert runner.runs == ["One", "One", "Two", "Two", "Three", "Three", "Four", "Four", "One", "Two", "Three", "Four"]
    assert runner.waited() >= 2.5  # 1 s, 1 s, and what was left of the run's
    await runner.run(app.url, checks[:1])
    assert runner.waited() < 4.0  # the next replay of the same run has none left


@pytest.mark.parametrize(
    ("check", "replays"),
    [
        (_presses("Absent"), 3),
        (_presses("Wait", says="exported"), 2),
        (_presses("Absent", before=({"action": "click", "target": {"role": "button", "name": "Wait"}}, {"action": "goto", "value": "/"})), 3),
    ],
    ids=["nothing is open", "it found its target", "the page that asked was left"],
)
async def test_no_other_check_waits(app: SimpleNamespace, check: Check, replays: int) -> None:
    runner = _Waiting()
    [result] = await runner.run(app.url, [("absent", check)])
    assert not result.passed and runner.runs == ["absent"] * replays
    assert runner.waited() < 0.5


SAVES = _presses("Save", says="saved")


@pytest.mark.parametrize("late", ["Body", "Poll", "Far"])
@pytest.mark.parametrize("other", [HOME, SAVES], ids=["nothing was stored", "another check stored something"])
async def test_a_page_that_is_late_with_nothing_open_is_seen_once_more_after_the_others(app: SimpleNamespace, late: str, other: Check) -> None:
    """Such a pass is worth what it was: flaky. Once another check stored something it proves nothing, so no replay is made."""
    runner = _Waiting()
    exported, second = await runner.run(app.url, [("export", _presses(late, "Export")), ("other", other)])

    assert second.passed and runner.waited() < 0.5
    if other is SAVES:
        assert not exported.passed and runner.runs == ["export", "export", "other"]
        return
    assert exported.passed and exported.flaky and 'button "Export"' in exported.first_failure, exported.summary()
    assert "failed twice and then passed" in exported.flaky_line() and "the second passed" not in exported.summary()
    assert runner.runs == ["export", "export", "other", "export"]


async def test_what_a_check_stored_itself_does_not_cost_it_the_last_replay(app: SimpleNamespace) -> None:
    runner = _Waiting()
    exported, _ = await runner.run(app.url, [("export", _presses("Save", "Body", "Export")), ("home", HOME)])
    assert exported.passed and exported.flaky and exported.wrote, exported.summary()


async def test_a_button_that_is_not_there_costs_one_more_replay_and_stays_failed(app: SimpleNamespace) -> None:
    runner = _Waiting()
    absent, _ = await runner.run(app.url, [("absent", _presses("Absent")), ("home", HOME)])
    assert not absent.passed and absent.missing_target == 'button "Absent"' and not absent.other_line()
    assert runner.runs == ["absent", "absent", "home", "absent"]


async def test_a_target_that_two_checks_missed_is_looked_for_again_only_when_it_was_found_since(app: SimpleNamespace) -> None:
    """ "bye" fails for another reason, so the second check has its second replay. It finds the button, as the first one may."""
    app.opened = 5  # both checks have looked for it by then
    runner = _Waiting()
    fails = Check.model_validate({"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Bye"}]})
    one, two, bye = await runner.run(app.url, [("one", _presses("Body", "Export")), ("two", _presses("Body", "Export")), ("bye", fails)])
    assert one.flaky and two.flaky and not bye.passed
    assert runner.runs == ["one", "one", "two", "bye", "bye", "two", "one"]


def _missed(got_to: int = 1, **more: Any) -> CheckResult:
    said = f"step {got_to} 'click button \"Export\"' (not found)"
    return CheckResult(criterion_id="export", passed=False, blocked=True, failed_step=said, missing_target='button "Export"', got_to=got_to, **more)


async def _of_replays(app: SimpleNamespace, *replays: CheckResult, wait: float = 0) -> CheckResult:
    """What a check comes to whose replays end as ``replays``: that many are made, and no more."""
    made: list[CheckResult] = []

    class _Told(CheckRunner):
        async def _run_one(self, *_: Any, **__: Any) -> CheckResult:
            made.append(replays[len(made)] if len(made) < len(replays) else _missed())
            return made[-1]

    async def at_once(_seconds: float) -> None:
        pass

    runner = _Told(rate_limit_wait=wait)
    runner.sleep = at_once
    runner.data_stays = True
    [result] = await runner.run(app.url, [("export", _presses("Export"))])
    assert len(made) == len(replays)
    return result


async def test_the_last_replay_keeps_what_the_two_before_it_said(app: SimpleNamespace) -> None:
    """The server's error of the first is what the coding agent has to repair."""
    broke = "GET /api/rows answered 500 Internal Server Error"
    result = await _of_replays(app, _missed(server_trouble=[broke]), _missed(), _missed())
    assert not result.passed and broke in result.other_line()
    # A stall is left out, as in a run: a coding agent that is told of it repairs the stall (#353).
    stalled = _missed(server_trouble=["GET /api/rows no answer after 14 s"])
    stalled.failed_step = "step 1 'click button \"Export\"' (Timeout 1500ms exceeded)"
    result = await _of_replays(app, stalled, _missed(), _missed())
    assert not result.passed and result.failed_twice and result.other_line() == ""


async def test_a_check_that_found_its_target_once_has_no_third_replay(app: SimpleNamespace) -> None:
    """It is not the page that was late: one of the two replays got to what the check expects, and that was wrong."""
    said = ExpectationOutcome(description="said is exported", passed=False, actual="nothing")
    wrong = CheckResult(criterion_id="export", passed=False, outcomes=[said], got_to=3)
    for replays in ((_missed(), wrong), (wrong.model_copy(deep=True), _missed(got_to=4))):
        assert not (await _of_replays(app, *replays)).passed


async def test_a_rate_limit_in_the_last_replay_does_not_say_the_check_was_seen_once(app: SimpleNamespace) -> None:
    limited = CheckResult(criterion_id="export", passed=False, rate_limited=["GET / answered 429"])
    result = await _of_replays(app, _missed(), _missed(), limited)
    assert not result.passed and not result.limited and result.failed_twice
    assert result.once_line() == "" and result.missing_target == 'button "Export"'
    # In the second replay it ends there, as before: the app is not asked again, and the check was seen once.
    assert (await _of_replays(app, _missed(), limited)).once_line()


async def test_a_check_whose_second_replay_was_made_again_after_a_429_has_no_fourth(app: SimpleNamespace) -> None:
    """First, second and at most a third (#295), whichever of them is the result."""
    limited = CheckResult(criterion_id="export", passed=False, rate_limited=["GET / answered 429"], retry_after=1.0)
    for first in (_missed(), _missed(got_to=2)):
        result = await _of_replays(app, first, limited.model_copy(deep=True), _missed(), wait=30)
        assert not result.passed and result.missing_target and result.failed_twice


async def test_a_check_that_is_replayed_after_the_others_does_not_wait_for_an_answer(app: SimpleNamespace) -> None:
    """With the data put back it is replayed when every check has run once, as before: nothing is held up for it."""
    runner = _Waiting(stays=False)
    results = await runner.run(app.url, [("one", _presses("Wait", "One")), ("home", HOME)])
    assert [r.passed for r in results] == [False, True] and runner.runs == ["one", "home", "one"]
    assert runner.waited() == 0


async def test_a_check_that_waits_its_turn_or_is_not_replayed_does_not_wait_for_an_answer(app: SimpleNamespace) -> None:
    runner = _Waiting()
    await runner.run(app.url, [("one", _presses("Absent")), ("two", _presses("Wait", "Absent")), ("bye", _presses("Reports", says="bye"))])
    assert runner.runs == ["one", "one", "two", "bye", "bye", "two"] and runner.waited() < 0.5  # "two" missed what "one" had missed
    once = _Waiting()
    once.replay_failed = False
    await once.run(app.url, [("one", _presses("Wait", "One"))])
    assert once.runs == ["one"] and once.waited() == 0


def test_only_the_apps_own_server_and_the_page_as_it_is_open_now_are_waited_for() -> None:
    from contexer.observer.network import Unanswered

    heard: dict[str, Any] = {}
    page: Any = SimpleNamespace(on=lambda event, does: heard.__setitem__(event, does), main_frame="main")
    now = [0.0]
    open_requests = Unanswered(page, clock=lambda: now[0])

    class _Request:
        def __init__(self, url: str, kind: str) -> None:
            self.url, self.resource_type, self.method, self.frame = url, kind, "GET", "main"

    def asks(url: str, kind: str = "fetch") -> Any:
        now[0] += 1
        request = _Request(url, kind)
        heard["request"](request)
        return request

    def owed() -> bool:
        return open_requests.owed("http://localhost:3000/")

    asks("https://db.example.com/rows")
    asks("http://localhost:3000/live", "eventsource")
    assert not owed()
    of_the_api = asks("http://127.0.0.1:8000/rows")  # its API on another port is the app's own server too
    assert owed()
    heard["response"](SimpleNamespace(request=of_the_api, status=200, headers={}))
    assert not owed()
    asks("http://localhost:3000/rows")
    comes = asks("http://localhost:3000/next", "document")
    assert owed()
    now[0] += 1
    heard["response"](SimpleNamespace(request=comes, status=200))
    assert owed()  # the page is still on its way
    heard["framenavigated"]("main")
    assert not owed()  # what the page before it asked for never ends


async def test_a_page_that_is_closed_while_it_is_waited_for_ends_nothing(app: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "ANSWER_WAIT", 1.0)

    class _Closes(_Waiting):
        async def _exercise_until_stuck(self, *args: Any, **kwargs: Any) -> Any:
            result, page = await super()._exercise_until_stuck(*args, **kwargs)
            asyncio.get_running_loop().call_later(0.2, lambda: asyncio.ensure_future(page.close()))
            return result, page

    [one] = await _Closes().run(app.url, [("one", _presses("Wait", "One"))])
    assert not one.passed and 'button "One"' in one.missing_target
