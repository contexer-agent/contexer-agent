"""What the page script reports about a page, and what is made of it.

Three layers, each made from the one before it, and only the first one needs a browser:

1. ``PageFacts``: what the script saw at one width (``facts.js``, run by ``measure.py``). Numbers and names.
2. ``Look``: the facts of one state of one page at every width, with where and how it was reached.
3. ``Finding``: a thing worth saying, decided by ``rules.py`` and ``compare.py`` from looks alone.

A name, a class or an id in these comes from the page: it is data. It is masked where it is read
(``measure.py``), it goes into a prompt only inside the untrusted block, and no sentence Contexer writes
quotes it (``words.py``).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# The widths a page is measured at, with the height of a usual screen of that width: a phone, a tablet, a laptop.
DEFAULT_WIDTHS: tuple[int, ...] = (375, 768, 1280)

# What is broken for whoever uses the page. A rule of WCAG or plain geometry; nobody's taste.
BrokenRule = Literal[
    "sideways-scroll",  # the page is wider than the screen
    "cut-off-control",  # a control that can be used lies outside the screen or is clipped, and cannot be scrolled to
    "clipped-text",  # text is cut by its box, with no ellipsis to say so
    "covered-control",  # another element takes the click
    "low-contrast",  # under 4.5:1, or 3:1 for large text (WCAG 2.2 AA, 1.4.3)
    "small-target",  # under 24 x 24 px with no room around it (WCAG 2.2 AA, 2.5.8)
    "broken-image",  # an image that did not load
]
# A value the app did not use before.
DriftRule = Literal["new-colour", "new-font", "new-size", "new-radius", "new-shadow"]
# A look people know from generated pages. Only ever said of something the app did not have before.
SlopRule = Literal[
    "purple-gradient",
    "gradient",
    "gradient-text",
    "glow",
    "accent-stripe",
    "glass",
    "emoji-icons",
    "icon-tiles",
    "nested-cards",
]
Rule = BrokenRule | DriftRule | SlopRule
Family = Literal["broken", "drift", "slop"]

BROKEN: tuple[str, ...] = (
    "sideways-scroll",
    "cut-off-control",
    "covered-control",
    "clipped-text",
    "broken-image",
    "low-contrast",
    "small-target",
)
SLOP: tuple[str, ...] = (
    "gradient-text",
    "purple-gradient",
    "gradient",
    "glow",
    "glass",
    "accent-stripe",
    "emoji-icons",
    "icon-tiles",
    "nested-cards",
)
DRIFT: tuple[str, ...] = ("new-font", "new-colour", "new-shadow", "new-radius", "new-size")


def family_of(rule: str) -> Family:
    return "broken" if rule in BROKEN else "slop" if rule in SLOP else "drift"


RGBA = tuple[int, int, int, float]  # red, green, blue 0-255 and alpha 0-1, in sRGB, whatever the page wrote


class Element(BaseModel):
    """An element as the script saw it: enough to say which one, and to find it again after a change."""

    tag: str = ""
    role: str = ""  # explicit role, else the implicit one for links, buttons, inputs, headings; "" otherwise
    name: str = ""  # aria-label, label, placeholder, alt or own text; never a field's value. Masked, then cut
    id: str = ""  # data-testid, else id; "" for one that looks generated
    classes: list[str] = Field(default_factory=list)

    def describe(self) -> str:
        """``button "Save"``; ``div.card`` for an element with no name. Page text: data, not a sentence."""
        what = self.role or self.tag or "element"
        if self.name:
            return f'{what} "{self.name}"'
        if self.id:
            return f"{self.tag or what}#{self.id}"
        return f"{self.tag or what}{''.join(f'.{c}' for c in self.classes[:2])}"


class Problem(BaseModel):
    """Something broken, as measured. ``found`` and ``needed`` hold numbers and units Contexer wrote, no page text."""

    rule: BrokenRule
    element: Element
    found: str = ""  # "2.9:1", "34 px past the edge", "16 x 16 px"
    needed: str = ""  # "4.5:1", "24 x 24 px"; "" where the rule needs no number


class Used(BaseModel):
    """One value of one style property on the page, how many elements use it, and one of them."""

    prop: Literal["colour", "font", "size", "radius", "shadow"]
    # colour: "#rrggbb" (alpha under 0.5 is left out); font: the first family that is installed or loaded, as
    # written; size, radius: "14px"; a radius of half the box or 999px and more is "pill"; shadow: normalised text.
    value: str
    count: int = 1
    # For a colour: what it is used for most. A text colour and a surface are not the same news.
    role: Literal["text", "surface", "border", ""] = ""
    # Only controls that nobody styled have it, and they have it from the browser: it is on the page, and it is not the
    # app's style.
    by_browser: bool = False
    element: Element = Field(default_factory=Element)


class Decor(BaseModel):
    """A decorative feature of one element, as raw numbers. ``rules.py`` says which are worth a word."""

    kind: Literal["gradient", "shadow", "stripe", "glass", "emoji-icon", "icon-tile", "nested-card"]
    element: Element
    area: float = 0.0  # of the element, in px²
    stops: list[RGBA] = Field(default_factory=list)  # gradient: its colours in order
    clips_text: bool = False  # gradient: painted into the text
    colour: RGBA | None = None  # shadow, stripe: its colour
    blur: float = 0.0  # shadow, glass: px
    spread: float = 0.0  # shadow: px
    offset: float = 0.0  # shadow: the longer of its two offsets, px
    alpha: float = 1.0  # glass: how opaque the element's own background is
    size: float = 0.0  # stripe: its width in px; icon-tile: the tile's longer side
    group: int = 1  # emoji-icon, icon-tile, nested-card: how many alike stand together


class PageFacts(BaseModel):
    """One page at one width, after it settled."""

    width: int
    height: int
    elements: int = 0  # visible elements looked at
    truncated: bool = False  # the page has more elements than are looked at
    unknown_contrast: int = 0  # texts over an image, a gradient or a see-through layer: not judged, never failed
    problems: list[Problem] = Field(default_factory=list)
    used: list[Used] = Field(default_factory=list)
    decor: list[Decor] = Field(default_factory=list)


class Look(BaseModel):
    """One state of one page, at every width."""

    path: str  # the page's path with ids and numbers replaced (measure.py: page_of), no query, masked
    # How it was reached: "" for the page as it opens, else "contract/check" whose steps led to it.
    after: str = ""
    # The app answered that it has no such page (404 or 410): what it showed instead is not how the app looks.
    missing: bool = False
    # The check only opened the page: its state is the page as it opens, whatever `after` says.
    as_opened: bool = True
    pages: list[PageFacts] = Field(default_factory=list)
    # Pictures by width, relative to the run folder.
    shots: dict[int, str] = Field(default_factory=dict)
    # Why it was not measured, or not in full; `pages` holds what was done.
    problem: str = ""


class Looks(BaseModel):
    """What was measured in one go: the project before the change, or one attempt. Saved as ``look.json``."""

    looks: list[Look] = Field(default_factory=list)
    widths: list[int] = Field(default_factory=lambda: list(DEFAULT_WIDTHS))
    # Why nothing was measured, in one line; "" when something was.
    why: str = ""

    @property
    def measured(self) -> bool:
        return any(look.pages for look in self.looks)


# Whether the change made it: "new"; "before": the app had it already; "unclear": seen in a state nobody measured
# before the change, on an element the change does not name, so nothing says which.
Origin = Literal["new", "before", "unclear"]


class Finding(BaseModel):
    """One thing to say, over every width and element it was seen on."""

    rule: Rule
    family: Family
    origin: Origin = "new"
    path: str = ""
    after: str = ""
    widths: list[int] = Field(default_factory=list)
    # What was measured, in Contexer's own words and numbers: no page text (it goes into a prompt as it is).
    said: str = ""
    # The elements, at most a few, as `Element.describe()` gives them. Page text: data.
    elements: list[str] = Field(default_factory=list)
    count: int = 1  # how many elements, those not named included
    # The goal asks for it in words ("a gradient header"): said, never held against the change.
    asked_for: bool = False
