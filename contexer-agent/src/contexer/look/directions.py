"""The looks an app can be given in place of a generated one: which values are allowed, a list made by hand, and the app's own.

A look here is a :class:`Direction`: colours, two fonts, a scale, corners, and one *device*, the thing it is recognised by.
Taking the gradients out of a page leaves a grey page. What replaces them has to be a choice, so each look below comes from
something people have made well for a long time (a timetable, a ledger, a ticket), and its device does a job on the page.

Whoever proposes one, it is code that lets it through (:func:`problems_of`), and the coding agent is told only values code
checked and sentences written here (:func:`for_the_coder`). A name and an idea may be a model's: a person reads them, and
they go no further. Pure: no browser, no model, no file.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import combinations, pairwise

from pydantic import BaseModel, Field

from contexer.contract.restyle import BEFORE_THAT, Direction, Palette, Restyle, Today
from contexer.look.colour import delta_e, oklch, parse_hex, to_hex
from contexer.look.models import Element, Look, Looks, PageFacts, Used
from contexer.look.parts import page_ground, values_of_today
from contexer.look.rules import COLOURED, PURPLE_HUES, is_purple
from contexer.look.strays import Colours, StyleValues
from contexer.look.values import ANOTHER_FONT, font_key, font_name, px, shadow_layers
from contexer.oneline import drawn

# -- fonts -------------------------------------------------------------------------------------------------------------

# A name for a kind of letter, and the fonts of that kind that come with a system: nothing is downloaded, so nothing is
# late, and no page looks like the last hundred because of its font. In each stack there is one for Windows (without
# Office), macOS and iOS, Linux and Android. The first ones may come with Office only: they are the better ones where
# they are there.
FONTS: dict[str, str] = {
    "book serif": "Charter, 'Bitstream Charter', 'Sitka Text', Cambria, 'Noto Serif', 'DejaVu Serif', serif",
    "news serif": "Georgia, 'Gelasio', 'Noto Serif', 'DejaVu Serif', serif",
    "old style": "'Iowan Old Style', 'Palatino Linotype', Palatino, 'URW Palladio L', P052, 'Noto Serif', serif",
    "slab": "Rockwell, 'Rockwell Nova', 'Roboto Slab', 'Sitka Small', 'DejaVu Serif', 'Noto Serif', serif",
    "typewriter": "'American Typewriter', 'Courier Prime', 'Courier New', 'Liberation Mono', serif-monospace, monospace",
    "mono": "ui-monospace, 'Cascadia Mono', Menlo, Consolas, 'DejaVu Sans Mono', 'Roboto Mono', monospace",
    "grotesque": "'Helvetica Neue', Helvetica, Arial, 'Nimbus Sans', 'Liberation Sans', Roboto, sans-serif",
    "gothic": "'Franklin Gothic Medium', 'Libre Franklin', 'News Gothic MT', 'Helvetica Neue', 'Nimbus Sans', Roboto, sans-serif",
    "humanist": "Seravek, 'Gill Sans Nova', 'Gill Sans', Calibri, 'Noto Sans', 'DejaVu Sans', Roboto, sans-serif",
    "flared": "Optima, Candara, 'Noto Sans', 'DejaVu Sans', Roboto, sans-serif",
    "geometric": "'Avenir Next', Avenir, 'Century Gothic', 'URW Gothic', Corbel, Roboto, sans-serif",
    "industrial": "Bahnschrift, 'DIN Alternate', 'Nimbus Sans', 'Liberation Sans', Roboto, sans-serif",
    "condensed": "'DIN Condensed', Bahnschrift, 'Avenir Next Condensed', 'Arial Narrow', 'Nimbus Sans Narrow', 'Roboto Condensed', sans-serif-condensed, sans-serif",
    "wide": "Verdana, 'DejaVu Sans', 'Noto Sans', Roboto, sans-serif",
    "system": "system-ui, 'Segoe UI', Roboto, 'Noto Sans', sans-serif",
}
# Bahnschrift has its narrow letters in the same file: they are asked for by width.
_NARROW = "condensed"
# What generated pages are set in, whoever loads it.
_WORN_OUT_FONTS = frozenset({"Inter", "Inter Tight", "Inter Display"})
_SERIF = re.compile(
    r"\b(?:Serif|Slab|Times|Georgia|Cambria|Constantia|Charter|Palatino|Baskerville|Bookman|Garamond|Didot|Rockwell|Lora|Merriweather|Playfair|"
    r"Crimson|Fraunces|Newsreader|Spectral|Bitter|Arvo|Domine|Vollkorn|Alegreya|Cardo|Cormorant|Gelasio|Hoefler|Iowan|Antiqua)\b"
)
_MONO = re.compile(r"\b(?:Mono|Code|Consolas|Menlo|Monaco|Courier|Inconsolata|Console)\b|monospace")


def font_stack(name: str) -> str:
    """The CSS of a font of a direction. For one the app has itself its known name; '' where only the project can name it."""
    if name in FONTS:
        return FONTS[name]
    known = font_name(name)
    if known == ANOTHER_FONT:
        return ""
    generic = "monospace" if _MONO.search(known) else "serif" if _SERIF.search(known) and "Sans" not in known else "sans-serif"
    if known == generic:
        return known
    return f"{known if re.fullmatch('[A-Za-z-]+', known) else repr(known)}, {generic}"


# -- devices -----------------------------------------------------------------------------------------------------------

# What a look is recognised by, as the coding agent is told it. Each one orders the page or makes something quicker to
# find, uses what the page has already, and can be built in plain CSS. None changes a letter of the text: a check reads
# the page as it is rendered, and `text-transform` would change what it reads.
DEVICES: dict[str, str] = {
    "hairlines": (
        "Hairlines and no boxes. Rows, list items and sections are parted by one 1px rule in `line` and by white space; nothing stands in a "
        "bordered or filled panel. The first rule of a list or table is in `ink`, so that the eye finds where it begins."
    ),
    "section rules": (
        "A heavy rule opens each section: 4px in `ink`, over the section's full width, with square ends. The section's title stands small and "
        "bold under it in a narrow column at the left, and the content in the wide column beside it. On a phone the title stands above."
    ),
    "account columns": (
        "Figures under each other, in a table or a list, are set like an account: aligned right in tabular figures, in a column of their own with "
        "a 1px rule in `line` at its left over the whole height. A total has a 1px rule in `ink` above it and a double one (3px double) below. A "
        "figure that stands alone, in a box or a sentence, is no column and gets no rule."
    ),
    "index column": (
        "In a table or a list each row begins with what people look it up by: its time, date, number or code where it has one, else its name. That stands alone in "
        "a column of fixed width at the left, in the heading font, bold and one size larger, and all other text starts at the second column."
    ),
    "one block of colour": (
        "One block of flat `accent` holds the page's main action: its field and its button, with the text in `on-accent` and the button turned "
        "round (`on-accent` behind, `accent` for its words). No other part of the page has a coloured background."
    ),
    "form cells": (
        "Fields and facts are the cells of a printed form: the label small in the cell's top left corner, the value under it, and cells that "
        "touch share one border, with no gap between them. A field has no second box inside its cell; the whole cell shows the focus."
    ),
    "folder tabs": (
        "The title of each panel stands on a tab: a small box at the panel's top left corner, in the panel's own `surface`, joined to it with no "
        "line between the two. Tabs of a menu are built alike: the open one is joined to the panel, the others are set back in `paper`."
    ),
    "bands": (
        "Rows are told apart by bands: every second row has a flat background in `surface`, edge to edge, and there is no rule and no border "
        "anywhere between rows. Columns line up from band to band. A panel is a band too, not a box."
    ),
    "leaders": (
        "In a list of names with one number, price or time each, a dotted line leads the eye from the name to it at the right edge, as on a "
        "menu: 2px dots in `muted` on the baseline, filling the space between the two. Those rows have no other rule or box."
    ),
    "a line with stops": (
        "Things that come in an order (steps, days, messages, a history) hang on one 3px vertical line in `accent` at their left, with a round "
        "13px stop on it at the first line of each. A stop is filled where something is done or current and open where it is not."
    ),
    "stamps": (
        "States such as open, paid or late look stamped: bold, letter-spaced small capitals (`font-variant-caps: all-small-caps`) in a square 2px "
        "frame, frame and word in one colour with no fill. Nothing else on the page is framed like that, so states are found at a glance."
    ),
    "large figures": (
        "The figure is the headline: in each block the number that matters is its largest text, in the heading font with a line height of 1, and "
        "what it counts stands small in `muted` directly under it. Figures stand on the page itself, without a box or an icon."
    ),
    "a line inside the edge": (
        "Panels have a second line inside their edge, as an enamel sign has: a 1px outline in `line`, 5px inside the border and following its "
        "corners (`outline` with a negative `outline-offset`). The main button has it too, in `on-accent`. Nothing else is framed twice."
    ),
    "titles set into the border": (
        "The title of each panel is set into its top border, as the legend of a fieldset is: small, bold, on the page's own background, with "
        "the border broken behind it. Panels have a 2px border in `line` and no background of their own."
    ),
    "one very large title": (
        "The page's title is very large: the largest size of the scale, line height 0.95, letter spacing -0.03em, starting at the left edge and "
        "free to break into two lines; on a phone it shrinks with the screen (`min()` with `vw`). Everything else keeps to the two smallest sizes."
    ),
    "newspaper columns": (
        "Things alike that are there to be read stand side by side in columns parted by 1px vertical rules, as in a newspaper, with no boxes "
        "and equal space on both sides of a rule. The page's name stands between a 3px and a 1px rule. On a phone the columns follow each other, parted by rules across."
    ),
    "tickets": (
        "A thing to choose from that has a price, a time or a state is a ticket: what it is on the left, and that on a stub at the right, behind a 2px dashed "
        "line that runs from edge to edge of the ticket. On a phone the stub stays at the right if it fits, else it stands below the dashed line."
    ),
    "lines to write on": (
        "A field is a line to write on: no box and no background, only a 2px bottom border in `ink`, which turns `accent` with the focus. "
        "Second actions are underlined words, not boxes. So the one filled button on the page is the main one."
    ),
    "notes in the margin": (
        "What belongs to something without being it (a date, an author, a hint, a state) stands in a narrow margin column at the left, small, "
        "in `muted`, on the same baseline as what it belongs to. The main column holds only the thing itself, at most 65 characters wide."
    ),
}

# -- the ones made by hand ---------------------------------------------------------------------------------------------

GENERAL = "general"  # nobody can tell what the app is
# What an app is about, as far as it matters for a look. `app_kind` tells; the order settles a tie.
KINDS: tuple[str, ...] = ("money", "health", "booking", "shop", "developer", "planning", "data", "reading", "admin", "community", GENERAL)


def _palette(colours: str) -> Palette:
    return Palette(**dict(zip(Palette.model_fields, (f"#{colour}" for colour in colours.split()), strict=True)))


# Paper, surface, ink, muted, line, accent, on accent. Then heading font, text font, sizes, weights, corners, border.
_BY_HAND: tuple[tuple[Direction, str], ...] = (
    (
        Direction(
            name="Timetable",
            idea="The yellow departures sheet on a station wall: black on yellow, and the time always first.",
            light=_palette("ffd83a fff0ad 17130a 4f4214 b08e14 123a7a ffffff"),
            dark=_palette("2b2508 383112 f7edcb c4b68a 5e5426 ffd23f 1c1a12"),
            heading_font="industrial",
            body_font="grotesque",
            sizes=[13, 16, 20, 36],
            weights=[400, 700],
            density="compact",
            device="index column",
        ),
        "booking planning data admin",
    ),
    (
        Direction(
            name="Ledger",
            idea="An account book: green-tinted paper, red ink for what you can act on, and figures that line up to the last digit.",
            light=_palette("e2eddd f6faf3 15241a 465a4c a3bd9f 9d1c2c ffffff"),
            dark=_palette("131b16 1c2721 e1ece2 9cb2a1 3a4d40 ff9d9d 32070c"),
            heading_font="book serif",
            body_font="book serif",
            sizes=[13, 16, 19, 28],
            weights=[400, 700],
            density="compact",
            device="account columns",
        ),
        "money data admin",
    ),
    (
        Direction(
            name="Carbon copy",
            idea="The pink sheet under the form: everything in the blue of carbon paper, every answer in a cell of its own.",
            light=_palette("f9dde1 fff4f5 16264f 47557f 8d99bf 1b4aa8 ffffff"),
            dark=_palette("151a2b 1e253c e0e6f7 a6b1d1 414d73 9dbdff 0b1a3d"),
            heading_font="gothic",
            body_font="grotesque",
            sizes=[12, 16, 20, 30],
            weights=[400, 700],
            radius=2,
            density="regular",
            device="form cells",
        ),
        "admin health booking money planning",
    ),
    (
        Direction(
            name="Green bar",
            idea="Continuous computer paper: one typewriter-width font, pale green bands, not a single line.",
            light=_palette("ffffff d9eedb 101c15 43554a a9cdaf 0a6a3c ffffff"),
            dark=_palette("0f1612 1a2a1f d9ebdc 93b09a 31503b 6fdc9a 06210f"),
            heading_font="mono",
            body_font="mono",
            sizes=[13, 15, 18, 26],
            weights=[400, 700],
            border=0,
            density="compact",
            device="bands",
        ),
        "developer data money",
    ),
    (
        Direction(
            name="Wine list",
            idea="A good restaurant's card: one wine-red ink on white, room around every line, dots that lead to the price.",
            light=_palette("ffffff faf0f2 3d0c1a 7a4452 dfc6cd 8c1238 ffffff"),
            dark=_palette("250a11 34121c f8e7eb d0a5b1 5f2f3c f5a5b9 3a0715"),
            heading_font="old style",
            body_font="old style",
            sizes=[14, 17, 22, 40],
            weights=[400, 600],
            radius=2,
            density="roomy",
            device="leaders",
        ),
        "shop reading booking",
    ),
    (
        Direction(
            name="Enamel",
            idea="Blue and white like a street sign: firm, glossy without a shine, a second line inside every edge.",
            light=_palette("e6eef7 ffffff 0b2545 42587a 5f8fcb 0b4da2 ffffff"),
            dark=_palette("08182c 0f2542 e8f1fb 9fb6d3 3f6ea8 8cc0ff 06203f"),
            heading_font="geometric",
            body_font="geometric",
            sizes=[13, 16, 21, 34],
            weights=[400, 700],
            radius=10,
            border=2,
            density="regular",
            device="a line inside the edge",
        ),
        "shop booking money general",
    ),
    (
        Direction(
            name="Filing cabinet",
            idea="Grey-green steel and buff folders: every part of the page has its tab, and one is pulled forward.",
            light=_palette("c6cfc6 f5e6bd 22251e 494d40 8b9079 1a5652 ffffff"),
            dark=_palette("1a1e1b 2d2c21 eee8d3 b5b29d 5b5c4d 8fd0c6 0d2a27"),
            heading_font="slab",
            body_font="humanist",
            sizes=[14, 17, 20, 30],
            weights=[400, 700],
            radius=6,
            density="regular",
            device="folder tabs",
        ),
        "admin data planning developer general",
    ),
    (
        Direction(
            name="Parcel post",
            idea="Brown paper, white labels, airmail blue, and a stamp on everything that has a state.",
            light=_palette("d9c097 f6ecd9 2a1c0e 564021 8f7145 17457d ffffff"),
            dark=_palette("221912 31261c f2e5d0 c2ac8d 6b5537 9fc4f2 0d2138"),
            heading_font="slab",
            body_font="grotesque",
            sizes=[13, 16, 20, 32],
            weights=[400, 700],
            radius=3,
            border=2,
            density="regular",
            device="stamps",
        ),
        "shop admin planning",
    ),
    (
        Direction(
            name="Morning paper",
            idea="Newsprint grey, black ink and one spot of vermilion: columns with a fine rule between them.",
            light=_palette("ecedea ffffff 161616 545651 b1b4ad b02a12 ffffff"),
            dark=_palette("191a19 232523 eeeeea a9aca6 474a46 ff9b85 330c03"),
            heading_font="news serif",
            body_font="news serif",
            sizes=[13, 17, 21, 42],
            weights=[400, 700],
            density="regular",
            device="newspaper columns",
        ),
        "reading community money general",
    ),
    (
        Direction(
            name="Playbill",
            idea="A poster pasted on a wall: orange paper, black type, a second ink in dark blue, and a title you can read from across the street.",
            light=_palette("ff8a4c ffa473 140d08 3d2413 9c4a1d 0a2f5e ffd9c2"),
            dark=_palette("31180b 402314 ffe9dc d8b39c 6d4932 ff9a5f 1d130d"),
            heading_font="gothic",
            body_font="grotesque",
            sizes=[14, 17, 60],
            weights=[400, 700],
            border=2,
            density="regular",
            device="one very large title",
        ),
        "community reading shop",
    ),
    (
        Direction(
            name="Scoreboard",
            idea="The number is the news: tall narrow figures on cool white, with one raspberry red for what can be pressed.",
            light=_palette("f1f3f6 ffffff 13171d 515a66 c3cad3 a80f4c ffffff"),
            dark=_palette("0f1b2e 1a2840 eef1f5 a6b2c4 3d4d68 ff8fb4 3b0319"),
            heading_font="condensed",
            body_font="grotesque",
            sizes=[13, 16, 22, 52],
            weights=[400, 700],
            radius=4,
            density="regular",
            device="large figures",
        ),
        "data health money developer",
    ),
    (
        Direction(
            name="Box office",
            idea="Burgundy curtain and brass: a dark page with every choice printed on a ticket with a stub.",
            light=_palette("4a0f1e 5d1a2b fbeadf e3b9ad 8d4a56 f3c26b 3a0b16"),
            dark=_palette("23080f 32101a f9e6dc d0a79d 6b3540 f3c26b 2b0810"),
            heading_font="book serif",
            body_font="humanist",
            sizes=[14, 17, 22, 38],
            weights=[400, 700],
            radius=8,
            density="roomy",
            device="tickets",
        ),
        "booking community shop",
    ),
    (
        Direction(
            name="Route map",
            idea="A line with stops, as over a train door: where you are, what comes next, nothing else.",
            light=_palette("ffffff eaf3f1 0f2430 48606c bdd0d2 00705c ffffff"),
            dark=_palette("0f191e 18262c e6eff1 9db2b9 38505a 5fd6b8 03261e"),
            heading_font="humanist",
            body_font="humanist",
            sizes=[14, 17, 22, 32],
            weights=[400, 700],
            radius=12,
            border=2,
            density="roomy",
            device="a line with stops",
        ),
        "booking health planning developer general",
    ),
    (
        Direction(
            name="Lido",
            idea="Swimming-pool turquoise with one red ring on the water: a field is a line, the rest is air.",
            light=_palette("a9deda d5f0ed 0b2a35 2c4f59 5aa5a3 9c1230 ffffff"),
            dark=_palette("0b2229 133039 e0f3f2 9cc0c2 2f5a62 ff9aa8 37060f"),
            heading_font="flared",
            body_font="flared",
            sizes=[14, 17, 21, 44],
            weights=[400, 700],
            density="roomy",
            device="lines to write on",
        ),
        "planning reading community health general",
    ),
    (
        Direction(
            name="Field guide",
            idea="Lichen green and kingfisher blue: a naturalist's notes, with the small print in the margin where it belongs.",
            light=_palette("e4e9d3 f6f8ec 212a1b 525d48 b4bf9d 0f5a75 ffffff"),
            dark=_palette("171c14 22291e e9eedd a9b49b 46523c 86cbe6 05242f"),
            heading_font="old style",
            body_font="humanist",
            sizes=[14, 17, 23, 36],
            weights=[400, 600],
            radius=3,
            density="roomy",
            device="notes in the margin",
        ),
        "reading health shop",
    ),
    (
        Direction(
            name="Haberdashery",
            idea="Powder blue and chocolate brown, soft corners, and one flat block of colour where the buying is done.",
            light=_palette("d3e4ec eef6f9 33190f 684537 a89a94 7a2f14 fff1e8"),
            dark=_palette("1b1512 2a211c f4e8e0 c4aea2 574740 a9d3e6 12262f"),
            heading_font="geometric",
            body_font="geometric",
            sizes=[14, 16, 21, 36],
            weights=[400, 700],
            radius=18,
            border=0,
            density="roomy",
            device="one block of colour",
        ),
        "shop booking community",
    ),
    (
        Direction(
            name="Workshop",
            idea="Concrete, black outlines and safety orange: the back of a machine, where everything is labelled.",
            light=_palette("dcdedb eff0ee 191b19 4c504b 191b19 a33a00 ffffff"),
            dark=_palette("2a2c2b 363938 eceeeb b4b8b3 8b908a ff9d5c 2d1000"),
            heading_font="condensed",
            body_font="mono",
            sizes=[13, 15, 20, 32],
            weights=[400, 700],
            border=2,
            density="compact",
            device="titles set into the border",
        ),
        "developer admin data",
    ),
    (
        Direction(
            name="Centre court",
            idea="Grass, white lines and the yellow of the ball: a green page that is easy to read and hard to forget.",
            light=_palette("17593f 1f6a4c ffffff cfe6d8 6fae8e f4ef6b 143a28"),
            dark=_palette("0c2a1e 14382a f2faf5 a9ccb9 3a6b54 f4ef6b 143a28"),
            heading_font="wide",
            body_font="wide",
            sizes=[13, 15, 18, 30],
            weights=[400, 700],
            density="regular",
            device="section rules",
        ),
        "community health shop",
    ),
    (
        Direction(
            name="Dispensary",
            idea="Mint walls and brown glass: calm, clean, ruled with the finest line, nothing in a box.",
            light=_palette("dff0e8 f5fbf8 16302a 48605a a9c9bd 7d4304 ffffff"),
            dark=_palette("121c19 1b2925 e3efea 9fb5ad 37504a f0b26b 2e1700"),
            heading_font="flared",
            body_font="system",
            sizes=[13, 16, 20, 32],
            weights=[400, 600],
            radius=5,
            density="roomy",
            device="hairlines",
        ),
        "health booking planning general",
    ),
)
CURATED: tuple[Direction, ...] = tuple(direction for direction, _ in _BY_HAND)
_SUITS = {direction.name: tuple(kinds.split()) for direction, kinds in _BY_HAND}


def suits(direction: Direction) -> tuple[str, ...]:
    """The kinds of app a look made by hand is meant for; none for any other."""
    return _SUITS.get(direction.name, ()) if direction.source == "curated" else ()


def suited(kind_of_app: str, taken: Sequence[Direction] = (), *, seed: str = "") -> list[Direction]:
    """Three looks made by hand that suit the kind of app and differ from each other and from the ones in ``taken``.

    ``seed`` is the app's name: the same app is offered the same three each time, and another app others. ``taken`` holds
    what was offered already or stands beside them; it is not offered again. Where too few that suit are left, looks for
    other apps fill up, and where none is left there are fewer than three.
    """
    kind = kind_of_app if kind_of_app in KINDS else GENERAL
    gone = {direction.name for direction in taken}
    left = [direction for direction in CURATED if direction.name not in gone]
    chosen: list[Direction] = []
    while left and len(chosen) < 3:
        beside = [*taken, *chosen]
        fitting = [d for d in left if kind in suits(d)] or left
        apart = [d for d in fitting if all(unlike(d, other) for other in chosen)] or fitting
        best = max(apart, key=lambda d: min((_apart(d, other) for other in beside), default=0.0) + 2 * _drawn_by(seed, d.name))
        chosen.append(best)
        left.remove(best)
    return chosen


def _drawn_by(seed: str, name: str) -> float:
    """A number from 0 to 1 that is always the same for the two."""
    return int.from_bytes(hashlib.sha256(f"{seed}\0{name}".encode()).digest()[:4], "big") / 2**32


def unlike(one: Direction, other: Direction, *, asked: bool = False) -> bool:
    """Whether a person has a choice between the two: another device, and more that differs than the colours.

    ``asked``: their own words may have settled the colours and the letters of both. Then one thing beside the device is enough.
    """
    return one.device != other.device and _apart(one, other) >= (2.5 if asked else 3.0)


def nearly_the_same(one: Direction, other: Direction) -> bool:
    """Whether a person who asks for others has seen this one: little differs beside the device, or nothing but it."""
    return _apart(one, other) < (2.0 if one.device == other.device else 2.5)


def the_same(one: Direction, other: Direction) -> bool:
    """Whether an eye finds nothing that differs. Who says "this one, with a green button" asks for a look they have seen."""
    values = ("device", "heading_font", "body_font", "sizes", "weights", "radius", "border", "shadow", "density")
    if any(getattr(one, value) != getattr(other, value) for value in values):
        return False
    pairs = [(one.light, other.light), *([(one.dark, other.dark)] if one.dark and other.dark else [])]
    return all(_one_colour(then, now.model_dump()[name]) for was, now in pairs for name, then in was.model_dump().items())


def builds_on(one: Direction, other: Direction) -> bool:
    """Whether the one is the other with something changed: its letters, and its page or its accent."""
    letters = (one.heading_font, one.body_font) == (other.heading_font, other.body_font)
    return letters and (_one_colour(one.light.paper, other.light.paper) or _one_colour(one.light.accent, other.light.accent))


def _one_colour(one: str, other: str) -> bool:
    return delta_e(_rgb(one), _rgb(other)) < _ONE_COLOUR


def _apart(one: Direction, other: Direction) -> float:
    """How much two looks differ. The weights are ours: a device and a heading font are seen first, a border last."""
    paper = delta_e(_rgb(one.light.paper), _rgb(other.light.paper))
    accent = delta_e(_rgb(one.light.accent), _rgb(other.light.accent))
    return (
        2.0 * (one.device != other.device)
        + 1.0 * (one.heading_font != other.heading_font)
        + 0.5 * (one.body_font != other.body_font)
        + 0.5 * (abs(one.radius - other.radius) >= 6)
        + 0.5 * (one.density != other.density)
        + min(paper / 25, 1.5)
        + min(accent / 50, 1.0)
    )


# -- what the app is ---------------------------------------------------------------------------------------------------


class AppWords(BaseModel):
    """The app's own words, masked and cut where they were read. Page text: data, for a sheet or an untrusted block."""

    headings: list[str] = Field(default_factory=list)
    items: list[str] = Field(default_factory=list)  # what its lists and tables hold
    buttons: list[str] = Field(default_factory=list)
    fields: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)

    def all(self) -> list[str]:
        return [*self.headings, *self.buttons, *self.fields, *self.links, *self.items]


