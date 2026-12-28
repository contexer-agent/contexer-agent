"""#359: a refused sign-in counted as signed in when its ``expect`` already held before the app had answered.

A form that sends the password with ``fetch`` leaves the page as it is until the answer is there. What held before the
click still holds then, and says nothing. So the answer is waited for, and not every request: an app that polls always
has one. Where every expectation held before the sign-in was sent, a refusal in other words still passes, and that is said.

The page, the browser and the server are real, and the server answers late.
"""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anyio
import pytest

from contexer.appserver import open_app
from contexer.config.project import AuthSettings
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import GateDecision
from contexer.gate.session import VerificationSession
from contexer.observer.network import AnswerTo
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
function signedIn() {
  main.innerHTML = '<p>Your orders</p><button>Sign out</button><button onclick="this.remove()">Skip the tour</button><label>Search <input></label>';
}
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
# What the page sends as it has the answer, before that answer has ended: seen of an app that asks for a new token at once.
WRITES_ONCE_IN = 'const shown = signedIn; signedIn = () => { shown(); post("/api/hang"); };'


def before_it(sends: str) -> str:
    """A page whose button sends something else first, and does not wait for it."""
    return f'document.getElementById("go").onclick = () => {{ {sends}; signIn(); }};'


TRACKER = 'fetch("/api/track", { method: "POST", body: "{}" })'
TRACKER_HANGS = 'fetch("/api/hang", { method: "POST", body: "{}" })'
TRACKER_IS_NOT_THERE = 'fetch("http://127.0.0.1:1/", { method: "POST", mode: "no-cors", body: "{}" }).catch(() => 0)'
BEACON_HANGS = 'navigator.sendBeacon("/api/hang", "{}")'
PICTURE_HANGS = 'new Image().src = "/api/hang"'
GOES_ELSEWHERE = """
document.getElementById("go").onclick = async () => { await post("/api/login"); location.href = "/refused"; };
"""
GOES_HOME = """
document.getElementById("go").onclick = async () => {
  await (await post("/api/login", { password: "right" })).text();  // all of the answer is there when the next page is asked for
  location.href = "/home";
};
"""
READS_THE_ANSWER = """
document.getElementById("go").onclick = async () => {
  const answer = await post("/api/in-parts", { password: document.getElementById("password").value });
  if ((await answer.json()).ok) return signedIn();
  main.innerHTML = '<p role="alert">Wrong password</p>';
};
"""
REFUSED = """<!doctype html><title>Shop</title><h1>Shop</h1><main></main>
<script>fetch("/api/slow-who").then(() => { document.querySelector("main").textContent = "Wrong password"; });</script>"""

WRONG = {"kind": "hidden", "target": {"text": "Wrong password"}}
SHOP = {"kind": "visible", "target": {"role": "heading", "name": "Shop"}}
HELLO = {"kind": "visible", "target": {"text": "Welcome back"}}
SIGN_OUT = {"kind": "visible", "target": {"role": "button", "name": "Sign out"}}
ANOTHER_PAGE = {"kind": "url", "changed": True}


def press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def fill(label: str, value: str) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


def flow(*expect: dict[str, Any], password: str = "right", then: Sequence[dict[str, Any]] = ()) -> Check:
    return Check.model_validate({"steps": [fill("Password", password), press("Sign in"), *then], "expect": list(expect)})


class Shop:
    """The app: ``/`` with ``more`` in its script, and a sign-in that is answered after ``late`` seconds."""

    def __init__(self) -> None:
        self.more, self.late = "", 0.0
        self.home, self.home_was_let_go = threading.Event(), False  # the page that the answer opens is held until this is set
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
                    shop.over.wait(600)
                if self.path in ("/api/slow-who", "/refused"):
                    shop.over.wait(shop.late)
                    return self.answer(403, "{}") if self.path != "/refused" else self.answer(200, REFUSED, "text/html")
                if self.path == "/home":
                    shop.home_was_let_go = shop.home.wait(45)
                    return self.answer(200, "<!doctype html><title>Shop</title><h1>Shop</h1>", "text/html", cookie="home=1; path=/")
                return self.answer(200, "{}")

            def do_POST(self) -> None:
                given = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if self.path == "/api/hang":
                    shop.over.wait(600)
                if self.path == "/api/track":
                    return self.answer(200, "{}")
                right = given.get("password", "right") == "right"
                if self.path == "/api/in-parts":  # that there is an answer is known at once, and what it says comes late
                    said = json.dumps({"ok": right}).encode()
                    self.send_response(200)
                    self.send_header("content-length", str(len(said)))
                    self.end_headers()
                    self.wfile.flush()
                    shop.over.wait(shop.late)
                    self.wfile.write(said)
                    return None
                if "password" in given:
                    shop.over.wait(shop.late)
                self.answer(200 if right else 401, "{}", cookie="session=1; path=/" if right else "")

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


