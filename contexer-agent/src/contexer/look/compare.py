"""What a change did to how the app looks: ``findings(before, after)``. And with nothing to compare, for somebody who wants the
generated look out of an app: all it has (``absolute``), and what of that is still there afterwards (``still_there``).

The facts say what a page has. What is worth a word is what it has now and did not have before, so every thing seen
after the change gets an origin: "new", "before", or "unclear" when it was seen in a state nobody had measured, or
among more elements than the page had, and the change does not name the element. A wrong "new" costs a repair turn and
somebody's trust, so a doubt is never "new".

An element is found again by its id, by its name with the numbers left out ("3 left" is "4 left"), or by its tag and
classes. The last one is also how the app's own components are known: one more row with the app's own too pale text is
the app, not the change.

A page is also looked at in dark mode, under the pointer and with the keyboard. Each is compared with itself only, a doubt
about it is "unclear" when nobody had looked at it before, and what is so by day and at rest as well is said once.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

from contexer.contract.restyle import Item
from contexer.look.change import Change
from contexer.look.classes import plain_class, says_which
from contexer.look.colour import RGB, alike, parse_hex, to_hex
from contexer.look.goal import asks_for
from contexer.look.models import (
    BROKEN,
    DRIFT,
    MOST_PER_RULE,
    MOST_TEXTS,
    SLOP,
    Element,
    Finding,
    Look,
    Looks,
    OpenItem,
    Origin,
    PageFacts,
    Problem,
    Used,
    family_of,
)
from contexer.look.paths import of_one_thing
from contexer.look.rules import MIN_STOP_ALPHA, Signal, every_signal, is_purple, signals, styles
from contexer.look.strays import left_over, strays
from contexer.look.values import ANOTHER_FONT, CONTENT_TAGS, Alikes, font_name, readable, shadow_layers, written_font
from contexer.look.words import decoration_said, named, problem_said, seen, severity, value_said, when_said
from contexer.verification.ownnames import without_tags

MAX_VALUES = 5  # of one kind that are listed; the rest are counted
# What was broken before is said again when it got this much worse, and for a length by more than anybody overlooks.
MUCH_WORSE = 1.5
MIN_WORSE_PX = 4.0
# The app's own decoration may be this much larger than it was. A logo's gradient is no style for a whole screen of it.
MUCH_LARGER = 10.0
LARGE_AREA = 40_000.0  # px², and what is smaller than 200 x 200 is never much

_ORDER = {rule: place for place, rule in enumerate((*BROKEN, *SLOP, *DRIFT))}
# Broken in the component itself, at every width. The others depend on the room it has.
_OF_THE_COMPONENT = frozenset({"low-contrast", "small-target", "hidden-focus"})
# An app that has the one has the other as its style. Not the other way: a purple gradient is news to a blue one.
_SAME_STYLE = {"gradient": ("gradient", "purple-gradient"), "purple-accent": ("purple-accent", "purple-gradient")}
# Looks that are a matter of how many there are, and not of how large.
_COUNTED = frozenset({"emoji-icons", "icon-tiles", "nested-cards", "purple-accent", "feature-cards", "eyebrow-pill", "hover-lift"})
_UNDER_THE_POINTER = frozenset({"hover-lift"})
_DRIFT_RULE = {"colour": "new-colour", "font": "new-font", "size": "new-size", "radius": "new-radius", "shadow": "new-shadow"}
# What a dark mode has of its own. Its fonts, sizes and corners are those of the light page.
_OF_THE_DARK = ("colour", "shadow")
# A thing that was to go and is one of these now was painted over, not removed.
_IN_DISGUISE = {
    "purple-gradient": ("gradient", "gradient-text", "purple-accent"),
    "gradient": ("purple-gradient", "gradient-text"),
    "gradient-text": ("purple-gradient", "gradient"),
    "purple-accent": ("purple-gradient",),
}


def findings(
    before: Looks | None, after: Looks, *, diff: str = "", goal: str = "", new_app: bool = False, allow: Sequence[str] = ()
) -> list[Finding]:
    """What is worth saying of ``after``, the most important first. What the app had before is not in it.

    ``new_app``: the project had no page before, so all of it is new and no value is "new to the app". With nothing
    measured before in an app that has pages, all is "unclear". ``allow`` holds rules the project does not want to hear.
    """
    judge = _Judge(None if new_app else before, Change(diff), new_app)
    places = _places(after)
    broken = _said_once((*_broken(judge, places), *_lost_marks(judge, places)), allow)
    decorations = list(_decorations(judge, places))
    slop = _merged((s for s in decorations if not s.by_day_too), _slop_said)
    for finding in slop:
        finding.asked_for = asks_for(goal, finding.rule)
    return _in_order([*_merged(broken, _broken_said), *slop, *_drift(judge, places, decorations, goal)], allow)


def absolute(looks: Looks, allow: Sequence[str] = ()) -> list[Finding]:
    """All that is broken, looks generated or strays from the app's own style in one look, each rule once for each page.

    The list a person takes things off before they are removed. Nobody says that a change made any of it.
    """
    places = _places(looks)
    generated = (s for s in _generated(places) if not s.by_day_too)
    broken = _said_once(_all_broken(places), allow)
    return _in_order([*_merged(broken, _broken_said), *_merged(generated, _slop_said), *strays(looks)], allow)


def _said_once(broken: Iterable[_Seen], allow: Sequence[str]) -> list[_Seen]:
    """Without what sticks out of its card and makes the page scroll sideways, where that is said, and without the controls
    that lie under the next card because they stick out of their own, where this is."""
    things = [s for s in broken if s.rule not in allow]
    scrolls = {s.place.at for s in things if s.rule == "sideways-scroll"}
    things = [s for s in things if not (s.scrolls and s.place.at in scrolls)]
    out = Counter((s.place.at, s.key) for s in things if s.rule == "sticks-out")
    left = []
    for s in things:
        if s.rule == "covered-control" and out[s.place.at, s.key] > 0:
            out[s.place.at, s.key] -= 1
        else:
            left.append(s)
    return left


def _in_order(found: Iterable[Finding], allow: Sequence[str]) -> list[Finding]:
    heard = [finding for finding in found if finding.rule not in allow]
    return sorted(heard, key=lambda f: (_ORDER[f.rule], bool(f.when), -f.count, f.origin != "new", f.path, f.when, f.said))


class _Place(NamedTuple):
    """One page at one width, by day or by night, in one state."""

    number: int  # of its look
    look: Look
    page: PageFacts

    @property
    def at(self) -> tuple[int, int, str]:
        return self.number, self.page.width, self.page.scheme

    @property
    def dark(self) -> bool:
        return self.page.scheme == "dark"


def _places(looks: Looks) -> list[_Place]:
    """Every page that was there, those by day first."""
    places = [_Place(n, look, page) for n, look in enumerate(looks.looks) if not look.missing for page in look.pages]
    return sorted(places, key=lambda place: place.dark)


# the same element

_Mark = tuple[str, ...]
_NUMBERS = re.compile(r"\d+(?:[.,:]\d+)*")


class _Key(NamedTuple):
    """What an element is known by after a change."""

    tag: str
    role: str
    name: str
    id: str
    classes: _Mark  # without the hashes of the build
    written: _Mark  # as the page has them

    @classmethod
    def of(cls, element: Element) -> _Key:
        frame = "frame " if element.framed else ""  # what stands in a frame has a style sheet of its own
        return _key(frame + element.tag, frame + (element.role or element.tag), element.name, element.id and frame + element.id, tuple(element.classes))

    def whole(self) -> list[_Mark]:
        return [("whole", self.tag, self.role, self.name, self.id, *self.classes)]

    def classed(self) -> list[_Mark]:
        """Its tag with its classes. As they are written too: a hash that is still the same says it best."""
        marks: list[_Mark] = [("class", self.tag, *self.classes)] if self.classes else []
        return marks if self.written == self.classes else [*marks, ("written", self.tag, *self.written)]

    def surely(self) -> list[_Mark]:
        """The marks that hold wherever it stands: its id, and its tag with its classes."""
        return [("id", self.id), *self.classed()] if self.id else self.classed()

    def by_name(self) -> list[_Mark]:
        """Its role and name. An element with nothing to know it by is like the others with nothing."""
        if self.name:
            return [("name", self.role, self.name)]
        return [] if self.id or any(map(says_which, self.classes)) else [("bare", self.role)]

    def by_hash(self) -> list[_Mark]:
        """Only a hash told which component it is of, and that is another one after each build."""
        return [("hash", self.tag, self.role)] if self.written and not self.classes else []


def says_which_one(key: _Key) -> bool:
    """Whether there is anything to know the element by. ``card`` and ``py-24`` are on any number of them."""
    return bool(key.name or key.id or any(map(says_which, key.classes)))


def the_same_one(one: _Key, other: _Key) -> bool:
    """Whether two that differ have something in common that says which one it is: ``hero`` is on ``hero hero-xl``."""
    named = one.name and (one.role, one.name) == (other.role, other.name)
    return bool(named or (one.id and one.id == other.id) or any(says_which(name) for name in {*one.classes} & {*other.classes}))


@lru_cache(maxsize=50_000)
def _key(tag: str, role: str, name: str, id: str, classes: _Mark) -> _Key:
    return _Key(tag, role, _plain(name), id, tuple(sorted({c for c in map(plain_class, classes) if c})), tuple(sorted(set(classes))))


def _plain(words: str) -> str:
    return " ".join(_NUMBERS.sub("#", without_tags(words.casefold())).split())


def _paired(now: Sequence[_Key], then: Sequence[_Key]) -> dict[int, int]:
    """The partner in ``then`` of each of ``now`` that has one of its own: a third "Delete" beside two old ones has none."""
    partner: dict[int, int] = {}
    left = set(range(len(then)))
    for marks_of in (_Key.whole, _Key.surely, _Key.by_name, _Key.by_hash):
        waiting: dict[_Mark, list[int]] = {}
        for m in sorted(left, reverse=True):
            for mark in marks_of(then[m]):
                waiting.setdefault(mark, []).append(m)
        for n in range(len(now)) if waiting else ():
            for mark in marks_of(now[n]) if n not in partner else ():
                line = waiting.get(mark, [])
                while line and line[-1] not in left:
                    line.pop()
                if line:
                    partner[n] = line.pop()
                    left.remove(partner[n])
                    break
    return partner


# what is broken at one place


class _Broken(NamedTuple):
    """The problems of one rule at one place, as the page stands or in one state of its elements. The worst first."""

    rule: str
    state: str  # `Problem.when`
    problems: Sequence[Problem]
    keys: Sequence[_Key]
    bad: Sequence[float]

    def less(self, other: _Broken | None) -> _Broken:
        """Those that ``other`` does not say already, or that are much worse than it says."""
        if other is None:
            return self
        worst: dict[_Key, float] = {}
        for key, bad in zip(other.keys, other.bad):
            worst.setdefault(key, bad)
        # The page scrolls, whichever element is named. And of a list that was cut nobody knows who else was on it.
        anybody = other.bad[0] if self.rule == "sideways-scroll" or len(other.bad) >= MOST_PER_RULE else None
        left = [
            n for n, key in enumerate(self.keys) if (said := worst.get(key, anybody)) is None or _much_worse(self.rule, said, self.bad[n])
        ]
        return self._replace(problems=[self.problems[n] for n in left], keys=[self.keys[n] for n in left], bad=[self.bad[n] for n in left])


def _by_rule(page: PageFacts) -> list[_Broken]:
    found: dict[tuple[str, str], list[Problem]] = {}
    for problem in page.problems:
        found.setdefault((problem.rule, problem.when), []).append(problem)
    broken = []
    for (rule, state), problems in found.items():
        problems.sort(key=lambda p: -severity(rule, p.found))
        broken.append(_Broken(rule, state, problems, [_Key.of(p.element) for p in problems], [severity(rule, p.found) for p in problems]))
    return broken


def _problems(places: Sequence[_Place]) -> Iterator[tuple[_Place, _Broken]]:
    """What is broken at each place. A text that is pale by day and by night, or with and without the pointer on it, is pale."""
    by_day: dict[tuple[int, int, str, str], _Broken] = {}
    for place in places:
        broken = _by_rule(place.page)
        at_rest = {its.rule: its for its in broken if not its.state}
        for its in broken:
            at = place.number, place.page.width, its.rule, its.state
            if place.dark:
                its = its.less(by_day.get(at))
            else:
                by_day[at] = its
            if its.state:
                its = its.less(at_rest.get(its.rule))
            if its.keys:
                yield place, its


# could anybody judge it?


class _Judged:
    """Which texts of one page somebody could judge the contrast of."""

    def __init__(self, page: PageFacts) -> None:
        unread, pale = ([_Key.of(one) for one in some] for some in (page.unread, (p.element for p in page.problems if p.rule == "low-contrast")))
        self.all_named = len(unread) >= page.unknown_contrast
        self._unread = {mark for key in unread for mark in key.by_name()}
        self._like_them = {mark for key in unread for mark in _any_mark(key)}
        self._only_words = [key for key in unread if _only_words(key)]
        self._pale = {mark for key in pale for mark in key.by_name()}
        self._words = {_plain(text) for text in page.texts}
        self._all_words = 0 < len(page.texts) < MOST_TEXTS and not page.truncated

    def was(self, key: _Key, on: _Judged | None = None) -> bool | None:
        """Whether this text of another page (``on``) was judged here. None when nothing says that it was on this one."""
        if any(mark in self._unread for mark in key.by_name()):
            return False
        if any(mark in self._pale for mark in key.by_name()):
            return True
        if not self.all_named and not (key.name and self._all_words and key.name not in self._words):
            return False  # it can be one of those without a name, unless it was not on the page at all
        if key.name in self._words:
            return True
        # The words of a slide change and the slide is the same one.
        return False if any(mark in self._like_them for mark in _any_mark(key)) or (on and self._reworded(key, on)) else None

    def _reworded(self, key: _Key, on: _Judged) -> bool:
        """Whether it may be one that nobody could judge here, with other words: that one is not ``on`` its page, and nothing else tells them apart."""
        return _only_words(key) and any((one.tag, one.role) == (key.tag, key.role) and not on._has(one) for one in self._only_words)

    def _has(self, key: _Key) -> bool:
        """Whether it is on this page. A record from before the texts were kept does not say that it is not."""
        return not self._words or key.name in self._words or any(mark in self._unread or mark in self._pale for mark in key.by_name())


def _only_words(key: _Key) -> bool:
    return bool(key.name) and not key.id and not key.written


class Contrast:
    """Which texts could be judged in a go of looks: the one place that says so, for everybody who compares two of them.

    A page is asked for as it was reached: what a dialog covers was judged while it was closed. And one look that shows a text
    is enough, however many others do not.
    """

    def __init__(self, looks: Iterable[Look]) -> None:
        self._looks = list(looks)
        self._judged: dict[int, tuple[PageFacts, _Judged]] = {}  # by the id of the page, which is kept so that no other gets it

    def _of(self, page: PageFacts) -> _Judged:
        if id(page) not in self._judged:
            self._judged[id(page)] = page, _Judged(page)
        return self._judged[id(page)][1]

    def was_judged(self, s: _Seen) -> bool | None:
        """Whether somebody could judge this text there, in the state its own look has. None when nothing says that it was there."""
        here = s.place.page
        pages = [page for then in _same_state(self._looks, s.place.look) for page in then.pages if (page.width, page.scheme) == (here.width, here.scheme)]
        said = {self._of(page).was(s.key, self._of(here)) for page in pages}
        return next((one for one in (True, False) if one in said), None)

    def in_doubt(self, s: _Seen) -> bool:
        """Whether nobody can say how well this text could be read there."""
        return s.rule == "low-contrast" and self.was_judged(s) is False


def _same_state(looks: Iterable[Look], look: Look) -> list[Look]:
    """The ``looks`` at this page that were reached in the same way: as it opens, or by the steps of the same check."""
    return [
        then
        for then in looks
        if then.path == look.path and not then.missing and (then.as_opened if look.as_opened else then.after == look.after and not then.as_opened)
    ]


def only_judged(looks: Looks, there: Looks) -> Looks:
    """``looks`` without the pale texts that nobody could judge ``there``: of those nobody can say in which of the two they are pale."""
    contrast, kept, left_out = Contrast(there.looks), [], False
    for n, look in enumerate(looks.looks):
        pages = []
        for page in look.pages:
            place = _Place(n, look, page)
            known = [p for p in page.problems if not contrast.in_doubt(_Seen(p.rule, place, p.element, _Key.of(p.element), "before", 0.0, ""))]
            left_out |= len(known) < len(page.problems)
            pages.append(page.model_copy(update={"problems": known}))
        kept.append(look.model_copy(update={"pages": pages}))
    return looks.model_copy(update={"looks": kept}) if left_out else looks


# what the app had


class _Then:
    """The problems of one rule in one look from before, the worst first."""

    def __init__(self, its: _Broken) -> None:
        keys = its.keys
        self.keys, self.bad, self.cards = keys, its.bad, _cards_of(its.problems)
        self._marks = {mark for key in keys for mark in _any_mark(key)}

    def has_like(self, keys: Iterable[_Key]) -> bool:
        return any(mark in self._marks for key in keys for mark in _any_mark(key))


_SIDE = re.compile(r" past the (\w+) edge$")


def _cards_of(problems: Sequence[Problem]) -> list[tuple[str, _Key] | None]:
    """Of each thing that sticks out the side and the card. None when its look, an older one, does not name the card."""
    return [(side[1], _Key.of(p.card)) if p.card and (side := _SIDE.search(p.found)) else None for p in problems]


def _any_mark(key: _Key) -> list[_Mark]:
    return [*key.surely(), *key.by_name(), *key.by_hash()]


def _of_the_app(rule: str, key: _Key) -> list[_Mark]:
    """What tells that the app's own part is broken in this way, wherever it stands."""
    # One rule of a style sheet takes the outline off every button there is, or off every link.
    return [*key.surely(), ("kind", key.tag, key.role)] if rule == "hidden-focus" else key.surely()


