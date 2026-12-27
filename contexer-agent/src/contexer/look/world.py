"""A JavaScript world of our own in a page, and in the frames of the app that stand in it.

It shares only the elements with the page: a page that replaces ``getComputedStyle`` cannot fool it, and a content policy
does not stop it. It is made through CDP (``Page.createIsolatedWorld``) and holds ``page.js``, ``facts.js`` and
``ground.js``, which are sent once for each document.
"""

from __future__ import annotations

import json
import logging
from functools import cache
from importlib.resources import files
from typing import TYPE_CHECKING, Any

from contexer.observer.network import site

if TYPE_CHECKING:
    from playwright.async_api import CDPSession, Page

logger = logging.getLogger(__name__)

_NAME = "contexer-look"


@cache
def _script() -> str:
    page, facts, ground = (files("contexer.look").joinpath(name).read_text(encoding="utf-8") for name in ("page.js", "facts.js", "ground.js"))
    return f"({page})({facts}, {ground})"


class World:
    """One CDP session of a page. :meth:`call` runs a function of ``page.js`` in the page, or in one of its frames."""

    def __init__(self, page: Page, session: CDPSession) -> None:
        self.page = page
        self.session = session
        self._worlds: dict[str, int] = {}  # by the id of a frame; "" is the page itself

    @classmethod
    async def of(cls, page: Page) -> World:
        return cls(page, await page.context.new_cdp_session(page))

    async def close(self) -> None:
        try:
            await self.session.detach()
        except Exception:  # noqa: BLE001 - the page went away, and the session with it
            pass

    async def send(self, method: str, **given: Any) -> Any:
        return await self.session.send(method, given)

    async def call(self, name: str, argument: Any = None, *, frame: str = "") -> Any:
        """What ``contexer.<name>(argument)`` returns, as data."""
        return (await self._evaluate(f"contexer.{name}({json.dumps(argument)})", frame)).get("value")

    async def node(self, expression: str) -> str:
        """The CDP id of the object that ``expression`` is in our world of the page."""
        return (await self._evaluate(expression, "", returnByValue=False))["objectId"]

    async def _evaluate(self, expression: str, frame: str, **how: Any) -> dict[str, Any]:
        for again in (True, False):
            if frame not in self._worlds:
                self._worlds[frame] = await self._make(frame)
            try:
                answer = await self.send(
                    "Runtime.evaluate", **{"expression": expression, "contextId": self._worlds[frame], "returnByValue": True, "awaitPromise": True, **how}
                )
            except Exception as exc:  # noqa: BLE001 - told apart by what it says
                if not again or "context" not in str(exc).lower():
                    raise
                del self._worlds[frame]  # the page went to another document, which has a world of its own
                continue
            if "exceptionDetails" in answer:
                raise _stopped(answer["exceptionDetails"])
            return answer["result"]
        raise RuntimeError("the page went from one document to the next")

    async def _make(self, frame: str) -> int:
        frame = frame or (await self.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
        world = (await self.send("Page.createIsolatedWorld", frameId=frame, worldName=_NAME))["executionContextId"]
        answer = await self.send("Runtime.evaluate", expression=_script(), contextId=world)
        if "exceptionDetails" in answer:
            raise _stopped(answer["exceptionDetails"])
        return world

    async def frames(self) -> list[str]:
        """The frames of this app in the page, those in frames too, from the outside in. One of another site is not among them.

        What a page writes into a frame itself (``srcdoc``, ``about:blank``) is the app's, as the page is.
        """
        tree = (await self.send("Page.getFrameTree"))["frameTree"]
        home = site(tree["frame"]["url"])
        found: list[str] = []
        waiting = list(tree.get("childFrames", []))
        while waiting:
            one = waiting.pop(0)
            url = one["frame"]["url"]
            if url.startswith(("about:", "blob:")) or site(url) == home:
                found.append(one["frame"]["id"])
                waiting += one.get("childFrames", [])
        return found


def _stopped(details: dict[str, Any]) -> RuntimeError:
    # Where in our own script, never what the error says: it can quote the page.
    return RuntimeError(f"the script stopped at line {details.get('lineNumber', 0) + 1}, column {details.get('columnNumber', 0) + 1}")
