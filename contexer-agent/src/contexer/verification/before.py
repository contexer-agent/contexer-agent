"""Which of two elements comes first on the page: the ``order`` expectation with ``before`` (#579).

A person reads the screen, so the screen decides: top to bottom, then along the line. An app that lifts a pinned item with css
(``order: -1``) is right, and one that puts it first in the document and draws the list upside down is wrong. An ``order`` by
text is read in document order still: the contracts that have one were approved with that.

The boxes compared are those of the two children of the nearest element that holds both, so a badge that pushes the text of a
card aside moves no card. Where the screen gives no one answer (one lies over the other, or the one is higher and the other
further left, as in a list set in columns) the document's order counts, but in a grid or a flex box: css may have placed its
items, and it is read the way it is filled.
"""

from __future__ import annotations

from typing import Any

from playwright.async_api import Locator as PWLocator

from contexer.verification.checks import Locator

# No `Node` here: in the page's own world that may be the app's (#462).
_STANDS_JS = """(a, b) => {
  if (a === b) return { how: "same" };
  const above = (el) => el.assignedSlot ?? el.parentElement ?? el.getRootNode().host ?? null;
  const path = (el) => { const all = []; for (let at = el; at; at = above(at)) all.push(at); return all; };
  const ofA = path(a), ofB = path(b);
  if (ofB.includes(a)) return { how: "holds" };
  if (ofA.includes(b)) return { how: "held" };
  const common = ofA.find((el) => ofB.includes(el));
  if (!common) throw new Error("the page was drawn anew");
  const one = ofA[ofA.indexOf(common) - 1], other = ofB[ofB.indexOf(common) - 1];
  const box = (el) => {
    const own = el.getBoundingClientRect();
    if (own.width || own.height) return own;
    const range = document.createRange();  // display: contents has no box of its own
    range.selectNodeContents(el);
    return range.getBoundingClientRect();
  };
  // 1: the first is before the second. 0: they share half of the smaller one, or more.
  const side = (a0, a1, b0, b1) =>
    Math.min(a1, b1) - Math.max(a0, b0) < Math.min(a1 - a0, b1 - b0) / 2 ? Math.sign(b0 + b1 - a0 - a1) : 0;
  const p = box(one), q = box(other), style = getComputedStyle(common);
  const down = side(p.top, p.bottom, q.top, q.bottom);
  const along = side(p.left, p.right, q.left, q.right) * (style.direction === "rtl" ? -1 : 1);
  const written = one.compareDocumentPosition(other) & 4 ? 1 : -1;
  let seen = down || along || written;
  if (down * along < 0) {
    const flex = style.display.endsWith("flex"), grid = style.display.endsWith("grid");
    // A row on one line, and columns side by side, are read along; lines and a single column are read down.
    const sideways = flex ? style.flexDirection.startsWith("column") === (style.flexWrap !== "nowrap") : style.gridAutoFlow.startsWith("column");
    seen = flex || grid ? (sideways ? along : down) : written;
  }
  return { how: seen > 0 ? "before" : "after", written: written > 0 ? "before" : "after" };
}"""


async def stands_before(first: Locator, its: PWLocator, second: Locator, others: PWLocator, timeout: float) -> tuple[bool, str]:
    """Whether the element ``its``, which the check calls ``first``, comes before the element ``others``, and what was seen.

    One inside the other, or one element that both name, is no order: it does not hold and says so. Raises when the page
    changed under the look; the caller looks again.
    """
    seen: dict[str, Any] = await its.evaluate(_STANDS_JS, await others.element_handle(timeout=timeout), timeout=timeout)
    how, one, other = seen["how"], first.describe(), second.describe()
    if how == "same":
        return False, f"{one} and {other} are the same element"
    if how in ("holds", "held"):
        inner, outer = (other, one) if how == "holds" else (one, other)
        return False, f"{inner} is inside {outer}: neither stands before the other"
    apart = "" if how == seen["written"] else f" on the screen; in the document it comes {seen['written']} it"
    return how == "before", f"{one} stands {how} {other}{apart}"