class _Before:
    """The looks from before the change, by day or by night, as evidence of what the app had."""

    def __init__(self, looks: Looks | None, scheme: str) -> None:
        self.looks = looks.looks if looks else []
        self.scheme = scheme
        pages = [(look, page) for look in self.looks for page in look.pages]
        there = [page for look, page in pages if not look.missing]
        self.measured = bool(pages)
        self._items: _Items | None = None
        self.app_measured = any(page.scheme == scheme for page in there)
        self._there = {look.path for look, _ in pages if not look.missing}
        self._none_at_all = not self.app_measured and all(_tried_dark(look) for look in self.looks if look.pages and not look.missing)
        self._had: dict[tuple[str, str, _Mark], dict[int, float]] = {}
        self._full: set[tuple[str, int, str, str]] = set()
        self.problems: dict[tuple[str, int, str, str], list[_Then]] = {}
        self.overflow: dict[tuple[str, int], float] = {}
        # How an error page looks is the server's doing and says nothing about the app.
        self.values = _Values(page for page in there if page.scheme == scheme)
        self._purple = any(map(is_purple, {colour for page in there if page.scheme == scheme for colour in _colours_of(page)}))
        # A gradient of the light page is the app's by night too. One that only the dark has is news by day.
        self.styles: dict[str, float] = {}
        for page in there:
            for rule, area in styles(page).items() if page.scheme in (scheme, "light") else ():
                self.styles[rule] = max(area, self.styles.get(rule, 0.0))
        for look, page in pages:
            for its in _by_rule(page) if page.scheme == scheme else ():
                self._add(look.path, page.width, its)

    def _add(self, path: str, width: int, its: _Broken) -> None:
        for key, how_bad in zip(its.keys, its.bad):
            for mark in (*_of_the_app(its.rule, key), *key.by_name()):
                at = self._had.setdefault((its.rule, its.state, mark), {})
                where = 0 if its.rule in _OF_THE_COMPONENT else width
                at[where] = max(how_bad, at.get(where, how_bad))
        if its.rule == "sideways-scroll":
            self.overflow[path, width] = max(*its.bad, self.overflow.get((path, width), 0.0))
        if len(its.keys) >= MOST_PER_RULE:
            self._full.add((path, width, its.rule, its.state))
        self.problems.setdefault((path, width, its.rule, its.state), []).append(_Then(its))

    def marked_as_open(self, path: str, width: int, name: str, now: OpenItem) -> bool:
        """Whether the item with these words stood out on this page because it was open, and has another look ``now``.

        That a button is filled or a link has a dot says nothing about being open. What does: it looks different on a page
        where it is not, or it said so itself and at least two others beside it looked the same. With another picture in it now
        that picture may be the mark.
        """
        if self._items is None:
            places = [_Place(n, look, page) for n, look in enumerate(self.looks) if not look.missing for page in look.pages]
            self._items = _Items(place for place in places if place.page.scheme == self.scheme)
        here, elsewhere = self._items.of(name, path, width)
        here = [one for one in here if one.said] or here  # the numbers of pages have the same name
        if not here or not all(one.shown and one.look != now.look and one.drawing == now.drawing for one in here):
            return False
        # Of two links alone each stands out from the other, so whether it does there is not asked.
        plain = any(not one.said and all(one.look != its.look for its in here) for one in elsewhere)
        return plain or all(one.said and one.alike for one in here)

    def missing(self, look: Look) -> bool:
        """The page was asked for and was not there, or had no dark mode, so what it has now is new.

        Not the page of one of many: an order that nobody had made has no page, and that of the next order looked as it does.
        """
        its_own = not of_one_thing(look.path)
        if its_own and look.path not in self._there and any(then.missing and then.path == look.path for then in self.looks):
            return True
        if self.scheme != "dark" or not self.measured:
            return False
        return self._none_at_all or any(_tried_dark(then) and not any(page.scheme == "dark" for page in then.pages) for then in _same_state(self.looks, look))

    def elements(self, look: Look, width: int, state: str) -> int | None:
        """How many elements this page had, reached in this way. None when it was not measured at this width, not all of it,
        or not with the pointer or the keyboard on them when ``state`` asks for that. None too when nothing was on it."""
        had = [
            page.elements
            for then in _same_state(self.looks, look)
            if not then.unfinished
            for page in then.pages
            if page.scheme == self.scheme and page.width == width and page.elements and not page.truncated and (not state or state in page.tried)
        ]
        return max(had, default=None)

    def texts(self, look: Look, width: int) -> set[str]:
        """What stood on this page, reached in this way."""
        return {text for then in _same_state(self.looks, look) for page in then.pages if page.scheme == self.scheme and page.width == width for text in page.texts}

    def lists_all(self, path: str, width: int, rule: str, state: str) -> bool:
        return (path, width, rule, state) not in self._full

    def how_bad(self, rule: str, state: str, marks: Iterable[_Mark], width: int) -> float | None:
        """The worst this was on an element with one of the marks, on any page, in this state or at rest; None when it never was."""
        where = 0 if rule in _OF_THE_COMPONENT else width
        had = [self._had.get((rule, when, mark), {}).get(where) for mark in marks for when in {state, ""}]
        return max((bad for bad in had if bad is not None), default=None)

    def has_as_style(self, signal: Signal) -> bool:
        """Whether a decoration is one the app has, at about the size it has it."""
        rule = signal.rule
        if rule == "purple-accent" and self._purple:
            return True  # its links are, or its badges: a button like them makes it look no more generated
        had = [self.styles[style] for style in _SAME_STYLE.get(rule, (rule,)) if style in self.styles]
        return bool(had) and (rule in _COUNTED or signal.area <= max(LARGE_AREA, max(had) * MUCH_LARGER))


