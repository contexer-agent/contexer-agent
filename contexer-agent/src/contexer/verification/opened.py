"""Which of several elements of one name came last: the one in the form a check has just opened (#445).

Seen live: a page has "Quick Add Loan" with a field "Loan amount", and "Edit" opens a form with a field of that name further
down. A check pressed "Edit", typed 0 into "Loan amount" and pressed "Save". The first field on the page got the 0, and a
right app got a coding turn. A person who presses "Edit" types into the form that opens.

The page itself notes, just before each press of a pointer or a key, which controls can be seen that could not be before. So a
control has the number of presses there were when it came. One that came last, alone, is taken, and only when a field to type
into came with it: a "Delete" in a row that was just added is no button of a form. When all came together (a list that was
drawn anew), nothing is told, and the first is used as before.

A row can have a field and a button named like those of the form that adds one. So nothing is told either when the check typed
into another of them right before the press that brought the new one, which is then what that press made, or when what it typed
into since the last press is older: it is still at work there.

What it knows is out of the reach of the app's own code: a function that cannot be replaced, and nothing it could write to.
"""

from __future__ import annotations

from collections.abc import Sequence

from playwright.async_api import Locator as PWLocator
from playwright.async_api import Page

# Runs in every page before its own scripts.
NOTES_WHAT_COMES = """
(() => {
  if (window.__contexerCameLast) return;
  const TYPED = 'input:not([type]),textarea,[contenteditable=""],[contenteditable=true],'
    + ['text','number','email','tel','url','search','password','date','time','month','week','datetime-local'].map((t) => `input[type=${t}]`).join(',');
  const CONTROLS = 'input,textarea,select,button,a[href],label,[contenteditable=""],[contenteditable=true],[role]';
  const came = new WeakMap();
  const has = WeakMap.prototype.has.bind(came), get = WeakMap.prototype.get.bind(came), set = WeakMap.prototype.set.bind(came);
  const all = Document.prototype.querySelectorAll.bind(document);
  const seen = (el) => el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.getClientRects().length > 0;
  const typed = new WeakMap();
  const typedAt = WeakMap.prototype.get.bind(typed), typesAt = WeakMap.prototype.set.bind(typed);
  let presses = 0, latest = null;
  const note = () => {
    for (const el of all(CONTROLS)) if (!has(el) && seen(el)) set(el, presses);
    presses += 1;
  };
  for (const kind of ['pointerdown', 'keydown']) window.addEventListener(kind, (event) => { if (event.isTrusted) note(); }, true);
  window.addEventListener('input', (event) => { latest = event.composedPath()[0]; typesAt(latest, presses); }, true);
  const when = (el) => {
    const control = el.getRootNode() === document ? el.closest(CONTROLS) : null;  // nothing is known of one in a shadow tree
    return control === null ? 0 : has(control) ? get(control) : presses;
  };
  Object.defineProperty(window, '__contexerCameLast', { value: (elements) => {
    const times = elements.map(when), last = Math.max(...times);
    if (last === 0 || times.filter((time) => time === last).length !== 1) return -1;
    if (elements.some((el, i) => times[i] !== last && typedAt(el) === last - 1)) return -1;
    if (latest !== null && latest.isConnected && typedAt(latest) === presses && when(latest) < last) return -1;
    return [...all(TYPED)].some((field) => seen(field) && when(field) === last) ? times.indexOf(last) : -1;
  } });
  Object.defineProperty(window, '__contexerJustCame', { value: (el) => presses > 0 && when(el) === presses });
})();
"""
_CAME_LAST = "(elements) => window.__contexerCameLast ? window.__contexerCameLast(elements) : -1"


async def came_last(page: Page, matched: Sequence[PWLocator]) -> PWLocator | None:
    """The one of ``matched`` in the form that opened last; None when that is not told, or there is only one."""
    if len(matched) < 2:
        return None
    try:
        # With no time limit of its own: a page that is busy answers late, and the first one would be the wrong form (#469).
        handles = [handle for one in matched for handle in await one.element_handles()]
        if len(handles) != len(matched):
            return None  # one of them has just left the page: nothing is known, the first is used
        at = await page.evaluate(_CAME_LAST, handles)
    except Exception:  # noqa: BLE001 - the page itself has just been left
        return None
    return matched[at] if isinstance(at, int) and 0 <= at < len(matched) else None
