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
carry a token, nor what in the path may be one (``GET /reset/… 500``).

A 429 from the app's own server is noted apart, under every mode (``watch_rate_limits``): it is the app limiting
the replay, and what a check does about it is in ``verification/runner.py``. What the app's server did not answer,
or answered late, and what the check sent it is noted too (``RequestLog``, at the end of this file, #353). It is
evidence for whoever reads a failure and never fails a check.
"""

from __future__ import annotations

import json
import math
import re
import time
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


# In a path: what comes after one of these words lets its reader in; 20 characters with a digit are an id, and a
# signed token begins with "eyJ" and has dots in it.
_GIVES_ACCESS = re.compile(  # not `presets`, not `footprint`
    r"invit|(?<!p)reset|magic|verify|token|confirm|activat|(?<![a-z])[ht]?otp|(?-i:Reset|Otp|OTP)|passcode|one-?time|recover|unsubscri",
    re.IGNORECASE,
)
_OPAQUE = re.compile(r"(?=.*\d)[\w-]{20,}|eyJ[\w-]*\.[\w.-]*")
_PLAIN = re.compile(r"[\w.~*+=-]*")
_MASKED = re.compile("•+")  # nothing but the mask of a secret (verification/checks.py: MASK)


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
    """``path`` with "…" for each segment that may be a token, a person or an id rather than the name of a page.

    A segment that is a masked secret and nothing else stays: it lets nobody in, and says that a secret was sent there.
    """
    said: list[str] = []
    gives_access = False  # from one of the words on, all of it: `/verify/email/<code>`
    for name in path.split("/"):
        hidden = gives_access or _OPAQUE.fullmatch(name) or not _PLAIN.fullmatch(unquote(name))
        gives_access = gives_access or bool(_GIVES_ACCESS.search(name))
        said.append("…" if name and hidden and not _MASKED.fullmatch(name) else name)
    return "/".join(said)


def _host(address: str) -> str:
    host = (urlsplit(address).hostname or "").lower()
    return "localhost" if host in ("127.0.0.1", "::1") else host


def _own(url: str, app_url: str) -> bool:
    """True for a request to the host the app is served at, on any port: the app's own server."""
    if urlsplit(url).scheme not in ("http", "https"):
        return False
    return _host(url) == _host(app_url) and not (urlsplit(url).path or "/").endswith(IGNORED_PATH_SUFFIXES)


def _request(method: str, url: str, mask: Callable[[str], str] = str) -> str:
    """``GET /api/boom``, with "…" for what in the path may let its reader in (``without_tokens``).

    Masked first: a secret can have a "/" in it, and with one part of it taken out the mask would not find the rest.
    """
    return f"{method} {without_tokens(mask(urlsplit(url).path or '/'))}"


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
        said = _request(method, url, self.mask or str)[:_MAX_REQUEST_CHARS]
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


# -- what the app's server did not answer, and what it was sent (#353) -------------------------------------
#
# Seen on a real app: its dev server stalled for 20.9 s and then answered 503, a click timed out meanwhile, and the
# failure said "GET /api/expenses 503" and "click timed out", with nothing that joined the two. A request that is
# never answered was said nowhere at all: it has no response, and it has not failed.

# How many requests of each kind one check keeps.
MAX_TROUBLE = 5
MAX_WRITES = 5
# What a page has to wait for. An event stream, a socket or an image that stays open is not a server that stalls.
_WAITED_FOR = ("document", "fetch", "xhr", "script", "stylesheet")
_READS = ("GET", "HEAD", "OPTIONS")
_BY_SCRIPT = ("fetch", "xhr")
# What a dev server's own overlay asks it: Next.js has the source of a stack trace looked up by a POST.
_OF_THE_DEV_SERVER = "/__nextjs"
_DRAWN_FROM = (*_BY_SCRIPT, "script")
# How Chromium says the server was not there or went away. Its other failures (a CORS refusal, a blocked request)
# are the browser's decision, and an app that is started again gets the same.
_SERVER_GONE = ("net::ERR_CONNECTION_", "net::ERR_EMPTY_RESPONSE", "net::ERR_SOCKET_NOT_CONNECTED", "net::ERR_TIMED_OUT")


@dataclass
class _Sent:
    """One request to the app's own server, and how it ended."""

    request: Any  # kept, so that its id is not given to another one
    method: str
    url: str
    kind: str
    write: bool
    at: float
    status: int | None = None
    seconds: float | None = None  # how long it took to be answered, or to end without an answer
    failure: str = ""
    timed: bool = True  # False for a request the check made itself, whose wait is the check's own


class RequestLog:
    """The requests of one check to the app's own server: which were not answered in time, and what was sent.

    ``slow_after`` is how long a click waits: an answer that took longer came too late for one. ``unanswered_after``
    is how long an expectation waits: a request with no answer for that long held up what the check looked for.
    Both in seconds. A request that waits while the server answers others is none of these: that is a long poll, or a
    route that hangs, and not a server that stalls (``_others_answered``); ``unanswered`` says it apart. Only the
    method, the path and the status are said, never the query or a body. ``mask`` is given the whole path, before
    a part of it that may be a one-time link is taken out.
    """

    def __init__(
        self,
        app_url: str,
        mode: NetworkErrors,
        *,
        slow_after: float,
        unanswered_after: float,
        clock: Callable[[], float] = time.monotonic,
        mask: Callable[[str], str] = str,
    ) -> None:
        self.app_url, self.mode = app_url, mode
        self.slow_after, self.unanswered_after = slow_after, unanswered_after
        self.clock, self.mask = clock, mask
        self._sent: dict[int, _Sent] = {}
        self._own_steps: list[_Sent] = []

    def sent(self, request: Any) -> None:
        if _own(request.url, self.app_url):
            write = request.method not in _READS and request.resource_type != "ping"
            self._sent[id(request)] = _Sent(request, request.method, request.url, request.resource_type, write, self.clock())

    def answered(self, request: Any, status: int) -> None:
        self._end(request, status=status)

    def failed(self, request: Any, failure: str | None) -> None:
        self._end(request, failure=(failure or "").strip() or "no answer")

    def _end(self, request: Any, status: int | None = None, failure: str = "") -> None:
        entry = self._sent.get(id(request))
        if entry is not None and entry.seconds is None:  # one that was answered and then failed is said as its answer
            entry.status, entry.failure, entry.seconds = status, failure, self.clock() - entry.at

    def asked(self, method: str, path: str, status: int | None) -> None:
        """Note a request the check made itself (a ``request`` step). ``status`` is None when no answer came."""
        self._own_steps.append(_Sent(None, method, path, "fetch", method not in _READS, self.clock(), status=status, seconds=0.0, timed=False))

    def _said(self, entry: _Sent) -> str:
        return _request(entry.method, entry.url, self.mask)[:_MAX_REQUEST_CHARS]

    def _all(self) -> list[_Sent]:
        return sorted([*self._sent.values(), *self._own_steps], key=lambda e: e.at)

    def _others_answered(self, entry: _Sent, now: float) -> bool:
        """Whether the server ``entry`` waited for answered a request that was sent after it, in time, while it waited.

        The same server is the same host and port: a front end that answers says nothing of the API behind the page.
        """
        until = now if entry.seconds is None else entry.at + entry.seconds
        return any(
            other.at > entry.at
            and other.status is not None
            and other.status < 500
            and other.seconds is not None
            and other.seconds <= self.slow_after
            and other.at + other.seconds <= until
            and site(other.request.url) == site(entry.request.url)
            for other in self._sent.values()
        )

    def _trouble_with(self, entry: _Sent, now: float) -> tuple[bool, float, str] | None:
        """Whether the server worked all the same, how long the request took, and how it is said; None for no trouble."""
        took = entry.seconds if entry.seconds is not None else now - entry.at
        waited_for = entry.kind in _WAITED_FOR
        if entry.status is not None:
            # A page the browser was sent to is waited for by the check itself: slow is not too late there.
            late = entry.timed and waited_for and entry.kind != "document" and took > self.slow_after
            broken = entry.status >= 500
            if not (broken and self.mode != "off") and (not late or self._others_answered(entry, now)):
                return None
            return not broken, took, f"{self._said(entry)} {entry.status}" + (f" after {took:.1f} s" if late else "")
        if not entry.timed:
            return False, took, f"{self._said(entry)} no answer"
        if entry.failure.startswith(_SERVER_GONE):
            return (False, took, f"{self._said(entry)} failed ({entry.failure})") if self.mode != "off" else None
        if not self._held_up(entry, took) or self._others_answered(entry, now):
            return None
        return False, took, f"{self._said(entry)} no answer after {took:.1f} s"

    def _held_up(self, entry: _Sent, took: float) -> bool:
        """Whether ``entry`` got no answer for as long as an expectation waits, and the page was waiting for one."""
        ended = bool(entry.failure) and not entry.failure.startswith(_CANCELLED)
        return entry.timed and entry.status is None and not ended and entry.kind in _WAITED_FOR and took >= self.unanswered_after

    def trouble(self) -> list[str]:
        """What the app's server failed to answer, or answered too late.

        What says that something broke first, then the stalls (``stalled``), then the slow answers; the longest wait
        first in each. A reader is shown the first few.
        """
        now = self.clock()
        found = [(entry, said) for entry in self._all() if (said := self._trouble_with(entry, now)) is not None]
        lines: dict[tuple[str, int | None, str], str] = {}  # a poller that keeps failing is said once, with its longest wait
        for entry, (_worked, _took, line) in sorted(found, key=lambda pair: (pair[1][0], stalled(pair[1][2]), -pair[1][1])):
            lines.setdefault((self._said(entry), entry.status, entry.failure), line)
        return list(lines.values())[:MAX_TROUBLE]

    def unanswered(self) -> list[str]:
        """The requests that got no answer while the server answered others: a long poll, or a route that hangs.

        Which of the two is not known here, so it is no trouble of the server and nothing is decided by it. It is said
        because it may be why a check failed: one script answered after it was enough for nobody to learn of it.
        """
        now = self.clock()
        waited: dict[str, float] = {}
        for entry in self._all():
            took = entry.seconds if entry.seconds is not None else now - entry.at
            if self._held_up(entry, took) and self._others_answered(entry, now):
                waited[self._said(entry)] = max(took, waited.get(self._said(entry), 0.0))
        why = "while the server answered others (normal for a long poll)"
        return [f"{said} not answered after {took:.0f} s, {why}" for said, took in waited.items()][:MAX_TROUBLE]

    def writes(self, since: float = -math.inf, until: float = math.inf) -> list[str]:
        """What the check sent the app to change something, and what was answered: the last ones, in order.

        With ``since`` or ``until`` only what the page itself sent between the two (#630)."""
        said: dict[str, int] = {}
        between = math.isfinite(since) or math.isfinite(until)
        for entry in self._all():
            if entry.write and since <= entry.at <= until and (entry.timed or not between):
                line = f"{self._said(entry)} {self._ended(entry)}"
                said[line] = said.pop(line, 0) + 1  # said where it was sent last
        return [line if times == 1 else f"{line} ({times} times)" for line, times in list(said.items())[-MAX_WRITES:]]

    @staticmethod
    def _ended(entry: _Sent) -> str:
        if entry.status is not None:
            return str(entry.status)
        if not entry.timed:
            return "no answer"
        if entry.failure.startswith(_CANCELLED):
            return "cancelled before an answer"
        return f"failed ({entry.failure})" if entry.failure else "not answered yet"


def answered_late(trouble: str) -> bool:
    """True for a line of ``RequestLog.trouble`` that says the server did answer, only too late for a click.

    It is not down: started again it would be cold again, and as late.
    """
    return re.search(r" [1-4]\d\d after [\d.]+ s$", trouble) is not None


_STALLED = re.compile(r" (?:no answer(?: after [\d.]+ s)?|50[234] after [\d.]+ s)$")


def stalled(trouble: str) -> bool:
    """True for a line that says the server was late, gave no answer or was not up, and not that code broke.

    A 502, 503 or 504 is one only when it came late, with its seconds. At once it is an answer: a ``catch`` in the code
    gives a 503, and a proxy a 502 for a backend the code ended.
    """
    return answered_late(trouble) or _STALLED.search(trouble) is not None


def without_seconds(trouble: str) -> str:
    """``GET /api/expenses 503`` for ``GET /api/expenses 503 after 20.9 s``: what stays the same when it happens again."""
    return re.sub(r" after [\d.]+ s$", "", trouble)


# How long after its answer has ended a page may take to open: a busy computer needs seconds. Then it opened nothing.
_OPENS_WITHIN = 5.0
# An answer of one of these kinds that is not all there after this comes word by word, and the page shows it as it comes. One in
# JSON is read when all of it is there: until then it is waited for as one that has not begun.
_STREAMS_AFTER = 1.0
_STREAMED = re.compile(r"\s*(?:text/plain|application/(?:x-)?(?:ndjson|jsonl|octet-stream)|application/stream\+json)\b", re.IGNORECASE)
# A long poll is answered when there is news, and is sent again at once. A slow list that a save makes the page read again can
# look the same once. A save that was refused is sent again too, and stays a save.
_WAITED_FOR_NEWS, _SENT_AGAIN_WITHIN = 2.0, 0.5
# Some long polls count their messages: "id":"7" in CometD, rid='1573741820' in XMPP. Not the "id" in the name of an item.
_COUNTED = re.compile(rb"""(\b[rm]?id["']?\s*[:=]\s*["']?)\d+""", re.IGNORECASE)


def _address(url: str) -> str:
    """The address of a request without its query, and with "#" for each part of the path that has a digit: "/chat/8f3k2/poll" is
    another one in every visit, and it is one that is polled all the same."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{re.sub(r'(?<=/)[^/]*[0-9][^/]*', '#', parts.path)}"


class Unanswered:
    """The requests a page sent by script or as a form, or for code, that have no answer yet (#460, #325).

    To whatever server, not only the app's own: a hosted database is where many apps save. A beacon is left out, as nothing in the
    page waits for one, and so is a stream of events, which stays open.
    """

    def __init__(self, page: Page, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._open: dict[Any, float] = {}
        self._in_parts: dict[Any, float] = {}  # those whose answer has begun, and is not all here
        self._began: dict[Any, float] = {}  # and when it did, of those that may come word by word
        self._ended: dict[tuple[str, str, int], tuple[float, float]] = {}  # when the last one like it had its answer, and how long it took
        self._refused: set[Any] = set()  # answered with an error
        self.news: list[tuple[str, str, int]] = []  # ``like``, each time one was sent again as a long poll is
        self._page, self._opened = page, 0.0
        self._coming: tuple[Any, float] | None = None  # the page asked for in place of this one, until it is here
        self._told: float | None = None  # when the answer to that request had ended
        self.came_at = float("-inf")  # when the last one was here, with all of its HTML
        self.in_parts = False  # it is here, and not all of its HTML yet
        page.on("request", self._begins)
        page.on("domcontentloaded", lambda _page: self._built())
        page.on("framenavigated", lambda frame: self._here() if frame == page.main_frame else None)
        page.on("response", self._begins_to_answer)
        page.on("requestfinished", self._ends_for_good)
        page.on("requestfailed", self._fails)
        page.on("download", lambda _file: self._opens_nothing())

    def _begins(self, request: Any) -> None:
        if request.resource_type in _DRAWN_FROM or (request.method not in _READS and request.resource_type != "ping"):
            self._open[request] = self._clock()
            answered, took = self._ended.get(self.like(request), (-math.inf, 0.0))
            if took >= _WAITED_FOR_NEWS and self._clock() - answered <= _SENT_AGAIN_WITHIN:
                self.news.append(self.like(request))

        if request.resource_type == "document" and request.frame == self._page.main_frame:
            self._coming, self._told = (request, self._clock()), None

    def like(self, request: Any) -> tuple[str, str, int]:
        """What two requests have in common that ask for the same: the method, the address (``_address``) and what is sent."""
        return request.method, _address(request.url), 0 if request.method in _READS else hash(_COUNTED.sub(rb"\1#", request.post_data_buffer or b""))

    def _ends(self, request: Any) -> None:
        for noted in (self._open, self._in_parts, self._began):
            noted.pop(request, None)
        self._refused.discard(request)

    def _ends_for_good(self, request: Any) -> None:
        """The browser opens the page some time after its last byte: until then it is still on its way."""
        if (at := self._in_parts.get(request)) is not None and request not in self._refused:
            self._ended[self.like(request)] = self._clock(), self._clock() - at
        self._ends(request)
        if self._is_coming(request):
            self._told = self._clock()

    def _fails(self, request: Any) -> None:
        self._ends(request)
        if self._is_coming(request):
            self._opens_nothing()

    def _is_coming(self, request: Any) -> bool:
        return self._coming is not None and self._coming[0] == request

    def _opens_nothing(self) -> None:
        self._coming = None

    def _on_its_way(self) -> bool:
        if self._told is not None and self._clock() - self._told > _OPENS_WITHIN:
            self._opens_nothing()
        return self._coming is not None

    def _here(self) -> None:
        self.in_parts = self._on_its_way()  # an address that a script only writes asks for no page, and none is built
        self._coming, self.came_at = None, self._clock()

    def _built(self) -> None:
        if self.in_parts:
            self.in_parts, self.came_at = False, self._clock()

    def came_since(self, moment: float) -> bool:
        """Whether a page came in place of the one that was open at ``moment``, or still comes: what was seen then is not of it."""
        return self._on_its_way() or self.in_parts or self.came_at >= moment

    def coming(self, mask: Callable[[str], str] = str) -> tuple[str, float] | None:
        """The page that is on its way in place of this one, as ``GET /reports``, and when it was asked for (#482)."""
        if not self._on_its_way() or self._coming is None:
            return None
        request, at = self._coming
        return _request(request.method, request.url, mask)[:_MAX_REQUEST_CHARS], at

    def _begins_to_answer(self, response: Any) -> None:
        sent = None if response.request.resource_type == "document" else self._open.get(response.request)
        self._answered(response.request)
        if sent is not None and "event-stream" not in (kind := response.headers.get("content-type", "")):
            self._in_parts[response.request] = sent
            if response.status >= 400:
                self._refused.add(response.request)
            if _STREAMED.match(kind):
                self._began[response.request] = self._clock()
        if self._is_coming(response.request) and response.status in (204, 205):  # no content: the page stays as it is
            self._opens_nothing()

    def _answered(self, request: Any) -> None:
        self._ends(request)
        if request.resource_type == "document" and request.frame == self._page.main_frame:
            self._opened = self._clock()

    def writes(self, since: float, mask: Callable[[str], str] = str) -> list[str]:
        """Those that write and were sent at ``since`` or later, as ``POST /api/loans had no answer after 10.2 s``.

        One sent before is not what the check did. The time is the request's own: one sent just now has not waited long.
        """
        return self._said([(request, at) for request, at in self._open.items() if at >= since and request.method not in _READS], mask)

    def all(self, mask: Callable[[str], str] = str) -> list[str]:
        """Every one of the page as it is open now, said the same way: what it shows may still change (#325).

        One of a page that was left never ends: the browser drops it, and nothing says so.
        """
        return self._said([(request, at) for request, at in self._open.items() if at >= self._opened], mask)

    def _said(self, sent: list[tuple[Any, float]], mask: Callable[[str], str]) -> list[str]:
        now = self._clock()
        return [
            f"{_request(request.method, request.url, mask)[:_MAX_REQUEST_CHARS]} had no answer after {now - at:.1f} s"
            for request, at in sent[:MAX_WRITES]
        ]

    def owed(self, app_url: str) -> bool:
        """Whether the app's own server has not answered something the page asked as it is open now, or the page that comes next (#366)."""
        asked = [request.url for request, at in self._open.items() if at >= self._opened]
        asked += [self._coming[0].url] if self._on_its_way() and self._coming is not None else []
        return any(_own(url, app_url) for url in asked)

    def open(self) -> set[Any]:
        """Those that have no answer now: what a page still waits for may change it by itself (#508)."""
        return set(self._open)

    def asked(self, acted_at: float) -> dict[Any, tuple[str, str, bool]]:
        """What the page as it is open now still waits for: each request -> its method, its address (``_address``), and
        whether it can be a save of the check: it writes, and was sent at ``acted_at`` or later. The page reads an answer when
        all of it is there, so one that has only begun is waited for too, unless it comes word by word."""
        return {
            request: (request.method, _address(request.url), at >= acted_at and request.method not in _READS)
            for request, at in [*self._open.items(), *self._in_parts.items()]
            if at >= self._opened and not self._streams(request)
        }

    def _streams(self, request: Any) -> bool:
        return self._clock() - self._began.get(request, math.inf) > _STREAMS_AFTER

    def sent_between(self, request: Any, since: float, until: float) -> bool:
        return since <= self._open.get(request, self._in_parts.get(request, math.inf)) <= until and not self._streams(request)

    def reads(self, since: float, until: float) -> bool:
        """Whether one that only reads and was sent between the two has no answer: what is saved may wait for it."""
        return any(since <= at <= until and request.method in _READS for request, at in self._open.items())


def may_store(method: str, url: str = "", kind: str = "", body: bytes | None = None) -> bool:
    """Whether a request can have changed what is stored, on whatever server: a hosted database is where many apps save (#366).

    By its method, and a POST whose ``body`` is a GraphQL query by that; any other query that is sent as a POST is not told from
    a change, and counts. Left out, though they may change something: a GET, a beacon, and what goes over a socket, which is no
    request. A request that a stub answers (``[checks.routes]``) reaches no server: the runner does not ask about it.
    """
    if method in _READS or kind == "ping" or urlsplit(url).path.startswith(_OF_THE_DEV_SERVER):
        return False
    return not (method == "POST" and _is_a_graphql_query(body))


# How a GraphQL document that only reads begins, after its comments. A `query` can be a search for "shoes" or a SQL statement.
_GRAPHQL_READS = re.compile(r"\s*(?:\{|(?:query|subscription|fragment)\b)")
_MAX_QUERY_BYTES = 200_000


def _is_a_graphql_query(body: bytes | None) -> bool:
    """Whether ``body`` is GraphQL that only reads: a JSON object, or a list of them, each with the text of its query and no
    ``mutation`` in it. One that only names what it runs (``operationName``, a persisted query) does not say what that does."""
    if not body or len(body) > _MAX_QUERY_BYTES:
        return False
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):  # not JSON, not text, or nested without end: a page can send anything
        return False
    texts = [one.get("query") if isinstance(one, dict) else None for one in (sent if isinstance(sent, list) else [sent])]
    return bool(texts) and all(isinstance(text, str) and _only_reads(text) for text in texts)


def _only_reads(document: str) -> bool:
    first = next((line for line in document.splitlines() if line.strip() and not line.lstrip().startswith("#")), "")
    return _GRAPHQL_READS.match(first) is not None and "{" in document and "mutation" not in document


class AnswerTo:
    """What one step made the page ask for, and whether that has its answer: the step that sends a sign-in (#359).

    ``begin`` is called right before the step, with what tells whether the body of a request has the password in it. One that has
    is the sign-in, wherever it comes in the order (a challenge can be answered first), and only that one fails it when it gets no
    answer. A short password is also a word that a tracker or a poll sends, so once one of them was answered, none fails it. A
    password can also be hashed first, go by a socket or be checked in the page, and then no request has it. Not every request is
    the step's either, and an app that polls always has one. So ``first`` holds the ones sent before any of them had its answer
    and until ``sent`` is called, and what is written after that until a write had its answer, as a form may ask for a token
    first. ``then`` holds what comes later, and what is still open once a write has its answer: it may still say how it went (who
    is signed in, the rest of an answer), or be of a poll or a tracker. A read of what the page had asked for before the step is a
    poll and in none of them; a write to the same address is not, as every request of a GraphQL app goes to one.

    An answer counts from its first byte: the page's script has it then, and asks for the next thing before it has ended.
    """

    def __init__(self, page: Page) -> None:
        self._known: set[tuple[str, str]] = set()
        self._has_it: Callable[[str], bool] = lambda _body: False
        self._proof: list[Any] = []  # those with the password in them
        self._first: list[Any] = []
        self._then: set[Any] = set()
        self._begun = self._sent = self._written = False
        self.answered = False  # whether the sign-in, or one of the first, has its answer
        self.proven = False  # whether one with the password in it has
        self.left = False  # another page is there: what this one waited for is over
        page.on("request", self._begins)
        page.on("response", lambda response: self._answers(response.request))
        page.on("requestfinished", self._ends)
        page.on("requestfailed", self._ends)
        page.on("domcontentloaded", lambda _page: self._leaves())

    def begin(self, has_it: Callable[[str], bool]) -> None:
        self._has_it = has_it
        for waited_for in (self._proof, self._first, self._then):
            waited_for.clear()
        self._begun, self._sent, self._written, self.answered, self.proven, self.left = True, False, False, False, False, False

    def sent(self) -> None:
        self._sent = True

    def _begins(self, request: Any) -> None:
        writes = request.method not in _READS
        if request.resource_type not in _BY_SCRIPT and (not writes or request.resource_type in ("ping", "document")):
            return  # the page that a form opens is waited for as a page
        key = (request.method, request.url.partition("#")[0].partition("?")[0])
        known = key in self._known
        self._known.add(key)
        if not self._begun or (known and not writes):
            return
        if writes and self._has_it(_body(request)):
            self._proof.append(request)
        elif self._sent and known:
            self._then.add(request)
        elif (writes and not self._written) or not (self._sent or self.answered):
            self._first.append(request)
        else:
            self._then.add(request)

    def _answers(self, request: Any) -> None:
        if request not in self._proof and request not in self._first:
            return
        self.proven = self.proven or request in self._proof
        self._forget(request)
        self.answered = True
        self._then.add(request)
        if request.method not in _READS:
            self._written = True
            self._then.update(self._first)
            self._first.clear()

    def _ends(self, request: Any) -> None:
        self._then.discard(request)
        self._forget(request)  # when it still waited for its answer it failed: that is none, and one to a tracker often does

    def _forget(self, request: Any) -> None:
        for waited_for in (self._proof, self._first):
            if request in waited_for:
                waited_for.remove(request)

    def _leaves(self) -> None:
        self.left = self._begun

    def waits(self) -> bool:
        """Whether what the sign-in is, or can be, has no answer yet."""
        return bool(self._proof or self._first)

    def then(self) -> bool:
        return bool(self._then)

    def silent(self, mask: Callable[[str], str] = str) -> list[str]:
        """The sign-in that has no answer, as ``POST /api/login``: only what has the password in it can be one, and none is once one
        of them was answered."""
        return [] if self.proven else [_request(request.method, request.url, mask)[:_MAX_REQUEST_CHARS] for request in self._proof]


def _body(request: Any) -> str:
    """What ``request`` sends, to be looked at and not kept; '' when that is no text."""
    try:
        return request.post_data or ""
    except UnicodeDecodeError:
        return ""


def watch_answers(page: Page, log: RequestLog) -> None:
    """Note in ``log`` every request of ``page`` to the app's own server, and how it ended."""
    page.on("request", log.sent)
    page.on("response", lambda response: log.answered(response.request, response.status))
    page.on("requestfailed", lambda request: log.failed(request, request.failure))
