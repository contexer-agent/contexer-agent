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
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from contexer.verification.rows import ASK_TIMEOUT_MS, Resolved, RowName, RowState, holds, resolve

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator
    from playwright.async_api import Page

    from contexer.verification.checks import Locator

# Each element is a question to the page. A check that means one thing in one item has no more of them on a page.
MOST_ASKED = 60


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
    row = _known(page, item).row
    for i in range(min(await elements.count(), MOST_ASKED)):
        if (await holds(row, elements.nth(i))).says != "yes":
            return False
    return True


async def beyond(page: Page, item: Locator, elements: Sequence[PWLocator], listed: PWLocator | None) -> str:
    """Why ``elements``, all on the page that a check could mean, do not tell what is not in the item; '' when they do.

    An element that is in no row at all counts too: the menu of a row may be drawn at the end of the page. ``listed`` is the item
    when it was found by its role. All of it is known then, and only what the rows put beside it in one row is asked about.
    """
    if len(elements) > MOST_ASKED:
        return f"{len(elements)} like it are on the page, too many to ask which item each is in"
    row = _known(page, item).row
    for one in elements:
        held = await holds(row, one)
        if listed is None and held.says == "untold":
            return "one is on the page, and the page does not tell whether it is in that item"
        if listed is not None and held.near and not await one.evaluate(_IS_IN_JS, await listed.element_handle(timeout=ASK_TIMEOUT_MS), timeout=ASK_TIMEOUT_MS):
            return "one stands beside that item, in what may be one row with it"
    return ""


_IS_IN_JS = "(el, item) => item.contains(el)"
