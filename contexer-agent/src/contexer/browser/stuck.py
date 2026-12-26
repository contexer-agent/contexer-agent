"""A page that stopped answering, as one whose script runs in an endless loop (#471).

Such a page never gives the browser back. Playwright waits for its answer without a limit in ``count``, ``evaluate`` and
``element_handles``, and a screenshot with a limit of its own does not come back either. A coding agent writes such a loop
easily, and the check on it never ended. Closing the context ends every call that waits in it, at once.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, TypeVar

logger = logging.getLogger(__name__)
C = TypeVar("C")

# Seconds before the page is asked, and between two questions. Most checks are done by then, and a trace is not full of it.
ASKED_AFTER = 5.0
# Seconds without an answer after which the page is given up. The longest answer seen from a right page, on a computer at
# full load, took 1.4 s.
SILENT_FOR = 15.0


class PageStuck(Exception):
    """The page stopped answering, and its context was closed for it."""


@asynccontextmanager
async def answering(context: C) -> AsyncIterator[C]:
    """``context``, with its first page watched while the body works on it. One that stops answering has it closed.

    What the body waits for then ends with an error of Playwright, so the body ends by itself. However it ended,
    :class:`PageStuck` is raised in its place: what it made of those errors says nothing of the app.

    A body that ends while the page still owes an answer waits for that: a page that loops while it loads ends a ``goto``
    with "Timeout", which says nothing of the loop. A right page answers at once.
    """
    stuck: list[str] = []
    asked: list[asyncio.Future[Any]] = []  # the last question
    watching = asyncio.ensure_future(_watch(context, asked, stuck))
    watching.add_done_callback(lambda task: task.cancelled() or task.exception())
    failed: Exception | None = None
    try:
        try:
            yield context
        except Exception as exc:  # noqa: BLE001 - raised again below, unless the page is why
            failed = exc
        if asked and not asked[-1].done():
            await asyncio.wait({watching, asked[-1]}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        watching.cancel()
    if stuck:
        raise PageStuck(stuck[0])
    if failed is not None:
        raise failed


async def _watch(context: Any, asked: list[asyncio.Future[Any]], stuck: list[str]) -> None:
    while True:
        await asyncio.sleep(ASKED_AFTER)
        page = next(iter(context.pages), None)
        if page is None:
            continue
        # Beside the wait for it: a call of Playwright that is cancelled waits for the page once more. An error is an
        # answer too: the page is just being left, or was closed.
        asked[:] = [asyncio.ensure_future(page.evaluate("1"))]
        asked[0].add_done_callback(lambda task: task.cancelled() or task.exception())
        done, _ = await asyncio.wait(asked, timeout=SILENT_FOR)
        if not done:
            stuck.append(f"the page stopped answering for {SILENT_FOR:.0f} s: a script on it may run in an endless loop")
            logger.debug("A page gave no answer for %.0f s: its context is closed.", SILENT_FOR)
            await context.close()
            return
