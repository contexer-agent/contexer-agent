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
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, get_args
from urllib.parse import urlsplit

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
