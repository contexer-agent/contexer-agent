"""The item of a list whatever its role: ``{"role": "item", "name": "Car loan", "under": "Saved loans"}`` (#437).

Seen live: a page has its loans as plain blocks, all 11 drafted checks looked inside ``listitem "Car loan"``, and none could run on
a right app. Here the check says the item, and a list item, a table row, an article or a block that ``rows.js`` tells is one
(decision 0007). ``runner.py: _item`` puts the two together; this asks the rows, and keeps what a page told of them.

A row that is told is larger than the block that surely is its own, and that block is all a step may act in. So what is not in
it is not gone from the row. ``beyond`` asks of each such element on the page whether it is another row's. When that is not
told of one, nothing may pass because something is not there.

What the page told before a step is kept, by page and item, and outlives a reload: with it the rows beside this one still are the
other rows when this one is in another state, and a row that was deleted is told to be gone.
"""

from __future__ import annotations

import json
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from contexer.verification.rows import ASK_TIMEOUT_MS, HeldOfAll, Resolved, RowName, RowState, holds_each, resolve

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator
    from playwright.async_api import Page

    from contexer.verification.checks import Locator


@dataclass
class _Known:
    row: RowName  # with what the page said when it was last found
    sure: RowName | None = None  # and when all that stood beside it surely were other rows
    state: RowState = "untold"


_KNOWN: weakref.WeakKeyDictionary[Any, dict[str, _Known]] = weakref.WeakKeyDictionary()


def _known(page: Page, item: Locator) -> _Known:
    return _KNOWN.setdefault(page, {}).setdefault(item.describe(), _Known(RowName(item.name or "", item.under or "")))


def _is_sure(row: RowName) -> bool:
    return bool(row.seen) and json.loads(row.seen).get("isSure") is True


async def told(page: Page, item: Locator) -> Resolved:
    """What the page says of the row ``item`` names, asked with what it said before."""
    known = _known(page, item)
    found = await resolve(page, known.row)
    row = known.row.after(found)
    if found.state == "one" and not _is_sure(row) and known.sure is not None:
        # A form that stood beside the row for a while is gone: the list is as it was before that.
        again = await resolve(page, known.sure)
        if again.state == "one" and _is_sure(known.sure.after(again)):
            found, row = again, known.sure.after(again)
    known.row, known.state = row, found.state
    if _is_sure(row):
        known.sure = row
    return found


def beside(page: Page, item: Locator) -> list[str]:
    """What the other rows of its list were called when the page last had the row, in small letters."""
    row = _known(page, item).row
    seen = json.loads(row.seen) if row.seen else {"names": [], "at": -1}
    return [name for i, name in enumerate(seen["names"]) if name and i != seen["at"]]


def was_several(page: Page, item: Locator) -> bool:
    """Whether the page had several rows of that name when it was last asked."""
    return _known(page, item).state == "several"


def block(page: Page, item: Locator) -> PWLocator:
    """What surely is the row's, or nothing when it is not told."""
    return page.locator(_known(page, item).row.selector())


# Which of the two is around the other. The same one is the list item.
_AROUND_JS = "(listed, row) => listed.contains(row) ? 'listed' : row && row.contains(listed) ? 'row' : 'apart'"


async def around(page: Page, item: Locator, listed: PWLocator) -> Literal["listed", "row", "apart"]:
    """Whether the element ``listed``, found by its role, is the row, a part of the row, or stands somewhere else."""
    row = await block(page, item).element_handle(timeout=ASK_TIMEOUT_MS)
    return await listed.evaluate(_AROUND_JS, row, timeout=ASK_TIMEOUT_MS)


async def all_its_own(page: Page, item: Locator, elements: PWLocator) -> bool:
    """Whether each of ``elements``, all in its block, is the row's own and not that of an item in it."""
    held = await holds_each(page, _known(page, item).row, elements)
    return not held.no and not held.untold


async def beyond(page: Page, item: Locator, elements: PWLocator) -> HeldOfAll:
    """Whose ``elements`` are, all on the page that a check could mean: with one that is not told, what is not in the item is not either.

    An element that is in no row at all counts too: the menu of a row may be drawn at the end of the page.
    """
    return await holds_each(page, _known(page, item).row, elements)