def _colours_of(page: PageFacts) -> Iterator[RGB]:
    for used in page.used:
        if used.prop == "colour" and used.element.tag not in CONTENT_TAGS and (colour := parse_hex(used.value)):
            yield colour


def _tried_dark(look: Look) -> bool:
    return any("dark" in page.tried for page in look.pages)


class _Judge:
    def __init__(self, before: Looks | None, change: Change, new_app: bool) -> None:
        self._before = {scheme: _Before(before, scheme) for scheme in ("light", "dark")}
        self._contrast = Contrast(before.looks if before else ())
        self._change = change
        self._new_app = new_app
        self._states: dict[tuple[str, str, bool, int, str, str], tuple[str, int]] = {}
        self._same_words: dict[tuple[str, int, str], bool] = {}

    def before(self, place: _Place) -> _Before:
        return self._before[place.page.scheme]

    def known(self, place: _Place, state: str) -> str:
        """"known", "missing" (the page was not there) or "" when nobody had looked at it, or not in this ``state``."""
        return self._known(place, state)[0]

    def _known(self, place: _Place, state: str) -> tuple[str, int]:
        look, width, before = place.look, place.page.width, self.before(place)
        key = (look.path, look.after, look.as_opened, width, place.page.scheme, state)
        if key not in self._states:
            elements = before.elements(look, width, state)
            self._states[key] = ("known", elements) if elements is not None else ("missing" if before.missing(look) else "", 0)
        return self._states[key]

    def _tells(self, place: _Place, rule: str, state: str, was_there: bool) -> bool:
        """Whether something no look from before has must be the change's.

        Not when the page has more elements than it had. A check may have made them: a list that was empty before the change
        has rows now, and they are as old as the app. With no diff nothing could say so, and the user asked what is new. Nor on
        a page that was opened once checks had changed the data, when that shows on it.
        """
        if place.look.after_checks and not was_there and not self._says_the_same(place):
            return False
        known, elements = self._known(place, state)
        if not known or not self.before(place).lists_all(place.look.path, place.page.width, rule, state):
            return False
        return known == "missing" or was_there or not self._change.known or place.page.elements <= elements

    def _says_the_same(self, place: _Place) -> bool:
        """Whether the page has every text it had, and none more but those of the change. Not told when it has too many."""
        key = place.look.path, place.page.width, place.page.scheme
        if key not in self._same_words:
            then, now = self.before(place).texts(place.look, place.page.width), set(place.page.texts)
            full = max(len(then), len(now)) >= MOST_TEXTS
            self._same_words[key] = not full and then <= now and all(self._change.names(Element(name=text)) for text in now - then)
        return self._same_words[key]

    def may_have_been_pale(self, s: _Seen) -> bool:
        """Whether nobody could judge this text before, and the change does not name it."""
        return self._contrast.in_doubt(s) and not self._new_app and not self._change.names(s.element)

    def origin(self, place: _Place, element: Element, rule: str = "", state: str = "", was_there: bool = False) -> Origin:
        """The origin of something no look from before has. ``rule``: of a problem, which are listed up to a limit."""
        if self._new_app:
            return "new"
        if not self.before(place).measured:
            return "unclear"
        return "new" if self._tells(place, rule, state, was_there) or self._change.names(element) else "unclear"


