"""The form that is open at the end of a check: its fields with what is in them (#446, ``contract/otherfields.py``), and all else
that is in it, for what it has no field for (#509, ``contract/leftout.py``)."""

from __future__ import annotations

from typing import Any

from playwright.async_api import Page

from contexer.contract.leftout import BuiltForm
from contexer.contract.otherfields import FormField, Way
from contexer.verification.readfacts import read_fields
from contexer.verification.runner import control_of

# The fields of the form of `save`, the button that saves it, and `proved`, the field a check has proved it saves: those of the
# <form> or dialog that has both. Else the form is the smallest part of the page that has both, and when a press opened it, only
# what came with that press: a field beside the form is never saved with it, and would be called lost. Nothing of a form with a
# password or a card in it. A field that cannot be changed is left out.
_THE_FORM = """
  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  const seen = (el) => el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.getClientRects().length > 0;
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]):not([type=radio]), textarea, select';
  const fieldsIn = (part) => [...part.querySelectorAll(FIELD)].filter((el) => seen(el));
  const opened = !!window.__contexerJustCame && window.__contexerJustCame(proved);
  let part = save.closest('form, dialog, [role=dialog], [role=form]'), came = () => true;
  if (!part || !part.contains(proved)) {
    if (opened) came = (el) => window.__contexerJustCame(el);
    if (save === proved && !opened) part = null;
    else for (part = save === proved ? document.body : save; part && !part.contains(proved);) part = part.parentElement;
  }
  const fields = part ? fieldsIn(part).filter(came) : [];
  const byId = (ids) => clean((ids || '').split(/\\s+/).map((id) => (id && document.getElementById(id) || {}).textContent || '').join(' '));
  const labelOf = (el) => clean([...(el.labels || [])].map((label) => {
    const copy = label.cloneNode(true); copy.querySelectorAll('input, select, textarea').forEach((field) => field.remove()); return copy.textContent;
  }).join(' '));
  const secret = (el) => el.type === 'password' || /password|cc-|one-time-code/.test(el.getAttribute('autocomplete') || '')
    || /\\b(card number|cvv|cvc|security code|iban|account number)\\b/i.test([labelOf(el), el.getAttribute('aria-label'), el.placeholder, el.name].join(' '));
"""
_FIELDS = f"""(save, proved) => {{{_THE_FORM}""" + """
  if (!part || fields.some(secret)) return [];
  const LONG = 160;
  // The numbers of the form's hints, and of a field's own label and placeholder: "Leave empty for 0%". Not those of another's label, nor "B0" in a word.
  const numbersIn = (texts) => texts.join(' ').match(/(?<![\\p{L}\\d])\\d+(?:[.,]\\d+)*/gu) || [], hints = [], walk = document.createTreeWalker(part, 4);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const box = node.parentElement, label = box.closest('label');
    if (!(label && label.control) && !box.closest('script, style, template') && seen(box)) hints.push(node.data);
  }
  // "Leave empty for an interest-free loan", "Optional": what the app makes of an empty one is its own affair.
  const mayBeEmpty = (texts) => /\\b(?:empty|blank|optional|none|nothing)\\b/i.test(texts.join(' '));
  const saidOf = (el) => [labelOf(el), ...['aria-label', 'placeholder', 'title', 'aria-description'].map((name) => el.getAttribute(name)),
    byId(el.getAttribute('aria-labelledby')), byId(el.getAttribute('aria-describedby'))];
  const KINDS = { text: 'text', number: 'number', date: 'date', checkbox: 'checkbox', textarea: 'text', 'select-one': 'select' };
  return fields.filter((el) => !el.disabled && !el.readOnly).map((el) => {
    const label = byId(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')) || labelOf(el), hint = clean(el.getAttribute('placeholder'));
    // A long name or value is kept short, and nothing is typed there: it is written down by the run, and a page decides on it.
    const name = label || hint, long = name.length > LONG || el.value.length > LONG;
    const kind = long ? 'other' : KINDS[el.type] || 'other', shown = (option) => clean(option.label || option.textContent);
    const others = kind === 'select' ? [...el.options].filter((option) => !option.disabled && option.value && !option.selected).map(shown) : [];
    const value = kind === 'checkbox' ? String(el.checked) : kind === 'select' ? (el.selectedOptions[0] ? shown(el.selectedOptions[0]) : '') : kind === 'other' ? '' : el.value;
    return { name: name.slice(0, LONG), by: label ? 'label' : hint ? 'placeholder' : '', kind, value, options: others.filter((one) => one.length <= LONG).slice(0, 20),
      least: el.min || '', most: el.max || '', step: el.step === 'any' ? '' : el.step || '', longest: el.maxLength > 0 ? el.maxLength : 0,
      numbers: [...new Set(numbersIn([...hints, ...saidOf(el)]))].slice(0, 200), may_be_empty: mayBeEmpty([...hints, ...saidOf(el)]) };
  }).slice(0, 60);
}"""
_PART = f"(save, proved) => {{{_THE_FORM} return part; }}"
# All that is in the form, and what came with it. A button counts where it stands with the form: when a press opened that, in the
# largest part of the page around it in which no control was there before; else in the form alone, as the page around it is not
# told from it then. All of the page count when the form has a page of its own (`away`): a link there may lead to its other part.
# A text and a field of the page count further: the value may be shown or changed there.
_ALL_OF_IT = f"""(save, [proved, away]) => {{{_THE_FORM}""" + """
  if (!fields.length || fields.some(secret)) return null;
  const MOST = 200, LONG = 160;
  const TYPED = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]):not([type=radio]):not([type=checkbox]),'
    + 'textarea, select, [role=textbox], [role=combobox], [role=spinbutton], [role=searchbox], [role=listbox], [role=slider], [contenteditable=""], [contenteditable=true]';
  const SWITCH = 'select, input[type=radio], input[type=checkbox], [role=combobox], [role=listbox], [role=radio], [role=checkbox], [role=switch]';
  const BUTTON = 'button, input[type=submit], input[type=button], input[type=reset], input[type=image], [role=button], a, [role=link], [role=tab],'
    + '[role=menuitem], summary, [aria-expanded]';
  const isNew = opened ? (el) => window.__contexerJustCame(el) : () => true;
  let around = part;
  if (opened) while (around.parentElement && ![...around.parentElement.querySelectorAll(`${TYPED}, ${BUTTON}`)].some((el) => seen(el) && !isNew(el))) around = around.parentElement;
  const page = opened ? around : document.body;
  const KINDS = { date: 'date', 'datetime-local': 'date', month: 'month', week: 'week', time: 'time', color: 'color', file: 'file', email: 'email', tel: 'phone' };
  const words = (name) => clean((name || '').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[^\\p{L}\\p{N}]+/gu, ' '));
  const control = (el) => ({ kind: KINDS[el.type] || '', names: [byId(el.getAttribute('aria-labelledby')), clean(el.getAttribute('aria-label')), labelOf(el),
    clean((el.querySelector(':scope > legend') || {}).textContent),
    clean(el.getAttribute('placeholder')), clean(el.getAttribute('title')), words(el.getAttribute('name')), words(el.getAttribute('data-testid'))]
    .filter(Boolean).map((name) => name.slice(0, LONG)) });
  // A list that opens under a field ("combobox" and its "listbox") is one field: the outer one counts.
  const typed = (box) => [...box.querySelectorAll(TYPED)].filter((el) => !(el.parentElement && el.parentElement.closest(TYPED)));
  const open = (el) => seen(el) && !el.disabled && !el.readOnly && el.getAttribute('aria-disabled') !== 'true' && el.getAttribute('aria-readonly') !== 'true';
  const inside = typed(around).filter((el) => part.contains(el) ? !seen(el) || came(el) : opened);
  const near = typed(document).filter((el) => seen(el) && !inside.includes(el) && !part.contains(el) && isNew(el));
  const called = (el) => byId(el.getAttribute('aria-labelledby')) || clean(el.getAttribute('aria-label')) || clean(el.innerText) || clean(el.value) || clean(el.title);
  // Of a `summary` it is not noted when it came (opened.py: CONTROLS): one inside the form counts.
  const noted = (el) => !!el.closest('input, textarea, select, button, a[href], label, [contenteditable], [role]');
  const root = away ? document.body : around, stands = (el) => seen(el) && (part.contains(el) ? came(el) || !noted(el) : opened || away);
  // A part without a role that a pointer can press ("More options" as a `div`) is a button nobody knows; what lies in one is the same press.
  const pointed = (el) => getComputedStyle(el).cursor === 'pointer';
  const pressed = [...root.querySelectorAll('*')].filter((el) => !el.closest(`${TYPED}, ${BUTTON}, input, label`) && pointed(el) && !pointed(el.parentElement)
    && !el.contains(save) && !el.contains(proved) && stands(el) && (clean(el.textContent) || el.matches('svg, img') || el.querySelector('svg, img')));
  const buttons = [...root.querySelectorAll(BUTTON)].filter((el) => el !== save && !el.matches(TYPED) && stands(el)).concat(pressed);
  // Buttons for a choice are one field, called as their group is.
  const choices = [...around.querySelectorAll('fieldset, [role=radiogroup]')].filter((el) => stands(el) && !el.querySelector(TYPED) && el.querySelector('input[type=radio], [role=radio]'));
  const headOf = (cell) => { const head = cell && cell.closest('table')?.rows[0]?.cells[cell.cellIndex]; return head && head.localName === 'th' ? clean(head.textContent) : ''; };
  const texts = [], walk = document.createTreeWalker(page, 4);  // 4: texts. The page may have a `NodeFilter` of its own.
  for (let node = walk.nextNode(); node && texts.length <= MOST; node = walk.nextNode()) {
    const box = node.parentElement, text = clean(node.data), label = box && box.closest('label');
    if (!text || !box || (label && label.control) || box.closest(`${BUTTON}, option, script, style, template, noscript, title`) || !seen(box)) continue;
    const head = headOf(box.closest('td'));  // what stays a text in a row that is edited in its place is called as its column
    texts.push(...(head ? [head.slice(0, LONG)] : []), text.slice(0, LONG));
  }
  const odd = [...around.querySelectorAll('*')].some((el) => el.localName.includes('-') || el.shadowRoot || /^(iframe|object|embed)$/.test(el.localName)
    || el.getAttribute('aria-busy') === 'true' || el.localName === 'progress' || el.getAttribute('role') === 'progressbar');
  return { fields: inside.filter(open).concat(choices).map(control), shut: inside.filter((el) => !open(el)).map(control), near: near.map(control), buttons: buttons.map((el) => called(el).slice(0, LONG)),
    texts, switches: [...around.querySelectorAll(SWITCH)].some((el) => part.contains(el) ? came(el) : opened),
    unread: odd || inside.length + near.length + buttons.length > MOST || texts.length > MOST || (!opened && !!document.querySelector('[role=tab]')) };
}"""
# A form is read again until it has stayed the same for a while: its fields can come one after the other, or when the server
# has answered.
_LOOKS = 14
_BETWEEN_MS = 700
_RESTS_MS = 3500


