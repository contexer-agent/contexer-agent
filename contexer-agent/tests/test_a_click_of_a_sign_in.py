"""A click of a sign-in reaches the page once, or the step says why it did not (#543, #580).

On a server that has just started, the page that a click opens can take a minute, so the first sign-in does not wait for it within
the step's time (#337). It told the driver so, and then the driver does not say whether the page got the click either: a cover that
came as the pointer did took it, and the step counted as done. And a page that was too busy to answer in time had got the click, but
the step counted as failed. The server counts here how often the form came.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from contexer.verification import runner as runner_module
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner, SignInError

pytestmark = pytest.mark.anyio

FORM = '<h1>Welcome</h1><form method="post" action="/in" aria-label="Account">%s</form>'
BUTTON = '<button class="at">Sign in</button>'
# A checkbox that the app hides and draws with its label. To tick it sends the form.
BOX = '<input id="agree" type="checkbox" style="opacity:0;position:absolute;width:0" onchange="this.form.requestSubmit()"><label class="at" for="agree">Agree</label>'
COVER = """<div id="cover" hidden style="position:fixed;inset:0;background:#0008"></div><script>
document.querySelector(".at").addEventListener("mouseover", () => {
  document.querySelector("#cover").hidden = false; setTimeout(() => { document.querySelector("#cover").hidden = true }, %d);
}, { once: true })</script>"""
MOMENT, FOR_GOOD = COVER % 300, COVER % 600_000
SIGN_IN: dict[str, Any] = {"role": "button", "name": "Sign in"}


class Site:
    """The app: ``page`` at "/", and "/home" once the form came, ``slow`` seconds later. ``came`` is how often it did."""

    def __init__(self, page: str, slow: float) -> None:
        site, self.came, self.over = self, 0, threading.Event()

        class App(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None: ...

            def _says(self, status: int, body: str = "", **headers: str) -> None:
                self.send_response(status)
                for name, value in {"Content-Type": "text/html", "Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self) -> None:
                self._says(200, '<!doctype html><title>x</title><link rel="icon" href="data:,">' + ("<button>Sign out</button>" if self.path == "/home" else page))

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                site.came += 1
                site.over.wait(slow)
                self._says(303, Location="/home")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), App)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def site(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[Site]:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.0)
    page, slow = request.param
    app = Site(page, slow)
    yield app
    app.over.set()
    app.server.shutdown()
    app.server.server_close()


async def _signs_in(site: Site, target: dict[str, Any], *, first_load: float = 20.0, press: str = "", step_seconds: float = 2.5) -> str:
    """The first sign-in on a new server, or a later one (0): '' or why it failed."""
    step = {"action": "press", "target": target, "value": press} if press else {"action": "click", "target": target}
    flow = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, step], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Sign out"}}]})
    try:
        await CheckRunner(action_timeout=step_seconds, expect_timeout=0.5).sign_in(site.url, "/", flow, first_load=first_load)
    except SignInError as exc:
        return str(exc)
    return ""


WAYS = [(FORM % BUTTON, SIGN_IN), (FORM % BUTTON, {**SIGN_IN, "within": {"role": "form", "name": "Account"}}), (FORM % BOX, {"label": "Agree"})]


@pytest.mark.parametrize(("site", "target"), [((page + MOMENT, 0.0), target) for page, target in WAYS], ids=["a button", "in a form", "a hidden box"], indirect=["site"])
async def test_a_click_that_a_cover_took_is_made_again(site: Site, target: dict[str, Any]) -> None:
    assert (await _signs_in(site, target, step_seconds=6.0), site.came) == ("", 1)  # done in 0.3 to 0.8 s, on a busy computer 1.6


@pytest.mark.parametrize(("site", "target"), [((page, 4.5), target) for page, target in WAYS], ids=["a button", "in a form", "a hidden box"], indirect=["site"])
async def test_a_page_that_takes_longer_than_the_step_has_gets_one_click(site: Site, target: dict[str, Any]) -> None:
    assert (await _signs_in(site, target), site.came) == ("", 1)


@pytest.mark.parametrize("site", [(FORM % BUTTON + MOMENT, 6.0)], ids=["both"], indirect=True)
async def test_a_click_made_again_that_opens_a_slow_page_is_made_once(site: Site) -> None:
    assert (await _signs_in(site, SIGN_IN, step_seconds=4.0), site.came) == ("", 1)


BUSY = """<script>document.querySelector(".at").addEventListener("%s", () => {
  const until = performance.now() + 4500; while (performance.now() < until); }, { once: true })</script>"""


@pytest.mark.parametrize("first_load", [20.0, 0.0], ids=["first", "later"])
@pytest.mark.parametrize("site", [(FORM % BUTTON + BUSY % when, 0.0) for when in ("click", "mouseover")], ids=["by the click", "as the pointer comes"], indirect=True)
async def test_a_page_that_is_busy_until_the_step_is_over_has_got_its_click(site: Site, first_load: float) -> None:
    assert (await _signs_in(site, SIGN_IN, first_load=first_load), site.came) == ("", 1)


@pytest.mark.parametrize("first_load", [20.0, 0.0], ids=["first", "later"])
@pytest.mark.parametrize("site", [(FORM % '<input class="at" aria-label="Code">' + BUSY % "keydown", 0.0)], ids=["by the key"], indirect=True)
async def test_a_page_that_is_busy_until_the_step_is_over_has_got_its_key(site: Site, first_load: float) -> None:
    assert (await _signs_in(site, {"label": "Code"}, first_load=first_load, press="Enter"), site.came) == ("", 1)


@pytest.mark.parametrize("site", [(FORM % BUTTON.replace("class", "disabled class"), 0.0)], ids=["disabled"], indirect=True)
async def test_a_click_that_was_never_sent_fails_the_step(site: Site) -> None:
    said = await _signs_in(site, SIGN_IN)
    assert "'click button \"Sign in\"' takes effect" in said and "disabled" in said and site.came == 0, said


@pytest.mark.parametrize("first_load", [20.0, 0.0], ids=["first", "later"])
@pytest.mark.parametrize("site", [(FORM % BUTTON + FOR_GOOD, 0.0)], ids=["covered"], indirect=True)
async def test_a_button_that_stays_covered_fails_the_step_and_says_so(site: Site, first_load: float) -> None:
    said = await _signs_in(site, SIGN_IN, first_load=first_load)
    assert 'step 2 \'click button "Sign in"\' takes effect' in said and "another element of the page covered it" in said and site.came == 0, said


@pytest.mark.parametrize("site", [(FORM % BUTTON, 60.0)], ids=["never"], indirect=True)
async def test_a_page_that_does_not_come_is_said_to_be_what_is_missing(site: Site) -> None:
    began = time.monotonic()
    said = await _signs_in(site, SIGN_IN, first_load=5.0)
    assert "the page it opens did not come within the 5 s" in said and site.came == 1, said
    assert time.monotonic() - began < 15


@pytest.mark.parametrize("site", [(FORM % BUTTON, 60.0)], ids=["never"], indirect=True)
async def test_a_later_sign_in_does_not_wait_for_the_server_to_say_that_it_failed(site: Site) -> None:
    began = time.monotonic()
    said = await _signs_in(site, SIGN_IN, first_load=0.0)
    assert "POST /in had no answer" in said and site.came == 1, said
    assert time.monotonic() - began < 30  # 15 s for the page, and what the failure is described with


REFUSED = '<button class="at" type="button" onclick="setTimeout(() => { document.querySelector(\'#said\').textContent = \'Wrong password\' }, 200)">Sign in</button><p id="said" role="alert"></p>'


@pytest.mark.parametrize("site", [(FORM % REFUSED, 0.0)], ids=["refused"], indirect=True)
async def test_what_the_app_says_of_a_refused_sign_in_is_still_told(site: Site) -> None:
    assert 'the page says "Wrong password"' in await _signs_in(site, SIGN_IN)
