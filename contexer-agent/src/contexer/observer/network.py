"""Which requests count against ``no_errors``: the app's own server failing, not every 4xx in the console (#211).

Chromium logs every response with a 4xx or 5xx status, from any origin, as a console error ("Failed to load
resource: the server responded with a status of 401 (Unauthorized)"). Counted as console errors, a page that
handles a 401 for a visitor, a blocked analytics script and a third-party request that failed all failed
``no_errors``, and a 5xx of the app's own API could not be told from them. So those lines are not console errors
(``observer/playwright.py: record_console_error``), and requests are judged from the network instead, by
``[checks] network_errors`` in ``contexer.toml``:

* ``own-5xx`` (the default): a response with a 5xx status, or a request that failed outright, to the app's own
  server, and the app's own script or stylesheet answered with a 4xx (no page can handle that: a missing
  ``/app.js`` is the app broken, where a 401 from ``/api/me`` can be the app working);
* ``own-4xx-5xx``: those, and a response with a 4xx status from the app's own server;
* ``off``: no request counts.

The app's own server is the host the app is served at for the run, on any port (``localhost``, ``127.0.0.1``
and ``::1`` are the same machine): a front end on 5173 that calls its API on 8000 calls its own server, and a
5xx there, a refused connection or a CORS refusal is the app failing. A request to another host never counts
(an analytics script, a CDN, a third party), and neither does one the browser cancelled: a navigation that
replaced the page, an aborted fetch or prefetch. A request that got an answer and then failed is said once, as
its answer.

What counts is said as the request: method, path and status (``GET /api/boom 500``). Never the query, which can
carry a token.

A 429 from the app's own server is noted apart, under every mode (``watch_rate_limits``, at the end of this
file): it is the app limiting the replay, and what a check does about it is in ``verification/runner.py``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Literal, get_args
from urllib.parse import unquote, urlsplit, urlunsplit

if TYPE_CHECKING:
    from playwright.async_api import Page

NetworkErrors = Literal["own-5xx", "own-4xx-5xx", "off"]
NETWORK_ERRORS: tuple[NetworkErrors, ...] = get_args(NetworkErrors)
DEFAULT_NETWORK_ERRORS: NetworkErrors = "own-5xx"

# Requests whose answer says nothing about whether the application works.
IGNORED_PATH_SUFFIXES = ("/favicon.ico",)
# What the page is built from: a 4xx for one of these from the app's own origin is never the app working.
_OWN_ASSETS = ("script", "stylesheet")
# How a browser says it cancelled a request itself: Chromium, Firefox, WebKit.
_CANCELLED = ("net::ERR_ABORTED", "NS_BINDING_ABORTED", "cancelled")


# In a path: what comes after one of these words lets its reader in, and 20 characters with a digit are an id.
_GIVES_ACCESS = re.compile(r"invit|reset|magic|verify|token|confirm", re.IGNORECASE)
_OPAQUE = re.compile(r"(?=.*\d)[\w-]{20,}")
_PLAIN = re.compile(r"[\w.~*+=-]*")


def site(address: str) -> str:
    """Scheme, host and port of an address; ``localhost``, ``127.0.0.1`` and ``::1`` are the same machine."""
    parts = urlsplit(address)
    host = (parts.hostname or "").lower()
    host = "localhost" if host in ("127.0.0.1", "::1") else host
    try:
        port = parts.port
    except ValueError:  # not a port at all
        port = None
    return f"{parts.scheme}://{host}:{port or (443 if parts.scheme == 'https' else 80)}"


def page_address(url: str) -> str:
    """``url`` without what it can carry besides the page: a user and password, the query, the fragment."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def without_tokens(path: str) -> str:
    """``path`` with "…" for each segment that may be a token, a person or an id rather than the name of a page."""
    said: list[str] = []
    for name in path.split("/"):
        after = said[-1] if said else ""
        hidden = _GIVES_ACCESS.search(after) or _OPAQUE.fullmatch(name) or not _PLAIN.fullmatch(unquote(name))
        said.append("…" if name and hidden else name)
    return "/".join(said)


def _host(address: str) -> str:
    host = (urlsplit(address).hostname or "").lower()
    return "localhost" if host in ("127.0.0.1", "::1") else host


def _own(url: str, app_url: str) -> bool:
    """True for a request to the host the app is served at, on any port: the app's own server."""
    if urlsplit(url).scheme not in ("http", "https"):
        return False
    return _host(url) == _host(app_url) and not (urlsplit(url).path or "/").endswith(IGNORED_PATH_SUFFIXES)


def _request(method: str, url: str) -> str:
    return f"{method} {urlsplit(url).path or '/'}"


