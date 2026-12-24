"""`no_errors` counts the app's own server failing, not every 4xx and every third party in the console (#211).

Chromium logs each response with a 4xx or 5xx status, from any origin, as a console error ("Failed to load
resource: the server responded with a status of 401"). Counted as one, a page that handles a 401 for a visitor,
a blocked analytics script and a third-party request that failed all failed `no_errors`, and a 5xx of the app's
own API could not be told from them. Requests are judged from the network now, by `[checks] network_errors`.

Real Chromium against fixture servers; no model.
"""

from __future__ import annotations

import http.server
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.observer.network import RateLimits, failure_error, response_error, without_tokens
from contexer.verification.checks import MASK, Check, CheckResult
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

# The pages of the app, by path. {third} is another host that answers 500 to everything, {dead} a port nobody
# listens on there, and {api} the app's own API on another port of the app's machine. Each page writes
# "done ..." once every request it makes has been answered, so a check that waits for that text counts errors
# after the last response. Another host is a second loopback address: another port of 127.0.0.1 is the app's.
THIRD_HOST = "127.0.0.2"
PAGES = {
    "/handled.html": """<!doctype html><meta charset="utf-8"><title>Handled</title>
<p id="out">...</p>
<script src="{third}/analytics.js"></script>
<script>
  (async () => {
    const me = await fetch("/api/me");
    let other = "answered";
    try { await fetch("{third}/data"); } catch (e) { other = "unreachable"; }
    let nobody = "answered";
    try { await fetch("{dead}/collect"); } catch (e) { nobody = "refused"; }
    document.getElementById("out").textContent = `done ${me.status} ${other} ${nobody}`;
  })();
</script>""",
    "/boom.html": """<!doctype html><meta charset="utf-8"><title>Boom</title>
<p id="out">...</p>
<script>
  (async () => {
    const boom = await fetch("/api/boom");
    document.getElementById("out").textContent = `done ${boom.status}`;
  })();
</script>""",
    "/broken.html": """<!doctype html><meta charset="utf-8"><title>Broken</title>
<p id="out">...</p>
<script>
  fetch("/api/broken").then(() => "answered", () => "failed")
    .then((how) => { document.getElementById("out").textContent = `done ${how}`; });
</script>""",
    "/cancelled.html": """<!doctype html><meta charset="utf-8"><title>Cancelled</title>
<p id="out">...</p>
<script>
  const controller = new AbortController();
  const prefetch = fetch("/api/slow", { signal: controller.signal }).then(() => "answered", () => "cancelled");
  setTimeout(() => controller.abort(), 50);
  prefetch.then((how) => { document.getElementById("out").textContent = `prefetch ${how}`; });
</script>""",
    "/leaving.html": """<!doctype html><meta charset="utf-8"><title>Leaving</title>
<p>Leaving</p>
<script>
  // A second navigation replaces the first one before it is answered: the browser cancels the first.
  location.assign("/api/slow?page=report");
  setTimeout(() => location.assign("/next.html"), 300);
</script>""",
    "/next.html": """<!doctype html><meta charset="utf-8"><title>Next</title><p>Next page</p>""",
    "/split.html": """<!doctype html><meta charset="utf-8"><title>Split</title>
<p id="out">...</p>
<script>
  (async () => {
    const boom = await fetch("{api}/api/boom");
    document.getElementById("out").textContent = `done ${boom.status}`;
  })();
</script>""",
    "/console.html": """<!doctype html><meta charset="utf-8"><title>Console</title>
<p id="out">ready</p>
<script>console.error("Failed to load resource: the draft could not be saved");</script>""",
    "/on-load.html": """<!doctype html><meta charset="utf-8"><title>On load</title>
<script src="/api/boom"></script>
<script src="{third}/analytics.js"></script>
<p>Loaded</p>""",
}


