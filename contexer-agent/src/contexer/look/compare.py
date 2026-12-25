"""What a change did to how the app looks: ``findings(before, after)``.

The facts say what a page has. What is worth a word is what it has now and did not have before, so every thing seen
after the change gets an origin: "new", "before", or "unclear" when it was seen in a state nobody had measured, or
among more elements than the page had, and the change does not name the element. A wrong "new" costs a repair turn and
somebody's trust, so a doubt is never "new".

An element is found again by its id, by its name with the numbers left out ("3 left" is "4 left"), or by its tag and
classes. The last one is also how the app's own components are known: one more row with the app's own too pale text is
the app, not the change.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

from contexer.look.change import Change
from contexer.look.classes import plain_class, says_which
from contexer.look.colour import RGB, alike, to_hex
from contexer.look.goal import asks_for
from contexer.look.models import (
    BROKEN,
    DRIFT,
    SLOP,
    Element,
    Finding,
    Look,
    Looks,
    Origin,
    PageFacts,
    Problem,
    Used,
    family_of,
)
from contexer.look.rules import MIN_STOP_ALPHA, signals, styles
from contexer.look.values import ANOTHER_FONT, Alikes, font_name, readable, shadow_layers, written_font
from contexer.look.words import decoration_said, problem_said, severity, value_said

# Elements a finding names, and values of one kind that are listed; the rest are counted.
MAX_ELEMENTS = 3
MAX_VALUES = 5
# What was broken before is said again when it got this much worse, and for a length by more than anybody overlooks.
MUCH_WORSE = 1.5
MIN_WORSE_PX = 4.0
# The app's own decoration may be this much larger than it was. A logo's gradient is no style for a whole screen of it.
MUCH_LARGER = 10.0
LARGE_AREA = 40_000.0  # px², and what is smaller than 200 x 200 is never much

# `facts.js` names this many problems of one rule and stops. With so many before, one more proves nothing.
MOST_PER_RULE = 100

_ORDER = {rule: place for place, rule in enumerate((*BROKEN, *SLOP, *DRIFT))}
# Broken in the component itself, at every width. The others depend on the room it has.
_OF_THE_COMPONENT = frozenset({"low-contrast", "small-target"})
# An app that has the one has the other as its style. Not the other way: a purple gradient is news to a blue one.
_SAME_STYLE = {"gradient": ("gradient", "purple-gradient")}
# Looks that are a matter of how many there are, and not of how large.
_COUNTED = frozenset({"emoji-icons", "icon-tiles", "nested-cards"})
_DRIFT_RULE = {"colour": "new-colour", "font": "new-font", "size": "new-size", "radius": "new-radius", "shadow": "new-shadow"}
# Pictures, drawings and code: their colours and sizes are content.
_CONTENT_TAGS = frozenset(
    "img picture video canvas iframe svg path g circle rect line polyline polygon ellipse use text tspan pre code kbd samp".split()
)


def findings(
    before: Looks | None, after: Looks, *, diff: str = "", goal: str = "", new_app: bool = False, allow: Sequence[str] = ()
) -> list[Finding]:
    """What is worth saying of ``after``, the most important first. What the app had before is not in it.

    ``new_app``: the project had no page before, so all of it is new and no value is "new to the app". With nothing
    measured before in an app that has pages, all is "unclear". ``allow`` holds rules the project does not want to hear.
    """
    judge = _Judge(_Before(None if new_app else before), Change(diff), new_app)
    places = [_Place(n, look, page) for n, look in enumerate(after.looks) if not look.missing for page in look.pages]
    broken = _merged(_broken(judge, places), lambda rule, count, worst: problem_said(rule, count, worst.text))
    decorations = list(_decorations(judge, places))
    slop = _merged(decorations, lambda rule, count, worst: decoration_said(rule, count, worst.text))
    drift = _drift(judge, places, decorations, goal) if judge.before.app_measured else []
    for finding in slop:
        finding.asked_for = asks_for(goal, finding.rule)
    found = [finding for finding in (*broken, *slop, *drift) if finding.rule not in allow]
    return sorted(found, key=lambda f: (_ORDER[f.rule], -f.count, f.origin != "new", f.path, f.said))


class _Place(NamedTuple):
    """One page at one width in one state."""

    number: int  # of its look
    look: Look
    page: PageFacts

    @property
    def at(self) -> tuple[int, int]:
        return self.number, self.page.width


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
        return _key(element.tag, element.role or element.tag, element.name, element.id, tuple(element.classes))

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


@lru_cache(maxsize=50_000)
def _key(tag: str, role: str, name: str, id: str, classes: _Mark) -> _Key:
    plain = " ".join(_NUMBERS.sub("#", name.casefold()).split())
    return _Key(tag, role, plain, id, tuple(sorted({c for c in map(plain_class, classes) if c})), tuple(sorted(set(classes))))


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


# what the app had


class _Then:
    """The problems of one rule in one look from before, the worst first."""

    def __init__(self, keys: Sequence[_Key], bad: Sequence[float]) -> None:
        self.keys, self.bad = keys, bad
        self._marks = {mark for key in keys for mark in _any_mark(key)}

    def has_like(self, keys: Iterable[_Key]) -> bool:
        return any(mark in self._marks for key in keys for mark in _any_mark(key))


def _any_mark(key: _Key) -> list[_Mark]:
    return [*key.surely(), *key.by_name(), *key.by_hash()]


class _Before:
    """The looks from before the change, as evidence of what the app had."""

    def __init__(self, looks: Looks | None) -> None:
        self.looks = looks.looks if looks else []
        pages = [(look, page) for look in self.looks for page in look.pages]
        there = [(look, page) for look, page in pages if not look.missing]
        self.measured = bool(pages)
        self.app_measured = bool(there)
        self._there = {look.path for look, _ in there}
        self._had: dict[tuple[str, _Mark], dict[int, float]] = {}
        self._full: set[tuple[str, int, str]] = set()
        self.problems: dict[tuple[str, int, str], list[_Then]] = {}
        self.overflow: dict[tuple[str, int], float] = {}
        # How an error page looks is the server's doing and says nothing about the app.
        self.values = _Values(page for _, page in there)
        self.styles: dict[str, float] = {}
        for _, page in there:
            for rule, area in styles(page).items():
                self.styles[rule] = max(area, self.styles.get(rule, 0.0))
        for look, page in pages:
            for rule, problems in _by_rule(page).items():
                self._add(look.path, page.width, rule, problems)

    def _add(self, path: str, width: int, rule: str, problems: Sequence[Problem]) -> None:
        keys, bad = [_Key.of(problem.element) for problem in problems], [severity(rule, problem.found) for problem in problems]
        for key, how_bad in zip(keys, bad):
            for mark in (*key.surely(), *key.by_name()):
                at = self._had.setdefault((rule, mark), {})
                where = 0 if rule in _OF_THE_COMPONENT else width
                at[where] = max(how_bad, at.get(where, how_bad))
        if rule == "sideways-scroll":
            self.overflow[path, width] = max(*bad, self.overflow.get((path, width), 0.0))
        if len(problems) >= MOST_PER_RULE:
            self._full.add((path, width, rule))
        self.problems.setdefault((path, width, rule), []).append(_Then(keys, bad))

    def missing(self, path: str) -> bool:
        """The page was asked for and was not there, so what it has now is new."""
        return path not in self._there and any(look.missing and look.path == path for look in self.looks)

    def elements(self, look: Look, width: int) -> int | None:
        """How many elements this state of this page had, None when it was not measured at this width, or not all of it."""
        had = [
            page.elements
            for then in self.looks
            if then.path == look.path and not then.missing and (then.as_opened if look.as_opened else then.after == look.after and not then.as_opened)
            for page in then.pages
            if page.width == width and not page.truncated
        ]
        return max(had, default=None)

    def lists_all(self, path: str, width: int, rule: str) -> bool:
        return (path, width, rule) not in self._full

    def how_bad(self, rule: str, marks: Iterable[_Mark], width: int) -> float | None:
        """The worst this was on an element with one of the marks, on any page; None when it never was."""
        had = [self._had.get((rule, mark), {}).get(0 if rule in _OF_THE_COMPONENT else width) for mark in marks]
        return max((bad for bad in had if bad is not None), default=None)

    def has_as_style(self, rule: str, area: float) -> bool:
        """Whether a decoration is one the app has, at about the size it has it."""
        had = [self.styles[style] for style in _SAME_STYLE.get(rule, (rule,)) if style in self.styles]
        return bool(had) and (rule in _COUNTED or area <= max(LARGE_AREA, max(had) * MUCH_LARGER))


class _Judge:
    def __init__(self, before: _Before, change: Change, new_app: bool) -> None:
        self.before = before
        self._change = change
        self._new_app = new_app
        self._states: dict[tuple[str, str, bool, int], tuple[str, int]] = {}

    def state(self, place: _Place) -> str:
        """"known", "missing" (the page was not there) or "" when nobody had looked at it."""
        return self._state(place)[0]

    def _state(self, place: _Place) -> tuple[str, int]:
        look, width = place.look, place.page.width
        key = (look.path, look.after, look.as_opened, width)
        if key not in self._states:
            elements = self.before.elements(look, width)
            state = "missing" if self.before.missing(look.path) else "" if elements is None else "known"
            self._states[key] = state, elements or 0
        return self._states[key]

    def _tells(self, place: _Place, rule: str, was_there: bool) -> bool:
        """Whether something no look from before has must be the change's.

        Not when the page has more elements than it had. A check may have made them: a list that was empty before the change
        has rows now, and they are as old as the app. With no diff nothing could say so, and the user asked what is new.
        """
        state, elements = self._state(place)
        if not state or not self.before.lists_all(place.look.path, place.page.width, rule):
            return False
        return state == "missing" or was_there or not self._change.known or place.page.elements <= elements

    def origin(self, place: _Place, element: Element, rule: str = "", was_there: bool = False) -> Origin:
        """The origin of something no look from before has. ``rule``: of a problem, which are listed up to a limit."""
        if self._new_app:
            return "new"
        if not self.before.measured:
            return "unclear"
        return "new" if self._tells(place, rule, was_there) or self._change.names(element) else "unclear"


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


def _by_rule(page: PageFacts) -> dict[str, list[Problem]]:
    """The problems of a page by rule, the worst first."""
    found: dict[str, list[Problem]] = {}
    for problem in page.problems:
        found.setdefault(problem.rule, []).append(problem)
    return {rule: sorted(problems, key=lambda p: -severity(rule, p.found)) for rule, problems in found.items()}


def _broken(judge: _Judge, places: Sequence[_Place]) -> Iterator[_Seen]:
    for place in places:
        for rule, problems in _by_rule(place.page).items():
            keys, bad = [_Key.of(problem.element) for problem in problems], [severity(rule, problem.found) for problem in problems]
            old, worse = _were_there(judge, place, rule, keys, bad)
            for n, problem in enumerate(problems):
                if n not in old:
                    # Rows a check made push a button further out. They do not make a text paler, and that a page scrolls
                    # sideways is a fact about the page: it was there to be seen, whichever element is named.
                    seen_before = rule == "sideways-scroll" or (n in worse and rule == "low-contrast")
                    origin = judge.origin(place, problem.element, rule, was_there=seen_before)
                    yield _Seen(rule, place, problem.element, keys[n], origin, bad[n], problem.found)


def _were_there(judge: _Judge, place: _Place, rule: str, keys: Sequence[_Key], bad: Sequence[float]) -> tuple[set[int], set[int]]:
    """Which problems of one rule at one place the app had before, and which it had and are much worse now."""
    before, path, width = judge.before, place.look.path, place.page.width
    if rule == "sideways-scroll" and (path, width) in before.overflow:
        most = before.overflow[path, width]  # the page scrolled then too, whichever element is named now
        return {n for n, now in enumerate(bad) if not _much_worse(rule, most, now)}, set()
    state = judge.state(place)
    old, there = set(), set()
    for n, key in enumerate(keys):
        # In a state nobody had looked at, a problem known by its name alone from any other look is an old one.
        then = before.how_bad(rule, key.surely() if state else (*key.surely(), *key.by_name()), width)
        if then is not None and not _much_worse(rule, then, bad[n]):
            old.add(n)
    for look in before.problems.get((path, width, rule), ()):
        if len(old) == len(keys):
            break
        if look.has_like(key for n, key in enumerate(keys) if n not in old):
            pairs = _paired(keys, look.keys)
            there |= pairs.keys()
            old |= {n for n, m in pairs.items() if not _much_worse(rule, look.bad[m], bad[n])}
    return old | _like_the_old_ones(rule, keys, bad, old & there), there - old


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
    return rule in ("sideways-scroll", "cut-off-control") and now > then * MUCH_WORSE and now - then > MIN_WORSE_PX


def _decorations(judge: _Judge, places: Sequence[_Place]) -> Iterator[_Seen]:
    for place in places:
        for s in signals(place.page):
            if not judge.before.has_as_style(s.rule, s.area):
                yield _Seen(s.rule, place, s.element, _Key.of(s.element), judge.origin(place, s.element), s.size, s.detail, s.colours)


def _merged(seen: Iterable[_Seen], said: Callable[[str, int, _Seen], str]) -> list[Finding]:
    """One finding for each rule, page and origin, over widths, states and elements."""
    everything = list(seen)
    # New on the page as it opens and seen again after some steps is new, not new and unclear.
    surely_new = {(s.rule, s.place.look.path, s.key) for s in everything if s.origin == "new"}
    groups: dict[tuple[str, str, Origin], list[_Seen]] = {}
    for s in everything:
        path = s.place.look.path
        origin: Origin = "new" if s.origin == "new" or (s.rule, path, s.key) in surely_new else s.origin
        groups.setdefault((s.rule, path, origin), []).append(s)
    found = []
    for (rule, path, origin), members in groups.items():
        most: Counter[_Key] = Counter()  # an element is counted once, not at each width and in each state
        for here in _by_place(members).values():
            most |= Counter(s.key for s in here)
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
                    "said": said(rule, most.total(), worst[0]),
                    "elements": _named(s.element.describe() for s in worst),
                    "count": most.total(),
                }
            )
        )
    return found


def _by_place(members: Iterable[_Seen]) -> dict[tuple[int, int], list[_Seen]]:
    places: dict[tuple[int, int], list[_Seen]] = {}
    for member in members:
        places.setdefault(member.place.at, []).append(member)
    return places


def _reached(places: Sequence[_Place]) -> str:
    """How the state was reached: '' when the page has it as it opens."""
    return "" if any(place.look.as_opened for place in places) else next((place.look.after for place in places), "")


def _named(elements: Iterable[str]) -> list[str]:
    names: dict[str, None] = {}
    for element in elements:
        names.setdefault(element)
        if len(names) == MAX_ELEMENTS:
            break
    return list(names)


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
        here: Counter[tuple[str, tuple[int, int]]] = Counter()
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
    values: dict[str, dict[str, _Value]] = {prop: {} for prop in _DRIFT_RULE}
    for place in places:
        covered = said_already.get(place.at)
        for used in place.page.used:
            if used.element.tag in _CONTENT_TAGS or not readable(used.prop, used.value) or judge.before.values.have(used.prop, used.value):
                continue
            if covered is None or not covered.says(used):
                value = values[used.prop].setdefault(used.value, _Value(used.prop, used.value))
                value.uses.append((place, used, judge.origin(place, used.element)))
    found = []
    for prop, rule in _DRIFT_RULE.items():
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
            "elements": _named([*unnamed, *(used.element.describe() for _, used, _ in uses)]),
            "count": value.count,
            "asked_for": any(asks_for(goal, rule, one) for one in (value.value, value.largest) if one),
        }
    )