# broken, and generated


class _Seen(NamedTuple):
    """One element at one place that has what ``rule`` is about."""

    rule: str
    place: _Place
    element: Element
    key: _Key
    origin: Origin
    weight: float
    text: str  # its numbers
    colours: tuple[RGB, ...] = ()
    state: str = ""  # `Problem.when`
    by_day_too: bool = False  # it is seen in dark mode, and the light page has it as well
    signal: Signal | None = None
    pair: tuple[str, ...] = ()  # `Problem.colours`
    scrolls: bool = False  # `Problem.scrolls`

    @property
    def named(self) -> str:
        """The element for ``Finding.elements``: who has to repair a pale text is told which colours were meant."""
        return self.element.describe() + (f" ({' on '.join(self.pair)})" if self.pair else "")

    @property
    def when(self) -> str:
        return when_said(self.place.page.scheme, self.state)


def _all_broken(places: Sequence[_Place]) -> Iterator[_Seen]:
    for place, its in _problems(places):
        for problem, key, bad in zip(its.problems, its.keys, its.bad):
            yield _Seen(its.rule, place, problem.element, key, "before", bad, problem.found, state=its.state, pair=tuple(problem.colours), scrolls=problem.scrolls)


def _broken(judge: _Judge, places: Sequence[_Place]) -> Iterator[_Seen]:
    for place, its in _problems(places):
        old, worse = _were_there(judge, place, its)
        for n, problem in enumerate(its.problems):
            if n not in old:
                # Rows a check made push a button further out. They do not make a text paler, and that a page scrolls
                # sideways is a fact about the page: it was there to be seen, whichever element is named.
                seen_before = its.rule == "sideways-scroll" or (n in worse and its.rule == "low-contrast")
                origin = judge.origin(place, problem.element, its.rule, its.state, was_there=seen_before)
                one = _Seen(its.rule, place, problem.element, its.keys[n], origin, its.bad[n], problem.found, state=its.state)
                one = one._replace(pair=tuple(problem.colours), scrolls=problem.scrolls)
                yield one._replace(origin="unclear") if origin == "new" and judge.may_have_been_pale(one) else one


