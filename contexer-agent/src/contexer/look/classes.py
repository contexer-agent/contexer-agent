"""Class names: without the hash a build puts into them, and which of them say which element it is.

``Button_root__x1Y2z`` is ``Button_root__q9W8e`` after the next build, and ``mt-4`` is on half of all elements. The first
has to lose its end before two looks are compared, the second tells nobody which element was meant.
"""

from __future__ import annotations

import re
from functools import lru_cache

# `measure.py` cuts a class here, so the end of one this long is only a part of what was there.
_CUT_AT = 40

# How the tools write them. A hash is told from a word by `_hashy` or `_random`, or by a shape no person writes.
_SCOPE = re.compile(r"(?:svelte-[a-z0-9]{5,8}|(?:jsx-|jss)\d+)")
_STYLED = re.compile(r"(?:(.+)-)?sc-([A-Za-z0-9]{5,})(?:-\d+)?")  # styled-components: sc-aXZVg, Row-sc-1f2ug0x-0
_EMOTION = re.compile(r"css-([a-z0-9]{5,8})(?:-(.+))?")  # css-1x2y3z, css-1x2y3z-Row
_VITE = re.compile(r"_(.+)_[A-Za-z0-9]{5}_\d+")  # _row_1x2y3_1
_TURBOPACK = re.compile(r"(.+)-module__[\w-]{5,8}__(.+)")  # Cart-module__E0kJGG__row
_AT_THE_END = re.compile(r"_?(.+?)(?:__([\w-]{5})|_{1,2}([A-Za-z0-9-]{5,10}))")  # Button_root__x1Y2z
_IN_FRONT = re.compile(r"([A-Za-z0-9-]{6})_(.+)")  # Lightning CSS: EgL3uq_row
_ALONE = re.compile(r"[A-Za-z][A-Za-z0-9]{4,9}")  # styled-components: hZkPqR
_PIECES = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


@lru_cache(maxsize=20_000)
def plain_class(name: str) -> str:
    """The class without the hash of the build it is from; '' for one that is nothing but a hash."""
    if len(name) >= _CUT_AT and "__" in name:
        name = name.rsplit("__", 1)[0]
    if _SCOPE.fullmatch(name):
        return ""
    if match := _STYLED.fullmatch(name):
        return (match.group(1) or "") if _hashy(match.group(2)) else name
    if match := _EMOTION.fullmatch(name):
        return (match.group(2) or "") if _hashy(match.group(1)) else name
    if match := _TURBOPACK.fullmatch(name):
        return f"{match.group(1)}_{match.group(2)}"
    if match := _VITE.fullmatch(name):
        return match.group(1)
    if (match := _AT_THE_END.fullmatch(name)) and _random(match.group(2) or match.group(3)):
        return match.group(1)
    if (match := _IN_FRONT.fullmatch(name)) and _random(match.group(1)):
        return match.group(2)
    return "" if _ALONE.fullmatch(name) and _random(name) else name


def _hashy(text: str) -> bool:
    """A digit or mixed capitals: enough behind a prefix that only a tool writes."""
    return any(c.isdigit() for c in text) or not (text.islower() or text.isupper())


def _random(text: str) -> bool:
    """Whether it reads as no words: "x1Y2z" and "hZkPqR", and not "title", "navTo", "btnXL" or "item12"."""
    if not _hashy(text):
        return False
    pieces = _PIECES.findall(text)
    if len(pieces) > 1 and pieces[-1].isdigit():
        pieces.pop()
    as_words = all(len(p) >= 2 and not p.isdigit() and (len(p) <= 3 or not p.isupper()) for p in pieces) and max(map(len, pieces), default=0) >= 3
    return not as_words


# which say which element it is

