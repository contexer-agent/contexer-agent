"""What is wrong with a check by its own lines, with no page and no other check read (#609, #610).

Both seen live in one draft. A check expected the button "Reopen" in an entry to be visible and to be there at most 0 times: the
second line should have named the other button. And "the resolved entry is hidden" was written as at least 0 of its text, which
every page meets, so an app whose filter does nothing for it passed.

Both are flagged. Not said to be impossible, so ``--yes`` goes on: the lines of a check are looked at one after the other, and both can
hold of something that is there for a moment (``kinds.py``). Only the count goes back to the model (``sendback.py``). Which of two lines
was meant, code cannot tell of an answer: one that keeps the wrong line fails a right app, and no flag would be left.
"""

from __future__ import annotations

from itertools import combinations

from contexer.verification.checks import Check, Expectation, Locator

BOTH = "are expected by this one check, and cannot both be so unless it is there only for a moment"
EVERY_PAGE = "is met by any number of them, none or many, so it does not say whether there is one"
SAY_NONE = 'When it has to be gone, give "max": 0 in place of "min": 0. Otherwise leave the line as it is: a person reads it'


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


def says_gone_instead(line: Expectation, old: Check, new: Check) -> bool:
    """Whether ``line`` is a count of ``old`` that any number meets, and ``new`` says of the same element that it is gone.

    Nothing else is taken in its place: "at most 99", or "at most 1" of what has to be hidden, would only take the flag away.
    """
    if not (line.kind == "count" and line.min == 0 and line.max is None) or _what(line) is None:
        return False
    return any(_what(e) == _what(line) and (e.kind == "hidden" or (e.kind == "count" and e.max == 0)) for e in new.expect if e not in old.expect)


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
    kinds = {one.kind, other.kind}
    if "count" in kinds and len(kinds) > 1 and one.target is not None and (one.target.text or ("hidden" in kinds and not one.target.role)):
        return False  # a text is counted otherwise than it is seen (verification/runner.py: _counted), and what is hidden is counted too
    ranges = [_how_many(e) for e in (one, other)]
    if ranges[0] is None or ranges[1] is None:
        return False
    return max(ranges[0][0], ranges[1][0]) > min(ranges[0][1], ranges[1][1])


def _how_many(expectation: Expectation) -> tuple[float, float] | None:
    """Between how many and how many ``expectation`` wants to be there."""
    if expectation.kind == "count":
        return expectation.min or 0, float("inf") if expectation.max is None else expectation.max
    return {"visible": (1, float("inf")), "hidden": (0, 0)}.get(expectation.kind)
