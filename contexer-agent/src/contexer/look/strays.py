"""What strays from an app's own style in one look, with nothing to compare it with: ``strays``; and that style: ``style_values``.

A stray is a value used a few times beside one the app uses everywhere and that is nearly the same: #6365f0 beside #6366f1,
15px beside 14px. Nobody chose it, somebody typed it. Two values an eye tells apart may both have been chosen, and so may
every step of a scale with small steps, so a doubt is no stray: this is said of an app nobody changed, to a person who will
take it off the list when it is wrong.

A stray is a :class:`~contexer.look.models.Finding` with the rule of a new value (``new-colour``) and the origin "before".
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from itertools import zip_longest

from pydantic import BaseModel, Field

from contexer.look.colour import Shades, delta_e, lab, oklch, parse_hex, to_hex
from contexer.look.models import DRIFT, Element, Finding, Look, Looks, PageFacts, Used
from contexer.look.rules import FILLED_ALPHA, PURPLE_TINT_HUES, every_signal, glows, is_purple, same
from contexer.look.values import ANOTHER_FONT, CONTENT_TAGS, Layer, font_key, px, readable, shadow_layers, written_font
from contexer.look.words import is_stray, named, stray_said

# All ours. They are for silence: each was made as strict as the pages that must stay silent asked for.
# CIE 1976: the least difference an eye sees. Two colours closer than this were not both chosen.
SAME_TO_AN_EYE = 2.3
# A lighter or darker neighbour is a step somebody chose, however small: white cards on #fafafa are 1.7 apart.
STEP_IN_LIGHTNESS = 1.0
# Words are not told apart by such a step, unless they are nearly white: shadcn has #fafafa and #ffffff on its buttons.
NEARLY_WHITE = 90.0
# How many times as often the value beside it is used. Two colours nobody can tell apart need less proof.
MUCH_MORE = 8
MUCH_MORE_OF_A_COLOUR = 4
# On one page. Four links of a menu in 15 px are a choice.
A_FEW = 3
# 15 beside 14 and 31 beside 32, and not 24 beside 22 or 12 beside 13: from there on it is the next step of a scale.
NEAR_SIZE = 1.08
NEAR_SIZE_PX = 2.0
# Sizes closer than this are steps of one scale when there are three of them in a row.
SMALL_STEP = 1.1
# A size between two px (0.85rem) was not chosen by eye, whatever scale it is beside, when the whole px is this near.
OFF_THE_GRID_PX = 1.0
NEAR_CORNER_PX = 1.5
NEAR_SHADOW_PX = 1.0
NEAR_SHADOW_ALPHA = 0.03
# Values a stray shadow is compared with, the most used first: no app has more shadows than this that it uses everywhere.
MOST_SHADOWS = 50

RULE_OF = {"colour": "new-colour", "font": "new-font", "size": "new-size", "radius": "new-radius", "shadow": "new-shadow"}
_BRAND = frozenset({"logo", "logos", "logotype", "brand", "branding", "wordmark"})
_WORDS = re.compile(r"[A-Z]?[a-z]+")
_MONO = re.compile(r"(?:.*(?:mono|code)|sourcecodepro|courier.*|inconsolata)")


# how often each value is used


@dataclass
class _Use:
    """One value of one property, over all pages."""

    value: str  # as `readable` writes it
    raw: str  # as the page has it: page text
    where: dict[str, tuple[int, Element, int]] = field(default_factory=dict)  # page: how many elements, one of them, the width
    roles: Counter[str] = field(default_factory=Counter)

    @property
    def count(self) -> int:
        return sum(count for count, _, _ in self.where.values())

    @property
    def role(self) -> str:
        return self.roles.most_common(1)[0][0]

    @property
    def few(self) -> bool:
        return all(count <= A_FEW for count, _, _ in self.where.values())


LeftOut = Callable[[str, PageFacts, Used], bool]


def _uses(looks: Looks, prop: str, *, scheme: str = "light", widest: bool = False, left_out: LeftOut | None = None) -> list[_Use]:
    """The values of one property, most used first. An element counts once for its page, at whichever width and in whichever state."""
    found: dict[str, _Use] = {}
    for look in looks.looks:
        pages = [page for page in look.pages if page.scheme == scheme and not look.missing]
        for page in [max(pages, key=lambda p: p.width)] if widest and pages else pages:
            here: dict[str, tuple[int, Element]] = {}
            for used in page.used:
                if used.prop != prop or used.by_browser or used.element.tag in CONTENT_TAGS or (left_out and left_out(look.path, page, used)):
                    continue
                value = readable(prop, used.value)
                key = font_key(used.value) if prop == "font" else value
                if not value or not key:
                    continue
                use = found.setdefault(key, _Use(value, used.value))
                use.roles[used.role] += used.count
                count, element = here.get(key, (0, used.element))
                here[key] = count + used.count, element
            for key, (count, element) in here.items():
                if count > found[key].where.get(look.path, (0,))[0]:
                    found[key].where[look.path] = count, element, page.width
    return sorted((use for use in found.values() if use.where), key=lambda use: -use.count)


# strays


@dataclass(frozen=True)
class NearCopy:
    """A value that strays, and the one it strays from ('' for a font)."""

    prop: str
    use: _Use
    beside: str

    @property
    def value(self) -> str:
        return self.use.value


def strays(looks: Looks, *, named: Look | None = None) -> list[Finding]:
    """What strays from the app's own style, one finding for each rule and page. The dark mode is not looked at: it has few pages to go by."""
    return _findings(near_copies(looks, named=named))


