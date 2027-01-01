"""Which item a check means when the same name is in two lists: the one ``under`` a heading (#350).

``{"role": "listitem", "name": "Atorvastatin 20 mg", "under": "Current medicines"}``. A page shows today's doses and
the current medicines, each with that name, and a scope that matches two elements is refused. The heading a person
reads above the list tells them apart.

An item is under the last heading above it, and nothing is guessed when the page does not say so:

* one heading on the page says exactly that. Of two, none is chosen; a hidden one counts as the second;
* it is the last heading before the item, whatever its level. Headings inside other items are those items' own;
* both are in the same section (``_BLOCK``), and the item is not inside another item of it;
* no other text stands between the heading and the item, outside other items and outside the heading's own block. It may
  be the title of another list, written as no heading: when the list of "Current medicines" is empty and not drawn, the
  next list on the page is not that one. A line of description there cannot be told from such a title. Let pass are, before the
  first item after the heading (#612), one sentence that counts (``_COUNTS``: "37 symptoms logged in the last 7 days.") and the label
  of a field ("Show only open" above the list it filters);
* the heading's own block has no other heading: a row of two headings over two columns tells nothing of either;
* no table row before the item titles a group: a row of one cell across several columns;
* on the screen, no other heading stands above the item where this one does not (``OTHER_ABOVE``): in a grid of two
  headings and then their two lists, the last heading before the first list is the second one, and not its title.

What it cannot see: a list that is not drawn where such a count or a field stands, and the next list follows with no title, or with such a one; a title that is itself an item (an ``<li>`` that says "Stopped", a table row whose one cell spans
nothing), that is only an ``aria-label`` of the list, or that is plain text in the heading's own block. Nor, in a grid
of two titles and then their two lists, a first title that is no heading: the first list is read under the second.

Written as XPath, so the answer is read from the page again each time the item is looked for. An index or a node kept
from before would be another row after a re-sort. What is in sight is asked by the runner.
"""

from __future__ import annotations

# The roles an ``under`` can be given for: the elements of a list, a table or a feed.
ITEM_ROLES = ("listitem", "row", "article")
# No role of a page: the item of a list whatever its role, one of these or plain blocks (``anyitem.py``, #437). Only in a ``within``.
ITEM = "item"
ITEMS = (*ITEM_ROLES, ITEM)
# How many items may lie around a heading and its list: a card written as an <article> is one. Deeper is not looked at.
_MAX_DEPTH = 1


def _any(tags: str, roles: str) -> str:
    return " or ".join([f"self::{tag}" for tag in tags.split()] + [f"@role='{role}'" for role in roles.split()])


_ITEM = _any("li tr article", " ".join(ITEM_ROLES))
_BLOCK = f"{_ITEM} or " + _any(
    "section aside nav main dialog details fieldset", "region complementary navigation main dialog alertdialog tabpanel"
)
_HEADING = "((self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6) and not(@role)) or @role='heading'"
# Text that is no title: what a field offers, what the app says while it works, and what is not text of the page. An
# element that holds items is none of these: a whole page may be written as a live region.
_NO_TITLE = _any("select textarea script style noscript template title", "status alert") + " or @aria-live"
_SAID = "normalize-space(translate(., '\u00a0', ' '))"
_IN_SMALL = f"concat(' ', translate({_SAID}, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ\u2019', \"abcdefghijklmnopqrstuvwxyz'\"))"
# A paragraph that begins with how many there are, and ends as a sentence does: "37 symptoms logged in the last 7 days." Any other may
# be the title of another list, or say in any language that there is nothing: then the next list is not the heading's.
_COUNTS = (
    f"self::p[contains('123456789', substring({_SAID}, 1, 1)) and contains({_SAID}, ' ')"
    f" and translate(substring-before({_SAID}, ' '), '0123456789,.', '')=''"
    f" and contains('.!?', substring({_SAID}, string-length({_SAID})))"
    + "".join(f' and not(contains({_IN_SMALL}, "{word}"))' for word in (" no ", " none", " nothing", " not ", "n't ", " empty", " yet"))
    + "]"
)
# The label of a field that is there, a filter above its list. Not of a radio button, which may be a tab.
_FIELD = (
    "(self::input[not(@type='hidden' or @type='radio')] or self::select or self::textarea"
    " or @role='checkbox' or @role='switch' or @role='combobox') and not(@hidden)"
)
_OF_A_FIELD = f"self::label[.//*[{_FIELD}] or id(@for)[{_FIELD}]]"
# Every item inside the one the search starts from.
INNER_ITEMS = f".//*[{_ITEM}]"
# The last heading before the item the search starts from, by the same rule as below: one inside another item is not it.
LAST_HEADING = " | ".join(
    f"self::*[count(ancestor::*[{_ITEM}])={depth}]/preceding::*[{_HEADING}][count(ancestor::*[{_ITEM}])={depth}][1]"
    for depth in range(_MAX_DEPTH + 1)
)
# A row before the item, in its part of the table or an earlier one, that is one cell across several columns.
_TITLE_ROW = "(preceding-sibling::tr | ../preceding-sibling::*[self::tbody or self::thead]/tr)[count(*)=1 and */@colspan > 1]"


