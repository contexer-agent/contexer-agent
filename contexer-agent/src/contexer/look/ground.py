"""The contrast of a text whose ground the style sheets do not tell: something that is not around it lies behind it, such as a
band or a wave under a hero. The browser has painted both, so the ground is read from a picture of the screen (``ground.js``).

A wrong "hard to read" costs more than a missed one, so a text is judged only when nobody can doubt it:

- One colour lies behind half of it or more, and most of it stands on colours it is pale on. In a strong gradient no colour
  does, and a photo is not asked about at all (``facts.js``: ``unclear``): it can still be on its way.
- Letters in the ink that the style names are there to be seen, and nothing else is. So a text that is covered, or is seen
  through a veil, is not judged. One in the very colour of its ground has no letters to find: there the browser has to say that
  this text is what lies on top.
- It is so in the middle of the screen, where a person reads it: near the edge a text may be on its way in, and a layer that
  changes with each section may still have the colour of the one before.
- It is so for a while: nothing on the page stirred, or later pictures show the same words in the same ink on the same ground.
- Nothing is on its way that the page asked its server for since it was scrolled (``Coming``): that can be what lies behind it.
- The contrast is not just under what is needed: colours are rounded on their way to the screen.

Any other text stays "not judged": it is counted and named (``PageFacts.unread``), so that nobody calls one new that may have
been as pale before, or gone that may still be so.

The other way round for a text that is pale by the styles and stands on the page itself, which may take another background for
each part of it: that one stays pale. It is taken back only when it stands on another background where a person reads it, and
the picture shows that it can be read there (:func:`read_where_it_turns`).
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, Field

from contexer.look.colour import contrast, to_hex
from contexer.look.models import Element, Problem
from contexer.look.world import World

AGAIN_SECONDS = 0.5  # how long a pale text has to be one: some scripts wait a moment before they change what was scrolled to
PAINTED = 0.05  # seconds, three frames: what has come is on the screen by then
MOST_TRIES = 3  # to read one text while something is always on its way
HALF, MOST, ALL = 0.5, 0.6, 0.9  # of a text: what has to stand on one colour; and on such it is pale on, or can be read on
ONE_SHADE, NO_LETTERS = 8, 4  # as in ground.js, of 255
NEARLY = 0.95  # of the contrast that is needed: with more than this and less than all of it, nobody can tell
VERY_PALE = 2.0  # nobody writes a text like that, so its page may turn later than others do, which takes longer to find out
MOST_TRIED, MOST_OF_A_KIND = 12, 4  # texts to find out whether a page turns at all, and of those in one colour on one ground
MOST_STEPS = 20  # a page that changes its background step by step is looked at so often, 0.1 s from one to the next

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
    on_top: bool = False  # nothing lies over it, not even something that cannot be seen
    middle: bool = False  # it stood in the middle of the screen, or as near to it as the page lets it
    coming: bool = False  # it is clearer than it was, and not whole yet, or it is so faint that it waits for that
    turns: bool = False  # what it is scrolled over may take another colour for each part: a layer that stays on the screen, or the page


@dataclass(frozen=True)
class Told:
    """``low``: it is hard to read; ``fine``: it is not. Neither when nobody can tell."""

    ink: tuple[float, ...] = ()
    ground: Colour = (0, 0, 0)
    contrast: float = 0.0
    needed: float = 0.0
    low: bool = False
    fine: bool = False
    hidden: bool = False  # there are no letters to be seen in it, or in a part of it


@dataclass
class Grounds:
    """What was found so far: it counts, also when time runs out."""

    low: dict[int, Told] = field(default_factory=dict)  # by the number of the text
    fine: set[int] = field(default_factory=set)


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
        hidden=any(_apart(ink_on(one.colour), one.colour) < NO_LETTERS for one in pale),
    )


def _apart(one: Sequence[float], other: Sequence[float]) -> float:
    return max((abs(a - b) for a, b in zip(one, other)), default=0.0)


class Coming:
    """What a page asked its server for since it was scrolled, and has not got: a photo, or the colour of a band."""

    def __init__(self) -> None:
        self._began: dict[Hashable, tuple[float, bool]] = {}  # when each was asked for, and whether it is never answered
        self._scrolled = math.inf  # what it asked for before that is not because of what came onto the screen
        self._came = -math.inf  # when the last of them did

    def scrolled(self, at: float) -> None:
        self._scrolled = min(self._scrolled, at)

    def began(self, one: Hashable, *, held: bool) -> None:
        self._began[one] = time.monotonic(), held

    def ended(self, one: Hashable) -> None:
        if self._began.pop(one, (-math.inf, False))[0] >= self._scrolled:
            self._came = time.monotonic()

    def _open(self) -> list[bool]:
        return [held for began, held in self._began.values() if began >= self._scrolled]

    def never(self) -> bool:
        """Whether something of it gets no answer as long as the page is measured. Nobody knows what the page would show then."""
        return any(self._open())

    def quiet(self) -> float:
        """For how many seconds nothing was on its way: 0 while something is."""
        return 0.0 if self._open() else time.monotonic() - self._came


@dataclass(frozen=True)
class _Pale:
    """A text that is pale where a person reads it, until it is known to stay so."""

    read: Read
    told: Told
    calm: str  # what the page said of itself then: the same as long as nothing on it stirs
    since: float  # and since when it had been so


class _Reader:
    def __init__(self, world: World, into: Grounds, coming: Coming) -> None:
        self.world, self.into, self.coming = world, into, coming
        self.pale: dict[int, _Pale] = {}
        self.again: list[int] = []  # pale near the edge of the screen, or read while something was on its way: that says nothing yet
        self.free: set[int] = set()  # of the pale: those that were read, and left again, before anything was asked for
        self._tries: Counter[int] = Counter()

    def _later(self, n: int) -> None:
        self._tries[n] += 1
        if self._tries[n] <= MOST_TRIES:
            self.again.append(n)

    async def screen(self, ask: dict[str, Any] | None) -> list[Read] | None:
        """Read the texts on the next screen; None when there is none. ``ask``: the texts to wait for from now on."""
        if self.coming.quiet() >= PAINTED:
            self.free |= set(self.pale)  # what is asked for from now on is because of what comes onto the screen now
        if not (part := await self.world.call("nextTexts", ask)):
            return None
        answer = await self.world.call("readTexts", await picture(self.world, part))
        reads, now = [Read.model_validate(one) for one in answer["found"]], time.monotonic()
        there = self.coming.quiet() >= PAINTED
        self.stays(answer["calm"])
        for read in reads:
            verdict = told(read)
            # One that was partly under a bar is read again once it is free of it, and what is read last counts.
            self.pale.pop(read.n, None)
            self.free.discard(read.n)
            self.into.low.pop(read.n, None)
            self.into.fine.discard(read.n)
            if not (verdict.fine or verdict.low):
                pass
            elif not there:
                self._later(read.n)
            elif verdict.fine:
                self.into.fine.add(read.n)
            elif read.coming:
                pass  # they can be read when they are there, or nobody knows yet
            elif not read.middle:
                self._later(read.n)
            elif read.on_top or not verdict.hidden:
                self.pale[read.n] = _Pale(read, verdict, answer["calm"], now - answer["ms"] / 1000)
        self.stays(answer["calm"])
        return reads

    def stays(self, calm: str) -> None:
        """Keep what is pale for long enough while nothing stirred. At once: the time may be over before the next screen comes."""
        there = self.coming.quiet() >= AGAIN_SECONDS
        for n, pale in list(self.pale.items()):
            if not pale.read.turns and calm and pale.calm == calm and (there or n in self.free) and time.monotonic() - pale.since >= AGAIN_SECONDS:
                self.into.low[n] = self.pale.pop(n).told

    async def _quiet(self, seconds: float) -> bool:
        """Wait until what was on its way has come, ``seconds`` ago, and keep what stays pale meanwhile. Not for what never comes."""
        while (left := seconds - self.coming.quiet()) > 0 and not self.coming.never():
            await asyncio.sleep(max(0.01, min(left, PAINTED)))
            self.stays(await self.world.call("stirred"))
        return not self.coming.never()

    async def in_the_middle(self, last: bool) -> None:
        """Bring those that were read too early, or near the edge of the screen, to where a person reads them.

        ``last``: there is nothing else to be read, so it is waited for what is on its way.
        """
        if (self.coming.quiet() < PAINTED and not last) or not self.again or not await self._quiet(PAINTED):
            return
        asked, self.again = list(dict.fromkeys(self.again)), []
        ask: dict[str, Any] | None = {"some": asked, "middle": True}
        while await self.screen(ask) is not None:
            ask = None

    async def twice(self, last: bool) -> None:
        """Look once more at those beside which something stirred, or that lie on what may turn with each part of the page.

        A page that never stands still can have a text that does.

        ``last``: as before, and so it is waited for those beside which nothing did.
        """
        last = last or self.coming.never()
        if self.coming.quiet() < AGAIN_SECONDS and not last:
            return
        calm = await self.world.call("stirred")
        now = {n: pale for n, pale in self.pale.items() if last or pale.read.turns or pale.calm != calm}
        if not now:
            return
        await asyncio.sleep(max(0.0, max(pale.since for pale in now.values()) + AGAIN_SECONDS - time.monotonic()))
        self.stays(await self.world.call("stirred"))
        first = {n: self.pale.pop(n) for n in now if n in self.pale}
        while first and await self._quiet(AGAIN_SECONDS) and (still := await self._alike(first)) is not None:
            if turning := {n: still.pop(n) for n in list(still) if still[n].read.turns}:
                still |= await self._stay(turning)
            self.into.low.update({n: pale.told for n, pale in still.items()})

    async def _stay(self, turning: dict[int, _Pale]) -> dict[int, _Pale]:
        """Those that stay pale while the page stays where it is: some pages change the layer only when the scrolling has stopped."""
        await asyncio.sleep(max(0.0, max(pale.since for pale in turning.values()) + AGAIN_SECONDS - time.monotonic()))
        if not await self._quiet(AGAIN_SECONDS):
            return {}
        calm = await self.world.call("stirred")
        return turning if all(pale.calm == calm for pale in turning.values()) else await self._alike(turning) or {}

    async def _alike(self, first: dict[int, _Pale]) -> dict[int, _Pale] | None:
        """Look at some of ``first`` again, and take them out of it: those that are as they were then. None when there is none to be seen."""
        if (reads := await self.screen({"some": list(first), "middle": True})) is None:
            return None
        both = [(n, first.pop(n), self.pale.pop(n, None)) for n in {read.n for read in reads} & first.keys()]
        if not both:
            return None
        return {n: now for n, was, now in both if now is not None and was.read.ink == now.read.ink and _apart(was.told.ground, now.told.ground) <= ONE_SHADE}


async def read_grounds(world: World, page: str, into: Grounds, seconds: float, coming: Coming | None = None) -> None:
    """Look at the texts ``facts.js`` left for the picture, screen by screen from the top, and once more at those that are pale.

    ``page``: its width and scheme, as ``facts.js`` keeps them. ``seconds``: how long the caller waits, and nothing else ends this
    before every text was looked at. What is in ``into`` by then counts. So after half of the time that is left the second looks have
    their turn, and then the first look goes on. ``coming``: what the page asks for. After the first of it that is never answered
    nothing more is read.
    """
    coming = coming or Coming()
    coming.scrolled(time.monotonic())
    over, reader = time.monotonic() + seconds, _Reader(world, into, coming)
    ask: dict[str, Any] | None = {"page": page, "some": "all", "middle": False}
    more = True
    while (more or reader.again or reader.pale) and not coming.never():
        until = (time.monotonic() + over) / 2
        while more and (more := await reader.screen(ask) is not None) and time.monotonic() < until and not coming.never():
            ask = None
        await reader.in_the_middle(last=not more)
        await reader.twice(last=not more)
        ask = {"some": "rest", "middle": False}


@dataclass
class Turned:
    """What was found so far about the texts that are pale on the page itself: it counts, also when time runs out."""

    fine: set[int] = field(default_factory=set)  # those that can be read where a person reads them, by their number
    read: set[int] = field(default_factory=set)  # those that could be read when they were looked at
    others: set[int] = field(default_factory=set)  # those that stand on another background there
    late: bool = False  # the page changes its background only when the scrolling has stopped
    smooth: bool = False  # it goes through the backgrounds of other parts on its way, so nobody knows what a text was read on


async def read_where_it_turns(world: World, page: str, pale: dict[int, Problem], into: Turned, *, listens: bool) -> None:
    """Bring each text that is pale on the page itself to the middle of the screen, and read it there if it stands on something else.

    ``pale``: the problem of each, by its number in ``facts.js``. No picture is taken of one that stands on what it stood on, and a
    page that does not turn is not scrolled to all of them. ``listens``: a script of the page hears that it is scrolled. Whether
    the page is late is tried with the palest text, and only when that is one nobody would write. The lowest comes first: the way
    to it says of all above it whether the page goes straight to the background of a part.
    """

    async def look(some: list[int], *, more: bool = False) -> None:
        ask: dict[str, Any] | None = {"page": f"{page} again", "some": some[::-1], "late": into.late}
        while not into.smooth and (part := await world.call("nextOnAnother", ask)):
            ask = None
            await _read_on_another(world, part, into)
            if not more:
                await _keep(world, into)
        if not more:
            await _keep(world, into)
            await known_already(world, into)

    if not into.late:
        await look(few := _a_few(pale))
        if into.others and not into.smooth:
            await look([n for n in pale if n not in few])
    left = {n: _contrast(problem) for n, problem in pale.items() if n not in into.others}
    if into.smooth:
        return
    if not into.late and left and min(left.values()) < VERY_PALE and (listens or into.others):
        into.late = True
        await look([palest := min(left, key=lambda n: (left[n], -n))], more=True)
        into.late = palest in into.others
    if into.late:
        await look([n for n in pale if n not in into.others])


def _contrast(problem: Problem) -> float:
    return float(problem.found.partition(":")[0])


def _a_few(pale: dict[int, Problem]) -> list[int]:
    """Some texts of each colour, spread over the page, the palest colours first. A page that turns for none of them does not turn."""
    kinds: dict[tuple[str, ...], list[int]] = {}
    for n in sorted(pale, key=lambda n: (_contrast(pale[n]), n)):
        kinds.setdefault(tuple(pale[n].colours), []).append(n)
    each = max(1, min(MOST_OF_A_KIND, MOST_TRIED // len(kinds)))
    return sorted({kind[i * (len(kind) - 1) // max(1, each - 1)] for kind in list(kinds.values())[:MOST_TRIED] for i in range(each)})


async def _keep(world: World, into: Turned) -> None:
    """Those that could be read count when the page goes straight to what it has behind them."""
    if not into.smooth and (read := into.read - into.fine):
        into.smooth = not await world.call("goesStraight", sorted(read))
        if not into.smooth:
            into.fine |= read


async def known_already(world: World, into: Turned) -> None:
    """Those that were read at another width, and stand on the same here."""
    known = set(await world.call("alsoKnown"))
    into.others |= known
    if not into.smooth:
        into.fine |= known


async def _read_on_another(world: World, part: dict[str, float] | None, into: Turned) -> None:
    """Read the texts on the screen until the page stays as it is. One can be read when it stays so, or when it gets clearer still.

    One that gets paler stands on what the page had for the part before.
    """
    before: dict[int, Told] = {}
    for _ in range(MOST_STEPS):
        if not part:
            return
        answer = await world.call("readTexts", await picture(world, part))
        now = {read.n: told(read) for read in map(Read.model_validate, answer["found"])}
        into.others |= now.keys()
        stays = await world.call("stay")
        was_fine = {n for n, one in before.items() if one.fine}
        clearer = {n for n in now.keys() & was_fine if now[n].contrast > before[n].contrast}
        fine = {n for n, one in now.items() if one.fine and (stays or n in clearer)}
        into.read |= fine
        await world.call("canBeRead", sorted(fine))
        if stays or was_fine - clearer or into.read >= now.keys():
            return
        before, part = now, await world.call("onceMore")


def low_contrast(element: Element, verdict: Told) -> Problem:
    """A pale text as a problem, in the words of ``facts.js``."""
    cut = int(verdict.contrast * 100 + 1e-9) / 100  # 4.499 is not 4.5
    colours = [to_hex(verdict.ink), to_hex(verdict.ground)]
    return Problem(rule="low-contrast", element=element, found=f"{cut:.2f}:1", needed=f"{verdict.needed:g}:1", colours=colours)


async def picture(world: World, part: dict[str, float]) -> str:
    """A part of the screen as it is, to the last pixel. The page is not told, as long as nothing outside the screen is asked for.

    The browser counts a picture from the left end of all there is to scroll to. A page that starts at its right end counts what it
    is scrolled by from there, so it is the browser that says where the screen is. A part that is not on it is not guessed at.
    """
    seen = await world.send("Page.getLayoutMetrics")
    screen, shown_at = seen["cssLayoutViewport"], seen["cssVisualViewport"]["scale"]
    if shown_at != 1 or min(part["x"], part["y"]) < 0 or part["x"] + part["width"] > screen["clientWidth"] + 1 or part["y"] + part["height"] > screen["clientHeight"] + 1:
        raise RuntimeError("a picture would not be of the text")
    clip = {**part, "x": part["x"] + screen["pageX"], "y": part["y"] + screen["pageY"], "scale": 1}
    return (await world.send("Page.captureScreenshot", format="png", optimizeForSpeed=True, clip=clip))["data"]
