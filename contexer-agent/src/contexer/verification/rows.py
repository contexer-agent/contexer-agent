"""The row a check means: "the row named X, under the heading Y" (#350, #351).

A person names a row of a page that way, and most pages have nothing else to name it by: plain ``<div>`` rows, no
role, the same medicine in two lists. ``rows.js`` holds the rule and reads the page; this is how Python asks it.

The rule has three answers, and callers have to keep them apart: *yes*, *no* and *the page does not tell*
(``untold``). The third is no "no". A check may not pass on it, and no repair may start from it: a person decides.
It is common: "no" is told only of what stands in another row, and "missing" only of a list that is there and whole.

``rows.js`` is a selector engine of Playwright, registered once for each browser that starts
(``browser/launch.py``). It runs in Playwright's own world of the page, which has its own ``Array.prototype`` and
``document.querySelector``: what the page did to its copies does not reach it, and the page does not see it. An
answer in words comes back the same way, as the text of an element that is in no page, so it does not pass through
the page's own world either. What the page can still do is say something false in plain sight, as to a person.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from playwright.async_api import Locator, Page

# Its name says whose it is: a check's `css` target reaches Playwright as it is written, and must not meet it by chance.
ENGINE = "contexer_row"
# One look takes milliseconds. A page that hangs, or that goes to another while it is asked, must not hold a run.
ASK_TIMEOUT_MS = 5_000

RowState = Literal["one", "missing", "several", "untold"]
Says = Literal["yes", "no", "untold"]


@dataclass(frozen=True)
class RowName:
    """How a check says which row it means. ``under`` is the heading over the list, '' when the page has one such row.

    ``seen`` is what the page told when the row was last found, see :meth:`after`: the names of its list, and how the
    controls beside it were set, with what stood in their fields. A password is not read.
    """

    name: str
    under: str = ""
    seen: str = ""

    def after(self, found: Resolved) -> RowName:
        """The same row for the next question, which then can tell more: the rows beside it say what became of it.

        That it is gone is told when all of them are there, nothing else is, and the controls beside the list are set as
        they were. A form is the row when it stands where the row stood and shows what the row said. And rows that stood
        beside it are the other rows still when one of them is in another state. It is the caller who keeps this, so it
        holds after a reload too.
        """
        return replace(self, seen=found.seen or self.seen)

    def selector(self) -> str:
        """For ``page.locator``: the block that surely belongs to the row, or nothing when the row is not told.

        The row may be larger than this block. So a step may act in it, and what is not in it is asked of :func:`holds`.
        """
        return _question("row", self)


@dataclass(frozen=True)
class Resolved:
    """What the page says about a :class:`RowName`. ``why`` is a line for a person, and holds text from the page.

    ``missing`` is told of the page as it is now: its list is there, all of it, and no line says the name.
    ``seen`` is for :meth:`RowName.after`, and '' when no row was found.
    """

    state: RowState
    why: str = ""
    seen: str = ""


@dataclass(frozen=True)
class Held:
    """Whether an element is in the row; ``why`` is set when that is ``untold`` because the row itself is not found."""

    says: Says
    why: str = ""


@dataclass(frozen=True)
class HeldOfAll:
    """Of many elements, how many are in the row, are not, and may be either.

    ``beside``: how many are in the largest block that may be the row, and in no item of a list, or in a slot of the list that
    is no row of its own. That alone tells nothing.
    """

    yes: int = 0
    no: int = 0
    untold: int = 0
    beside: int = 0


@dataclass(frozen=True)
class SeenRow:
    """A row of the outline. ``name`` is '' when :func:`resolve` would not find it again by any of its texts."""

    name: str
    texts: list[str]
    controls: list[str]


@dataclass(frozen=True)
class Section:
    """A heading in sight ('' above the first one), its rows, what is there and in no row, and the rows left out."""

    heading: str
    rows: list[SeenRow] = field(default_factory=list)
    loose: list[str] = field(default_factory=list)
    more: int = 0


@cache
def script() -> str:
    """The engine's source, as it is in the wheel."""
    return (files("contexer.verification") / "rows.js").read_text(encoding="utf-8")


async def register(playwright: Any) -> None:
    """Make the engine known to a Playwright that was just started, before it opens a page.

    It is asked in a world of its own, and the driver loads it into the page's own one too, where `Node` can be the app's
    class. The script asks `Node.prototype` for what it needs, so it is run at the first question and not before (#462).
    """
    on_demand = f"""(() => {{
      let engine;
      const made = () => (engine = engine || {script().strip().rstrip(";")});
      return {{ queryAll: (root, body) => made().queryAll(root, body), query: (root, body) => made().query(root, body) }};
    }})()"""
    await playwright.selectors.register(ENGINE, script=on_demand, content_script=True)


async def resolve(page: Page, row: RowName) -> Resolved:
    """Whether the page, as it is now, has exactly this row."""
    return Resolved(**await _answer(page.locator(_question("resolve", row))))


async def holds(row: RowName, element: Locator) -> Held:
    """Whether ``element``, which has to be one, belongs to the row."""
    return Held(**await _answer(element.locator(_question("holds", row))))


async def holds_each(page: Page, row: RowName, elements: Locator) -> HeldOfAll:
    """:func:`holds` of each of ``elements``, any number of them, in one question: the page is read once."""
    return HeldOfAll(**await _answer(elements.or_(page.locator("html")).locator(_question("each", row))))


async def heading_of(page: Page, row: RowName) -> str:
    """The heading under which the page has the row that it has without one; '' when none tells it."""
    return str(await _answer(page.locator(_question("heading", row))))


async def owns(row: RowName, control: Locator) -> bool:
    """Whether ``control``, which has to be one, surely is the row's own, and not that of something in the row."""
    return bool(await _answer(control.locator(_question("owns", row))))


async def inventory(page: Page, seconds: float = 30.0) -> list[Section]:
    """The page as headings and rows: what a model that drafts checks can name, and what `resolve` then finds.

    Nothing when that takes the page longer than ``seconds``: half of a list would read like all of it.
    """
    parts = await _answer(page.locator(f"{ENGINE}={json.dumps({'ask': 'inventory', 'ms': int(seconds * 1000)})}"))
    return [Section(**{**part, "rows": [SeenRow(**row) for row in part["rows"]]}) for part in parts or []]


def _question(ask: str, row: RowName) -> str:
    return f"{ENGINE}={json.dumps({'ask': ask, 'row': row.name, 'under': row.under, 'seen': row.seen})}"


async def _answer(asked: Locator) -> Any:
    # `text_content` reads in Playwright's world; `evaluate` would hand the answer to the page's own.
    return json.loads(await asked.text_content(timeout=ASK_TIMEOUT_MS) or "null")
