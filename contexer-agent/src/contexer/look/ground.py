"""The contrast of a text whose ground the style sheets do not tell: something that is not around it lies behind it, such as a
band or a wave under a hero. The browser has painted both, so the ground is read from a picture of the screen (``ground.js``).

A wrong "hard to read" costs more than a missed one, so a text is judged only when nobody can doubt it:

- One colour lies behind half of it or more, and most of it stands on colours it is pale on. In a strong gradient no colour
  does, and a photo is not asked about at all (``facts.js``: ``unclear``): it can still be on its way.
- Letters in the ink that the style names are there to be seen, and nothing else is. So a text that is covered, or is seen
  through a veil, is not judged. One in the very colour of its ground has no letters to find: there the browser has to say that
  this text is what lies on top.
- It is so for a while: nothing on the page stirred, or a second picture shows the same.
- The contrast is not just under what is needed: colours are rounded on their way to the screen.

Any other text stays "not judged" and is counted. ``unread`` names those that the picture did not show, or that have nearly
enough contrast, so that ``compare.py`` does not call one new that may have been as pale before.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, Field

from contexer.look.colour import contrast, to_hex
from contexer.look.models import MOST_PER_RULE
from contexer.look.world import World

MOST_SCREENS = 6  # at one width: each is scrolled to, and takes less than a tenth of a second
AGAIN_SECONDS = 0.15  # how long a pale text has to be one, as measure.py: _AGAIN_SECONDS
HALF, MOST, ALL = 0.5, 0.6, 0.9  # of a text: what has to stand on one colour; and on such it is pale on, or can be read on
ONE_SHADE, NO_LETTERS = 8, 4  # as in ground.js, of 255
NEARLY = 0.95  # of the contrast that is needed: with more than this and less than all of it, nobody can tell

Channel = Annotated[int, Field(ge=0, le=255)]
Colour = tuple[Channel, Channel, Channel]
Part = Annotated[float, Field(ge=0, le=1.001)]


class Ground(BaseModel):
    colour: Colour
    part: Part  # of the text that stands on it


class Read(BaseModel):
    """What the picture shows of one text, by its number in ``facts.js``."""

    n: int = Field(ge=0)
    needed: float = Field(ge=1, le=21)
    ink: tuple[Channel, Channel, Channel, Annotated[float, Field(ge=0, le=1)]]
    grounds: list[Ground] = Field(default_factory=list)
    covered: Part = 0.0
    moved: bool = False


@dataclass(frozen=True)
class Told:
    """``low``: it is hard to read; ``fine``: it is not; ``nearly``: a hair decides. None of them when nobody can tell."""

    ink: tuple[float, ...] = ()
    ground: Colour = (0, 0, 0)
    contrast: float = 0.0
    needed: float = 0.0
    low: bool = False
    fine: bool = False
    nearly: bool = False
    hidden: bool = False  # there are no letters to be seen in it, or in a part of it


@dataclass
class Grounds:
    """What was found so far: it counts, also when time runs out."""

    low: dict[int, Told] = field(default_factory=dict)
    fine: set[int] = field(default_factory=set)
    unclear: set[int] = field(default_factory=set)  # seen, and nobody can tell
    problems: list[dict[str, Any]] = field(default_factory=list)  # `low`, in the words of facts.js
    unread: list[dict[str, Any]] = field(default_factory=list)  # the elements of all the others


def told(read: Read) -> Told:
    """What ``read`` says of one text."""

    def part_on(colour: Colour) -> float:
        return sum(ground.part for ground in read.grounds if _apart(ground.colour, colour) <= ONE_SHADE)

    def ink_on(colour: Colour) -> tuple[float, ...]:
        return tuple(below + (channel - below) * read.ink[3] for channel, below in zip(read.ink[:3], colour))

    if not read.grounds:
        return Told()
    ground = max(read.grounds, key=lambda one: (part_on(one.colour), one.part)).colour
    found, part = contrast(ink_on(ground), ground), part_on(ground)
    pale = [one for one in read.grounds if contrast(ink_on(one.colour), one.colour) < read.needed * NEARLY]
    low = found < read.needed * NEARLY
    return Told(
        ink_on(ground),
        ground,
        found,
        read.needed,
        low=low and part >= HALF and sum(one.part for one in pale) >= MOST,
        fine=found >= read.needed and part >= ALL,
        nearly=not low and found < read.needed and part >= MOST,
        hidden=any(_apart(ink_on(one.colour), one.colour) < NO_LETTERS for one in pale),
    )


def _apart(one: Sequence[float], other: Sequence[float]) -> float:
    return max((abs(a - b) for a, b in zip(one, other)), default=0.0)


async def read_grounds(world: World, into: Grounds, seconds: float) -> None:
    """Look at the texts ``facts.js`` left for the picture, screen by screen from the top, and once more at those that are pale.

    ``seconds``: how long the caller waits. Half of it is for the first look, so that something is left for the second one.
    """
    began = time.monotonic()
    pale: dict[int, Told] = {}
    while_calm: dict[int, str] = {}  # what the page said of itself when each of them was read
    wait = began  # until then nobody knows whether it stays so
    some: str | list[int] | None = "all"
    for _ in range(MOST_SCREENS):
        if time.monotonic() - began > seconds / 2 or not (part := await world.call("nextTexts", some)):
            break
        some = None
        reads, calm, ms = await _read(world, part)
        for read in reads:
            verdict = told(read)
            pale.pop(read.n, None)  # one that was partly under a bar is read again once it is free of it, and that counts
            if await _is_pale(world, read, verdict):
                pale[read.n], while_calm[read.n] = verdict, calm
                wait = max(wait, time.monotonic() + AGAIN_SECONDS - ms / 1000)
            elif verdict.fine:
                into.fine.add(read.n)
            elif not read.moved and not verdict.nearly and read.covered <= 1 - MOST:
                into.unclear.add(read.n)
    if not pale:
        return
    await asyncio.sleep(max(0.0, wait - time.monotonic()))
    now = await world.call("stirred")
    into.low = {n: verdict for n, verdict in pale.items() if while_calm[n] == now}
    some = [n for n in pale if n not in into.low]
    while some != [] and (part := await world.call("nextTexts", some)):
        some = None
        for read in (await _read(world, part))[0]:
            verdict = told(read)
            if await _is_pale(world, read, verdict) and _apart(verdict.ground, pale[read.n].ground) <= ONE_SHADE:
                into.low[read.n] = verdict


async def name_texts(world: World, into: Grounds) -> None:
    """Put the page back as it was, and say which texts are pale and of which nothing was said."""
    await world.call("putTextsBack")
    pale = list(into.low)[:MOST_PER_RULE]
    called = await world.call("calledTexts", {"some": pale, "not": [*into.low, *into.fine, *into.unclear], "most": MOST_PER_RULE})
    into.unread = called["others"]
    into.problems = [_problem(element, into.low[n]) for n, element in zip(pale, called["some"])]


def _problem(element: dict[str, Any], verdict: Told) -> dict[str, Any]:
    cut = int(verdict.contrast * 100 + 1e-9) / 100  # 4.499 is not 4.5
    colours = [to_hex(verdict.ink), to_hex(verdict.ground)]
    return {"rule": "low-contrast", "element": element, "found": f"{cut:.2f}:1", "needed": f"{verdict.needed:g}:1", "colours": colours}


async def _read(world: World, part: dict[str, float]) -> tuple[list[Read], str, float]:
    answer = await world.call("readTexts", await picture(world, part))
    return [Read.model_validate(one) for one in answer["found"]], answer["calm"], answer["ms"]


async def picture(world: World, part: dict[str, float]) -> str:
    """A part of the screen as it is, to the last pixel. The page is not told, as long as nothing outside the screen is asked for."""
    return (await world.send("Page.captureScreenshot", format="png", optimizeForSpeed=True, clip={**part, "scale": 1}))["data"]


async def _is_pale(world: World, read: Read, verdict: Told) -> bool:
    return verdict.low and (not verdict.hidden or await _is_on_top(world, read.n))


async def _is_on_top(world: World, n: int) -> bool:
    """Whether nothing lies over this text, what takes no clicks included. That is asked of the browser at five of its points."""
    points: Iterable[Sequence[int]] = await world.call("pointsOf", n)
    text = await _node(world, f"contexer.textAt({int(n)})")
    asked = [world.send("DOM.getNodeForLocation", x=x, y=y, includeUserAgentShadowDOM=False, ignorePointerEventsNone=True) for x, y in points]
    return bool(asked) and all(hit["backendNodeId"] == text for hit in await asyncio.gather(*asked))


async def _node(world: World, expression: str) -> int:
    return (await world.send("DOM.describeNode", objectId=await world.node(expression)))["node"]["backendNodeId"]
