"""Whether the look a person chose is on the pages.

A page with nothing left on it that looks generated can still be a grey page: the gradient went, and nothing came. A coding
agent that wants to be finished paints one section white and says that it is done. So what the pages have is compared with
three things of the look that was approved: the colour they stand on, the font of their headings, and the accent.

A small difference is none (:data:`SAME_GROUND`): a colour that was written in another notation is rounded. The font may be
any that the look names for it, because which one is there depends on the machine. Its last word (``serif``) does not count:
half of all pages have a serif in their headings. And one heading of nine is not the font of the headings: most of them have to
be set in it, by their size, as for the app's own look (``parts.py``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Literal, get_args

from contexer.contract.restyle import Direction
from contexer.look.colour import delta_e, parse_hex
from contexer.look.directions import font_stack
from contexer.look.models import Heading, Look, Looks, Parts
from contexer.look.parts import SAME_GROUND
from contexer.look.values import _compact, font_key, written_font

Part = Literal["ground", "heading-font", "accent"]
PARTS: tuple[Part, ...] = get_args(Part)
# A page may put its ground on what fills it and not on itself. More than half of the window the parts are read in (1280 x
# 800 px): a bar at the top is not the page.
HALF_A_WINDOW = 512_000.0
_ANY_FONT = frozenset({"serif", "sansserif", "monospace", "serifmonospace", "sansserifcondensed"})


@dataclass(frozen=True)
class Arrived:
    """By part of the look: the pages that could show it (``asked``), and those of them that do (``has``)."""

    asked: dict[Part, list[str]] = field(default_factory=lambda: {part: [] for part in PARTS})
    has: dict[Part, list[str]] = field(default_factory=lambda: {part: [] for part in PARTS})

    @property
    def read(self) -> bool:
        """Whether anybody could look for it at all."""
        return bool(self.asked["ground"])

    def nowhere(self, part: Part) -> bool:
        return bool(self.asked[part]) and not self.has[part]

    def left_out(self, part: Part) -> list[str]:
        """The pages without a part that others have."""
        return [path for path in self.asked[part] if path not in self.has[part]] if self.has[part] else []


def arrived(direction: Direction, looks: Looks, pages: Collection[str]) -> Arrived:
    """What of ``direction`` is on ``pages``, as they open. A page that was read more than once has what one reading saw."""
    found = Arrived()
    for path in dict.fromkeys(pages):
        opened = [look for look in looks.looks if look.path == path and look.as_opened and not look.missing]
        parts = [look.parts for look in opened if look.parts is not None]
        if not parts:
            continue
        seen: dict[Part, bool | None] = {
            "ground": any(_stands_on(one, _colours(direction, "paper")) for one in parts),
            "heading-font": any(_most_are_set_in(direction.heading_font, one.headings) for one in parts) if any(one.headings for one in parts) else None,
            "accent": any(_near(value, _colours(direction, "accent")) for look in opened for value in _used(look)) if any(look.pages for look in opened) else None,
        }
        for part, there in seen.items():
            if there is not None:
                found.asked[part].append(path)
                if there:
                    found.has[part].append(path)
    return found


def first_font(direction: Direction) -> str:
    """The font of the headings by the first of its names."""
    return written_font(font_stack(direction.heading_font) or direction.heading_font)


def _colours(direction: Direction, name: Literal["paper", "accent"]) -> list[str]:
    return [getattr(palette, name) for palette in (direction.light, direction.dark) if palette is not None]


def _near(value: str, wanted: Iterable[str]) -> bool:
    colour = parse_hex(value)
    return colour is not None and any(delta_e(colour, parse_hex(one) or (0, 0, 0)) < SAME_GROUND for one in wanted)


def _stands_on(parts: Parts, wanted: Iterable[str]) -> bool:
    wanted = list(wanted)
    return _near(parts.page, wanted) or sum(one.area for one in parts.grounds if one.kind == "section" and _near(one.colour, wanted)) > HALF_A_WINDOW


def _most_are_set_in(font: str, headings: Iterable[Heading]) -> bool:
    """By their size: the one a person sees first counts for more than the title of a small box."""
    weights: Counter[bool] = Counter()
    for heading in headings:
        weights[_is_set_in(font, heading.font)] += max(1, round(heading.size))
    return weights[True] > weights[False]


def _is_set_in(font: str, found: str) -> bool:
    """Whether ``found``, the first font a heading asks for, is one of those that ``font`` stands for."""
    names = {_compact(written_font(one)) for one in (font_stack(font) or font).split(",")}
    return _compact(written_font(found)) in ((names - _ANY_FONT) or names) or (font == "system" and font_key(found) == "sans")


def _used(look: Look) -> Iterable[str]:
    return (used.value for page in look.pages for used in page.used if used.prop == "colour" and not used.by_browser)
