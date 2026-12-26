"""What an element says to a person: the words a check may find it by (#413, #414).

The driver's `has_text` reads every text node of an element. A row was "Rent" then because its closed dropdown offers that,
or because a part that is not drawn says it, and the check of an app that adds nothing passed. And a list item that holds a
list was each of the items in it, so one "Milk" was counted twice.

So a name is looked for in what a person sees or a screen reader reads: not in the options of a closed dropdown, but the
chosen one, and not in what is not drawn. An element that holds others of its own kind is their group: it says a name when
its own words do, and not when only one of the others does. A dropdown itself is still called by all it offers, because
many have no other name.

Like ``rows.js`` this is a selector engine of Playwright, registered for each browser that starts (``browser/launch.py``),
so a page cannot change what it runs with. It gives back the element it is asked about, or nothing.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from playwright.async_api import Locator

# Its name says whose it is: a check's `css` target reaches Playwright as it is written, and must not meet it by chance.
ENGINE = "contexer_says"

# How much of an element is read: what a person sees, that and what a closed dropdown offers, or all there is in the page.
Reads = Literal["seen", "offered", "all"]

# `piecesOf` gives the text of an element in pieces. A piece ends where an element begins or ends: text nodes side by side
# are one (React writes `{start}–{end}` as three). An empty piece says that the next one stands apart: a person sees the
# two in different cells, blocks or lines, not in one run of text. The label of an input button is text, and so is what an
# open shadow root holds; a script and a style are not. `without` holds elements whose text is left out.
_READ_JS = """
  const TAGS = {
    listitem: "li", article: "article", row: "tr", list: "ul,ol,menu", table: "table", group: "fieldset,details,optgroup",
    region: "section[aria-label],section[aria-labelledby],section[title]", form: "form[aria-label],form[aria-labelledby],form[title]",
    cell: "td", dialog: "dialog", complementary: "aside", navigation: "nav", button: "button", link: "a[href]",
  };
  const is = (el, selector) => Element.prototype.matches.call(el, selector);
  const isClosed = (el) => el.nodeName === "SELECT" && !el.multiple && el.size <= 1;
  const isDrawn = (el) => getComputedStyle(el).display === "contents" || el.checkVisibility();
  const isSeen = (el) => getComputedStyle(el).visibility === "visible";
  function piecesOf(root, asked, without = []) {
    const reads = is(root, "select, optgroup, datalist") ? "all" : asked;  // called by what it offers
    const pieces = [];
    let apart = false;
    const put = (text) => {
      if (!text) return;
      if (apart && pieces.length) pieces.push("");
      apart = false;
      pieces.push(text);
    };
    const read = (node) => {
      if (["SCRIPT", "NOSCRIPT", "STYLE"].includes(node.nodeName) || without.includes(node)) return;
      if (node.nodeType === Node.ELEMENT_NODE && node !== root && reads !== "all" && !isDrawn(node)) {
        if (reads === "seen" || !node.closest("option, optgroup, datalist")) return;
      }
      if (node.nodeName === "INPUT" && ["submit", "button", "reset"].includes(node.type)) return put(node.value);
      if (node !== root && reads === "seen" && isClosed(node)) {
        for (const option of node.selectedOptions) put(option.label || option.textContent);
        return;
      }
      const says = reads === "all" || node.nodeType !== Node.ELEMENT_NODE || isSeen(node);
      let text = "";
      for (const child of node.childNodes) {
        if (child.nodeType === Node.TEXT_NODE && says) text += child.nodeValue;
        if (child.nodeType !== Node.ELEMENT_NODE) continue;
        put(text);
        text = "";
        const breaks = child.nodeName === "BR" || !["inline", "contents"].includes(getComputedStyle(child).display);
        apart = apart || breaks;
        read(child);
        apart = apart || breaks;
      }
      put(text);
      if (node.shadowRoot) {
        apart = true;
        read(node.shadowRoot);
        apart = true;
      }
    };
    read(root);
    return pieces;
  }
  // The elements of the same kind in it, those a person can see: of a row of a table, the rows of a table in one of its cells.
  function innerOf(el, role, reads) {
    const tags = TAGS[role] ? `, :is(${TAGS[role]}):not([role])` : "";
    const inner = Array.from(el.querySelectorAll(`[role="${role}"]${tags}`));
    return reads === "all" ? inner : inner.filter((one) => isDrawn(one) && isSeen(one));
  }