def left_over(before: Looks, after: Looks, *, named: Look | None = None) -> list[Finding]:
    """The strays of ``before`` whose value a few elements of the same page still have, whatever the app's style is by now.

    A look that made the value its own uses it more than a stray was used, and has no stray there.
    """
    now = {prop: {use.value: use for use in _uses(after, prop, widest=True)} for prop in RULE_OF}
    left = []
    for copy in near_copies(before, named=named):
        use = now[copy.prop].get(copy.value)
        if use and use.few and use.count <= copy.use.count:
            where = {path: place for path, place in use.where.items() if path in copy.use.where}
            left += [NearCopy(copy.prop, replace(use, where=where), "")] if where else []
    return _findings(left)


def by_what_was(now: Looks, before: Looks, then: Looks, *, named: Look | None = None) -> tuple[list[Finding], list[Finding], list[Finding]]:
    """The strays of ``now``: what ``before`` had too, what the same page of ``then`` uses as well, and the rest.

    ``then`` is the page as ``now`` shows it, before the change; ``before`` is what a person was asked about (``drawn.py``).
    """
    asked, used = strayed(before), values_of(then)
    left: list[NearCopy] = []
    had: list[NearCopy] = []
    new: list[NearCopy] = []
    for copy in near_copies(now, named=named):
        for path, place in copy.use.where.items():
            at = (*_which(copy.prop, copy.use), path)
            (left if at in asked else had if at in used else new).append(replace(copy, use=replace(copy.use, where={path: place})))
    return [*_findings(left), *left_over(before, now, named=named)], _findings(had), _findings(new)


def strayed(looks: Looks) -> dict[tuple[str, str, str], int]:
    """The strays as (property, value, page), each with the width it was read at."""
    return {(*_which(copy.prop, copy.use), path): width for copy in near_copies(looks) for path, (_, _, width) in copy.use.where.items()}


def values_of(looks: Looks) -> set[tuple[str, str, str]]:
    """Every value the pages use, in the same way."""
    return {(*_which(prop, use), path) for prop in RULE_OF for use in _uses(looks, prop, widest=True) for path in use.where}


def _which(prop: str, use: _Use) -> tuple[str, str]:
    """A value by what tells it from others: ``readable`` gives every font that is on no list the same name."""
    return prop, font_key(use.raw) if prop == "font" else use.value


def _findings(copies: Iterable[NearCopy]) -> list[Finding]:
    together: dict[tuple[str, str], list[NearCopy]] = {}
    for copy in copies:
        for path in copy.use.where:
            together.setdefault((RULE_OF[copy.prop], path), []).append(copy)
    found = []
    for (rule, path), here in sorted(together.items(), key=lambda item: DRIFT.index(item[0][0])):
        here.sort(key=lambda copy: -copy.use.where[path][0])
        places = [copy.use.where[path] for copy in here]
        count, first = sum(place[0] for place in places), here[0]
        # A sentence of Contexer's names no font that is on no list. A person still has to read which it is.
        unnamed = [f'font "{written_font(copy.use.raw)[:80]}"' for copy in here if copy.prop == "font" and copy.value == ANOTHER_FONT]
        found.append(
            Finding.model_validate(
                {
                    "rule": rule,
                    "family": "drift",
                    "origin": "before",
                    "path": path,
                    "widths": sorted({width for _, _, width in places}),
                    "said": stray_said(rule, len(here), first.value, first.beside, count),
                    "elements": named([*unnamed, *(element.describe() for _, element, _ in places)]),
                    "count": count,
                }
            )
        )
    return found


