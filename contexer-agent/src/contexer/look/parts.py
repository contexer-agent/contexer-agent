"""What a page is made of, and what of it a change took away that was not on the list a person approved.

``contexer deslop`` in the app's own style takes the listed things out and leaves the rest as it is. A coding agent that is
told so may still set every heading in another font, paint the cards and delete the drawing in the hero: no check sees that,
no text is gone, and nothing on the page looks generated. So the parts of each page are read before and after
(``parts.js``, together with its texts: ``said.py``) and compared here.

What is compared is what a person would name first, and only what is large: the font of the headings and of the text, the
size of a heading that still says the same, the colour the page, its sections and its panels stand on, the corners of its
boxes, and its pictures.
What the list itself is about may change (:func:`_may_go`), and a colour or a font of it on every page: pages share a
stylesheet. What a page stands on is asked more closely (:func:`_of_its_ground`), because a page with nothing on the list has
nothing else that would show it. For a new look only the pictures are compared: that look may change all the rest, and a
drawing is content.

A see-through part counts as there, because pages fade things in; the texts are compared without that allowance. A frame is
not looked into.

The sentences are Contexer's: numbers, colours and the names of fonts it knows. What the page says is in ``seen``.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Any, Literal

from contexer.contract.restyle import Item, Today
from contexer.look.colour import delta_e, oklch, parse_hex, to_hex
from contexer.look.keep import worded
from contexer.look.models import Box, Element, Ground, Look, Looks, Parts, Picture
from contexer.look.rules import PURPLE_TINT_HUES, is_purple
from contexer.look.values import ANOTHER_FONT, font_key, font_name, px, written_font
from contexer.look.world import World

Kind = Literal["heading-font", "text-font", "heading-size", "page-ground", "ground", "corner", "picture"]

MOST_PARTS = 200  # headings, grounds and pictures of one page, each
MAX_WORDS, MAX_FONT, MAX_NAMED = 120, 60, 4  # characters of a heading and of a font's name, and things a note names
# Ours, all of them. A size that moves by less is a scale that was rounded, and a heading at 1.15 is still that heading.
MAX_RESIZED = 1.15
# Two colours closer than this are one to somebody who sees them one after the other (an eye tells 2.3 side by side).
SAME_GROUND = 3.0
MIN_GROUND = 40_000.0  # px²: a card of 250 x 160. Under it a coloured box is a label or a button
LEFT_OF_A_GROUND = 1 / 3  # a colour that keeps more of its area than this is still there
# px: 12 and 10 are one corner to somebody who sees them one after the other. More than a near-copy on the list is off (strays.py).
SAME_CORNER = 2.0
# A tint is white with a little purple in it. Without that it is about as light (oklch, 0 to 1): white, a cream, a pale grey.
AS_LIGHT = 0.15
_TINT_FROM = 0.85  # a purple this light is a tint: the ground of a page or a badge, and no purple to an eye
_LETTERS = 400  # of one text, as the script gives it

# A field is a property of the form it stands in, before the form's own: ``form.id`` is the field named "id", and a page may
# name one ``matches``. So an element is asked through the functions of the browser, never through itself.
DOM_JS = """
const borrowed = (owner, name) => {
  const { get, value } = Object.getOwnPropertyDescriptor(owner.prototype, name);
  return get ? (el) => get.call(el) : (el, ...given) => value.apply(el, given);
};
const dom = {
  tag: borrowed(Element, "localName"), attribute: borrowed(Element, "getAttribute"), classes: borrowed(Element, "classList"),
  box: borrowed(Element, "getBoundingClientRect"), visible: borrowed(Element, "checkVisibility"), shadow: borrowed(Element, "shadowRoot"),
  matches: borrowed(Element, "matches"), closest: borrowed(Element, "closest"), inside: borrowed(Element, "querySelectorAll"),
  parent: borrowed(Node, "parentElement"), root: borrowed(Node, "getRootNode"), text: borrowed(Node, "textContent"), kids: borrowed(Node, "childNodes"),
};"""

# What an item of the list is made of, as the facts name it: those elements may change what they stand on. Taking out a glow,
# an emoji or a move under the pointer changes no ground.
_STANDS_ON = {
    "gradient": "gradient",
    "purple-gradient": "gradient",
    "glass": "glass",
    "nested-cards": "nested-card",
    "feature-cards": "feature-card",
    "icon-tiles": "icon-tile",
    "eyebrow-pill": "eyebrow",
    "purple-accent": "filled-control",
}
# With these a box may lose its round corners: what was a card is a row now.
_CARDS = {"nested-cards": "nested-card", "feature-cards": "feature-card"}
_ICONS = frozenset({"icon-tiles", "feature-cards", "emoji-icons"})
_LARGEST_ICON = 96  # px


def in_the_dom(script: str) -> str:
    """A function of one argument that calls ``script``, itself a function, with ``dom`` (``DOM_JS``) in reach."""
    return f"((given) => {{{DOM_JS}\nreturn ({script})(given); }})"


@cache
def _script() -> str:
    return in_the_dom(files("contexer.look").joinpath("parts.js").read_text(encoding="utf-8"))


async def read_parts(world: World, mask: Callable[[str], str]) -> Parts:
    """The parts of the page that ``world`` is in. Every text of the page is masked, then cut."""
    given = (await world._evaluate(f"{_script()}({json.dumps([MOST_PARTS, _LETTERS])})", "")).get("value") or {}

    def text(value: str, most: int) -> str:
        if len(value) >= _LETTERS:  # the script cut it, and its last word may be half a secret
            value = value.rpartition(" ")[0]
        return mask(value).strip()[:most].strip()

    def element(one: dict[str, Any]) -> dict[str, Any]:
        return {**{key: text(one[key], 60) for key in ("tag", "role", "name", "id")}, "classes": [cut for name in one["classes"] if (cut := text(name, 40))]}

    for part in ("grounds", "low", "boxes", "pictures"):
        for one in given.get(part, []):
            one["element"] = element(one["element"])
    for heading in given.get("headings", []):
        heading.update(words=text(heading["words"], MAX_WORDS), font=_font(heading["font"], text))
    return Parts.model_validate({**given, "text_font": _font(given.get("text_font", ""), text)})


def _font(stack: str, text: Callable[[str, int], str]) -> str:
    return text(written_font(stack), MAX_FONT)


# -- before and after ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """One thing that is not as it was, over all pages, and that nobody approved."""

    kind: Kind
    said: str  # our own words
    seen: str  # the pages and what they name: page text, masked
    paths: tuple[str, ...] = ()
    decides: bool = False  # the page has lost what it is recognised by: for a person, not a note
    unsure: bool = False  # it may have gone with what was approved to go: said, and not asked back


@dataclass
class _On:
    """What changed on one page: by what is the same news on another page, the things it is about."""

    found: dict[tuple[str, ...], list[str]] = field(default_factory=dict)
    fonts: list[tuple[str, str]] = field(default_factory=list)  # of the headings that are set in another one: before and after
    sizes: list[tuple[float, float]] = field(default_factory=list)  # of those that were resized

    def add(self, *news: str, about: Iterable[str]) -> None:
        self.found.setdefault(news, []).extend(about)

    def __len__(self) -> int:
        return sum(max(len(about), 1) for about in self.found.values())


def changed(before: Looks, after: Looks, remove: Sequence[Item], *, own: bool) -> list[Change]:
    """What the pages of ``before`` had and those of ``after`` have not, but for what ``remove`` is about.

    ``own``: the app was to keep its look. Otherwise only pictures are missed. A page that was read more than once
    afterwards counts by its best reading: something that came late is not gone. One nobody read again says nothing.
    """
    pages: dict[str, _On] = {}
    weights: Counter[bool] = Counter()  # px of the headings that say the same as before, by whether their font changed
    read: dict[str, tuple[Look, Parts, list[Parts]]] = {}
    for look in before.looks:
        readings = [again.parts for again in after.looks if again.path == look.path and again.as_opened and again.parts is not None]
        if look.as_opened and look.parts is not None and readings:
            read.setdefault(look.path, (look, look.parts, readings))
    # From which ground to which the pages came whose own purple was to go, and what stands on them.
    moved = [way for path, (_, was, readings) in read.items() for now in readings for way in _ways(was, now) if way[1] and _its_own(path, way[0], remove)]
    for look, was, readings in read.values():
        compared = [_on_page(look, was, now, remove, moved, own=own) for now in readings]
        pages[look.path], weighed = min(compared, key=lambda one: len(one[0]))
        weights += weighed
    decides = weights[True] >= weights[False]
    news = dict.fromkeys(news for on in pages.values() for news in on.found)
    return [_said(one, pages, decides=decides) for one in sorted(news, key=lambda one: _ORDER.index(one[0]))]


_ORDER: tuple[str, ...] = ("page-ground", "heading-font", "picture", "ground", "corner", "text-font", "heading-size")


def _on_page(
    look: Look, was: Parts, now: Parts, listed: Sequence[Item], moved: Sequence[tuple[str, str]], *, own: bool
) -> tuple[_On, Counter[bool]]:
    on, weights = _On(), Counter[bool]()
    icons = any(item.rule in _ICONS for item in listed if item.path == look.path)
    gone = [one for one in _without(was.pictures, now.pictures) if not (icons and max(one.width, one.height) <= _LARGEST_ICON)]
    if gone:
        on.add("picture", about=[one.element.describe() for one in gone])
    if not own:
        return on, weights
    left = {}
    for heading in now.headings:
        left.setdefault(worded(heading.words), []).append(heading)
    for heading in was.headings:
        again = left.get(worded(heading.words))
        if not again:
            continue  # its words are gone, and the texts say so
        found = again.pop(0)
        other = not _one_font(heading.font, found.font) and not _font_listed(heading.font, listed)
        weights[other] += round(heading.size)
        if other:
            on.add("heading-font", about=[heading.words])
            on.fonts.append((font_name(heading.font), font_name(found.font)))
        if heading.size and found.size and max(heading.size, found.size) > MAX_RESIZED * min(heading.size, found.size):
            on.add("heading-size", about=[heading.words])
            on.sizes.append((heading.size, found.size))
    if was.text_font and now.text_font and not _one_font(was.text_font, now.text_font) and not _font_listed(was.text_font, listed):
        on.add("text-font", font_name(was.text_font), font_name(now.text_font), about=[])
    # A page that has a gradient for its ground now is a new gradient, which any look at a change finds.
    if was.page and now.page and _apart(was.page, now.page) and (verdict := _of_its_ground(look.path, was.page, now.page, listed, moved)):
        on.add("page-ground", was.page, now.page, verdict, about=[])
    for (colour, kind, verdict), about in _grounds_gone(look, was, now, listed, moved).items():
        on.add("ground", kind, colour, verdict, about=about)
    for (corner, since), about in _corners_gone(look, was, now, listed).items():
        on.add("corner", corner, since, about=about)
    return on, weights


def _without(was: Sequence[Picture], now: Sequence[Picture]) -> list[Picture]:
    """The pictures that are not there any more: matched by their element first, then by a kind and a size that fit."""
    left, gone = list(now), []
    for same in (lambda one, other: one.kind == other.kind and _key(one.element) == _key(other.element), _fits):
        gone = []
        for one in was:
            found = next((other for other in left if same(one, other)), None)
            if found is None:
                gone.append(one)
            else:
                left.remove(found)
        was = gone
    return gone


def _fits(one: Picture, other: Picture) -> bool:
    """Whether ``other`` can be ``one`` in other markup: a drawing may be made of other things than before, a photograph may not."""
    alike = one.kind == other.kind or "drawn" in (one.kind, other.kind)
    return alike and all(a <= 2 * b and b <= 2 * a for a, b in ((one.width, other.width), (one.height, other.height)))


def _key(element: Element) -> tuple[str, ...]:
    return (element.tag, element.id, *element.classes)


def _grounds_gone(
    look: Look, was: Parts, now: Parts, listed: Sequence[Item], moved: Sequence[tuple[str, str]]
) -> dict[tuple[str, str, Literal["", "unsure"]], list[str]]:
    """The elements by the colour they stood on, their kind and whether nobody can say what took it away."""
    held: dict[tuple[str, str, Literal["", "unsure"]], list[Ground]] = {}
    for ground in was.grounds:
        if ground.behind and not _apart(ground.colour, ground.behind):
            continue  # nobody could see it
        # On a page that has nothing on the list a purple section may go as its page may.
        only_elsewhere = _colour_may_go(ground.colour, listed) and not _its_own(look.path, ground.colour, listed)
        if only_elsewhere and _of_its_ground(look.path, ground.colour, _became(ground, was, now), listed, moved):
            held.setdefault((ground.colour, ground.kind, "unsure"), []).append(ground)
        elif not _may_go(look, ground, listed):
            held.setdefault((ground.colour, ground.kind, ""), []).append(ground)
    gone = {}
    for (colour, kind, verdict), those in held.items():
        area = sum(one.area for one in those)
        # Rows that lost an icon are lower, and a card without the one around it may be as wide as the page: they have their colour.
        still = [one for one in (*now.grounds, *now.low) if not _apart(one.colour, colour)]
        kept = sum(one.area for one in still if one.kind == kind)
        names = {_dress(one.element) for one in those if one.element.classes}
        if area >= MIN_GROUND and kept < area * LEFT_OF_A_GROUND and not any(_dress(one.element) in names for one in still):
            gone[colour, kind, verdict] = list(dict.fromkeys(one.element.describe() for one in those))
    return gone


def _corners_gone(look: Look, was: Parts, now: Parts, listed: Sequence[Item]) -> dict[tuple[str, str], list[str]]:
    """The boxes that are there again with other corners, by those they had and those they have.

    Only such a box says anything. One that nobody finds again may be a line of a list now, as lower rows are, or have gone
    with its gradient: that its corners are gone too is no news, and "put it back" would undo what was approved.
    """
    cards = {_CARDS[item.rule] for item in listed if item.path == look.path and item.rule in _CARDS}
    may_go = {_dress(decor.element) for page in look.pages for decor in page.decor if decor.kind in cards}
    had, has = ({(_dress(box.element), box.corner) for box in some} for some in (was.boxes, now.boxes))
    news: dict[tuple[str, str], list[Box]] = {}
    for then, since in _pairs_of(was.boxes, now.boxes):
        gone = [box for box in then if not any(_one_corner(box, other) for other in since)]
        come = [box for box in since if not any(_one_corner(box, other) for other in then)]
        if not gone or not come:
            continue
        largest, new = max(gone, key=lambda box: box.area), max(come, key=lambda box: box.area)
        corner = new.corner
        if (_dress(new.element), corner) in had and (_dress(largest.element), largest.corner) in has:
            continue  # both kinds are as they were. Another card of the list is the highlighted one
        for box in gone:
            # A box and the one in it can say the same, and one of the two is left. It is the larger one that is there again.
            if _one_corner(box, largest) and not (corner == "0px" and _dress(box.element) in may_go):
                news.setdefault((box.corner, corner), []).append(box)
    return {
        corners: list(dict.fromkeys(box.element.describe() for box in boxes))
        for corners, boxes in news.items()
        if sum(box.area for box in boxes) >= MIN_GROUND
    }


def _pairs_of(was: Sequence[Box], now: Sequence[Box]) -> list[tuple[list[Box], list[Box]]]:
    """The boxes of two readings that are the same ones: by what they say, and the rest by their tag and classes."""
    pairs: list[tuple[list[Box], list[Box]]] = []
    for name in (lambda box: box.says, lambda box: _dress(box.element)):
        groups: dict[Any, tuple[list[Box], list[Box]]] = {}
        for side, boxes in enumerate((was, now)):
            for box in boxes:
                if name(box):
                    groups.setdefault(name(box), ([], []))[side].append(box)
        found = [group for group in groups.values() if all(group)]
        pairs += found
        taken = {id(box) for group in found for some in group for box in some}
        was, now = ([box for box in some if id(box) not in taken] for some in (was, now))
    return pairs


def _dress(element: Element) -> tuple[str, ...]:
    """What an element is told by without its id: one of nine cards has one, and a library makes up another each time."""
    return (element.tag, *element.classes)


def _one_corner(one: Box, other: Box) -> bool:
    return one.corner == other.corner or (one.round and other.round) or abs(one.radius - other.radius) <= SAME_CORNER


def _ways(was: Parts, now: Parts) -> list[tuple[str, str]]:
    """What a page and all on it stood on, and what since."""
    return [(was.page, now.page), *((ground.colour, _became(ground, was, now)) for ground in was.grounds)]


def _became(ground: Ground, was: Parts, now: Parts) -> str:
    """What is there now: the colour of the same element, or one the page had not, under whatever name. Else the page shows."""
    alike = [one for one in now.grounds if one.kind == ground.kind]
    same = [one for one in alike if _key(one.element) == _key(ground.element)]
    news = [one for one in alike if all(_apart(one.colour, other.colour) for other in was.grounds)]
    return next((one.colour for one in (*same, *news)), now.page)


def _may_go(look: Look, ground: Ground, listed: Sequence[Item]) -> bool:
    """Whether the list is about this ground: by its colour, or because one of the elements of its page to change stands on it."""
    if _colour_may_go(ground.colour, listed):
        return True
    here = [item for item in listed if item.path == look.path]
    if ground.nested and any(item.rule == "nested-cards" for item in here):
        return True
    kinds = {_STANDS_ON[item.rule] for item in here if item.rule in _STANDS_ON}
    return any(decor.kind in kinds and _key(decor.element) == _key(ground.element) for page in look.pages for decor in page.decor)


def _colour_may_go(colour: str, listed: Sequence[Item]) -> bool:
    if any(item.rule == "new-colour" and colour in item.said for item in listed):  # a near-copy of a colour the app uses more
        return True
    channels = parse_hex(colour) or (0, 0, 0)
    lightness, strength, hue = oklch(channels)
    tint = lightness >= _TINT_FROM and strength >= 0.01 and PURPLE_TINT_HUES[0] <= hue <= PURPLE_TINT_HUES[1]
    return (tint or is_purple(channels)) and any(item.rule.startswith("purple-") for item in listed)


def _its_own(path: str, colour: str, listed: Sequence[Item]) -> bool:
    """Whether the list is about this colour on this very page."""
    return _colour_may_go(colour, [item for item in listed if item.path == path])


def _of_its_ground(path: str, was: str, now: str, listed: Sequence[Item], moved: Sequence[tuple[str, str]]) -> Literal["", "unsure", "lost"]:
    """Whether a page may stand on another colour: '' for yes, and "unsure" when nobody can say what took the old one away.

    A lilac ground may go with the purple of its own page, and with that of another one when both stood on it and stand on the
    same now: that is one stylesheet. It may not become something else on the way: a lilac page that is black now has not lost
    its purple, it has another look.
    """
    if not _colour_may_go(was, listed):
        return "lost"
    light_then, light_now = (oklch(parse_hex(colour) or (0, 0, 0))[0] for colour in (was, now))
    another = light_then >= _TINT_FROM and light_then - light_now > AS_LIGHT
    if _its_own(path, was, listed):
        return "unsure" if another else ""
    if another:
        return "lost"
    return "" if any(not _apart(was, then) and not _apart(now, since) for then, since in moved) else "unsure"


def _apart(one: str, other: str) -> bool:
    return delta_e(parse_hex(one) or (0, 0, 0), parse_hex(other) or (0, 0, 0)) >= SAME_GROUND


def _one_font(one: str, other: str) -> bool:
    """The same font, or two names of what a system has for its own: a stack names several, and which is there depends on the machine."""
    return one.casefold() == other.casefold() or font_key(one) == font_key(other) == "sans"


def _font_listed(font: str, listed: Sequence[Item]) -> bool:
    return any(item.rule == "new-font" and font_name(font) in item.said for item in listed)


_UNSURE = ", and nobody can say whether that went with what was on the list"
_PLACES = {"section": "sections as wide as the page", "panel": "panels and cards"}


def _said(news: tuple[str, ...], pages: dict[str, _On], *, decides: bool) -> Change:
    kind, *values = news
    # The start page often has two addresses. The same things on both are said, and counted, once.
    places: dict[tuple[str, ...], list[str]] = {}
    for path, on in pages.items():
        if news in on.found:
            places.setdefault(tuple(on.found[news]), []).append(path)
    seen = "; ".join(", ".join(paths) + (f": {_few(about)}" if about else "") for about, paths in places.items())
    many = sum(map(len, places))
    if kind == "heading-font":
        [((was, now), _)] = Counter(pair for on in pages.values() for pair in on.fonts).most_common(1)
        said = f"{_headings(many, 'font')}: it was {_named(was)} and is {_named(now)} now"
    elif kind == "text-font":
        said = f"The text was set in {_named(values[0])} and is set in {_named(values[1])} now"
    elif kind == "heading-size":
        was, now = max((size for on in pages.values() for size in on.sizes), key=lambda size: max(size) / min(size))
        said = f"{_headings(many, 'size')}: {'the most changed one' if many > 1 else 'it'} had {was:g}px and has {now:g}px now"
    elif kind == "page-ground":
        said = f"The page stood on {values[0]} and stands on {values[1]} now"
        said += _UNSURE if values[2] == "unsure" else ""
    elif kind == "ground":
        said = f"The {_PLACES[values[0]]} that stood on {values[1]} do not any more"
        said += _UNSURE if values[2] else ""
    elif kind == "corner":
        was, now = values
        said = f"Boxes that had {_corners(was)} have {_corners(now)} now"
    else:
        said = f"{'A picture or drawing' if many == 1 else f'{many} pictures or drawings'} that {_was(many)} on the page {_is(many)} gone"
    paths = tuple(path for path, on in pages.items() if news in on.found)
    unsure = values[2:] == ["unsure"]
    decides = (kind == "page-ground" and not unsure) or (kind == "heading-font" and decides)
    return Change(kind, f"{said}.", seen, paths, decides=decides, unsure=unsure)  # type: ignore[arg-type]


def _named(font: str) -> str:
    return "a font of the project's own" if font == ANOTHER_FONT else font


def _corners(corner: str) -> str:
    return {"0px": "square corners", "pill": "fully round corners"}.get(corner, f"corners of {corner}")


def _few(about: Sequence[str]) -> str:
    more = len(about) - MAX_NAMED
    return ", ".join(about[:MAX_NAMED]) + (f" and {more} more" if more > 0 else "")


def _headings(many: int, what: str) -> str:
    return f"1 heading has another {what} than before" if many == 1 else f"{many} headings have another {what} than before"


def _was(many: int) -> str:
    return "was" if many == 1 else "were"


def _is(many: int) -> str:
    return "is" if many == 1 else "are"

# -- one page, read twice -----------------------------------------------------------------------------------------


def steady(parts: Parts, first: Parts) -> Parts:
    """``parts`` without what an earlier reading of the same page did not have: a change cannot have taken it away."""
    said = {(worded(one.words), one.font, one.size) for one in first.headings}
    late = _without(parts.pictures, first.pictures)
    stood = {(one.colour, one.kind) for one in first.grounds}
    cornered = {(one.corner, name) for one in first.boxes for name in (one.says, _dress(one.element)) if name}
    return parts.model_copy(
        update={
            "headings": [one for one in parts.headings if (worded(one.words), one.font, one.size) in said],
            "pictures": [one for one in parts.pictures if one not in late],
            "grounds": [one for one in parts.grounds if (one.colour, one.kind) in stood],
            "boxes": [one for one in parts.boxes if {(one.corner, one.says), (one.corner, _dress(one.element))} & cornered],
            "page": parts.page if parts.page == first.page else "",
            "text_font": parts.text_font if parts.text_font == first.text_font else "",
        }
    )


# -- the values of today ------------------------------------------------------------------------------------------


def values_of_today(
    looks: Looks, remove: Sequence[Item] = (), texts: Sequence[str] = (), accents: Sequence[str] = (), corners: Sequence[str] = ()
) -> Today:
    """What the pages have by role, without what the list takes away: what a replacement is taken from.

    ``texts`` and ``accents`` are colours ``strays.py: style_values`` found, and ``corners`` too. The rest is told by the elements themselves. ``PageFacts.used`` keeps for each value how often it is used and one element: the white of
    a page's cards is noted there as the colour of the words on its buttons, and the font of its headings as that of its name.
    """
    fonts, letters, sizes, pages = Counter[str](), Counter[str](), Counter[int](), Counter[str]()
    grounds: dict[str, Counter[str]] = {"panel": Counter(), "section": Counter()}
    for look in looks.looks:
        if look.parts is None or look.missing:
            continue
        for heading in look.parts.headings:
            if not _font_listed(heading.font, remove):
                fonts[font_name(heading.font)] += round(heading.size)
            sizes[round(heading.size)] += 1
        letters[font_name(look.parts.text_font)] += 1 if look.parts.text_font else 0
        pages[look.parts.page] += 1 if look.parts.page and not _colour_may_go(look.parts.page, remove) else 0
        for ground in look.parts.grounds:
            if not _may_go(look, ground, remove):
                grounds[ground.kind][ground.colour] += round(ground.area)
    return Today(
        heading_font=_first(fonts),
        text_font=_first(letters),
        heading_sizes=sorted((size for size, _ in sizes.most_common(6)), reverse=True),
        page=_first(pages),
        panels=[colour for colour, area in grounds["panel"].most_common(3) if area >= MIN_GROUND],
        sections=[colour for colour, area in grounds["section"].most_common(3) if area >= MIN_GROUND],
        texts=[to_hex(colour) for one in texts if (colour := parse_hex(one))][:3],
        accents=[to_hex(colour) for one in accents if (colour := parse_hex(one))][:2],
        corners=list(dict.fromkeys(said for one in corners if (said := _corner(one))))[:6],
        dark=any(page.scheme == "dark" for look in looks.looks for page in look.pages if not look.missing),
        night=night if (night := page_ground(looks, "dark")) and not _colour_may_go(night, remove) else "",
    )


def _corner(value: str) -> str:
    size = px(value)
    return f"{round(size, 1):g}px" if size is not None and 0 <= size < 1000 else value if value == "pill" else ""


def page_ground(looks: Looks | None, scheme: str) -> str:
    """The background of the page itself, on most pages; '' where it was not measured."""
    found = Counter(
        used.value
        for look in (looks.looks if looks else ())
        for page in look.pages
        if page.scheme == scheme and not look.missing
        for used in page.used
        if used.prop == "colour" and used.role == "surface" and used.element.tag in ("body", "html")
    )
    return found.most_common(1)[0][0] if found else ""


def _first(found: Counter[str]) -> str:
    best = next((name for name, times in found.most_common(1) if times), "")
    return "" if best == ANOTHER_FONT else best  # only the project can name it
