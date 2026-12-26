"""Which decorations of a page are the ones generated pages are known for.

``facts.js`` reports every gradient, shadow and stripe as numbers and has no opinion. The opinion is here, one named
number for each threshold. Most were measured by others on real sites: Impeccable (Apache-2.0) and slop-detect (MIT).
A signal says that the page has the thing. Whether that is worth a word is for ``compare.py``: an app that had it
before is left alone, and only a person who asks what looks generated in it (``absolute``) hears of all.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

from contexer.look.colour import RGB, chroma, delta_e, oklch, to_hex
from contexer.look.models import RGBA, Decor, Element, PageFacts
from contexer.look.values import Layer

# Ours, between the last blue and the first indigo of 47 well-known colours: Open Color's #91a7ff is at 272.3 degrees and
# Discord's #5865f2 at 273.9. With slop-detect's 268, a light blue button (#7c9cff) of the benchmark was "indigo".
PURPLE_HUES = (273.0, 310.0)
# Its lightest tints lie a little lower (Tailwind's indigo-50 is at 272.3), and the tints of blue far away (blue-50: 254.6).
PURPLE_TINT_HUES = (268.0, 310.0)
PURPLE_CHROMA = 0.1
# Impeccable: a stop fainter than this paints nothing anybody sees.
MIN_STOP_ALPHA = 0.15
# Impeccable, RAMP_MIN_CHANNEL_DELTA: two stops closer than this in every channel are one colour.
MIN_CHANNEL_STEP = 12
# Impeccable: 16 x 16 px. Under it a gradient is a hairline or a dot.
MIN_GRADIENT_AREA = 256.0
# Ours. The greys of a skeleton (#eee to #ddd) are 6 apart, and a gradient a person would name is well over 10.
VISIBLE_STEP = 10.0
# Ours, for shadows and stripes: the most tinted grey in common use, Tailwind's slate, reaches 0.046.
COLOURED = 0.05
# Impeccable, GLOW_MIN_STRENGTH_PX: how far the light reaches past the box, times how strong it is.
MIN_GLOW_PX = 3.0
# Ours: moved by more than a third of its blur, a coloured shadow is cast to one side and reads as one.
MAX_GLOW_OFFSET = 1 / 3
# design-slop-cop and slop-detect: a 1 px line is a border.
MIN_STRIPE_PX = 2.0
# slop-detect: a panel under 0.8 lets the page through, and one of them is a sticky header.
MAX_GLASS_ALPHA = 0.8
MIN_GLASS = 2
# slop-detect: three alike are a pattern, two are not.
MIN_ALIKE = 3
# Impeccable: a card in a card in a card, or as many as three cards in cards.
DEEP_CARDS = 3
MIN_NESTED = 3
# design-slop-cop: a control is filled when its background is at least half opaque. An outline or a wash is no accent.
FILLED_ALPHA = 0.5
# Ours, as for a gradient's stops: purple is the accent when half of the coloured buttons have it. Among the seven
# colours of a calendar it is one of seven. Both design-slop-cop and slop-detect say it of one button already.
PURPLE_SHARE = 0.5
# Impeccable, HERO_PILL_MIN_HEADING_PX: a heading under it is the title of a page of an app, and a pill there says its state.
MIN_HEADLINE_PX = 32.0
# Ours. Two words over a headline are as likely a state ("In progress") as a slogan, and three the kind of thing it is over
# an article ("Food and drink"), unless they say since when.
MIN_SLOGAN_WORDS = 4
# Tailwind's smallest step up (-translate-y-0.5). A px is how a button is pressed.
MIN_LIFT_PX = 2.0
# slop-detect: a card is at least 150 x 80 px. What is smaller is a chip or a button.
MIN_CARD_AREA = 12_000.0

# A stripe with a job: a quotation, a message, or the mark of where one is in a menu.
_STRIPED_TAGS = frozenset({"blockquote", "nav"})
_STRIPED_ROLES = frozenset({"alert", "status", "tab", "tablist", "navigation", "menuitem", "note", "blockquote"})
_STRIPED_CLASSES = frozenset({"nav", "navbar", "navigation", "tab", "tabs", "menu", "sidebar", "blockquote", "active", "current", "selected"})
_CLASS_WORDS = re.compile(r"[A-Z]?[a-z]+")

# A card with a job: somebody opens it or picks it. What an app lists is no feature card for `facts.js` already.
_USED_TAGS = frozenset({"a", "button", "label", "option", "summary"})
_USED_ROLES = frozenset({"link", "button", "radio", "checkbox", "option", "tab", "menuitem", "menuitemradio", "menuitemcheckbox", "slider", "treeitem"})
_PICTURES = frozenset({"img", "picture", "video", "svg", "canvas"})
# A pill with a job: it leads somewhere, or says how things are.
_PILL_TAGS = frozenset({"a", "button", "time", "label", "input", "select", "summary"})
_PILL_ROLES = frozenset({"link", "button", "status", "alert", "timer", "tab", "navigation"})
# slop-detect: the words of an announcement, and the signs in front of one. Text of the page is only sorted here, never said.
_ANNOUNCES = re.compile(
    r"\b(?:new|beta|now (?:in|live|open|available)|introducing|announcing|launch(?:ing|ed)|just (?:shipped|launched|landed|dropped)"
    r"|coming soon|early access|what['\u2019]?s new|powered by)\b|[\u2728\u26a1\u2b50\U0001f680\U0001f389\U0001f525\U0001f31f\U0001f4ab]",
    re.IGNORECASE,
)
_A_PATH = re.compile(r"\s[/\u203a\u00bb>]\s")  # Docs / Guides
_ITS_AGE = re.compile(r"\b(?:est(?:ablished|\.)?|since|founded)(?: in)? (?:1[89]|20)\d\d\b", re.IGNORECASE)  # a year that is part of the slogan


@dataclass(frozen=True)
class Signal:
    """One element that has such a decoration."""

    rule: str
    element: Element
    detail: str = ""  # its numbers and colours, as `decoration_said` puts them behind the rule's words
    colours: tuple[RGB, ...] = ()
    size: float = 0.0  # which of several to speak of: the largest
    area: float = 0.0  # of the element, in px²
    alike: int = 0  # how many of its kind stand together; 0 where that says nothing


def signals(facts: PageFacts) -> list[Signal]:
    """Every signal of one page at one width, by kind and in the order the page has them."""
    kinds = _by_kind(facts)
    found = list(_every(kinds))
    many = Counter(signal.rule for signal in found)
    deep = any(signal.size >= DEEP_CARDS for signal in found if signal.rule == "nested-cards")
    a_pattern = {
        "purple-accent": many["purple-accent"] >= PURPLE_SHARE * sum(1 for _ in _coloured_controls(kinds)),
        "glass": many["glass"] >= MIN_GLASS,
        "nested-cards": deep or many["nested-cards"] >= MIN_NESTED,
    }
    return [signal for signal in found if a_pattern.get(signal.rule, True) and (not signal.alike or signal.alike >= MIN_ALIKE)]


def every_signal(facts: PageFacts) -> list[Signal]:
    """The same however few there are: one tile is no pattern, and of nine that were to go it is one that is left."""
    return list(_every(_by_kind(facts)))


def styles(facts: PageFacts) -> dict[str, float]:
    """What the page has at all, with the largest area of it: one glass header is no signal, and the app's style all the same."""
    found: dict[str, float] = {}
    for signal in every_signal(facts):
        found[signal.rule] = max(signal.area, found.get(signal.rule, 0.0))
    return found


