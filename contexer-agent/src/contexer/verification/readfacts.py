"""Reads the rows and the form fields of a page (``contexer/pagefacts.py``), for a draft and for a check that failed.

The rows are those of ``rows.js`` (decision 0007). They are read here to say something about a draft and to doubt a check,
never to let one pass. So what is not sure is left out: a page that is too large or too slow has no rows, and so has a row
with a secret in two of its texts. Each half is masked as nothing, and the two stand next to each other.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from contexer.pagefacts import PageFields, PageRow
from contexer.verification import rows as row_rule
from contexer.verification.checks import Check, mask_here

if TYPE_CHECKING:
    from playwright.async_api import JSHandle, Page

    from contexer.contract.untouched import OtherValue

logger = logging.getLogger(__name__)

# How many rows and groups of fields are kept of a page, and how many fields one group has when it is worth a line.
_MAX_ROWS = 200
_MAX_GROUPS = 40
_MAX_FIELDS = 400
_FEWEST_FIELDS = 2
# Reading the rows takes 4 s on a page of 5,000 elements and grows faster than the page does.
_MAX_ELEMENTS = 10_000
_MAX_SECONDS = 15.0
# The script itself stops after this long: one that nobody waits for any more still holds the page.
_ROW_SECONDS = 8.0
# How much of a row's text, from one of its elements on, is looked through for a secret that goes on in the next.
_JOINED_CHARS = 400

# The fields a person sees, in groups: those of one form (or dialog) under one heading. A group with a password field is
# a sign-in or a change of password and is left out, and so is a search box. One walk through the page, headings and fields
# as they come, and no more than `most` fields. A box to tick is no value a form could lose: it is left out, and so is a field
# nobody can type into (a total the page works out).
_FIELDS_JS = """([most, besides]) => {
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image])'
    + ':not([type=radio]):not([type=checkbox]), textarea, select, [role=textbox], [role=combobox], [role=spinbutton]';
  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  const isShown = (el) => { const box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const byId = (ids) => clean((ids || '').split(/\\s+/).map((id) => (id && document.getElementById(id) || {}).textContent || '').join(' '));
  const labelOf = (el) => clean(Array.from(el.labels || []).map((label) => {
    const copy = label.cloneNode(true);
    copy.querySelectorAll('input, select, textarea').forEach((field) => field.remove());
    return copy.textContent;
  }).join(' '));
  // The name a person reads first, and then what else a check can find it by.
  const namesOf = (el) => Array.from(new Set([byId(el.getAttribute('aria-labelledby')), clean(el.getAttribute('aria-label')), labelOf(el),
    clean(el.getAttribute('placeholder')), clean(el.getAttribute('title'))].filter(Boolean)));
  const KINDS = { date: 'date', 'datetime-local': 'date', month: 'month', week: 'week', time: 'time', color: 'color', file: 'file', email: 'email', tel: 'phone' };
  const HEAD = 'h1, h2, h3, h4, h5, h6, legend, [role=heading]';
  const groups = new Map();
  let head = null, read = 0;
  for (const el of document.querySelectorAll(`${HEAD}, ${FIELD}`)) {
    if (el.matches(HEAD)) { if (isShown(el) && clean(el.textContent)) head = el; continue; }
    if (!isShown(el) || el.disabled || el.readOnly || el.getAttribute('aria-readonly') === 'true' || el.type === 'search' || el.closest('[role=search], search') || (besides && besides.contains(el))) continue;
    if (++read > most) break;
    const form = el.closest('form, dialog, [role=dialog], [role=form]');
    if (!groups.has(form)) groups.set(form, new Map());
    const parts = groups.get(form);
    if (!parts.has(head)) parts.set(head, { heading: head ? clean(head.textContent) : '', names: [], secret: false });
    const part = parts.get(head);
    part.secret = part.secret || el.type === 'password' || /password/.test(el.getAttribute('autocomplete') || '');
    part.names.push([namesOf(el), clean(el.getAttribute('data-testid')), KINDS[el.type] || '']);
  }
  return Array.from(groups.values()).flatMap((parts) => Array.from(parts.values())).filter((part) => !part.secret)
    .map(({ heading, names }) => [heading, names]);
}"""


async def read_facts(page: Page) -> tuple[list[PageRow], list[PageFields]]:
    """The rows of ``page`` and the fields that stand together. A page that cannot be asked has none: nothing is said then."""
    found: list[PageRow] = []
    try:
        elements = await asyncio.wait_for(page.evaluate("() => document.getElementsByTagName('*').length"), _MAX_SECONDS)
        for section in await asyncio.wait_for(row_rule.inventory(page, _ROW_SECONDS), _MAX_SECONDS) if elements <= _MAX_ELEMENTS else ():
            rows = [PageRow(heading=_whole(section.heading), name=_whole(r.name), texts=_all(r.texts), controls=_all(r.controls)) for r in section.rows]
            found += [row for row in rows if row.name and not _hides_a_secret(row.texts, mask_here())]
    except Exception as exc:  # noqa: BLE001 - a page that hangs or goes on to another
        logger.debug("The rows of the page could not be read: %s", type(exc).__name__)
    return found[:_MAX_ROWS], await read_fields(page)


async def read_fields(page: Page, besides: JSHandle | None = None) -> list[PageFields]:
    """The fields of ``page`` that stand together. Those in ``besides``, a part of the page, are left out."""
    groups: list[PageFields] = []
    try:
        for heading, names in await asyncio.wait_for(page.evaluate(_FIELDS_JS, [_MAX_FIELDS, besides]), _MAX_SECONDS):
            said, also = list[str](), dict[str, list[str]]()
            for called, test_id, kind in names:
                name, *others = _all(called) or [_without_a_name(kind)]
                said.append(name)
                if more := [*others, *_all([test_id] if test_id else [])]:
                    also.setdefault(name, []).extend(more)
            if len(said) >= _FEWEST_FIELDS:
                groups.append(PageFields(heading=_whole(heading), names=said, also=also))
    except Exception as exc:  # noqa: BLE001
        logger.debug("The fields of the page could not be read: %s", type(exc).__name__)
    return groups[:_MAX_GROUPS]


def _whole(text: str) -> str:
    """``text`` without half a character: a page that cuts a text through an emoji leaves one, and no file takes it."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _all(texts: Sequence[str]) -> list[str]:
    return [_whole(text) for text in texts]