def near_copies(looks: Looks, *, named: Look | None = None) -> list[NearCopy]:
    """Every value that strays, by property. Read at the widest width: a text that grows with the screen passes many sizes on its way.

    ``named``: the look the app was given, as a page would have it (``directions.py: as_a_look``). A value of it was chosen, however
    near it is to another one of it and however few elements have it: the ink by day and the words on the accent by night are two
    near blacks. A copy of one of them that somebody typed is in no look and strays all the same.
    """
    chosen = {_which(use.prop, _Use(readable(use.prop, use.value), use.value)) for page in (named.pages if named else ()) for use in page.used}
    found: list[NearCopy] = []
    for prop, judge in (("colour", _colours), ("size", _sizes), ("radius", _corners), ("shadow", _shadows), ("font", _fonts)):
        found += (NearCopy(prop, use, beside) for use, beside in judge(_uses(looks, prop, widest=True)) if _which(prop, use) not in chosen)
    return found


_Strays = Iterator[tuple[_Use, str]]


def _much_more(main: _Use, stray: _Use, times: int = MUCH_MORE) -> bool:
    return main.count >= times * stray.count


def _colours(uses: Sequence[_Use]) -> _Strays:
    by_role: dict[str, list[_Use]] = {}
    for use in uses:
        by_role.setdefault(use.role, []).append(use)
    for role, same_role in by_role.items():
        shades = Shades()
        for number, use in enumerate(same_role):
            shades.add(parse_hex(use.value) or (0, 0, 0), number)
        for number, use in enumerate(same_role):
            near = (same_role[n] for n in sorted(shades.of(parse_hex(use.value) or (0, 0, 0))) if n < number)
            main = next((other for other in near if _much_more(other, use, MUCH_MORE_OF_A_COLOUR) and _one_colour(use.value, other.value, role)), None)
            if main:
                yield use, main.value


def _one_colour(one: str, other: str, role: str) -> bool:
    a, b = parse_hex(one) or (0, 0, 0), parse_hex(other) or (0, 0, 0)
    if delta_e(a, b) > SAME_TO_AN_EYE:
        return False
    light = lab(a)[0], lab(b)[0]
    return abs(light[0] - light[1]) < STEP_IN_LIGHTNESS or (role == "text" and min(light) < NEARLY_WHITE)


def _by_size(uses: Sequence[_Use]) -> list[tuple[float, _Use]]:
    return sorted(((size, use) for use in uses if (size := px(use.value)) is not None), key=lambda item: item[0])


def _around(sizes: Sequence[tuple[float, _Use]], size: float, reach: float) -> list[tuple[float, _Use]]:
    """The other sizes up to ``reach`` px away."""
    first, last = bisect_left(sizes, size - reach, key=lambda item: item[0]), bisect_right(sizes, size + reach, key=lambda item: item[0])
    return [item for item in sizes[first:last] if item[0] != size]


def _sizes(uses: Sequence[_Use]) -> _Strays:
    sizes = _by_size(uses)

    def steps(size: float) -> list[float]:
        return [other for other, _ in _around(sizes, size, NEAR_SIZE_PX) if _whole(other) and max(size, other) / min(size, other) < SMALL_STEP]

    for size, use in sizes:
        near = [
            (other, main)
            for other, main in _around(sizes, size, NEAR_SIZE_PX if _whole(size) else OFF_THE_GRID_PX)
            if use.few and max(size, other) / min(size, other) < NEAR_SIZE and _much_more(main, use)
        ]
        if not near:
            continue
        beside, main = max(near, key=lambda item: item[1].count)
        # Three in a row are a scale with small steps. Between two px there is no scale.
        if not _whole(size) or (steps(size) == [beside] and steps(beside) == [size]):
            yield use, main.value


def _whole(size: float) -> bool:
    return abs(size - round(size)) < 0.05


