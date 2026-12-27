"""Colours as an eye sorts them: sRGB to OKLCH for "is it purple", and to CIE Lab for "is it another colour".

HSL will not do for the first: it calls Tailwind's indigo-500 (#6366f1) a blue, and most purple gradients of
generated pages start with exactly that. OKLCH has it at 277 degrees, away from the blues that end near 265.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from functools import lru_cache
from itertools import product

RGB = tuple[int, int, int]
_Lab = tuple[float, float, float]

_HEX = re.compile(r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", re.IGNORECASE)
# The D65 white that sRGB is defined with.
_WHITE = (0.95047, 1.0, 1.08883)


def parse_hex(text: str) -> RGB | None:
    """``#rgb`` or ``#rrggbb`` as numbers, a written alpha left out; None for anything else."""
    digits = text.strip()
    if not _HEX.fullmatch(digits):
        return None
    digits = digits[1:]
    if len(digits) < 6:
        digits = "".join(d * 2 for d in digits)
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def to_hex(colour: Sequence[float]) -> str:
    return "#" + "".join(f"{min(255, max(0, round(channel))):02x}" for channel in colour[:3])


def _linear(colour: Sequence[float]) -> tuple[float, float, float]:
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (channel / 255 for channel in colour[:3]))
    return r, g, b


def oklch(colour: Sequence[float]) -> tuple[float, float, float]:
    """Lightness 0 to 1, chroma from 0 (grey) to about 0.32, hue in degrees (Björn Ottosson's OKLab)."""
    return _oklch(colour[0], colour[1], colour[2])


@lru_cache(maxsize=20_000)
def _oklch(red: float, green: float, blue: float) -> tuple[float, float, float]:
    r, g, b = _linear((red, green, blue))
    long = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    middle = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    short = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    lightness = 0.2104542553 * long + 0.7936177850 * middle - 0.0040720468 * short
    a = 1.9779984951 * long - 2.4285922050 * middle + 0.4505937099 * short
    b_ = 0.0259040371 * long + 0.7827717662 * middle - 0.8086757660 * short
    return lightness, math.hypot(a, b_), math.degrees(math.atan2(b_, a)) % 360


def contrast(one: Sequence[float], other: Sequence[float]) -> float:
    """How far two colours are apart in lightness, as WCAG counts it: 1 to 21."""
    light, dark = sorted((_luminance(one), _luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _luminance(colour: Sequence[float]) -> float:
    r, g, b = _linear(colour)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def chroma(colour: Sequence[float]) -> float:
    return oklch(colour)[1]


def lab(colour: Sequence[float]) -> tuple[float, float, float]:
    """CIE L*a*b* under D65."""
    return _lab(colour[0], colour[1], colour[2])


@lru_cache(maxsize=20_000)
def _lab(red: float, green: float, blue: float) -> tuple[float, float, float]:
    r, g, b = _linear((red, green, blue))
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
    fx, fy, fz = (
        math.cbrt(t) if t > (6 / 29) ** 3 else t / (3 * (6 / 29) ** 2) + 4 / 29 for t in (value / white for value, white in zip((x, y, z), _WHITE))
    )
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(one: Sequence[float], other: Sequence[float]) -> float:
    """How far apart two colours are (CIE 1976): about 2.3 is the least an eye sees, black to white is 100."""
    return math.dist(lab(one), lab(other))


# Up to here two colours are shades of one: dembrandt calls it "shifted", and beyond it "added".
SAME_FAMILY = 15.0


def alike(one: Sequence[float], other: Sequence[float]) -> bool:
    return delta_e(one, other) <= SAME_FAMILY


class Shades:
    """Many colours, and the ones among them that are ``alike`` a given one, found without a look at each."""

    def __init__(self) -> None:
        # By cells of the colour space as wide as two shades may be apart, so the cells next to one hold all that are alike.
        self._cells: dict[tuple[int, int, int], set[tuple[_Lab, int]]] = {}

    def add(self, colour: RGB, number: int = 0) -> None:
        """``number`` is what ``of`` gives back for it."""
        at = lab(colour)
        self._cells.setdefault(_cell(at), set()).add((at, number))

    def of(self, colour: RGB) -> set[int]:
        """The numbers of the colours that are alike."""
        at = lab(colour)
        x, y, z = _cell(at)
        found: set[int] = set()
        for a, b, c in _STEPS:
            for other, number in self._cells.get((x + a, y + b, z + c), ()):
                if number not in found and math.dist(at, other) <= SAME_FAMILY:
                    found.add(number)
        return found


_STEPS = sorted(product((-1, 0, 1), repeat=3), key=lambda step: sum(map(abs, step)))


def _cell(at: _Lab) -> tuple[int, int, int]:
    return math.floor(at[0] / SAME_FAMILY), math.floor(at[1] / SAME_FAMILY), math.floor(at[2] / SAME_FAMILY)
