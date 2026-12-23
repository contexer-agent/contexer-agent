"""A control the goal names in quotes that the page shows under other words (#323).

Seen live: the goal asked for an 'Unpin' button and a repair made it ``<button aria-label="Unpin">Release</button>``.
A check finds a control by its accessible name, so every check for "Unpin" passed, and a person read "Release".

The replay reads the two names of each control a check uses, at the moment it uses it (``runner.py``), because
only then is the page there to be read; it does not know the goal. The comparison with the goal is made here,
where the result is put into words. It is a line for a person: no verdict, score or repair reads it.

Not such a case: a control with no words to see (an icon, an emoji, one letter, the text of an icon font), and
one whose visible words are in the goal's quote, whatever its label adds ("Unpin Alice" on "Unpin").

Both names are text from the page, so they are data: one line, cut, and masked with the rest of the result.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from contexer.verification.checks import CheckResult, TwoNames
from contexer.verification.near import MAX_NAME_CHARS, _one_line, _text

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator

logger = logging.getLogger(__name__)

# Lines said of one replay, and controls kept of one check.
MAX_LINES = 3
MAX_CONTROLS = 5
# How much of each name is kept in the result; a line shows MAX_NAME_CHARS of it.
_KEPT_CHARS = 200
# Seconds the read of an expectation's controls may take: a page that stops answering must not hold a check for a remark.
_READ_SECONDS = 2.0

# One element: what its label says and what a person can read on it; null for anything that is not a control a
# person reads (a field, a list, a card with a long text). Text that is there for a screen reader only (clipped to a
# pixel, transparent, not drawn) and the ligatures of an icon font are not something a person reads. A typed value
# is never read: `value` is the caption of an <input> button.
_NAMES_JS = """(el) => {
  const flat = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const control = 'button, a[href], summary, input[type="button"], input[type="submit"], input[type="reset"],'
    + '[role="button"], [role="link"], [role="tab"], [role="switch"], [role="option"],'
    + '[role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"]';
  if (!el.matches(control) || el.getClientRects().length === 0) return null;
  const unseen = (node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    if (range.getClientRects().length === 0) return true;
    for (let n = node.parentElement; n; n = n.parentElement) {
      const style = getComputedStyle(n);
      if (style.visibility !== "visible" || style.opacity === "0") return true;
      if (/material (icons|symbols)/i.test(style.fontFamily)) return true;
      const box = n.getBoundingClientRect();
      if (style.overflowX !== "visible" && (box.width <= 1 || box.height <= 1)) return true;
      if (/^inset\\((50|100)%/.test(style.clipPath)) return true;
      if (n === el) return false;
    }
    return false;
  };
  const texts = [], seen = [];
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode;
    if (!node.textContent.trim() || node.parentElement.closest("style, script, title")) continue;
    texts.push(node.textContent);
    if (!unseen(node)) seen.push(node.textContent);
  }
  const caption = el.tagName === "INPUT" ? el.value : null;
  const shown = flat(caption !== null ? caption : seen.length === texts.length ? el.innerText : seen.join(" "));
  const by = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean)
    .map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.textContent).join(" ");
  const label = flat(by || el.getAttribute("aria-label") || (seen.length < texts.length ? texts.join(" ") : "")
    || el.getAttribute("title"));
  return label && shown && shown.length <= 200 ? { label, shown } : null;
}"""


async def names_of_one(target: PWLocator, timeout: float) -> list[TwoNames]:
    """The control a step acts on, read as soon as it is on the page; empty when it says one thing, or never came.

    ``timeout`` (milliseconds) is the step's own: a control that comes late is waited for as long as the step does.
    """
    try:
        return _apart([await target.evaluate(_NAMES_JS, timeout=timeout)])
    except Exception as exc:  # noqa: BLE001 - not there, or the page went away: the step says so itself
        logger.debug("The names of a step's target could not be read: %s", exc)
        return []


async def names_of_all(looked_up: Awaitable[PWLocator]) -> list[TwoNames]:
    """The controls an expectation that held was about, as the page has them now.

    The look-up is awaited here, so that a page that goes away during it costs the remark and not the check.
    """

    async def read_all() -> Any:
        return await (await looked_up).evaluate_all(f"(els) => els.slice(0, 50).map({_NAMES_JS}).filter(Boolean)")

    try:
        read = await asyncio.wait_for(read_all(), _READ_SECONDS)
    except Exception as exc:  # noqa: BLE001 - the page closed or navigated: nothing is claimed
        logger.debug("The names of an expectation's target could not be read: %s", exc)
        return []
    return _apart(read if isinstance(read, list) else [])


def _apart(read: Iterable[Any]) -> list[TwoNames]:
    """The controls whose visible words leave out something their label says; the comparison is made before anything is cut."""
    out: list[TwoNames] = []
    for names in read:
        if not isinstance(names, Mapping):
            continue
        label, shown = _text(names.get("label")), _text(names.get("shown"))
        if sum(ch.isalpha() for ch in shown) < 2 or _holds(shown, label):
            continue
        two = TwoNames(label=_one_line(label, _KEPT_CHARS), shown=_one_line(shown, _KEPT_CHARS))
        if two not in out:
            out.append(two)
    return out[:MAX_CONTROLS]


# What a goal puts in quotes. A straight single quote inside a word is an apostrophe (don't, Alice's).
_QUOTED = re.compile(r"\"([^\"\n]{1,60})\"|“([^”\n]{1,60})”|‘([^’\n]{1,60})’|`([^`\n]{1,60})`|(?<!\w)'([^'\n]{1,60})'(?!\w)")


def quoted_names(goal: str) -> list[str]:
    """The words a goal puts in quotes, once each, in its order; a quote with no letter in it (``'×'``) names nothing."""
    found = (next(part for part in match.groups() if part is not None).strip() for match in _QUOTED.finditer(goal))
    return list(dict.fromkeys(name for name in found if any(ch.isalpha() for ch in name)))


def renamed_lines(goal: str, results: Iterable[tuple[str, CheckResult]]) -> list[str]:
    """One line for each control the goal quotes that a person sees under other words, at most ``MAX_LINES``.

    ``results`` are ``(contract/check, result)``. The line names what the goal says, what the page shows and the
    checks that used it.
    """
    quoted = quoted_names(goal)
    used: dict[tuple[str, str], list[str]] = {}
    for label, result in results:
        for two in result.two_names:
            for name in quoted:
                if _holds(two.label, name) and not _holds(two.shown, name):
                    checks = used.setdefault((name, _one_line(two.shown, MAX_NAME_CHARS)), [])
                    if label not in checks:
                        checks.append(label)
    return [
        f'The goal names "{_one_line(name, MAX_NAME_CHARS)}", and the page shows "{shown}" on that control: only its label, '
        f"which a person does not see, holds the goal's word. A check passes on the label ({_some(checks)}), so look at the page."
        for (name, shown), checks in list(used.items())[:MAX_LINES]
    ]


def _some(checks: list[str]) -> str:
    return ", ".join(checks[:3]) + (f" and {len(checks) - 3} more" if len(checks) > 3 else "")


def _holds(text: str, words: str) -> bool:
    """Whether ``text`` holds ``words`` as whole words in a row, whatever the case and the punctuation: "Pin" is not in "Unpin"."""
    return f" {_words(words)} " in f" {_words(text)} "


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))
