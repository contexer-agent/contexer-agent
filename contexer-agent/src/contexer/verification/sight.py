"""Where a text stands that answers the last press of a check: in the window, or how far outside it (#508).

Seen live: "Save" with an amount of zero showed "Enter an amount greater than 0." at the top of the page, 1,388 px above the
window. To the person nothing happened, and every check passed: `visible` asks whether an element is drawn, and that is right,
as a person can scroll to a row of a list. A message that answers a press is different.

So the replay looks just before the last press which of the texts it expects are not there yet, and once the check has
passed it measures where they came, without scrolling. The page has a moment to scroll there itself. What it finds is a fact
beside the pass, for a person. Where the page does not tell, or the person sees something of the answer, nothing is said.

Neither look may cost a check its pass. The one before the press is short and is dropped when it is late, and the measuring
begins when the verdict is made and its evidence kept.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from playwright.async_api import Locator as PWLocator
from playwright.async_api import Page

from contexer.observer.network import Unanswered
from contexer.oneline import one_line
from contexer.verification.checks import Check, Expectation, OutOfSight, Step, masked_first

logger = logging.getLogger(__name__)
T = TypeVar("T")
# The elements in sight that an expectation can be about.
There = Callable[[Expectation], Awaitable[list[PWLocator]]]

# Seconds the page has to scroll to the text, or to set the focus on it, before it counts as left where it is.
SIGHT_SECONDS = 1.0
# A text this near to the edge of the window (px) is in sight in a window a little larger, and says nothing about the app.
NEAR_EDGE = 100
# A page with more elements than this is not looked at before a press: on 5,000 the look takes 30 ms, on 20,000 it can take 200.
MOST_ELEMENTS = 5_000
# Seconds that look may take. The button may be there for a moment only, so a look that is late is dropped and the press made.
# With 0.1 s a busy machine dropped 4 of 55 looks at a small page.
LOOK_SECONDS = 0.3
# Seconds for all of the measuring after the verdict, for a page that stops answering.
MEASURE_SECONDS = 3.0
# How much of the text a result keeps: enough to know a long message again in the goal.
_MAX_TEXT = 400
# What a person uses, and no message.
_CONTROLS = frozenset(
    {
        "button", "checkbox", "combobox", "img", "link", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "progressbar",
        "radio", "scrollbar", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox",
    }
)  # fmt: skip

# The page just before the press: its lines of text, the same without their numbers, the elements a person could read a text
# in, each with its own text, and the blocks around those. It stays in the page, which may be long.
SAID = """() => {
  const lines = (document.documentElement.innerText || '').split('\\n').map((line) => line.replace(/\\s+/g, ' ').trim()).filter(Boolean);
  const places = new WeakMap(), blocks = new WeakSet(), texts = document.createTreeWalker(document.documentElement, 4);
  while (texts.nextNode()) {
    const place = texts.currentNode.parentElement;
    if (!place || !texts.currentNode.data.trim() || place.getClientRects().length === 0) continue;
    places.set(place, (places.get(place) || '') + texts.currentNode.data);
    for (let p = place; p && !blocks.has(p); p = p.parentElement) blocks.add(p);
  }
  return { lines: new Set(lines), counts: new Set(lines.map((line) => line.replace(/\\d[\\d.,]*/g, '#'))), places, blocks };
}"""
# Of an element: `away`, how far outside the window it is (0 in sight, negative above, null when no scrolling shows it), what it
# says, `elsewhere`, whether a person sees that or one of `words` in the window all the same, and with `whole` whether it is
# `other`: something else than a message that came by itself. `before` is what SAID gave.
STANDS = """(el, [{ lines: before, counts, places, blocks }, words, edge, whole]) => {
  const parentOf = (n) => n.parentElement || (n.parentNode && n.parentNode.host) || null;
  const outside = (n) => {
    const box = n.getBoundingClientRect(), tall = window.innerHeight;
    if (box.width < 4 || box.height < 4 || box.right <= 0 || box.left >= window.innerWidth) return null;  // for a screen reader alone
    if (n.checkVisibility && !n.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return null;
    let top = 0, bottom = tall, position = getComputedStyle(n).position;
    for (let p = parentOf(n); p && p.localName !== 'body' && position !== 'fixed'; p = parentOf(p)) {
      const style = getComputedStyle(p);
      if (position === 'absolute' && style.position === 'static') continue;
      position = style.position;
      if (style.overflowY === 'visible') continue;
      const around = p.getBoundingClientRect();
      if (style.overflowY === 'hidden' || style.overflowY === 'clip') {
        if (box.bottom <= around.top || box.top >= around.bottom) return null;  // cut off, and nobody can scroll to it
      } else {
        top = Math.max(top, around.top);
        bottom = Math.min(bottom, around.bottom);
      }
    }
    if (bottom <= top) { top = 0; bottom = tall; }  // the part that scrolls is outside the window itself
    if (Math.min(box.bottom, bottom) - Math.max(box.top, top) >= Math.min(box.height / 2, 20)) return 0;
    return Math.round(box.top < top ? Math.min(-1, box.bottom - top) : Math.max(1, box.top - bottom));
  };
  const away = outside(el);
  if (!away) return { away, says: '', elsewhere: false, other: false };

  const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
  const says = clean(el.innerText);
  // What stood there before the press and says the same is no answer to it: a label, a hint.
  const ownText = (n) => [...n.childNodes].filter((part) => part.nodeType === 3 && part.data.trim()).map((part) => part.data).join('');
  const isOld = (n) => [n, ...n.querySelectorAll('*')].every((part) => (places.get(part) || '') === ownText(part));
  // The smallest elements that hold these words, wherever they are: did one come into the window?
  const seen = (wanted) => {
    const holds = (n) => clean(n.textContent).toLowerCase().includes(wanted.toLowerCase());
    const search = (n) => {
      const parts = [...n.children].filter(holds);
      if (parts.length > 0) return parts.some(search);
      const far = n.contains(el) || el.contains(n) || isOld(n) ? null : outside(n);
      return far !== null && Math.abs(far) < edge;
    };
    return Boolean(wanted) && holds(document.body) && search(document.body);
  };
  const elsewhere = [says, ...words].some(seen);
  if (elsewhere || !whole) return { away, says: '', elsewhere, other: false };

  const linesOf = (n) => (n.innerText || '').split('\\n').map(clean).filter(Boolean);
  const LISTED = 'li,ul,ol,dl,table,option,[role=list],[role=listitem],[role=table],[role=grid],[role=treegrid],[role=row],[role=listbox],'
    + '[role=option],[role=tree],[role=treeitem],[role=feed]';
  const TELLS = '[role=alert],[role=status],[role=log],[aria-live]';
  const FIELD = 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),textarea,select';
  const CONTROL = 'a,button,[role=button],[role=link],summary,option,label';
  const classesOf = (n) => (n.getAttribute('class') || '').split(/\\s+/).filter(Boolean).sort();
  // Of one kind: a card that has a class more is one of the cards. One class of several in common says nothing: a block and a
  // message share those that set their size ("p-4 text-sm"). Two paragraphs often have one the other has too, and are no list.
  const alike = (n, s) => {
    if (n.localName !== s.localName || n.getAttribute('role') !== s.getAttribute('role') || partsOf(n) !== partsOf(s)) return false;
    const [few, more] = [classesOf(n), classesOf(s)].sort((one, other) => one.length - other.length);
    return few.join(' ') === more.join(' ') || (n.localName !== 'p' && few.length > 0 && few.every((name) => more.includes(name)));
  };
  const partsOf = (n) => [...n.querySelectorAll(':scope > *')].map((part) => part.localName).join(' ');
  // One of several blocks of one kind, of which others were there before the press: a row, however the list is made. Not the
  // block that was there around a field: it stands beside others like it as well, and holds what is said about the field.
  const isRow = (n) => {
    if (n.matches(TELLS) || (blocks.has(n) && n.querySelector(FIELD))) return false;
    const near = [];
    for (let s = n.previousElementSibling, i = 0; s && i < 40; s = s.previousElementSibling, i++) near.push(s);
    for (let s = n.nextElementSibling, i = 0; s && i < 40; s = s.nextElementSibling, i++) near.push(s);
    const like = near.filter((s) => alike(n, s) && linesOf(s).some((line) => before.has(line)));
    return like.length >= (n.getAttribute('class') || partsOf(n) ? 1 : 2);  // two bare paragraphs are no list yet
  };
  // A value that changed where it was: "Draft" is "Published" now, "Cart (0)" is "Cart (1)".
  const changed = places.has(el) || (/\\d/.test(says) && counts.has(says.replace(/\\d[\\d.,]*/g, '#')));
  // The largest part of the page around it of which most was not there before: it came with this press.
  let other = changed || Boolean(el.closest(CONTROL)), came = el;
  for (let p = el; p && p.localName !== 'html' && !other; p = parentOf(p)) {
    other = p.localName !== 'body' && (p.matches(LISTED) || isRow(p));
    const lines = linesOf(p);
    if (lines.filter((line) => !before.has(line)).length * 2 > lines.length) came = p;
  }
  return { away, says: says.slice(0, 2000), elsewhere, other: other || outside(came) === 0 };
}"""


@dataclass
class Awaited:
    """What a check expects of its last press, and the page just before it."""

    pressed: str
    expects: list[Expectation]
    typed: list[str]
    sent: Unanswered
    # Those of them that were not on the page yet, its lines of text, its address, and the requests it waited for.
    absent: list[Expectation] = field(default_factory=list)
    said: Any = None
    address: str = ""
    on_their_way: Collection[Any] = ()


def last_press(check: Check) -> int:
    """The number of the step that ends ``check`` with a press, of a button or of Enter; 0 when it ends in another way."""
    for n in range(len(check.steps), 0, -1):
        step = check.steps[n - 1]
        if step.action != "wait":
            return n if step.action == "click" or (step.action == "press" and _key(step) == "enter") else 0
    return 0


def awaited(check: Check, n: int, sent: Unanswered) -> Awaited | None:
    """What step ``n``, the last press of ``check``, is expected to bring up; None when no text is."""
    step = check.steps[n - 1]
    expects = [exp for exp in check.expect if _may_be_a_message(exp)]
    target = step.target.describe() if step.target is not None else ""
    pressed = target if step.action == "click" else (step.value or "") + (f" in {target}" if target else "")
    typed = [step.value for step in check.steps if step.action in ("fill", "select") and step.value and step.value.strip()]
    return Awaited(pressed, expects, typed, sent) if expects else None


async def may_look(page: Page) -> bool:
    """Whether the page is small enough for a look before a press. Asked before the step: on a large one nothing is added to it."""

    async def small() -> bool:
        return await page.evaluate("document.getElementsByTagName('*').length") <= MOST_ELEMENTS

    return await _in_time(small(), LOOK_SECONDS) or False


async def look(page: Page, what: Awaited, there: There) -> None:
    """Just before the last press: note which texts it is expected to bring up are not there yet, and what the page says.

    ``there`` gives the elements in sight that an expectation can be about. One that says anything already counts as there.
    Nothing is noted when it takes longer than ``LOOK_SECONDS``.
    """
    what.absent, ends = [], time.monotonic() + LOOK_SECONDS

    async def looked() -> tuple[list[Expectation], Any, str, Collection[Any]] | None:
        absent = []
        for exp in what.expects:
            if time.monotonic() > ends:  # the page is asked nothing more that the press would have to wait for
                return None
            if not any([(await one.inner_text(timeout=500)).strip() for one in await there(exp)]):
                absent.append(exp)
        return (absent, await page.evaluate_handle(SAID), page.url, what.sent.open()) if absent else None

    if (found := await _in_time(looked(), LOOK_SECONDS)) is not None:
        what.absent, what.said, what.address, what.on_their_way = found


async def measured(page: Page, what: Awaited, there: There) -> list[OutOfSight]:
    """Where the texts stand that came with the last press, when a person sees none of them.

    Nothing here scrolls. The page may, for ``SIGHT_SECONDS``: when a text that came is in the window once, nothing is said, nor
    of one that still moves then. Nor is anything when the page has another address now, is another document, or got an answer
    meanwhile that it waited for before the press: that may have brought the text. What goes wrong is no failure of the check.
    """
    return await _in_time(_measured(page, what, there), MEASURE_SECONDS) or [] if what.absent else []


async def _measured(page: Page, what: Awaited, there: There) -> list[OutOfSight]:
    ends, stood = time.monotonic() + SIGHT_SECONDS, dict[int, int]()
    while True:
        over = bool(stood) and time.monotonic() >= ends
        now: list[dict[str, Any] | None] = []
        for exp in what.absent:
            says_it = [one for one in await there(exp) if exp.kind == "visible" or exp.compare(await one.inner_text(timeout=500))]
            given = [what.said, [words for words in _words(exp) if _has_a_word(words)], NEAR_EDGE, over]
            stands = [await one.evaluate(STANDS, given, timeout=2000) for one in says_it]
            if _in_sight(stands):
                return []
            now.append(_nearest(stands))
        if page.url != what.address or set(what.on_their_way) - what.sent.open():
            return []
        if over:
            still = [(exp, one) for n, (exp, one) in enumerate(zip(what.absent, now, strict=True)) if one is not None and abs(one["away"] - stood[n]) <= 2]
            return [fact for exp, one in still if (fact := _out_of_sight(what, exp, one)) is not None]
        stood = {n: one["away"] if one is not None else 0 for n, one in enumerate(now)}
        await asyncio.sleep(0.1)


async def _in_time(work: Coroutine[Any, Any, T], seconds: float) -> T | None:
    """What ``work`` gives in ``seconds``; None when it is late, or goes wrong.

    It runs beside the wait for it: a Playwright call that is cancelled waits for the page once more.
    """
    task = asyncio.ensure_future(work)
    task.add_done_callback(lambda ended: ended.cancelled() or ended.exception())
    try:
        done, _ = await asyncio.wait({task}, timeout=seconds)
    finally:
        task.cancel()  # nothing to a task that ended
    if done and not task.cancelled() and task.exception() is None:
        return task.result()
    logger.debug("What the last press brought up was not looked at: %s", type(task.exception()).__name__ if done and not task.cancelled() else "it took too long")
    return None


def _in_sight(stands: Sequence[dict[str, Any]]) -> bool:
    """Whether one of the elements that say it is in the window, or as good as, or another one there says the same."""
    return any(one["away"] is not None and (one["elsewhere"] or abs(one["away"]) < NEAR_EDGE) for one in stands)


def _nearest(stands: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Of the elements that say it, the one with the shortest way to the window; None when no scrolling leads to any."""
    return min((one for one in stands if one["away"] is not None), key=lambda one: abs(one["away"]), default=None)


