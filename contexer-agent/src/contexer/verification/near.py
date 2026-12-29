"""What the page has that is close to a target a check could not find (#257).

Seen on a real project: eight checks failed at ``fill field labelled "Search"`` with "Timeout 7500ms
exceeded", on a page whose one text field had the placeholder "Search role, skill, ..." and no label. The
page was there to be read; the person had to open its source to find the field.

The closest elements are found in code, with no model: the same role, or a name, label, placeholder, test id
or visible text that is the wanted name but for case and spacing, contains it, is contained in it, is nearly
spelt like it, or shares a word with it. For a missing placeholder or label the page's fields (textbox, searchbox,
combobox, spinbutton) come first, also one called nothing like it: seen live, three elements that shared a
word with ``placeholder "Search opportunities"`` were named and the page's one search field was not (#287).
What comes back is text from the page, so it is data: one line
each, masked and then cut to ``MAX_NAME_CHARS`` (``checks.py: masked_first``), at most ``MAX_CANDIDATES``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

from contexer.verification.checks import CheckResult, Locator, count_option, masked_first
from contexer.verification.ownnames import without_tags

if TYPE_CHECKING:
    from playwright.async_api import Locator as PWLocator
    from playwright.async_api import Page

logger = logging.getLogger(__name__)

NOTHING_CLOSE = "nothing on the page is close"
NOTHING_CLOSE_INSIDE = "nothing in it is close"
MAX_CANDIDATES = 3
# How much of one name from the page is shown.
MAX_NAME_CHARS = 60
# How many elements of a page are looked at, and how much of each one's text is compared.
MAX_ELEMENTS = 400
_COMPARED_CHARS = 200

_SAME_ROLE = 20  # the same role and an unrelated name: the weakest thing that still counts as close
# What a step on a placeholder or a label acts on. Such a target that is missing is compared with these first (#287).
_FIELD_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})
_KINDS = ("name", "label", "placeholder", "testid", "text")
_PHRASE = {"name": '"{}"', "label": 'labelled "{}"', "placeholder": 'with placeholder "{}"', "testid": 'with test id "{}"', "text": 'with text "{}"'}

# The elements a check could have meant: controls, links, headings, anything named or given a test id, and
# anything that holds text of its own. No value of any field is read: what was typed is not evidence here.
_SCAN_JS = """([limit, root]) => {
  const cut = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 2000);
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
  const within = root || document.body;
  for (const el of within ? within.querySelectorAll("*") : []) {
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


async def describe_missing(page: Page, target: Locator, scope: PWLocator | None = None) -> str:
    """One line for a target that is not on ``page``: what was looked for and the closest things there.

    ``scope`` is the element the target is ``within``, when it has one and the page has that element: then
    only what is inside it is compared, because another item's control is not what this item has (#308).
    '' when the page could not be read or the target is a selector: then nothing is claimed.
    """
    try:
        if scope is None:
            found = await page.evaluate(_SCAN_JS, [MAX_ELEMENTS, None])
        else:
            found = await scope.evaluate(f"(el, limit) => ({_SCAN_JS})([limit, el])", MAX_ELEMENTS, timeout=500)
    except Exception as exc:  # noqa: BLE001 - the page closed or navigated: the failure is reported without this line
        logger.debug("The page could not be read for near matches: %s", exc)
        return ""
    if not isinstance(found, list):
        return ""
    return not_found(target, [item for item in found if isinstance(item, dict)])


# What a `visible` expectation says when its target is on the page and cannot be seen, and why an option never
# can be (#284). Seen on a live run: `text "Company Z-A" is visible` on an option of a closed select failed three
# times, and no change to the code could pass it. ``contract/lint.py`` flags the same shape before approval.
NOT_VISIBLE = "present but not visible"
OPTION_NOT_VISIBLE = "an option is not visible until the list is open"

# What hides one element, looked up from the element outwards. Names and ids only, never a field's value.
_HIDDEN_BY_JS = """(el) => {
  const cut = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 2000);
  const called = (n) => {
    const tag = n.tagName.toLowerCase();
    if (n.getAttribute("data-testid")) return { tag, attribute: "data-testid", value: cut(n.getAttribute("data-testid")) };
    return n.id ? { tag, attribute: "id", value: cut(n.id) } : { tag, attribute: "", value: "" };
  };
  const tag = el.tagName.toLowerCase();
  const select = tag === "option" || tag === "optgroup" ? el.closest("select") : null;
  // A select shown as a list (multiple, or a size) draws its options; one shown as a box never does.
  if (select && !select.multiple && select.size <= 1 && select.getClientRects().length > 0) {
    const by = (select.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.innerText).join(" ");
    const label = select.labels && select.labels.length ? select.labels[0].innerText : "";
    return { kind: "option", name: cut(select.getAttribute("aria-label") || by || label || select.getAttribute("title")),
             text: cut(el.label || el.textContent) };
  }
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    const parent = n.parentElement;
    if (parent && parent.tagName === "DETAILS" && !parent.open && n.tagName !== "SUMMARY") {
      const summary = parent.querySelector(":scope > summary");
      return { kind: "details", name: cut(summary ? summary.innerText : "") };
    }
    const hidden = n.hasAttribute("hidden");
    if (hidden || getComputedStyle(n).display === "none") return { kind: hidden ? "hidden" : "display", self: n === el, ...called(n) };
  }
  if (getComputedStyle(el).visibility !== "visible") return { kind: "visibility" };
  const box = el.getBoundingClientRect();
  return box.width === 0 || box.height === 0 ? { kind: "size" } : null;
}"""


async def why_not_visible(found: PWLocator, target: Locator) -> str:
    """Why the first element ``found`` holds cannot be seen, as one short sentence; '' when code cannot tell.

    ``target`` is how the check named it. Read in code, with no model. What comes from the page (the name of a
    select, of a ``<details>``, an id) is data: one line, cut to ``MAX_NAME_CHARS``, masked with the result.
    """
    try:
        seen = await found.first.evaluate(_HIDDEN_BY_JS, timeout=500)
    except Exception as exc:  # noqa: BLE001 - the page closed or navigated: the failure is reported without the reason
        logger.debug("What hides the element could not be read: %s", exc)
        return ""
    return hidden_by(target, seen) if isinstance(seen, dict) else ""


def hidden_by(target: Locator, seen: Mapping[str, Any]) -> str:
    """The sentence for what ``_HIDDEN_BY_JS`` saw of an element; '' for a kind it does not know."""
    kind, name = _text(seen.get("kind")), _one_line(_text(seen.get("name")), MAX_NAME_CHARS)
    if kind == "option":
        # The check's own words when it has any: they found the option, and they are not text from the page.
        wanted = _one_line(target.name or target.text or "", 2 * MAX_NAME_CHARS) or _one_line(_text(seen.get("text")), MAX_NAME_CHARS)
        select = f'the select "{name}"' if name else "a select"
        return f"it is an option of {select}; {OPTION_NOT_VISIBLE}. To check the select has it, count it: {count_option(wanted)}"
    if kind == "details":
        called = f' "{name}"' if name else ""
        return f"it is inside a closed <details>{called}; it is not visible until a step opens that"
    if kind in ("hidden", "display"):
        how = "has the hidden attribute" if kind == "hidden" else "is not displayed (display: none)"
        if seen.get("self") is True:
            return f"it {how}"
        attribute, value = _text(seen.get("attribute")), _one_line(_text(seen.get("value")), 40)
        marked = f' {attribute}="{value}"' if attribute in ("id", "data-testid") and value else ""
        return f"it is inside <{_one_line(_text(seen.get('tag')), 30)}{marked}>, which {how}"
    if kind == "visibility":
        return "it is hidden by its style (visibility: hidden)"
    return "it takes up no space on the page (its width or height is 0)" if kind == "size" else ""



def not_found(target: Locator, elements: Sequence[Mapping[str, Any]]) -> str:
    """``no field labelled "Search" on the page; closest: a textbox with placeholder "Search role, ..."``."""
    if target.css:
        return ""  # a selector names nothing a person reads, so nothing on the page can be compared with it
    near = closest(target, elements)
    looked_for = " ".join(target.describe().split())[: 2 * MAX_NAME_CHARS]  # the check's own words, not the page's
    if target.within is not None:  # ``elements`` are then what the element it is within holds
        return f"no {looked_for}; " + (f"closest in it: {', '.join(near)}" if near else NOTHING_CLOSE_INSIDE)
    return f"no {looked_for} on the page; " + (f"closest: {', '.join(near)}" if near else NOTHING_CLOSE)


def closest(target: Locator, elements: Sequence[Mapping[str, Any]]) -> list[str]:
    """The elements closest to ``target``, best first, each as one short phrase; at most ``MAX_CANDIDATES``."""
    wanted = target.name or target.text or target.label or target.placeholder or target.test_id or ""
    a_field = bool(target.placeholder or target.label)  # then the page's fields come first, whatever they are called
    ranked: list[tuple[bool, int, int, str]] = []
    for position, element in enumerate(elements[:MAX_ELEMENTS]):
        role = _text(element.get("role"))
        best_kind, best = "", 0
        for kind in _KINDS:
            score = _likeness(wanted, _text(element.get(kind)))
            if score > best:
                best_kind, best = kind, score
        field = a_field and role in _FIELD_ROLES
        if field or (bool(target.role) and role == target.role):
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
        ranked.append((not field, -best, position, said))
    out: dict[str, str] = {}  # one of several that only another replay's tag tells apart
    for _, _, _, said in sorted(ranked):
        out.setdefault(without_tags(said), said)
    return list(out.values())[:MAX_CANDIDATES]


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
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in masked_first(text)).split()).replace('"', "'")
    return flat if len(flat) <= limit else f"{flat[: limit - 1].rstrip()}…"