def _lost_marks(judge: _Judge, places: Sequence[_Place]) -> Iterator[_Seen]:
    """The open item of a menu that looks like the others now, and stood out before because it was open, on the same page and width.

    The item before is known by its words: it need not have said that it was open. In doubt nothing is said. So one is left
    out whose own look did not change, or that looks different now where it is not open: there is a mark, whatever it is.
    """
    light = [place for place in places if not place.dark]
    now = _Items(light)
    for place in light:
        path, width = place.look.path, place.page.width
        for item in place.page.open_items:
            key = _Key.of(item.element)
            if not item.said or item.shown or not key.name:
                continue
            here, elsewhere = now.of(key.name, path, width)
            if any(one.shown for one in here) or any(not one.said and (one.look, one.drawing) != (item.look, item.drawing) for one in elsewhere):
                continue
            if judge.before(place).marked_as_open(path, width, key.name, item):
                yield _Seen("lost-mark", place, item.element, key, "new", 0.0, "")


class _Items:
    """The items of the menus, by their words."""

    def __init__(self, places: Iterable[_Place]) -> None:
        self._by_name: dict[tuple[str, int], list[tuple[str, OpenItem]]] = {}
        for place in places:
            for item in place.page.open_items:
                self._by_name.setdefault((_Key.of(item.element).name, place.page.width), []).append((place.look.path, item))

    def of(self, name: str, path: str, width: int) -> tuple[list[OpenItem], list[OpenItem]]:
        """Those with these words on this page, and on the others."""
        found = self._by_name.get((name, width), [])
        return [item for at, item in found if at == path], [item for at, item in found if at != path]


def _were_there(judge: _Judge, place: _Place, its: _Broken) -> tuple[set[int], set[int]]:
    """Which problems of one rule at one place the app had before, and which it had and are much worse now."""
    before, path, width = judge.before(place), place.look.path, place.page.width
    rule, keys, bad = its.rule, its.keys, its.bad
    if rule == "sideways-scroll" and (path, width) in before.overflow:
        most = before.overflow[path, width]  # the page scrolled then too, whichever element is named now
        return {n for n, now in enumerate(bad) if not _much_worse(rule, most, now)}, set()
    known = judge.known(place, its.state)
    old, there = set(), set()
    for n, key in enumerate(keys):
        # In a state nobody had looked at, a problem known by its name alone from any other look is an old one.
        marks = _of_the_app(rule, key) if known else (*_of_the_app(rule, key), *key.by_name())
        then = before.how_bad(rule, its.state, marks, width)
        if then is not None and not _much_worse(rule, then, bad[n]):
            old.add(n)
    for state in dict.fromkeys((its.state, "")):  # what was pale at rest was pale under the pointer
        for look in before.problems.get((path, width, rule, state), ()):
            if len(old) == len(keys):
                break
            if look.has_like(key for n, key in enumerate(keys) if n not in old):
                pairs = _paired(keys, look.keys)
                there |= pairs.keys()
                old |= {n for n, m in pairs.items() if not _much_worse(rule, look.bad[m], bad[n])}
    old |= _like_the_old_ones(rule, keys, bad, old & there)
    if rule == "sticks-out":
        for look in before.problems.get((path, width, rule, its.state), ()):
            old |= _behind_the_furthest(its, look, old | there)
    return old, there - old


def _behind_the_furthest(its: _Broken, look: _Then, told: set[int]) -> set[int]:
    """Those out of a card that something was out of before, at that side and by about as much or more.

    A look names of each card what is out furthest. When that is put right the next one is named, and it was out as well.
    ``told``: those that are known by themselves, and each has a card of its own.
    """
    known = _paired([its.keys[n] for n in sorted(told)], look.keys)
    spare = [m for m in range(len(look.keys)) if m not in known.values()]
    now = _cards_of(its.problems)
    behind: set[int] = set()
    for side in {card[0] for card in now if card}:
        ours = [(n, card[1]) for n, card in enumerate(now) if card and card[0] == side and n not in told]
        theirs = [(m, card[1]) for m in spare if (card := look.cards[m]) and card[0] == side]
        pairs = _paired([key for _, key in ours], [key for _, key in theirs])
        behind |= {ours[a][0] for a, b in pairs.items() if not _much_worse(its.rule, look.bad[theirs[b][0]], its.bad[ours[a][0]])}
    return behind


def _like_the_old_ones(rule: str, keys: Sequence[_Key], bad: Sequence[float], old: set[int]) -> set[int]:
    """One more row beside a row that was there, with the same classes: the component is the app's, whatever its class is now."""
    components: dict[_Mark, float] = {}
    for n in old:
        for mark in keys[n].classed() if keys[n].name or keys[n].id else ():
            components[mark] = max(bad[n], components.get(mark, bad[n]))
    if not components:
        return set()
    return {n for n, key in enumerate(keys) if any(mark in components and not _much_worse(rule, components[mark], bad[n]) for mark in key.classed())}


def _much_worse(rule: str, then: float, now: float) -> bool:
    """Of two numbers `severity` gave. Without a number nobody knows."""
    if not then or not now:
        return False
    if rule == "low-contrast":  # the ratio, less being worse
        return then / now >= MUCH_WORSE
    return rule in ("sideways-scroll", "cut-off-control", "sticks-out") and now > then * MUCH_WORSE and now - then > MIN_WORSE_PX


def _generated(places: Sequence[_Place], signals_of: Callable[[PageFacts], list[Signal]] = signals) -> Iterator[_Seen]:
    by_day: set[tuple[int, int, str, _Key]] = set()
    for place in places:
        for s in signals_of(place.page):
            at = place.number, place.page.width, s.rule, _Key.of(s.element)
            if not place.dark:
                by_day.add(at)
            state = "hover" if s.rule in _UNDER_THE_POINTER else ""
            yield _Seen(s.rule, place, s.element, at[-1], "before", s.size, s.detail, s.colours, state, place.dark and at in by_day, s)


def _decorations(judge: _Judge, places: Sequence[_Place]) -> Iterator[_Seen]:
    for s in _generated(places):
        if s.signal and not judge.before(s.place).has_as_style(s.signal):
            yield s._replace(origin=judge.origin(s.place, s.element, state=s.state))


