"""What a person approves when AI slop is to be removed from an app: the things that go, and the look that replaces them.

``contexer deslop`` measures the pages, lists what looks generated or strays from the app's own style, and asks which
look comes instead: the app's own, or a new one. The answer is a :class:`Restyle`. It is part of the contract, under its
approval hash, so neither a model nor a coding agent can shorten the list or change the look afterwards.

Two kinds of text are kept apart here, because this goes into a coding agent's prompt:

* values (a colour, a number, a font from a list, the name of a device from a list), which code checks;
* words of a page or of a model (``Item.seen``, ``Direction.idea``), which a person reads and which go into a prompt only
  inside the untrusted block, or not at all.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Style = Literal["own", "fresh"]
Source = Literal["own", "curated", "model"]
Density = Literal["compact", "regular", "roomy"]
_HEX = re.compile(r"#[0-9a-f]{6}")
_FONT = re.compile(r"[A-Za-z0-9 -]{0,40}")
_CORNER = re.compile(r"[0-9]{1,4}(\.[0-9]{1,3})?px|pill")


class Item(BaseModel):
    """One thing to remove, as it was measured before the change."""

    model_config = ConfigDict(extra="forbid")

    rule: str  # a rule of look/models.py, or of look/strays.py
    path: str = ""  # the page it is on. Page text: data
    said: str = ""  # Contexer's own words and numbers
    seen: str = ""  # the elements, as the page names them. Page text: data
    count: int = 1
    when: str = ""  # `Finding.when`: "in dark mode", "under the pointer"; "" for the page as it stands


class Palette(BaseModel):
    """The colours of one look, each ``#rrggbb``."""

    model_config = ConfigDict(extra="forbid")

    paper: str  # the page
    surface: str  # what stands on it: a card, a field, a dialog
    ink: str  # text
    muted: str  # text of less weight
    line: str  # borders and rules
    accent: str  # the one colour that says "this can be used"
    on_accent: str  # text on it

    @field_validator("*")
    @classmethod
    def _a_colour(cls, value: str) -> str:
        if not _HEX.fullmatch(value.lower()):
            raise ValueError("a colour is written #rrggbb")
        return value.lower()


class Direction(BaseModel):
    """A look, as values a stylesheet can hold. ``look/directions.py`` says which values are allowed and checks them."""

    model_config = ConfigDict(extra="forbid")

    name: str  # a word or two for a person to choose by
    source: Source = "curated"
    idea: str = ""  # one sentence for a person. A model's when ``source`` is "model": shown, never sent on
    light: Palette
    dark: Palette | None = None  # only for an app that has a dark mode
    heading_font: str  # a name in look/directions.py: FONTS, or a font the app loads already
    body_font: str
    sizes: list[int] = Field(default_factory=list)  # px, small to large
    weights: list[int] = Field(default_factory=lambda: [400, 600])
    radius: int = 0  # px
    border: int = 1  # px
    shadow: str = ""  # one shadow, for what floats over the page; "" for none
    density: Density = "regular"
    device: str = ""  # a name in look/directions.py: DEVICES, the one thing the look is recognised by


class Today(BaseModel):
    """What the app has today, by role and as it was measured, without what goes (``look/parts.py: values_of_today``).

    For the app's own style: a place to take a replacement from, and no table the pages are to be pressed into.
    """

    model_config = ConfigDict(extra="forbid")

    heading_font: str = ""  # a font code knows by name; "" where only the project can name it
    text_font: str = ""
    heading_sizes: list[int] = Field(default_factory=list)  # px, large to small
    page: str = ""  # the colour the page stands on; "" where that is no flat colour, goes, or could not be read
    panels: list[str] = Field(default_factory=list)  # what cards and boxes stand on, the most used first
    sections: list[str] = Field(default_factory=list)  # and what is as wide as the page: a band, a footer
    # As they are, the most used first: told where nothing was measured that they could be read on, and a look has to guess.
    texts: list[str] = Field(default_factory=list)
    accents: list[str] = Field(default_factory=list)  # what fills the buttons, or else the colour the app uses most
    corners: list[str] = Field(default_factory=list)  # "10px", "pill": the most used first
    dark: bool = False  # it has a dark mode
    night: str = ""  # what the page stands on in it; "" where that was not measured, or goes

    @field_validator("page", "panels", "sections", "texts", "accents")
    @classmethod
    def _colours(cls, value: str | list[str]) -> str | list[str]:
        if any(one and not _HEX.fullmatch(one) for one in ([value] if isinstance(value, str) else value)):
            raise ValueError("a colour is written #rrggbb")
        return value

    @field_validator("corners")
    @classmethod
    def _corners(cls, value: list[str]) -> list[str]:
        if not all(_CORNER.fullmatch(one) for one in value):
            raise ValueError("a corner is written 10px or pill")
        return value

    @field_validator("heading_font", "text_font")
    @classmethod
    def _a_font(cls, value: str) -> str:
        if not _FONT.fullmatch(value):
            raise ValueError("a font is given by a plain name")
        return value


BEFORE_THAT = "; before that: "  # stands between the words of a wish that was typed in several goes, the last ones first


class Restyle(BaseModel):
    """What was approved: these things go, this look comes, and nothing the pages do or say changes."""

    model_config = ConfigDict(extra="forbid")

    style: Style = "own"
    pages: list[str] = Field(default_factory=list)  # the pages it is about, as they are opened
    remove: list[Item] = Field(default_factory=list)
    direction: Direction | None = None  # the look that comes; for "own" the app's, without what is removed
    today: Today | None = None  # for "own": what the app has that is not on the list, to take a replacement from
    wish: str = ""  # the person's own words for the look: theirs, so they go to the coding agent as they are
    guide: str = ""  # a file of the project that describes its design, such as DESIGN.md: a path inside it