def words_of(looks: Looks) -> AppWords:
    """The words among the elements that were measured, each once. A look names few of them: whoever knows more adds them."""
    words = AppWords()
    for element in _elements(looks):
        role = element.role or element.tag
        home = (
            words.headings if role == "heading" or re.fullmatch("h[1-6]", element.tag)
            else words.buttons if role in ("button", "tab", "menuitem")
            else words.links if role in ("link", "a")
            else words.fields if role in ("textbox", "searchbox", "combobox", "spinbutton", "input", "select", "textarea")
            else words.items if element.tag in ("li", "td", "dt", "dd", "article")
            else None
        )  # fmt: skip
        if home is not None and element.name and element.name not in home:
            home.append(element.name)
    return words


def _elements(looks: Looks) -> Iterator[Element]:
    for look in looks.looks:
        if not look.missing:
            for page in look.pages:
                yield from (one.element for part in (page.used, page.problems, page.decor) for one in part)


# English only: the words of an app in another language say nothing here, and it gets the looks that suit most apps.
_WORDS_OF_A_KIND = {
    "money": "account accounts balance bank budget budgets expense expenses income invoice invoices ledger loan payment payments payroll "
    "savings spending tax taxes transaction transactions transfer wallet",
    "health": "calories clinic diet doctor doctors dose exercise exercises heart medication medications medicine nurse patient patients "
    "prescription prescriptions sleep symptom symptoms therapy workout workouts",
    "booking": "appointment appointments arrival availability available book booking bookings calendar departure departures flight flights "
    "guests hotel reservation reservations reserve room rooms schedule seat seats slot slots table tour trip trips visit",
    "shop": "basket brand brands buy cart catalog catalogue checkout collection delivery price prices product products sale shipping shop store "
    "wishlist",
    "developer": "api apis branch build builds cli commit commits container containers deploy deployment deployments endpoint endpoints "
    "environment environments function functions keys logs pipeline pipelines repo repository repositories sdk server servers token tokens "
    "webhook webhooks",
    "planning": "backlog board checklist deadline deadlines done due goal goals habit habits kanban note notes plan plans priority project "
    "projects reminder reminders sprint task tasks to-do todo todos",
    "data": "analytics average chart charts csv dashboard data dataset datasets export filter filters forecast metric metrics query region regions "
    "report reports statistics trend trends",
    "reading": "archive article articles author authors blog books chapter chapters essay essays issue library magazine newsletter poem poems "
    "post posts reading recipe recipes stories story subscribe",
    "admin": "approve approvals asset assets audit customer customers department employee employees inventory invite orders permission "
    "permissions role roles staff stock supplier suppliers tenant tenants ticket tickets user users warehouse",
    "community": "chat club comment comments discussion event events feed follow followers forum friends group groups join league match member "
    "members message messages players profile team teams topic topics vote",
}
_KIND_OF = {word: kind for kind, words in _WORDS_OF_A_KIND.items() for word in words.split()}
_WORD = re.compile(r"to-do|[a-z]+")


