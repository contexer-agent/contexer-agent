"""Headless browser observation using Playwright."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from contexer.addresses import with_credentials_of, without_credentials, without_credentials_in
from contexer.browser.launch import BrowserStartError, chromium
from contexer.browser.stuck import PageStuck, answering
from contexer.observer.browser import did_not_start
from contexer.observer.models import BrowserObservation
from contexer.observer.network import DEFAULT_NETWORK_ERRORS, NetworkErrors, _own, page_address, site, watch_requests

if TYPE_CHECKING:
    from playwright.async_api import ConsoleMessage, Page

    from contexer.verification.routes import Route

logger = logging.getLogger(__name__)

# Resources whose absence the browser reports as a console error but which say
# nothing about whether the application works.
_IGNORED_RESOURCE_SUFFIXES = ("/favicon.ico",)
# What Chromium itself logs about a request: a response with a 4xx or 5xx status or a request that failed, from
# any origin, and a response a CORS rule kept from the page (always another origin's). Requests are judged from
# the network instead (observer/network.py, #211).
_BROWSER_REQUEST_LINE = re.compile(r"^Failed to load resource: |has been blocked by CORS policy")


def record_console_error(msg: ConsoleMessage, sink: list[str]) -> None:
    """Append genuine console errors to ``sink``.

    Warnings and favicon 404s are not failures, and neither are the browser's own lines about requests. Those
    have no arguments; what the page's own script logs has, so a ``console.error`` worded like one still counts.
    """
    if msg.type != "error":
        return
    if not msg.args and _BROWSER_REQUEST_LINE.search(msg.text):
        return
    location_url = (msg.location or {}).get("url", "")
    if location_url.endswith(_IGNORED_RESOURCE_SUFFIXES):
        return
    sink.append(f"[error] {msg.text}")


UI_SNAPSHOT_MAX_CHARS = 4000
# How much of an element's text is shown beside its test id, and of a control among the interactive elements.
EXTRA_TEXT_CHARS = 40
_CONTROL_TEXT_CHARS = 60
# How many test ids and placeholders a snapshot of a limited length lists, and how many characters of them any other.
_MAX_EXTRAS = 60
_MAX_EXTRAS_CHARS = 100_000

_LOCATOR_EXTRAS_JS = """([most, room]) => {
    const out = [];  // [a line, the page's text that ends it]: the text is masked and then cut in Python
    let size = 0, left = 0;
    const put = (line, read) => {
        if (most !== null && out.length >= most || room !== null && size >= room) { left += 1; return; }
        const text = read && read().trim().replace(/\\s+/g, ' ').slice(0, 2000);
        out.push([line, text]);
        size += line.length + (text || '').length;
    };
    const given = (el, name) => el.getAttribute(name).replace(/[\\s\\x85]+/g, ' ');  // one line of the outline, whatever is in it
    document.querySelectorAll('[data-testid]').forEach(el => {
        put(`[data-testid="${given(el, 'data-testid')}"] text=`, () => el.innerText || '');
    });
    document.querySelectorAll('input[placeholder], textarea[placeholder]').forEach(el => {
        // A label that says the same is told by a mark, as a word would be taken for the page's: a check may look for that one, and not for one that is not there (contract/drafted.py).
        const ids = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean);
        const named = [...(el.labels || []), ...ids.map(id => el.getRootNode().getElementById?.(id))].map(label => label?.textContent || '');
        const plain = (text) => text.replace(/[\\s\\x85]+/g, ' ').trim().toLowerCase();
        const says = plain(el.placeholder) && [el.getAttribute('aria-label') || '', ...named].some(label => plain(label).includes(plain(el.placeholder)));
        put(`placeholder="${given(el, 'placeholder')}"${says ? ' (=)' : ''}`, null);
    });
    // The names of the attributes the page makes up for itself, so a check on one of them can be told from
    // a check on one nobody has written yet (contract/lint.py). Names only, never values.
    const made = new Set();
    document.querySelectorAll('*').forEach(el => {
        for (const name of el.getAttributeNames()) {
            if (name.startsWith('data-') && name !== 'data-testid' && name.length <= 60) made.add(name);
        }
    });
    if (made.size) out.push([`data attributes on the page: ${Array.from(made).sort().slice(0, 40).join(', ')}`, null]);
    if (left && most === null) out.push([`... (${left} line${left === 1 ? '' : 's'} left out)`, null]);
    return out;
}"""


async def capture_ui_snapshot(page: Page, limit: int | None = UI_SNAPSHOT_MAX_CHARS) -> str:
    """Locator vocabulary of the rendered page: ARIA tree plus test ids, placeholders and ``data-*`` attribute names.

    The ARIA tree comes from the same accessible-name computation that
    ``get_by_role`` matches against, so names copied from it resolve. What is over ``limit`` is cut at the end: a
    caller that knows which part of the page matters asks for all of it, texts of test ids included, and cuts it
    itself, after it was masked (``verification/pagecut.py``). What is cut here is masked first
    (``checks.py: masked_first``).
    """
    from contexer.verification.checks import masked_first  # verification/ imports this module
    from contexer.verification.near import shorter

    parts: list[str] = []
    try:
        parts.append(await page.locator("body").aria_snapshot(timeout=3000))
    except Exception as e:
        logger.debug("ARIA snapshot unavailable: %s", e)
    try:
        extras = await page.evaluate(_LOCATOR_EXTRAS_JS, [None, _MAX_EXTRAS_CHARS] if limit is None else [_MAX_EXTRAS, None])
        if isinstance(extras, list) and extras:
            lines = [line if text is None else f'{line}"{text if limit is None else shorter(masked_first(text), EXTRA_TEXT_CHARS)}"' for line, text in extras]
            parts.append("\n".join(f"- {line}" for line in lines))
    except Exception as e:
        logger.debug("Locator extras unavailable: %s", e)
    snapshot = "\n".join(p for p in parts if p).strip().encode("utf-8", "replace").decode("utf-8")  # a page may cut an emoji in two
    snapshot = await _mask_password_values(page, snapshot)
    if limit is not None and len(snapshot) > limit:
        snapshot = masked_first(snapshot)[:limit] + "\n- ... (truncated)"
    return snapshot


# With its password shown a field is `type=text`, and says what it is for in `autocomplete`. A locator also reads the
# fields in an open shadow root, as the tree does.
_PASSWORD_FIELDS = "input[type=password], input[autocomplete~=current-password], input[autocomplete~=new-password]"
_VALUES_JS = "fields => fields.map(field => field.value).filter(Boolean)"


def _as_printed(value: str) -> set[str]:
    """How the tree prints the value of a field: white space as one space, and in quotes when YAML would read it as something else."""
    plain = " ".join(value.split())
    escaped = "".join(f"\\{c}" if c in '\\"' else f"\\x{ord(c):02x}" if ord(c) < 32 or 127 <= ord(c) < 160 else c for c in plain)
    return {value, plain, f'"{escaped}"'}


async def _mask_password_values(page: Page, snapshot: str) -> str:
    """The ARIA tree shows what was typed into a password field (``textbox "Password": hunter2``); hide it.

    The snapshot ends up in reports, result.json and prompts to the coding agent's model.
    """
    try:
        values = await page.locator(_PASSWORD_FIELDS).evaluate_all(_VALUES_JS)
    except Exception as e:
        logger.debug("Password fields unavailable: %s", e)
        return snapshot
    if not isinstance(values, list) or not values:
        return snapshot
    suffixes = {f": {printed}" for v in values if isinstance(v, str) and v.strip() for printed in _as_printed(v)}
    lines = snapshot.split("\n")  # not at a line separator inside a text
    for i, line in enumerate(lines):
        for suffix in suffixes:
            if line.endswith(suffix):
                lines[i] = line[: -len(suffix)] + ": ••••••"
                break
    return "\n".join(lines)


# The longest a page is waited on to stop asking the app for things, before it is read as it is.
SETTLE_LIMIT_MS = 6000
# The same for a page a draft is made from, in seconds from the start: as long as a dev server has for its first answer
# (#407). What one slow answer leads to can be another page (#342), and it compiles both the first time they are asked for.
DRAFT_LIMIT = 60.0
# How long after that first limit a page that already shows something is waited for: what is open then is a stream, and a
# draft reads up to four pages.
_SHOWN_LIMIT = 10.0
# On such a page, a request to an address that answered this often is a poll.
_POLL = 3
_SHOWS_JS = "() => (document.body ? document.body.innerText : '').trim()"
# Whether the page is still loading, once the browser has nothing to do: a page may run its own script for seconds, with no
# request open, before it asks for its data (#419). Asked of what stands inside the menus and headers, as they come first.
# "screen": it says that it loads, and little else. "part": one part of it says so, or it may be loading: a wheel, a page
# with nothing on it, "Analyzing your data". '' for a page that is there.
_LOADING_JS = r"""() => new Promise((answer) => {
  const AROUND = 'nav, header, aside, footer, [role=navigation], [role=banner], [role=search], [role=contentinfo], [role=complementary]';
  const CONTROL = 'button, a, input:not([type=hidden]), select, textarea, [role=button], [role=link], [role=textbox]';
  const clean = (text) => (text || '').replace(/\s+/g, ' ').trim();
  const isShort = (text) => text.length <= 60 && !/^\w+ more\b/i.test(text);
  const saysLoading = (text) => isShort(text) && (/^(loading|fetching|please wait|one moment|just a moment)\s*(\.{3}|\u2026)?$/i.test(text)
    || /^(loading|fetching) (your|the|data|page|app|content)\b/i.test(text) || /^please wait.*(\.{3}|\u2026)$/i.test(text));
  // "Analyzing your data...", "Cargando...". Not "Nothing here yet...", "Pending...", "Coming soon...".
  const endsInDots = (text) => isShort(text) && /^(\p{L}+ing\b.*|\p{L}+) ?(\.{3}|\u2026)$/iu.test(text)
    && !/^((no|any|some|every)thing|pending|coming|upcoming|missing|existing|waiting for)\b/i.test(text);
  const maySayLoading = (text) => text.length <= 60 && /^\p{L}+ing (your|the|our)\b/iu.test(text);
  const look = () => {
    if (!document.body) return answer('part');
    const shown = (el) => el.checkVisibility({ visibilityProperty: true }) && el.getClientRects().length > 0;
    const isPage = (el) => shown(el) && !el.closest(AROUND);
    const texts = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      const el = node.parentElement;
      if (node.nodeValue.trim() && !el.closest('script, style, noscript, template') && !el.closest(CONTROL) && isPage(el)) texts.push(el);
    }
    // "Loading" and its three dots may be four elements: each is read with the few around it.
    const short = new Set(texts.flatMap((el) => [el, el.parentElement, el.parentElement?.parentElement]).filter((el) => el && el.textContent.length <= 200));
    const said = Array.from(short).filter((el) => !el.querySelector(CONTROL) && !el.querySelector(AROUND)).map((el) => clean(el.innerText));
    const length = (list) => list.reduce((sum, text) => sum + text.length, 0);
    const all = length(texts.map((el) => clean(Array.from(el.childNodes).filter((n) => n.nodeType === 3).map((n) => n.nodeValue).join(' '))));
    const busy = Array.from(document.querySelectorAll('[aria-busy=true], [role=progressbar]:not([aria-valuenow]), progress:not([value])')).filter(isPage);
    const has = (selector) => Array.from(document.querySelectorAll(selector)).some(isPage);
    if (said.some(saysLoading)) return answer(all <= 200 && !has('input:not([type=hidden]), select, textarea') ? 'screen' : 'part');
    if (said.some(endsInDots)) return answer(all <= 200 && !has(CONTROL) ? 'screen' : 'part');
    if (busy.length) return answer(texts.every((el) => busy.some((one) => one.contains(el))) && !has(CONTROL) ? 'screen' : 'part');
    if (!texts.length && !has(`${CONTROL}, img, canvas, video, iframe`)) return answer('part');
    answer(all <= 100 && said.some(maySayLoading) && !has(CONTROL) ? 'part' : '');
  };
  requestIdleCallback(look, { timeout: 2000 });
})"""
# How long that is waited for, in seconds.
_ASK_LIMIT = 5.0
# Seen quiet this often in a row a page is read: what it asks for once the browser is idle is waited for too.
_QUIET_LOOKS = 2


class Answers:
    """The requests of a page to its own app that are still open and may change what it shows."""

    _KINDS = ("document", "script", "stylesheet", "fetch", "xhr")

    def __init__(self, page: Page, app_url: str) -> None:
        self._page, self._app_url = page, app_url
        self._open: set[Any] = set()
        self._answered: Counter[str] = Counter()
        self._last = dict.fromkeys((False, True), time.monotonic())  # when the last answer came: False no poll's, True a poll's
        page.on("request", self._begins)
        page.on("requestfinished", self._ends)
        page.on("requestfailed", self._ends)

    def _begins(self, request: Any) -> None:
        if request.resource_type not in self._KINDS or not _own(request.url, self._app_url):
            return
        if request.resource_type == "document" and request.frame == self._page.main_frame:
            self._open.clear()  # another page: the browser does not always say that what the last one asked ended
        self._open.add(request)

    def _ends(self, request: Any) -> None:
        if request in self._open:
            self._open.remove(request)
            self._last[self._polls(request)] = time.monotonic()
            self._answered[page_address(request.url)] += 1

    def _polls(self, request: Any) -> bool:
        """Whether its address answered often. Never a POST: a GraphQL server has one address for every question."""
        return request.method != "POST" and self._answered[page_address(request.url)] >= _POLL

    async def awaited(self, shown_until: float) -> bool:
        """Whether one is worth waiting for, or came within the last half second and may lead to the next.

        On a page that shows something a poll is not, and nothing is after ``shown_until``.
        """
        now = time.monotonic()
        if not self._open and now - max(self._last.values()) >= 0.5:
            return False
        try:
            shows = await self._page.evaluate(_SHOWS_JS)
        except Exception:  # noqa: BLE001 - another page is being opened
            shows = ""
        if not shows:
            return True
        return now < shown_until and (now - self._last[False] < 0.5 or any(not self._polls(request) for request in self._open))


class _WentOn(Exception):
    """The app opened another page while one was read, so what was read is of two pages."""


async def _loading(page: Page) -> str:
    try:
        return str(await asyncio.wait_for(page.evaluate(_LOADING_JS), _ASK_LIMIT))
    except Exception:  # noqa: BLE001 - another page is being opened, or a script holds this one: it is not known
        return "part"


async def settled(page: Page, answers: Answers | None, deadline: float) -> bool:
    """Wait for what the page shows once it has loaded, not its loading screen. False when that is still all it shows.

    Quiet means no request for half a second; a page that never is quiet (a live feed) is read when the limit is
    up. With ``answers``, what ``Answers.awaited`` says is worth it is waited for then, until ``deadline`` at most, and so
    is a page that says it is loading; one that shows more than that is waited for as long as its requests are.
    """
    from playwright.async_api import Error as PlaywrightError

    try:
        await page.wait_for_load_state("networkidle", timeout=SETTLE_LIMIT_MS)
    except PlaywrightError:
        pass
    shown_until = time.monotonic() + _SHOWN_LIMIT
    quiet, loads = 0, ""
    while answers is not None:
        asks = await answers.awaited(shown_until)
        loads = await _loading(page)  # also while it asks: a request that never ends does not make a page of a loading screen
        waits = asks or loads == "screen" or (loads == "part" and time.monotonic() < shown_until)
        quiet = 0 if waits else quiet + 1
        if quiet == _QUIET_LOOKS or time.monotonic() >= deadline:
            break
        await page.wait_for_timeout(200)
    await page.wait_for_timeout(250)  # what the last answer made the page draw
    return loads != "screen"


class PlaywrightObserver:
    """Observes running web applications using headless Playwright."""

    def __init__(
        self,
        headless: bool = True,
        network_errors: NetworkErrors = DEFAULT_NETWORK_ERRORS,
        routes: Sequence[Route] | None = None,
    ) -> None:
        self.headless = headless
        # `[checks.routes]`: the page a draft is made from gets the answers the checks will get.
        self.routes: list[Route] = list(routes or [])
        # Which requests to the app count as errors: `[checks] network_errors` (observer/network.py).
        self.network_errors: NetworkErrors = network_errors

    async def observe(
        self,
        url: str,
        timeout: float = 15.0,
        screenshot: bool = True,
        screenshot_dir: str | Path | None = None,
        storage_state: dict[str, Any] | None = None,
        patient: bool = False,
        whole: bool = False,
    ) -> BrowserObservation:
        """Navigate to URL and capture runtime page state, errors, and DOM. ``patient``: checks are drafted from it.

        ``whole``: keep all of the page's outline too, as a ``patient`` look does.
        """
        from playwright.async_api import Error as PlaywrightError

        console_errors: list[str] = []
        console_warnings: list[str] = []
        page_errors: list[str] = []
        network_errors: list[str] = []

        try:
            async with (
                chromium(self.headless) as browser,
                answering(
                    await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        ignore_https_errors=True,
                        storage_state=cast(Any, storage_state),
                    )
                ) as context,
            ):
                if self.routes:
                    from contexer.verification.routes import install_routes  # verification/ imports this module

                    await install_routes(context, self.routes, url, [])
                page = await context.new_page()

                page.on("console", lambda msg: record_console_error(msg, console_errors))
                page.on(
                    "console",
                    lambda msg: console_warnings.append(f"[warning] {msg.text}")
                    if msg.type == "warning"
                    else None,
                )
                page.on(
                    "pageerror",
                    lambda exc: page_errors.append(str(exc)),
                )
                watch_requests(page, url, self.network_errors, network_errors)

                answers = Answers(page, url) if patient else None
                deadline = time.monotonic() + min(timeout, DRAFT_LIMIT)
                response = await page.goto(
                    url,
                    timeout=int(timeout * 1000),
                    wait_until="domcontentloaded",
                )
                # A page that was long to open has a moment to load as well.
                is_there = await settled(page, answers, max(deadline, time.monotonic() + _SHOWN_LIMIT))
                landed = page_address(page.url)

                status_code = response.status if response else None
                try:
                    page_title = await page.title()
                except PlaywrightError:  # a page that crashed, unless it is another one by now
                    if patient and page_address(page.url) != landed:
                        raise _WentOn(page.url) from None
                    raise

                # Extract visible text from body
                try:
                    visible_text = await page.inner_text("body", timeout=2000)
                except Exception:
                    visible_text = ""

                # Extract HTML
                try:
                    html = await page.content()
                except Exception:
                    html = ""

                # Extract interactive elements (buttons, links, inputs, forms)
                interactive_elements: list[str] = []
                try:
                    extracted_els = await page.evaluate("""() => {
                        const elements = [];
                        document.querySelectorAll('button, a, input, select, textarea, form, [role="button"]').forEach(el => {
                            const text = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                            const tag = el.tagName.toLowerCase();
                            const id = el.id ? `#${el.id}` : '';
                            const type = el.type ? `[type="${el.type}"]` : '';
                            if (text || id || tag === 'input' || tag === 'button') {
                                elements.push([`${tag}${type}${id}: `, text.slice(0, 2000)]);
                            }
                        });
                        return elements.slice(0, 40);
                    }""")
                    if isinstance(extracted_els, list):
                        from contexer.verification.checks import masked_first  # verification/ imports this module

                        interactive_elements = [f'{line}"{masked_first(text)[:_CONTROL_TEXT_CHARS]}"' for line, text in extracted_els]
                except Exception as e:
                    logger.debug("Failed to extract interactive elements: %s", e)

                ui_snapshot = await capture_ui_snapshot(page)
                outline, rows, fields = "", [], []
                if patient or whole:
                    from contexer.verification.readfacts import read_facts  # verification/ imports this module

                    outline = await capture_ui_snapshot(page, None)
                    rows, fields = await read_facts(page)

                # Extract headings
                headings: list[str] = []
                try:
                    extracted_headings = await page.evaluate("""() => {
                        return Array.from(document.querySelectorAll('h1, h2, h3'))
                            .map(h => `${h.tagName}: ${h.innerText.trim()}`)
                            .filter(h => h.length > 4)
                            .slice(0, 20);
                    }""")
                    if isinstance(extracted_headings, list):
                        headings = [str(item) for item in extracted_headings]
                except Exception as e:
                    logger.debug("Failed to extract headings: %s", e)

                if patient and page_address(page.url) != landed:
                    raise _WentOn(page.url)

                # Capture screenshot
                shot_path_str: str | None = None
                shot_b64: str | None = None
                if screenshot:
                    try:
                        shot_bytes = await page.screenshot(type="png")
                        if patient and page_address(page.url) != landed:
                            raise RuntimeError("it is of another page than the one that was read")
                        shot_b64 = base64.b64encode(shot_bytes).decode("ascii")

                        out_dir = Path(screenshot_dir) if screenshot_dir else Path(".contexer") / "screenshots"
                        out_dir.mkdir(parents=True, exist_ok=True)
                        file_name = f"observation_{time.strftime('%Y%m%d-%H%M%S')}_{time.monotonic_ns() % 1_000_000:06d}.png"
                        save_path = out_dir / file_name
                        save_path.write_bytes(shot_bytes)
                        shot_path_str = str(save_path.resolve())
                    except Exception as e:
                        logger.debug("Screenshot capture skipped: %s", e)

                return BrowserObservation(
                    url=url,
                    landed_url=landed,
                    loading=not is_there,
                    page_title=page_title,
                    visible_text=visible_text.strip(),
                    html=html,
                    console_errors=console_errors,
                    console_warnings=console_warnings,
                    page_errors=page_errors,
                    network_errors=network_errors,
                    interactive_elements=interactive_elements,
                    ui_snapshot=ui_snapshot,
                    outline=outline,
                    rows=rows,
                    fields=fields,
                    headings=headings,
                    status_code=status_code,
                    screenshot_path=shot_path_str,
                    screenshot_base64=shot_b64,
                    success=True,
                )

        except _WentOn as left:  # read where it ended, once
            where = with_credentials_of(str(left), url) if site(str(left)) == site(url) else str(left)
            seen = await self.observe(where, timeout, screenshot, screenshot_dir, storage_state, whole=True)
            # Why that failed would name the address with its query.
            failed = seen.error if seen.no_browser else seen.error and "The page the app went on to could not be read."
            return seen.model_copy(update={"url": without_credentials(url), "address": url, "error": failed})
        except BrowserStartError as exc:
            return BrowserObservation(url=url, success=False, error=did_not_start(exc), no_browser=True)
        except (PlaywrightError, PageStuck) as exc:
            return BrowserObservation(
                url=url,
                success=False,
                error=str(exc) if isinstance(exc, PageStuck) else f"Playwright navigation failed: {without_credentials_in(str(exc))}",
                console_errors=console_errors,
                page_errors=page_errors,
                network_errors=network_errors,
            )
        except Exception as exc:
            return BrowserObservation(
                url=url,
                success=False,
                error=f"Observer error: {without_credentials_in(str(exc))}",
                console_errors=console_errors,
                page_errors=page_errors,
                network_errors=network_errors,
            )
