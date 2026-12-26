"""A runner paces its checks once the app's rate limit has stopped one, and adds up what it waits (#302).

Seen on a real project: the app limits `/auth/me` to 20 requests a minute. The fifth check of every replay
was answered 429, and the run waited 46 s, 48 s and 44 s for it: 2m 18s of the 4m 49s its replays took.

The app here counts requests in a window of seconds on a clock the test moves: every request takes `cost`
seconds of it, and a wait the runner makes moves it ahead by the wait. No test waits for real.
"""

from __future__ import annotations

import http.server
import math
import socketserver
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from contexer.verification.checks import RATE_LIMIT_WAIT, RATE_LIMIT_WAIT_LIMIT
from contexer.verification.runner import CheckRunner, learned_pace
from tests.test_rate_limited_checks import DASHBOARD, HOME, LOGIN, SHOWS, _runner


class _Windowed(http.server.ThreadingHTTPServer):
    """`/auth/me` answers `allowed` requests in any `window` seconds of the test's clock, and 429 past that."""

    daemon_threads = True
    allowed = 4
    window = 60.0
    cost = 1.5  # the seconds of the clock one request takes

    def server_bind(self) -> None:  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
        self.lock = threading.Lock()
        self.now = 0.0
        self.admitted: list[float] = []
        self.hits: list[tuple[float, int]] = []

    def answer(self) -> tuple[int, int]:
        """The status, and the whole seconds until the app answers again."""
        with self.lock:
            now = self.now
            self.now += self.cost
            self.admitted = [at for at in self.admitted if now - at < self.window]
            if len(self.admitted) < self.allowed:
                self.admitted.append(now)
                status, wait = 200, 0
            else:
                status, wait = 429, math.ceil(self.admitted[0] + self.window - now)
            self.hits.append((now, status))
            return status, wait


class _App(http.server.BaseHTTPRequestHandler):
    server: _Windowed

    def do_GET(self) -> None:
        status, kind, wait = 200, "text/html", 0
        if self.path == "/auth/me":
            (status, wait), kind = self.server.answer(), "application/json"
            body = b'{"name": "sam"}' if status == 200 else b'{"error": "refused"}'
        else:
            body = {"/dashboard": DASHBOARD, "/login": LOGIN}.get(self.path, HOME)
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        if status == 429:
            self.send_header("Retry-After", str(wait))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[_Windowed]:
    made = _Windowed(("127.0.0.1", 0), _App)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    try:
        yield made
    finally:
        made.shutdown()
        made.server_close()


def _url(server: _Windowed) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def _waiting(server: _Windowed, **kwargs: Any) -> tuple[list[float], CheckRunner]:
    """A runner whose waits take no time: each is noted, and moves the app's clock ahead."""
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        server.now += seconds

    made = _runner(**kwargs)
    made.sleep = sleep
    made.learn_pace = True  # off by default (#302): these tests are of the rule itself
    return slept, made


def _five() -> list[tuple[str, Any]]:
    return [(name, SHOWS) for name in "abcde"]


def _statuses(server: _Windowed, since: int = 0) -> list[int]:
    return [status for _at, status in server.hits[since:]]


# -- the pause that is learned -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "before", "pace"),
    [
        (54.0, 4, 14.0),  # 13.5 s, as whole seconds
        (46.0, 4, 12.0),  # the real app: 46 s at the fifth check
        (44.0, 0, 44.0),  # the first check met the limit: nothing to spread it over
        (44.0, 1, 44.0),
        (0.0, 4, 1.0),  # no Retry-After: the default wait is spread
        (float("nan"), 4, 1.0),
        (float("inf"), 1, RATE_LIMIT_WAIT_LIMIT),  # the app's header is data: no value of it makes a pause longer
        (9999.0, 2, RATE_LIMIT_WAIT_LIMIT / 2),
    ],
)
def test_the_pause_is_the_wait_the_app_asked_for_spread_over_the_checks_it_answered(asked: float, before: int, pace: float) -> None:
    assert learned_pace(asked, before) == pace


@pytest.mark.anyio
async def test_a_replay_that_meets_no_limit_is_not_paced_and_waits_nothing(server: _Windowed) -> None:
    server.allowed = 99
    slept, runner = _waiting(server)
    results = await runner.run(_url(server), _five())
    again = await runner.run(_url(server), _five())

    assert all(r.passed for r in [*results, *again])
    assert slept == [] and runner.limits.waited == 0 and runner.limits.pace == 0


