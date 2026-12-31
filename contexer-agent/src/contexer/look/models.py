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
# `facts.js` names this many problems of one rule and stops: there may be more. With so many before, one more proves nothing.
MOST_PER_RULE = 100
MOST_TEXTS = 400  # and so many texts of a page

# What is broken for whoever uses the page. A rule of WCAG or plain geometry; nobody's taste.
BrokenRule = Literal[
    "sideways-scroll",  # the page is wider than the screen
    "cut-off-control",  # a control that can be used lies outside the screen or is clipped, and cannot be scrolled to
    "clipped-text",  # text is cut by its box, with no ellipsis to say so
    "sticks-out",  # a control or a text runs over the edge of the card it stands in
    "touching-text",  # no room between a button and the letters of the text beside it
    "covered-control",  # another element takes the click
    "low-contrast",  # under 4.5:1, or 3:1 for large text (WCAG 2.2 AA, 1.4.3)
    "small-target",  # under 24 x 24 px with no room around it (WCAG 2.2 AA, 2.5.8)
    "broken-image",  # an image that did not load
    "hidden-focus",  # nothing shows which control the keyboard is on (WCAG 2.2 AA, 2.4.7)
    "lost-mark",  # the open item of a menu looked different from the others before the change, and does not now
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
    "purple-accent",  # indigo or violet buttons
    "feature-cards",  # three or more cards alike in a row: an icon, a heading, a sentence
    "eyebrow-pill",  # a small pill of text over the main heading
    "hover-lift",  # cards that move or grow under the pointer
]
Rule = BrokenRule | DriftRule | SlopRule
Family = Literal["broken", "drift", "slop"]