def app_kind(looks: Looks | None, words: AppWords) -> str:
    """What the app is about, counted from its words and its paths: no model, no guess from one word.

    The kind most different words speak for, two at the least; on a tie the one they are said for more often, then the
    order of ``KINDS``. ``GENERAL`` when it cannot be told: the page has few words, or none in English that say it.
    """
    texts = words.all()
    if looks is not None:
        texts += [look.path for look in looks.looks if not look.missing] + [element.name for element in _elements(looks)]
    said = Counter(word for text in dict.fromkeys(texts) for word in _WORD.findall(text.lower()) if word in _KIND_OF)
    different, times = Counter(_KIND_OF[word] for word in said), Counter[str]()
    for word, count in said.items():
        times[_KIND_OF[word]] += count
    best = max(different, key=lambda kind: (different[kind], times[kind], -KINDS.index(kind)), default=GENERAL)
    return best if different[best] >= 2 else GENERAL


# -- what code refuses -------------------------------------------------------------------------------------------------

TEXT_CONTRAST = 4.5  # WCAG 2.2 AA, 1.4.3
EDGE_CONTRAST = 3.0  # WCAG 2.2 AA, 1.4.11: what shows where a control is
# Ours, from here on. A rule between two rows need not pass 3:1, and one nearer to its ground than this is not there.
MIN_LINE_DISTANCE = 6.0
# A filled button that differs less from the page than this is no accent: a field's fill is at 1.1, a pale blue one at 1.9.
MIN_ACCENT_ON_PAPER = 1.5
# What can be used, a text and the two colours of a state: nearer than this, a person who does not compare them sees one.
TOLD_APART = 20.0
_ONE_COLOUR = 2.0  # what nobody can tell apart. A page that is asked for a little whiter is 3 or 4 away
MAX_DARK_LIGHTNESS = 0.45  # OKLCH, of the page in the dark palette: a mid-tone is no dark mode
SIZES = (3, 6)  # how many: under three there is no scale, and seven are a drawer of sizes
SMALLEST, LARGEST = 12, 96
RUNNING_TEXT = (15, 20)  # px
MIN_STEP = 1.1  # 15 to 16 px is no step; 16 to 18 is a small one
MIN_TITLE = 1.5  # times the running text
WEIGHTS = (300, 900)
MAX_RADIUS, MAX_BORDER = 24, 4
MAX_BLUR, MAX_SHADOW_ALPHA = 40.0, 0.35
MAX_NAME, MAX_IDEA = 40, 240

