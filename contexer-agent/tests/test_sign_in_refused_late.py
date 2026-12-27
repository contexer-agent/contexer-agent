"""#359: a refused sign-in counted as signed in when its ``expect`` already held before the app had answered.

A form that sends the password with ``fetch`` leaves the page as it is until the answer is there. What held before the
click still holds then, and says nothing. So the answer is waited for, and not every request: an app that polls always
has one. Where every expectation held before, a refusal in other words still passes, and that is said.

The page, the browser and the server are real, and the server answers late.
"""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.appserver import open_app
from contexer.config.project import AuthSettings
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import GateDecision
from contexer.gate.session import VerificationSession
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner, SignInError

pytestmark = pytest.mark.anyio

PAGE = """<!doctype html><title>Shop</title><header><h1>Shop</h1></header>
<main><p id="hello">Welcome back</p>
<label>Password <input id="password" type="password"></label><button id="go">Sign in</button></main>
<script>
const main = document.querySelector("main");
const post = (url, body) => fetch(url, { method: "POST", body: JSON.stringify(body || {}) });
async function signIn() {
  const answer = await post("/api/login", { password: document.getElementById("password").value });
  if (answer.ok) return signedIn();
  main.innerHTML = '<p role="alert">Wrong password</p>';
}
function signedIn() { main.innerHTML = "<p>Your orders</p><button>Sign out</button>"; }
document.getElementById("go").onclick = signIn;
/*MORE*/
</script>
"""
TOKEN_FIRST = 'document.getElementById("go").onclick = async () => { await fetch("/api/token"); await signIn(); };'
A_MOMENT_LATER = 'document.getElementById("go").onclick = () => setTimeout(signIn, 600);'
ASKS_WHO = """
document.getElementById("go").onclick = async () => {
  await post("/api/login");
  const who = await fetch("/api/slow-who");
  if (!who.ok) main.innerHTML = '<p role="alert">Wrong password</p>';
};
"""
POLLS_OFTEN = 'setInterval(() => fetch("/api/news"), 120);'
POLLS_BY_TIMER = 'const poll = async () => { await fetch("/api/news"); setTimeout(poll, 60); }; poll();'
HOLDS_ONE_OPEN = 'const wait = async () => { await fetch("/api/hang").catch(() => 0); wait(); }; wait();'
HOLDS_ONE_OPEN_ONCE_IN = 'const shown = signedIn; signedIn = () => { shown(); fetch("/api/hang"); };'

WRONG = {"kind": "hidden", "target": {"text": "Wrong password"}}
SHOP = {"kind": "visible", "target": {"role": "heading", "name": "Shop"}}
HELLO = {"kind": "visible", "target": {"text": "Welcome back"}}
SIGN_OUT = {"kind": "visible", "target": {"role": "button", "name": "Sign out"}}


def flow(*expect: dict[str, Any], password: str = "right") -> Check:
    return Check.model_validate(
        {
            "steps": [
                {"action": "fill", "target": {"label": "Password"}, "value": password},
                {"action": "click", "target": {"role": "button", "name": "Sign in"}},
            ],
            "expect": list(expect),
        }
    )


class Shop:
    """The app: ``/`` with ``more`` in its script, and a sign-in that is answered after ``late`` seconds."""

    def __init__(self) -> None:
        self.more, self.late = "", 0.0
        self.answered_at = 0.0  # when the last sign-in had its answer
        self.over = threading.Event()
        shop = self

        class App(http.server.BaseHTTPRequestHandler):
            def answer(self, status: int, body: str, kind: str = "application/json", cookie: str = "") -> None:
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body.encode())))
                if cookie:
                    self.send_header("set-cookie", cookie)
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self) -> None:
                if self.path == "/":
                    return self.answer(200, PAGE.replace("/*MORE*/", shop.more), "text/html")
                if self.path == "/api/hang":
                    shop.over.wait(60)
                if self.path == "/api/slow-who":
                    shop.over.wait(shop.late)
                    return self.answer(403, "{}")
                return self.answer(200, "{}")

            def do_POST(self) -> None:
                given = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if "slow-who" not in shop.more:
                    shop.over.wait(shop.late)
                right = given.get("password", "right") == "right"
                self.answer(200 if right else 401, "{}", cookie="session=1; path=/" if right else "")
                shop.answered_at = time.monotonic()

            def log_message(self, *args: Any) -> None:
                pass

        class Quick(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self) -> None:  # HTTPServer's own looks the machine's name up: 30 s on a macOS runner
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

            def handle_error(self, *args: Any) -> None:
                pass  # the browser went away while a request was held open

        self.server = Quick(("127.0.0.1", 0), App)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def shop() -> Iterator[Shop]:
    app = Shop()
    yield app
    app.over.set()
    app.server.shutdown()
    app.server.server_close()