def shorter(text: str, limit: int) -> str:
    """``text`` in at most ``limit`` characters, cut between two words when it has any there. For text that was masked:
    no masker knows a part of a secret."""
    return text if len(text) <= limit else f"{text[:limit].rpartition(' ')[0].rstrip() or text[: limit - 1]}…"


def names_unseen(near: str, name: str) -> bool:
    """Whether ``near`` (:func:`describe_missing`) says that the page has an element called so which nobody sees."""
    called = _one_line(name, MAX_NAME_CHARS).casefold()
    return any(called in unseen.casefold() for unseen in re.findall(r'"([^"]*)" \(not visible\)', near))


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


# -- where the elements are that a check could not tell apart (#376) -----------------------------------------------

# How many of them are placed; the rest are counted by the sentence this is put in.
_PLACED = ("first", "second", "third")
# What a name or a place in a sentence is waited for, in ms: read once, and what is said without it may be wrong (#570).
FOR_A_SENTENCE_MS = 2000
# The heading an element is read under, and the name of the list, table or section it is in. A heading of another
# card or section than the element's own says nothing of it.
_PLACE_JS = """(el) => {
  const flat = (text) => (text || "").replace(/\\s+/g, " ").trim().slice(0, 2000);
  const root = el.getRootNode();
  const named = (box) => flat(box.getAttribute("aria-label")) || flat((box.getAttribute("aria-labelledby") || "")
    .split(/\\s+/).filter(Boolean).map((id) => (root.getElementById(id) || {}).textContent || "").join(" "));
  const boxes = "article, section, aside, nav, dialog, form, li, tr, [role=region], [role=dialog], [role=listitem], [role=row]";
  // In a shadow root the document's headings have no place before or after the element: none is named.
  const headings = root === document ? document.querySelectorAll("h1, h2, h3, h4, h5, h6, [role=heading]") : [];
  const above = Array.from(headings).filter((heading) => {
    const box = heading.closest(boxes);
    return heading.getClientRects().length && (!box || box.contains(el)) && heading !== el
      && (heading.compareDocumentPosition(el) & 4);  // the element follows; `Node` may be a class of the app
  });
  let inside = "";
  for (let at = el.parentElement; at && !inside; at = at.parentElement) inside = named(at);
  return [above.length ? flat(above[above.length - 1].textContent) : "", inside];
}"""