BROKEN: tuple[str, ...] = (
    "sideways-scroll",
    "cut-off-control",
    "covered-control",
    "clipped-text",
    "sticks-out",
    "touching-text",
    "broken-image",
    "low-contrast",
    "small-target",
    "hidden-focus",
    "lost-mark",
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
    "purple-accent",
    "feature-cards",
    "eyebrow-pill",
    "hover-lift",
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
    framed: bool = False  # it stands in a frame of the page, one of the app's own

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
    # When it is so: "" as the page stands, "hover" under the pointer, "focus" with the keyboard on it.
    when: Literal["", "hover", "focus"] = ""
    # low-contrast: the text's and the one behind it, "#2c4a4f", as they are on the screen and not in the style sheet.
    colours: list[str] = Field(default_factory=list)
    # sticks-out: the card. Only what is out furthest at each side of it is listed, so the next one is known by its card.
    card: Element | None = None
    scrolls: bool = False  # and the page scrolls sideways because of it, which says it already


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

    kind: Literal[
        "gradient", "shadow", "stripe", "glass", "emoji-icon", "icon-tile", "nested-card", "filled-control", "feature-card", "eyebrow", "hover-move"
    ]
    element: Element
    area: float = 0.0  # of the element, in px²
    stops: list[RGBA] = Field(default_factory=list)  # gradient: its colours in order
    clips_text: bool = False  # gradient: painted into the text
    colour: RGBA | None = None  # shadow, stripe, filled-control, eyebrow: its colour (of the last two: what fills it)
    blur: float = 0.0  # shadow, glass: px
    spread: float = 0.0  # shadow: px
    offset: float = 0.0  # shadow: the longer of its two offsets, px
    alpha: float = 1.0  # glass: how opaque the element's own background is
    # stripe: its width in px; icon-tile: the tile's longer side; hover-move: px it moves or grows by; eyebrow: the font size
    # of the heading under it, 0 when that is not known.
    size: float = 0.0
    aside: bool = False  # eyebrow: not in the middle over the words of the heading, or a link: only what announces something counts
    group: int = 1  # emoji-icon, icon-tile, nested-card, filled-control, feature-card, hover-move: how many alike stand together


class OpenItem(BaseModel):
    """A link or a tab beside others, of a menu in which one says that it is open or looks different from the others."""

    element: Element
    said: bool = False  # by `aria-current` or `aria-selected`, which nobody sees who looks at the page
    shown: bool = False  # none of the others looks the same
    alike: bool = False  # two of the others look the same as each other, and are built as it is
    look: str = ""  # a number made from its colours, lines, fills and weights
    drawing: str = ""  # a number made from what its pictures show


class PageFacts(BaseModel):
    """One page at one width, after it settled."""

    width: int
    height: int
    scheme: Literal["light", "dark"] = "light"  # what the browser said the person prefers; dark only where the page answers to it
    # What was looked at beside the page as it stands, whether or not it showed anything: "dark" on the light page that was
    # asked for its dark mode. A look without it (an older file, a page that took too long) says nothing about that.
    tried: list[Literal["hover", "focus", "dark"]] = Field(default_factory=list)
    elements: int = 0  # visible elements looked at
    truncated: bool = False  # the page has more elements than are looked at
    unknown_contrast: int = 0  # texts over an image, a gradient, another layer or a background that changes: not judged, never failed
    # Those texts, whatever the reason: a photo lies there, something covers them, a hair decides, or the time was over
    # (`cut_short`). Any of them may be as pale here as it is in another look. With fewer names than `unknown_contrast` it can be
    # any text of the page. Whoever compares two looks asks `compare.py: Contrast`.
    unread: list[Element] = Field(default_factory=list)
    cut_short: bool = False  # it would have taken too long to look at each of them in a picture of the screen (ground.py)
    no_picture: bool = False  # such a picture could not be taken or read: a fault, and no matter of time
    frames_left_out: int = 0  # frames of another site: not the app's, so not looked at
    problems: list[Problem] = Field(default_factory=list)
    used: list[Used] = Field(default_factory=list)
    decor: list[Decor] = Field(default_factory=list)
    texts: list[str] = Field(default_factory=list)  # what stands on the page to read, each text once, masked and cut like a name
    open_items: list[OpenItem] = Field(default_factory=list)  # of its menus and tabs, as the page stands


class Heading(BaseModel):
    """One heading as it is laid out at the width a page is opened with."""

    words: str = ""  # page text, masked and cut
    font: str = ""  # the first font it asks for, as the page writes it: page text
    size: float = 0.0  # px


class Ground(BaseModel):
    """One colour that something large stands on, and one of the things."""

    colour: str  # "#rrggbb"
    kind: Literal["section", "panel"]  # as wide as the page, or a box on it
    area: float = 0.0  # of all of them together, in px²
    count: int = 1
    nested: bool = False  # one of them stands in another panel, or another panel in it
    behind: str = ""  # the colour it stands on itself. "" on a gradient or a picture
    element: Element = Field(default_factory=Element)


class Box(BaseModel):
    """What a person sees as a box, by its fill, its edge or its shadow, and the corners it has."""

    corner: str  # as the page has it: "18px", "0px" for a square one, "8%", "pill" for one that is all round at any size
    radius: float = 0.0  # px, as it is drawn: no more than half of its shorter side
    round: bool = False  # it is drawn all round, by whatever value
    area: float = 0.0  # px²
    says: str = ""  # a number made from its text, to find it again under another class. No text: see `parts.js`
    element: Element = Field(default_factory=Element)


class Picture(BaseModel):
    """Something to look at: a picture, or a block without a word in it that shapes are drawn in."""

    kind: Literal["img", "svg", "canvas", "video", "drawn"]
    width: float = 0.0
    height: float = 0.0
    element: Element = Field(default_factory=Element)


class Parts(BaseModel):
    """What a page is made of, for a run that replaces some of it and has to leave the rest (``parts.py``)."""

    headings: list[Heading] = Field(default_factory=list)
    text_font: str = ""  # the font most letters outside headings are set in, as the page writes it: page text
    page: str = ""  # the colour the page itself stands on; "" where that is a gradient or a picture
    grounds: list[Ground] = Field(default_factory=list)
    low: list[Ground] = Field(default_factory=list)  # what is too low or too small for a panel, and may have been one
    boxes: list[Box] = Field(default_factory=list)
    pictures: list[Picture] = Field(default_factory=list)


class Look(BaseModel):
    """One state of one page, at every width."""

    path: str  # the page's path with ids and numbers replaced (measure.py: page_of), no query, masked
    # How it was reached: "" for the page as it opens, else "contract/check" whose steps led to it.
    after: str = ""
    # The app answered that it has no such page (404 or 410): what it showed instead is not how the app looks.
    missing: bool = False
    # The check only opened the page: its state is the page as it opens, whatever `after` says.
    as_opened: bool = True
    # It was opened after checks had changed the app's data, which nothing put back: an item can be gone, and a list empty.
    after_checks: bool = False
    pages: list[PageFacts] = Field(default_factory=list)
    # Pictures by width, relative to the run folder.
    shots: dict[int, str] = Field(default_factory=dict)
    dark_shot: str = ""  # the one picture of the page as somebody sees it who prefers dark
    # Why it was not measured, or not in full; `pages` holds what was done.
    problem: str = ""
    unfinished: bool = False  # parts that show only when they are scrolled to were not all looked at
    # The page was in the same state as one measured already in this go: these are the numbers of that look (its `after`).
    same_as: str = ""
    # Where the page links to: paths of this app, as `measure.py: links_of` cleans them. Page text: data.
    links: list[str] = Field(default_factory=list)
    # The cookies of the signed-in state it was opened with that were gone or empty after it, by name and place. For
    # `pages.py`, in the same go: it is in no file.
    lost_cookies: list[str] = Field(default_factory=list, exclude=True)
    # The texts a person can read on it (`said.py`), masked. Only read where the looks of a page are to be replaced.
    texts: list[str] = Field(default_factory=list)
    parts: Parts | None = None  # read together with them, and None where they were not


class Looks(BaseModel):
    """What was measured in one go: the project before the change, or one attempt. Saved as ``look.json``."""

    looks: list[Look] = Field(default_factory=list)
    widths: list[int] = Field(default_factory=lambda: list(DEFAULT_WIDTHS))
    # Why nothing was measured, in one line; "" when something was.
    why: str = ""
    # The pages that were opened by their address and not left there by a check: the address -> the `path` of its look.
    opened: dict[str, str] = Field(default_factory=dict)
    # Of these, and of those whose look was thrown away, the addresses that were opened only because a page links to them.
    linked: list[str] = Field(default_factory=list)
    # How many more pages these link to that were not opened, and why no more were, in Contexer's words (`pages.py`).
    not_opened: int = 0
    why_not_opened: str = ""
    # Of an attempt that passed: the pages of a list to remove at widths nobody could know before (``drawn.py``), a look for each.
    between: Looks | None = None
    # Of ``between``: some of these pages on the code as it was found, at the widths where nobody could say otherwise whose a thing is.
    as_found: Looks | None = None

    @property
    def measured(self) -> bool:
        return any(look.pages for look in self.looks)


# Whether the change made it: "new"; "before": the app had it already; "unclear": seen in a state nobody measured before the
# change, or on a text nobody could judge then, and the change does not name the element, so nothing says which.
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
    # Seen by who prefers dark, under the pointer or with the keyboard: in Contexer's words, "" for the page as it stands.
    when: str = ""
