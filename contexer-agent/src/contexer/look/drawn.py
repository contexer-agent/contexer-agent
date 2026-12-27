"""Widths nobody could know before, and what of an approved list a page has at one: ``draw`` and ``compared``.

The widths a page is measured at stand in ``contexer.toml``, where a coding agent can read them, and a style that is right at
those three only is one line of CSS. So an attempt that passed is looked at once more at widths drawn by chance, one in each of
four ranges that join: there is no width a person uses that is left out for certain. They are drawn when that attempt is looked
at, because an app can write down how wide the window was that opened it.

So nobody saw the untouched pages at them, and a page may always have had more there: an aside that begins at 1400 px. The diff
does not tell it from what was approved to go, because a build gives an element another class than the one that somebody wrote.
So the app as it was found is asked, at the widths where something of the kind is there (``graph/restyle.py``). What it did not
have there came with the change, or is the approved thing under another name. What it had is known by its key, because that is
the build the list was made from: on the list it was to go, and else it is the app's own and is said in one line.

Whether it is that build has to be seen. A build folder or a database that no snapshot holds stays as the change left it, and the
attempt was compared with itself. So a page has to show again what was approved on it of the kind that is asked about, at a
usual width and under its exact name (``to_show`` and ``shows``), before anything it has at another width is called the app's
own. That shows that the old look is back, and not that nothing of the change is left: decision 0008 says what that misses.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from contexer.contract.restyle import Item
from contexer.look.compare import (
    _IN_DISGUISE,
    _OF_THE_COMPONENT,
    _STATE_OF,
    Contrast,
    _all_broken,
    _broken_said,
    _each,
    _every_thing,
    _generated,
    _Had,
    _Judged,
    _Key,
    _left_of,
    _merged,
    _paired,
    _places,
    _Seen,
    _slop_said,
    says_which_one,
    seen_whole,
    the_same_one,
    unread_at,
)
from contexer.look.models import BROKEN, DRIFT, Finding, Look, Looks
from contexer.look.strays import RULE_OF, by_what_was, strayed, values_of

# Phones, large phones and small tablets, tablets and small laptops, and the screens on a desk.
RANGES = ((320, 480), (481, 800), (801, 1300), (1301, 2560))
# What people hold in their hands, in CSS px. Half of the draws are one of these: a page is right at a width nobody has, and
# wrong at one a million people have, only when somebody meant it to be. Never surely one: then this would be the list to hide from.
DEVICES = (320, 360, 375, 390, 393, 412, 414, 430, 600, 744, 768, 800, 820, 1024, 1280, 1366, 1440, 1536, 1920, 2560)
A_DEVICE = 0.5
CHANCE: random.Random = random.SystemRandom()  # nothing the coding agent can compute; a test puts one with a seed here


def draw(known: Iterable[int]) -> list[int]:
    """One width by chance in each of ``RANGES``, and none of ``known``."""
    taken = set(known)
    drawn = []
    for low, high in RANGES:
        devices = [width for width in DEVICES if low <= width <= high and width not in taken]
        drawn.append(CHANCE.choice(devices if devices and CHANCE.random() < A_DEVICE else [w for w in range(low, high + 1) if w not in taken]))
    return drawn


_Shown = set[tuple[object, ...]]  # (rule, state, key) of an element, (property, value, page) of a value


def to_show(approved: Sequence[Item], path: str, before: Looks) -> dict[int, _Shown]:
    """What a page showed of the list as it opened, before the change: all of it, at the fewest usual widths that show it. {} for nothing."""
    opened = before.model_copy(update={"looks": [look for look in before.looks if look.as_opened]})
    here = [item for item in approved if item.path == path]
    shown: dict[int, _Shown] = {}
    for s in _Had(here, opened).to_go:
        shown.setdefault(s.place.page.width, set()).add((s.rule, s.when, s.key))
    for (prop, value, where), width in strayed(opened).items():
        if where == path and any(item.rule == RULE_OF[prop] for item in here):
            shown.setdefault(width, set()).add((prop, value, where))
    left, fewest = {one for those in shown.values() for one in those}, {}
    while left:
        width = max(shown, key=lambda width: len(shown[width] & left))
        fewest[width] = shown[width]
        left -= shown[width]
    return fewest


def shows(seen: Looks, path: str, asked: Mapping[int, _Shown]) -> bool:
    """Whether the page has all of ``asked`` (``to_show``) at those widths, under the exact names it had."""
    for width, those in asked.items():
        looks = Looks(looks=[look for look in seen.looks if look.path == path and any(page.width == width for page in look.pages)])
        if not those <= {*((s.rule, s.when, s.key) for s in _every_thing(_places(looks))), *values_of(looks)}:
            return False
    return True


def not_judged(seen: Looks, path: str, asked: Mapping[int, _Shown]) -> bool:
    """Whether the page may have one of ``asked`` that it did not show: a pale text that nobody could judge this time."""
    pages = [(page, asked.get(page.width, ())) for look in seen.looks if look.path == path for page in look.pages]
    return any(one[0] == "low-contrast" and isinstance(one[-1], _Key) and _Judged(page).was(one[-1]) is False for page, those in pages for one in those)


@dataclass
class Compared:
    """What the pages of an approved list have at the widths that were drawn, of the rules and pages it names."""

    there: list[tuple[Item, Finding]] = field(default_factory=list)  # the approved thing, or one that came with the change
    unsure: list[tuple[Item, Finding]] = field(default_factory=list)  # that or the app's own: the untouched page was not seen there, or does not tell
    own: list[Finding] = field(default_factory=list)  # the untouched page had it there too, and it is not on the list
    ask: dict[int, list[str]] = field(default_factory=dict)  # by width: the pages to see untouched before anybody can say
    about: dict[str, list[str]] = field(default_factory=dict)  # by page: the rules of the things it is asked about
    unread: list[tuple[Item, list[int]]] = field(default_factory=list)  # texts nobody could judge there now, and at which widths


def compared(approved: Sequence[Item], now: Looks, then: Looks, *, before: Looks, known: Sequence[Item] = (), named: Look | None = None) -> Compared:
    """``now``: the pages after the change at these widths. ``then``: the untouched ones there, as far as somebody saw them.
    ``before``: the look the list was made from, at the usual widths. ``known``: what is still there at those, and not asked
    after again. ``named``: as in ``compare.py: still_there``.

    Not asked after: the sizes of texts, because one that grows with the screen has another at every width; and the same kind of
    thing on a page the list does not name. What is broken for want of room is not asked after below the range that holds the
    narrowest width the project measures: an app with ``widths = [1280]`` says that it is not made for a phone.
    """
    return _At(approved, now, then, before, named).compared([item for item in approved if item not in known])


class _At:
    def __init__(self, approved: Sequence[Item], now: Looks, then: Looks, before: Looks, named: Look | None) -> None:
        self.now, self.then, self.before, self.named = now, then, before, named
        self.had, self.exactly = _Had(approved, before), {(item.rule, item.path, item.when) for item in approved}
        self.on_the_list = {(rule, path) for rule, path, _ in self.exactly}
        self.contrast_then = Contrast(then.looks)
        self.places = places = _places(now)
        self.here, self.there_then = _every_thing(places), _every_thing(_places(then))
        # Of what is only said: what a person would have been asked about. One tile is no pattern.
        self.worth_a_word = {(s.rule, s.place.at, s.key) for s in (*_all_broken(places), *_generated(places))}
        self.found = Compared()

    def compared(self, asked: Sequence[Item]) -> Compared:
        strays = [{(f.rule, f.path): f for f in found} for found in by_what_was(self.now, self.before, self.then, named=self.named)]
        own: dict[tuple[str, str], list[_Seen]] = {}
        for item in asked:
            at = item.rule, item.path
            if item.rule in DRIFT:
                there, unsure = self._stray(*(of.get(at) if item.rule != RULE_OF["size"] else None for of in strays))
            else:
                its, maybe, own[at] = self._things(item)
                there, unsure = _left_of(item, its, self.exactly), _left_of(item, maybe, self.exactly)
            if there is not None:
                self.found.there.append((item, there))
            elif unsure is not None:
                self.found.unsure.append((item, unsure))
            if unread := self._unread(item):
                self.found.unread.append((item, unread))
        for (rule, _), things in own.items():
            self.found.own += _merged(things, _broken_said if rule in BROKEN else _slop_said)
        return self.found

    def _unread(self, item: Item) -> list[int]:
        """The widths where no opening of the page showed whether this text can be read."""
        here: dict[int, list[bool]] = {}
        for place in self.places:
            if place.look.path == item.path:
                here.setdefault(place.page.width, []).append(unread_at(item, place, self.had, at_any_width=True))
        return sorted(width for width, unread in here.items() if all(unread))

    def _stray(self, left: Finding | None, had: Finding | None, new: Finding | None) -> tuple[Finding | None, Finding | None]:
        """The values of one kind on one page: what is still there, and what may be."""
        self.found.own += [had] if had is not None else []
        if left is not None or new is None:
            return left, None
        not_seen = [width for width in new.widths if self._untouched(new.path, width) is None]
        self._ask(new.path, new.rule, not_seen)
        return (None, new) if not_seen else (new, None)

    def _things(self, item: Item) -> tuple[list[_Seen], list[_Seen], list[_Seen]]:
        """What is there of ``item`` or painted over, what may be that, and what the app has of its own."""
        rules = [item.rule]
        for rule in _IN_DISGUISE.get(item.rule, ()):
            # As at the usual widths: it is asked after itself, or a violet button is how the app's buttons are.
            if (rule, item.path) not in self.on_the_list and not (rule == "purple-accent" and self.had.anywhere(rule)):
                rules.append(rule)
        least = _least_width(self.before.widths) if item.rule in BROKEN and item.rule not in _OF_THE_COMPONENT else 0
        places: dict[tuple[tuple[int, int, str], str], list[_Seen]] = {}
        for thing in self.here:
            if thing.rule in rules and thing.place.look.path == item.path and thing.state == _STATE_OF.get(item.when, "") and thing.place.page.width >= least:
                places.setdefault((thing.place.at, thing.when), []).append(thing)
        kept = {rule: _each(self.had.kept(rule, item.path)) for rule in rules}
        its: list[_Seen] = []
        maybe: list[_Seen] = []
        own: list[_Seen] = []
        for ((_, width, _), when), things in places.items():
            if all(count <= kept[rule][key] for (rule, key), count in Counter((s.rule, s.key) for s in things).items()):
                continue  # what a person kept there is theirs
            untouched = self._untouched(item.path, width, when)
            if untouched is None:
                self._ask(item.path, item.rule, [width])
                for s in things:
                    if s.key in kept[s.rule]:
                        continue
                    # The approved element under the very name it had is no riddle, whoever can be asked.
                    (its if says_which_one(s.key) and self.had.is_to_go(item.rule, item.path, s.key) else maybe).append(s)
                continue
            # A text that stood there before and that nobody could judge may have been as pale: the change did not bring it.
            things = [s for s in things if self.had.is_to_go(s.rule, item.path, s.key) or not self.contrast_then.in_doubt(s)]
            then = [s for s in self.there_then if s.place.look is untouched and s.rule in rules and s.when == when]
            brought, either, the_apps = self._told_apart(item, rules, things, then)
            its += brought
            maybe += [s for s in either if s.key not in kept[s.rule]]
            own += [s for s in the_apps if s.rule == item.rule and s.key not in kept[s.rule] and (s.rule, s.place.at, s.key) in self.worth_a_word]
        its.sort(key=lambda s: rules.index(s.rule))
        maybe.sort(key=lambda s: rules.index(s.rule))
        return its, maybe, own

    def _told_apart(self, item: Item, rules: Sequence[str], now: Sequence[_Seen], then: Sequence[_Seen]) -> tuple[list[_Seen], list[_Seen], list[_Seen]]:
        """Of ``now``, at one place: what the change left or brought, what may be that, and what the untouched page (``then``) had of its own."""
        listed = [s for s in self.had.to_go if s.rule in rules and s.place.look.path == item.path]
        to_go = _each(listed)
        # A script or a style can give the approved one another name at this width, in the untouched app as well. What a person kept
        # was beside it under its own.
        kept = {s.key for rule in rules for s in self.had.kept(rule, item.path)}
        missing = list((to_go - Counter(s.key for s in then)).elements())
        others = [s.key for s in then if s.key not in to_go and s.key not in kept]
        renamed = {key for key in others if any(the_same_one(key, other) for other in missing)}
        nameless = {others[n] for n in _paired(others, missing)} - renamed
        # A mark that several have, such as being a <div> with no name, is met by the approved one first: in doubt it was to go.
        then = sorted(then, key=lambda s: (s.key not in to_go, s.key not in renamed, s.key not in nameless))
        # Two that nothing tells apart: as many as the page had there beyond those of the list are its own. With fewer left than
        # it had, only one in colours that no listed one had is that for certain.
        had = Counter(s.key for s in then if s.key in to_go)
        spare = had - to_go
        looks_like_it = {(s.key, s.text) for s in listed}
        its_colours = {(s.key, s.text) for s in then} - looks_like_it
        partners = {n: then[m] for n, m in _paired([s.key for s in now], [s.key for s in then]).items()}
        left = Counter(partner.key for partner in partners.values())
        brought: list[_Seen] = []
        either: list[_Seen] = []
        own: list[_Seen] = []
        for n, thing in sorted(enumerate(now), key=lambda one: (one[1].key, one[1].text) in looks_like_it):
            partner = partners.get(n)
            if partner is None or partner.key in renamed:
                its = brought
            elif partner.key in nameless:
                its = either
            elif partner.key in to_go:
                certain = left[partner.key] == had[partner.key] or (thing.key, thing.text) in its_colours
                its = brought if spare[partner.key] <= 0 else own if certain else either
                spare[partner.key] -= 1
            else:
                # One that had another of these looks and has the approved one now got it from the change.
                its = own if thing.rule != item.rule or partner.rule == item.rule else brought
            its.append(thing)
        return brought, either, own

    def _untouched(self, path: str, width: int, when: str = "") -> Look | None:
        """The page as it was found, seen whole at this width and in this state: only then it did not have what is not there."""
        looks = (look for look in reversed(self.then.looks) if look.path == path and not look.missing)
        return next((look for look in looks if seen_whole(look, [width], when)), None)

    def _ask(self, path: str, rule: str, widths: Iterable[int]) -> None:
        for width in widths:
            pages, rules = self.found.ask.setdefault(width, []), self.found.about.setdefault(path, [])
            pages += [path] if path not in pages else []
            rules += [rule] if rule not in rules else []


def _least_width(widths: Sequence[int]) -> int:
    narrowest = min(widths, default=0)
    return next((low for low, high in RANGES if low <= narrowest <= high), narrowest)
