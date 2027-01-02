"""The runner's `on_judged`: called on the page of a check that passed, and never able to change what the check says.

With the real meter in it as well: a look costs the app no request, and leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import re
import threading
import time
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from contexer.look.measure import LookMeter, measure_pages
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult, masked_first
from contexer.verification.routes import Fixture, Route
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

APP = """<!doctype html><html><head><meta charset="utf-8"><title>Hook</title><link rel="icon" href="data:,"></head>
<body><h1>Notes</h1><input aria-label="Code"><button onclick="document.querySelector('h1').textContent='Saved'">Save</button></body></html>
"""
PASSES = Check.model_validate(
    {
        "steps": [{"action": "click", "target": {"role": "button", "name": "Save"}}],
        "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Saved"}],
    }
)
FAILS = Check.model_validate({"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Gone"}]})


@pytest.fixture
def url(tmp_path: Path) -> Iterator[str]:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(APP, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=0.4, settle_ms=50, replay_failed=False)


def verdict(result: CheckResult) -> dict[str, Any]:
    return result.model_dump(exclude={"duration_seconds", "screenshot", "trace"})


async def test_it_is_called_on_the_open_page_of_a_check_that_passed_and_not_of_one_that_failed(
    runner: CheckRunner, url: str, tmp_path: Path
) -> None:
    seen: list[tuple[str, Check, str, Path | None, bool]] = []
    folder = tmp_path / "checks" / "notes"

    async def judged(cid: str, check: Check, page: Any, artifacts_dir: Path | None) -> None:
        shot = (folder / "saves.jpg").is_file()  # the evidence is there before anybody touches the page
        seen.append((cid, check, await page.inner_text("h1"), artifacts_dir, shot))

    runner.on_judged = judged
    results = await runner.run(url, [("saves", PASSES), ("gone", FAILS)], artifacts_dir=folder)
    assert [r.passed for r in results] == [True, False]
    assert seen == [("saves", PASSES, "Saved", folder, True)]


async def test_it_is_carried_over_when_every_wait_is_stretched(runner: CheckRunner, url: str) -> None:
    seen: list[str] = []

    async def judged(cid: str, check: Check, page: Any, artifacts_dir: Path | None) -> None:
        seen.append(cid)

    runner.on_judged = judged
    await runner.run(url, [("saves", PASSES)], timeout_scale=2.0)
    assert seen == ["saves"]


async def test_one_that_fails_or_never_ends_changes_nothing(runner: CheckRunner, url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    [plain] = await runner.run(url, [("saves", PASSES)])

    async def breaks(*_: Any) -> None:
        raise RuntimeError("the look broke")

    def breaks_at_once(*_: Any) -> Any:
        raise RuntimeError("not even a coroutine")

    async def hangs(*_: Any) -> None:
        while True:  # one that will not be cancelled either
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                if gave_up:
                    raise
                gave_up.append(True)

    gave_up: list[bool] = []
    monkeypatch.setattr(runner_module, "JUDGED_SECONDS", 0.3)
    for hook in (breaks, breaks_at_once, hangs):
        runner.on_judged = hook
        began = time.monotonic()
        [result] = await runner.run(url, [("saves", PASSES)])
        assert verdict(result) == verdict(plain)
        assert result.passed
        assert time.monotonic() - began < 15


async def test_what_the_check_typed_from_the_environment_is_masked_in_it(runner: CheckRunner, url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_TEST_CODE", "orchid-lantern-42")
    runner.secrets = ["the-account-password"]
    said: list[str] = []

    async def judged(*_: Any) -> None:
        said.append(masked_first("orchid-lantern-42 and the-account-password"))

    runner.on_judged = judged
    typing = Check.model_validate(
        {
            "steps": [{"action": "fill", "target": {"label": "Code"}, "value": "${CONTEXER_TEST_CODE}"}],
            "expect": [{"kind": "visible", "target": {"role": "heading"}}],
        }
    )
    [result] = await runner.run(url, [("types", typing)])
    assert result.passed, result.summary()
    assert len(said) == 1
    assert "orchid" not in said[0] and "account" not in said[0]


async def test_the_password_in_the_address_of_the_app_is_masked_in_it(runner: CheckRunner, url: str) -> None:
    said: list[str] = []

    async def judged(*_: Any) -> None:
        said.append(masked_first("the feed is at orchid-lantern-42"))

    runner.on_judged = judged
    [result] = await runner.run(url.replace("://", "://ada:orchid-lantern-42@"), [("saves", PASSES)])
    assert result.passed, result.summary()
    assert len(said) == 1 and "the feed" in said[0] and "orchid" not in said[0]


# -- what a look costs the app ------------------------------------------------------------------------------------


class Served:
    """An app on a real port that says which requests reached it, with a limit on how many its API answers."""

    def __init__(self, pages: Mapping[str, tuple[str, str]], allowed: int = 1000) -> None:
        self.asked: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = self.path.partition("?")[0]
                outer.asked.append(f"{self.command} {path}")
                self.rfile.read(int(self.headers.get("content-length") or 0))
                kind, body = pages.get(path, ("application/json", "[]"))
                over = path.startswith("/api/") and len(outer.api) > allowed
                self.send_response(429 if over else 200)
                if over:
                    self.send_header("retry-after", "90")
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body.encode())))
                self.end_headers()
                with contextlib.suppress(ConnectionError):
                    self.wfile.write(body.encode())

            do_POST = do_GET

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/"

    @property
    def api(self) -> list[str]:
        return [one for one in self.asked if " /api/" in one]

    def __enter__(self) -> Served:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._server.shutdown()
        self._server.server_close()


def page(html: str) -> tuple[str, str]:
    return "text/html; charset=utf-8", f"<!doctype html><html><head><meta charset=utf-8><link rel=icon href='data:,'></head><body>{html}</body></html>"


# As an app does it whose list for a phone and list for a desk are two components: each loads its data when it is shown.
NOTES = page("""<h1>Notes</h1><button onclick="document.querySelector('h1').textContent='Saved'">Save</button><p id=state></p><script>
const load = async () => { const answer = await fetch('/api/notes'); state.textContent = answer.ok ? 'Ready' : 'Too many requests'; };
matchMedia('(min-width: 800px)').addEventListener('change', load); load();</script>""")
SAVES = Check.model_validate(
    {"steps": PASSES.model_dump()["steps"], "expect": [*PASSES.model_dump()["expect"], {"kind": "visible", "target": {"text": "Ready"}}]}
)


async def test_a_look_uses_up_nothing_of_the_apps_limit_on_requests() -> None:
    calls: dict[bool, int] = {}
    for looked in (False, True):
        meter = LookMeter(widths=[375, 768, 1280])
        with Served({"/": NOTES}, allowed=12) as app:
            # Room for a slow machine: a check that runs out of time is replayed, and loads the page once more.
            runner = CheckRunner(action_timeout=15.0, expect_timeout=15.0, settle_ms=50)
            runner.on_judged = meter.judged if looked else None
            results = await runner.run(app.url, [(f"AC-{n}", SAVES) for n in range(8)])
            calls[looked] = len(app.api)
        assert [r.passed for r in results] == [True] * 8, [r.summary() for r in results if not r.passed]
        assert [len(look.pages) for look in meter.looks] == ([3] * 8 if looked else [])
    assert calls == {False: 8, True: 8}


# Everything a page can ask its server for when its layout changes, and what it does when one of them fails.
ASKS = page("""<h1>Notes</h1><iframe name=away hidden></iframe><form id=f method=post action=/api/form target=away></form><script>
const failed = () => { document.querySelector('h1').textContent = 'Offline'; };
matchMedia('(min-width: 800px)').addEventListener('change', () => {
  fetch('/api/fetch').then((r) => { if (!r.ok) throw new Error('no'); });
  fetch('/api/kept', { method: 'POST', body: '{}', keepalive: true }).catch(failed);
  const old = new XMLHttpRequest(); old.onerror = failed; old.open('GET', '/api/xhr'); old.send();
  new EventSource('/api/events').onerror = failed;
  navigator.sendBeacon('/api/beacon', 'x');
  const live = new WebSocket(location.origin.replace('http', 'ws') + '/api/live'); live.onerror = live.onclose = failed;
  f.submit();
  window.open('/api/window');
  const sheet = document.createElement('link'); sheet.rel = 'stylesheet'; sheet.href = '/narrow.css'; document.head.append(sheet);
  const more = document.createElement('script'); more.src = '/more.js'; document.head.append(more);
  const photo = new Image(); photo.src = '/photo.svg'; photo.width = photo.height = 40; photo.alt = 'Photo'; document.body.append(photo);
}, { once: true });</script>""")
ASSETS = {
    "/": ASKS,
    "/narrow.css": ("text/css", "h1{color:#224466}"),
    "/more.js": ("text/javascript", "document.body.append(Object.assign(document.createElement('p'), { textContent: 'Loaded late' }))"),
    "/photo.svg": ("image/svg+xml", "<svg xmlns='http://www.w3.org/2000/svg' width='9' height='9'><rect width='9' height='9'/></svg>"),
}
STILL_NOTES = Check.model_validate(
    {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Notes"}, {"kind": "no_errors"}]}
)


class StyledMeter(LookMeter):
    """It looks at ASKS when the style that page asked for is there. A look itself waits a tenth of a second for what a new size
    sets off, and a busy computer has answered no style by then."""

    async def _settled(self, world: Any, *given: Any, **how: Any) -> Any:
        for frame in world.page.frames:
            if frame.url.startswith("http") and await frame.query_selector("#f"):
                await frame.wait_for_function("() => { const link = document.querySelector('link[rel=stylesheet]'); return link && link.sheet; }")
        return await super()._settled(world, *given, **how)


async def test_what_a_look_holds_back_never_leaves_and_leaves_nothing_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[Any] = []
    asyncio.get_running_loop().set_exception_handler(lambda _, context: said.append(context))
    others = asyncio.all_tasks()
    meter = StyledMeter(widths=[375])
    with Served(ASSETS) as app:
        runner = CheckRunner(action_timeout=1.0, expect_timeout=0.4, settle_ms=50, replay_failed=False)
        runner.network_errors = "own-4xx-5xx"
        [plain] = await runner.run(app.url, [("opens", STILL_NOTES)])
        app.asked.clear()
        runner.on_judged = meter.judged
        [looked] = await runner.run(app.url, [("opens", STILL_NOTES)])
        await asyncio.sleep(0.2)
        assert sorted(app.asked) == ["GET /", "GET /more.js", "GET /narrow.css", "GET /photo.svg"]
    assert verdict(looked) == verdict(plain) and looked.passed
    [seen] = meter.looks[0].pages
    names = {u.value: u.element.name for u in seen.used if u.prop == "colour"}
    assert names["#224466"] == "Notes"  # the style came, and no request failed: it would read "Offline"
    assert seen.elements >= 5 and not seen.problems
    gc.collect()
    assert asyncio.all_tasks() == others and said == []


async def test_pages_load_their_data_and_ask_for_nothing_more_while_they_are_measured() -> None:
    meter = StyledMeter(widths=[375, 1280])
    theme = Route("/narrow.css", "path", Fixture("theme.json", 200, {"content-type": "text/css"}, b"h1{color:#553311}"), re.compile("/narrow.css"))
    with Served({**ASSETS, "/notes": NOTES}) as app:
        await measure_pages(app.url, ["/", "/notes"], meter, routes=[theme])
        assert app.api == ["GET /api/notes"] and "GET /narrow.css" not in app.asked
    first, notes = meter.looks
    assert [u.element.name for u in first.pages[0].used if u.value == "#553311"] == ["Notes"]  # `[checks.routes]` still answers
    assert [seen.elements for seen in notes.pages] == [5, 5]  # the page, its heading, its button and what the data says
    assert [look.problem for look in meter.looks] == ["", ""]


async def test_a_frame_of_the_app_asks_for_nothing_either() -> None:
    """The frame hears of the new width as the page does, and what it asks for by itself is held as the page's is."""
    kind, html = ASKS
    # It has its size before its address. One that loads before the page is laid out is narrow at first: it hears of a new width while
    # the page still opens, and asks for everything then, which no look can hold.
    sized = "<script>const inside = document.querySelector('iframe'); inside.getBoundingClientRect(); inside.src = '/inside';</script>"
    framed = {**ASSETS, "/": page(f"<h1>Shop</h1><iframe style='width:100vw;height:400px;border:0'></iframe>{sized}"), "/inside": (kind, html)}
    meter = StyledMeter(widths=[375])
    with Served(framed) as app:
        await measure_pages(app.url, ["/"], meter)
        await asyncio.sleep(0.2)
        assert "GET /inside" in app.asked and "GET /narrow.css" in app.asked and app.api == []
    [seen] = meter.looks[0].pages
    assert meter.looks[0].problem == ""
    assert [u.element.name for u in seen.used if u.value == "#224466"] == ["Notes"]  # it would read "Offline" if one had failed


