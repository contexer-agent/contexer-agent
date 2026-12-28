"""A sign-in whose form gets no answer fails in time, and says why (#575)."""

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


async def _signs_in(site: Site, target: dict[str, Any], *, first_load: float = 20.0) -> str:
    """The first sign-in on a new server, with 1.5 s for a step: '' or why it failed."""
    step = {"action": "click", "target": target}
    flow = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, step], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Sign out"}}]})
    try:
        await CheckRunner(action_timeout=1.5, expect_timeout=0.5).sign_in(site.url, "/", flow, first_load=first_load)
    except SignInError as exc:
        return str(exc)
    return ""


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
