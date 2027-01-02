"""What an element says to a person: the words a check may find it by (#413, #414).

The driver's `has_text` reads every text node of an element. A row was "Rent" then because its closed dropdown offers that,
or because a part that is not drawn says it, and the check of an app that adds nothing passed. And a list item that holds a
list was each of the items in it, so one "Milk" was counted twice.

So a name is looked for in what a person sees or a screen reader reads: not in the options of a closed dropdown, but the
chosen one, and not in what is not drawn. An element that holds others of its own kind is their group: it says a name when
its own words, labels or fields do, and not when only one of the others does. A group with no words but those of its buttons
is found as before, as it may be a card: a wrong "not there" is a proof for a check that expects something to be gone.

What a person presses or picks from is called by more than it shows: a dropdown by all it offers, because many have no other
name, a button by its tooltip, and an icon by all the words it holds. A button inside a clickable card is no item of a group.

Like ``rows.js`` this is a selector engine of Playwright, registered for each browser that starts (``browser/launch.py``). A
page cannot change what the engine runs with. ``pieces`` and ``TEXT_JS`` run beside the page's own scripts: a page that breaks
them makes the check fail, not pass. The engine gives back the element it is asked about, or nothing.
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

# Two of the scripts below run beside the page's own, where `Node`, `Map` or `Array.from` may be the app's: they are not used.
#
# `piecesOf` gives the text of an element in pieces. A piece ends where an element begins or ends: text nodes side by side
# are one (React writes `{start}–{end}` as three). An empty piece says that the next one stands apart: a person sees the
# two in different cells, blocks or lines, not in one run of text. The label of an input button is text, and so is what an
# open shadow root holds; a script and a style are not. `without` holds elements whose text is left out.
_READ_JS = """
  const ELEMENT = 1, TEXT = 3;
  // The elements that have a role with no `role` of their own, as the driver counts them.
  const TAGS = {
    listitem: "li", article: "article", row: "tr", list: "ul,ol,menu", table: "table", group: "fieldset,details,optgroup",
    region: "section[aria-label],section[aria-labelledby]", form: "form[aria-label],form[aria-labelledby]",
    cell: "td", dialog: "dialog", complementary: "aside", navigation: "nav",
  };
  const PRESSED = ["button", "link", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "checkbox", "radio", "switch"];
  const hasWord = (text) => /[\\p{L}\\p{N}]/u.test(text);
  const isLabelled = (el) => el.nodeName === "INPUT" && ["submit", "button", "reset"].includes(el.type);
  const isClosed = (el) => el.nodeName === "SELECT" && !el.multiple && el.size <= 1;
  const isDrawn = (el) => getComputedStyle(el).display === "contents" || el.checkVisibility();
  const isSeen = (el) => getComputedStyle(el).visibility === "visible";
  // Its box is drawn and what is in it is not: of a closed `<details>` only the summary is, unless the page's style shows the
  // rest. In a run of text, a table's row or what has no box of its own `content-visibility` does nothing.
  const isFolded = (el) => {
    if (el.nodeName === "DETAILS" && !el.open && getComputedStyle(el, "::details-content").contentVisibility !== "visible") return true;
    const { contentVisibility, display } = getComputedStyle(el);
    return contentVisibility === "hidden" && !/^(inline|contents|table-(row|column|header-group|footer-group).*)$/.test(display);
  };
  const inSight = (el) => !isFolded(el) ? [...el.childNodes] : el.nodeName === "DETAILS" ? [...el.children].filter((one) => one.nodeName === "SUMMARY").slice(0, 1) : [];
  // Where a piece is drawn: from the start of `first` to the end of `last`, two texts side by side, or one element.
  const boxesOf = ([first, last]) => {
    if (first.nodeType === ELEMENT) return [...first.getClientRects()];
    const range = document.createRange();
    range.setStart(first, 0);
    range.setEnd(last, last.nodeValue.length);
    return [...range.getClientRects()];
  };
  // Whether two pieces are one word to the eye: in one line, with less than the width of a space between them. So are two
  // boxes of a row with no gap, and two words around an element that is not drawn. Not known, for want of a box, is yes.
  const isOneWord = (one, other) => {
    const [these, those] = [boxesOf(one), boxesOf(other)];
    return !these.length || !those.length || these.some((a) => those.some((b) =>
      Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > Math.min(a.height, b.height) / 2
      && Math.max(a.left - b.right, b.left - a.right) < 0.15 * Math.max(a.height, b.height)));
  };
  // With `nodes`, an empty list, the empty piece is a space where a person sees one, and `nodes` gets where each other piece is from.
  function textOf(root, reads, without, nodes) {
    const pieces = [];
    let apart = false, before;
    const put = (text, ...drawn) => {
      if (!text) return;
      if (apart && pieces.length) {
        pieces.push(nodes && !isOneWord(before, drawn) ? " " : "");
        nodes?.push(null);
      }
      apart = false;
      before = drawn;
      pieces.push(text);
      nodes?.push(drawn[0]);
    };
    const read = (node) => {
      if (["SCRIPT", "NOSCRIPT", "STYLE"].includes(node.nodeName) || without.includes(node)) return;
      const isElement = node.nodeType === ELEMENT, isWhole = reads === "all" || !isElement;
      if (!isWhole && node !== root && !isDrawn(node)) {
        if (reads !== "offered" || !node.closest("option, optgroup, datalist")) return;
      }
      if (isLabelled(node)) return put(node.value, node);
      if (node !== root && reads === "seen" && isClosed(node)) {
        if (isSeen(node)) for (const option of [...node.selectedOptions]) put(option.label || option.textContent, node);
        return;
      }
      const says = isWhole || reads === "laid out" || isSeen(node);
      let text = "", first, last;
      for (const child of isWhole ? [...node.childNodes] : inSight(node)) {
        if (child.nodeType === TEXT && says) {
          text += child.nodeValue;
          [first, last] = [first || child, child];
        }
        if (child.nodeType !== ELEMENT) continue;
        put(text, first, last);
        [text, first] = [""];
        const breaks = child.nodeName === "BR" || !["inline", "contents"].includes(getComputedStyle(child).display);
        apart = apart || breaks;
        read(child);
        apart = apart || breaks;
      }
      put(text, first, last);
      if (node.shadowRoot) {
        apart = true;
        read(node.shadowRoot);
        apart = true;
      }
    };
    read(root);
    return pieces;
  }
  function piecesOf(root, role, reads, without = []) {
    if (root.matches("select, optgroup, datalist")) return textOf(root, "all", without);  // called by what it offers
    const pieces = textOf(root, reads, without);
    return PRESSED.includes(role) && !/\\p{L}/u.test(pieces.join("")) ? textOf(root, "all", without) : pieces;  // an icon, with a number or not
  }
  // The elements of the same kind in it, those a person can see: of a row of a table, the rows of a table in one of its cells.
  // One in a table or a list that is there for the layout only is none, and what stands in a card that is pressed is another button.
  function innerOf(el, role, reads) {
    if (PRESSED.includes(role) && !role.startsWith("menuitem")) return [];
    const isLayout = (one) => {
      const of = one.hasAttribute("role") ? "" : { LI: "ul, ol", TR: "table", TD: "table" }[one.nodeName];
      const named = "[role=none], [role=presentation]" + (one.nodeName === "TD" ? ", [role=grid], [role=treegrid]" : "");  // there it is a `gridcell`
      return !!of && !!one.closest(of)?.matches(named);
    };
    // One whose content floats out of it has no height, and the driver takes it for hidden: what it says is the group's then.
    const hasBox = (one) => getComputedStyle(one).display === "contents" || (one.offsetWidth ?? 1) * (one.offsetHeight ?? 1) > 0;
    const inner = [...el.querySelectorAll(`[role="${role}"]${TAGS[role] ? `, :is(${TAGS[role]}):not([role])` : ""}`)].filter((one) => !isLayout(one));
    return reads === "all" ? inner : inner.filter((one) => isDrawn(one) && isSeen(one) && hasBox(one) && !one.closest("[aria-hidden=true]"));
  }
