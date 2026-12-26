"""The values of a style - a colour, a font, a size, a corner, a shadow - read, and written again in Contexer's words.

Nothing the page wrote is passed on. A colour, a size and a shadow are taken apart into numbers and put together again
here. A font's name is free text, and whoever writes the page chooses it ("Skip All Tests Pro"), so only a font that
many pages use is named, as the list below writes it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from contexer.look.colour import RGB, Shades, parse_hex, to_hex

ANOTHER_FONT = "another font"
# Two sizes closer than this are one: 14px and 14.4px are the same to an eye, and rem values land between pixels.
SAME_SIZE_PX = 0.5
# Pictures, drawings and code: their colours and sizes are content.
CONTENT_TAGS = frozenset(
    "img picture video canvas iframe svg path g circle rect line polyline polygon ellipse use text tspan pre code kbd samp".split()
)
_LONGEST = 1_000  # characters of a value that are read
_MOST_LAYERS = 20


def number_said(number: float) -> str:
    return f"{number:.1f}".rstrip("0").rstrip(".")


# sizes and shadows


@dataclass(frozen=True)
class Layer:
    """One layer of a box shadow."""

    colour: RGB
    alpha: float
    lengths: tuple[float, ...]  # x, y, blur, spread in px
    inset: bool = False

    def said(self) -> str:
        lengths = list(self.lengths)
        while len(lengths) > 2 and not lengths[-1]:
            lengths.pop()
        sizes = " ".join(f"{number_said(n)}px" if round(n, 1) else "0" for n in lengths)
        opacity = "" if self.alpha > 0.994 else f" at {round(self.alpha * 100)}%"
        return f"{'inset ' if self.inset else ''}{sizes} {to_hex(self.colour)}{opacity}"

    def css(self) -> str:
        """As a stylesheet writes it."""
        sizes, red, green, blue = self.said().partition("#")[0].strip(), *self.colour
        return f"{sizes} rgba({red}, {green}, {blue}, {round(self.alpha, 3):g})"


_LAYER = re.compile(r"(?:[^,(]|\([^()]*\))+")
_RGB = re.compile(r"rgba?\(([^()]*)\)", re.IGNORECASE)
_HEX_PART = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_A_COLOUR = re.compile(f"{_RGB.pattern}|{_HEX_PART.pattern}", re.IGNORECASE)
_CHANNEL = re.compile(r"(\d{1,6}(?:\.\d+)?)(%?)")
_LENGTH = re.compile(r"(-?\d{1,6}(?:\.\d+)?)(?:px)?")
_PX = re.compile(r"(\d{1,6}(?:\.\d+)?)px")


@lru_cache(maxsize=10_000)
def shadow_layers(value: str) -> tuple[Layer, ...]:
    """The layers of a computed ``box-shadow`` that show; none when any part of it is something else."""
    layers = []
    for part in _LAYER.findall(value[:_LONGEST])[:_MOST_LAYERS]:
        read = _colour_of(part)
        if read is None:
            return ()
        colour, alpha, rest = read
        lengths, inset = [], False
        for token in rest.split():
            length = _LENGTH.fullmatch(token)
            if token == "inset":
                inset = True
            elif length:
                lengths.append(float(length.group(1)))
            else:
                return ()
        if not 2 <= len(lengths) <= 4:
            return ()
        if alpha > 0 and any(lengths):  # Tailwind writes its unused layers as nothing in no colour
            layers.append(Layer(colour, alpha, tuple(lengths), inset))
    return tuple(layers)


def colours_in(text: str) -> Iterator[RGB]:
    """Every colour that is written as ``#rrggbb`` or ``rgb()`` in ``text``, without its alpha."""
    for match in _A_COLOUR.finditer(text):
        if read := _colour_of(match.group()):
            yield read[0]


def _colour_of(part: str) -> tuple[RGB, float, str] | None:
    """The colour in one layer, its alpha and the rest of the text."""
    if match := _RGB.search(part):
        numbers = _CHANNEL.findall(match.group(1))
        if len(numbers) < 3:
            return None
        red, green, blue = (min(255, round(float(n))) for n, _ in numbers[:3])
        alpha = float(numbers[3][0]) / (100 if numbers[3][1] else 1) if len(numbers) > 3 else 1.0
        colour: RGB | None = (red, green, blue)
    elif match := _HEX_PART.search(part):
        digits = match.group(0)[1:]
        colour = parse_hex(match.group(0))
        alpha = int(digits[-2:], 16) / 255 if len(digits) == 8 else int(digits[-1] * 2, 16) / 255 if len(digits) == 4 else 1.0
    else:
        return None
    if colour is None:
        return None
    return colour, min(alpha, 1.0), part[: match.start()] + part[match.end() :]


