"""A page that stopped answering, as one whose script runs in an endless loop (#471).

Such a page never gives the browser back. Playwright waits for its answer without a limit in ``count``, ``evaluate`` and
``element_handles``, and a screenshot with a limit of its own does not come back either. A coding agent writes such a loop
easily, and the check on it never ended. Closing the context ends every call that waits in it, at once.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, TypeVar

logger = logging.getLogger(__name__)
C = TypeVar("C")

# Seconds before the page is asked, and between two questions. Most checks are done by then, and a trace is not full of it.
ASKED_AFTER = 5.0
# Seconds without an answer after which the page is given up. The longest answer seen from a right page, on a computer at
# full load, took 1.4 s.
SILENT_FOR = 15.0
# Seconds the page may take that another one is opened from. Until the new one is there, the browser answers nothing about
# the old one, and a dev server compiles a page when it is first asked for: the sign-in gives it 60 s.
OPENED_WITHIN = 90.0
# Megabytes of free memory below which it is said beside a silent page. Seen with 30 to 360 MB free: a right page was silent (#629).
LITTLE_MEMORY = 500


class PageStuck(Exception):
    """The page stopped answering, and its context was closed for it. ``silent``: the page was there; both causes that can have."""

    def __init__(self, why: str, silent: str = "") -> None:
        super().__init__(why)
        self.silent = silent


def why_silent() -> str:
    """Both causes of a page that is silent from the start. Nothing in the browser tells them apart.

    Asked before the page is closed, which gives back the memory it held."""
    free = free_memory()
    little = f" ({free} MB of memory free)" if free is not None and free < LITTLE_MEMORY else ""
    return f"a script on it may run in an endless loop, or this computer is too busy{little}"


def free_memory() -> int | None:
    """The megabytes of memory this computer has free; None where that is not known."""
    try:
        if sys.platform == "win32":
            status = (ctypes.c_ulonglong * 8)()  # MEMORYSTATUSEX: its size and the load in the first, then total, free, ...
            ctypes.cast(status, ctypes.POINTER(ctypes.c_ulong))[0] = ctypes.sizeof(status)
            return status[2] >> 20 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        return next((int(line.split()[1]) >> 10 for line in lines if line.startswith("MemAvailable:")), None)
    except (OSError, ValueError, IndexError):  # macOS has no such file
        return None


@asynccontextmanager
async def answering(context: C) -> AsyncIterator[C]:
    """``context``, with its first page watched while the body works on it. One that stops answering has it closed.

    What the body waits for then ends with an error of Playwright, so the body ends by itself. However it ended,
    :class:`PageStuck` is raised in its place: what it made of those errors says nothing of the app.

    A body that ends while the page still owes an answer waits for that: a page that loops while it loads ends a ``goto``
    with "Timeout", which says nothing of the loop. A right page answers at once. Not when the server has not sent the
    page yet: "Timeout" says it all then.
    """
    watch = _Watch(context)
    watching = asyncio.ensure_future(watch.run())
    watching.add_done_callback(lambda task: task.cancelled() or task.exception())
    failed: Exception | None = None
    try:
        try:
            yield context
        except Exception as exc:  # noqa: BLE001 - raised again below, unless the page is why
            failed = exc
        while watch.owes_an_answer() and not watching.done():
            await asyncio.wait({watching}, timeout=0.05)
    finally:
        watching.cancel()
    if watch.why:
        raise PageStuck(watch.why, watch.silent)
    if failed is not None:
        raise failed


class _Watch:
    """Asks the first page of a context for a sign of life, and closes the context of one that gives none."""

    def __init__(self, context: Any) -> None:
        self.why = ""  # why the context was closed
        self.silent = ""  # of a page that was there and did not answer, not of one that did not come: why_silent
        self._context = context
        self._asked: asyncio.Future[Any] | None = None  # the last question
        self._on_its_way: set[Any] = set()  # the documents that were asked for and have no answer yet
        context.on("request", lambda request: self._on_its_way.add(request) if request.resource_type == "document" else None)
        context.on("response", lambda response: self._on_its_way.discard(response.request))
        context.on("requestfailed", lambda request: self._on_its_way.discard(request))

    def owes_an_answer(self) -> bool:
        return self._asked is not None and not self._asked.done() and not self._opens()

    def _opens(self) -> bool:
        """Whether another page is on its way to where the first one is; a frame in it is none."""
        page = next(iter(self._context.pages), None)
        return page is not None and any(request.frame == page.main_frame for request in self._on_its_way)

    async def run(self) -> None:
        while not self.why:
            await asyncio.sleep(ASKED_AFTER)
            page = next(iter(self._context.pages), None)
            if page is not None:
                self.why = await self._ask(page)
        logger.debug("The context of a page is closed: %s", self.why)
        await self._context.close()

    async def _ask(self, page: Any) -> str:
        """Why the page is given up; nothing when it answered. An error is an answer too: the page was just left, or closed."""
        # Beside the wait for it: a call of Playwright that is cancelled waits for the page once more.
        self._asked = asked = asyncio.ensure_future(page.evaluate("1"))
        asked.add_done_callback(lambda task: task.cancelled() or task.exception())
        began = silent = time.monotonic()
        while not asked.done():
            await asyncio.wait({asked}, timeout=0.2)
            now = time.monotonic()
            if self._opens():
                silent = now
                if now - began > OPENED_WITHIN:
                    return f"the page that was being opened did not come within {OPENED_WITHIN:.0f} s"
            elif now - silent > SILENT_FOR:
                self.silent = why_silent()
                return f"the page stopped answering for {SILENT_FOR:.0f} s: a script on it may run in an endless loop"
        return ""