async def fields_of_the_form(page: Page, way: Way) -> list[FormField]:
    """The fields of the form that ``way`` opens and saves, open on ``page`` now. Empty when none is found."""
    proved = await control_of(page, way.typed)
    button = await control_of(page, way.saves) if way.saves.target is not None else proved
    if button is None or proved is None:
        return []
    read: list[dict[str, Any]] = await button.evaluate(_FIELDS, await proved.element_handle(timeout=2000), timeout=2000)
    return [FormField.model_validate(one) for one in read]


async def form_as_built(page: Page, way: Way, opened_from: str) -> BuiltForm | None:
    """All that is in the form ``way`` opens, open on ``page`` now, and the other forms of that page.

    None when there is none, when it has a password or a card in it, or when it does not come to rest. ``opened_from`` is the
    address the page had before the form was opened.
    """
    proved = await control_of(page, way.typed)
    button = await control_of(page, way.saves) if way.saves.target is not None else proved
    if button is None or proved is None:
        return None
    field, last, rests = await proved.element_handle(timeout=2000), None, 0
    elsewhere = bool(opened_from) and page.url.split("#")[0] != opened_from.split("#")[0]
    for _look in range(_LOOKS):
        read: dict[str, Any] | None = await button.evaluate(_ALL_OF_IT, [field, elsewhere], timeout=2000)
        if read is None:
            return None
        if read == last and rests >= _RESTS_MS:
            beside = await read_fields(page, await button.evaluate_handle(_PART, field, timeout=2000))
            return BuiltForm.model_validate({**read, "beside": beside, "elsewhere": elsewhere})
        last, rests = read, (rests if read == last else 0) + _BETWEEN_MS
        await page.wait_for_timeout(_BETWEEN_MS)
    return None
