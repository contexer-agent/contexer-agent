"""A page is read after it has loaded what it shows, not while its loading screen is up.

Seen on a real app: the dashboard showed a splash until it had fetched the session, the page was read half a
second after it started loading, and checks were drafted from the splash: no menu, no link to follow.
"""

from __future__ import annotations

import http.server
import socketserver
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from contexer.appserver import RunningApp
from contexer.browser.launch import chromium
from contexer.evidence import RunDir
from contexer.gate.grounding import links_in, links_the_goal_names, read_goal_pages
from contexer.gate.session import VerificationSession
from contexer.observer import playwright as playwright_module
from contexer.observer.playwright import PlaywrightObserver

# Shows "Loading" until /session answers, then the menu, as a client-rendered app does.
SLOW_SHELL = b"""<!doctype html><title>Shop</title><div id="root"><p>Loading</p></div>
<script>
fetch("/session").then(r => r.json()).then(() => {
  document.getElementById("root").innerHTML =
    '<nav><a href="/dashboard/opportunities">Opportunities</a></nav><h1>Overview</h1>';
});
</script>"""

# Runs its own script for three seconds, in pieces, and asks for its data only then: nothing is open in the meantime (#419).
BUSY = b"""<!doctype html><title>Loans</title><div id="root"><h2>Bank</h2><p>Analyzing your financial data...</p></div><script>
const until = performance.now() + 3000;
const work = () => { const at = performance.now(); while (performance.now() - at < 120); performance.now() < until ? setTimeout(work) : ask(); };
const ask = () => fetch("/session").then(r => r.json()).then(() => {
  document.getElementById("root").innerHTML = '<h1>Saved loans</h1><button>Add loan</button>'; });
work();
</script>"""

# Loads for ever, as a page whose server never has an answer does; and a page that is there, with one part that is not.
FOR_EVER = b"<!doctype html><title>App</title><div><img alt=''><p>Loading...</p></div>"
ONE_PART = b"""<!doctype html><title>App</title><h1>Overview</h1><form><input name=q><input name=r></form><p>%s</p>
<section aria-busy="true">Loading the feed</section>""" % (b"Words of the page. " * 40)

NEVER_ANSWERS = b"<!doctype html><title>App</title><p>Loading...</p><script>fetch('/open')</script>"
IDLE_REPLACED = b"<!doctype html><title>App</title><h1>Loans</h1><p>Car loan</p><script>window.requestIdleCallback=()=>0</script>"
STANDING = {"/busy": BUSY, "/for-ever": FOR_EVER, "/one-part": ONE_PART, "/never-answers": NEVER_ANSWERS, "/idle-replaced": IDLE_REPLACED}

# Asks the server again and again, as a page with a live feed does: it is never quiet.
NEVER_QUIET = b"""<!doctype html><title>Feed</title><h1>Feed</h1>
<script>setInterval(() => fetch("/tick"), 100);</script>"""

# Asks who is there, and goes on to onboarding when the answer comes, as a client-rendered app does.
GUARDED = b"""<!doctype html><title>App</title><div id="root"><p>Loading</p></div><script>
fetch("/compiled").then(() => { history.replaceState({}, "", "/onboarding?token=abc123#one");
  document.getElementById("root").innerHTML = '<h1>Finish your profile</h1>'; });
</script>"""


