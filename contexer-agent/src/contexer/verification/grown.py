"""The row under a heading that says more than it did, while another list still has the name alone (#489).

"Atorvastatin 20 mg" is in today's doses and in the current medicines. Once "20 left" is saved, the row under "Current
medicines" says "Atorvastatin 20 mg 20 left", and the other list has the only item that says just the name. For an item
nobody saw under that heading a longer name there is another item: "Buy milk" that did not move is not "Buy milk twice".

A row is known when it was found under its heading and no other item there had the name in it. Only what it said is
kept, never the node or its place. It is found again when one item there has the name in it and still says all of that,
in the same order; words with a digit are left out, for a count or a date in the row may have changed. A row that says
nothing but its name and has no button or field is not known: a message about it ("Milk removed") would read the same.
"""

from __future__ import annotations

import logging
import re
import weakref
from typing import TYPE_CHECKING, Any, NamedTuple

from contexer.verification.drawn import LONGEST_READ_MS, READ_MS, OutOfTime, Patience

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator

    from contexer.verification.checks import Locator

logger = logging.getLogger(__name__)

# What a row says outside its buttons and fields, whose own words change with what they do, and whether it has one.
_SAYS = """(el) => {
  const controls = "button, select, textarea, input, [role=button], [role=switch], [role=checkbox]", said = [];
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    if (!walk.currentNode.parentElement.closest(controls + ", script, style, template")) said.push(walk.currentNode.data);
  }
  const words = said.join(" ").toLowerCase().match(/[\\p{L}\\p{N}\\p{M}]+/gu) || [];
  return [words.filter((word) => !/\\p{N}/u.test(word)), !!el.querySelector(controls)];
}"""


class _Row(NamedTuple):
    words: list[str]
    control: bool  # whether it has a button or a field


# What the rows that a check named said when they were found, by page and by how the check names them.
_KNOWN: weakref.WeakKeyDictionary[Any, dict[str, _Row]] = weakref.WeakKeyDictionary()


async def _read(row: PWLocator, patience: Patience | None) -> _Row | None:
    """What ``row`` says; None when that is not to be read. Raises when it got no answer in time and ``patience`` has a longer wait left."""
    try:
        words, control = await row.evaluate(_SAYS, timeout=patience.ms if patience else READ_MS)
    except OutOfTime as exc:
        if patience is not None and patience.ms < LONGEST_READ_MS:
            raise
        logger.debug("What a row says not answered: %s", exc)
        return None
    except Exception as exc:  # noqa: BLE001 - it is being drawn anew: what was found is no less found, and the next look reads it
        logger.debug("What a row says not read: %s", exc)
        return None
    return _Row(words, control)


async def know(page: Any, item: Locator, row: PWLocator, *, alone: bool, patience: Patience | None = None) -> None:
    """Keep what ``row`` says, which was found for ``item``. ``alone``: no other item under the heading has the name in it."""
    known = _KNOWN.setdefault(page, {})
    said = await _read(row, patience) if alone else None
    name = [word for word in re.findall(r"\w+", item.name or "") if not re.search(r"\d", word)]
    if said is not None and (said.control or len(said.words) > len(name)):
        known[item.describe()] = said
    else:
        known.pop(item.describe(), None)


async def is_known(page: Any, item: Locator, row: PWLocator, patience: Patience | None = None) -> bool:
    """Whether ``row``, the one item under the heading with the name in it, says all that the row found for ``item`` said."""
    was = _KNOWN.get(page, {}).get(item.describe())
    if was is None:
        return False
    now = await _read(row, patience)
    if now is None:
        return False
    left = iter(now.words)
    return (now.control or not was.control) and all(word in left for word in was.words)
