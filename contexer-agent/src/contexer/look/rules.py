"""Which decorations of a page are the ones generated pages are known for.

``facts.js`` reports every gradient, shadow and stripe as numbers and has no opinion. The opinion is here, one named
number for each threshold. Most were measured by others on real sites: Impeccable (Apache-2.0) and slop-detect (MIT).
A signal says that the page has the thing. Whether that is worth a word is for ``compare.py``: an app that had it
before is left alone.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations

from contexer.look.colour import RGB, chroma, delta_e, oklch, to_hex
from contexer.look.models import RGBA, Decor, Element, PageFacts

# slop-detect FIX-06: Tailwind's blues end at 263 degrees and its indigo starts at 277.
PURPLE_HUES = (268.0, 310.0)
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

# A stripe with a job: a quotation, a message, or the mark of where one is in a menu.
_STRIPED_TAGS = frozenset({"blockquote", "nav"})
_STRIPED_ROLES = frozenset({"alert", "status", "tab", "tablist", "navigation", "menuitem", "note", "blockquote"})
_STRIPED_CLASSES = frozenset({"nav", "navbar", "navigation", "tab", "tabs", "menu", "sidebar", "blockquote", "active", "current", "selected"})
_CLASS_WORDS = re.compile(r"[A-Z]?[a-z]+")


@dataclass(frozen=True)
class Signal:
    """One element that has such a decoration."""

    rule: str
    element: Element
    detail: str = ""  # its numbers and colours, as `decoration_said` puts them behind the rule's words
    colours: tuple[RGB, ...] = ()
    size: float = 0.0  # which of several to speak of: the largest
    area: float = 0.0  # of the element, in px²


def signals(facts: PageFacts) -> list[Signal]:
    """Every signal of one page at one width, by kind and in the order the page has them."""
    kinds = _by_kind(facts)
    glass, nested = list(_glass(kinds)), list(_nested(kinds))
    cards_are_a_pattern = len(nested) >= MIN_NESTED or any(signal.size >= DEEP_CARDS for signal in nested)
    return [
        *_painted(kinds),
        *(glass if len(glass) >= MIN_GLASS else ()),
        *(signal for signal in _small(kinds) if signal.size >= MIN_ALIKE),
        *(nested if cards_are_a_pattern else ()),
    ]


def styles(facts: PageFacts) -> dict[str, float]:
    """What the page has at all, with the largest area of it: one glass header is no signal, and the app's style all the same."""
    kinds = _by_kind(facts)
    found: dict[str, float] = {}
    for signal in (*_painted(kinds), *_glass(kinds), *_small(kinds), *_nested(kinds)):
        found[signal.rule] = max(signal.area, found.get(signal.rule, 0.0))
    return found


_Kinds = dict[str, list[Decor]]


def _by_kind(facts: PageFacts) -> _Kinds:
    kinds: _Kinds = {}
    for decor in facts.decor:
        kinds.setdefault(decor.kind, []).append(decor)
    return kinds


def _painted(kinds: _Kinds) -> Iterator[Signal]:
    for kind, judge in (("gradient", _gradient), ("shadow", _glow), ("stripe", _stripe)):
        yield from (signal for signal in map(judge, kinds.get(kind, [])) if signal)


def _glass(kinds: _Kinds) -> Iterator[Signal]:
    return (Signal("glass", d.element, size=d.area, area=d.area) for d in kinds.get("glass", []) if d.blur > 0 and d.alpha < MAX_GLASS_ALPHA)


def _small(kinds: _Kinds) -> Iterator[Signal]:
    for kind, rule in (("emoji-icon", "emoji-icons"), ("icon-tile", "icon-tiles")):
        yield from (Signal(rule, d.element, size=d.group, area=d.area) for d in kinds.get(kind, []))


def _nested(kinds: _Kinds) -> Iterator[Signal]:
    """`group` of a nested card is how deep it sits, the outermost card being 1."""
    return (Signal("nested-cards", d.element, f"{d.group} deep", size=d.group, area=d.area) for d in kinds.get("nested-card", []) if d.group >= 2)


def _gradient(decor: Decor) -> Signal | None:
    shown = [stop for stop in decor.stops if stop[3] >= MIN_STOP_ALPHA]
    if not any(_steps(one, other) for one, other in combinations(shown, 2)):
        return None  # one colour, or one that fades out: how a fade and the shade under a caption are made
    first, last = shown[0], next((stop for stop in reversed(shown) if _steps(shown[0], stop)), shown[-1])
    rule = "gradient-text" if decor.clips_text else _kind(shown) if decor.area >= MIN_GRADIENT_AREA else ""
    if not rule:
        return None
    return Signal(rule, decor.element, f"{to_hex(first)} to {to_hex(last)}", tuple((r, g, b) for r, g, b, _ in shown), decor.area, decor.area)


def _kind(stops: Sequence[RGBA]) -> str:
    hues = [hue for _, strength, hue in map(oklch, stops) if strength >= PURPLE_CHROMA]
    purple = sum(PURPLE_HUES[0] <= hue <= PURPLE_HUES[1] for hue in hues)
    if purple and purple * 2 >= len(hues):
        return "purple-gradient"
    visible = any(delta_e(one, other) * min(one[3], other[3]) >= VISIBLE_STEP for one, other in combinations(stops, 2))
    return "gradient" if visible else ""


def _steps(one: RGBA, other: RGBA) -> bool:
    return any(abs(a - b) >= MIN_CHANNEL_STEP for a, b in zip(one[:3], other[:3]))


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
