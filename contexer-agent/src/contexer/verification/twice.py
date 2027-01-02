"""One press of a check as a double click, and what the page then sends the app's own server (#630).

The runner makes the step ``at`` a real double click while :class:`TwoPresses` is set on it, and waits for the answers as it does
before a page is opened again. The requests of the page's script are held until the second press is made: a server on the
same machine answers before that, and a form that closes once it is saved would look guarded, which it is not on a network.

What is kept here (addresses, headers, bodies, answers) is in memory only, for ``graph/double_press.py`` to compare.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from contexer.observer.network import _BY_SCRIPT, _own, may_store

if TYPE_CHECKING:
    from playwright.async_api import Page

# How long a request waits for the second press, at most: the driver makes both within milliseconds.
HELD_SECONDS = 3.0
# How long the answers may take to be read once the runner has waited for them.
_READ_SECONDS = 5.0


@dataclass(frozen=True)
class Post:
    """One ``POST`` the press sent, whole and unmasked: never shown, and never stored."""

    url: str
    headers: dict[str, str]
    body: bytes
    status: int | None  # None: no answer came
    answer: bytes = b""

    @property
    def saved(self) -> bool:
        return self.status is not None and 200 <= self.status < 300


class TwoPresses:
    """Makes the step ``at`` of a check a double click. ``told`` says that it was made and ``posts`` is all it sent.

    ``once``: it stays one press, and what that sends is read in the same way, to compare the two.
    """

    def __init__(self, at: int, *, once: bool = False) -> None:
        self.at, self.once = at, once
        self.told = False
        self.posts: list[Post] = []
        self._sent: list[Any] = []
        self._page: Any = None
        self._both = asyncio.Event()

    async def begin(self, page: Page, app_url: str) -> None:
        """Called right before the press. A replay that is made again starts with nothing seen."""
        self.told, self.posts, self._sent = False, [], []
        self._both.clear()
        if self._page is page:  # the step is tried once more on it, and its requests are watched already
            return
        self._page = page

        def note(request: Any) -> None:
            if request.method == "POST" and _own(request.url, app_url) and may_store("POST", request.url, request.resource_type):
                self._sent.append(request)

        page.on("request", note)
        with contextlib.suppress(Exception):  # without it the press is made all the same
            await page.route(lambda url: _own(url, app_url), self._hold)

    async def _hold(self, route: Any) -> None:
        if route.request.method == "POST" and route.request.resource_type in _BY_SCRIPT:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._both.wait(), HELD_SECONDS)
        with contextlib.suppress(Exception):  # the page was left or closed meanwhile
            await route.fallback()  # a route of `[checks.routes]` may still answer it

    def release(self) -> None:
        """Both presses are made, or the step failed."""
        self._both.set()

    async def read(self) -> None:
        """Read what was sent and how it was answered. Nothing is told when that takes too long."""
        with contextlib.suppress(Exception):
            self.posts = list(await asyncio.wait_for(asyncio.gather(*(_read(request) for request in self._sent)), _READ_SECONDS))
            self.told = True


async def _read(request: Any) -> Post:
    response = await request.response()
    answer = b""
    if response is not None:
        with contextlib.suppress(Exception):  # the page was left, and the browser keeps no answer of it
            answer = await response.body()
    return Post(request.url, dict(request.headers), request.post_data_buffer or b"", response.status if response is not None else None, answer)
