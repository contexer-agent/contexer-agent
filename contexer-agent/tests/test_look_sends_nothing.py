"""A page that is opened only because another one links to it may send nothing: no request but one that reads, and no socket.

One look at one app, whose pages each send something in another way. The app is a real server that notes what arrives, and
what did not arrive there is all that counts. What such a page showed is not what a visitor sees, so its look is thrown away.
Not tried here, because nothing holds it: a socket that a worker opens (docs/usage.md says so).
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

import contexer.look.pages as look_pages
from contexer.cli import app, look_cli

PAGE = "<!doctype html><html lang=en><meta charset=utf-8><title>t</title><link rel=icon href='data:,'><h1>Notes</h1><p>Two notes.</p>"
POST = "fetch('/sent/%s', {method: 'POST', body: 'x'})"
SENDS = {
    "fetch": f"<script>{POST % 'fetch'}</script>",
    "xhr": "<script>const x = new XMLHttpRequest(); x.open('DELETE', '/sent/xhr'); x.send()</script>",
    "beacon": "<script>navigator.sendBeacon('/sent/beacon', 'x')</script>",
    "form": "<form method=post action=/sent/form></form><script>document.forms[0].submit()</script>",
    "window": "<form method=post action=/sent/window target=_blank></form><script>document.forms[0].submit()</script>",
    "frame": f"<iframe srcdoc=\"<script>{(POST % 'frame').replace(chr(34), '')}</script>\"></iframe>",
    "worker": "<script>new Worker(URL.createObjectURL(new Blob([`fetch('${location.origin}/sent/worker', {method: 'POST'})`])))</script>",
    "shared": "<script>new SharedWorker('/shared.js')</script>",
    "service": "<script>navigator.serviceWorker.register('/service.js')</script>",
    "socket": "<script>new WebSocket(location.origin.replace('http', 'ws') + '/sent/socket')</script>",
    # Once it has loaded and is being looked at: what the look itself does brings it about, so no clock has a say in it.
    "late": f"<script>matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {POST % 'late'})</script>",
    # It is no longer looked at then, and what is sent while a page closes needs no page to go out.
    "leaving": "<script>for (const on of ['pagehide', 'visibilitychange', 'beforeunload', 'unload']) addEventListener(on, () => navigator.sendBeacon('/sent/leaving', 'x'))</script>",
    "kept": "<script>addEventListener('pagehide', () => fetch('/sent/kept', {method: 'POST', body: 'x', keepalive: true}))</script>",
    # These ways are gone from the page, as they are from some browsers. A picture tells the server when one is there.
    "ways": "<script>if (window.SharedWorker || window.fetchLater || window.WebTransport || window.RTCPeerConnection) new Image().src = '/sent/ways'</script>",
    "framed": "<iframe></iframe><script>if (frames[0].SharedWorker || frames[0].RTCPeerConnection) new Image().src = '/sent/framed'</script>",
    "report": "<img src=/none.png>",  # its policy forbids the picture, and has the browser tell the server
    # Only when it is scrolled once more for its pale words, and all that is said of it was measured before.
    "scrolled": f"<p style='margin-top:2000px;color:#ccc'>Pale words</p><script>addEventListener('scroll', () => {POST % 'scrolled'})</script>",
    "deferred": "<script>window.fetchLater && fetchLater('/sent/deferred', {method: 'POST', body: 'x'})</script>",
}
# While these are open nothing was held back from them, so the look is one of the page as a visitor sees it.
NOTHING_HELD = {"leaving", "kept", "deferred", "shared", "service", "ways", "framed", "scrolled"}
SCRIPTS = {
    "/shared.js": "fetch('/sent/shared', {method: 'POST'})",
    "/service.js": "self.addEventListener('install', () => { fetch('/sent/service', {method: 'POST'}) })",
}


@pytest.fixture(scope="module")
def opened(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """All of the pages, opened by one ``contexer look --linked``: what the server was asked for, and what was said."""
    asked: list[str] = []

    class App(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            pass

        def do_GET(self) -> None:
            asked.append(f"{'SOCKET' if self.headers.get('Upgrade') else 'GET'} {self.path}")
            name = self.path.strip("/").removeprefix("by-")
            links = "".join(f"<a href=/by-{one}>{one}</a> " for one in ["nothing", *SENDS])
            body = SCRIPTS.get(self.path) or PAGE + (SENDS.get(name, "") if name else links)
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript" if self.path in SCRIPTS else "text/html; charset=utf-8")
            if name == "report":
                self.send_header("Content-Security-Policy", "img-src 'none'; report-uri /sent/report")
            self.send_header("Content-Length", str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

        def _writes(self) -> None:
            asked.append(f"{self.command} {self.path}")
            self.send_response(204)
            self.end_headers()

        do_POST = do_DELETE = _writes

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = tmp_path_factory.mktemp("notes")
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(look_cli, "MAX_PAGES", 40)
        patched.setattr(look_pages, "SLOW_SECONDS", 600.0)  # on a busy machine every page is slow
        result = CliRunner().invoke(
            app, ["look", "--dir", str(project), "--url", f"http://127.0.0.1:{server.server_address[1]}", "--linked", "--width", "375", "--json"]
        )
    server.shutdown()
    assert result.exit_code == 0, result.output
    yield SimpleNamespace(asked=asked, data=json.loads(result.stdout))


@pytest.mark.parametrize("name", SENDS)
def test_nothing_that_a_linked_page_sends_reaches_the_app(opened: SimpleNamespace, name: str) -> None:
    assert f"GET /by-{name}" in opened.asked
    assert [one for one in opened.asked if one.endswith(f"/sent/{name}")] == []


@pytest.mark.parametrize("name", [name for name in SENDS if name not in NOTHING_HELD])
def test_the_look_of_a_page_that_was_kept_from_sending_is_thrown_away(opened: SimpleNamespace, name: str) -> None:
    assert f"/by-{name}" not in {page["path"] for page in opened.data["pages"]}


def test_they_are_counted_as_not_opened_and_that_is_why(opened: SimpleNamespace) -> None:
    held = len(SENDS) - len(NOTHING_HELD)
    assert opened.data["not_opened"] == held and f"{held} of them send something" in opened.data["why_not_opened"]
    # A page that only reads is looked at as before.
    assert {page["path"] for page in opened.data["pages"]} == {"/", "/by-nothing", *(f"/by-{name}" for name in NOTHING_HELD)}