def _out_of_sight(what: Awaited, exp: Expectation, stands: dict[str, Any]) -> OutOfSight | None:
    """The fact that ``exp`` found its text there; None for a row, a text the check typed itself, and one with no word in it."""
    said = str(stands["says"])
    if stands["other"] or _is_typed(said, what.typed) or any(_has_a_word(word) and _is_typed(word, what.typed) for word in _words(exp)):
        return None
    away = int(stands["away"])
    return OutOfSight(
        expectation=masked_first(exp.describe()),
        pressed=one_line(masked_first(what.pressed)),
        text=one_line(masked_first(said), _MAX_TEXT),
        away=abs(away),
        where="above" if away < 0 else "below",
    )


def _words(exp: Expectation) -> list[str]:
    """The texts that ``exp`` looks for, as the check writes them."""
    target = exp.target
    return [word for word in (exp.contains, exp.equals, target.text if target else None, target.name if target else None) if word]


def _key(step: Step) -> str:
    return (step.value or "").rpartition("+")[2].casefold().removeprefix("numpad")


def _may_be_a_message(exp: Expectation) -> bool:
    target = exp.target
    if exp.kind not in ("visible", "text") or target is None or target.label or target.placeholder or target.role in _CONTROLS:
        return False
    return not exp.holds_on_a_blank_page()


def _is_typed(text: str, typed: Sequence[str]) -> bool:
    """Whether ``text`` has no word but those of ``typed``: "Milk", "Loan A 5,000". Not "Loan A was added"."""
    rest = " ".join(text.split()).casefold()
    for value in sorted((" ".join(one.split()).casefold() for one in typed), key=len, reverse=True):
        rest = rest.replace(value, " ")
    return not _has_a_word(rest)


def _has_a_word(text: str) -> bool:
    return re.search(r"[^\W\d_]", text) is not None
