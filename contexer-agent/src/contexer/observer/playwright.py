"""Headless browser observation using Playwright."""

from __future__ import annotations

import base64
import logging
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from contexer.browser.launch import chromium
from contexer.observer.models import BrowserObservation
from contexer.observer.network import DEFAULT_NETWORK_ERRORS, NetworkErrors, watch_requests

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

# How much of an element's text is shown beside its test id.
EXTRA_TEXT_CHARS = 40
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
    document.querySelectorAll('[data-testid]').forEach(el => {
        put(`[data-testid="${el.getAttribute('data-testid')}"] text=`, () => el.innerText || '');
    });
    document.querySelectorAll('input[placeholder], textarea[placeholder]').forEach(el => {
        put(`placeholder="${el.getAttribute('placeholder')}"`, null);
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
    itself, after it was masked (``verification/pagecut.py``).
    """
    from contexer.verification.near import shorter  # verification/ imports this module

    parts: list[str] = []
    try:
        parts.append(await page.locator("body").aria_snapshot(timeout=3000))
    except Exception as e:
        logger.debug("ARIA snapshot unavailable: %s", e)
    try:
        extras = await page.evaluate(_LOCATOR_EXTRAS_JS, [None, _MAX_EXTRAS_CHARS] if limit is None else [_MAX_EXTRAS, None])
        if isinstance(extras, list) and extras:
            lines = [line if text is None else f'{line}"{text if limit is None else shorter(text, EXTRA_TEXT_CHARS)}"' for line, text in extras]
            parts.append("\n".join(f"- {line}" for line in lines))
    except Exception as e:
        logger.debug("Locator extras unavailable: %s", e)
    snapshot = "\n".join(p for p in parts if p).strip()
    snapshot = await _mask_password_values(page, snapshot)
    if limit is not None and len(snapshot) > limit:
        snapshot = snapshot[:limit] + "\n- ... (truncated)"
    return snapshot


_PASSWORD_VALUES_JS = "() => Array.from(document.querySelectorAll('input[type=password]'), i => i.value).filter(Boolean)"


async def _mask_password_values(page: Page, snapshot: str) -> str:
    """The ARIA tree shows what was typed into a password field (``textbox "Password": hunter2``); hide it.

    The snapshot ends up in reports, result.json and prompts to the coding agent's model.
    """
    try:
        values = await page.evaluate(_PASSWORD_VALUES_JS)
    except Exception as e:
        logger.debug("Password fields unavailable: %s", e)
        return snapshot
    if not isinstance(values, list) or not values:
        return snapshot
    suffixes = {f": {v}" for v in values if isinstance(v, str)}
    lines = snapshot.splitlines()
    for i, line in enumerate(lines):
        for suffix in suffixes:
            if line.endswith(suffix):
                lines[i] = line[: -len(suffix)] + ": ••••••"
                break
    return "\n".join(lines)


# The longest a page is waited on to stop asking the app for things, before it is read as it is.
SETTLE_LIMIT_MS = 6000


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
    ) -> BrowserObservation:
        """Navigate to URL and capture runtime page state, errors, and DOM."""
        from playwright.async_api import Error as PlaywrightError

        console_errors: list[str] = []
        console_warnings: list[str] = []
        page_errors: list[str] = []
        network_errors: list[str] = []

        try:
            async with chromium(self.headless) as browser:
                context = await browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    ignore_https_errors=True,
                    storage_state=cast(Any, storage_state),
                )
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

                response = await page.goto(
                    url,
                    timeout=int(timeout * 1000),
                    wait_until="domcontentloaded",
                )
                # A client-rendered app shows a loading screen until it has fetched what it needs: read half a
                # second in, the page was that screen, and checks were drafted from it. Quiet means no request
                # for half a second; a page that never is quiet (a live feed) is read when the limit is up.
                try:
                    await page.wait_for_load_state("networkidle", timeout=SETTLE_LIMIT_MS)
                except PlaywrightError:
                    pass
                await page.wait_for_timeout(250)  # what the last answer made the page draw

                status_code = response.status if response else None
                page_title = await page.title()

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
                            const text = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || '').trim();
                            const tag = el.tagName.toLowerCase();
                            const id = el.id ? `#${el.id}` : '';
                            const type = el.type ? `[type="${el.type}"]` : '';
                            if (text || id || tag === 'input' || tag === 'button') {
                                elements.push(`${tag}${type}${id}: "${text.slice(0, 60)}"`);
                            }
                        });
                        return elements.slice(0, 40);
                    }""")
                    if isinstance(extracted_els, list):
                        interactive_elements = [str(item) for item in extracted_els]
                except Exception as e:
                    logger.debug("Failed to extract interactive elements: %s", e)

                ui_snapshot = await capture_ui_snapshot(page)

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

                # Capture screenshot
                shot_path_str: str | None = None
                shot_b64: str | None = None
                if screenshot:
                    try:
                        shot_bytes = await page.screenshot(type="png")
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
                    page_title=page_title,
                    visible_text=visible_text.strip(),
                    html=html,
                    console_errors=console_errors,
                    console_warnings=console_warnings,
                    page_errors=page_errors,
                    network_errors=network_errors,
                    interactive_elements=interactive_elements,
                    ui_snapshot=ui_snapshot,
                    headings=headings,
                    status_code=status_code,
                    screenshot_path=shot_path_str,
                    screenshot_base64=shot_b64,
                    success=True,
                )

        except PlaywrightError as exc:
            return BrowserObservation(
                url=url,
                success=False,
                error=f"Playwright navigation failed: {exc}",
                console_errors=console_errors,
                page_errors=page_errors,
                network_errors=network_errors,
            )
        except Exception as exc:
            return BrowserObservation(
                url=url,
                success=False,
                error=f"Observer error: {exc}",
                console_errors=console_errors,
                page_errors=page_errors,
                network_errors=network_errors,
            )
