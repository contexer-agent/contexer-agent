"""Where a person clicks a checkbox or a radio button that the app hides and draws with its label (#517).

Tailwind's toggle is the usual one: an input of one pixel, and beside it in the same label the switch that everybody
sees. The driver aims at the input, and the label lies over it. A person clicks the label, and so does the step then.

Only for an input nobody can click, and only its own label: a box that is in sight and has something else over it is
covered, for a person too, and the driver says so.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from playwright.async_api import ElementHandle, Position

T = TypeVar("T")

# {}: the step acts on the input itself. {wait}: nothing to click now. Else the number of its label, and where in it: the
# middle, or the nearest place that no link or button in the label has for itself.
_SPOT_JS = """(el, action) => {
  const labels = [...(el.labels || [])];
  if (!el.isConnected || !['checkbox', 'radio'].includes(el.type) || !labels.length) return {};
  if (action !== 'click' && el.checked === (action === 'check') && !el.indeterminate) return {};
  if (action === 'uncheck' && el.type === 'radio') return {};
  const hit = (x, y) => el.getRootNode().elementFromPoint(x, y);
  const show = (one) => one.scrollIntoViewIfNeeded ? one.scrollIntoViewIfNeeded() : one.scrollIntoView({ block: 'nearest' });
  show(el);
  const own = el.getBoundingClientRect(), over = hit(own.x + own.width / 2, own.y + own.height / 2);
  const unseen = !over || own.width <= 1 || own.height <= 1 || getComputedStyle(el).opacity === '0';
  if (over === el && own.width > 1 && own.height > 1) return {};
  if (!unseen && !labels.some((label) => label.contains(over))) return {};
  const USED = 'a, button, input, select, textarea, summary, [contenteditable], [role=button], [role=link]';
  for (const [index, label] of labels.entries()) {
    show(label);
    const box = label.getBoundingClientRect(), style = getComputedStyle(label);
    for (const down of [0.5, 0.25, 0.75, 0.1, 0.9]) {
      for (const along of [0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9, 0.05, 0.95]) {
        const x = box.x + box.width * along, y = box.y + box.height * down, at = hit(x, y);
        if (!at || !label.contains(at)) continue;
        const used = at.closest(USED);
        if (used && used !== el && label.contains(used)) continue;
        return { index, x: x - box.x - (parseInt(style.borderLeftWidth) || 0), y: y - box.y - (parseInt(style.borderTopWidth) || 0) };
      }
    }
  }
  return { wait: true };
}"""


async def answered(asked: Awaitable[T], seconds: float = 0.5) -> asyncio.Future[T]:
    """``asked``, a question about one element, after ``seconds`` at most; not ``done()`` when there was no answer.

    The driver gives such a question no time limit, and answers none while another page is on its way. It is left to itself
    then: one that is cancelled is waited for once more.
    """
    asking = asyncio.ensure_future(asked)
    asking.add_done_callback(lambda task: task.cancelled() or task.exception())
    await asyncio.wait({asking}, timeout=seconds)
    return asking


async def label_to_click(box: ElementHandle, action: str, ends: float) -> tuple[ElementHandle, Position] | None:
    """The label to click for ``box``, and where in it; None when the step acts on the box itself.

    A label that is covered is waited for. The last part of the time is the driver's, who says why nothing could be clicked;
    it waits by itself for a box that is locked, also when it is given the label.
    """
    began = time.monotonic()
    until = ends - min(1.0, (ends - began) / 3)
    while True:
        asking = await answered(box.evaluate(_SPOT_JS, action))
        if asking.done():
            if asking.exception():
                return None  # it is gone; the driver says how
            spot: dict[str, Any] = asking.result()
            if "index" in spot:
                label = await answered(box.evaluate_handle("(el, index) => el.labels[index]", spot["index"]))
                element = label.result().as_element() if label.done() and not label.exception() else None
                return (element, {"x": spot["x"], "y": spot["y"]}) if element is not None else None
            if not spot:
                return None
        if time.monotonic() >= until:
            return None
        await asyncio.sleep(0.1)