_Kinds = dict[str, list[Decor]]


def _by_kind(facts: PageFacts) -> _Kinds:
    kinds: _Kinds = {}
    for decor in facts.decor:
        kinds.setdefault(decor.kind, []).append(decor)
    return kinds


def _every(kinds: _Kinds) -> Iterator[Signal]:
    yield from _painted(kinds)
    yield from _purple(kinds)
    yield from _eyebrows(kinds)
    yield from _glass(kinds)
    yield from _alike(kinds)
    yield from _nested(kinds)


def _painted(kinds: _Kinds) -> Iterator[Signal]:
    for kind, judge in (("gradient", _gradient), ("shadow", _glow), ("stripe", _stripe)):
        yield from (signal for signal in map(judge, kinds.get(kind, [])) if signal)


def _glass(kinds: _Kinds) -> Iterator[Signal]:
    return (Signal("glass", d.element, size=d.area, area=d.area) for d in kinds.get("glass", []) if d.blur > 0 and d.alpha < MAX_GLASS_ALPHA)


def _coloured_controls(kinds: _Kinds) -> Iterator[tuple[Decor, RGBA]]:
    """The controls that are filled with a colour, each with it. One with a gradient is spoken of for that."""
    painted = {same(decor.element) for decor in kinds.get("gradient", []) if _gradient(decor)}
    for decor in kinds.get("filled-control", []):
        fill = decor.colour
        if fill and fill[3] >= FILLED_ALPHA and chroma(fill) >= COLOURED and same(decor.element) not in painted:
            yield decor, fill