def cookies(state: dict[str, Any]) -> list[str]:
    return [cookie["name"] for cookie in state["cookies"]]


@pytest.mark.parametrize("late", [0.3, 5.0])
@pytest.mark.parametrize("expect", [WRONG, HELLO], ids=["hidden", "a text of the sign-in page"])
async def test_a_late_refusal_is_a_failed_sign_in(shop: Shop, late: float, expect: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", late + 3.0)  # 20 s, which each refusal here would take
    shop.late = late
    with pytest.raises(SignInError, match="Wrong password"):
        await CheckRunner().sign_in(shop.url, "/", flow(expect, password="wrong"))


async def test_the_answer_is_waited_for_longer_than_a_page_is_to_be_drawn(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """A check gives a page 10 s to be done (#325), and then judges it as it is. A sign-in may take longer."""
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 6.0)
    shop.late = 3.0
    runner = CheckRunner()
    runner.drawn_timeout = 1.0
    with pytest.raises(SignInError, match="Wrong password"):
        await runner.sign_in(shop.url, "/", flow(WRONG, password="wrong"))


@pytest.mark.parametrize("more", [TOKEN_FIRST, A_MOMENT_LATER, ASKS_WHO], ids=["a token first", "sent a moment later", "asks who it is"])
async def test_the_answer_may_be_to_a_later_request(shop: Shop, more: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 5.0)
    shop.late, shop.more = 1.5, more
    with pytest.raises(SignInError):
        await CheckRunner().sign_in(shop.url, "/", flow(HELLO, password="wrong"))


@pytest.mark.parametrize("expect", [WRONG, SHOP, SIGN_OUT], ids=["hidden", "on every page", "only signed in"])
async def test_a_sign_in_that_works_is_accepted_with_its_session(shop: Shop, expect: dict[str, Any]) -> None:
    shop.late = 1.0
    state = await CheckRunner().sign_in(shop.url, "/", flow(expect))
    assert cookies(state) == ["session"]


@pytest.mark.parametrize("more", [POLLS_OFTEN, POLLS_BY_TIMER, HOLDS_ONE_OPEN, HOLDS_ONE_OPEN_ONCE_IN], ids=["often", "by a timer", "holds one open", "holds one open once in"])
@pytest.mark.parametrize("expect", [WRONG, SHOP], ids=["hidden", "on every page"])
async def test_an_app_that_polls_is_not_waited_for_up_to_the_limit(shop: Shop, more: str, expect: dict[str, Any]) -> None:
    shop.late, shop.more = 0.5, more
    state = await CheckRunner().sign_in(shop.url, "/", flow(expect))
    took = time.monotonic() - shop.answered_at
    assert cookies(state) == ["session"]
    assert took < 8.0  # the limits are 10 s for a page to be drawn and 20 s for the answer; a busy computer needs some of it


async def _never(*_: Any) -> str:
    raise AssertionError("the sign-in waited where it must not")


async def test_what_only_the_signed_in_page_has_needs_no_other_wait(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    shop.late, shop.more = 0.5, HOLDS_ONE_OPEN_ONCE_IN
    monkeypatch.setattr(CheckRunner, "_let_it_answer", _never, raising=False)
    runner = CheckRunner()
    assert cookies(await runner.sign_in(shop.url, "/", flow(SIGN_OUT))) == ["session"]
    assert runner.sign_in_doubt == ""


async def test_no_answer_in_time_is_no_sign_in(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.5)
    shop.late = 30.0
    with pytest.raises(SignInError) as failed:
        await CheckRunner(expect_timeout=1.0).sign_in(shop.url, "/", flow(SHOP))
    said = str(failed.value)
    assert "POST /api/login had no answer" in said
    assert "cannot tell a refusal from a sign-in" in said and "only a signed-in page shows" in said


async def test_an_expect_that_cannot_tell_is_said_with_the_result(shop: Shop, tmp_path: Path) -> None:
    """The refusal says nothing the expectation could see, so the checks run signed out. Whoever reads why is told."""
    said: dict[str, list[str]] = {}
    for name, steps in {"on every page": flow(SHOP, password="wrong"), "only signed in": flow(SHOP, SIGN_OUT)}.items():
        auth = AuthSettings(url="/", steps=steps.steps, expect=steps.expect)
        session = VerificationSession(tmp_path, RunDir.create(tmp_path), auth=auth)
        with open_app(tmp_path, url=shop.url) as app:
            assert await session.signed_in_state(app) is not None
            said[name] = session.result(app, [], GateDecision(outcome="fail")).decision.caveats
    assert said["only signed in"] == []
    assert len(said["on every page"]) == 1
    line = said["on every page"][0]
    assert "[auth]" in line and "cannot tell a refusal from a sign-in" in line and "only a signed-in page shows" in line
