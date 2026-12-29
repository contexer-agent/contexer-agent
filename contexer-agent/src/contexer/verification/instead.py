"""What a step means by "Edit Car loan" when nothing on the page is called that: the "Edit" in the row "Car loan" (#435).

Pages often label the buttons of a list with their row (``aria-label="Delete Car loan"``), and a draft writes the ones that
are still to be built the same. ``rows.js`` tells the row, and whether the button is the row's own and not that of something
in the row. In doubt there is no answer, and the step fails as it does for any name that is not there.

A step can also say which item it is in: "Pin q3 alpha" in the item "q3 alpha" (#589). Then only that row is meant, and only
that end of the name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from contexer.verification.rows import RowName, owns, resolve

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator
    from playwright.async_api import Page

    from contexer.verification.checks import Locator, Step

# A name is read as control and row at each of its spaces, and each is a question to the page.
MAX_WORDS = 12


def may_be_in_a_row(step: Step) -> bool:
    """Whether ``step`` presses something whose name could be a control's and its row's."""
    target = step.target
    if step.action != "click" or step.exactly or target is None or target.role not in ("button", "link"):
        return False
    return bool(_readings(target))


def _readings(loc: Locator) -> list[tuple[str, RowName]]:
    """How the name of ``loc`` can be read, as a control and its row: at each space, or as the item says that it is ``within``."""
    words = (loc.name or "").split()
    if len(words) > MAX_WORDS:
        return []
    read = [(" ".join(words[:end]), " ".join(words[end:])) for end in range(1, len(words))]
    if loc.within is None:
        return [(name, RowName(row)) for name, row in read]
    item = " ".join((loc.within.name or loc.within.text or "").split())
    return [(name, RowName(row, loc.within.under or "")) for name, row in read if row.casefold() == item.casefold()]


async def control_in_its_row(page: Page, loc: Locator, item: PWLocator | None = None) -> tuple[PWLocator, str] | None:
    """The one control in sight that ``loc`` can mean, and a line that says how it was found; None when there is not one.

    ``item`` is the element that ``loc`` says it is ``within``.
    """
    found: list[tuple[PWLocator, str, RowName]] = []
    for name, row in _readings(loc):
        controls = (item or page.locator(row.selector())).get_by_role(cast(Any, loc.role), name=name, exact=True)
        if await controls.count():
            found.append((controls, f'nothing is called "{loc.name}": the {loc.role} "{name}" in the row "{row.name}" was used', row))
    if len(found) != 1 or await found[0][0].count() != 1:  # two readings, or two such controls in the row
        return None
    control, how, row = found[0]
    if await owns(row, control) or (item is not None and await _stands_in(item, control) and (await resolve(page, row)).state != "one"):
        return control, how
    return None


async def _stands_in(item: PWLocator, control: PWLocator) -> bool:
    """Whether ``control`` is right in ``item``, with nothing around it that it could belong to: "Car loan: 4% [Edit]", where no
    line is the name of the row."""
    return bool(await control.evaluate("(control, item) => control.parentElement === item", await item.element_handle()))