def _hides_a_secret(texts: Sequence[str], mask: Callable[[str], str]) -> bool:
    """Whether ``texts``, which stand next to each other, make a secret together that none of them is alone."""
    alone = [mask(text) for text in texts]
    for start in range(len(texts) - 1):
        end, size = start, 0
        while end < len(texts) and size <= _JOINED_CHARS:
            size += len(texts[end])
            end += 1
        if mask("".join(texts[start:end])) != "".join(alone[start:end]):
            return True
    return False


def _without_a_name(kind: str) -> str:
    return f"(a {kind} field without a name)" if kind else "(a field without a name)"


async def page_says(page: Page, check: Check) -> dict[str, OtherValue]:
    """For a check that failed: the expectations of a value no step changes, as they are described, each with what the page
    says now in its place. Often empty.

    The page is asked only when the check expects such a text at all. Its rows are masked whole before anything is looked for
    in them: a name is cut where it is said, a number is read as far as it goes, and half a secret is one that no mask finds.
    """
    from contexer.contract.untouched import expected_value, values_in  # contract/ is built on this package's checks

    if not any(expected_value(expectation) for expectation in check.expect):
        return {}
    rows, _fields = await read_facts(page)
    mask = mask_here()
    masked = [row.model_copy(update={"heading": mask(row.heading), "name": mask(row.name), "texts": [mask(text) for text in row.texts]}) for row in rows]
    return values_in(check, masked)