def response_error(
    method: str, url: str, status: int, app_url: str, mode: NetworkErrors, resource_type: str = ""
) -> str | None:
    """``GET /api/boom 500`` when this response counts against ``no_errors`` under ``mode``, else None.

    ``resource_type`` is the browser's name for what was asked for (``script``, ``fetch``, ``image``).
    """
    lowest = {"own-5xx": 500, "own-4xx-5xx": 400}.get(mode)
    if lowest is not None and resource_type in _OWN_ASSETS:
        lowest = 400
    if lowest is None or status < lowest or not _own(url, app_url):
        return None
    return f"{_request(method, url)} {status}"


def failure_error(method: str, url: str, failure: str | None, app_url: str, mode: NetworkErrors) -> str | None:
    """``GET /api/save failed (net::ERR_EMPTY_RESPONSE)`` when this failed request counts, else None."""
    why = (failure or "").strip()
    if mode == "off" or why.startswith(_CANCELLED) or not _own(url, app_url):
        return None
    return f"{_request(method, url)} failed ({why or 'no answer'})"


def _keep(sink: list[str], said: str | None) -> None:
    if said is not None and said not in sink:  # a poller that keeps failing is said once
        sink.append(said)


def watch_requests(page: Page, app_url: str, mode: NetworkErrors, sink: list[str]) -> None:
    """Add to ``sink`` every request of ``page`` that counts against ``no_errors`` under ``mode``."""
    if mode == "off":
        return
    # A request that got an answer and then failed (Chromium does this for a worker script's 404) is said once,
    # as its answer: the answer says what the server did.
    answered: set[Any] = set()

    def on_response(response: Any) -> None:
        answered.add(response.request)
        said = response_error(response.request.method, response.url, response.status, app_url, mode, response.request.resource_type)
        _keep(sink, said)

    def on_failed(request: Any) -> None:
        if request not in answered:
            _keep(sink, failure_error(request.method, request.url, request.failure, app_url, mode))

    page.on("response", on_response)
    page.on("requestfailed", on_failed)


# -- the app's own rate limit (#283) -----------------------------------------------------------------
#
# Seen on a real app: it limits requests per user, 25 signed-in checks made its API answer `GET /auth/me` with
# 429, its front end took that for signed out and went to `/login`, and the checks were blamed on the change.
# A 429 from the app's own server is the replay's rate, whatever `[checks] network_errors` says, so it is
# recorded apart from the requests that count against `no_errors`.

RATE_LIMITED_STATUS = 429
# How many different requests answered 429 one check keeps.
MAX_RATE_LIMITED = 5
# How much of one such request is kept: its path is the app's text.
_MAX_REQUEST_CHARS = 120
# A Retry-After past this is not a wait anyone meant for a browser: it is not read as one.
_RETRY_AFTER_LIMIT = 86_400.0


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """A ``Retry-After`` header as seconds from ``now``: whole seconds or an HTTP date. None when it says neither."""
    said = (value or "").strip()
    if not said:
        return None
    if said.isascii() and said.isdigit():
        seconds = float(said)
        return seconds if seconds <= _RETRY_AFTER_LIMIT else None
    try:
        when = parsedate_to_datetime(said)
    except (TypeError, ValueError):
        return None
    when = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    seconds = (when - (now or datetime.now(UTC))).total_seconds()
    return max(0.0, seconds) if seconds <= _RETRY_AFTER_LIMIT else None


@dataclass
class RateLimits:
    """The requests of one check that the app's own server answered 429, and the longest wait it asked for."""

    # Method and path, each once: "GET /auth/me". Never the query, which can carry a token.
    requests: list[str] = field(default_factory=list)
    # The largest ``Retry-After`` among them, in seconds; 0 when none said one.
    retry_after: float = 0.0
    # Masks a request before it is cut: a path can hold a token too.
    mask: Callable[[str], str] | None = None

    def saw(self, method: str, url: str, status: int, retry_after: str | None, app_url: str) -> None:
        """Note one response. Only a 429 from the app's own server (its host, on any port) is kept."""
        if status != RATE_LIMITED_STATUS or not _own(url, app_url):
            return
        said = _request(method, url)
        said = (self.mask(said) if self.mask is not None else said)[:_MAX_REQUEST_CHARS]
        if said not in self.requests and len(self.requests) < MAX_RATE_LIMITED:
            self.requests.append(said)
        self.retry_after = max(self.retry_after, retry_after_seconds(retry_after) or 0.0)


def watch_rate_limits(page: Page, app_url: str, seen: RateLimits) -> None:
    """Note in ``seen`` every request of ``page`` that the app's own server answered 429."""

    def on_response(response: Any) -> None:
        if response.status != RATE_LIMITED_STATUS:
            return
        try:
            asked = response.headers.get("retry-after")
        except Exception:  # noqa: BLE001 - a response with no readable headers still says 429
            asked = None
        seen.saw(response.request.method, response.url, response.status, asked, app_url)

    page.on("response", on_response)
