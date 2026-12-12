"""What the page has that is close to a target a check could not find (#257).

Seen on a real project: eight checks failed at ``fill field labelled "Search"`` with "Timeout 7500ms
exceeded", on a page whose one text field had the placeholder "Search role, skill, ..." and no label. The
page was there to be read; the person had to open its source to find the field.

The closest elements are found in code, with no model: the same role, or a name, label, placeholder, test id
or visible text that is the wanted name but for case and spacing, contains it, is contained in it, is nearly
spelt like it, or shares a word with it. What comes back is text from the page, so it is data: one line
each, cut to ``MAX_NAME_CHARS``, at most ``MAX_CANDIDATES``, and masked with the rest of the result
(``CheckResult.masked``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

from contexer.verification.checks import Locator

if TYPE_CHECKING:
    from playwright.async_api import Page

logger = logging.getLogger(__name__)

NOTHING_CLOSE = "nothing on the page is close"
MAX_CANDIDATES = 3
# How much of one name from the page is shown.
MAX_NAME_CHARS = 60
# How many elements of a page are looked at, and how much of each one's text is compared.
MAX_ELEMENTS = 400
_COMPARED_CHARS = 200

_SAME_ROLE = 20  # the same role and an unrelated name: the weakest thing that still counts as close
_KINDS = ("name", "label", "placeholder", "testid", "text")
_PHRASE = {"name": '"{}"', "label": 'labelled "{}"', "placeholder": 'with placeholder "{}"', "testid": 'with test id "{}"', "text": 'with text "{}"'}

# The elements a check could have meant: controls, links, headings, anything named or given a test id, and
# anything that holds text of its own. No value of any field is read: what was typed is not evidence here.
_SCAN_JS = """(limit) => {
  const cut = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 200);
  const roleOf = (el) => {
    const given = (el.getAttribute("role") || "").trim().toLowerCase();
    if (given) return given;
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return el.hasAttribute("href") ? "link" : "";
    if (tag === "button" || tag === "summary") return "button";
    if (tag === "select") return el.multiple ? "listbox" : "combobox";
    if (tag === "textarea") return "textbox";
    if (/^h[1-6]$/.test(tag)) return "heading";
    if (tag === "img") return "img";
    if (tag === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "checkbox" || type === "radio") return type;
      if (type === "button" || type === "submit" || type === "reset") return "button";
      if (type === "range") return "slider";
      if (type === "number") return "spinbutton";
      if (type === "search") return "searchbox";
      return "textbox";
    }
    return "";
  };
  const ownText = (el) => Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim());
  const shown = (el) => {
    if (el.getClientRects().length === 0) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none";
  };
  const out = [];
  for (const el of document.body ? document.body.querySelectorAll("*") : []) {
    if (out.length >= limit) break;
    const tag = el.tagName.toLowerCase();
    if (tag === "script" || tag === "style" || tag === "noscript" || tag === "template") continue;
    if (tag === "input" && (el.getAttribute("type") || "").toLowerCase() === "hidden") continue;
    const role = roleOf(el);
    const control = tag === "input" || tag === "select" || tag === "textarea";
    const label = control && el.labels && el.labels.length ? cut(el.labels[0].innerText) : "";
    const by = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.innerText).join(" ");
    const text = control ? "" : cut(el.innerText);
    const submit = tag === "input" && role === "button" ? el.getAttribute("value") : "";
    const name = cut(el.getAttribute("aria-label") || by || label || el.getAttribute("alt") || submit
      || (role && !control ? text : "") || el.getAttribute("title"));
    const placeholder = cut(el.getAttribute("placeholder"));
    const testid = cut(el.getAttribute("data-testid"));
    if (!role && !placeholder && !testid && !name && !(text && ownText(el))) continue;
    out.push({ role, tag, name, label, placeholder, testid, text, visible: shown(el) });
  }
  return out;
}"""


async def describe_missing(page: Page, target: Locator) -> str:
    """One line for a target that is not on ``page``: what was looked for and the closest things there.

    '' when the page could not be read or the target is a selector: then nothing is claimed.
    """
    try:
        found = await page.evaluate(_SCAN_JS, MAX_ELEMENTS)
    except Exception as exc:  # noqa: BLE001 - the page closed or navigated: the failure is reported without this line
        logger.debug("The page could not be read for near matches: %s", exc)
        return ""
    if not isinstance(found, list):
        return ""
    return not_found(target, [item for item in found if isinstance(item, dict)])


def not_found(target: Locator, elements: Sequence[Mapping[str, Any]]) -> str:
    """``no field labelled "Search" on the page; closest: a textbox with placeholder "Search role, ..."``."""
    if target.css:
        return ""  # a selector names nothing a person reads, so nothing on the page can be compared with it
    near = closest(target, elements)
    looked_for = " ".join(target.describe().split())[: 2 * MAX_NAME_CHARS]  # the check's own words, not the page's
    return f"no {looked_for} on the page; " + (f"closest: {', '.join(near)}" if near else NOTHING_CLOSE)


def closest(target: Locator, elements: Sequence[Mapping[str, Any]]) -> list[str]:
    """The elements closest to ``target``, best first, each as one short phrase; at most ``MAX_CANDIDATES``."""
    wanted = target.name or target.text or target.label or target.placeholder or target.test_id or ""
    ranked: list[tuple[int, int, str]] = []
    for position, element in enumerate(elements[:MAX_ELEMENTS]):
        role = _text(element.get("role"))
        best_kind, best = "", 0
        for kind in _KINDS:
            score = _likeness(wanted, _text(element.get(kind)))
            if score > best:
                best_kind, best = kind, score
        same_role = bool(target.role) and role == target.role
        if same_role:
            best = best + 15 if best else _SAME_ROLE
        if best < _SAME_ROLE:
            continue
        if not best_kind:  # the same role and nothing like the name: say what it is called
            best_kind = next((kind for kind in _KINDS if _text(element.get(kind))), "")
        if not best_kind:
            continue
        what = role or _text(element.get("tag")) or "element"
        said = f"{_article(what)} {_one_line(what, 30)} {_PHRASE[best_kind].format(_one_line(_text(element.get(best_kind)), MAX_NAME_CHARS))}"
        if element.get("visible") is False:
            said += " (not visible)"
        ranked.append((-best, position, said))
    out: list[str] = []
    for _, _, said in sorted(ranked):
        if said not in out:
            out.append(said)
    return out[:MAX_CANDIDATES]


def _likeness(wanted: str, value: str) -> int:
    """0 to 100: how close ``value`` from the page is to the name the check asked for."""
    a, b = _folded(wanted), _folded(value)
    if not a or not b:
        return 0
    if a == b:
        return 100  # the same but for case and spacing
    if (len(a) >= 3 and a in b) or (len(b) >= 3 and b in a):
        return 70
    if SequenceMatcher(None, a, b).ratio() >= 0.8:
        return 60  # nearly the same spelling
    if _words(a) & _words(b):
        return 40
    return 0


def _folded(text: str) -> str:
    return " ".join(text.lower().split())[:_COMPARED_CHARS]


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"\w+", text) if len(word) >= 3}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _one_line(text: str, limit: int) -> str:
    """``text`` as one line with no control character, cut to ``limit``; its double quotes cannot end the quote it is put in."""
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split()).replace('"', "'")
    return flat if len(flat) <= limit else f"{flat[: limit - 1].rstrip()}…"


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"