class _Quiet(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - signature fixed by the base class
        return

    def send(self, status: int, body: str, content_type: str = "application/json") -> None:
        data = body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        except OSError:  # the browser cancelled the request and closed the connection
            pass


def _serve(handler: type[http.server.BaseHTTPRequestHandler], host: str = "127.0.0.1") -> http.server.ThreadingHTTPServer:
    server = http.server.ThreadingHTTPServer((host, 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _dead_origin() -> str:
    with socket.socket() as probe:
        probe.bind((THIRD_HOST, 0))
        port = probe.getsockname()[1]
    return f"http://{THIRD_HOST}:{port}"


@pytest.fixture(scope="module")
def app() -> Iterator[str]:
    """The app's origin (with a trailing slash), and a third party beside it that answers 500."""

    class ThirdParty(_Quiet):
        def do_GET(self) -> None:
            self.send(500, "down", "text/plain")

    class Api(_Quiet):  # the app's own API, on its own port
        def send(self, status: int, body: str, content_type: str = "application/json") -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self.send(500, '{"error": "boom"}')

    try:
        third = _serve(ThirdParty, THIRD_HOST)
    except OSError:  # macOS answers on 127.0.0.1 alone unless told otherwise
        pytest.skip(f"this machine does not answer on {THIRD_HOST}, which stands for another host")
    api = _serve(Api)
    dead = _dead_origin()
    third_origin = f"http://{THIRD_HOST}:{third.server_address[1]}"
    api_origin = f"http://127.0.0.1:{api.server_address[1]}"

    class App(_Quiet):
        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path in PAGES:
                page = PAGES[path].replace("{third}", third_origin).replace("{dead}", dead).replace("{api}", api_origin)
                self.send(200, page, "text/html")
            elif path == "/api/me":
                self.send(401, '{"error": "sign in first"}')
            elif path == "/api/boom":
                self.send(500, '{"error": "boom"}')
            elif path == "/api/broken":
                self.close_connection = True  # no answer at all: the request fails outright
            elif path == "/api/slow":
                time.sleep(1.5)
                self.send(200, "{}")
            else:
                self.send(404, "not found", "text/plain")

    server = _serve(App)
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        third.shutdown()
        api.shutdown()


def _check(done: str) -> Check:
    return Check.model_validate({"expect": [{"kind": "visible", "target": {"text": done}}, {"kind": "no_errors"}]})


async def _replay(url: str, done: str, **runner: Any) -> CheckResult:
    [result] = await CheckRunner(expect_timeout=8.0, replay_failed=False, **runner).run(url, [("crit", _check(done))])
    assert result.outcomes and result.outcomes[0].passed, result.summary()  # every request was answered first
    return result


# -- what the issue asks -------------------------------------------------------------------------


async def test_a_handled_401_and_failing_third_party_requests_pass_no_errors(app: str) -> None:
    result = await _replay(app + "handled.html", "done 401 unreachable refused")

    assert result.passed, result.summary()
    assert result.console_errors == []  # Chromium's own lines about those requests are not console errors
    assert result.network_errors == []


async def test_a_500_from_the_apps_own_api_fails_no_errors_and_the_report_names_it(app: str) -> None:
    result = await _replay(app + "boom.html", "done 500")

    assert not result.passed
    assert result.network_errors == ["GET /api/boom 500"]
    assert "GET /api/boom 500" in result.outcomes[1].actual
    assert "GET /api/boom 500" in result.summary()  # what the terminal, --json and report.html show
    assert "Failed to load resource" not in result.summary()


async def test_a_500_from_the_apps_api_on_another_port_fails_no_errors(app: str) -> None:
    # A front end on 5173 that calls its API on 8000, with no proxy: the API is the app's own server.
    result = await _replay(app + "split.html", "done 500")

    assert not result.passed
    assert result.network_errors == ["GET /api/boom 500"]


async def test_a_request_to_the_app_that_fails_outright_fails_no_errors(app: str) -> None:
    result = await _replay(app + "broken.html", "done failed")

    assert not result.passed
    [said] = result.network_errors
    assert said.startswith("GET /api/broken failed (net::"), said


async def test_a_cancelled_prefetch_passes_no_errors(app: str) -> None:
    result = await _replay(app + "cancelled.html", "prefetch cancelled")

    assert result.passed, result.summary()


async def test_a_request_cancelled_by_a_navigation_passes_no_errors(app: str) -> None:
    result = await _replay(app + "leaving.html", "Next page")

    assert result.passed, result.summary()


async def test_own_4xx_5xx_counts_a_4xx_from_the_app_and_still_no_third_party(app: str) -> None:
    result = await _replay(app + "handled.html", "done 401 unreachable refused", network_errors="own-4xx-5xx")

    assert not result.passed
    assert result.network_errors == ["GET /api/me 401"]
    assert "GET /api/me 401" in result.summary()


async def test_off_counts_no_request(app: str) -> None:
    result = await _replay(app + "boom.html", "done 500", network_errors="off")

    assert result.passed, result.summary()
    assert result.network_errors == []


async def test_a_console_error_the_pages_own_script_writes_still_fails_no_errors(app: str) -> None:
    # Worded like Chromium's own line on purpose: what the page's script writes is the page's error.
    result = await _replay(app + "console.html", "ready")

    assert not result.passed
    assert result.console_errors == ["[error] Failed to load resource: the draft could not be saved"]


async def test_the_query_of_a_request_is_never_shown(app: str) -> None:
    from contexer.observer.network import response_error

    said = response_error("GET", app + "api/boom?token=s3cret", 500, app, "own-5xx")
    assert said == "GET /api/boom 500"


# -- the agents' browser and the first look at the app ----------------------------------------------


def test_a_request_that_got_an_answer_and_then_failed_is_said_once() -> None:
    # Chromium follows a 404 for a worker script with a requestfailed of the same request (net::ERR_FAILED).
    from contexer.observer.network import watch_requests

    class Request:
        method, url, resource_type, failure = "GET", APP + "worker.js", "script", "net::ERR_FAILED"

    class Response:
        request, url, status = Request(), APP + "worker.js", 404

    handlers: dict[str, Any] = {}

    class Page:
        def on(self, event: str, handler: Any) -> None:
            handlers[event] = handler

    sink: list[str] = []
    watch_requests(Page(), APP, "own-5xx", sink)  # type: ignore[arg-type]
    handlers["response"](Response())
    handlers["requestfailed"](Response.request)

    assert sink == ["GET /worker.js 404"]


async def test_the_agents_browser_judges_no_errors_the_same_way(app: str) -> None:
    from contexer.browser.tools import BrowserSession

    # handled.html fetches a port nobody listens on: on Windows a refused connection takes about 2 s.
    async with BrowserSession(app + "handled.html", timeout_scale=4.0) as session:
        assert "PASS" in await session.expect(kind="visible", target={"text": "done 401 unreachable refused"})
        assert (await session.expect(kind="no_errors")).startswith("e2 PASS")
        assert "401" in await session.read_errors()  # still there for the agent to read

    async with BrowserSession(app + "boom.html") as session:
        assert "PASS" in await session.expect(kind="visible", target={"text": "done 500"})
        failed = await session.expect(kind="no_errors")
        assert failed.startswith("e2 FAIL") and "GET /api/boom 500" in failed

    async with BrowserSession(app + "boom.html", network_errors="off") as session:
        assert "PASS" in await session.expect(kind="visible", target={"text": "done 500"})
        assert (await session.expect(kind="no_errors")).startswith("e2 PASS")


async def test_the_first_look_at_the_app_records_the_same_requests(app: str, tmp_path: Path) -> None:
    from contexer.observer.playwright import PlaywrightObserver

    seen = await PlaywrightObserver().observe(app + "on-load.html", screenshot=False)

    assert seen.success
    assert seen.network_errors == ["GET /api/boom 500"]
    assert seen.console_errors == []
    assert seen.has_errors


# -- the rule itself -------------------------------------------------------------------------------


APP = "http://127.0.0.1:5173/"


@pytest.mark.parametrize(
    ("url", "status", "mode", "said"),
    [
        ("http://127.0.0.1:5173/api/boom", 500, "own-5xx", "GET /api/boom 500"),
        ("http://localhost:5173/api/boom", 503, "own-5xx", "GET /api/boom 503"),  # the same machine
        ("http://127.0.0.1:5173/api/me", 401, "own-5xx", None),
        ("http://127.0.0.1:5173/api/me", 401, "own-4xx-5xx", "GET /api/me 401"),
        ("http://127.0.0.1:5173/api/me", 200, "own-4xx-5xx", None),
        ("http://127.0.0.1:8000/api/boom", 500, "own-5xx", "GET /api/boom 500"),  # the app's API on its own port
        ("http://localhost:8000/api/boom", 500, "own-5xx", "GET /api/boom 500"),
        ("http://api.example.com/boom", 500, "own-5xx", None),  # another host is another site
        ("https://cdn.example.com/lib.js", 500, "own-4xx-5xx", None),
        ("http://127.0.0.1:5173/favicon.ico", 404, "own-4xx-5xx", None),
        ("http://127.0.0.1:5173/api/boom", 500, "off", None),
    ],
)
def test_which_responses_count(url: str, status: int, mode: Any, said: str | None) -> None:
    from contexer.observer.network import response_error

    assert response_error("GET", url, status, APP, mode) == said


@pytest.mark.parametrize(
    ("url", "kind", "mode", "said"),
    [
        ("http://127.0.0.1:5173/app.js", "script", "own-5xx", "GET /app.js 404"),  # no page can handle its own script missing
        ("http://127.0.0.1:5173/style.css", "stylesheet", "own-5xx", "GET /style.css 404"),
        ("http://127.0.0.1:5173/api/me", "fetch", "own-5xx", None),  # a fetch's 4xx can be the app working
        ("http://127.0.0.1:5173/logo.png", "image", "own-5xx", None),
        ("https://cdn.example.com/lib.js", "script", "own-5xx", None),  # another origin never counts
        ("http://127.0.0.1:5173/app.js", "script", "off", None),
    ],
)
def test_the_apps_own_script_or_stylesheet_missing_counts_by_default(url: str, kind: str, mode: Any, said: str | None) -> None:
    from contexer.observer.network import response_error

    assert response_error("GET", url, 404, APP, mode, kind) == said


@pytest.mark.parametrize(
    ("url", "failure", "mode", "said"),
    [
        ("http://127.0.0.1:5173/api/save", "net::ERR_EMPTY_RESPONSE", "own-5xx", "POST /api/save failed (net::ERR_EMPTY_RESPONSE)"),
        ("http://127.0.0.1:5173/api/save", "net::ERR_ABORTED", "own-5xx", None),  # cancelled by the browser
        ("http://127.0.0.1:5173/api/save", "net::ERR_ABORTED", "own-4xx-5xx", None),
        ("https://analytics.example.com/collect", "net::ERR_BLOCKED_BY_CLIENT", "own-5xx", None),
        ("http://127.0.0.1:5173/api/save", "net::ERR_CONNECTION_RESET", "off", None),
    ],
)
def test_which_failed_requests_count(url: str, failure: str, mode: Any, said: str | None) -> None:
    from contexer.observer.network import failure_error

    assert failure_error("POST", url, failure, APP, mode) == said


class _Message:
    def __init__(self, type: str, text: str, url: str = "", args: int = 0) -> None:  # noqa: A002 - Playwright's name
        self.type = type
        self.text = text
        self.location = {"url": url}
        self.args = [object()] * args


ONE_TIME = "/account/reset/k3y-of-one-use"


def test_a_one_time_link_in_a_path_is_not_quoted() -> None:
    """Whoever reads a report could open it: a reset link, an invitation, a session's id. The rest of the path stays."""
    app = "http://localhost:3000"
    limits = RateLimits()
    limits.saw("GET", app + ONE_TIME, 429, None, app)
    said = [
        response_error("GET", app + ONE_TIME, 500, app, "own-5xx"),
        failure_error("GET", app + ONE_TIME, "net::ERR_EMPTY_RESPONSE", app, "own-5xx"),
        *limits.requests,
    ]
    assert said == ["GET /account/reset/… 500", "GET /account/reset/… failed (net::ERR_EMPTY_RESPONSE)", "GET /account/reset/…"]
    assert response_error("GET", app + "/api/notes/12", 500, app, "own-5xx") == "GET /api/notes/12 500"


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/verify/email/483920", "/verify/…/…"),
        ("/activate/kXpQ", "/activate/…"),
        ("/otp/483920/check", "/otp/…/…"),
        ("/s/eyJhbGciOi.eyJzdWIi.c2ln", "/s/…"),
        ("/api/passwordReset/kXpQ", "/api/passwordReset/…"),
        ("/api/totp/kXpQ", "/api/totp/…"),
        ("/api/loginOtp/483920", "/api/loginOtp/…"),
        ("/api/appReset/kXpQ", "/api/appReset/…"),
        # Words that only have one in them: a repair needs the route.
        ("/api/presets/3/items", "/api/presets/3/items"),
        ("/api/footprint/3", "/api/footprint/3"),
        ("/assets/vendor-3.6.0.min.js", "/assets/vendor-3.6.0.min.js"),
    ],
)
def test_all_that_follows_a_word_of_a_one_time_link_is_hidden(path: str, shown: str) -> None:
    assert without_tokens(path) == shown


def test_a_secret_with_a_word_of_a_one_time_link_in_it_is_masked_whole() -> None:
    """Masked first: with a part of it taken out before, the mask would not find the rest."""
    limits = RateLimits(mask=lambda text: text.replace("abc/invite/def", MASK))
    limits.saw("GET", "http://localhost:3000/in/abc/invite/def", 429, None, "http://localhost:3000")
    limits.saw("GET", "http://localhost:3000/in/abc/invite/def-and-more", 429, None, "http://localhost:3000")
    assert limits.requests == [f"GET /in/{MASK}", "GET /in/…"]


def test_the_browsers_own_lines_about_requests_are_not_console_errors() -> None:
    from contexer.observer.playwright import record_console_error

    sink: list[str] = []
    for message in [
        _Message("error", "Failed to load resource: the server responded with a status of 401 (Unauthorized)", APP + "api/me"),
        _Message("error", "Failed to load resource: net::ERR_CONNECTION_REFUSED", "https://analytics.example.com/c"),
        _Message(
            "error",
            "Access to fetch at 'https://api.example.com/x' from origin 'http://127.0.0.1:5173' has been blocked by CORS "
            "policy: No 'Access-Control-Allow-Origin' header is present on the requested resource.",
            APP,
        ),
    ]:
        record_console_error(message, sink)  # type: ignore[arg-type]
    assert sink == []

    record_console_error(_Message("error", "Failed to load resource: said by the app", APP, args=1), sink)  # type: ignore[arg-type]
    record_console_error(_Message("error", "Uncaught TypeError: x is undefined", APP), sink)  # type: ignore[arg-type]
    assert sink == ["[error] Failed to load resource: said by the app", "[error] Uncaught TypeError: x is undefined"]


# -- contexer.toml ---------------------------------------------------------------------------------


def test_network_errors_is_own_5xx_unless_contexer_toml_says_otherwise(tmp_path: Path) -> None:
    from contexer.config.project import load_project_config

    assert load_project_config(tmp_path).checks.network_errors == "own-5xx"
    (tmp_path / "contexer.toml").write_text('[checks]\nnetwork_errors = "own-4xx-5xx"\n', encoding="utf-8")
    assert load_project_config(tmp_path).checks.network_errors == "own-4xx-5xx"
    (tmp_path / "contexer.toml").write_text('[checks]\nnetwork_errors = "off"\n', encoding="utf-8")
    assert load_project_config(tmp_path).checks.network_errors == "off"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ('[checks]\nnetwork_errors = "5xx"\n', "[checks] network_errors: input should be 'own-5xx', 'own-4xx-5xx' or 'off'"),
        ('[checks]\nnetwork_error = "off"\n', "[checks] network_error is not a setting; did you mean network_errors?"),
        ('[check]\nnetwork_errors = "off"\n', "[check] is not a section; did you mean [checks]?"),
        ('network_errors = "off"\n', "network_errors is outside any section; did you mean [checks] network_errors?"),
    ],
)
def test_a_wrong_network_errors_is_refused_with_what_it_takes(tmp_path: Path, text: str, said: str) -> None:
    from contexer.config.project import ProjectConfigError, load_project_config

    (tmp_path / "contexer.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(tmp_path)
    assert said in str(refused.value)


def test_a_verification_session_replays_with_the_projects_setting(tmp_path: Path) -> None:
    from contexer.evidence.rundir import RunDir
    from contexer.gate.session import VerificationSession

    assert VerificationSession(tmp_path, RunDir.create(tmp_path)).verifier.runner.network_errors == "own-5xx"
    (tmp_path / "contexer.toml").write_text('[checks]\nnetwork_errors = "own-4xx-5xx"\n', encoding="utf-8")
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    assert session.network_errors == "own-4xx-5xx"
    assert session.verifier.runner.network_errors == "own-4xx-5xx"
    assert session.observer.network_errors == "own-4xx-5xx"
