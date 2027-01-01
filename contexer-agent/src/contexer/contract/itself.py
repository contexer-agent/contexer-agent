"""What is wrong with a check by its own lines, with no page and no other check read (#609, #610).

Both seen live in one draft. A check expected the button "Reopen" in an entry to be visible and to be there at most 0 times: the
second line should have named the other button. And "the resolved entry is hidden" was written as at least 0 of its text, which
every page meets, so an app whose filter does nothing for it passed.

Flagged, and sent back once (``sendback.py``). Not said to be impossible, so ``--yes`` goes on: the lines of a check are looked at one
after the other, and both can hold of something that is there for a moment (``kinds.py``).
"""

from __future__ import annotations

from itertools import combinations

from contexer.verification.checks import Check, Expectation, Locator

BOTH = "are expected by this one check, and cannot both be so unless it is there only for a moment"
EVERY_PAGE = "is so on every page, so this one expectation proves nothing"
SAY_WHICH = (
    "One of the two names the wrong thing or says the opposite of what was meant. Keep the one the goal asks for, and put in place of "
    "the other what was meant: the element that has to be gone, or there, instead. Change no other line"
)
SAY_HOW_MANY = 'When it has to be gone, give "max": 0 in place of "min": 0. Otherwise say how many there may be at most, with "max"'


def opposed_lines(check: Check) -> list[tuple[Expectation, Expectation]]:
    """Each two expectations of ``check`` about one element in one place that no page meets at once."""
    return [(one, other) for one, other in combinations(check.expect, 2) if _what(one) is not None and _what(one) == _what(other) and _never_both(one, other)]


def on_every_page(check: Check) -> list[Expectation]:
    """The counts of ``check`` that any number meets."""
    return [e for e in check.expect if e.kind == "count" and e.min == 0 and e.max is None]


def itself_flags(check: Check) -> list[str]:
    """A flag for each of them."""
    return [f'"{one.describe()}" and "{other.describe()}" {BOTH}' for one, other in opposed_lines(check)] + [
        f'"{e.describe()}" {EVERY_PAGE}' for e in on_every_page(check)
    ]


def lines_at_fault(check: Check) -> list[Expectation]:
    """The expectations an answer may change."""
    return [e for pair in opposed_lines(check) for e in pair] + on_every_page(check)


def put_right(old: Check, new: Check) -> bool:
    """Whether ``new`` says something in place of each line of ``old`` that is at fault, and not less: of two opposed lines one is
    there and another line is new, and a count that says nothing is about the same element, with how many at most."""
    if itself_flags(new):
        return False
    added = [e for e in new.expect if e not in old.expect and e.target is not None]
    for one, other in opposed_lines(old):
        kept = [e for e in (one, other) if e in new.expect]
        place = _place(one)
        instead = [e for e in added if _place(e) == place and _what(e) != _what(one)]
        if len(kept) != 1 or not instead:
            return False
    return all(any(_what(e) == _what(line) and (e.kind == "hidden" or e.max is not None) for e in added) for line in on_every_page(old))


def _place(expectation: Expectation) -> Locator | None:
    """What the element is looked for in, which a count says beside its target and the other kinds in it."""
    return expectation.within or (expectation.target.within if expectation.target is not None else None)


def _what(expectation: Expectation) -> tuple[Locator, Locator | None] | None:
    """The element ``expectation`` is about and its place. None for one called exactly that, which a longer name beside it is not."""
    if expectation.target is None or expectation.exactly:
        return None
    return expectation.target.model_copy(update={"within": None}), _place(expectation)


def _never_both(one: Expectation, other: Expectation) -> bool:
    if {one.kind, other.kind} == {"checked", "unchecked"}:
        return True
    if "count" in (one.kind, other.kind) and one.kind != other.kind and one.target is not None and one.target.text:
        return False  # a text is counted otherwise than it is seen (verification/runner.py: _counted)
    ranges = [_how_many(e) for e in (one, other)]
    if ranges[0] is None or ranges[1] is None:
        return False
    return max(ranges[0][0], ranges[1][0]) > min(ranges[0][1], ranges[1][1])


def _how_many(expectation: Expectation) -> tuple[float, float] | None:
    """Between how many and how many ``expectation`` wants to be there."""
    if expectation.kind == "count":
        return expectation.min or 0, float("inf") if expectation.max is None else expectation.max
    return {"visible": (1, float("inf")), "hidden": (0, 0)}.get(expectation.kind)