# Called on what a locator of one item finds, with the XPath of the heading it was given to. An item that is gone by then
# is none, and is looked for again as any other. True when that heading is not in line with the item on the screen, above
# it or below, and another one is: above the item or in the same row as ours (a list can lie partly under a heading that
# sticks to the top), and no further up than ours. A heading beside its list has none like that above the list. One inside
# this item or another, hidden, or on the page behind the item's dialog is not asked. An item without a box is where its content is.
OTHER_ABOVE = f"""(found, ours) => found.some((item) => {{
  const title = document.evaluate(ours, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
  if (!title) return false;
  const content = document.createRange();
  content.selectNodeContents(item);
  const box = (getComputedStyle(item).display === "contents" ? content : item).getBoundingClientRect();
  const own = title.getBoundingClientRect();
  const inLine = (rect) => rect.width > 0 && rect.height > 0 && rect.left < box.right - 1 && rect.right > box.left + 1;
  if (inLine(own)) return false;
  const items = "li, tr, article, {', '.join(f'[role={role}]' for role in ITEM_ROLES)}";
  const dialog = item.closest("dialog, [role=dialog], [role=alertdialog]") || document;
  return [...dialog.querySelectorAll("h1, h2, h3, h4, h5, h6, [role=heading]")].some((other) => {{
    const rect = other.getBoundingClientRect(), holder = other.closest(items);
    return other !== title && inLine(rect) && rect.bottom > own.top + 1 && (rect.bottom <= box.top + 1 || rect.top < own.bottom - 1)
      && getComputedStyle(other).visibility === "visible" && (!holder || (holder !== item && holder.contains(item)));
  }});
}})"""


def same_kind(one: str | None, other: str | None) -> bool:
    """Whether two roles can be of one list: the same, or one is ``item``, which stands for each that an item has."""
    return one == other or (ITEM in (one, other) and one in ITEMS and other in ITEMS)


def _literal(text: str) -> str:
    """``text`` as a string of XPath, which has no way to escape a quote."""
    if "'" not in text:
        return f"'{text}'"
    if '"' not in text:
        return f'"{text}"'
    return "concat(" + ", \"'\", ".join(f"'{part}'" for part in text.split("'")) + ")"


def _said(what: str) -> str:
    """``what`` with its spaces as a person sees them: XPath does not count a no-break space as one."""
    return f"normalize-space(translate({what}, '\u00a0', ' '))"


def _named(heading: str) -> str:
    """The predicates of an element that is a heading and says exactly ``heading``."""
    wanted = _literal(" ".join(heading.split()))
    return f"[{_HEADING}][{_said('.')}={wanted} or {_said('@aria-label')}={wanted}]"


def said_under(heading: str) -> str:
    """Keeps the texts that come after ``heading`` and before the next one, but for what a control, a message or a choice says."""
    return f"self::*[not(ancestor-or-self::*[self::a or self::button or {_NO_TITLE}])][preceding::*[{_HEADING}][1]{_named(heading)}]"


def heading_xpath(heading: str) -> str:
    """Every heading that says exactly ``heading``, in sight or not."""
    return f"//*{_named(heading)}"


def item_xpath(heading: str, *, titled: bool = True) -> str:
    """Keeps, of the items found by their name, those under ``heading``.

    ``titled=False`` leaves out what stands between them, to say that this is the rule that failed.
    """
    named = _named(heading)
    one = f"//*{named}"
    own_block = f"ancestor::*[.//*{named}][1]/*[descendant-or-self::*{named}]"  # the heading and what is drawn with it
    ways: list[str] = []
    for depth in range(_MAX_DEPTH + 1):
        beside = f"[count(ancestor::*[{_ITEM}])={depth}]"  # in no item that the heading is not in too
        text = f"following::text()[{_said('.')}]{beside}[not(ancestor::*[{_NO_TITLE}][not(.//*[{_ITEM}])])]"
        rules = [f"count(ancestor::*[{_ITEM}])={depth}", f"preceding::*[{_HEADING}]{beside}[1]{named}"]
        if titled:
            # What follows the heading's own block, up to the item: as much as follows the item.
            # Of it, what is no title of a list is let pass up to the first item after the heading: after one, it may be the next title.
            first = f"count(preceding::*[{_ITEM}])=count({one}/preceding::*[{_ITEM}])"
            passed = f"{own_block}/following::*[{_COUNTS} or {_OF_A_FIELD}][{first}]/descendant::{text.removeprefix('following::')}"
            one_count = f"count({own_block}/following::*[{_COUNTS}][{first}])<2"  # the second may be the title of the next list
            rules.append(f"(count({own_block}/{text})=count({text}) or ({one_count} and count({own_block}/{text})=count({text})+count({passed})))")
            rules.append(f"count({own_block}/descendant-or-self::*[{_HEADING}])=1")
            rules.append(f"not({_TITLE_ROW})")
        ways.append(f"({' and '.join(rules)})")
    same_block = f"count(ancestor::*[{_BLOCK}])=count({one}/ancestor::*[{_BLOCK}])"
    in_block = f"(not(ancestor::*[{_BLOCK}]) or ancestor::*[{_BLOCK}][1]//*{named})"
    return f"self::*[count({one})=1 and {same_block} and {in_block} and ({' or '.join(ways)})]"
