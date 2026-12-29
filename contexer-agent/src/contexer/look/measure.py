"""Measure how a page looks, at each width. The page is of no use to anybody afterwards: whoever opened it closes it.

The page is one a check already has open (:meth:`LookMeter.judged`, the runner's ``on_judged``) or one opened by
its path (:func:`measure_pages`). Each width is a resize, unless the window has it already, a wait until the page stands
still, and ``facts.js``. At the widest one the page is also looked at under the pointer and the keyboard (``states.py``),
and in the dark if it has a dark mode; the frames of the app that stand in the page are part of it at every width.

What keeps it honest and cheap:

- It costs the app nothing: from the start of a look the page gets no answer to what it asks its server for by itself
  (:func:`_hold_requests`).
- The script runs in an isolated world through CDP (``world.py``): it sees the page's elements and not the page's
  JavaScript, so a page that replaces ``getComputedStyle`` cannot fool it, and a content policy does not stop it.
- What a page shows only when it is scrolled to is scrolled to first (``page.js``: ``reveal``).
- The page is scrolled for the texts that only a picture tells of, and after that for those that are pale on the page itself
  (``ground.py``), when all else is measured: that loads pictures and sets off scripts, and nothing it did is said of the page.
- A page that is still moving is no finding. A page in which nothing happened since it was resized is measured once, and
  is asked afterwards whether it is still the same. Any other gets time to settle, and a problem of it counts only when a
  second look, a moment later, sees it too. A page in the same state as one measured before is not measured again.
- Everything has a time limit and nothing here raises for a page: what went wrong is the look's ``problem``.

Every name, id, class and font comes from the page. It is masked here, whole, and then cut.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urljoin
from weakref import WeakSet

from contexer.browser.launch import chromium, close_browser
from contexer.look.ground import Coming, Grounds, Turned, low_contrast, read_grounds, where_it_turns
from contexer.look.models import DEFAULT_WIDTHS, MOST_PER_RULE, MOST_TEXTS, Decor, Look, Looks, PageFacts, Problem
from contexer.look.pages import LEFT_THE_APP, SENDS
from contexer.look.paths import followed, page_of
from contexer.look.states import STATES_SECONDS, States, answers_dark, look_at_states, release
from contexer.look.world import World
from contexer.observer.network import RateLimits, site, watch_rate_limits
from contexer.verification.checks import Check, mask_here

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page, Request, ViewportSize, WebSocketRoute
    from playwright.async_api import Route as Asked

    from contexer.verification.routes import Route

__all__ = ["LookMeter", "links_of", "measure_pages", "page_of"]

logger = logging.getLogger(__name__)

FOLDER = "look"
MAX_ELEMENTS = 6000  # over twice what the largest page tried had (Wikipedia, 2,500), and read in half a second
MOST_FRAMES = 6  # of the app's own in one page, those in frames too: each is measured like a page
PAGE_SECONDS = 12.0  # for one page, all of it together: a usual one takes 0.4 s and the slowest tried took 7 s
# Of those, at each width and in the dark, for the texts whose ground is read from a picture (ground.py). It comes when all else is
# measured, so it takes no time from that. A tenth of it is to put the page back.
GROUND_SECONDS, READING = 3.0, 0.9
DARK_SECONDS = 5.0  # of those, for the page in the dark: one width of a page with very many elements
# For the texts that are pale on a page that may turn, at all widths together: a run opens no more pages after a slow one.
TURN_SECONDS, _RESIZE_SECONDS, _ANSWER_SECONDS = 3.0, 0.4, 1.0
VIEWPORT = (1280, 800)  # what a check runs at (verification/runner.py), so a page is opened as a check opens it
_HEIGHTS = {375: 812, 768: 1024}  # of a usual phone and tablet; for any other width that of VIEWPORT
# How much of a text the script returns: five times what is kept of a name, so that a secret which starts in that part is
# mostly there whole to be masked. A text this long was cut, perhaps in the middle of one: `_cleaner` drops its last word.
_TEXT = 400
_LONGEST = {"tag": 40, "role": 40, "name": 80, "id": 60}  # enough for a person to find the element by
_CLASSES, _CLASS = 8, 40  # enough for the class of a component beside those of a utility library, which come in dozens
_AGAIN_SECONDS = 0.15  # between the two looks a problem has to be in: nine frames, so a page caught in a move has moved on
_LATE_MS = 170  # since a page was given its size: a script that waits until the size stays has answered by then
_WRONG_MS = 320  # as long as the two looks of a page that moved take
_SETTLE_MS = 1500  # as verification/access.py waits for a page that never goes quiet
_SHOT_QUALITY, _SHOT_MS = 70, 5000  # to recognise the page by, not to judge it; one takes about 50 ms, and a look can do without
_SOCKET_SECONDS = 1.0  # for the frames to hear that they open no sockets: one that is still loading does not answer

# What a page asks its server for by itself, in Playwright's words for it. All else it loads is how it looks.
_DATA = frozenset({"fetch", "xhr", "eventsource", "websocket", "ping"})
_HOLDING: WeakSet[Page] = WeakSet()  # the pages whose requests are held: they stay held until the page closes

# Playwright holds the sockets only of a page that is not open yet. This one never opens, as with a server that is slow.
# A window the page opens would ask for its address, and for all that is in it: it gets none, as from a popup blocker.
_NO_SOCKETS_JS = """() => {
  const Held = class WebSocket extends EventTarget {
    constructor(url) { super(); this.url = String(new URL(url, location.href)); }
    readyState = 0; bufferedAmount = 0; extensions = ""; protocol = ""; binaryType = "blob";
    onopen = null; onmessage = null; onerror = null; onclose = null;
    send() { throw new DOMException("Still in CONNECTING state.", "InvalidStateError"); }
    close() { this.readyState = 3; }
  };
  ["CONNECTING", "OPEN", "CLOSING", "CLOSED"].forEach((name, n) => { Held[name] = Held.prototype[name] = n; });
  window.WebSocket = Held;
  window.open = () => null;
}"""

# Whether a script waits for a new size, and for the page to be scrolled, in the page's own world: only there are its listeners.
# It may answer late.
_LISTENS_JS = """(() => {
  try {
    const all = getEventListeners(window), own = getEventListeners(document);
    return (all.resize || all.orientationchange ? "1" : "0") + (all.scroll || all.scrollend || own.scroll || own.scrollend ? "1" : "0");
  } catch { return "11"; }
})()"""


@dataclass
class _Seen:
    """What a look has so far, kept when time runs out."""

    state: str = ""  # the page as it was found, in one short text (page.js: state)
    like: Look | None = None  # one that was measured already in the same state
    pages: dict[int, PageFacts] = field(default_factory=dict)
    shots: dict[int, str] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)
    plan: dict[str, Any] = field(default_factory=dict)  # what to try at the widest width (facts.js: states)
    states: States = field(default_factory=States)  # what came of it
    unfinished: bool = False  # some parts show only when they are scrolled to, and were not (page.js: reveal)
    dark: PageFacts | None = None
    dark_shot: str = ""
    late: bool = False  # a script of it waits for a new size
    listens: bool = False  # and one for the page to be scrolled
    # The problems of the texts that are pale on the page itself, by the number `facts.js` gave each, by width and scheme.
    on_the_page: dict[str, dict[int, Problem]] = field(default_factory=dict)
    began: float = field(default_factory=time.monotonic)
    coming: Coming = field(default_factory=Coming)  # what it asks for and has not got

    def add(self, facts: dict[str, Any], clean: Callable[[dict[str, Any]], dict[str, Any]]) -> PageFacts:
        """``facts`` as they are kept, with the texts that are pale on the page itself remembered."""
        again = [problem.pop("again", None) for problem in facts["problems"]]
        kept = PageFacts.model_validate(clean(facts))
        self.on_the_page[f"{kept.width} {kept.scheme}"] = {n: problem for n, problem in zip(again, kept.problems) if n is not None}
        return kept


class LookMeter:
    """Measures pages and keeps the looks. ``folder`` is the run folder the pictures go into (``look/``)."""

    def __init__(self, folder: Path | None = None, widths: Sequence[int] = DEFAULT_WIDTHS, *, shots: bool = True, limit: float = PAGE_SECONDS) -> None:
        self.looks: list[Look] = []
        self.folder = folder
        self.widths = list(widths)
        self.shots = shots
        self.limit = limit  # seconds for one page, all of it together
        self.measured = False  # the page is only scrolled once more, for what is said of it already
        self._pictures = 0
        self._until = 0.0  # when the time for the page that is being measured is over
        self._states: dict[str, str] = {}  # the state each look with a name was found in, by its `after`

    async def judged(self, criterion_id: str, check: Check, page: Page, artifacts_dir: Path | None) -> None:
        """The runner's hook: the page of a check that passed, before its context closes.

        A check that is replayed again replaces the look it left before, and its pictures.
        """
        # The folder of a check's evidence is named after its contract (evidence/rundir.py: RunDir.checks_dir).
        after = f"{artifacts_dir.name}/{criterion_id}" if artifacts_dir is not None else criterion_id
        as_opened = all(step.action == "goto" for step in check.steps)
        state = self._states.get(after)
        look = await self._look(page, after=after, as_opened=as_opened, missing=False)
        for place, earlier in enumerate(self.looks):
            if earlier.after == after:
                self.looks[place] = look
                if self._states.get(after) != state:
                    self._hand_on(after)
                self._forget_pictures(earlier)
                return
        self.looks.append(look)

    async def measure(self, page: Page, *, after: str = "", as_opened: bool = True, missing: bool = False) -> Look:
        """Measure ``page`` as it is now, at every width, and keep the look. It is left at the widest one, with its requests held."""
        look = await self._look(page, after=after, as_opened=as_opened, missing=missing)
        self.looks.append(look)
        return look

    def result(self, why: str = "") -> Looks:
        return Looks(looks=list(self.looks), widths=list(self.widths), why=why)

    async def _look(self, page: Page, *, after: str, as_opened: bool, missing: bool) -> Look:
        path = page_of(page.url)
        seen, self.measured = _Seen(), False
        self._until = time.monotonic() + self.limit
        worlds: list[World] = []
        stop = _listen(page, seen.coming)

        async def widths() -> None:
            worlds.append(await World.of(page))
            await self._widths(worlds[0], seen, path)

        stopped = await _bounded(widths(), self.limit)
        missed: list[str] = []
        if not stopped and seen.like is None:
            for work, seconds, what in (
                (self._states_of, STATES_SECONDS, "what the pointer and the keyboard change was not looked at"),
                (self._in_the_dark, DARK_SECONDS, "it was not looked at as somebody sees it who prefers dark"),
            ):
                if why := await _bounded(work(worlds[0], seen), min(seconds, round(self._left(), 1))):
                    missed.append(f"{what}: {why}")
                    await _bounded(_all_of([release(worlds[0]), page.emulate_media(color_scheme="light")]), 1.0)
            if why := await _bounded(self._behind_texts(worlds[0], seen), self._left()):
                logger.debug("Not every ground was read: %s", why)
            if any(seen.on_the_page.values()):
                self.measured = True
                if why := await _bounded(self._where_it_turns(worlds[0], seen), self._left()):
                    logger.debug("Not every pale text was looked at again: %s", why)
        stop()
        if worlds:
            await _bounded(worlds[0].close(), 1.0)
        if after:
            self._states[after] = seen.state
        if seen.like is not None:
            return self._same(seen.like, after=after, as_opened=as_opened, missing=missing)
        if seen.pages:
            _add_states(seen.pages[max(seen.pages)], seen.states)
        light = [seen.pages[width] for width in dict.fromkeys(self.widths) if width in seen.pages]
        return Look(
            path=path,
            after=after,
            as_opened=as_opened,
            missing=missing,
            pages=[*light, *([seen.dark] if seen.dark is not None else [])],
            shots={page.width: seen.shots[page.width] for page in light if page.width in seen.shots},
            dark_shot=seen.dark_shot,
            links=seen.links,
            problem=self._left_out(light, stopped, missed, unfinished=seen.unfinished),
            unfinished=seen.unfinished,
        )

    def _left(self) -> float:
        return max(0.0, self._until - time.monotonic())

    def _left_out(self, pages: Sequence[PageFacts], stopped: str, missed: Sequence[str], *, unfinished: bool) -> str:
        """Why a look is not all it should be, in our own words; '' when it is. What was done counts all the same."""
        if not pages:
            return stopped or "nothing could be measured"
        said = [f"only {len(pages)} of {len(self.widths)} widths {'was' if len(pages) == 1 else 'were'} measured: {stopped}"] if stopped else []
        if any(seen.truncated for seen in pages):
            said.append("it has too many elements, so only a part of it was looked at")
        if unfinished:
            said.append("not every part that shows only when it is scrolled to was looked at")
        if empty := [str(seen.width) for seen in pages if not seen.elements]:
            said.append(f"nothing was to be seen at {' and '.join(empty)} px")
        return "; ".join([*said, *missed])

    # -- the same page twice

    def _known(self, path: str, state: str) -> Look | None:
        """A look at the same page in the same state, whole and with a name to call it by."""
        if not state:
            return None
        return next((look for look in self.looks if look.after and look.path == path and not look.problem and self._states.get(look.after) == state), None)

    def _same(self, like: Look, *, after: str, as_opened: bool, missing: bool) -> Look:
        first = like.same_as if like.after == after else like.same_as or like.after
        own = {"pages": list(like.pages), "shots": dict(like.shots), "links": list(like.links)}
        return like.model_copy(update={**own, "after": after, "as_opened": as_opened, "missing": missing, "same_as": first})

    def _hand_on(self, after: str) -> None:
        """The look ``after`` is of another state now. Those that shared its numbers keep them, under the name of the first of them."""
        first = ""
        for look in self.looks:
            if look.same_as == after:
                look.same_as = first
                first = first or look.after

    def _forget_pictures(self, look: Look) -> None:
        shown = {name for other in self.looks for name in _pictures_of(other)}
        for name in _pictures_of(look):
            if name in shown:
                continue  # another look is of the same state
            try:
                (cast(Path, self.folder) / name).unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("An older picture stayed: %s", type(exc).__name__)

    # -- one page

    async def _widths(self, world: World, seen: _Seen, path: str) -> None:
        page = world.page
        await _hold_requests(page)
        # A pointer left on the button the check clicked shows its hover colour, which no page has when it opens.
        await page.mouse.move(-10, -10)
        seen.state = await world.call("found")
        seen.like = self._known(path, seen.state)
        if seen.like is not None:
            return
        clean = _cleaner()
        listens, links = await asyncio.gather(
            world.send("Runtime.evaluate", expression=_LISTENS_JS, includeCommandLineAPI=True, returnByValue=True), world.call("links")
        )
        seen.links = followed(links, page.url)
        seen.late, seen.listens = (one == "1" for one in listens["result"].get("value") or "11")
        widths = sorted(set(self.widths))
        for width in widths:
            size: ViewportSize = {"width": width, "height": _height(width)}
            if page.viewport_size != size:
                await page.set_viewport_size(size)
            facts, shot = await self._settled(world, _options(width, states=width == widths[-1]), str(width), late=seen.late)
            if facts.pop("scrolled", False):  # to show what waits for that: from then on it may ask for what stands there
                seen.coming.scrolled(seen.began)
            seen.unfinished |= facts.pop("unfinished", False)
            seen.plan = facts.pop("states", {})
            seen.pages[width] = seen.add(facts, clean)
            if shot:
                seen.shots[width] = shot

    async def _settled(self, world: World, options: dict[str, Any], name: str, *, late: bool, whole: bool = False) -> tuple[dict[str, Any], str]:
        """The facts of the page as it is now, and its picture, once it stands still."""
        name = self._name(name)
        told = await world.call("look", {**options, "whole": whole})
        if not told["slow"]:
            # Nothing happened in it. Its picture takes the time that shows whether anything still does.
            shot = await self._picture(world.page, name)
            # A page may be on its way when nothing happens in it: it waits for a clock. So what is wrong with it is said
            # only when it is still so a third of a second later.
            if not await world.call("moved", _WRONG_MS if told["seen"]["problems"] else _LATE_MS if late else 0):
                return await self._with_frames(world, {**told["seen"], **_said(told)}, options), shot
            told = await world.call("look", {**options, "whole": True})
        facts = {**await _twice(lambda: world.call("facts", options), told["seen"]), **_said(told)}
        shot = await self._picture(world.page, name)
        return await self._with_frames(world, facts, options), shot

    async def _with_frames(self, world: World, facts: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
        """``facts`` with those of the app's own frames in the page. One that cannot be read leaves the page's as they are."""
        if not facts["own_frames"]:
            return facts
        await world.call("keepPlaces")
        frames = await world.frames()
        facts["truncated"] |= len(frames) > MOST_FRAMES
        for frame in frames[:MOST_FRAMES]:
            own = {**options, "framed": True, "states": False, "elements": max(1, options["elements"] - facts["elements"])}
            try:
                await world.call("still", frame=frame)
                inside = await world.call("facts", own, frame=frame)
                if inside is not None:  # one that nobody sees
                    _add(facts, await _twice(lambda own=own, frame=frame: world.call("facts", own, frame=frame), inside))
            except Exception as exc:  # noqa: BLE001 - it went away, or went elsewhere
                logger.debug("A frame was not measured: %s", type(exc).__name__)
                facts["truncated"] = True
        await world.call("putBack")
        return facts

    async def _states_of(self, world: World, seen: _Seen) -> None:
        """The widest page under the pointer and with the keyboard on it. What was found counts, also when time runs out."""
        if seen.plan:
            await look_at_states(world, seen.plan, _options(max(seen.pages)), seen.states)

    async def _in_the_dark(self, world: World, seen: _Seen) -> None:
        """The widest page as somebody sees it whose screen is dark, if it has a look for them."""
        page, width, began = world.page, max(seen.pages), time.monotonic()
        try:
            if await answers_dark(world):
                facts, seen.dark_shot = await self._settled(world, _options(width, scheme="dark"), f"{width}-dark", late=False, whole=True)
                seen.dark = seen.add({**facts, "scheme": "dark"}, _cleaner())
                # What was measured counts, however long the grounds take.
                await self._read_grounds(world, seen.dark, seen.coming, DARK_SECONDS * READING - (time.monotonic() - began))
            seen.states.tried.append("dark")
        finally:
            await page.emulate_media(color_scheme="light")
            await world.call("calm", False)

    # -- what lies behind a text

    async def _behind_texts(self, world: World, seen: _Seen) -> None:
        """Read the grounds that only a picture tells of, at each width. The page is left at the widest one."""
        page, widest = world.page, max(seen.pages)
        left = [width for width in sorted(seen.pages, reverse=True) if seen.pages[width].cut_short]
        try:
            while left:
                if (width := left[0]) != widest:
                    await page.set_viewport_size({"width": width, "height": _height(width)})
                await world.call("settle", seen.late and width != widest)  # that one has been so all along
                await self._read_grounds(world, seen.pages[width], seen.coming)
                left.pop(0)
        except Exception:  # the page went away
            for width in left:
                seen.pages[width].cut_short, seen.pages[width].no_picture = False, True
            raise
        finally:
            if page.viewport_size != (size := {"width": widest, "height": _height(widest)}):
                await page.set_viewport_size(cast(Any, size))

    async def _where_it_turns(self, world: World, seen: _Seen) -> None:
        """Take back what is pale only on the background the page has at its top: it is not judged.

        The widest page is asked first, with half of the time, then the same in the dark, then the others. A page that does not turn
        for a text of the first of them is one that does not turn, and the others are not asked.
        """
        page, widest = world.page, max(seen.pages)
        ends, late, turns = time.monotonic() + min(TURN_SECONDS, self._left() * READING), False, False
        dark = [(widest, seen.dark)] if seen.dark is not None else []
        every = [(widest, seen.pages[widest]), *dark, *((width, seen.pages[width]) for width in sorted(seen.pages, reverse=True)[1:])]
        todo = [(width, facts, pale) for width, facts in every if (pale := seen.on_the_page.get(f"{width} {facts.scheme}"))]
        try:
            for place, (width, facts, pale) in enumerate(todo):
                name, found, left = f"{width} {facts.scheme}", Turned(late=late), ends - time.monotonic()
                if (width, facts.scheme) != (widest, "light"):
                    left -= _RESIZE_SECONDS
                    if left > 0:
                        await self._show(world, width, facts.scheme, whole=seen.late)
                        left = ends - time.monotonic()
                if (seconds := left / (1 if place == len(todo) - 1 else 2 if not place else len(todo) - place)) > 0:
                    await _bounded(where_it_turns(world, name, pale, found, seconds, listens=seen.listens, turns=turns), seconds + _ANSWER_SECONDS)
                elsewhere = {n: may for n, may in await world.call("turnedElsewhere", f"{name} again")} if turns else {}
                _not_judged(facts, [pale[n] for n in sorted(found.not_judged(pale, elsewhere))])
                late, turns = late or found.late, turns or bool(found.others)
                if not turns:
                    break
        finally:
            await _bounded(world.call("putTextsBack"), _ANSWER_SECONDS)
            await page.emulate_media(color_scheme="light")
            if page.viewport_size != (size := {"width": widest, "height": _height(widest)}):
                await page.set_viewport_size(cast(Any, size))

    async def _show(self, world: World, width: int, scheme: Literal["light", "dark"], *, whole: bool) -> None:
        """The page at this width and in this scheme, from its top."""
        # First to its top: a page that turns only where there is room would keep the background of the part it is at.
        await world.call("settle", False)
        await world.page.emulate_media(color_scheme=scheme)
        if world.page.viewport_size != (size := {"width": width, "height": _height(width)}):
            await world.page.set_viewport_size(cast(Any, size))
        await world.call("settle", whole)

    async def _read_grounds(self, world: World, facts: PageFacts, coming: Coming | None = None, most: float = math.inf) -> None:
        """Judge the texts of ``facts`` whose ground only a picture shows. What is not read in time stays not judged.

        Those that are judged come off the list of all that ``facts.js`` could not judge itself. So whatever goes wrong here, the
        others are on it.
        """
        if not facts.cut_short:
            return
        found, seconds = Grounds(), max(0.0, min(GROUND_SECONDS, self._left(), most))

        async def read() -> None:
            try:
                await read_grounds(world, f"{facts.width} {facts.scheme}", found, seconds * READING, coming)
            except Exception as exc:  # noqa: BLE001 - no matter of time, and a person is not told that it was
                logger.debug("The grounds of a page were not read: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
                facts.no_picture = True

        slow = await _bounded(read(), seconds * READING)
        await _bounded(world.call("putTextsBack"), seconds * (1 - READING))
        names = facts.unread
        room = max(0, MOST_PER_RULE - sum(problem.rule == "low-contrast" for problem in facts.problems))
        facts.problems += [low_contrast(names[n], told) for n, told in found.low.items()][:room]
        facts.unread = [name for n, name in enumerate(names) if n not in found.low and n not in found.fine]
        facts.unknown_contrast -= len(names) - len(facts.unread)
        facts.cut_short = bool(slow) or facts.unknown_contrast > len(facts.unread)  # no more of them are named than are looked at

    # -- pictures

    def _name(self, what: str) -> str:
        if self.folder is None or not self.shots:
            return ""
        self._pictures += 1
        return f"{FOLDER}/{self._pictures:03d}-{what}.jpg"

    async def _picture(self, page: Page, name: str) -> str:
        """A picture of the screen as it was measured, kept as ``name`` in the run folder: the name, '' when there is none."""
        if not name:
            return ""
        file = cast(Path, self.folder) / name
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            # With the caret as it is: to hide it, Playwright writes a style into the page.
            await page.screenshot(path=str(file), type="jpeg", quality=_SHOT_QUALITY, timeout=_SHOT_MS, caret="initial")
        except Exception as exc:  # noqa: BLE001 - the numbers count without it
            logger.debug("The picture %s was skipped: %s", name, type(exc).__name__)
            return ""
        return name


def _not_judged(facts: PageFacts, pale: list[Problem]) -> None:
    """Nobody says that these texts are pale, and nobody says that they are not."""
    these = {id(problem) for problem in pale}
    facts.problems = [problem for problem in facts.problems if id(problem) not in these]
    facts.unknown_contrast += len(pale)
    facts.unread += [problem.element for problem in pale][: max(0, MOST_TEXTS - len(facts.unread))]


def _said(told: dict[str, Any]) -> dict[str, bool]:
    return {what: told[what] for what in ("unfinished", "scrolled")}


def _pictures_of(look: Look) -> list[str]:
    return [*look.shots.values(), *([look.dark_shot] if look.dark_shot else [])]


def _height(width: int) -> int:
    return _HEIGHTS.get(width, VIEWPORT[1])


def _options(width: int, *, scheme: str = "light", states: bool = False) -> dict[str, Any]:
    return {"width": width, "height": _height(width), "scheme": scheme, "elements": MAX_ELEMENTS, "text": _TEXT, "texts": MOST_TEXTS, "states": states}


async def _twice(look: Callable[[], Awaitable[dict[str, Any]]], first: dict[str, Any]) -> dict[str, Any]:
    """The facts with only the problems that a second look, a moment later, sees too."""
    if not first["problems"]:
        return first
    await asyncio.sleep(_AGAIN_SECONDS)
    before = Counter(_which(problem) for problem in first["problems"])
    seen = await look() or first
    seen["problems"] = [problem for problem in seen["problems"] if _take(before, _which(problem))]
    return {**first, **seen}


def _add(facts: dict[str, Any], inside: dict[str, Any]) -> None:
    """What a frame shows is part of what the page shows."""
    known = {(one["prop"], one["value"]): one for one in facts["used"]}
    for one in inside["used"]:
        same = known.get((one["prop"], one["value"]))
        if same is None:
            facts["used"].append(one)
        else:
            same.update(count=same["count"] + one["count"], by_browser=same["by_browser"] and one["by_browser"])
    facts["problems"] += inside["problems"]
    facts["decor"] += inside["decor"]
    facts["open_items"] += inside["open_items"]
    facts["texts"] = list(dict.fromkeys([*facts["texts"], *inside["texts"]]))[:MOST_TEXTS]
    facts["unread"] = [*facts["unread"], *inside["unread"]][:MOST_TEXTS]  # those of the page keep their numbers
    facts["truncated"] |= inside["truncated"]
    for number in ("elements", "unknown_contrast", "frames_left_out"):
        facts[number] += inside[number]


def _add_states(facts: PageFacts, found: States) -> None:
    clean = _cleaner()({"problems": list(found.problems), "used": [], "decor": list(found.decor), "texts": []})
    facts.problems += [Problem.model_validate(one) for one in clean["problems"]]
    facts.decor += [Decor.model_validate(one) for one in clean["decor"]]
    facts.tried = cast(Any, list(found.tried))


async def links_of(page: Page) -> list[str]:
    """Where ``page`` leads: paths of its app that a person could follow, each to be opened as it is (``paths.py``: ``followed``)."""
    found: list[str] = []

    async def read() -> None:
        world = await World.of(page)
        try:
            found.extend(followed(await world.call("links"), page.url))
        finally:
            await world.close()

    await _bounded(read(), 5.0)
    return found


async def measure_pages(
    base_url: str,
    paths: Iterable[str],
    meter: LookMeter,
    *,
    storage_state: dict[str, Any] | None = None,
    routes: Sequence[Route] = (),
    headless: bool = True,
    navigation_timeout: float = 15.0,
    timeout_scale: float = 1.0,
    pause: float = 0.0,
    width: int = VIEWPORT[0],
    sends_nothing: Callable[[], bool] = lambda: False,
) -> None:
    """Open each path of the app once, the way a check opens it, and measure it. Each path leaves one look in ``meter``.

    Each has a context of its own, as each check has, and it is the context that is closed: see :func:`_hold_requests`.
    The next path is asked for when the one before it is measured, so ``paths`` can end early, or follow what a page links to
    (``pages.py``). ``pause``: seconds between two pages, as between two checks (``[checks] pause``). ``width``: of the window,
    from the start. With a ``meter`` for that width alone nothing resizes the page, so nothing tells it that it is measured.

    A page that does not open is a look with a ``problem``, and so is one the app answers with an error for: an error page
    is not how the app looks. An address the app says it has no page at is marked ``missing``. A page that took cookies of
    ``storage_state`` away says which: the session may have ended with them. Only a browser that does not start raises.

    ``sends_nothing`` is asked about each path when it is its turn: whether nobody but a link asks for this page. Nothing it
    sends goes out then (:func:`_let_only_reading_out`), and one that wanted to send something has that as its ``problem``.
    """
    from contexer.verification.routes import install_routes  # it reads config/, which reads checks.py

    asked: set[str] = set()
    async with chromium(headless) as browser:
        for path in paths:
            if path in asked:
                continue
            asked.add(path)
            if pause > 0 and meter.looks:
                await asyncio.sleep(pause)
            quiet = sends_nothing()
            context = await browser.new_context(
                viewport={"width": width, "height": _height(width)},
                ignore_https_errors=True,
                storage_state=cast(Any, storage_state),
                service_workers="block" if quiet else "allow",
            )
            try:
                held = await _let_only_reading_out(context) if quiet else None
                if routes:  # they are asked first, and what one of them answers goes nowhere
                    await install_routes(context, routes, base_url, [])
                had = await _cookies(context) if storage_state else set()  # without those of the state that had run out
                await _open_and_measure(context, base_url, path, meter, navigation_timeout * timeout_scale, held)
                if had:
                    meter.looks[-1].lost_cookies = sorted(had - await _cookies(context, otherwise=had))
            finally:
                await close_browser(context)


async def _cookies(context: BrowserContext, otherwise: set[str] | None = None) -> set[str]:
    """The cookies there are that hold something, by name and place; ``otherwise`` when the browser does not say."""
    try:
        return {f"{one.get('name')} {one.get('domain')}{one.get('path')}" for one in await context.cookies() if str(one.get("value") or "").strip('" ')}
    except Exception as exc:  # noqa: BLE001 - a browser that went away: the next page says so
        logger.debug("The cookies could not be read: %s", type(exc).__name__)
        return otherwise or set()


_TOO_MANY = "the app limits how many requests it answers (429)"
_NO_PAGE = (404, 410)  # what a server answers where it has no page; any other error is of a page that is there


async def _open_and_measure(context: BrowserContext, base_url: str, path: str, meter: LookMeter, seconds: float, held: list[str] | None = None) -> None:
    address = urljoin(base_url, path)
    page: Page | None = None
    problem = ""
    status = 0
    limits = RateLimits()
    try:
        if site(address) != site(base_url):
            problem = "the page is not the app's"
        else:
            page = await context.new_page()
            watch_rate_limits(page, base_url, limits)
            answer = await page.goto(address, wait_until="load", timeout=seconds * 1000)
            status = answer.status if answer is not None else 0
            try:
                await page.wait_for_load_state("networkidle", timeout=_SETTLE_MS * 2)
            except Exception:  # noqa: BLE001 - a page that polls never goes idle
                await page.wait_for_timeout(_SETTLE_MS)
            if site(page.url) != site(base_url):
                problem = LEFT_THE_APP
            elif status >= 400 and status not in _NO_PAGE:
                problem = f"the app answered with an error ({status})"
            elif limits.requests:  # the page is there without its data, or without a style
                problem = _TOO_MANY
    except Exception as exc:  # noqa: BLE001 - one page that does not open is no reason to leave the others out
        logger.debug("A page could not be opened: %s", type(exc).__name__)
        problem = f"the page did not open ({type(exc).__name__})"
    if page is not None and not problem and not held:
        if held is not None:  # while it is measured the page itself holds what it sends (`_hold_requests`), and the context hears nothing
            # Nor does one count that comes when all is measured and the page is scrolled once more: nothing it changes is said.
            page.on("request", lambda asked: None if asked.method in _READS or meter.measured else held.append(asked.method))
        await meter.measure(page, missing=status in _NO_PAGE)
        if not held:
            return
        meter._forget_pictures(meter.looks.pop())
    if held and problem not in (LEFT_THE_APP, _TOO_MANY):  # what it showed is without the answer, so not what a visitor sees
        problem = SENDS
    meter.looks.append(Look(path=page_of(address), problem=problem))


# -- the page's requests ------------------------------------------------------------------------------------------

_READS = ("GET", "HEAD", "OPTIONS")  # as far as a method says so: a GET that changes something is not told from another
# What a dev server's own page keeps open to hear of changed files: Vite, Next, webpack, Angular. It is held as any other
# socket is. But every page of such an app has one, and shows the same without it, so it is no reason to throw a look away.
_OF_A_DEV_SERVER = re.compile(r"wss?://[^/]+/(?:(?:[\w-]+/)?(?:\?token=[\w-]+)?|_next/.*|__webpack_hmr|ws|ng-cli-ws|sockjs-node.*)")


# What sends past the route: it is taken from every page, frame and window before a script of theirs runs. Not every browser
# has these, so a page that asks first does without, as it does without a service worker.
_NO_OTHER_WAYS_JS = """for (const way of ["SharedWorker", "fetchLater", "WebTransport", "RTCPeerConnection", "webkitRTCPeerConnection"]) delete window[way]"""


async def _let_only_reading_out(context: BrowserContext) -> list[str]:
    """From now until it closes, ``context`` sends its server nothing but requests that read. Returns a list that what was held back is added to.

    Refused, by whatever a page has to send it: ``fetch``, ``sendBeacon``, a form, a window it opens, a frame, a worker, what it
    leaves for its end. A socket is opened to nobody, and the context has to be one that blocks service workers. Not held: a
    socket or a WebTransport that a worker opens, which the browser asks nobody about.
    """
    held: list[str] = []

    async def hold(asked: Asked) -> None:
        if asked.request.method in _READS:
            await asked.fallback()
            return
        held.append(asked.request.method)
        await asked.abort("aborted")  # as when a person stops it: a form that is refused leaves its page where it was

    def opened(socket: WebSocketRoute) -> None:
        if not _OF_A_DEV_SERVER.fullmatch(socket.url):
            held.append("a socket")

    await context.add_init_script(_NO_OTHER_WAYS_JS)
    await context.route("**/*", hold)
    await context.route_web_socket(re.compile(""), opened)
    return held


# What can change how a page looks when it comes. A font does not change what lies behind a text, a film is told by its element
# (ground.js: `picturesHere`), and nobody waits for an answer to a ping.
_SHOWS = frozenset({"document", "stylesheet", "image", "script", "fetch", "xhr", "eventsource"})
# How a framework says that it asks for a page before anybody goes there: many do for each link that comes onto the screen.
_AHEAD = ("next-router-prefetch", "x-middleware-prefetch", "purpose", "sec-purpose")


def _listen(page: Page, coming: Coming) -> Callable[[], None]:
    """Tell ``coming`` of what ``page`` asks for, until the function that comes back is called."""

    def began(asked: Request) -> None:
        if asked.resource_type in _SHOWS and not any(asked.headers.get(name, "0") != "0" for name in _AHEAD):
            coming.began(asked, held=_is_held(asked))

    heard: list[tuple[Any, Callable[[Request], None]]] = [("request", began), ("requestfinished", coming.ended), ("requestfailed", coming.ended)]
    for what, tell in heard:
        page.on(what, tell)

    def stop() -> None:
        for what, tell in heard:
            page.remove_listener(what, tell)

    return stop


def _is_held(asked: Request) -> bool:
    return asked.resource_type in _DATA or asked.method != "GET"


async def _hold_requests(page: Page) -> None:
    """From now until it closes, ``page`` gets no answer to what it asks its server for by itself.

    A page that loads its data again when its layout changes would use up the app's limit on requests with every look, so
    that a check after it is answered 429, and it could change something on the server. Its requests are not refused
    either: an error is not how the page looks. Documents, styles, scripts, pictures and fonts go to the routes there are
    (``[checks.routes]``) and out. All of it holds for the frames of the page too. Not held: a socket opened in a frame of
    another site, in a frame that comes later or in a worker, a window that a link or a form opens, and what a worker of a
    page with a service worker fetches.

    Whoever opened the page has to close its context. When only the page is closed, the browser lets out what was held.
    """
    if page in _HOLDING:
        return
    closed = asyncio.Event()
    page.once("close", lambda _: closed.set())

    async def hold(asked: Asked) -> None:
        if _is_held(asked.request):
            # Playwright keeps a task for each request until it hears of it. After the page has closed `fallback` sends
            # nothing: it only ends that task.
            await closed.wait()
        await asked.fallback()

    await page.route("**/*", hold)
    # A service worker asks in the page's place, and past the route. This holds as long as the session, so it stays open.
    session = await page.context.new_cdp_session(page)
    await session.send("Network.enable")
    await session.send("Network.setBypassServiceWorker", {"bypass": True})
    await page.evaluate(_NO_SOCKETS_JS)
    own = [frame for frame in page.frames[1:] if frame.url.startswith(("about:", "blob:")) or site(frame.url) == site(page.url)]
    if own:
        await _bounded(_all_of(frame.evaluate(_NO_SOCKETS_JS) for frame in own), _SOCKET_SECONDS)
    _HOLDING.add(page)


# -- a time limit -------------------------------------------------------------------------------------------------


async def _all_of(work: Iterable[Awaitable[Any]]) -> None:
    await asyncio.gather(*work, return_exceptions=True)


async def _bounded(work: Coroutine[Any, Any, Any], seconds: float) -> str:
    """Run ``work`` for ``seconds`` at most: '' when it finished, else why it did not, in our own words.

    It runs beside the wait for it, because a Playwright call that is cancelled waits for the driver once more.
    """
    working = asyncio.ensure_future(work)
    working.add_done_callback(lambda task: task.cancelled() or task.exception())
    try:
        done, _ = await asyncio.wait({working}, timeout=seconds)
    finally:
        working.cancel()
    if not done:
        return f"it took longer than {seconds:g} s"
    failed = None if working.cancelled() else working.exception()
    if failed is None:
        return ""
    logger.debug("A page was not measured: %s", failed if type(failed) is RuntimeError else type(failed).__name__)
    return f"the page could not be read ({type(failed).__name__})"


# -- what comes back -----------------------------------------------------------------------------------------------


def _which(problem: dict[str, Any]) -> str:
    """The same in two looks when it is the same problem. Not by name or class: those of a clock change between the two."""
    return json.dumps([problem["rule"], problem["element"]["tag"], problem["element"]["role"], problem["found"]])


def _take(left: Counter[str], key: str) -> bool:
    left[key] -= 1
    return left[key] >= 0


def _cleaner() -> Callable[[dict[str, Any]], dict[str, Any]]:
    """What masks and cuts every text of the page in the facts. The secrets are those known where a look begins."""
    masked = cache(mask_here())

    def text(value: str, most: int) -> str:
        if len(value) >= _TEXT:
            # The script cut it. What its last word was is not known, and it may have been a secret.
            value = value.rpartition(" ")[0]
        return masked(value).strip()[:most].strip()

    def element(given: dict[str, Any]) -> dict[str, Any]:
        named = {key: text(given[key], most) for key, most in _LONGEST.items()}
        return {**named, "classes": [cut for one in given["classes"][:_CLASSES] if (cut := text(one, _CLASS))], "framed": given["framed"]}

    def clean(facts: dict[str, Any]) -> dict[str, Any]:
        for part in ("problems", "used", "decor", "open_items"):
            for item in facts.get(part, ()):
                item["element"] = element(item["element"])
                if item.get("card"):
                    item["card"] = element(item["card"])
                if item.get("prop") == "font":
                    item["value"] = text(item["value"], _LONGEST["name"])
        facts["unread"] = [element(one) for one in facts.get("unread", ())]  # the pointer and the keyboard have none
        facts["texts"] = list(dict.fromkeys(cut for one in facts["texts"] if (cut := text(one, _LONGEST["name"]))))
        return facts

    return clean
