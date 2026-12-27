"""What a page says, read in the browser: its outline, and the texts a person can see on it. Its parts too (``parts.py``).

``keep.py`` makes checks of the outline and compares the texts before and after the looks of a page were replaced. The meter
that measures how a page looks reads it too, in the same opening, and the script runs in the same world of its own
(``world.py``): the page was written by the coding agent
whose work is looked at, and may answer for itself what it likes.

A text counts as seen when it takes up room, in a place that can be scrolled to, and nothing around it hides it: not
``display: none``, not no opacity, not one pixel of it, not nine thousand pixels to the left. What it is painted with is not
looked at; ``low-contrast`` is the rule for that.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from contexer.look.keep import no_longer_said
from contexer.look.measure import MOST_FRAMES, LookMeter, _bounded, measure_pages
from contexer.look.models import Look, Parts
from contexer.look.parts import in_the_dom, read_parts, steady
from contexer.look.world import World
from contexer.observer.playwright import capture_ui_snapshot
from contexer.verification.checks import mask_here

if TYPE_CHECKING:
    from playwright.async_api import Page

    from contexer.verification.routes import Route

logger = logging.getLogger(__name__)

READ_SECONDS = 6.0  # for one page: a usual one takes under 0.1 s, once nothing loads any more
_IDLE_MS = 3000
MAX_TEXTS, MAX_TEXT = 2000, 300  # of a page, and characters of one
_MAX_OUTLINE = 200_000

_TEXTS_JS = """([most, longest]) => {
  const said = [];
  const wide = () => Math.max(document.documentElement.scrollWidth, window.innerWidth);
  const hidden = (el) => {
    for (let at = el; at; at = dom.parent(at) || (dom.root(at) instanceof ShadowRoot ? dom.root(at).host : null)) {
      const style = getComputedStyle(at), box = dom.box(at);
      const cut = /hidden|clip/;
      if ((cut.test(style.overflowX) && box.width < 2) || (cut.test(style.overflowY) && box.height < 2)) return true;
      const inset = /^inset\\((\\d+(?:\\.\\d+)?)%/.exec(style.clipPath);
      if (inset && Number(inset[1]) >= 50) return true;
    }
    return !dom.visible(el, { opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: false });
  };
  const inside = (box) => box.width >= 2 && box.height >= 2 && box.right + scrollX > 0 && box.bottom + scrollY > 0 && box.left + scrollX < wide();
  const put = (text) => { const flat = text.replace(/\\s+/g, " ").trim(); if (flat && said.length < most) said.push(flat.slice(0, longest)); };
  const read = (root) => {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node && said.length < most; node = walk.nextNode()) {
      if (node.nodeType === Node.TEXT_NODE) {
        const el = node.parentElement;
        if (!node.data.trim() || !el || ["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "OPTION", "TEXTAREA"].includes(dom.tag(el).toUpperCase()) || hidden(el)) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        if (inside(range.getBoundingClientRect())) put(node.data);
        continue;
      }
      // What an element says without a text of its own. Never the value of a field: somebody may have typed it.
      const label = dom.attribute(node, "alt") || dom.attribute(node, "placeholder")
        || (dom.tag(node) === "input" && ["submit", "button", "reset"].includes(node.type) ? node.value : "");
      if (label && inside(dom.box(node)) && !hidden(node)) put(label);
      if (dom.shadow(node)) read(dom.shadow(node));
    }
  };
  read(document.body);
  return said;
}"""


async def _loaded_again(page: Page) -> None:
    await page.reload(wait_until="load", timeout=READ_SECONDS * 1000)


async def _texts(world: World, frame: str) -> list[Any]:
    return (await world._evaluate(f"{in_the_dom(_TEXTS_JS)}({json.dumps([MAX_TEXTS, MAX_TEXT])})", frame)).get("value") or []


class Said(BaseModel):
    """One page, as it was opened. All of it is the page's text: masked, and data."""

    path: str  # as it was asked for
    outline: str = ""
    texts: list[str] = Field(default_factory=list)
    parts: Parts | None = None
    problem: str = ""  # why it was not read, in our own words


class SaidMeter(LookMeter):
    """A meter that reads what each page says and is made of too (``Look.texts``, ``Look.parts``), and its outline: one
    :class:`Said` for each look.

    ``twice``: a page that is opened to be measured is loaded a second time and read again, and only what it said both times
    counts. A clock, a quote of the day or a list in a random order is nothing that a change can have taken away.
    ``again``: a reading that failed is tried once more, because nobody opens this page a second time for it. So it is with
    ``twice``. With ``also_looks`` turned off nothing is measured, for a page that is only opened to be read.
    """

    def __init__(self, *args: Any, twice: bool = False, again: bool = False, also_looks: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.twice, self.again, self.also_looks = twice, again or twice, also_looks
        self._read: dict[int, Said] = {}

    async def measure(self, page: Page, *, after: str = "", as_opened: bool = True, missing: bool = False) -> Look:
        first = Said(path="")
        if self.twice and not missing and not await _bounded(self._reads(page, first), READ_SECONDS):
            await _bounded(_loaded_again(page), READ_SECONDS)
        look = await super().measure(page, after=after, as_opened=as_opened, missing=missing)
        if first.texts:
            look.texts = [text for text in look.texts if text not in no_longer_said(look.texts, first.texts)]
        if first.parts is not None and look.parts is not None:
            look.parts = steady(look.parts, first.parts)
        return look

    async def _look(self, page: Page, *, after: str, as_opened: bool, missing: bool) -> Look:
        said = Said(path="", problem="the app answers that it has no such page" if missing else "")
        if not missing:
            said.problem = await _bounded(self._reads(page, said), READ_SECONDS)
            if said.problem and self.again:
                # A computer that was busy for a moment. This is the page before the change: with nothing to compare with, no
                # run that replaces its look could end well, and what the app looks like today would be a guess.
                said.problem = await _bounded(self._reads(page, said), READ_SECONDS)
        # Before the looks: measuring resizes the page, and it gets no answers from its server any more.
        look = await super()._look(page, after=after, as_opened=as_opened, missing=missing) if self.also_looks else Look(path="", missing=missing)
        look.texts, look.parts = said.texts, said.parts
        self._read[id(look)] = said
        return look

    async def _reads(self, page: Page, said: Said) -> None:
        mask = mask_here()
        try:
            # What a check waited for is there, and what the page loads after that may not be.
            await page.wait_for_load_state("networkidle", timeout=_IDLE_MS)
        except Exception as exc:  # noqa: BLE001 - a page that polls never goes idle: it is read as it is
            logger.debug("A page did not go idle before it was read: %s", type(exc).__name__)
        outline = mask(await capture_ui_snapshot(page, None))[:_MAX_OUTLINE]
        world = await World.of(page)
        try:
            texts: list[Any] = await _texts(world, "")
            parts = await read_parts(world, mask)
            for frame in (await world.frames())[:MOST_FRAMES]:  # the app's own frames are part of the page, as in measure.py
                if len(texts) < MAX_TEXTS:
                    texts += await _texts(world, frame)
        finally:
            await world.close()
        said.outline, said.texts, said.parts = outline, [mask(str(text)) for text in texts[:MAX_TEXTS]], parts

    def said(self, paths: Sequence[str]) -> list[Said]:
        """What was read of each of ``paths``, which are the ones that were given to ``measure_pages``, in that order."""
        asked = list(dict.fromkeys(paths))
        looks = [*self.looks[: len(asked)], *[None] * (len(asked) - len(self.looks))]
        read = [self._read.get(id(look)) or Said(path="", problem=look.problem if look else "it was not opened") for look in looks]
        return [one.model_copy(update={"path": path}) for path, one in zip(asked, read, strict=True)]


async def read_pages(
    base_url: str,
    paths: Sequence[str],
    *,
    storage_state: dict[str, Any] | None = None,
    routes: Sequence[Route] = (),
    timeout_scale: float = 1.0,
) -> list[Said]:
    """Open each path once and read it. One :class:`Said` for each, with a ``problem`` for a page that could not be read."""
    meter = SaidMeter(also_looks=False)
    await measure_pages(base_url, paths, meter, storage_state=storage_state, routes=routes, timeout_scale=timeout_scale)
    return meter.said(paths)