# What a coding agent is told of a check that matched several elements, beside the page's text and not in it: told
# only to fix the cause, it changed the page until one element was left.
LEAVE_THEM = (
    "Each of them may be right. Do not remove, rename or hide one, or change its role, to leave one; say so instead."
)
# A place in the sentence of ``placed``: its text holds no double quote.
_NAMED_PLACE = re.compile(r'\b(in|under) "([^"]*)"')


def leave_them(checks: Sequence[str]) -> str:
    """What is said, outside the page's text, of ``checks`` that matched several elements; '' when there are none."""
    return f"{', '.join(checks)}: the check does not say which of several elements it means. {LEAVE_THEM}" if checks else ""


async def places(found: Sequence[PWLocator], within: str = "") -> str:
    """``the first under "Today's medicines", the second under "Current medicines"``; '' when nothing says where.

    Told only that a name "matched 2 elements", a coding agent took the list role away from a correct list until
    one was left. ``within`` is the name of the element they were looked for in, which the sentence says already.
    Page text, like the rest of this module's, and whole: it is masked with the result, and then shortened
    (:func:`with_places_cut`).
    """
    where: list[tuple[str, str] | None] = []
    for one in found[: len(_PLACED)]:
        place = None
        try:
            if await one.count():  # else the driver waits for it
                under, inside = await one.evaluate(_PLACE_JS, timeout=FOR_A_SENTENCE_MS)
                place = str(under), "" if inside == within else str(inside)
        except Exception as exc:  # noqa: BLE001 - it went away: how many there were is still said
            logger.debug("Could not place an element: %s", exc)
        where.append(place)
    return placed(where, len(found))


def placed(where: Sequence[tuple[str, str] | None], total: int) -> str:
    """The words of :func:`places`, from the heading each element is under and what it is inside; '' when neither is known.

    None for an element whose place was not read: it is one of the "more", and not said to be under no heading.
    """

    def whole(text: str) -> str:
        return _one_line(text, 2 * len(text))  # a mask can be longer than what it hides

    def said(under: str, inside: str) -> str:
        parts = [f'in "{whole(inside)}"'] if inside and inside != under else []
        return " ".join([*parts, *([f'under "{whole(under)}"'] if under else [])]) or "under no heading"

    known = [(which, place) for which, place in zip(_PLACED, where, strict=False) if place is not None]
    if not any(under or inside for _, (under, inside) in known):
        return ""
    if total == len(known) and len({place for _, place in known}) == 1:
        return f"all {said(*known[0][1])}"
    each = [f"the {which} {said(*place)}" for which, place in known]
    return f"{', '.join(each)}{f', and {total - len(known)} more' if total > len(known) else ''}"


def with_places_cut(result: CheckResult) -> CheckResult:
    """``result`` with each place in what it says of several elements at ``MAX_NAME_CHARS``. For a result that was masked."""

    def cut(said: str) -> str:
        return _NAMED_PLACE.sub(lambda place: f'{place[1]} "{shorter(place[2], MAX_NAME_CHARS)}"', said)

    return result.model_copy(update={"several": cut(result.several), "ambiguous": [cut(said) for said in result.ambiguous]})