@pytest.mark.parametrize(
    "more",
    [TOKEN_FIRST, A_MOMENT_LATER, ASKS_WHO, READS_THE_ANSWER, GOES_ELSEWHERE],
    ids=["a token first", "sent a moment later", "asks who it is", "the answer says it later", "another page says it"],
)
async def test_the_answer_may_be_to_a_later_request(shop: Shop, more: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 5.0)
    shop.late, shop.more = 1.5, more
    with pytest.raises(SignInError):
        await CheckRunner().sign_in(shop.url, "/", flow(HELLO, password="wrong"))


@pytest.mark.parametrize(
    ("more", "expect"),
    [(before_it(TRACKER_IS_NOT_THERE), HELLO), (before_it(TRACKER), WRONG), (GOES_ELSEWHERE, WRONG)],
    ids=["a tracker that is not there", "a tracker that is answered first", "another page draws it late"],
)
async def test_a_refusal_that_comes_after_the_answer_to_something_else(shop: Shop, more: str, expect: dict[str, Any]) -> None:
    """Later than what follows an answer gets (3 s)."""
    shop.late, shop.more = 4.0 if more != GOES_ELSEWHERE else 1.5, more
    with pytest.raises(SignInError):
        await CheckRunner(expect_timeout=1.0).sign_in(shop.url, "/", flow(expect, password="wrong"))


@pytest.mark.parametrize("expect", [WRONG, SHOP, SIGN_OUT], ids=["hidden", "on every page", "only signed in"])
async def test_a_sign_in_that_works_is_accepted_with_its_session(shop: Shop, expect: dict[str, Any]) -> None:
    shop.late = 1.0
    state = await CheckRunner().sign_in(shop.url, "/", flow(expect))
    assert cookies(state) == ["session"]


async def test_the_page_that_the_answer_opens_is_waited_for_as_a_page(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not as an answer, whose limit is ten minutes here. The page comes once it is waited for so, and what it was left for is not judged."""
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 600.0)
    page_is_here = CheckRunner._page_is_here

    async def waited_for(self: CheckRunner, page: Any, sent: Any) -> str:
        if sent.coming() is not None:
            shop.home.set()
        return await page_is_here(self, page, sent)

    monkeypatch.setattr(CheckRunner, "_page_is_here", waited_for)
    shop.late, shop.more = 0.7, GOES_HOME
    state = await CheckRunner().sign_in(shop.url, "/", flow(SHOP))
    assert sorted(cookies(state)) == ["home", "session"] and shop.home_was_let_go


NEVER_ENDS = {
    "polls often": POLLS_OFTEN,
    "polls by a timer": POLLS_BY_TIMER,
    "holds one open": HOLDS_ONE_OPEN,
    "holds one open once in": HOLDS_ONE_OPEN_ONCE_IN,
    "writes once in": WRITES_ONCE_IN,
    "a beacon": before_it(BEACON_HANGS),
    "a picture": before_it(PICTURE_HANGS),
}


@pytest.mark.parametrize("late", [0.0, 0.5])
@pytest.mark.parametrize("more", NEVER_ENDS.values(), ids=NEVER_ENDS)
@pytest.mark.parametrize("expect", [WRONG, SHOP], ids=["hidden", "on every page"])
async def test_what_never_ends_is_not_waited_for(shop: Shop, more: str, expect: dict[str, Any], late: float, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both limits are ten minutes here, so a sign-in that waits for one of them does not come back within the one it is given."""
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 600.0)
    shop.late, shop.more = late, more
    runner = CheckRunner()
    runner.drawn_timeout = 600.0
    with anyio.fail_after(60):
        assert cookies(await runner.sign_in(shop.url, "/", flow(expect))) == ["session"]


async def test_a_tracker_that_hangs_is_not_the_answer(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 600.0)
    shop.late, shop.more = 0.5, before_it(TRACKER_HANGS)
    with anyio.fail_after(60):
        assert cookies(await CheckRunner().sign_in(shop.url, "/", flow(SHOP))) == ["session"]