def _corners(uses: Sequence[_Use]) -> _Strays:
    sizes = _by_size(uses)
    for size, use in sizes:
        near = _around(sizes, size, NEAR_CORNER_PX)
        if len(near) != 1 or not use.few:
            continue
        [(beside, main)] = near
        in_a_border = abs(beside - size - 1) < 0.05  # the inner corner of a box with a border of 1 px
        if _much_more(main, use) and not in_a_border:
            yield use, main.value


def _shadows(uses: Sequence[_Use]) -> _Strays:
    layers = [(use, shadow_layers(use.raw)) for use in uses]
    common = [item for item in layers if item[0].count >= MUCH_MORE][:MOST_SHADOWS]
    for use, its in layers:
        main = next((other for other, theirs in common if other is not use and _much_more(other, use) and _one_shadow(its, theirs)), None)
        if main and use.few:
            yield use, main.value


def _one_shadow(one: Sequence[Layer], other: Sequence[Layer]) -> bool:
    return len(one) == len(other) and all(
        a.inset == b.inset
        and delta_e(a.colour, b.colour) <= SAME_TO_AN_EYE
        and abs(a.alpha - b.alpha) <= NEAR_SHADOW_ALPHA + 1e-9
        and all(abs(x - y) <= NEAR_SHADOW_PX for x, y in zip_longest(a.lengths, b.lengths, fillvalue=0.0))
        for a, b in zip(one, other)
    )


def _fonts(uses: Sequence[_Use]) -> _Strays:
    """One font sets the text and one the headings. A third is a style when it is on many pages, a brand's in its logo, or code."""
    families = [use for use in uses if not _MONO.fullmatch(font_key(use.raw))]
    for use in families[2:]:
        places = list(use.where.values())
        if len(places) == 1 and use.few and _much_more(families[0], use) and not _of_the_brand(places[0][1]):
            yield use, ""


def _of_the_brand(element: Element) -> bool:
    return any(word.lower() in _BRAND for name in (element.id, *element.classes) for word in _WORDS.findall(name))


# the app's own style


class Colours(BaseModel):
    """The colours of one mode by what each is used for most, as ``#rrggbb``, most used first."""

    text: list[str] = Field(default_factory=list)
    surface: list[str] = Field(default_factory=list)
    border: list[str] = Field(default_factory=list)
    accent: list[str] = Field(default_factory=list)  # what fills the buttons. It is among the surfaces too


class StyleValues(BaseModel):
    """The style an app has, as values a stylesheet can hold, each list most used first and none of it text of the page.

    ``accent`` is empty for an app whose buttons are not filled, and for one whose only accent is what is to go.
    """

    light: Colours = Field(default_factory=Colours)
    dark: Colours | None = None  # None for an app that has no dark mode, as far as it was measured
    fonts: list[str] = Field(default_factory=list)  # as `values.py` lists them; "another font" for one that is on no list
    sizes: list[str] = Field(default_factory=list)  # "14px"
    corners: list[str] = Field(default_factory=list)  # "6px", "pill"
    shadows: list[str] = Field(default_factory=list)  # CSS: "0 1px 2px rgba(0, 0, 0, 0.05)"


# Whose own colours and corners are the decoration. The edge of a card that is one of three alike is the app's edge.
_OF_THE_DECORATION = frozenset({"purple-gradient", "gradient", "accent-stripe", "glass", "icon-tiles", "purple-accent", "eyebrow-pill"})
_CORNERS_OF_THE_DECORATION = frozenset({"icon-tiles", "eyebrow-pill"})
# How strong a tint of indigo is, such as #eef2ff behind a badge. Zinc, a grey with that hue, reaches 0.004 where it is as light.
_TINT = 0.012
_AS_LIGHT_AS_A_TINT = 0.9


def style_values(looks: Looks, without: Sequence[Finding] = ()) -> StyleValues:
    """The app's own style: what it uses, less what only the things in ``without`` have.

    ``without`` are findings of ``strays`` and ``compare.absolute``: the ones a person approved to go. What they took off the
    list is a choice of theirs and stays in the style. With the indigo buttons of every page the indigo goes, in every role.
    """
    gone = _Gone(looks, without)
    shadows: dict[str, None] = {}
    for use in _uses(looks, "shadow", left_out=gone.only_there):
        shadows.setdefault(", ".join(layer.css() for layer in shadow_layers(use.raw)))
    fonts = dict.fromkeys(use.value for use in _uses(looks, "font", left_out=gone.only_there))
    return StyleValues(
        light=_mode(looks, "light", gone),
        dark=_mode(looks, "dark", gone) if any(page.scheme == "dark" for look in looks.looks if not look.missing for page in look.pages) else None,
        fonts=list(fonts),
        sizes=[use.value for use in _uses(looks, "size", left_out=gone.only_there)],
        corners=[use.value for use in _uses(looks, "radius", left_out=gone.only_there)],
        shadows=list(shadows),
    )