async def test_a_service_worker_lets_none_of_them_through() -> None:
    worker = (
        "self.addEventListener('install', () => self.skipWaiting()); self.addEventListener('activate', (e) => e.waitUntil(clients.claim()));"
        "self.addEventListener('fetch', (e) => e.respondWith(fetch(e.request)))"
    )
    kind, html = ASKS
    pages = {**ASSETS, "/": (kind, html.replace("</body>", "<script>navigator.serviceWorker.register('/sw.js')</script></body>")), "/sw.js": ("text/javascript", worker)}
    meter = LookMeter(widths=[375])
    with Served(pages) as app:
        await measure_pages(app.url, ["/"], meter)
        assert "GET /sw.js" in app.asked and "GET /narrow.css" in app.asked and app.api == []
    assert meter.looks[0].problem == ""


async def test_a_page_of_another_site_is_not_shown_to_it(runner: CheckRunner) -> None:
    seen: list[str] = []

    async def judged(cid: str, check: Check, page: Any, artifacts_dir: Path | None) -> None:
        seen.append(cid)

    runner.on_judged = judged
    pays = Check.model_validate(
        {
            "steps": [{"action": "click", "target": {"role": "link", "name": "Pay"}}],
            "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Bank"}],
        }
    )
    opens = Check.model_validate({"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading"}}]})
    with Served({"/": page("<h1>Bank</h1>")}) as bank, Served({"/": page(f"<h1>Shop</h1><a href='{bank.url}'>Pay</a>")}) as shop:
        results = await runner.run(shop.url, [("pays", pays), ("opens", opens)])
    assert [r.passed for r in results] == [True, True]
    assert seen == ["opens"]
