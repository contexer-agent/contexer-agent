"""A right app that is slow once is not failed because its check is seen again at once (issue 366).

Where nothing puts the app's data back, a check that missed its target is replayed before another check can store something.
Tried on a data route that a dev server compiles at its first request (7 s): the first replay missed the button that comes with
the data, the second one began at once and met the same wait, and a right app failed that had passed as flaky before.

So the page of the first replay stays open until the app's own server has answered what it was asked, for at most 20 s in one
check and 60 s in a run. Where nothing is open the check is replayed at once.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

# "Reports" asks for the data and shows a button once it has it; "Wait" asks for what never comes.
PAGE = """<!doctype html><link rel="icon" href="data:,"><h1>Home</h1><p id="said"></p><div id="view"></div>
<button onclick="ask('/api/reports')">Reports</button><button onclick="ask('/api/never')">Wait</button>
<script>
const ask = (path) => fetch(path).then(() => {
  document.querySelector("#view").innerHTML = "<button onclick=\\"document.querySelector('#said').textContent = 'exported'\\">Export</button>";
});
</script>
"""


@pytest.fixture
def app() -> Iterator[SimpleNamespace]:
    """An app whose `/api/reports` answers ``slow`` seconds after it was first asked, and at once from then on."""
    kept = SimpleNamespace(url="", slow=0.0, ready=None, asked=[], over=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            kept.asked.append(self.path)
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
    assert runner.runs == ["One", "One", "Two", "Two", "Three", "Three", "Four", "Four"]
    assert runner.waited() >= 2.5  # 1 s, 1 s, and what was left of the run's
    await runner.run(app.url, checks[:1])
    assert runner.waited() < 4.0  # the next replay of the same run has none left


@pytest.mark.parametrize(
    "check",
    [
        _presses("Absent"),
        _presses("Wait", says="exported"),
        _presses("Absent", before=({"action": "click", "target": {"role": "button", "name": "Wait"}}, {"action": "goto", "value": "/"})),
    ],
    ids=["nothing is open", "it found its target", "the page that asked was left"],
)
async def test_no_other_check_waits(app: SimpleNamespace, check: Check) -> None:
    runner = _Waiting()
    [result] = await runner.run(app.url, [("absent", check)])
    assert not result.passed and runner.runs == ["absent", "absent"]
    assert runner.waited() < 0.5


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
    heard["response"](SimpleNamespace(request=of_the_api, status=200))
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
