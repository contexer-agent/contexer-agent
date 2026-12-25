"""Reads the rows and the form fields of a page (``contexer/pagefacts.py``), for a draft and for a check that failed.

The rows are those of ``rows.js`` (decision 0006). They are read here to say something about a draft and to doubt a check,
never to let one pass.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from contexer.pagefacts import PageFields, PageRow
from contexer.verification import rows as row_rule
from contexer.verification.checks import Check

if TYPE_CHECKING:
    from playwright.async_api import Page

    from contexer.contract.untouched import OtherValue

logger = logging.getLogger(__name__)

# How many rows and groups of fields are kept of a page, and how many fields one group has when it is worth a line.
_MAX_ROWS = 200
_MAX_GROUPS = 40
_FEWEST_FIELDS = 2

# The fields a person sees, in groups: those of one form (or dialog) under one heading. A group with a password field is
# a sign-in or a change of password and is left out, and so is a search box.
_FIELDS_JS = """() => {
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]), textarea, select, '
    + '[role=textbox], [role=combobox], [role=spinbutton], [role=switch], [role=checkbox]';
  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  const isShown = (el) => { const box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const byId = (ids) => clean((ids || '').split(/\\s+/).map((id) => (id && document.getElementById(id) || {}).textContent || '').join(' '));
  const labelOf = (el) => clean(Array.from(el.labels || []).map((label) => {
    const copy = label.cloneNode(true);
    copy.querySelectorAll('input, select, textarea').forEach((field) => field.remove());
    return copy.textContent;
  }).join(' '));
  const nameOf = (el) => byId(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')) || labelOf(el)
    || clean(el.getAttribute('placeholder')) || clean(el.getAttribute('title'));
  const KINDS = { date: 'date', 'datetime-local': 'date', month: 'month', week: 'week', time: 'time', color: 'color', file: 'file', email: 'email', tel: 'phone' };
  const heads = Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, h6, legend, [role=heading]')).filter((h) => isShown(h) && clean(h.textContent));
  const groups = new Map();
  for (const el of document.querySelectorAll(FIELD)) {
    if (!isShown(el) || el.disabled || el.type === 'search' || el.closest('[role=search], search')) continue;
    const form = el.closest('form, dialog, [role=dialog], [role=form]');
    let head = null;
    for (const h of heads) if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) head = h;
    const key = heads.indexOf(head);
    if (!groups.has(form)) groups.set(form, new Map());
    const parts = groups.get(form);
    if (!parts.has(key)) parts.set(key, { heading: head ? clean(head.textContent) : '', names: [], secret: false });
    const part = parts.get(key);
    part.secret = part.secret || el.type === 'password' || /password/.test(el.getAttribute('autocomplete') || '');
    part.names.push([nameOf(el), KINDS[el.type] || '']);
  }
  return Array.from(groups.values()).flatMap((parts) => Array.from(parts.values())).filter((part) => !part.secret)
    .map(({ heading, names }) => [heading, names]);
}"""


async def read_facts(page: Page) -> tuple[list[PageRow], list[PageFields]]:
    """The rows of ``page`` and the fields that stand together. A page that cannot be asked has none: nothing is said then."""
    found: list[PageRow] = []
    groups: list[PageFields] = []
    try:
        for section in await row_rule.inventory(page):
            found += [PageRow(heading=section.heading, name=row.name, texts=row.texts, controls=row.controls) for row in section.rows if row.name]
    except Exception as exc:  # noqa: BLE001 - a page that hangs or goes on to another
        logger.debug("The rows of the page could not be read: %s", type(exc).__name__)
    try:
        for heading, names in await page.evaluate(_FIELDS_JS):
            said = [name or _without_a_name(kind) for name, kind in names]
            if len(said) >= _FEWEST_FIELDS:
                groups.append(PageFields(heading=heading, names=said))
    except Exception as exc:  # noqa: BLE001
        logger.debug("The fields of the page could not be read: %s", type(exc).__name__)
    return found[:_MAX_ROWS], groups[:_MAX_GROUPS]


def _without_a_name(kind: str) -> str:
    return f"(a {kind} field without a name)" if kind else "(a field without a name)"


async def page_says(page: Page, check: Check) -> dict[str, OtherValue]:
    """For a check that failed: the expectations of a value no step changes, as they are described, each with what the page
    says now in its place. Often empty.

    The page is asked only when the check expects such a text at all.
    """
    from contexer.contract.untouched import expected_value, values_in  # contract/ is built on this package's checks

    if not any(expected_value(expectation) for expectation in check.expect):
        return {}
    rows, _fields = await read_facts(page)
    return values_in(check, rows)