def _broken_said(rule: str, count: int, worst: _Seen) -> str:
    return problem_said(rule, count, worst.text)


def _slop_said(rule: str, count: int, worst: _Seen) -> str:
    return decoration_said(rule, count, worst.text)


def _merged(things: Iterable[_Seen], said: Callable[[str, int, _Seen], str]) -> list[Finding]:
    """One finding for each rule, page, state and origin, over widths, looks and elements."""
    everything = list(things)
    # New on the page as it opens and seen again after some steps is new, not new and unclear.
    surely_new = {(s.rule, s.place.look.path, s.when, s.key) for s in everything if s.origin == "new"}
    groups: dict[tuple[str, str, str, Origin], list[_Seen]] = {}
    for s in everything:
        path = s.place.look.path
        origin: Origin = "new" if s.origin == "new" or (s.rule, path, s.when, s.key) in surely_new else s.origin
        groups.setdefault((s.rule, path, s.when, origin), []).append(s)
    found = []
    for (rule, path, when, origin), members in groups.items():
        count = _how_many(members)
        worst = sorted(members, key=lambda s: -s.weight)
        found.append(
            Finding.model_validate(
                {
                    "rule": rule,
                    "family": family_of(rule),
                    "origin": origin,
                    "path": path,
                    "after": _reached([s.place for s in members]),
                    "widths": sorted({s.place.page.width for s in members}),
                    "said": said(rule, count, worst[0]),
                    "elements": named(s.named for s in _each_pair_first(worst)),
                    "count": count,
                    "when": when,
                }
            )
        )
    return found


def _each_pair_first(worst: Sequence[_Seen]) -> list[_Seen]:
    """The worst first, and of each pair of colours one before a second of any: a finding names only a few."""
    pairs: set[tuple[str, ...]] = {()}
    ahead: list[_Seen] = []
    rest: list[_Seen] = []
    for s in worst:
        (rest if s.pair in pairs else ahead).append(s)
        pairs.add(s.pair)
    return ahead + rest


def _how_many(members: Iterable[_Seen]) -> int:
    """The elements: each is counted once, not at each width and in each look."""
    return _each(members).total()


def _each(members: Iterable[_Seen]) -> Counter[_Key]:
    """How many there are of each that nothing tells apart: the most at one place."""
    most: Counter[_Key] = Counter()
    for here in _by_place(members).values():
        most |= Counter(s.key for s in here)
    return most


def _by_place(members: Iterable[_Seen]) -> dict[tuple[int, int, str], list[_Seen]]:
    places: dict[tuple[int, int, str], list[_Seen]] = {}
    for member in members:
        places.setdefault(member.place.at, []).append(member)
    return places


def _reached(places: Sequence[_Place]) -> str:
    """How the state was reached: '' when the page has it as it opens."""
    return "" if any(place.look.as_opened for place in places) else next((place.look.after for place in places), "")


# values the app did not use


class _Values:
    """The values the app used, on any page, at any width, in any state."""

    def __init__(self, pages: Iterable[PageFacts]) -> None:
        self._used = {prop: Alikes(prop) for prop in _DRIFT_RULE}
        self._asked: dict[tuple[str, str], bool] = {}
        seen: set[tuple[str, str]] = set()
        for page in pages:
            seen.update((used.prop, used.value) for used in page.used)
            for decor in page.decor:
                stops = [*decor.stops, *([decor.colour] if decor.kind == "stripe" and decor.colour else [])]
                seen.update(("colour", to_hex(stop)) for stop in stops if stop[3] >= MIN_STOP_ALPHA)
        for prop, value in seen:
            self._used[prop].add(value)

    def have(self, prop: str, value: str) -> bool:
        if (prop, value) not in self._asked:
            self._asked[prop, value] = bool(self._used[prop].of(value))
        return self._asked[prop, value]


@dataclass
class _Value:
    """One new value and where it is used."""

    prop: str
    value: str
    uses: list[tuple[_Place, Used, Origin]] = field(default_factory=list)
    largest: str = ""  # of a text size that grows with the screen; `value` is its smallest

    @property
    def origin(self) -> Origin:
        return "new" if any(origin == "new" for _, _, origin in self.uses) else "unclear"

    @property
    def count(self) -> int:
        """The elements that use it: the most at one width and in one state of a page, added up over pages."""
        here: Counter[tuple[str, tuple[int, int, str]]] = Counter()
        for place, used, _ in self.uses:
            here[place.look.path, place.at] += used.count
        most: dict[str, int] = {}
        for (path, _), count in here.items():
            most[path] = max(count, most.get(path, 0))
        return sum(most.values())

    @property
    def role(self) -> str:
        roles: Counter[str] = Counter()
        for _, used, _ in self.uses:
            roles[used.role] += used.count
        return roles.most_common(1)[0][0]


def _drift(judge: _Judge, places: Sequence[_Place], decorations: Sequence[_Seen], goal: str) -> list[Finding]:
    said_already = {at: _Covered(members) for at, members in _by_place(decorations).items()}
    new_by_day: set[tuple[str, str]] = set()
    by_day, by_night = [place for place in places if not place.dark], [place for place in places if place.dark]
    found = _new_values(judge, by_day, tuple(_DRIFT_RULE), said_already, new_by_day, goal)
    if not by_night:
        return found
    # A new colour of both is said of the light page. And of a first dark mode every colour is new: that is no news.
    known = {prop: Alikes(prop) for prop in _OF_THE_DARK}
    for prop, value in new_by_day:
        if prop in known:
            known[prop].add(value)
    return found + _new_values(judge, by_night, _OF_THE_DARK, said_already, set(), goal, known)


def _new_values(
    judge: _Judge,
    places: Sequence[_Place],
    props: Sequence[str],
    said_already: Mapping[tuple[int, int, str], _Covered],
    new: set[tuple[str, str]],
    goal: str,
    known: Mapping[str, Alikes] | None = None,
) -> list[Finding]:
    """The values of ``places``, all by day or all by night, that the app did not use there. ``new`` gets every one, said or not."""
    if not places or not judge.before(places[0]).app_measured:
        return []
    had = judge.before(places[0]).values
    values: dict[str, dict[str, _Value]] = {prop: {} for prop in props}
    for place in places:
        covered = said_already.get(place.at)
        for used in place.page.used:
            if used.prop not in values or used.element.tag in CONTENT_TAGS or not readable(used.prop, used.value) or had.have(used.prop, used.value):
                continue
            new.add((used.prop, used.value))
            if (covered is None or not covered.says(used)) and not (known and known[used.prop].of(used.value)):
                value = values[used.prop].setdefault(used.value, _Value(used.prop, used.value))
                value.uses.append((place, used, judge.origin(place, used.element)))
    found = []
    for prop in props:
        rule = _DRIFT_RULE[prop]
        families: list[_Value] = []
        alikes = Alikes(prop)
        for value in sorted(values[prop].values(), key=lambda v: -v.count):
            # Two shades of one new colour are one new colour.
            same = alikes.of(value.value)
            if same:
                families[min(same)].uses.extend(value.uses)
            else:
                alikes.add(value.value, len(families))
                families.append(value)
        if prop == "size":
            families = _fluid(families)
        families.sort(key=lambda v: (v.origin != "new", -v.count))
        listed = families[:MAX_VALUES]
        for value in listed:
            left_out = len(families) - len(listed) if value is listed[-1] else 0
            found.append(_value_finding(rule, value, left_out, goal))
    return found