class _Quick(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _App(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("location", "/onboarding?token=abc123")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        if self.path == "/compiled":
            time.sleep(8.0)  # longer than a page is waited on to be quiet
            body, kind = b"{}", "application/json"
        elif self.path == "/profile":
            body, kind = GUARDED, "text/html"
        elif self.path == "/session":
            time.sleep(1.5)
            body, kind = b'{"user": "sam"}', "application/json"
        elif self.path == "/tick":
            body, kind = b"{}", "application/json"
        elif self.path == "/open":
            time.sleep(20.0)  # longer than the page is waited for
            body, kind = b"{}", "application/json"
        elif self.path in STANDING:
            body, kind = STANDING[self.path], "text/html"
        elif self.path == "/feed":
            body, kind = NEVER_QUIET, "text/html"
        else:
            body, kind = SLOW_SHELL, "text/html"
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def app() -> Iterator[str]:
    server = _Quick(("127.0.0.1", 0), _App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.anyio
async def test_a_page_is_read_after_its_loading_screen(app: str) -> None:
    seen = await PlaywrightObserver().observe(app + "/dashboard", screenshot=False)

    assert seen.success
    assert "Overview" in seen.visible_text and "Loading" not in seen.visible_text
    assert 'link "Opportunities"' in seen.ui_snapshot
    # What the draft needs: the link a goal names in words is there to be followed.
    links = links_in(seen.html, seen.url)
    assert links_the_goal_names("On the opportunities page each card shows its date once", links, seen.url) == [
        "/dashboard/opportunities"
    ]


@pytest.mark.parametrize(("path", "shows"), [("/moved", "Overview"), ("/profile", "Finish your profile")])
@pytest.mark.anyio
async def test_the_page_a_draft_is_made_from_is_the_one_the_app_goes_on_to(app: str, path: str, shows: str) -> None:
    seen = await PlaywrightObserver().observe(app + path, screenshot=False, patient=True)

    assert seen.success and shows in seen.visible_text
    assert (seen.url, seen.landed_url) == (app + path, app + "/onboarding")  # and no token (#342)


@pytest.mark.anyio
async def test_a_draft_waits_for_a_page_that_is_busy_before_it_asks_for_its_data(app: str) -> None:
    seen = await PlaywrightObserver().observe(app + "/busy", screenshot=False, patient=True)
    assert "Saved loans" in seen.visible_text and "Analyzing" not in seen.outline and not seen.loading


_MENU = "<nav>" + "".join(f"<a href='#'>Section number {n}</a> " for n in range(14)) + "</nav>"
_SPIN = "<div role=progressbar style='width:9px;height:9px'></div>"


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ("<p>Analyzing your data...</p>", "screen"),
        ("<div><svg width=16 height=16></svg> Loading...</div>", "screen"),
        ("<p>Loading<span>.</span><span>.</span><span>.</span></p>", "screen"),
        ("<p>Loading your data<span class=dots></span></p>", "screen"),
        ("<p>Loading your loans<br>This takes a moment</p>", "screen"),
        ("<p>Cargando...</p>", "screen"),
        ("<h1>Money</h1><p>Loading</p>", "screen"),
        # What stands around the page is no page yet: seen live with a header of three buttons.
        ("<nav><input type=search placeholder=Search></nav><p>Loading...</p>", "screen"),
        ("<header><button>Search</button><button>C</button></header><main><h2>Bank</h2><p>Analyzing your financial data...</p></main>", "screen"),
        (f"{_MENU}<p>Loading...</p>", "screen"),
        (f"{_MENU}<main>{_SPIN}</main>", "screen"),
        # It may be loading, and that is no more than a guess: waited for a little, and nothing is said.
        ("<p>Analyzing your financial data</p>", "part"),
        (f"<h1>Loans</h1><p>Car loan</p>{_SPIN}", "part"),
        ("<h1>Loans</h1>" + "<p>Car loan at 4.5%</p>" * 20 + _SPIN, "part"),
        ("<h1>Loans</h1><label>Loan name <input></label><p>Loading...</p>", "part"),
        ("<h1>Orders</h1>" + "<p>Order 4711, sent on Monday</p>" * 20 + "<p>Loading...</p>", "part"),
        ("<div id=root></div>", "part"),
        ("<main><div style='width:300px;height:20px;background:#ddd'></div></main>", "part"),
        # A word that ends so and three dots are a guess too, when there is something to press.
        ("<h1>Report</h1><p>Drafting a summary...</p><button>Stop</button>", "part"),
        # Finished pages.
        ("<h1>Notes</h1><p>Nothing here yet...</p><button>Add</button>", ""),
        ("<h1>Orders</h1><p>Pending approval...</p><button>Remind</button>", ""),
        ("<h1>Chat</h1><p>Waiting for the first message...</p>", ""),
        ("<h1>Reports</h1><p>Coming soon...</p>", ""),
        ("<h1>Loans</h1><p>Car loan</p><button>New loan\u2026</button>", ""),
        ("<h1>Notes</h1><p>Buy milk and\u2026</p>", ""),
        ("<h1>Loading dock 4</h1><p>2 trucks</p>", ""),
        ("<h1>Tasks</h1><ul><li>Buy milk</li></ul><button>Add</button>", ""),
        ("<h1>Orders</h1>" + "<p>Order 4711, sent on Monday</p>" * 20 + "<p>Loading more...</p>", ""),
        ("<p>There is nothing here.</p>", ""),
    ],
)
@pytest.mark.anyio
async def test_what_tells_a_loading_screen_from_a_page(body: str, says: str) -> None:
    async with chromium() as browser:
        page = await browser.new_page()
        await page.set_content(f"<!doctype html><title>App</title>{body}")
        assert await playwright_module._loading(page) == says


@pytest.mark.anyio
async def test_a_request_that_never_ends_does_not_hide_that_the_page_loads(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playwright_module, "DRAFT_LIMIT", 4.0)
    monkeypatch.setattr(playwright_module, "SETTLE_LIMIT_MS", 1000)
    seen = await PlaywrightObserver().observe(app + "/never-answers", screenshot=False, patient=True)
    assert seen.success and seen.loading


@pytest.mark.anyio
async def test_a_page_cannot_make_it_say_that_it_loads(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """``requestIdleCallback`` is the page's to replace. What cannot be asked is not known, and that is not said of it."""
    monkeypatch.setattr(playwright_module, "DRAFT_LIMIT", 4.0)
    monkeypatch.setattr(playwright_module, "_ASK_LIMIT", 0.5)
    seen = await PlaywrightObserver().observe(app + "/idle-replaced", screenshot=False, patient=True)
    assert seen.success and not seen.loading


@pytest.mark.parametrize(("path", "loading"), [("/for-ever", True), ("/one-part", False)])
@pytest.mark.anyio
async def test_a_page_that_loads_for_ever_is_read_when_the_time_is_up(app: str, path: str, loading: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playwright_module, "DRAFT_LIMIT", 4.0)
    monkeypatch.setattr(playwright_module, "_SHOWN_LIMIT", 1.0)
    started = time.monotonic()
    seen = await PlaywrightObserver().observe(app + path, screenshot=False, patient=True)
    assert seen.success and seen.loading is loading and time.monotonic() - started < 15


@pytest.mark.anyio
async def test_a_page_that_opened_late_is_still_looked_at(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dev server on a busy computer may take longer to open a page than a draft waits for it to load."""
    monkeypatch.setattr(playwright_module, "DRAFT_LIMIT", 0.0)
    monkeypatch.setattr(playwright_module, "_SHOWN_LIMIT", 2.0)
    seen = await PlaywrightObserver().observe(app + "/for-ever", screenshot=False, patient=True)
    assert seen.success and seen.loading
    assert not (await PlaywrightObserver().observe(app + "/one-part", screenshot=False, patient=True)).loading


@pytest.mark.anyio
async def test_a_draft_from_a_loading_screen_says_so(app: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live: "Drafted from: /dashboard/profile", and what was read of it was "Analyzing your financial data..."."""
    monkeypatch.setattr(playwright_module, "DRAFT_LIMIT", 4.0)
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    running = RunningApp(url=app, kind="static")
    await session.observe_to_draft(running)
    grounding = await read_goal_pages(session, running, "On /for-ever each loan can be edited")
    assert grounding.pages[1] == "/for-ever (it was still loading)" and "it was still loading" not in grounding.pages[0]
    assert "The page at /for-ever, which was still loading when it was read:" in grounding.ui_snapshot
    # The page the app starts on is said of in the same way: the model reads the text, not the list of pages.
    first = RunningApp(url=f"{app}/for-ever", kind="static")
    load = await session.observe_to_draft(first)
    said = "This page was still loading when it was read"
    assert load is not None and said in load.ui_snapshot and said in (await read_goal_pages(session, first, "Loans")).ui_snapshot


@pytest.mark.anyio
async def test_a_page_that_is_never_quiet_is_still_read_in_bounded_time(app: str) -> None:
    started = time.monotonic()
    seen = await PlaywrightObserver().observe(app + "/feed", screenshot=False)

    assert seen.success and "Feed" in seen.visible_text
    assert time.monotonic() - started < 20  # the wait for quiet has a limit of its own