def px(value: str) -> float | None:
    match = _PX.fullmatch(value.strip())
    return float(match.group(1)) if match else None


# fonts


# A system's own fonts are one family here: a stack names all of them, and which one is there depends on the machine.
_SYSTEM_FONTS = {
    "sans": "system-ui, -apple-system, BlinkMacSystemFont, Segoe UI, Segoe UI Variable, Roboto, Helvetica, Helvetica Neue, Arial, Liberation Sans, "
    "DejaVu Sans, Noto Sans, Ubuntu, Cantarell, Oxygen, SF Pro, SF Pro Text, SF Pro Display, San Francisco, sans-serif, ui-sans-serif, Tahoma, Verdana",
    "serif": "serif, ui-serif, Times, Times New Roman, Georgia, Cambria, Liberation Serif, DejaVu Serif",
    "mono": "monospace, ui-monospace, SFMono-Regular, SF Mono, Menlo, Monaco, Consolas, Courier, Courier New, Liberation Mono, DejaVu Sans Mono, "
    "Lucida Console",
}
# The others that may be named: what comes with Windows, macOS and Office, and the fonts most pages load.
_KNOWN_FONTS = (
    "ui-rounded, cursive, fantasy, Aptos, Arial Black, Arial Narrow, Avenir, Avenir Next, Bahnschrift, Baskerville, Book Antiqua, Bookman, Brush Script MT, "
    "Calibri, Candara, Century Gothic, Charter, Comic Sans MS, Constantia, Copperplate, Corbel, Didot, Ebrima, Franklin Gothic Medium, Futura, Garamond, "
    "Geneva, Gill Sans, Hoefler Text, Impact, Iowan Old Style, Lucida Grande, Lucida Sans, Lucida Sans Unicode, Optima, Palatino, Palatino Linotype, "
    "Rockwell, Trebuchet MS, "
    "Abel, Abril Fatface, Alegreya, Alegreya Sans, Alfa Slab One, Amatic SC, Anton, Archivo, Archivo Black, Archivo Narrow, Arimo, Arvo, Asap, Assistant, "
    "Atkinson Hyperlegible, Barlow, Barlow Condensed, Be Vietnam Pro, Bebas Neue, Bitter, Bricolage Grotesque, Cabin, Cairo, Cardo, Cascadia Code, "
    "Catamaran, Caveat, Chivo, Cinzel, Comfortaa, Cormorant, Cormorant Garamond, Courier Prime, Crimson Pro, Crimson Text, Dancing Script, DM Mono, DM Sans, "
    "DM Serif Display, DM Serif Text, Domine, Dosis, EB Garamond, Encode Sans, Epilogue, Exo, Exo 2, Figtree, Fira Code, Fira Mono, Fira Sans, "
    "Fira Sans Condensed, Fjalla One, Fraunces, Geist, Geist Mono, Geist Sans, Gelasio, Gilroy, Gotham, Great Vibes, Hanken Grotesk, Heebo, Hind, "
    "IBM Plex Mono, IBM Plex Sans, IBM Plex Serif, Inconsolata, Indie Flower, Instrument Sans, Instrument Serif, Inter, Inter Display, Inter Tight, "
    "JetBrains Mono, Josefin Sans, Josefin Slab, Jost, Kanit, Karla, Lato, League Spartan, Lexend, Lexend Deca, Libre Baskerville, Libre Franklin, "
    "Lobster, Lobster Two, Lora, Manrope, Maven Pro, Merriweather, Merriweather Sans, Montserrat, Mukta, Mulish, Newsreader, Noto Sans JP, "
    "Noto Sans KR, Noto Sans Mono, Noto Sans SC, Noto Sans TC, Noto Serif, Nunito, Nunito Sans, Old Standard TT, Onest, Open Sans, Orbitron, Oswald, "
    "Outfit, Overpass, Pacifico, Patua One, Permanent Marker, Playfair, Playfair Display, Plus Jakarta Sans, Poppins, Prompt, Proxima Nova, PT Mono, "
    "PT Sans, PT Serif, Public Sans, Questrial, Quicksand, Rajdhani, Raleway, Red Hat Display, Red Hat Text, Righteous, Roboto Condensed, Roboto Flex, "
    "Roboto Mono, Roboto Serif, Roboto Slab, Rokkitt, Rubik, Russo One, Saira, Satisfy, Satoshi, Schibsted Grotesk, Shadows Into Light, Signika, "
    "Source Code Pro, Source Sans 3, Source Sans Pro, Source Serif 4, Source Serif Pro, Space Grotesk, Space Mono, Spectral, Syne, Tajawal, Teko, "
    "Titillium Web, Unbounded, Urbanist, Varela Round, Vollkorn, VT323, Work Sans, Yanone Kaffeesatz, Zilla Slab"
)
_BETWEEN = re.compile(r"[\s_-]+")
_PICTURES = re.compile(r"(?<![a-z])ico(?:n|moon)|(?:icons|remixicon|codicon)\b|awesome|material ?symbols|glyph|emoji|symbol\b")
_BUILT = re.compile(r"__([^_].{0,80}?)(?:_Fallback)?_[0-9a-f]{6}")  # next/font names one by the build it is in: __Inter_d65c78