def _fluid(sizes: Sequence[_Value]) -> list[_Value]:
    """The sizes, with those of one text that grows with the screen as one: ``clamp(36px, 6vw, 56px)`` is one decision."""
    by_text: dict[frozenset[tuple[str, str, _Key, int]], list[_Value]] = {}
    for size in sizes:
        texts = frozenset((place.look.path, place.look.after, _Key.of(used.element), used.count) for place, used, _ in size.uses)
        by_text.setdefault(texts, []).append(size)
    merged: list[_Value] = []
    for same in by_text.values():
        widths = [at for size in same for at in {place.at for place, _, _ in size.uses}]
        if len(same) == 1 or len(set(widths)) < len(widths):  # two sizes at one width are two texts that read alike
            merged += same
            continue
        same.sort(key=lambda size: float(size.value.removesuffix("px")))
        uses = [use for size in same for use in size.uses]
        merged.append(_Value("size", same[0].value, uses, largest=same[-1].value))
    return merged


class _Covered:
    """What the generated looks of one place say already: the purple border of a button with a purple gradient."""

    def __init__(self, decorations: Sequence[_Seen]) -> None:
        self._many = len(decorations)
        self._keys = {d.key for d in decorations}
        self._light = {colour for d in decorations if d.rule == "glow" for colour in d.colours}

    def says(self, used: Used) -> bool:
        if used.prop not in ("colour", "shadow"):
            return False
        if used.prop == "shadow" and any(alike(layer.colour, colour) for layer in shadow_layers(used.value) for colour in self._light):
            return True
        # Only one of the elements with a value is known. More of them than are decorated means others use it as well.
        return used.count <= self._many and _Key.of(used.element) in self._keys


def _written(value: _Value) -> str:
    smallest = readable(value.prop, value.value)
    return f"{smallest} to {readable(value.prop, value.largest)}" if value.largest else smallest


def _value_finding(rule: str, value: _Value, left_out: int, goal: str) -> Finding:
    origin = value.origin
    uses = [use for use in value.uses if use[2] == origin]
    role = value.role if rule == "new-colour" else ""
    # A sentence of Contexer's does not name a font nobody knows. A person still has to read which it is.
    unnamed = [f'font "{written_font(value.value)[:80]}"'] if rule == "new-font" and font_name(value.value) == ANOTHER_FONT else []
    return Finding.model_validate(
        {
            "rule": rule,
            "family": family_of(rule),
            "origin": origin,
            "path": uses[0][0].look.path,
            "after": _reached([place for place, _, _ in uses]),
            "widths": sorted({place.page.width for place, _, _ in value.uses}),
            "said": value_said(rule, _written(value), value.count, role, left_out),
            "elements": named([*unnamed, *(used.element.describe() for _, used, _ in uses)]),
            "count": value.count,
            "when": when_said(uses[0][0].page.scheme, ""),
            "asked_for": any(asks_for(goal, rule, one) for one in (value.value, value.largest) if one),
        }
    )


# is it gone?


def items_of(findings: Iterable[Finding]) -> list[Item]:
    """What ``absolute`` found, as a person approves it to go."""
    return [
        Item(rule=f.rule, path=f.path, said=f.said, seen=seen(f.model_copy(update={"path": ""})), count=f.count, when=f.when) for f in findings
    ]


def still_there(approved: Sequence[Item], after: Looks, *, before: Looks | None = None, named: Look | None = None) -> list[tuple[Item, Finding]]:
    """What a person approved to remove and a page still has, whichever element has it now, however few are left.

    ``before``: the look the list was made from. With it a gradient that went to another page or got another colour is found
    too, and what the person kept, or was never asked about because it was no pattern, is not held against the change.
    What is not in the answer is gone only if it was measured: see :func:`not_measured_again`. ``named``: the look that was
    chosen instead, whose own values are no strays (``strays.py: near_copies``).
    """
    return _still_there(approved, after, before, _Had(approved, before), named)


def _still_there(approved: Sequence[Item], after: Looks, before: Looks | None, had: _Had, named: Look | None = None) -> list[tuple[Item, Finding]]:
    now: dict[tuple[str, str], list[_Seen]] = {}
    for s in _every_thing(_places(after)):
        if not had.came_with_the_data(s):
            now.setdefault((s.rule, s.place.look.path), []).append(s)
    over = left_over(before, after, named=named) if before else []
    values = {(f.rule, f.path): f for f in (*over, *strays(after, named=named))}
    exactly = {(item.rule, item.path, item.when) for item in approved}
    found: list[tuple[Item, Finding]] = []
    moved: set[tuple[str, str]] = set()  # said of one item, not of each
    for item in approved:
        if item.rule in DRIFT:
            left = values.get((item.rule, item.path))
        else:
            left = _left_of(item, had.less_kept(now, item.rule, item.path), exactly)
            if left is None and item.path in had.paths:
                left = _in_disguise(item, now, had, exactly) or _elsewhere(item, now, had, moved)
        if left is not None:
            found.append((item, left))
    return found


def _every_thing(places: Sequence[_Place]) -> list[_Seen]:
    """All that is broken or decorated, patterns or not: one tile that is left of nine is no pattern."""
    return [*_all_broken(places), *(s for s in _generated(places, every_signal) if not s.by_day_too)]


_STATE_OF = {when_said(scheme, state): state for scheme in ("light", "dark") for state in ("", "hover", "focus")}
_DARK = {when_said("dark", state) for state in ("", "hover", "focus")}


def _left_of(item: Item, seen_now: Sequence[_Seen], exactly: set[tuple[str, str, str]]) -> Finding | None:
    """Those of ``seen_now`` that are what ``item`` says. Gone by day and still there by night is still there."""
    state = _STATE_OF.get(item.when, "")
    here = [s for s in seen_now if s.when == item.when]
    if not here:
        here = [s for s in seen_now if s.state == state and (s.rule, s.place.look.path, s.when) not in exactly]
    return next(iter(_merged(here, _broken_said if item.rule in BROKEN else _slop_said)), None)


def _in_disguise(item: Item, now: Mapping[tuple[str, str], list[_Seen]], had: _Had, exactly: set[tuple[str, str, str]]) -> Finding | None:
    on_the_list = {(rule, path) for rule, path, _ in exactly}
    for rule in _IN_DISGUISE.get(item.rule, ()):
        if (rule, item.path) in on_the_list or (rule == "purple-accent" and had.anywhere(rule)):
            continue  # it is asked after itself, or a violet button is how the app's buttons are
        left = _left_of(item, had.less_kept(now, rule, item.path), exactly)
        if left is not None:
            return left
    return None


def _elsewhere(item: Item, now: Mapping[tuple[str, str], list[_Seen]], had: _Had, moved: set[tuple[str, str]]) -> Finding | None:
    """The same kind of decoration on a page that had none of it before."""
    for (rule, path), things in now.items():
        if rule == item.rule and rule in SLOP and path != item.path and path in had.paths and (rule, path) not in had.any and (rule, path) not in moved:
            moved.add((rule, path))
            return _left_of(item, things, set())
    return None