def _purple(kinds: _Kinds) -> Iterator[Signal]:
    for decor, (red, green, blue, alpha) in _coloured_controls(kinds):
        if is_purple((red, green, blue)):
            yield Signal("purple-accent", decor.element, to_hex((red, green, blue)), ((red, green, blue),), decor.area * alpha, decor.area)


def _eyebrows(kinds: _Kinds) -> Iterator[Signal]:
    for decor in kinds.get("eyebrow", []):
        if _is_a_slogan(decor):
            colour = decor.colour if decor.colour and decor.colour[3] >= MIN_STOP_ALPHA else None
            yield Signal("eyebrow-pill", decor.element, colours=((colour[0], colour[1], colour[2]),) if colour else (), size=decor.area, area=decor.area)


def _is_a_slogan(decor: Decor) -> bool:
    """Whether a pill over a heading says nothing the page needs: a state, a date, a step and a path do, and so does a link.

    "Currently out of stock" and "Built for modern teams" are told apart by where they stand: over a product and over a dish
    at the edge where the text begins, and the generated kind in the middle over a hero. At the edge only words that
    announce something count.
    """
    element, words = decor.element, decor.element.name
    if element.tag in _PILL_TAGS or element.role in _PILL_ROLES or not words or _A_PATH.search(words):
        return False
    known = decor.size > 0
    if known and decor.size < MIN_HEADLINE_PX:
        return False
    many = sum(any(c.isalpha() for c in word) for word in words.split())
    if _ANNOUNCES.search(words):
        return known or many > 1  # "New" over a heading of unknown size may be the state of a ticket
    without_its_age = _ITS_AGE.sub("", words)
    slogan = many >= (MIN_SLOGAN_WORDS if without_its_age == words else 3)
    return known and not decor.aside and slogan and not any(c.isdigit() for c in without_its_age)


def _alike(kinds: _Kinds) -> Iterator[Signal]:
    """What is a matter of how many stand together."""
    for kind, rule in (("emoji-icon", "emoji-icons"), ("icon-tile", "icon-tiles")):
        yield from (Signal(rule, d.element, size=d.group, area=d.area, alike=d.group) for d in kinds.get(kind, []))
    for d in kinds.get("feature-card", []):
        if d.element.tag not in _USED_TAGS and d.element.role not in _USED_ROLES:
            yield Signal("feature-cards", d.element, size=d.group, area=d.area, alike=d.group)
    for d in kinds.get("hover-move", []):
        moves = d.size >= MIN_LIFT_PX and d.area >= MIN_CARD_AREA
        # A card that is a link may lift too. What is picked from a list, and a shop's pictures that grow, are left alone.
        if moves and d.element.tag not in _PICTURES and d.element.role not in _USED_ROLES - {"link", "button"}:
            yield Signal("hover-lift", d.element, f"{d.size:g} px", size=d.size, area=d.area, alike=d.group)


def _nested(kinds: _Kinds) -> Iterator[Signal]:
    """`group` of a nested card is how deep it sits, the outermost card being 1."""
    return (Signal("nested-cards", d.element, f"{d.group} deep", size=d.group, area=d.area) for d in kinds.get("nested-card", []) if d.group >= 2)