async def _never(*_: Any) -> str:
    raise AssertionError("the sign-in waited where it must not")


async def test_what_only_the_signed_in_page_has_needs_no_other_wait(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    shop.late, shop.more = 0.5, HOLDS_ONE_OPEN_ONCE_IN
    monkeypatch.setattr(CheckRunner, "_let_it_answer", _never, raising=False)
    runner = CheckRunner()
    assert cookies(await runner.sign_in(shop.url, "/", flow(SIGN_OUT))) == ["session"]
    assert runner.sign_in_doubt == ""


@pytest.mark.parametrize("more", ["", POLLS_OFTEN, TOKEN_FIRST], ids=["one request", "an answer to a poll", "an answer to what came first"])
async def test_no_answer_in_time_is_no_sign_in(shop: Shop, more: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.5)
    shop.late, shop.more = 60.0, more
    with pytest.raises(SignInError) as failed:
        await CheckRunner(expect_timeout=1.0).sign_in(shop.url, "/", flow(SHOP))
    said = str(failed.value)
    assert "POST /api/login had no answer" in said
    assert "cannot tell a refusal from a sign-in" in said and "only a signed-in page shows" in said


def test_the_answer_says_nothing_of_the_page_that_came_after_it() -> None:
    page = Reports()
    told = AnswerTo(cast(Any, page))
    page.tell("domcontentloaded", page)  # the sign-in page itself
    told.begin()
    login = Sent("POST", "/api/login")
    page.tell("request", login)
    page.tell("response", SimpleNamespace(request=login))
    assert told.answered and not told.done  # it may still say how it went
    page.tell("requestfinished", login)
    assert told.done
    page.tell("domcontentloaded", page)
    assert not told.done


async def test_a_flow_that_expects_no_errors_only_cannot_tell_and_waits(shop: Shop) -> None:
    """There is nothing that held before, and nothing that says the answer came."""
    shop.late = 1.5
    runner = CheckRunner()
    assert cookies(await runner.sign_in(shop.url, "/", flow({"kind": "no_errors"}))) == ["session"]
    assert "cannot tell a refusal" in runner.sign_in_doubt


@dataclass(frozen=True, eq=False)
class Sent:
    method: str
    url: str
    resource_type: str = "fetch"


class Reports:
    """A page that only reports what it sends, in an order that a real one does not keep on a busy computer."""

    def __init__(self) -> None:
        self.heard: dict[str, list[Callable[[Any], object]]] = {}

    def on(self, event: str, does: Callable[[Any], object]) -> None:
        self.heard.setdefault(event, []).append(does)

    def tell(self, event: str, what: Any) -> None:
        for does in self.heard[event]:
            does(what)


@pytest.mark.parametrize(
    ("before", "with_it", "after_it", "is_its_own"),
    [
        ([], [Sent("GET", "/api/token")], [], True),
        ([], [], [Sent("POST", "/api/login")], True),
        ([], [], [Sent("GET", "/api/news")], False),
        ([Sent("GET", "/api/news?since=1")], [Sent("GET", "/api/news?since=2")], [], False),
        ([Sent("POST", "/graphql")], [Sent("POST", "/graphql")], [], True),
        ([Sent("POST", "/graphql")], [], [Sent("POST", "/graphql")], False),
        ([], [Sent("GET", "/ada.png", "image")], [], False),
        ([], [Sent("POST", "/seen", "ping")], [], False),
        ([], [Sent("POST", "/login", "document")], [], False),
    ],
    ids=["a read", "a write a moment later", "a read a moment later", "a poll", "a write to the address of others", "one of those later", "a picture", "a beacon", "a form"],
)
def test_what_a_step_itself_sent(before: list[Sent], with_it: list[Sent], after_it: list[Sent], is_its_own: bool) -> None:
    page = Reports()
    told = AnswerTo(cast(Any, page))
    for sent in before:
        page.tell("request", sent)
    told.begin()
    for sent in with_it:
        page.tell("request", sent)
    told.sent()
    for sent in after_it:
        page.tell("request", sent)
    assert told.first() is is_its_own and not told.answered
    assert [line.split()[0] for line in told.silent()] == [sent.method for sent in (*with_it, *after_it) if is_its_own]


def test_a_request_that_failed_is_no_answer_and_not_waited_for() -> None:
    page = Reports()
    told = AnswerTo(cast(Any, page))
    told.begin()
    tracker = Sent("POST", "/seen")
    page.tell("request", tracker)
    page.tell("requestfailed", tracker)
    assert not told.first() and not told.answered and not told.done


async def test_a_first_sign_in_has_the_time_of_its_pages(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dev server compiles the route that answers the form when it is asked for the first time (#337)."""
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.0)
    shop.late = 4.0
    state = await CheckRunner(expect_timeout=1.0).sign_in(shop.url, "/", flow(SHOP), first_load=60.0)
    assert cookies(state) == ["session"]


async def test_an_expectation_that_can_tell_has_its_own_time_after_the_answer_is_late(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 3.0)
    shop.late = 4.5
    runner = CheckRunner(expect_timeout=1.0)
    assert cookies(await runner.sign_in(shop.url, "/", flow(SHOP, SIGN_OUT))) == ["session"]
    assert runner.sign_in_doubt == ""


SKIP = press("Skip the tour")
IS_THERE_BEFORE = {"action": "click", "target": {"role": "heading", "name": "Shop"}}


@pytest.mark.parametrize("expect", [SIGN_OUT, SHOP], ids=["only signed in", "on every page"])
async def test_a_step_on_the_signed_in_page_says_that_the_sign_in_worked(shop: Shop, expect: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Before that last step "Sign out" is there, and that says nothing against it: the sign-in was sent earlier."""
    monkeypatch.setattr(CheckRunner, "_let_it_answer", _never)
    runner = CheckRunner()
    assert cookies(await runner.sign_in(shop.url, "/", flow(expect, then=[SKIP]))) == ["session"]
    assert runner.sign_in_doubt == ""
    with pytest.raises(SignInError, match="Skip the tour"):
        await runner.sign_in(shop.url, "/", flow(expect, password="wrong", then=[SKIP]))


async def test_a_later_step_on_what_every_page_has_says_nothing(shop: Shop) -> None:
    shop.late = 1.5
    runner = CheckRunner()
    assert cookies(await runner.sign_in(shop.url, "/", flow(SHOP, then=[IS_THERE_BEFORE]))) == ["session"]
    assert "cannot tell a refusal" in runner.sign_in_doubt
    with pytest.raises(SignInError, match="Wrong password"):
        await runner.sign_in(shop.url, "/", flow(HELLO, password="wrong", then=[IS_THERE_BEFORE]))


async def test_an_address_that_has_to_change_can_tell(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """What `changed` compares with is what was there first: before the sign-in is sent it is not so."""
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 2.0)
    shop.more = 'const shown = signedIn; signedIn = () => { history.pushState({}, "", "/orders"); shown(); };'
    runner = CheckRunner(expect_timeout=1.0)
    assert cookies(await runner.sign_in(shop.url, "/", flow(ANOTHER_PAGE))) == ["session"]
    assert runner.sign_in_doubt == ""
    with pytest.raises(SignInError, match="page URL changes"):
        await runner.sign_in(shop.url, "/", flow(ANOTHER_PAGE, password="wrong"))


ENTER = {"action": "press", "target": {"label": "Search"}, "value": "Enter"}


@pytest.mark.parametrize(
    ("steps", "secrets", "sends"),
    [
        ([fill("Password", "pw"), press("Sign in")], ["pw"], 2),
        ([fill("Email", "ada"), press("Next"), fill("Password", "pw"), press("Sign in"), SKIP], ["pw"], 4),
        ([fill("Password", "pw"), press("Sign in"), fill("Search", "milk"), ENTER], ["pw"], 2),
        ([fill("Password", "pw"), press("Sign in"), fill("Code", "123456"), press("Verify"), SKIP], ["pw", "123456"], 4),
        ([fill("Name", "ada"), press("Enter the shop"), SKIP], [], 2),
        ([fill("Password", "pw"), {"action": "check", "target": {"label": "Stay signed in"}}, press("Sign in")], ["pw"], 3),
        ([press("Continue as a guest"), SKIP], [], 1),
        ([fill("Email", "ada"), press("Next"), fill("Code", "123456")], ["123456"], 3),
        ([{"action": "goto", "value": "/demo"}], [], 0),
    ],
    ids=["a password", "in two parts", "a search after it", "a code after it", "no password", "a box between", "nothing is typed", "sent by itself", "an address"],
)
def test_which_step_sends_a_sign_in(steps: list[dict[str, Any]], secrets: list[str], sends: int) -> None:
    assert runner_module._sends(Check.model_validate({"steps": steps, "expect": [SHOP]}), secrets) == sends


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