def _mode(looks: Looks, scheme: str, gone: _Gone) -> Colours:
    by_role: dict[str, list[str]] = {"text": [], "surface": [], "border": []}
    for use in _uses(looks, "colour", scheme=scheme, left_out=gone.only_there):
        by_role.get(use.role, []).append(use.value)
    return Colours(**by_role, accent=_accents(looks, scheme, gone))


def _accents(looks: Looks, scheme: str, gone: _Gone) -> list[str]:
    most: dict[tuple[str, str], int] = {}
    for look in looks.looks:
        for page in look.pages if not look.missing else ():
            if page.scheme == scheme:
                fills = (d.colour for d in page.decor if d.kind == "filled-control" and d.colour and d.colour[3] >= FILLED_ALPHA)
                for value, count in Counter(map(to_hex, fills)).items():
                    most[look.path, value] = max(count, most.get((look.path, value), 0))
    total: Counter[str] = Counter()
    for (_, value), count in most.items():
        total[value] += count
    return [value for value, _ in total.most_common() if not gone.is_the_accent(value)]


class _Gone:
    """The things that are to go, asked of each value of each page: is it only theirs?"""

    def __init__(self, looks: Looks, without: Iterable[Finding]) -> None:
        self._rules = {(finding.rule, finding.path) for finding in without if not is_stray(finding)}
        strays_to_go = {(finding.rule, finding.path) for finding in without if is_stray(finding)}
        self._strays = {
            (copy.prop, path, font_key(copy.use.raw) if copy.prop == "font" else copy.value)
            for copy in (near_copies(looks) if strays_to_go else ())
            for path in copy.use.where
            if (RULE_OF[copy.prop], path) in strays_to_go
        }
        with_purple = {look.path for look in looks.looks for page in look.pages if any(s.rule == "purple-accent" for s in every_signal(page))}
        self._no_more_purple = bool(with_purple) and all(("purple-accent", path) in self._rules for path in with_purple)
        self._of_page: dict[int, dict[str, list[tuple[str, ...]]]] = {}

    def is_the_accent(self, value: str) -> bool:
        """Whether a colour is the indigo or violet that is to go everywhere, or a tint of it."""
        colour = parse_hex(value)
        if colour is None or not self._no_more_purple:
            return False
        light, strength, hue = oklch(colour)
        return is_purple(colour) or (light > _AS_LIGHT_AS_A_TINT and strength >= _TINT and PURPLE_TINT_HUES[0] <= hue <= PURPLE_TINT_HUES[1])

    def only_there(self, path: str, page: PageFacts, used: Used) -> bool:
        key = font_key(used.value) if used.prop == "font" else readable(used.prop, used.value)
        if (used.prop, path, key) in self._strays:
            return True
        if used.prop == "shadow":
            return ("glow", path) in self._rules and any(map(glows, shadow_layers(used.value)))
        if used.prop == "colour" and self.is_the_accent(used.value):
            return True
        rules = _OF_THE_DECORATION if used.prop == "colour" else _CORNERS_OF_THE_DECORATION if used.prop == "radius" else ()
        if not rules or not self._rules:
            return False
        # Of the elements with a value only one is known. More of them than are decorated means that others have it too.
        its = self._decorated(path, page)
        return any(same(used.element) in its.get(rule, ()) and used.count <= len(its[rule]) for rule in rules)

    def _decorated(self, path: str, page: PageFacts) -> dict[str, list[tuple[str, ...]]]:
        """The elements of a page that have what is to go, by rule."""
        if id(page) not in self._of_page:
            found: dict[str, list[tuple[str, ...]]] = {}
            for signal in every_signal(page):
                if (signal.rule, path) in self._rules:
                    found.setdefault(signal.rule, []).append(same(signal.element))
            self._of_page[id(page)] = found
        return self._of_page[id(page)]
