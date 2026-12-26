"""The fields of the form that is open at the end of a check, with what is in them (#446, ``contract/otherfields.py``)."""

from __future__ import annotations

from typing import Any

from playwright.async_api import Page

from contexer.contract.otherfields import FormField, Way
from contexer.verification.runner import control_of

# The fields of the form of `save`, the button that saves it, and `proved`, the field a check has proved it saves: those of the
# <form> or dialog that has both. Else the form is the smallest part of the page that has both, and when a press opened it, only
# what came with that press: a field beside the form is never saved with it, and would be called lost. Nothing of a form with a
# password or a card in it. A field that cannot be changed is left out.
_FIELDS = """(save, proved) => {
  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  const seen = (el) => el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.getClientRects().length > 0;
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]):not([type=radio]), textarea, select';
  const fieldsIn = (part) => [...part.querySelectorAll(FIELD)].filter((el) => seen(el));
  let part = save.closest('form, dialog, [role=dialog], [role=form]'), came = () => true;
  if (!part || !part.contains(proved)) {
    const opened = !!window.__contexerJustCame && window.__contexerJustCame(proved);
    if (opened) came = (el) => window.__contexerJustCame(el);
    if (save === proved && !opened) return [];
    for (part = save === proved ? document.body : save; part && !part.contains(proved);) part = part.parentElement;
  }
  const fields = part ? fieldsIn(part).filter(came) : [];
  const byId = (ids) => clean((ids || '').split(/\\s+/).map((id) => (id && document.getElementById(id) || {}).textContent || '').join(' '));
  const labelOf = (el) => clean([...(el.labels || [])].map((label) => {
    const copy = label.cloneNode(true); copy.querySelectorAll('input, select, textarea').forEach((field) => field.remove()); return copy.textContent;
  }).join(' '));
  const secret = (el) => el.type === 'password' || /password|cc-|one-time-code/.test(el.getAttribute('autocomplete') || '')
    || /\\b(card number|cvv|cvc|security code|iban|account number)\\b/i.test([labelOf(el), el.getAttribute('aria-label'), el.placeholder, el.name].join(' '));
  if (fields.some(secret)) return [];
  const LONG = 160;
  const KINDS = { text: 'text', number: 'number', date: 'date', checkbox: 'checkbox', textarea: 'text', 'select-one': 'select' };
  return fields.filter((el) => !el.disabled && !el.readOnly).map((el) => {
    const label = byId(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')) || labelOf(el), hint = clean(el.getAttribute('placeholder'));
    // A long name or value is kept short, and nothing is typed there: it is written down by the run, and a page decides on it.
    const name = label || hint, long = name.length > LONG || el.value.length > LONG;
    const kind = long ? 'other' : KINDS[el.type] || 'other', shown = (option) => clean(option.label || option.textContent);
    const others = kind === 'select' ? [...el.options].filter((option) => !option.disabled && option.value && !option.selected).map(shown) : [];
    const value = kind === 'checkbox' ? String(el.checked) : kind === 'select' ? (el.selectedOptions[0] ? shown(el.selectedOptions[0]) : '') : kind === 'other' ? '' : el.value;
    return { name: name.slice(0, LONG), by: label ? 'label' : hint ? 'placeholder' : '', kind, value, options: others.filter((one) => one.length <= LONG).slice(0, 20),
      least: el.min || '', most: el.max || '', step: el.step === 'any' ? '' : el.step || '', longest: el.maxLength > 0 ? el.maxLength : 0 };
  }).slice(0, 60);
}"""


async def fields_of_the_form(page: Page, way: Way) -> list[FormField]:
    """The fields of the form that ``way`` opens and saves, open on ``page`` now. Empty when none is found."""
    proved = await control_of(page, way.typed)
    button = await control_of(page, way.saves) if way.saves.target is not None else proved
    if button is None or proved is None:
        return []
    read: list[dict[str, Any]] = await button.evaluate(_FIELDS, await proved.element_handle(timeout=2000), timeout=2000)
    return [FormField.model_validate(one) for one in read]
