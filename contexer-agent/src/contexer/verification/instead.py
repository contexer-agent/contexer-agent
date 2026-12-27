"""What a step means by "Edit Car loan" when nothing on the page is called that: the "Edit" in the row "Car loan" (#435).

Pages often label the buttons of a list with their row (``aria-label="Delete Car loan"``), and a draft writes the ones that
are still to be built the same. ``rows.js`` tells the row, and whether the button is the row's own and not that of something
in the row. In doubt there is no answer, and the step fails as it does for any name that is not there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from contexer.verification.rows import RowName, owns

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator
    from playwright.async_api import Page

    from contexer.verification.checks import Locator, Step

# A name is read as control and row at each of its spaces, and each is a question to the page.
MAX_WORDS = 12


def may_be_in_a_row(step: Step) -> bool:
    """Whether ``step`` presses something whose name could be a control's and its row's."""
    target = step.target
    if step.action != "click" or step.exactly or target is None or target.within is not None or target.role not in ("button", "link"):
        return False
    return 1 < len((target.name or "").split()) <= MAX_WORDS


async def control_in_its_row(page: Page, loc: Locator) -> tuple[PWLocator, str] | None:
    """The one control in sight that ``loc`` can mean, and a line that says how it was found; None when there is not one."""
    words = (loc.name or "").split()
    found: list[tuple[PWLocator, str, RowName]] = []
    for end in range(1, len(words)):
        name, row = " ".join(words[:end]), RowName(" ".join(words[end:]))
        controls = page.locator(row.selector()).get_by_role(cast(Any, loc.role), name=name, exact=True)
        if await controls.count():
            found.append((controls, f'nothing is called "{loc.name}": the {loc.role} "{name}" in the row "{row.name}" was used', row))
    if len(found) != 1 or await found[0][0].count() != 1:  # two readings, or two such controls in the row
        return None
    control, how, row = found[0]
    return (control, how) if await owns(row, control) else None