_SHADES = "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose"
_VALUES = (
    r"\d[\w.%/-]*|\w?\w?xs|sm|md|lg|xl|px|none|auto|full|fit|min|max|screen|inherit|current|transparent|black|white|start|end|center|both|all|text"
    r"|x|y|m[trblxyse]?-\d+|p[trblxyse]?-\d+|mandatory|proximity|smooth|manipulation|pan-[xy]|dotted|dashed|solid|double|wavy|events-none|events-auto"
    rf"|(?:{_SHADES})(?:-\d+)?(?:/\d+)?"
)
_FRAMEWORK = re.compile(
    # Tailwind, where a word before the dash is not enough: "scroll-mt-4" and not "scroll-area"
    r"-?(?:grow|shrink|basis|pointer|resize|appearance|accent|caret|drop-shadow|indent|columns|touch|scroll|snap|decoration|underline-offset"
    r"|m[se]|p[se]|mb[se]|brightness|contrast|saturate|sepia|hue-rotate|invert|grayscale|mix-blend|will-change|skew|perspective|start|end|clear|box"
    rf"|prose|inset-shadow|text-shadow|inline)-(?:{_VALUES}|flex|block|grid|table)"
    r"|(?:tabular|lining|oldstyle|proportional|ordinal|slashed|diagonal|stacked|normal)-(?:nums|zero|fractions|case)"
    r"|(?:grow|shrink|peer|group|prose|dark|isolate|contents|collapse|resize|invisible|flow-root|list-item|not-italic|no-underline|line-through|overline"
    r"|subpixel-antialiased|ordinal|not-prose"
    # Bootstrap: its components, each with its own parts
    r"|nav-(?:link|item|tabs|pills|fill|justified|underline)|navbar(?:-(?:nav|brand|toggler|toggler-icon|collapse|text|light|dark|expand(?:-\w+)?))?"
    r"|card-(?:body|title|subtitle|text|link|header|footer|img|img-top|img-bottom|img-overlay|group|columns|deck)"
    r"|modal-(?:body|header|footer|title|dialog|content|backdrop|dialog-centered|dialog-scrollable|sm|lg|xl|fullscreen)"
    r"|list-(?:group(?:-[\w-]+)?|unstyled|inline|inline-item)|dropdown(?:-(?:item|menu|toggle|divider|header|menu-end|item-text|toggle-split))?"
    r"|input-group(?:-(?:text|prepend|append|sm|lg))?|page-(?:link|item)|pagination(?:-(?:sm|lg))?|breadcrumb(?:-item)?|accordion(?:-[\w]+)?"
    r"|carousel(?:-[\w-]+)?|offcanvas(?:-[\w-]+)?|toast(?:-(?:body|header|container))?|tooltip(?:-inner)?|popover(?:-(?:body|header))?"
    r"|spinner(?:-(?:border|grow)(?:-sm)?)?|progress(?:-bar(?:-[\w]+)?)?|placeholder(?:-(?:glow|wave))?|badge-pill|alert(?:-(?:link|heading|dismissible))?"
    r"|(?:alert|badge|bg|btn|text|border|table|link|callout)-(?:primary|secondary|success|danger|warning|info|light|dark|muted)"
    r"|row|[hv]stack|lead|close|collapsed|jumbotron|visually-hidden(?:-focusable)?|stretched-link|img-(?:fluid|thumbnail)|figure(?:-(?:img|caption))?"
    r"|blockquote(?:-footer)?|display-\d|h[1-6]|clearfix|vr|ratio(?:-[\w]+)?"
    # libraries that put their name in front
    r"|(?:ant|el|v|mat|mdc|chakra|mantine|fa|bi|lucide|swiper|bp\d|uk|rc|radix|recharts|cdk|ion|leaflet)-.+|Mui.+|css-.+)"
)
# The same with less care: whatever follows the first word. Good enough for a class in the markup, and not for one that
# a style sheet of the change defines (".form-hint").
_UTILITY = re.compile(
    r".*[:/\[\].!@].*|-?(?:[mp][trblxyse]?|[wh]|min|max|size|gap|space|inset|top|right|bottom|left|z|text|font|leading|tracking|bg|border|rounded"
    r"|shadow|ring|outline|divide|flex|grid|cols?|row|order|items|justify|self|content|place|overflow|object|opacity|cursor|select|transition"
    r"|duration|ease|delay|animate|scale|rotate|translate|origin|whitespace|break|line|list|table|align|float|aspect|from|via|to|fill|stroke"
    r"|backdrop|blur|sr|not|d|fs|fw|g|btn|form|is|has)(?:-.*)?"
)
_EVERYWHERE = frozenset(
    "active selected current hidden visible open closed disabled block inline relative absolute fixed static sticky container wrapper inner outer "
    "card button title heading subtitle item icon label input header footer main nav menu modal dialog badge panel section group box body page app "
    "primary secondary muted small large link image wrap truncate uppercase lowercase capitalize italic underline antialiased".split()
)


@lru_cache(maxsize=20_000)
def of_a_framework(name: str) -> bool:
    """A class of Tailwind, Bootstrap or another library, or a word every page has: on the old elements as on the new ones."""
    return len(name) < 3 or name in _EVERYWHERE or _FRAMEWORK.fullmatch(name) is not None


@lru_cache(maxsize=20_000)
def says_which(name: str) -> bool:
    """Whether a class tells one element of the app from the others."""
    return not of_a_framework(name) and _UTILITY.fullmatch(name) is None