@pytest.mark.anyio
async def test_the_runner_adds_up_what_it_waits_on_the_limit_and_learns_a_pause(server: _Windowed) -> None:
    slept, runner = _waiting(server)
    results = await runner.run(_url(server), _five())

    # Four requests in the minute: the fifth check is answered 429 and asks for 54 s.
    assert _statuses(server) == [200, 200, 200, 200, 429, 200]
    assert all(r.passed for r in results), results[4].summary()
    assert slept == [54.0] and runner.limits.waited == 54.0
    assert runner.limits.pace == 14.0  # 54 s over the four checks the app answered
    assert "54 s" in runner.limits.why and "check 5" in runner.limits.why


@pytest.mark.anyio
async def test_the_replays_after_a_429_are_paced_and_do_not_meet_the_limit_again(server: _Windowed) -> None:
    """The issue's Accept: an app that limits to N requests a minute; the second and third replays are not limited."""
    slept, runner = _waiting(server)
    await runner.run(_url(server), _five())
    assert slept == [54.0]

    for _replay in (2, 3):
        server.now += 300.0  # the coding turn between two replays
        del slept[:]
        seen = len(server.hits)
        results = await runner.run(_url(server), _five())

        assert _statuses(server, seen) == [200] * 5  # no 429: no check stopped, none replayed
        assert all(r.passed and not r.waited and not r.held for r in results)
        assert slept == [14.0] * 4  # between the checks, not before the first
        assert sum(slept) <= RATE_LIMIT_WAIT
    assert runner.limits.pace == 14.0  # nothing more was learned
    assert runner.limits.waited == 54.0 + 2 * 56.0  # the paced seconds are time spent on the limit too


@pytest.mark.anyio
async def test_the_checks_after_the_429_in_the_same_replay_are_paced_and_never_longer_than_one_wait_together(server: _Windowed) -> None:
    server.allowed = 2
    slept, runner = _waiting(server)
    results = await runner.run(_url(server), [(name, SHOWS) for name in "abcd"])

    # c is answered 429 and asks for 57 s: 29 s a check would be learned. Three pauses of that are more than the
    # 60 s one check waits, so each is 20 s.
    assert runner.limits.pace == 29.0
    assert slept == [57.0, 20.0]
    assert all(r.passed for r in results), [r.summary() for r in results]
    assert _statuses(server) == [200, 200, 429, 200, 200]
    assert runner.limits.waited == 77.0
    assert 3 * 20.0 <= RATE_LIMIT_WAIT  # what a replay of four checks pauses altogether


@pytest.mark.anyio
async def test_a_second_429_under_a_pause_adds_to_it(server: _Windowed) -> None:
    slept, runner = _waiting(server)
    runner.limits.pace = 2.0  # too short for this app
    await runner.run(_url(server), _five())

    # 3.5 s a check: the fifth is at 14 s and asks for 46 s. 46 s over four checks is 12 s more.
    assert slept == [2.0, 2.0, 2.0, 2.0, 46.0]
    assert runner.limits.pace == 14.0


@pytest.mark.anyio
async def test_a_pause_set_in_contexer_toml_is_kept_and_nothing_is_learned(server: _Windowed) -> None:
    slept, runner = _waiting(server, pause=0.01)
    await runner.run(_url(server), _five())
    await runner.run(_url(server), _five())

    assert runner.limits.pace == 0 and runner.limits.why == ""
    assert all(wait > 1 for wait in slept)  # only the waits the app asked for: [checks] pause is no wait on the limit
    assert runner.limits.waited == sum(slept)


@pytest.mark.anyio
async def test_no_pause_is_learned_when_the_runner_waits_for_no_limit(server: _Windowed) -> None:
    slept, runner = _waiting(server, rate_limit_wait=0.0)
    await runner.run(_url(server), _five())
    await runner.run(_url(server), _five())
    assert slept == [] and runner.limits.pace == 0 and runner.limits.waited == 0


@pytest.mark.anyio
async def test_a_replay_with_longer_timeouts_keeps_the_same_count(server: _Windowed) -> None:
    slept, runner = _waiting(server)
    await runner.run(_url(server), _five(), timeout_scale=2.0)
    assert slept == [54.0] and runner.limits.waited == 54.0 and runner.limits.pace == 14.0


@pytest.mark.anyio
async def test_no_pause_is_learned_unless_it_is_turned_on(server: _Windowed) -> None:
    """Seen on a real project (#302): the learned pause made three replays slower and each still met a 429."""
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        server.now += seconds

    runner = _runner()
    runner.sleep = sleep
    assert runner.learn_pace is False
    await runner.run(_url(server), _five())
    await runner.run(_url(server), _five())
    assert slept and runner.limits.pace == 0.0 and runner.limits.waited == sum(slept)
    assert all(seconds == 54.0 for seconds in slept), slept  # only the waits the app asked for
