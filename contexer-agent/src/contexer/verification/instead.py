"""What a step means by "Edit Car loan" when nothing on the page is called that: the "Edit" in the row "Car loan" (#435).

Pages often label the buttons of a list with their row (``aria-label="Delete Car loan"``), and a draft writes the ones that
are still to be built the same. ``rows.js`` tells the row, and whether the button is the row's own and not that of something
in the row. In doubt there is no answer, and the step fails as it does for any name that is not there.

A step can also say which item it is in: "Pin q3 alpha" in the item "q3 alpha" (#589). Then only that row is meant, and only
that end of the name. A check finds an item by a part of its text, so what is found is asked for its name: a check that deletes
"Milk" must not pass by deleting "Oat Milk".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from playwright.async_api import TimeoutError as OutOfTime

from contexer.verification.rows import ASK_TIMEOUT_MS, RowName, owns, resolve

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
    if await owns(row, control):
        return control, how
    if item is None or loc.within is None or loc.within.role not in _ITEMS or (await resolve(page, row)).state == "one":
        return None
    return (control, how) if await _stands_in(item, control, row.name) else None


# What a list is made of. The "Cancel" of a dialog "Order" shuts the dialog.
_ITEMS = ("listitem", "row", "article", "option", "treeitem")

# Beside its buttons and links, alone or in a box of their own, the item says one text, and that is the name or begins with it and
# a colon: "Milk (oat)" and "Milk, oat" are other items. Or the item is labelled with the name. A field makes a form of it.
_SAYS_ONE_TEXT_JS = r"""(item, name) => {
  const bare = (text) => (text || "").replace(/\s+/g, " ").trim().toLowerCase();
  if (item.querySelector("textarea, input:not([type=checkbox]):not([type=radio]):not([type=hidden])")) return false;
  if (bare(item.getAttribute("aria-label")) === bare(name)) return true;
  const said = (node) => {
    if (node.nodeType !== 1) return node.nodeType === 3 ? bare(node.textContent) : "";
    if (node.matches("a, button, select, script, style, [role=button], [role=link]")) return "";
    return bare([...node.childNodes].map(said).join(" "));
  };
  const texts = [...item.childNodes].map(said).filter(Boolean);
  return texts.length === 1 && texts[0].startsWith(bare(name)) && /^ ?(?::|$)/.test(texts[0].slice(bare(name).length));
}"""


async def _stands_in(item: PWLocator, control: PWLocator, name: str) -> bool:
    """Whether ``control`` is right in ``item``, or in a box right in it, and nothing there but the item can be what it is for:
    "Car loan: 4% [Edit]", where no line is the name of the row (``rows.py: owns``)."""
    right_in = item.locator("xpath=./* | ./*/*").and_(control)  # one question: the page may draw the item anew between two
    if await right_in.count() != 1:
        return False
    try:
        return bool(await item.evaluate(_SAYS_ONE_TEXT_JS, name, timeout=ASK_TIMEOUT_MS))
    except OutOfTime:  # it is gone meanwhile
        return False
