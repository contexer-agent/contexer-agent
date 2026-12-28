"""Where a person clicks a checkbox or a radio button that the app hides and draws with its label (#517).

Tailwind's toggle is the usual one: an input of one pixel, and beside it in the same label the switch that everybody
sees. The driver aims at the input, and the label lies over it. A person clicks the label, and so does the step then.

Only for an input nobody can click, and only its own label: a box that is in sight and has something else over it is
covered, for a person too, and the driver says so. The same for a label: one that nobody sees is not clicked, and one
whose middle is covered is not clicked at a free edge.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, TypeVar

from playwright.async_api import TimeoutError as OutOfTime

if TYPE_CHECKING:
    from playwright.async_api import ElementHandle, Position
    from playwright.async_api import Locator as PWLocator

T = TypeVar("T")

_SEEN = """const sized = (one) => { const { width, height } = one.getBoundingClientRect(); return width > 1 && height > 1; };
  const seen = (one) => sized(one) && one.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  const isBox = (one) => one.type === 'checkbox' || one.type === 'radio';"""

# {}: the step acts on the input itself. {wait}: nothing to click now. Else the number of its label, and where in it: the
# middle, or the nearest place that no link or button in the label has for itself. A page may scroll smoothly, and would
# still be on its way at the next look, so what is out of sight is brought at once, and to the middle: a bar may lie over
# the edges of the window.
_SPOT_JS = f"""(el, action) => {{
  {_SEEN}
  if (!el.isConnected || !isBox(el) || !el.labels || !el.labels.length) return {{}};
  if (action !== 'click' && el.checked === (action === 'check')) return {{}};
  if (action === 'uncheck' && el.type === 'radio') return {{}};
  const hit = (x, y) => el.getRootNode().elementFromPoint(x, y);
  const middle = (box) => hit(box.x + box.width / 2, box.y + box.height / 2);
  const bring = (one) => one.scrollIntoView({{ block: 'center', inline: 'nearest', behavior: 'instant' }});
  const inside = (label, at) => {{  // also what a page puts into the label of a web component, by its slot
    for (let one = at; one; one = one.assignedSlot || one.parentElement) if (one === label) return true;
    return !!at && at === el.getRootNode().host && !!label.querySelector('slot');  // a bare text there is the component's
  }};
  const free = (label, at) => {{  // 2: a click there is the label's. 1: on what is only called a button. 0: not the label's
    if (!inside(label, at)) return 0;
    const holds = (names) => {{ const one = at.closest(names); return one && one !== el && inside(label, one); }};
    return holds('a[href], button, input, select, textarea, summary, [contenteditable]') ? 0 : holds('[role=button], [role=link]') ? 1 : 2;
  }};
  const style = getComputedStyle(el), inSight = seen(el) && style.clip === 'auto' && style.clipPath === 'none';
  let over = middle(el.getBoundingClientRect());
  if (inSight && over !== el) {{
    bring(el);
    over = middle(el.getBoundingClientRect());
  }}
  if (over === el && sized(el)) return {{}};
  const place = (label) => {{
    const box = label.getBoundingClientRect(), {{ borderLeftWidth, borderTopWidth }} = getComputedStyle(label);
    let second = null;
    for (const line of label.getClientRects()) {{
      if (!inside(label, middle(line))) continue;
      for (const down of [0.5, 0.25, 0.75, 0.1, 0.9]) {{
        for (const along of [0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9, 0.05, 0.95]) {{
          const x = line.x + line.width * along, y = line.y + line.height * down, whose = free(label, hit(x, y));
          const at = {{ x: x - box.x - (parseInt(borderLeftWidth) || 0), y: y - box.y - (parseInt(borderTopWidth) || 0) }};
          if (whose === 2) return at;
          if (whose === 1) second = second || at;
        }}
      }}
    }}
    return second;
  }};
  let drawn = !inSight || !over;
  for (let index = 0; index < el.labels.length; index++) drawn = drawn || free(el.labels[index], over) === 2;
  for (let index = 0; drawn && index < el.labels.length; index++) {{
    const label = el.labels[index];
    if (!seen(label)) continue;
    let at = place(label);
    if (!at) {{
      bring(label);
      at = place(label);
    }}
    if (at) return {{ index, ...at }};
  }}
  return {{ wait: true }};
}}"""

_BY_THEIR_LABELS_JS = f"""(found) => {{
  {_SEEN}
  return found.map((el, index) => isBox(el) && [...(el.labels || [])].some(seen) ? index : -1).filter((index) => index >= 0);
}}"""


# What the page has for the answer to one question about an element, in ms, at first and at most.
READ_MS, LONGEST_READ_MS = 500, 4000


class Patience:
    """How long the page is waited for with one question about an element.

    Short at first: one that is replaced under the look is looked for again at once. A page that needs longer for every
    answer was never read, and a right app failed (#549, #556): after a question without an answer the next one waits
    twice as long, up to ``LONGEST_READ_MS``, also when the time is over by then: one look at such a page can take all of it,
    and three more are the most there can be.
    """

    def __init__(self) -> None:
        self.ms: float = READ_MS

    def grow(self) -> bool:
        """After a question that got no answer; False when no longer wait is left."""
        before, self.ms = self.ms, min(2 * self.ms, LONGEST_READ_MS)
        return self.ms > before

    def grows_after(self, problem: str) -> bool:
        """Whether a look that ended with ``problem`` got no answer in time, and the next one waits longer."""
        return problem.endswith("ms exceeded.") and self.grow()


async def answered(asked: Awaitable[T], seconds: float) -> asyncio.Future[T]:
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
        # A busy page may take longer for one answer than another question has time, so each has all that is left.
        asking = await answered(box.evaluate(_SPOT_JS, action), until - time.monotonic())
        if not asking.done() or asking.exception():
            return None  # another page is on its way, or the box is gone; the driver says how
        spot: dict[str, Any] = asking.result()
        if not spot:
            return None
        if "index" in spot:
            named = await answered(box.evaluate_handle("(el, index) => el.labels[index]", spot["index"]), until - time.monotonic())
            label = named.result().as_element() if named.done() and not named.exception() else None
            if label is not None:
                return label, {"x": spot["x"], "y": spot["y"]}
        if time.monotonic() >= until:
            return None
        await asyncio.sleep(0.1)


async def by_their_labels(found: PWLocator) -> list[int]:
    """Which of the elements ``found`` are boxes that a person sees by their label; the box itself may have no size at all.

    With no limit of its own, as the driver's ``count``: an answer that is late is not "none", and the step would take
    another box, whose name only holds this one's.
    """
    return await found.evaluate_all(_BY_THEIR_LABELS_JS)


async def wait_until_drawn(box: PWLocator, timeout: float) -> None:
    """Wait until a person sees ``box``, or its label. ``timeout`` in ms, and what a time that ran out raises: as the driver has it."""
    ends = time.monotonic() + timeout / 1000
    while True:
        asking = await answered(by_their_labels(box), ends - time.monotonic())
        if asking.done() and not asking.exception() and asking.result():
            return
        left = (ends - time.monotonic()) * 1000
        try:
            return await box.wait_for(state="visible", timeout=max(1.0, min(left, 200.0)))
        except OutOfTime:
            if left <= 200:
                raise