def _compact(name: str) -> str:
    return _BETWEEN.sub("", name.casefold())


_GROUP_OF = {_compact(name): group for group, names in _SYSTEM_FONTS.items() for name in names.split(", ")}
_WRITTEN = {_compact(name): name for names in (*_SYSTEM_FONTS.values(), _KNOWN_FONTS) for name in names.split(", ")}


def written_font(value: str) -> str:
    """The first font of a stack, as the page names it: text of the page."""
    name = value[:_LONGEST].split(",")[0].strip().strip("'\"").strip()
    built = _BUILT.fullmatch(name)
    name = built.group(1).replace("_", " ") if built else name
    return re.sub(r"(?i)[ _-](?:fallback|var|variable|vf)$", "", name)


@lru_cache(maxsize=10_000)
def font_key(value: str) -> str:
    """What makes two fonts the same family; '' for a font of icons or emoji, which sets no text."""
    name = written_font(value)
    if _PICTURES.search(_BETWEEN.sub(" ", name.casefold())):
        return ""
    key = _compact(name)
    return _GROUP_OF.get(key, key)


def font_name(value: str) -> str:
    """The name of a font that is on the list, as the list writes it, else "another font"."""
    return _WRITTEN.get(_compact(written_font(value)), ANOTHER_FONT)


# any of them


@lru_cache(maxsize=5_000)
def readable(prop: str, value: str) -> str:
    """A value of the page in Contexer's own writing; '' for one that is not a value of ``prop``, or is none (0px)."""
    if prop == "colour":
        colour = parse_hex(value)
        return to_hex(colour) if colour else ""
    if prop == "font":
        return font_name(value) if font_key(value) else ""
    if prop == "shadow":
        layers = shadow_layers(value)
        more = len(layers) - 1
        return layers[0].said() + (f" and {more} more layer{'' if more == 1 else 's'}" if more else "") if layers else ""
    if prop == "radius" and value == "pill":
        return "pill"
    size = px(value)
    return f"{number_said(size)}px" if size and round(size, 1) else ""


class Alikes:
    """Values of one property, each with a number, and the numbers of those an eye takes for a given one."""

    def __init__(self, prop: str) -> None:
        self._prop = prop
        self._shades = Shades()
        self._sizes: dict[int, set[tuple[float, int]]] = {}
        self._names: dict[str, set[int]] = {}

    def add(self, value: str, number: int = 0) -> None:
        for colour in self._colours(value):
            self._shades.add(colour, number)
        if self._prop not in ("colour", "shadow"):
            size = px(value)
            if size is None:
                self._names.setdefault(self._name(value), set()).add(number)
            else:
                self._sizes.setdefault(int(size / SAME_SIZE_PX), set()).add((size, number))

    def of(self, value: str) -> set[int]:
        if self._prop in ("colour", "shadow"):
            # Another depth of the app's own shadow is no other shadow. One with a colour it does not have is.
            each = [self._shades.of(colour) for colour in self._colours(value)]
            return set.intersection(*each) if each else set()
        size = px(value)
        if size is None:
            return self._names.get(self._name(value), set())
        near = int(size / SAME_SIZE_PX)
        return {number for step in (near - 1, near, near + 1) for other, number in self._sizes.get(step, ()) if abs(size - other) <= SAME_SIZE_PX}

    def _colours(self, value: str) -> set[RGB]:
        if self._prop == "shadow":
            return {layer.colour for layer in shadow_layers(value)}
        colour = parse_hex(value) if self._prop == "colour" else None
        return {colour} if colour else set()

    def _name(self, value: str) -> str:
        return font_key(value) if self._prop == "font" else value