def _gradient(decor: Decor) -> Signal | None:
    if not decor.clips_text and decor.area < MIN_GRADIENT_AREA:
        return None
    kind, detail, colours = _painted_with(tuple(decor.stops))
    rule = "gradient-text" if decor.clips_text and detail else kind
    return Signal(rule, decor.element, detail, colours, decor.area, decor.area) if rule else None


@lru_cache(maxsize=10_000)  # a page has few gradients and many elements with them, and each is asked about several times
def _painted_with(stops: tuple[RGBA, ...]) -> tuple[str, str, tuple[RGB, ...]]:
    """The rule these colours are about on a box, their ends in words, and those that show. All empty for a fade."""
    shown = [stop for stop in stops if stop[3] >= MIN_STOP_ALPHA]
    if not any(_steps(one, other) for one, other in combinations(shown, 2)):
        return "", "", ()  # one colour, or one that fades out: how a fade and the shade under a caption are made
    first, last = shown[0], next((stop for stop in reversed(shown) if _steps(shown[0], stop)), shown[-1])
    return _kind(shown), f"{to_hex(first)} to {to_hex(last)}", tuple((r, g, b) for r, g, b, _ in shown)


def _kind(stops: Sequence[RGBA]) -> str:
    coloured = [stop for stop in stops if chroma(stop) >= PURPLE_CHROMA]
    purple = sum(map(is_purple, coloured))
    if purple and purple * 2 >= len(coloured):
        return "purple-gradient"
    visible = any(delta_e(one, other) * min(one[3], other[3]) >= VISIBLE_STEP for one, other in combinations(stops, 2))
    return "gradient" if visible else ""


def is_purple(colour: Sequence[float]) -> bool:
    """Indigo and violet, strong enough to be called that: no blue, no pink, no tint behind dark words."""
    _, strength, hue = oklch(colour)
    return strength >= PURPLE_CHROMA and PURPLE_HUES[0] <= hue <= PURPLE_HUES[1]


def _steps(one: RGBA, other: RGBA) -> bool:
    return any(abs(a - b) >= MIN_CHANNEL_STEP for a, b in zip(one[:3], other[:3]))


def glows(layer: Layer) -> bool:
    """Whether one layer of a shadow, as a value of the page's style, is a coloured light."""
    x, y, blur, spread = (*layer.lengths, 0.0, 0.0)[:4]
    colour = (*layer.colour, layer.alpha)
    return not layer.inset and _glow(Decor(kind="shadow", element=Element(), colour=colour, blur=blur, spread=spread, offset=max(abs(x), abs(y)))) is not None


def _glow(decor: Decor) -> Signal | None:
    if decor.colour is None or chroma(decor.colour) < COLOURED or decor.offset > decor.blur * MAX_GLOW_OFFSET:
        return None
    red, green, blue, alpha = decor.colour
    reach = decor.blur / 2 + decor.spread
    if reach * alpha < MIN_GLOW_PX:
        return None
    return Signal("glow", decor.element, to_hex(decor.colour), ((red, green, blue),), reach * alpha, decor.area)


def _stripe(decor: Decor) -> Signal | None:
    if decor.colour is None or decor.size < MIN_STRIPE_PX or decor.colour[3] < MIN_STOP_ALPHA or chroma(decor.colour) < COLOURED:
        return None
    element = decor.element
    words = {word.lower() for name in element.classes for word in _CLASS_WORDS.findall(name)}
    if element.tag in _STRIPED_TAGS or element.role in _STRIPED_ROLES or words & _STRIPED_CLASSES:
        return None
    red, green, blue, _ = decor.colour
    return Signal("accent-stripe", element, f"{decor.size:g} px of {to_hex(decor.colour)}", ((red, green, blue),), decor.area, decor.area)


def same(element: Element) -> tuple[str, ...]:
    """What tells two elements of one page apart, as far as the facts do."""
    return (element.tag, element.role, element.name, element.id, *element.classes)