"""

_ENGINE_JS = f"""(() => {{
{_READ_JS}
  const flat = (text) => text.replace(/[\\u200b\\u00ad]/g, "").trim().replace(/\\s+/g, " ").toLowerCase();
  const letters = (text) => flat(text).replace(/ /g, "");
  // All text there is, without a look at how it is drawn: most rows of a list do not even have the letters.
  const allOf = (node) => Array.from(node.childNodes, (child) => child.nodeValue || allOf(child)).join("") + (node.type ? node.value || "" : "")
    + (node.shadowRoot ? allOf(node.shadowRoot) : "");
  function labelOf(el) {{
    const ids = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean);
    return el.getAttribute("aria-label") || ids.map((id) => el.getRootNode().getElementById?.(id)?.textContent || "").join(" ");
  }}
  return {{
    queryAll(root, body) {{
      if (root.nodeType !== Node.ELEMENT_NODE) return [];
      const {{ role, words, pattern, flags, reads, named }} = JSON.parse(body);
      if (!named && !letters(allOf(root)).includes(letters(words))) return [];
      const test = pattern === undefined ? (text) => flat(text).includes(flat(words)) : (text) => new RegExp(pattern, flags).test(text);
      const says = (el, without) => test(piecesOf(el, reads, without).join(""));
      const inner = innerOf(root, role, reads);
      if (named && (!inner.length || test(labelOf(root)))) return [root];
      if (inner.length && says(root, inner)) return [root];  // in words of its own
      if (!named && !says(root)) return [];
      return inner.some((el) => says(el) || test(labelOf(el))) ? [] : [root];
    }},
    query(root, body) {{
      return this.queryAll(root, body)[0] || null;
    }},
  }};
}})()"""

# For `evaluate_all` on the elements of one role: the pieces of each. Those that hold no other of their kind come first, and
# of the rest only their own words.
_PIECES_JS = f"""(found, [role, reads]) => {{
{_READ_JS}
  const inner = new Map(found.map((el) => [el, innerOf(el, role, reads)]));
  const single = found.filter((el) => !inner.get(el).length), groups = found.filter((el) => inner.get(el).length);
  return [...single, ...groups].map((el) => piecesOf(el, reads, inner.get(el)));
}}"""

# For `evaluate`: what `innerText` gives, with the chosen option alone of a closed dropdown in the element, where `innerText`
# gives all it offers. Null when there is none in it.
TEXT_JS = f"""(root) => {{
{_READ_JS}
  if (!Array.from(root.querySelectorAll("select")).some(isClosed)) return null;
  const cased = (text, how) => how === "uppercase" ? text.toUpperCase() : how === "lowercase" ? text.toLowerCase() : text;
  const read = (el) => {{
    if (isClosed(el)) return ` ${{Array.from(el.selectedOptions, (option) => option.label || option.textContent).join(" ")}} `;
    if (!Array.from(el.querySelectorAll("select")).some(isClosed)) return el.innerText ?? el.textContent;
    const style = getComputedStyle(el);
    return Array.from(el.childNodes, (child) => {{
      if (child.nodeType === Node.TEXT_NODE) return isSeen(el) ? cased(child.nodeValue.replace(/\\s+/g, " "), style.textTransform) : "";
      if (child.nodeType !== Node.ELEMENT_NODE || !isDrawn(child)) return "";
      const apart = child.nodeName === "BR" || !/^(inline|contents)/.test(getComputedStyle(child).display);
      return apart ? `\\n${{read(child)}}\\n` : read(child);
    }}).join("");
  }};
  return read(root).trim();
}}"""


async def register(playwright: Any) -> None:
    """Make the engine known to a Playwright that was just started, before it opens a page."""
    await playwright.selectors.register(ENGINE, script=_ENGINE_JS, content_script=True)


def selector(role: str, words: str, pattern: re.Pattern[str] | None = None, *, reads: Reads = "seen", named: bool = False) -> str:
    """For ``Locator.locator``, asked of elements of ``role``: each that says ``words``, whatever the case and spacing.

    ``pattern`` says how, as whole words or as the page spells them; without one the letters may be a part of a word.
    ``named`` is for elements that were found by their accessible name: a tree item's holds the names of the items in it,
    so those that only have the name from one of them are left out.
    """
    asked: dict[str, Any] = {"role": role, "words": words, "reads": reads, "named": named}
    if pattern is not None:
        asked |= {"pattern": pattern.pattern, "flags": "i" if pattern.flags & re.IGNORECASE else ""}
    return f"{ENGINE}={json.dumps(asked)}"


async def pieces(elements: Locator, role: str, *, reads: Reads = "seen") -> list[list[str]]:
    """What each of ``elements``, all of ``role``, says, in pieces: ``runner.py: _spelling`` reads a name over them (#313)."""
    return await elements.evaluate_all(_PIECES_JS, [role, reads])
