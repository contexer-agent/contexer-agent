"""Which of two elements comes first on the page: the ``order`` expectation with ``before`` (#579).

A person reads the screen, so the screen decides: top to bottom, then along the line. An app that lifts a pinned item with css
(``order: -1``) is right, and one that puts it first in the document and draws the list upside down is wrong. An ``order`` by
text is read in document order still: the contracts that have one were approved with that.

The boxes compared are those of the two children of the nearest element that holds both, so a badge that pushes the text of a
card aside moves no card. Where the screen gives no one answer (one lies over the other, or the one is higher and the other
further left, as in a list set in columns) the document's order counts, but in a grid or a flex box: css may have placed its
items, and it is read the way it is filled. What stays in sight while the rest is scrolled (``position: sticky``) lies over
others, so there the document's order counts too.

One list dealt out to columns side by side is read by rows: all of the left column is left of all of the right one, and an app
that sorts nothing would pass by that. A column that has a title or is a list is no part of such a board. Two readings of a
board can differ, which card of its column one is and how high it starts, and for cards placed by script the screen and the
document. Code cannot tell then: it does not hold, and is left to a person (``NO_FIRST``).
"""

from __future__ import annotations

from typing import Any

from playwright.async_api import Locator as PWLocator

from contexer.verification.checks import NO_FIRST, Locator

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
  const higher = (r, s) => Math.sign(Math.round(s.top - r.top));  // 1: the first starts higher
  const both = (x, y) => (x === y ? x : 0);  // 0: the two readings differ
  const is = (position) => (el) => getComputedStyle(el).position === position;

  // A column that only deals cards out holds nothing but cards: no title, and no list of its own.
  const CARD = "li,tr,article,[role=listitem],[role=row],[role=article]", TITLE = "h1,h2,h3,h4,h5,h6,[role=heading]";
  const LIST = "ul,ol,table,[role=list]", PART = "section,aside,td,[role=region],[role=group],[aria-label],[aria-labelledby]";
  const deals = (column, card) => card?.parentElement === column && !column.matches([CARD, LIST, PART].join()) && !card.matches([TITLE, LIST].join())
    && [...column.children].every((el) => el.tagName === card.tagName
      && (card.matches(CARD) || (el.childElementCount && !el.querySelector(TITLE) === !card.querySelector(TITLE))));
  const its = ofA[ofA.indexOf(one) - 1], others = ofB[ofB.indexOf(other) - 1];
  const nth = (card) => [...card.parentElement.children].indexOf(card);

  let seen = down || along || written;
  if ([...ofA.slice(0, ofA.indexOf(common)), ...ofB.slice(0, ofB.indexOf(common))].some(is("sticky"))) seen = written;
  else if (!down && along && deals(one, its) && deals(other, others) && one.children.length + other.children.length > 2) {
    seen = both(Math.sign(nth(others) - nth(its)) || along, higher(box(its), box(others)) || along);
  } else if (higher(p, q) * along < 0) {  // the one starts higher, the other is further left
    const flex = style.display.endsWith("flex"), grid = style.display.endsWith("grid");
    // A row on one line, and columns side by side, are read along; lines and a single column are read down.
    const sideways = flex ? style.flexDirection.startsWith("column") === (style.flexWrap !== "nowrap") : style.gridAutoFlow.startsWith("column");
    if ([one, other].every(is("absolute"))) seen = both(higher(p, q), written);
    else seen = flex || grid ? (sideways || !down ? along : down) : written;
  }
  return { how: seen > 0 ? "before" : seen < 0 ? "after" : "untold", written: written > 0 ? "before" : "after" };
}"""

# What the page says when something happened, also when it draws that as a list item, as some do. Not what is `off`.
MESSAGE = "[aria-live]:not([aria-live=off]), [role=status], [role=alert], [role=log]"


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
    if how == "untold":
        return False, f"{one} and {other} stand in columns side by side, and {NO_FIRST}"
    apart = "" if how == seen["written"] else f" on the screen; in the document it comes {seen['written']} it"
    return how == "before", f"{one} stands {how} {other}{apart}"