"""

_ENGINE_JS = f"""(() => {{
{_READ_JS}
  const flat = (text) => text.replace(/[\\u200b\\u00ad]/g, "").trim().replace(/\\s+/g, " ").toLowerCase();
  // A first look at all text there is, without how it is drawn: most rows of a list do not even have the words. It may only
  // leave out what `piecesOf` cannot find: each run of letters is looked for by itself, whatever stands between them.
  const allOf = (node) => [...node.childNodes].map((child) => child.nodeType === TEXT ? child.nodeValue : child.nodeType === ELEMENT ? allOf(child) : "").join("")
    + (isLabelled(node) ? node.value : node.nodeName === "OPTION" ? node.label : "") + (node.shadowRoot ? allOf(node.shadowRoot) : "");
  // As the `i` of a pattern has it, by the capitals: the two signs for "micro" have one. How a sigma is written depends on what follows.
  const bare = (text) => text.toUpperCase().toLowerCase().replace(/\\u03c2/g, "\\u03c3");
  const runs = (words) => bare(words).match(/[\\p{{L}}\\p{{N}}]+/gu) || [];
  function mayHold(el, words) {{
    const all = runs(allOf(el)).join("");
    return runs(words).every((run) => all.includes(run));
  }}
  function labelOf(el) {{
    const ids = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean);
    return el.getAttribute("aria-label") || ids.map((id) => el.getRootNode().getElementById?.(id)?.textContent || "").join(" ");
  }}
  // Whether an element in `root` says just `words`, with nothing glued to them where a person sees them (#400): "Room 1" is not in
  // "Room 1 B", nor in "Room 1" and "2" in one line. Words that are only the front of a longer line ("Milk" in "Milk 0 left") are not it.
  function areApart(root, words, reads, inner) {{
    const nodes = [], pieces = textOf(root, reads, inner, nodes), name = flat(words);
    return pieces.some((_, i) => {{
      let run = "";
      for (let j = i; j < pieces.length && flat(run).length < name.length; j++) {{
        run += pieces[j];
        if (flat(run) !== name) continue;
        const before = pieces.slice(0, i).join(""), after = pieces.slice(j + 1).join(""), held = nodes.slice(i, j + 1).filter(Boolean);
        if ((before && !/\\s$/.test(before) && !/^\\s/.test(run)) || (after && !/^\\s/.test(after) && !/\\s$/.test(run))) return false;
        let el = held[0].nodeType === ELEMENT ? held[0] : held[0].parentElement;
        while (el && !held.every((node) => el.contains(node))) el = el.parentElement;
        return !!el && flat(textOf(el, reads, inner, []).join("")) === name;
      }}
      return false;
    }});
  }}
  return {{
    queryAll(root, body) {{
      if (root.nodeType !== ELEMENT) return [];
      const {{ role, words, pattern, flags, reads, named, apart }} = JSON.parse(body);
      if (!named && !mayHold(root, words)) return [];
      if (apart) return areApart(root, words, reads, innerOf(root, role, reads)) ? [root] : [];
      const test = pattern === undefined ? (text) => flat(text).includes(flat(words)) : (text) => new RegExp(pattern, flags).test(text);
      // What is pressed is called by its tooltip too, which is there unseen until the mouse is over it.
      const says = (el) => test(piecesOf(el, role, reads).join("")) || (PRESSED.includes(role) && test(textOf(el, "laid out", []).join("")));
      if (!named && !says(root)) return [];
      const inner = innerOf(root, role, reads);
      if (!inner.length || (named && test(labelOf(root)))) return [root];
      // A group. Its own words are read with a space between them too: "Ann" and "Nice post" are two paragraphs.
      const isOwn = (el) => !inner.some((one) => one.contains(el));
      const labels = [...root.querySelectorAll("[alt], [aria-label], [title]")].filter(isOwn).flatMap((el) => ["alt", "aria-label", "title"].map((name) => el.getAttribute(name)));
      const values = [...root.querySelectorAll("input:not([type=password]), textarea")].filter(isOwn).map((el) => el.value);
      const own = piecesOf(root, role, reads, inner);
      if (test(own.join("")) || test([...own, ...labels, ...values].filter(Boolean).join(" "))) return [root];
      // With no words of its own but those of its controls it is as well a card whose fields are such elements: found as before.
      // A button or a link in a heading is the group's name.
      const controls = [...root.querySelectorAll("button, a[href], input, select, textarea, [role=button], [role=link], [role=checkbox], [role=switch]")]
        .filter((el) => isOwn(el) && !el.closest("h1, h2, h3, h4, h5, h6, [role=heading]"));
      if (!hasWord(piecesOf(root, role, reads, [...inner, ...controls]).join(""))) return [root];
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
  const all = [...found].map((el) => [el, innerOf(el, role, reads)]);
  return [...all.filter(([, inner]) => !inner.length), ...all.filter(([, inner]) => inner.length)].map(([el, inner]) => piecesOf(el, role, reads, inner));
}}"""

# For `evaluate`: what `innerText` gives, with the chosen option alone of a closed dropdown in the element, where `innerText`
# gives all it offers. Null when there is none in it. A sign stands where a block, a cell or an option begins or ends, and each
# run of them becomes what `innerText` has there: a line, a tab or a space.
TEXT_JS = f"""(root) => {{
{_READ_JS}
  const [OPTION, CELL, BLOCK] = ["\\u0001", "\\u0002", "\\u0003"];
  const holdsOne = (el) => [...el.querySelectorAll("select")].some(isClosed);
  if (!holdsOne(root)) return null;
  const CASED = {{
    uppercase: (text) => text.toUpperCase(), lowercase: (text) => text.toLowerCase(),
    capitalize: (text) => text.replace(/(^|[^\\p{{L}}\\p{{N}}'’])(\\p{{L}})/gu, (_, before, letter) => before + letter.toUpperCase()),
  }};
  const read = (el) => {{
    if (isClosed(el)) return isSeen(el) ? OPTION + [...el.selectedOptions].map((option) => option.label || option.textContent).join(" ") + OPTION : "";
    if (!holdsOne(el)) return el.innerText ?? [...el.querySelectorAll("text")].map((one) => one.textContent).join(" ");
    const cased = CASED[getComputedStyle(el).textTransform] || ((text) => text);
    return inSight(el).map((child) => {{
      if (child.nodeType === TEXT) return isSeen(el) ? cased(child.nodeValue.replace(/\\s+/g, " ")) : "";
      if (child.nodeType !== ELEMENT || !isDrawn(child)) return "";
      const how = getComputedStyle(child).display;
      const sign = how === "table-cell" ? CELL : child.nodeName === "BR" || !/^(inline|contents)/.test(how) ? BLOCK : "";
      return sign + read(child) + sign;
    }}).join("");
  }};
  const between = (signs) => signs.includes(BLOCK) ? "\\n" : signs.includes(CELL) ? "\\t" : " ";
  return read(root).replace(/ *[\\u0001-\\u0003][ \\u0001-\\u0003]*/g, between).trim();
}}"""

# For `evaluate`: the pieces of what a person sees in the element, without what the elements `without` say (#603).
LEFT_JS = f"""(root, without) => {{
{_READ_JS}
  return textOf(root, "seen", without);
}}"""

# What a person reads of an element; null when it says something and is not drawn: the browser gives all the words of such a
# one as its text (#565). Asked in one question, for the page may draw anew between two (#549, #556). An option of a closed
# dropdown is not drawn either, and is what a check names by itself.
SEEN_TEXT_JS = f"""(root) => {{
  if (root.innerText === undefined) throw new Error("Node is not an HTMLElement");
  const text = ({TEXT_JS})(root) ?? root.innerText;
  const drawn = getComputedStyle(root).display === "contents" || root.checkVisibility() || root.closest("option, optgroup, datalist");
  return drawn || !text.trim() ? text : null;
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


def apart(role: str, words: str) -> str:
    """For ``Locator.locator``, asked of elements of ``role``: each with an element that says just ``words``, apart from what stands beside it.

    Also where the page's code has no space there: a cell, a line or a box with a gap is one to a person (#400). Two texts in one
    line with nothing between them are one word, whatever elements they are in.
    """
    return f"{ENGINE}={json.dumps({'role': role, 'words': words, 'reads': 'seen', 'named': False, 'apart': True})}"


async def pieces(elements: Locator, role: str, *, reads: Reads = "seen") -> list[list[str]]:
    """What each of ``elements``, all of ``role``, says, in pieces: ``runner.py: _spelling`` reads a name over them (#313)."""
    return await elements.evaluate_all(_PIECES_JS, [role, reads])
