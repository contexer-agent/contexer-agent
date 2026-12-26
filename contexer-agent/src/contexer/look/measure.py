"""Measure how a page looks, at each width. The page is of no use to anybody afterwards: whoever opened it closes it.

The page is one a check already has open (:meth:`LookMeter.judged`, the runner's ``on_judged``) or one opened by
its path (:func:`measure_pages`). Each width is a resize, a wait until the page stands still, and ``facts.js``.

Four things keep it honest and cheap:

- It costs the app nothing: from the start of a look the page gets no answer to what it asks its server for by itself
  (:func:`_hold_requests`).
- The script runs in an isolated world through CDP: it sees the page's elements and not the page's JavaScript, so a page
  that replaces ``getComputedStyle`` cannot fool it, and a content policy does not stop it.
- A problem counts only when a second look, a moment later, sees it too. A page that is still moving is no finding.
- Everything has a time limit and nothing here raises for a page: what went wrong is the look's ``problem``.

Every name, id, class and font comes from the page. It is masked here, whole, and then cut.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Coroutine, Iterable, Sequence
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote, urljoin, urlsplit
from weakref import WeakSet

from contexer.browser.launch import chromium, close_browser
from contexer.look.models import DEFAULT_WIDTHS, Look, Looks, PageFacts
from contexer.observer.network import RateLimits, site, watch_rate_limits
from contexer.verification.checks import Check, mask_here

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page
    from playwright.async_api import Route as Asked

    from contexer.verification.routes import Route

logger = logging.getLogger(__name__)

FOLDER = "look"
MAX_ELEMENTS = 6000  # over twice what the largest page tried had (Wikipedia, 2,500), and read in half a second
PAGE_SECONDS = 12.0  # for one page, all widths together: a usual one takes under 1 s and the slowest tried took 7 s
VIEWPORT = (1280, 800)  # what a check runs at (verification/runner.py), so a page is opened as a check opens it
_HEIGHTS = {375: 812, 768: 1024}  # of a usual phone and tablet; for any other width that of VIEWPORT
# How much of a text the script returns: five times what is kept of a name, so that a secret which starts in that part is
# mostly there whole to be masked. A text this long was cut, perhaps in the middle of one: `_cleaner` drops its last word.
_TEXT = 400
_LONGEST = {"tag": 40, "role": 40, "name": 80, "id": 60}  # enough for a person to find the element by
_CLASSES, _CLASS = 8, 40  # enough for the class of a component beside those of a utility library, which come in dozens
_AGAIN_SECONDS = 0.15  # between the two looks a problem has to be in: nine frames, so a page caught in a move has moved on
_SETTLE_MS = 1500  # as verification/access.py waits for a page that never goes quiet
_SHOT_QUALITY, _SHOT_MS = 70, 5000  # to recognise the page by, not to judge it; one takes about 50 ms, and a look can do without

# What a page asks its server for by itself, in Playwright's words for it. All else it loads is how it looks.
_DATA = frozenset({"fetch", "xhr", "eventsource", "websocket", "ping"})
_HOLDING: WeakSet[Page] = WeakSet()  # the pages whose requests are held: they stay held until the page closes

# Playwright holds the sockets only of a page that is not open yet. This one never opens, as with a server that is slow.
# A window the page opens would ask for its address, and for all that is in it: it gets none, as from a popup blocker.
_NO_SOCKETS_JS = """() => {
  const Held = class WebSocket extends EventTarget {
    constructor(url) { super(); this.url = String(new URL(url, location.href)); }
    readyState = 0; bufferedAmount = 0; extensions = ""; protocol = ""; binaryType = "blob";
    onopen = null; onmessage = null; onerror = null; onclose = null;
    send() { throw new DOMException("Still in CONNECTING state.", "InvalidStateError"); }
    close() { this.readyState = 3; }
  };
  ["CONNECTING", "OPEN", "CLOSING", "CLOSED"].forEach((name, n) => { Held[name] = Held.prototype[name] = n; });
  window.WebSocket = Held;
  window.open = () => null;
}"""

# Wait until the page stands still, and make it: an animation that ends is ended, one that never does is taken off,
# as Playwright does for a screenshot. Each wait ends by itself, because a page may never draw a frame: two frames take
# 33 ms, a font may take as long as a page has to settle (_SETTLE_MS), and in 100 ms a script has answered the resize.
_STILL_JS = """async () => {
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  const frames = () => Promise.race([new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))), wait(500)]);
  const roots = (from) => [from, ...[...from.querySelectorAll("*")].flatMap((el) => (el.shadowRoot ? roots(el.shadowRoot) : []))];
  const still = () => {
    for (const root of roots(document)) for (const moving of root.getAnimations()) {
      if (!(moving.timeline instanceof DocumentTimeline)) continue; // it follows the scroll, not the clock: it stands still
      try {
        if (Number.isFinite(moving.effect.getComputedTiming().endTime)) moving.finish();
        else moving.cancel();
      } catch { /* its element is gone, or it cannot be ended: it is measured as it is */ }
    }
  };
  scrollTo({ left: 0, top: 0, behavior: "instant" });
  await Promise.race([document.fonts.ready, wait(1500)]);
  await frames();
  still();
  await wait(100);
  still();
  await frames();
  still();
}"""


@cache
def _facts_js() -> str:
    return files("contexer.look").joinpath("facts.js").read_text(encoding="utf-8")


class LookMeter:
    """Measures pages and keeps the looks. ``folder`` is the run folder the pictures go into (``look/``)."""

    def __init__(self, folder: Path | None = None, widths: Sequence[int] = DEFAULT_WIDTHS, *, shots: bool = True, limit: float = PAGE_SECONDS) -> None:
        self.looks: list[Look] = []
        self.folder = folder
        self.widths = list(widths)
        self.shots = shots
        self.limit = limit  # seconds for one page, all widths together
        self._pictures = 0

    async def judged(self, criterion_id: str, check: Check, page: Page, artifacts_dir: Path | None) -> None:
        """The runner's hook: the page of a check that passed, before its context closes.

        A check that is replayed again replaces the look it left before, and its pictures.
        """
        # The folder of a check's evidence is named after its contract (evidence/rundir.py: RunDir.checks_dir).
        after = f"{artifacts_dir.name}/{criterion_id}" if artifacts_dir is not None else criterion_id
        as_opened = all(step.action == "goto" for step in check.steps)
        look = await self._look(page, after=after, as_opened=as_opened, missing=False)
        for place, earlier in enumerate(self.looks):
            if earlier.after == after:
                self._forget_pictures(earlier)
                self.looks[place] = look
                return
        self.looks.append(look)

    async def measure(self, page: Page, *, after: str = "", as_opened: bool = True, missing: bool = False) -> Look:
        """Measure ``page`` as it is now, at every width, and keep the look. It is left at the last width, with its requests held."""
        look = await self._look(page, after=after, as_opened=as_opened, missing=missing)
        self.looks.append(look)
        return look

    def result(self, why: str = "") -> Looks:
        return Looks(looks=list(self.looks), widths=list(self.widths), why=why)

    async def _look(self, page: Page, *, after: str, as_opened: bool, missing: bool) -> Look:
        look = Look(path=page_of(page.url), after=after, as_opened=as_opened, missing=missing)
        done: list[tuple[PageFacts, str]] = []
        stopped = await _bounded(self._measure(page, done), self.limit)
        for seen, shot in list(done):  # when time ran out, the widths that were done are kept
            look.pages.append(seen)
            if shot:
                look.shots[seen.width] = shot
        look.problem = self._left_out(look.pages, stopped)
        return look

    def _left_out(self, pages: Sequence[PageFacts], stopped: str) -> str:
        """Why a look is not all it should be, in our own words; '' when it is. What was done counts all the same."""
        if not pages:
            return stopped or "nothing could be measured"
        said = [f"only {len(pages)} of {len(self.widths)} widths {'was' if len(pages) == 1 else 'were'} measured: {stopped}"] if stopped else []
        if any(seen.truncated for seen in pages):
            said.append("it has too many elements, so only a part of it was looked at")
        if empty := [str(seen.width) for seen in pages if not seen.elements]:
            said.append(f"nothing was to be seen at {' and '.join(empty)} px")
        return "; ".join(said)

    async def _measure(self, page: Page, done: list[tuple[PageFacts, str]]) -> None:
        clean = _cleaner()
        await _hold_requests(page)
        # A pointer left on the button the check clicked shows its hover colour, which no page has when it opens.
        await page.mouse.move(-10, -10)
        for width in self.widths:
            height = _HEIGHTS.get(width, VIEWPORT[1])
            await page.set_viewport_size({"width": width, "height": height})
            await _in_isolation(page, _STILL_JS)
            options = {"width": width, "height": height, "elements": MAX_ELEMENTS, "text": _TEXT}
            seen = await _in_isolation(page, _facts_js(), options)
            if seen["problems"]:
                await asyncio.sleep(_AGAIN_SECONDS)
                before = Counter(_which(problem) for problem in seen["problems"])
                seen = await _in_isolation(page, _facts_js(), options)
                seen["problems"] = [problem for problem in seen["problems"] if _take(before, _which(problem))]
            facts = PageFacts.model_validate(clean(seen))
            done.append((facts, await self._picture(page, width)))

    async def _picture(self, page: Page, width: int) -> str:
        """A picture of the screen as it was measured: its path in the run folder, '' when there is none."""
        if self.folder is None or not self.shots:
            return ""
        self._pictures += 1
        name = f"{FOLDER}/{self._pictures:03d}-{width}.jpg"
        try:
            (self.folder / FOLDER).mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(self.folder / name), type="jpeg", quality=_SHOT_QUALITY, timeout=_SHOT_MS)
        except Exception as exc:  # noqa: BLE001 - the numbers count without it
            logger.debug("A picture at %s px was skipped: %s", width, type(exc).__name__)
            return ""
        return name

    def _forget_pictures(self, look: Look) -> None:
        for name in look.shots.values():
            try:
                (cast(Path, self.folder) / name).unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("An older picture stayed: %s", type(exc).__name__)


async def measure_pages(
    base_url: str,
    paths: Iterable[str],
    meter: LookMeter,
    *,
    storage_state: dict[str, Any] | None = None,
    routes: Sequence[Route] = (),
    headless: bool = True,
    navigation_timeout: float = 15.0,
    timeout_scale: float = 1.0,
    pause: float = 0.0,
) -> None:
    """Open each path of the app once, the way a check opens it, and measure it. Each path leaves one look in ``meter``.

    Each has a context of its own, as each check has, and it is the context that is closed: see :func:`_hold_requests`.
    The next path is asked for when the one before it is measured, so ``paths`` can end early. ``pause``: seconds between
    two pages, as between two checks (``[checks] pause``).

    A page that does not open is a look with a ``problem``, and so is one the app answers with an error for: an error page
    is not how the app looks. An address the app says it has no page at is marked ``missing``. Only a browser that does
    not start raises.
    """
    from contexer.verification.routes import install_routes  # it reads config/, which reads checks.py

    asked: set[str] = set()
    async with chromium(headless) as browser:
        for path in paths:
            if path in asked:
                continue
            asked.add(path)
            if pause > 0 and meter.looks:
                await asyncio.sleep(pause)
            context = await browser.new_context(
                viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]}, ignore_https_errors=True, storage_state=cast(Any, storage_state)
            )
            try:
                if routes:
                    await install_routes(context, routes, base_url, [])
                await _open_and_measure(context, base_url, path, meter, navigation_timeout * timeout_scale)
            finally:
                await close_browser(context)


_NO_PAGE = (404, 410)  # what a server answers where it has no page; any other error is of a page that is there


async def _open_and_measure(context: BrowserContext, base_url: str, path: str, meter: LookMeter, seconds: float) -> None:
    address = urljoin(base_url, path)
    page: Page | None = None
    problem = ""
    status = 0
    limits = RateLimits()
    try:
        if site(address) != site(base_url):
            problem = "the page is not the app's"
        else:
            page = await context.new_page()
            watch_rate_limits(page, base_url, limits)
            answer = await page.goto(address, wait_until="load", timeout=seconds * 1000)
            status = answer.status if answer is not None else 0
            try:
                await page.wait_for_load_state("networkidle", timeout=_SETTLE_MS * 2)
            except Exception:  # noqa: BLE001 - a page that polls never goes idle
                await page.wait_for_timeout(_SETTLE_MS)
            if site(page.url) != site(base_url):
                problem = "it led to a page that is not the app's"
            elif status >= 400 and status not in _NO_PAGE:
                problem = f"the app answered with an error ({status})"
            elif limits.requests:  # the page is there without its data, or without a style
                problem = "the app limits how many requests it answers (429)"
    except Exception as exc:  # noqa: BLE001 - one page that does not open is no reason to leave the others out
        logger.debug("A page could not be opened: %s", type(exc).__name__)
        problem = f"the page did not open ({type(exc).__name__})"
    if page is not None and not problem:
        await meter.measure(page, missing=status in _NO_PAGE)
    else:
        meter.looks.append(Look(path=page_of(address), problem=problem))


# -- the page's requests ------------------------------------------------------------------------------------------


async def _hold_requests(page: Page) -> None:
    """From now until it closes, ``page`` gets no answer to what it asks its server for by itself.

    A page that loads its data again when its layout changes would use up the app's limit on requests with every look, so
    that a check after it is answered 429, and it could change something on the server. Its requests are not refused
    either: an error is not how the page looks. Documents, styles, scripts, pictures and fonts go to the routes there are
    (``[checks.routes]``) and out. Not held: a socket or a window opened in a frame, a socket opened in a worker, a window
    that a link or a form opens, and what a worker of a page with a service worker fetches.

    Whoever opened the page has to close its context. When only the page is closed, the browser lets out what was held.
    """
    if page in _HOLDING:
        return
    closed = asyncio.Event()
    page.once("close", lambda _: closed.set())

    async def hold(asked: Asked) -> None:
        if asked.request.resource_type in _DATA or asked.request.method != "GET":
            # Playwright keeps a task for each request until it hears of it. After the page has closed `fallback` sends
            # nothing: it only ends that task.
            await closed.wait()
        await asked.fallback()

    await page.route("**/*", hold)
    # A service worker asks in the page's place, and past the route. This holds as long as the session, so it stays open.
    session = await page.context.new_cdp_session(page)
    await session.send("Network.enable")
    await session.send("Network.setBypassServiceWorker", {"bypass": True})
    await page.evaluate(_NO_SOCKETS_JS)
    _HOLDING.add(page)


# -- running a script ----------------------------------------------------------------------------------------------


async def _in_isolation(page: Page, script: str, argument: Any = None) -> Any:
    """What ``script`` returns, run in a JavaScript world of its own that shares only the page's elements."""
    session = await page.context.new_cdp_session(page)
    try:
        frame = (await session.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
        world = await session.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "contexer-look"})
        answer = await session.send(
            "Runtime.evaluate",
            {
                "expression": f"({script})({json.dumps(argument)})",
                "contextId": world["executionContextId"],
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
    finally:
        try:
            await session.detach()
        except Exception:  # noqa: BLE001 - the page went away, and the session with it
            pass
    if "exceptionDetails" in answer:
        # Where in our own script, never what the error says: it can quote the page.
        details = answer["exceptionDetails"]
        raise RuntimeError(f"the script stopped at line {details.get('lineNumber', 0) + 1}, column {details.get('columnNumber', 0) + 1}")
    return answer["result"].get("value")


async def _bounded(work: Coroutine[Any, Any, Any], seconds: float) -> str:
    """Run ``work`` for ``seconds`` at most: '' when it finished, else why it did not, in our own words.

    It runs beside the wait for it, because a Playwright call that is cancelled waits for the driver once more.
    """
    working = asyncio.ensure_future(work)
    working.add_done_callback(lambda task: task.cancelled() or task.exception())
    try:
        done, _ = await asyncio.wait({working}, timeout=seconds)
    finally:
        working.cancel()
    if not done:
        return f"it took longer than {seconds:g} s"
    failed = None if working.cancelled() else working.exception()
    if failed is None:
        return ""
    logger.debug("A page was not measured: %s", failed if type(failed) is RuntimeError else type(failed).__name__)
    return f"the page could not be read ({type(failed).__name__})"


# -- what comes back -----------------------------------------------------------------------------------------------


def _which(problem: dict[str, Any]) -> str:
    """The same in two looks when it is the same problem. Not by name or class: those of a clock change between the two."""
    return json.dumps([problem["rule"], problem["element"]["tag"], problem["element"]["role"], problem["found"]])


def _take(left: Counter[str], key: str) -> bool:
    left[key] -= 1
    return left[key] >= 0


def _cleaner() -> Callable[[dict[str, Any]], dict[str, Any]]:
    """What masks and cuts every text of the page in the facts. The secrets are those known where a look begins."""
    masked = cache(mask_here())

    def text(value: str, most: int) -> str:
        if len(value) >= _TEXT:
            # The script cut it. What its last word was is not known, and it may have been a secret.
            value = value.rpartition(" ")[0]
        return masked(value).strip()[:most].strip()

    def element(given: dict[str, Any]) -> dict[str, Any]:
        named = {key: text(given[key], most) for key, most in _LONGEST.items()}
        return {**named, "classes": [cut for one in given["classes"][:_CLASSES] if (cut := text(one, _CLASS))]}

    def clean(facts: dict[str, Any]) -> dict[str, Any]:
        for part in ("problems", "used", "decor"):
            for item in facts[part]:
                item["element"] = element(item["element"])
                if item.get("prop") == "font":
                    item["value"] = text(item["value"], _LONGEST["name"])
        return facts

    return clean


# -- the path of a page --------------------------------------------------------------------------------------------

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_HEX = re.compile(r"(?=[a-f]*\d)[0-9a-f]{8,}", re.IGNORECASE)
_WORD_AND_NUMBER = re.compile(r"[a-z]+\d{1,4}", re.IGNORECASE)
MAX_PATH = 200  # it is a title in the report and a key to find the same page by, and longer ones are made up


def page_of(url: str) -> str:
    """The page an address is of: its path with each id as ``:id``, no query and no fragment but a route (``#/settings``).

    Two addresses of one page must read alike, because a look after a change is compared with the look of the same page
    before it. What an address can carry besides the page (a token, a mail address) is left out or masked.
    """
    parts = urlsplit(url)
    if parts.scheme and parts.scheme not in ("http", "https"):
        return url[:MAX_PATH] if parts.scheme == "about" else f"{parts.scheme}:"
    path = _without_ids(parts.path)
    route = re.match(r"!?/", parts.fragment)
    if route:
        path += f"#{route.group().rstrip('/')}{_without_ids(re.split('[?&#]', parts.fragment[route.end() - 1:])[0])}"
    return path[:MAX_PATH]


def _without_ids(path: str) -> str:
    # Masked first, and whole: an id of a secret is no secret, and a piece of one still is.
    written = re.sub(r"[\x00-\x20\x7f]+", " ", mask_here()(unquote(path)))
    # `app;jsessionid=...` and `access_token=...`: what stands behind the name says who asked, not which page it is.
    segments = [_segment(re.split("[;=]", one)[0]) for one in written.strip("/").split("/")]
    return "/" + "/".join(segments)


def _segment(segment: str) -> str:
    if "@" in segment or _is_id(segment) or _UUID.fullmatch(segment):
        return ":id"
    if len(segment) >= 16 and re.fullmatch(r"[\w-]+", segment) and re.search("[a-z]", segment) and re.search("[A-Z]", segment) and re.search(r"\d", segment):
        return ":id"  # one that has dashes of its own, such as a nanoid
    segment = _UUID.sub(":id", segment)
    return "".join(":id" if _is_id(part) and len(part) > 2 else part for part in re.split(r"([-_.~])", segment))


def _is_id(part: str) -> bool:
    if part.isdigit() or _HEX.fullmatch(part):
        return True
    return len(part) >= 10 and part.isalnum() and len(re.findall(r"\d", part)) >= 2 and bool(re.search("[A-Za-z]", part)) and not _WORD_AND_NUMBER.fullmatch(part)