_NUMBER = r"-?\d{1,3}(?:\.\d{1,2})?"
_ONE_SHADOW = re.compile(
    rf"(?:{_NUMBER}(?:px)?\s+){{2,3}}{_NUMBER}(?:px)?\s+"
    r"(?:#[0-9a-f]{6}(?:[0-9a-f]{2})?|rgba?\(\s*\d{1,3}(?:\s*,\s*|\s+)\d{1,3}(?:\s*,\s*|\s+)\d{1,3}(?:\s*[,/]\s*(?:\d?\.\d{1,3}|\d{1,3}(?:\.\d)?%|[01]))?\s*\))",
    re.IGNORECASE,
)


def contrast(one: str, other: str) -> float:
    """How far two colours are apart in lightness, as WCAG counts it: 1 to 21."""
    light, dark = sorted((_luminance(one), _luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _luminance(colour: str) -> float:
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (channel / 255 for channel in _rgb(colour)))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _rgb(colour: str) -> tuple[int, int, int]:
    return parse_hex(colour) or (0, 0, 0)


def field_line(palette: Palette) -> str:
    """The colour of the edge of a field: ``line`` where it is strong enough to show a control, else ``muted``, which is."""
    strong = min(contrast(palette.line, palette.paper), contrast(palette.line, palette.surface)) >= EDGE_CONTRAST
    return palette.line if strong else palette.muted


# What a state is told by that asks for attention, and one that is wrong: the first of each that is not the look's own accent
# again. The others are for a look whose accent is a red or an ochre itself.
_MARKS = {
    "warning": {"light": ("#b45f06", "#7a6200", "#5f6b00", "#8a4b2a"), "dark": ("#f5b13d", "#ffe04d", "#ffcf99", "#d9e05a")},
    "danger": {"light": ("#b3201b", "#a3134f", "#b0400a", "#6b0f1a"), "dark": ("#ff8f85", "#ff8fb8", "#ffab73", "#ffc2bd")},
}


def marks(palette: Palette) -> dict[str, str]:
    """``warning`` and ``danger`` for the grounds of a palette: read on both of them, and told from its other colours.

    Worked out and not asked for: a model that writes a look has no say in them, and a person sees them on no sheet.
    """
    dark = contrast(palette.paper, "#ffffff") > contrast(palette.paper, "#000000")
    taken = [palette.ink, palette.muted, palette.accent]
    found: dict[str, str] = {}
    for name in ("danger", "warning"):
        read = [_until_read(colour, (palette.paper, palette.surface), 255 if dark else 0) for colour in _MARKS[name]["dark" if dark else "light"]]
        apart = {colour: min(delta_e(_rgb(colour), _rgb(other)) for other in taken) for colour in read}
        found[name] = next((colour for colour in read if apart[colour] >= TOLD_APART), max(read, key=lambda colour: apart[colour]))
        taken.append(found[name])
    return {name: found[name] for name in _MARKS}


def problems_of(direction: Direction, allow_fonts: Sequence[str] = (), *, asked: bool = False) -> list[str]:
    """Every reason not to use a look, in our own words and numbers; none for one that may be used.

    ``allow_fonts`` are the fonts the app loads already, as they were measured. What an app has itself (``source`` "own")
    is not held against today's taste: a person may keep a purple button on purpose. ``asked``: a person said what it
    should look like. Then one of today's defaults is no habit of a model: "paper labels and brown bags" is a cream page
    (#527). Whether they asked for its font is for whoever offers the look (``asks_for_the_worn_out``).
    """
    own = direction.source == "own"
    return [
        *_name_problems(direction),
        *_palette_problems(direction.light, "light", own),
        *(_palette_problems(direction.dark, "dark", own) if direction.dark else ()),
        *_font_problems(direction, allow_fonts, own, asked),
        *_size_problems(direction, own),
        *_shape_problems(direction, own),
        *([] if own or asked else _defaults(direction)),
    ]


def wrong_with(restyle: Restyle) -> list[str]:
    """Every reason not to approve the look in a contract that was read from its file: a person may have edited it.

    Which fonts the app loads is not in the contract, so a font that code knows by name is taken for one of them.
    """
    look = restyle.direction
    return [] if look is None else problems_of(look, (look.heading_font, look.body_font), asked=bool(restyle.wish.strip()))


def _name_problems(direction: Direction) -> Iterator[str]:
    for which, most in (("name", MAX_NAME), ("idea", MAX_IDEA)):
        value: str = getattr(direction, which)
        if which == "name" and not value.strip():
            yield "it has no name to choose it by"
        elif len(value) > most or value != drawn(value) or "\n" in value or "\t" in value:
            yield f"its {which} is not one plain line of at most {most} characters"


def _palette_problems(palette: Palette, which: str, own: bool) -> Iterator[str]:
    where = f"in the {which} palette"
    pairs = [(text, ground) for ground in ("paper", "surface") for text in ("ink", "muted", "accent")]
    for text, ground in (*pairs, ("on_accent", "accent")):
        found = contrast(getattr(palette, text), getattr(palette, ground))
        if found < TEXT_CONTRAST:
            yield f"{text} on {ground} has a contrast of {_down(found)}:1 {where}; it needs {TEXT_CONTRAST:g}:1"
    if delta_e(_rgb(palette.line), _rgb(palette.paper)) < MIN_LINE_DISTANCE:
        yield f"line cannot be seen on paper {where}"
    if which == "dark" and oklch(_rgb(palette.paper))[0] > MAX_DARK_LIGHTNESS:
        yield "the dark palette is not dark"
    if not own and (purple := [name for name, colour in palette.model_dump().items() if _purple(colour, name in ("paper", "surface"))]):
        yield f"{', '.join(purple)} {'is' if len(purple) == 1 else 'are'} purple or indigo {where}: that is the colour of generated pages"
    if own:
        return
    told = {"accent": palette.accent, "ink": palette.ink, **marks(palette)}
    for one, other in combinations(told, 2):
        if delta_e(_rgb(told[one]), _rgb(told[other])) < TOLD_APART:
            states = " (the colour of a state, which Contexer works out)" if {one, other} & set(_MARKS) else ""
            yield f"{one} and {other}{states} are nearly one colour {where}: nobody can tell them apart"


def _down(ratio: float) -> str:
    return f"{int(ratio * 100) / 100:.2f}"  # rounded down: 4.499 is not 4.5


def _purple(colour: str, is_ground: bool) -> bool:
    lightness, strength, hue = oklch(_rgb(colour))
    # A pale tint has little chroma, and where it fills the page it is seen as purple all the same.
    tint = is_ground and lightness >= 0.85 and strength >= 0.02 and PURPLE_HUES[0] <= hue <= PURPLE_HUES[1]
    return tint or is_purple(_rgb(colour))


def worn_out(font: str) -> bool:
    """Whether a font is the one of generated pages."""
    return font in _WORN_OUT_FONTS


_NAMES_IT = re.compile(r"\binter\b(?!-)", re.IGNORECASE)
_WANTS_IT = re.compile(
    r"^\W*inter\W*$|\b(?:keep|keeps|stay|stays|stick|use|using|with|in|set|want|like|love|our|leave|font)\b(?:\W+\w+){0,3}?\W+inter\b"
    r"|\binter\b(?:\W+\w+){0,2}?\W+(?:font|for|as|stays?)\b",
    re.IGNORECASE,
)
_WANTS_ANOTHER = re.compile(
    r"\b(?:no|not|never|without|except|instead|than|from|drop|remove|replace|avoid|lose|ditch|hate|away|other|anything|nothing|dont)\b|n't\b|\bbut\W+inter\b",
    re.IGNORECASE,
)


def asks_for_the_worn_out(wish: str) -> bool:
    """Whether the person asks for Inter by its name. "Anything but Inter" names it too. The last words about it count."""
    for said in wish.split(BEFORE_THAT):
        if about := [part for part in re.split(r"[.;,:!?\n]", said) if _NAMES_IT.search(part)]:
            return any(map(_WANTS_IT.search, about)) and not any(map(_WANTS_ANOTHER.search, about))
    return False


def _font_problems(direction: Direction, allow_fonts: Sequence[str], own: bool, asked: bool) -> Iterator[str]:
    loaded = {known for name in allow_fonts if (known := font_name(name)) != ANOTHER_FONT}
    for which in ("heading_font", "body_font"):
        name: str = getattr(direction, which)
        if name in FONTS or (own and name == font_name(name)):  # `ANOTHER_FONT` among them: the project knows which
            continue
        if name not in loaded:
            yield f"{which} is neither on the list of fonts nor one the app loads"
        elif not own and not asked and worn_out(name):
            yield f"{which} is Inter, the font of generated pages"


def _size_problems(direction: Direction, own: bool) -> Iterator[str]:
    sizes, weights = direction.sizes, direction.weights
    if not SIZES[0] <= len(sizes) <= SIZES[1]:
        yield f"sizes has {len(sizes)} of them; a scale has {SIZES[0]} to {SIZES[1]}"
    elif min(sizes) < SMALLEST or max(sizes) > LARGEST:
        yield f"sizes go from {SMALLEST} to {LARGEST} px"
    elif any(larger < smaller * MIN_STEP for smaller, larger in pairwise(sizes)):
        yield "sizes do not go up in steps an eye can see: each has to be at least a tenth larger than the one before"
    else:
        text = _running(direction)
        if not own and not RUNNING_TEXT[0] <= text <= RUNNING_TEXT[1]:
            yield f"the running text, the first or second of the sizes, has to be {RUNNING_TEXT[0]} to {RUNNING_TEXT[1]} px"
        elif not own and sizes[-1] < text * MIN_TITLE:
            yield f"the largest of the sizes is no title: it has to be at least {MIN_TITLE:g} times the running text"
    if not 1 <= len(weights) <= 3 or any(not WEIGHTS[0] <= weight <= WEIGHTS[1] or weight % 100 for weight in weights):
        yield "weights are one to three of 300, 400 ... 900"
    elif not {400, 500} & set(weights):
        yield "weights have none for running text: 400 or 500"


def _running(direction: Direction) -> int:
    """The size of running text: the first that is large enough for it, among the two smallest."""
    if not direction.sizes:  # of a file somebody edited: refused by ``problems_of``, and no crash for who reads it before
        return RUNNING_TEXT[0]
    first, second = direction.sizes[0], direction.sizes[min(1, len(direction.sizes) - 1)]
    return first if first >= RUNNING_TEXT[0] else second


def _shape_problems(direction: Direction, own: bool) -> Iterator[str]:
    if not 0 <= direction.radius <= MAX_RADIUS:
        yield f"radius goes from 0 to {MAX_RADIUS} px"
    if not 0 <= direction.border <= MAX_BORDER:
        yield f"border goes from 0 to {MAX_BORDER} px"
    if direction.shadow and not _shadow(direction.shadow):
        yield (
            f"shadow has to be one grey shadow, such as '0 4px 16px rgba(0, 0, 0, 0.18)', with a blur of at most {MAX_BLUR:g} px and an "
            f"opacity of at most {MAX_SHADOW_ALPHA:.0%}: a coloured one glows"
        )
    if direction.device not in DEVICES and not (own and not direction.device):
        yield "device is not on the list of devices"


def _shadow(written: str) -> str:
    """A shadow that may be used, in our own writing; '' for any other text."""
    if not _ONE_SHADOW.fullmatch(written.strip()):
        return ""
    layers = shadow_layers(re.sub(r"(?<![\d.])\.(?=\d)", "0.", written))  # it reads numbers as a browser writes them: 0.2, not .2
    if len(layers) != 1:
        return ""
    [layer] = layers
    lengths = [*layer.lengths, 0.0, 0.0][:4]
    if not 0 <= lengths[2] <= MAX_BLUR or max(map(abs, lengths)) > MAX_BLUR or not 0 < layer.alpha <= MAX_SHADOW_ALPHA:
        return ""
    if oklch(layer.colour)[1] >= COLOURED:
        return ""
    if not lengths[3]:
        lengths.pop()
    sizes = " ".join(f"{length:g}px" if length else "0" for length in lengths)
    return f"{sizes} rgb({' '.join(map(str, layer.colour))} / {round(layer.alpha * 100, 1):g}%)"


def _defaults(direction: Direction) -> Iterator[str]:
    """The two looks a model gives when it is asked for one that is not purple. Behind a switch they are the same two."""
    serif = "serif" in font_stack(direction.heading_font).split(", ")
    for which, palette in (("light", direction.light), ("dark", direction.dark)):
        if palette is None:
            continue
        paper, accent = oklch(_rgb(palette.paper)), oklch(_rgb(palette.accent))
        if paper[0] > 0.92 and 0.008 < paper[1] < 0.06 and 50 < paper[2] < 115 and accent[1] > 0.08 and 20 < accent[2] < 65 and serif:
            yield f"a cream page with a terracotta accent and serif headings is one of today's defaults ({which} palette)"
        if paper[0] < 0.25 and paper[1] < 0.03 and accent[0] > 0.75 and accent[1] > 0.14:
            yield f"a near-black page with one bright accent is one of today's defaults ({which} palette): give the page a colour of the look"


# -- the app's own -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OwnStyle:
    """The app's own style as a look, and what a person should know of it: what had to be repaired, or why there is none."""

    direction: Direction | None
    said: list[str] = field(default_factory=list)  # our own words, with colours and numbers


def own_direction(values: StyleValues, looks: Looks | None = None) -> Direction | None:
    """The app's own style as a look; None where none is left once the slop is out. ``own_style`` says why."""
    return own_style(values, looks).direction


def own_style(values: StyleValues, looks: Looks | None = None, today: Today | None = None) -> OwnStyle:
    """The style the app has without what goes (``strays.py: style_values``), as a look that passes :func:`problems_of`.

    What cannot be used is repaired and said: for a colour nobody can read there is a darker one (in dark, a lighter one) of
    its hue. What the page and its panels stand on and the font of the headings are told by the elements that have them, with
    ``looks`` or with ``today`` (``parts.py``, which knows what goes); without, the most used is taken. Greys and a system font alone are no style: that is what is left of a page once the slop is gone.
    """
    if not any((values.light.text, values.light.surface, values.light.accent)):
        return OwnStyle(None, ["The app has no style that could be kept: nothing was measured."])
    fonts = list(dict.fromkeys(font_name(font) for font in values.fonts))
    # Black buttons are a choice too: what fills the buttons counts whatever its colour.
    coloured = any(oklch(_rgb(colour))[1] >= COLOURED for part in values.light.model_dump().values() for colour in part)
    lettered = any(font_key(font) not in ("sans", "serif", "mono", "") and font not in _WORN_OUT_FONTS for font in fonts)
    if not (coloured or lettered or _colours_in(values.light.accent)):
        return OwnStyle(None, ["Without what goes, the app has greys and a plain font left, and no style of its own to go back to."])
    said: list[str] = []
    measured = any(look.parts is not None for look in looks.looks) if looks else today is not None
    today = today or (values_of_today(looks) if looks else Today())
    ground = today.page if measured else page_ground(looks, "light")
    panels = [*today.panels, *today.sections] if measured else values.light.surface
    under = _grounds([ground, *today.panels])
    # An app can be dark from the start, with no dark mode beside it: its page says so, or else the colour of its words.
    if under or not measured:
        light = _own_palette(values.light, ground, said, panels=panels, dark=bool(under) and _is_ground(under[0], dark=True))
    else:
        # A page on a gradient, a picture or a colour in the middle. This is for the samples: the colours are told as they are.
        light = _own_palette(values.light, "", [], panels=(), dark=_for_a_dark_ground(values.light.text))
    night = today.night if measured else page_ground(looks, "dark")
    # Where its ground was not measured nothing is said of its dark mode: the most used colour there can be a label's.
    dark = None
    if values.dark and (not measured or any(_is_ground(one, dark=True) for one in _colours_in([night]))):
        dark = _own_palette(values.dark, night, said, dark=True, where=" in the dark mode", panels=() if measured else values.dark.surface)
    body = today.text_font or (fonts[0] if fonts else "system")
    heading = today.heading_font or _heading_font(looks, fonts) or body
    corners = [size for corner in values.corners if (size := px(corner)) is not None]
    shadows = (_seen_layer(shadow) for shadow in values.shadows)
    return OwnStyle(
        Direction(
            name="Your own",
            source="own",
            idea="The app as it is, without what goes: its colours, its letters, its corners.",
            light=light,
            dark=dark,
            heading_font=heading,
            body_font=body,
            sizes=_own_sizes(values.sizes),
            radius=min(round(corners[0]), MAX_RADIUS) if corners else 0,
            border=1 if _colours_in(values.light.border) else 0,
            shadow=next((shadow for shadow in shadows if shadow), ""),
        ),
        said,
    )


def _colours_in(values: Iterable[str]) -> list[str]:
    return [to_hex(colour) for value in values if (colour := parse_hex(value))]


def _own_palette(colours: Colours, ground: str, said: list[str], *, dark: bool, where: str = "", panels: Sequence[str]) -> Palette:
    """``panels``: what things stand on beside the page, the most used first. The colour of a label is none, where that was measured."""
    end = 255 if dark else 0  # what a text colour is moved towards
    accents, texts = _colours_in(colours.accent), _colours_in(colours.text)
    under = _colours_in(panels)
    grounds = [one for one in dict.fromkeys([*_colours_in([ground]), *under]) if one not in accents and _is_ground(one, dark=dark)]
    paper = grounds[0] if grounds else ("#121212" if dark else "#ffffff")
    # The fill of a field, or a white button on a coloured section: nobody can tell it from the page, so it marks nothing.
    accents = [one for one in accents if contrast(one, paper) >= MIN_ACCENT_ON_PAPER]
    grounds = [paper, *(one for one in under if one != paper and one not in accents and _is_ground(one, dark=dark))]
    surface = grounds[1] if len(grounds) > 1 else paper

    def readable(colour: str, what: str) -> str:
        weakest = min(contrast(colour, paper), contrast(colour, surface))
        moved = _until_read(colour, (paper, surface), end)
        if moved != colour:
            way = "lighter" if dark else "darker"
            said.append(f"The colour of {what}{where} ({colour}) has a contrast of {_down(weakest)}:1, so what is replaced takes a {way} one of its hue: {moved}.")
        return moved

    # Text of a colour is a link or a message; the words of the page are the greys, and the strongest of them is its ink.
    greys = [one for one in texts if oklch(_rgb(one))[1] < COLOURED] or texts or ["#e8e8e8" if dark else "#1a1a1a"]
    strongest = max(greys[:4], key=lambda one: contrast(one, paper))
    ink = readable(strongest, "the text")
    # What cannot be seen on the page at all stands on something else: the words on a button.
    muted = readable(next((one for one in greys if one != strongest and contrast(one, paper) >= MIN_ACCENT_ON_PAPER), ink), "the small text")
    links = _coloured(colours, paper, panels)  # without such a button
    if not accents and not links:
        said.append(f"The app has no colour for what can be used{where}: buttons and links take that of the text.")
    accent = readable((accents or links or [ink])[0], "buttons and links")
    lines = [one for one in _colours_in(colours.border) if delta_e(_rgb(one), _rgb(paper)) >= MIN_LINE_DISTANCE]
    white, black = "#ffffff", "#111111"
    on_accent = max((white, black), key=lambda one: contrast(one, accent)) if contrast(white, accent) < TEXT_CONTRAST else white
    return Palette(
        paper=paper, surface=surface, ink=ink, muted=muted, line=lines[0] if lines else _mixed(paper, ink, 0.2), accent=accent, on_accent=on_accent
    )


def _grounds(colours: Iterable[str]) -> list[str]:
    """Those that text can stand on, whether they are light or dark."""
    return [one for one in _colours_in(colours) if _is_ground(one, dark=True) or _is_ground(one, dark=False)]


def read_on(palette: Palette, today: Today) -> list[str]:
    """What the app has that the colours of its own look were worked out for; none where nothing was measured that would do."""
    return [one for one in dict.fromkeys((palette.paper, palette.surface)) if one in (today.page, *today.panels)]


def marks_of(colours: Colours) -> list[str]:
    """What marks a thing that can be used, as the app has it: the fill of its buttons, the most used first.

    Once a gradient is off its buttons that can be the black of a menu bar on a black page. What nobody can tell from the ground
    marks nothing: then it is the colour the app uses most, of its links or of a small area. What the ground is, is not known
    here, so the words tell whether it is dark.
    """
    ground = "#121212" if _for_a_dark_ground(colours.text) else "#ffffff"
    filled = [one for one in _colours_in(colours.accent) if contrast(one, ground) >= MIN_ACCENT_ON_PAPER or oklch(_rgb(one))[1] >= COLOURED]
    return filled or _coloured(colours, ground)[:1]


def _for_a_dark_ground(texts: Iterable[str]) -> bool:
    """Whether the words of an app were made for a dark ground, where that was not measured.

    The three it uses most say it together, the first of them loudest: one can be a grey that is read on either, or the
    white on a button.
    """
    words = _colours_in(texts)[:3]

    def read_on_it(ground: str) -> float:
        return sum((3 - place) * min(contrast(word, ground), TEXT_CONTRAST) for place, word in enumerate(words))

    return read_on_it("#121212") > read_on_it("#ffffff")


def _coloured(colours: Colours, ground: str, fills: Sequence[str] = ()) -> list[str]:
    """The colours that can be told from the ground, of links and of areas: whichever is used more among its own."""
    kinds = (_colours_in(colours.text), _colours_in([*fills, *colours.surface]))
    placed = [(place, one) for its in kinds for place, one in enumerate(its) if oklch(_rgb(one))[1] >= 0.08 and contrast(one, ground) >= MIN_ACCENT_ON_PAPER]
    return [one for _, one in sorted(placed, key=lambda found: found[0])]


def _is_ground(colour: str, *, dark: bool) -> bool:
    """Whether text can stand on it: a page in a mid-tone leaves room for neither dark words nor light ones."""
    return contrast(colour, "#ffffff") >= 9 and oklch(_rgb(colour))[0] <= MAX_DARK_LIGHTNESS if dark else contrast(colour, "#000000") >= 9


def _until_read(colour: str, grounds: Sequence[str], end: int) -> str:
    """The colour, moved towards black or white only as far as it takes to be read on every ground."""
    for step in range(101):
        moved = _mixed(colour, to_hex((end, end, end)), step / 100) if step else colour
        if min(contrast(moved, ground) for ground in grounds) >= TEXT_CONTRAST:
            return moved
    return to_hex((end, end, end))


def _mixed(one: str, other: str, part: float) -> str:
    return to_hex([a + (b - a) * part for a, b in zip(_rgb(one), _rgb(other))])


def _heading_font(looks: Looks | None, fonts: Sequence[str]) -> str:
    """The font that was noted for a heading first: one that body text has as well is noted there."""
    for look in looks.looks if looks else ():
        for page in look.pages if not look.missing else ():
            for used in page.used:
                if used.prop == "font" and re.fullmatch("h[1-3]", used.element.tag) and font_name(used.value) in fonts:
                    return font_name(used.value)
    return ""


def _own_sizes(written: Sequence[str]) -> list[int]:
    """The app's sizes, most used first, as a scale: one that is no step from a size used more is left out."""
    kept: list[int] = []
    for size in (px(one) for one in written):
        near = min(max(round(size or 0), SMALLEST), LARGEST)
        if size and len(kept) < SIZES[1] and all(max(near, other) >= min(near, other) * MIN_STEP for other in kept):
            kept.append(near)
    for stand_in in (16, 14, 20, 28, 40):  # an app with one size of text still needs a heading
        if len(kept) < SIZES[0] and all(max(stand_in, other) >= min(stand_in, other) * MIN_STEP for other in kept):
            kept.append(stand_in)
    return sorted(kept)


def _seen_layer(shadow: str) -> str:
    """The layer of a shadow with the most blur, where it may be used: a look has one, and the finer ones are not missed."""
    layers = [layer for layer in shadow_layers(shadow) if not layer.inset and _shadow(layer.css())]
    return max(layers, key=lambda layer: (*layer.lengths, 0.0, 0.0)[2]).css() if layers else ""


# -- what the coding agent is told -------------------------------------------------------------------------------------

MAX_CODER_CHARS = 4_600
# Rows, gaps, the inside of a panel, and between sections, in px.
SPACE = {"compact": (6, 10, 16, 28), "regular": (9, 14, 20, 40), "roomy": (13, 18, 28, 56)}
LINE_HEIGHT = {"compact": 1.4, "regular": 1.5, "roomy": 1.6}
_COLOUR_IS = (
    ("paper", "the page"),
    ("surface", "what stands on it: a panel, a field, a dialog"),
    ("ink", "text"),
    ("muted", "text of less weight: labels, notes"),
    ("line", "rules between things"),
    ("field-line", "the edge of a field or a second button"),
    ("accent", "what can be used: the main button, links, the current place, the focus. Nothing else, but for what is said below"),
    ("on-accent", "text on the accent"),
)


def colours(palette: Palette) -> dict[str, str]:
    """The colours by the names the coding agent and the sheet use, the edge of a field included."""
    named = {name.replace("_", "-"): value for name, value in palette.model_dump().items()}
    return {name: field_line(palette) if name == "field-line" else named[name] for name, _ in _COLOUR_IS}


def shadow_css(direction: Direction) -> str:
    return _shadow(direction.shadow) or "none"


def as_a_look(direction: Direction) -> Look:
    """Every value the look names as if a page had it: what was approved is no news and no stray, and any other value may be."""
    palettes = [direction.light, *([direction.dark] if direction.dark is not None else [])]
    fonts = [name.strip(" '\"") for font in (direction.heading_font, direction.body_font) for name in (font_stack(font) or font).split(",")]
    named = [value for palette in palettes for value in (*palette.model_dump().values(), *colours(palette).values(), *marks(palette).values())]
    used = [Used(prop="colour", value=value) for value in dict.fromkeys(named)]
    used += [Used(prop="font", value=font) for font in dict.fromkeys(fonts)]
    used += [Used(prop="size", value=f"{size}px") for size in direction.sizes]
    used += [Used(prop="radius", value=f"{direction.radius}px"), Used(prop="shadow", value=shadow_css(direction))]
    schemes = ["light", *(["dark"] if direction.dark is not None else [])]
    return Look(path="", pages=[PageFacts.model_validate({"width": 1, "height": 1, "scheme": scheme, "used": used}) for scheme in schemes])


def steps(direction: Direction) -> dict[str, int]:
    """The sizes by what they are for: ``small``, ``text``, ``section`` and ``title``. Two may be one size."""
    text = _running(direction)
    sizes = direction.sizes or [text]
    larger = [size for size in sizes if size > text] or [text]
    return {"small": sizes[0], "text": text, "section": larger[0] if len(larger) > 1 else text, "title": larger[-1]}


def for_the_coder(direction: Direction, *, dark: bool, today: Today | None = None) -> str:
    """The look as the coding agent is told it: values code checked, and sentences written here.

    Not the name and not the idea: they may be a model's. ``dark`` says whether the app has a dark mode. The app's own look
    is another job than a new one: nothing is built, and what is not on the list stays. ``today`` is what it has by role.
    """
    if direction.source == "own":
        return _own_for_the_coder(direction, today, dark=dark)
    of = steps(direction)
    row, gap, inside, between = SPACE[direction.density]
    light_weight, heavy = min(direction.weights, default=400), max(direction.weights, default=700)
    fonts = {use: font_stack(name) for use, name in (("heading", direction.heading_font), ("body", direction.body_font))}
    values = [
        *(f"  --{name}: {value}; /* {what} */" for (name, what), value in zip(_COLOUR_IS, colours(direction.light).values())),
        *(f"  --font-{use}: {stack or 'inherit'};{'' if stack else ' /* the font the project has for it already */'}" for use, stack in fonts.items()),
        f"  --radius: {direction.radius}px; --border: {direction.border}px; --shadow: {shadow_css(direction)};",
        f"  {_marked(direction.light)} /* two states, see below */",
    ]
    lines = [
        "The look to build. Contexer checked these values: the contrast of every text on its ground, and that no font needs a download.",
        "Put them where the project keeps its own (CSS variables, a theme file, a Tailwind config), under the names it has already. If it has no such",
        "place, make one with these names, and take every colour, size and font on the pages from it.",
        "",
        ":root {",
        *values,
        "}",
    ]
    if dark and direction.dark:
        lines += [
            "In its dark mode, by `prefers-color-scheme: dark` or the switch the app has:",
            f"  {' '.join(f'--{name}: {value};' for name, value in colours(direction.dark).items())} {_marked(direction.dark)}",
        ]
    elif dark:
        lines.append("The app's dark mode keeps the colours it has, without what is removed.")
    sized = "; ".join(f"{size}px for {what}" for size, what in _sizes_said(of))
    others = [size for size in direction.sizes if size not in of.values()]
    lines += [
        "",
        f"- Sizes: {sized}{f'; {_listed(others)} between them where one is needed' if others else ''}. No other size.",
        f"- Weights: {light_weight} for text, {heavy} for headings and the main button"
        + (f", {_listed(sorted(set(direction.weights) - {light_weight, heavy}), '')} between" if len(set(direction.weights)) > 2 else "")
        + f". Line height {LINE_HEIGHT[direction.density]:g} for text and 1.15 for headings.",
        *(["- Headings are narrow: `font-stretch: condensed` with the heading font."] if direction.heading_font == _NARROW else []),
        "- In a column of a table or a list figures are aligned right, with `font-variant-numeric: lining-nums tabular-nums`. One that stands alone, such as a total in "
        "its own box, stands where its label stands.",
        f"- Space: {row}px above and below a row, {gap}px between things that belong together, {inside}px inside a panel, {between}px between sections.",
        f"- Corners are {f'{direction.radius}px' if direction.radius else 'square'}"
        f"{f', borders {direction.border}px' if direction.border else ', panels have no border and are told by `surface` alone'}. A field always has an edge, "
        f"{max(direction.border, 1)}px in `field-line`."
        + (" The shadow is only for what floats over the page: a menu, a dialog." if _shadow(direction.shadow) else " Nothing has a shadow."),
        *(
            [f"- What this look is recognised by, wherever a page has what it is for and nowhere else: {DEVICES[direction.device]}"]
            if direction.device in DEVICES
            else []
        ),
        "- A state that has a colour of its own today still stands out from the others: `warning` for one that asks for attention (low, due soon), `danger` for "
        "one that is wrong (expired, failed). Neither is for anything else. If the app has no such states, leave both out.",
        "- The focus and the pointer: the focus is a 2px outline in `accent`, 2px away from the control; the pointer changes a colour or an underline and moves nothing.",
        "",
        "Leave out: gradients, glows and coloured shadows, blur and glass, purple and indigo, a second accent (the two colours of a state are none), pill-shaped badges and labels, a coloured "
        "stripe along one side of a rounded box, icons in tinted tiles, emoji as icons, cards inside cards, rows of three alike cards with an icon.",
        "A picture or a drawing is content and stays, whatever it is made of: paint one that has a gradient in flat colours of this look.",
        "Change no word, number, order or behaviour. No `text-transform` and nothing hidden: the checks read the pages as they are shown.",
        "Every page of the list gets this look, on a phone too: nothing scrolls sideways, and what is clicked is at least 24 x 24 px.",
    ]  # fmt: skip
    return "\n".join(lines)


def _marked(palette: Palette) -> str:
    return " ".join(f"--{name}: {value};" for name, value in marks(palette).items())


# What holds for an app that keeps its own look, whether or not there are measured values to show beside it.
OWN_LOOK = (
    "The look to keep: the app's own, as it is. Change the things on the list and what touches them directly. Everything that is not on the list keeps its "
    "colour, font, size, corners, spacing and place, and its style rules stay as they are written: do not tidy them up, and do not bring them into line."
)
OWN_LOOK_RULES = (
    "A gradient becomes one flat colour, the one of the app that comes nearest to it. One that is see-through or fades out was never a full colour: keep it as pale as it was, or take it out when "
    "it was only decoration. One that fades out on every side is a light and goes altogether: in one colour, however pale, it would be a shape with an edge. Text that was painted with "
    "a gradient takes the colour of the text around it, unless the colour of its gradient says something, such as amber for low and red for late. Then it takes that colour, flat.",
    "Every text that stands on something you change can be read on it afterwards, also when another element lies between the two. Where it cannot, change the ground and not the text.",
    "A drawing, a picture or an icon stays, in its place and its size. When its gradient or its glow is on the list, paint the same shapes in flat colours of "
    "the app.",
    "Contexer compares the pages with those from before: the fonts, the size of the headings, what the page and its parts stand on, and the pictures. A change "
    "that is not on the list comes back to you.",
    "Change no word, number, order or behaviour. No `text-transform` and nothing hidden: the checks read the pages as they are shown.",
    "On a phone too: nothing scrolls sideways that did not before.",
)


_NO_PAGE_COLOUR = (
    "- The page itself has no flat colour of its own today that stays. If what it stands on goes, give it one flat colour on which its texts can be read "
    "as they are: a dark one where they are light."
)


def _own_for_the_coder(direction: Direction, today: Today | None, *, dark: bool) -> str:
    """The app's own look: what is on the list goes and the rest stays, with values to take a replacement from.

    A table of values, as a new look has one, made a coding agent press the whole page into it: the headings got the font of the
    text, the cards a tint, and a drawing went because gradients were on a list of things to leave out. So the values stand
    here by what has them, more than one where the app has more, and nothing is named that a person did not take off the page.
    What was measured and is not there is not made up: a page on a gradient has no colour, and the most used one is a label's.
    """
    palette = direction.light
    today = today or Today(heading_font=direction.heading_font, text_font=direction.body_font, page=palette.paper, panels=[palette.surface])
    fonts = {use: font_stack(name) for use, name in (("headings", today.heading_font), ("text", today.text_font))}
    grounds = [f"the page {today.page}"] if today.page else []
    grounds += [f"panels and cards {_listed(today.panels, '')}"] if today.panels else []
    grounds += [f"parts as wide as the page {_listed(today.sections, '')}"] if today.sections else []
    if known := read_on(palette, today):
        words = (
            f"- Text {palette.ink}, quieter text {palette.muted}, lines {palette.line}, buttons and links {palette.accent} with {palette.on_accent} for the words on "
            f"a button. Read on {_listed(known, '')}; on another ground take what stands there today."
        )
    else:
        marks = f", and {_listed(today.accents, '')} for what can be used" if today.accents else ""
        words = f"- Text {_listed(today.texts, '')}{marks}: colours the app has today, the most used first. On each ground take what stands there."
    sizes = today.heading_sizes or direction.sizes[:1:-1] or direction.sizes[-1:]
    corners = f"{direction.radius}px" if direction.radius else "square"
    if len(today.corners) > 1:
        corners = f"{_listed(today.corners, '')}, the most used first. A thing keeps the one it has, and a new one takes that of what stands beside it"
    lines = [
        OWN_LOOK,
        "",
        "Where something has to come instead of what goes, take it from what stands beside it, or from these values of the app. They were measured in the browser, "
        "or made from what was, so that a text can be read. They are there to choose from: that a thing has another value is no reason to change it.",
        *(f"- The font of the {use}: {stack or 'the font the project has for it already'}." for use, stack in fonts.items()),
        *([f"- Headings are {_listed(sizes)}."] if sizes else []),
        *([f"- What things stand on: {', '.join(grounds)}."] if grounds else []),
        *([] if today.page else [_NO_PAGE_COLOUR]),
        *([words] if known or today.texts else []),
        f"- Corners {corners}, shadow {shadow_css(direction)}.",
    ]
    if dark and direction.dark:
        of = colours(direction.dark)
        names = [name for name in ("paper", "surface", "ink", "muted", "line", "accent") if name != "surface" or of[name] != of["paper"]]
        lines.append(f"- In its dark mode: {', '.join(f'{name} {of[name]}' for name in names)}.")
    elif dark:
        lines.append("- Its dark mode keeps the colours it has, without what is removed.")
    return "\n".join([*lines, "", *OWN_LOOK_RULES])


def _sizes_said(of: dict[str, int]) -> list[tuple[int, str]]:
    said: dict[int, list[str]] = {}
    for use, what in (("small", "labels and notes"), ("text", "running text, fields and buttons"), ("section", "section headings"), ("title", "the page's title")):
        said.setdefault(of[use], []).append(what)
    return [(size, _listed(uses, "")) for size, uses in said.items()]


def _listed(things: Sequence[object], unit: str = "px") -> str:
    said = [f"{thing}{unit}" for thing in things]
    return f"{', '.join(said[:-1])} and {said[-1]}" if len(said) > 1 else "".join(said)
