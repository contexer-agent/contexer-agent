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

So does a text that is pale on the page itself, when the page has another background for it once it is in the middle of the
screen, one it could be read on (:func:`where_it_turns`). That it can be read is not said: a page that turns may be on its way, or
turn back a moment later, and a text that was called readable by mistake is one nobody hears of.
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
    """What was found so far of the texts that are pale on the page itself: it counts, also when the time runs out."""

    others: set[int] = field(default_factory=set)  # those that have a background they may be read on where a person reads them
    stay: set[int] = field(default_factory=set)  # those that are pale there too
    late: bool = False  # the page changes its background only a while after the scrolling

    def not_judged(self, pale: dict[int, Problem], elsewhere: dict[int, bool]) -> set[int]:
        """The texts nobody can call pale. On a page that turns, that may be one there was no time to look at.

        ``elsewhere``: what was found of the same text at another width. When that is not known either, the text is as the next
        ones before and after it in the same colours are: it is pale when they stay so.
        """
        if not self.others and not any(elsewhere.values()):
            return set()
        found = set(self.others)
        for kind in _kinds(pale):
            for place, n in enumerate(kind):
                if n in self.others or n in self.stay:
                    continue
                if n in elsewhere:
                    found |= {n} if elsewhere[n] else set()
                    continue
                known = self.others | self.stay
                near = [next((one for one in ones if one in known), None) for ones in (kind[:place][::-1], kind[place + 1 :])]
                if near == [None, None] or self.others & set(near):
                    found.add(n)
        return found


async def where_it_turns(world: World, page: str, pale: dict[int, Problem], into: Turned, seconds: float, *, listens: bool, turns: bool) -> None:
    """Which of the texts in ``pale``, by the number ``facts.js`` gave each, may be read in the middle of the screen.

    A few are tried first, and the others only on a page that ``turns``: for one of them, or at another width. ``listens``: a
    script of the page hears that it is scrolled. Whether it answers late is tried with the palest text, and only when that is one
    nobody would write.
    """
    until = time.monotonic() + seconds

    async def look(some: list[int]) -> None:
        if some and (ms := round((until - time.monotonic()) * 1000)) > 0:
            answer = await world.call("turned", {"page": f"{page} again", "some": some, "late": into.late, "ms": ms})
            into.others |= set(answer["other"])
            into.stay = (into.stay | set(answer["stay"])) - into.others
            if answer["late"] and not into.late:
                into.late, into.stay = True, set()  # those were asked before the page had answered

    kinds = [_spread(kind) for kind in _kinds(pale)]
    each = max(1, min(MOST_OF_A_KIND, MOST_TRIED // len(kinds)))
    few = [kind[i] for i in range(each) for kind in kinds[:MOST_TRIED] if i < len(kind)]
    await look(few)
    if not into.others and not into.late and listens and _contrast(pale[few[0]]) < VERY_PALE:
        into.late = True
        await look(few[:1])
        into.late = bool(into.others)
        if into.late:
            into.stay.clear()
    if into.others or into.late or turns:
        every = [kind[i] for i in range(max(map(len, kinds))) for kind in kinds if i < len(kind)]
        await look([n for n in every if n not in into.others and n not in into.stay])


def _contrast(problem: Problem) -> float:
    return float(problem.found.partition(":")[0])


def _kinds(pale: dict[int, Problem]) -> list[list[int]]:
    """The texts in one colour on one ground, in the order of the page; the palest colours first."""
    kinds: dict[tuple[str, ...], list[int]] = {}
    for n in sorted(pale):
        kinds.setdefault((*pale[n].colours, pale[n].needed), []).append(n)
    return sorted(kinds.values(), key=lambda kind: (_contrast(pale[kind[0]]), kind[0]))


def _spread(ones: list[int]) -> list[int]:
    """The same, with the first, the last and those halfway between two before all others: any part of it is spread over the page."""
    order, gaps = [ones[0], ones[-1]], [(0, len(ones) - 1)]
    for first, last in gaps:
        if last - first > 1:
            middle = (first + last) // 2
            order.append(ones[middle])
            gaps += [(first, middle), (middle, last)]
    return list(dict.fromkeys(order))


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
