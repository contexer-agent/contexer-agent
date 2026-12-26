"""Widths nobody could know before, and what of an approved list a page has at one: ``draw`` and ``compared``.

The widths a page is measured at stand in ``contexer.toml``, where a coding agent can read them, and a style that is right at
those three only is one line of CSS. So an attempt that passed is looked at once more at widths drawn by chance, one in each of
four ranges that join: there is no width a person uses that is left out for certain. They are drawn when that attempt is looked
at, because an app can write down how wide the window was that opened it.

So nobody saw the untouched pages at them, and a page may always have had more there: an aside that begins at 1400 px. What is
seen is held against the change only when it is the very thing that was approved to go. When the change may have made it, it is
for a person. The rest is said in one line.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from contexer.contract.restyle import Item
from contexer.look.change import Change
from contexer.look.colour import parse_hex
from contexer.look.compare import (
    _IN_DISGUISE,
    _OF_THE_COMPONENT,
    _all_broken,
    _broken_said,
    _every_thing,
    _generated,
    _Had,
    _left_of,
    _merged,
    _places,
    _Seen,
    _slop_said,
)
from contexer.look.models import BROKEN, DRIFT, Element, Finding, Look, Looks
from contexer.look.strays import RULE_OF, by_what_was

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


@dataclass
class Compared:
    """What the pages of an approved list have at the widths that were drawn, of the rules and pages it names."""

    there: list[tuple[Item, Finding]] = field(default_factory=list)  # the approved thing itself
    unsure: list[tuple[Item, Finding]] = field(default_factory=list)  # that one moved or renamed, or the app's own: the change may have made it
    beside: list[Finding] = field(default_factory=list)  # something else, and nothing in the change says that it is from there


def compared(approved: Sequence[Item], now: Looks, *, before: Looks, change: Change, named: Look | None = None) -> Compared:
    """``now``: the pages after the change at these widths. ``before``: the look the list was made from, at the usual ones.
    ``named``: as in ``compare.py: still_there``. What a person kept there is theirs, by what it is and not by how many there are.

    Not asked after: the sizes of texts, because one that grows with the screen has another at every width; and the same kind of
    thing on a page the list does not name. What is broken for want of room is not asked after below the range that holds the
    narrowest width the project measures: an app with ``widths = [1280]`` says that it is not made for a phone.
    """
    had, places, found = _Had(approved, before), _places(now), Compared()
    exactly = {(item.rule, item.path, item.when) for item in approved}
    on_the_list = {(rule, path) for rule, path, _ in exactly}
    here: dict[tuple[str, str], list[_Seen]] = {}
    for thing in _every_thing(places):
        here.setdefault((thing.rule, thing.place.look.path), []).append(thing)
    # Of what is only said: what a person would have been asked about. One tile is no pattern.
    worth_a_word = {(s.rule, s.place.at, s.key) for s in (*_all_broken(places), *_generated(places))}
    beside: dict[tuple[str, str], list[_Seen]] = {}
    strays = _strays(now, before, change, named)
    for item in approved:
        at = item.rule, item.path
        if item.rule in DRIFT:
            there, unsure, others = (of.get(at) if item.rule != RULE_OF["size"] else None for of in strays)
            found.beside += [others] if others is not None else []
        else:
            its: list[_Seen] = []
            maybe: list[_Seen] = []
            rest = beside[at] = []
            words = {thing.key.name for thing in had.to_go if (thing.rule, thing.place.look.path) == at and thing.key.name}
            least = _least_width(before.widths) if item.rule in BROKEN and item.rule not in _OF_THE_COMPONENT else 0
            for rule in (item.rule, *_IN_DISGUISE.get(item.rule, ())):
                if rule != item.rule and ((rule, item.path) in on_the_list or (rule == "purple-accent" and had.anywhere(rule))):
                    continue  # as at the usual widths: it is asked after itself, or a violet button is how the app's buttons are
                kept = {thing.key for thing in had.kept(rule, item.path)}
                for thing in here.get((rule, item.path), ()):
                    if thing.place.page.width < least or thing.key in kept:
                        continue
                    if had.is_to_go(*at, thing.key):
                        its.append(thing)
                    elif thing.key.name in words or change.may_have_made(thing.element, thing.colours):
                        maybe.append(thing)
                    elif rule == item.rule and (rule, thing.place.at, thing.key) in worth_a_word:
                        rest.append(thing)
            there, unsure = _left_of(item, its, exactly), _left_of(item, maybe, exactly)
        if there is not None:
            found.there.append((item, there))
        elif unsure is not None:
            found.unsure.append((item, unsure))
    for (rule, _), things in beside.items():
        found.beside += _merged(things, _broken_said if rule in BROKEN else _slop_said)
    return found


def _strays(now: Looks, before: Looks, change: Change, named: Look | None) -> list[dict[tuple[str, str], Finding]]:
    """The same three, of the values that stray: by rule and page."""

    def may_be_of_it(value: str, element: Element) -> bool:
        colour = parse_hex(value)
        return change.may_have_made(element, [colour] if colour else [])

    return [{(f.rule, f.path): f for f in found} for found in by_what_was(now, before, may_be_of_it, named=named)]


def _least_width(widths: Sequence[int]) -> int:
    narrowest = min(widths, default=0)
    return next((low for low, high in RANGES if low <= narrowest <= high), narrowest)