class _Had:
    """What the pages had when a person was asked: what of it is to go, and what they kept or were not asked about."""

    def __init__(self, approved: Sequence[Item], before: Looks | None) -> None:
        places = _places(before) if before else []
        wanted = {(item.rule, item.path, item.when) for item in approved}
        self.paths = {place.look.path for place in places}
        self._words = {(place.look.path, _plain(text)) for place in places for text in place.page.texts}
        asked = [*_all_broken(places), *(s for s in _generated(places) if not s.by_day_too)]
        self.to_go = [s for s in asked if (s.rule, s.place.look.path, s.when) in wanted]
        # The list may be of an earlier look, and a text on it one that nobody could judge in this one: it is known by what the list calls it.
        self.not_seen = [
            _Seen("low-contrast", place, one, _Key.of(one), "before", 0.0, "")
            for place in places
            for one in place.page.unread
            if any((item.rule, item.path, item.when) == ("low-contrast", place.look.path, when_said(place.page.scheme, "")) and one.describe() in item.seen for item in approved)
        ]
        self._to_go = {(s.rule, s.place.look.path, s.key) for s in (*self.to_go, *self.not_seen)}
        self.contrast = Contrast(before.looks if before else ())
        self._kept: dict[tuple[str, str], list[_Seen]] = {}
        self.any: set[tuple[str, str]] = set()
        for s in _every_thing(places):
            path = s.place.look.path
            self.any.add((s.rule, path))
            if (s.rule, path, s.key) not in self._to_go:
                self._kept.setdefault((s.rule, path), []).append(s)

    def anywhere(self, rule: str) -> bool:
        return any(rule == other for other, _ in self.any)

    def came_with_the_data(self, s: _Seen) -> bool:
        """A pale text the page did not say before, seen once checks had changed the app's data: "Your cart is empty" is as old as the app."""
        return s.place.look.after_checks and s.rule == "low-contrast" and bool(s.key.name) and (s.place.look.path, s.key.name) not in self._words

    def is_to_go(self, rule: str, path: str, key: _Key) -> bool:
        return (rule, path, key) in self._to_go

    def those_of(self, item: Item) -> list[_Seen]:
        """Where ``item`` was seen, and the pale texts it means that nobody could judge."""
        return [s for s in (*self.to_go, *self.not_seen) if (s.rule, s.place.look.path, s.when) == (item.rule, item.path, item.when)]

    def may_be_as_it_was(self, s: _Seen) -> bool:
        """Whether this is a pale text that is not on the list, and of which nobody can say that the change made it so."""
        return self.contrast.in_doubt(s) and not self.is_to_go(s.rule, s.place.look.path, s.key)

    def kept(self, rule: str, path: str) -> list[_Seen]:
        return self._kept.get((rule, path), [])

    def less_kept(self, now: Mapping[tuple[str, str], list[_Seen]], rule: str, path: str) -> list[_Seen]:
        there, kept = [s for s in now.get((rule, path), []) if not self.may_be_as_it_was(s)], self.kept(rule, path)
        if not kept:
            return there
        keys = {s.key for s in kept}
        # One that was kept may have another name now. It is one more only when there are more than were kept.
        more = _how_many(there) > _how_many(kept)
        return [s for s in there if self.is_to_go(rule, path, s.key) or (more and s.key not in keys)]


def seen_whole(look: Look, widths: Iterable[int], when: str = "", *, dark: bool = False) -> bool:
    """Whether a look would have shown such a thing (``when`` as ``Finding.when``): all of the page, at every width, in that state. A page with nothing to be seen on it shows no such thing either way.

    A look with a ``problem`` can be that: a dark mode nobody got to says nothing against what the page has in light.
    """
    light = {page.width for page in look.pages if page.scheme == "light"}
    if not look.pages or look.unfinished or any(page.truncated or not page.elements for page in look.pages) or not set(widths) <= light:
        return False
    tried = {what for page in look.pages for what in page.tried} | {page.scheme for page in look.pages}
    state = _STATE_OF.get(when, "")
    return (not state or state in tried) and (not (dark or when in _DARK) or "dark" in tried)


def not_measured_again(approved: Sequence[Item], after: Looks, *, before: Looks | None = None, named: Look | None = None) -> list[Item]:
    """What nobody may call gone, though it was not seen: its page, its width or its state was not looked at again, or not all of it.
    Or it is a text that nobody could judge this time: see :func:`only_unread`."""
    return _not_seen_again(approved, after, before, named, texts=True)


def only_unread(unknown: Sequence[Item], after: Looks, *, before: Looks | None = None) -> list[Item]:
    """Those of ``unknown`` (:func:`not_measured_again`) whose page was measured whole. Only the text could not be judged."""
    not_measured = _not_seen_again(unknown, after, before, None, texts=False)
    return [item for item in unknown if item not in not_measured]


def _not_seen_again(approved: Sequence[Item], after: Looks, before: Looks | None, named: Look | None, *, texts: bool) -> list[Item]:
    had = _Had(approved, before)
    there = [item for item, _ in _still_there(approved, after, before, had, named)]
    dark_before = {look.path for look in (before.looks if before else ()) for page in look.pages if page.scheme == "dark"}
    widths = set((before or after).widths)

    def looked_at(item: Item, way: str) -> bool:
        """Whether its page was measured whole, reached in this way: '' is as it opens."""
        for look in after.looks:
            if look.path != item.path or look.missing or (not look.as_opened if way == "" else look.after != way):
                continue
            if seen_whole(look, widths, item.when, dark=item.path in dark_before) and not (texts and any(unread_at(item, _Place(0, look, page), had) for page in look.pages)):
                return True
        return False

    return [item for item in approved if item not in there and not all(looked_at(item, way) for way in _ways_to(had.those_of(item)))]


def unread_at(item: Item, place: _Place, had: _Had, *, at_any_width: bool = False) -> bool:
    """Whether a text that was too pale is one nobody could judge at this place. A width where it was not pale tells nothing of it,
    unless it is one that nobody had looked at (``at_any_width``)."""
    if item.rule != "low-contrast" or place.dark != (item.when in _DARK):
        return False
    its, judged = had.those_of(item), _Judged(place.page)
    if not its and not judged.all_named:
        return True
    said = [judged.was(s.key, _Judged(s.place.page)) for s in its if at_any_width or s.place.page.width == place.page.width]
    # One that is gone is not found, nor one that says something else, unless nobody could judge a new one of its kind.
    # A pale text that nobody can place may be it as well.
    return False in said or (None in said and any(had.may_be_as_it_was(s) for s in _all_broken([place])))


def _ways_to(its: Sequence[_Seen]) -> set[str]:
    """How the page was reached when the thing was on it: '' as it opens, and a check's name for what only its steps brought up."""
    as_opened = {s.key for s in its if s.place.look.as_opened}
    ways = {s.place.look.after for s in its if s.key not in as_opened}
    return ways | {""} if as_opened or not ways else ways
