"""What is wrong with a check by its own lines, with no page and no other check read (#609, #610, #607).

Both seen live in one draft. A check expected the button "Reopen" in an entry to be visible and to be there at most 0 times: the
second line should have named the other button. And "the resolved entry is hidden" was written as at least 0 of its text, which
every page meets, so an app whose filter does nothing for it passed.

Both are flagged. Not said to be impossible, so ``--yes`` goes on: the lines of a check are looked at one after the other, and both can
hold of something that is there for a moment (``kinds.py``). Only the count goes back to the model (``sendback.py``). Which of two lines
was meant, code cannot tell of an answer: one that keeps the wrong line fails a right app, and no flag would be left.

The third expects a style, a text or a value to have changed in a check that only opens a page (#607). ``changed`` compares with what
the page says before the first step that acts on it. There is none, so the start page with its new bold letters was compared with
itself, and a run sent code that was right back until its attempts were used up. It goes back to the model, which has to say the value
itself. Some pages do change by themselves: a clock, an animation, what is still loading. So nothing is said where the goal or the check
speaks of such a thing. A text or a value can also come from a server after the page was opened, with no word of it in the goal, and then
such a check passes. So only for a style ``--yes`` stops when it is still there (``kinds.py``), and not where the check waits.

What comes back must not prove less. A value that ordinary pages meet ("0", ".+") is not taken, nor a text that the page shows already or
that code cannot look up. And nothing is asked where the goal or the check names a control or an action: the check forgot its step.
What code cannot tell is a value the page has now: "400" for letters that should be bold.
"""

from __future__ import annotations

import re
from itertools import combinations

from contexer.contract.gone import was_read_whole
from contexer.verification.checks import Check, Expectation, Locator, whole_words

BOTH = "are expected by this one check, and cannot both be so unless it is there only for a moment"
EVERY_PAGE = "is met by any number of them, none or many, so it does not say whether there is one"
SAY_NONE = 'When it has to be gone, give "max": 0 in place of "min": 0. Otherwise leave the line as it is: a person reads it'

NEVER_CHANGES = (
    "compares with what the page says before the first step that acts on it, and no step of this check clicks, types or presses anything, "
    "so it passes only when the page changes by itself or shows this later"
)
SAY_THE_VALUE = (
    'Say the value itself in place of "changed", with the same kind and target. For a style, what the browser computes: '
    '{"kind": "css", "target": {"text": "<the text>"}, "property": "font-size", "equals": "72px"}, or "matches" where more than one value is '
    'right, as "^([6-9]00|bold)$" for bold. For a text or a field, what it has to say that the page does not say yet, with "equals" or "contains". A value that any page has proves nothing'
)
_COMPARED = ("css", "text", "value")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
# What goes on without a step: the goal or the check says so in one of these words.
_BY_ITSELF = re.compile(
    r"\b(?:clocks?|stopwatch(?:es)?|timers?|count(?:s|ing)?[- ]?(?:down|up)|countdowns?|tick(?:s|ing)?|seconds?|milliseconds?|ms|minutes?|live|real[- ]?time"
    r"|auto\w*|(?:by|updates?|refresh(?:es)?) itself|on (?:its|their) own|animat\w*|transitions?|fad(?:e|es|ing)|blink\w*|puls(?:e|es|ing|ating)|flash\w*"
    r"|rotat\w*|spin(?:s|ning|ner)?|slid(?:e|es|ing)|slide ?shows?|carousels?|marquees?|loading|refresh\w*|poll(?:s|ing)?|stream\w*|progress\w*"
    r"|typewriter|periodic\w*|continuous\w*)\b",
    re.IGNORECASE,
)

# What a person does, and what it is done with: a check that only opens the page forgot it.
_ACTS = re.compile(
    r"\b(?:click|press|tap(?:s|ped|ping)?\b|hover|focus|toggl|switch|button|typ(?:e|es|ed|ing)\b|enter(?:s|ed|ing)?\b|select|choos|pick|check(?:s|ed|ing)?\b|checkbox|drag"
    r"|submit|keyboard|shortcut|links?\b|menu|slider|dropdown|expand|collaps|clos(?:e|es|ed|ing)\b|sav(?:e|es|ed|ing)\b|delet|remov)",
    re.IGNORECASE,
)
# Values of ordinary pages. What one of them meets says nothing of this one.
_ORDINARY = ("a", "0", "400", "normal", "rgb(0, 0, 0)", "0px", "16px", "rgb(255, 255, 255)", "none", "block")


def names_an_action(said: str) -> bool:
    return _ACTS.search(said) is not None


def never_changes(check: Check, said: str) -> list[Expectation]:
    """The expectations of ``check`` that something changed, when it only opens pages. ``said``: the goal and what the check is said to prove."""
    if any(step.action not in ("goto", "wait") for step in check.steps) or _BY_ITSELF.search(said):
        return []
    return [e for e in check.expect if e.kind in _COMPARED and e.changed]


def never_changes_flags(check: Check, said: str) -> list[str]:
    return [f'"{e.describe()}" {NEVER_CHANGES}' for e in never_changes(check, said)]


def surely_never_changes(check: Check, said: str) -> list[str]:
    """Those flags where ``--yes`` stops: of a style. A text may come later, and a check that waits may wait for what changes by itself."""
    styles = check.model_copy(update={"expect": [e for e in check.expect if e.kind == "css"]})
    return [] if any(step.action == "wait" for step in check.steps) else never_changes_flags(styles, said)


def says_the_value(line: Expectation, old: Check, new: Check, seen: str | None) -> bool:
    """Whether ``new`` says what the element of ``line`` has to read where ``old`` said that it changes: a value that says something."""

    def about(e: Expectation) -> tuple[object, ...]:
        return e.kind, e.target, e.css_property

    return any(about(e) == about(line) and e.changed is None and _says_something(e, seen) for e in new.expect if e not in old.expect)


def _says_something(expectation: Expectation, seen: str | None) -> bool:
    """Whether the value is none that an empty text, an ordinary one or, for a text and a field, the page in ``seen`` meets. No, where the page is not known."""
    if expectation.compare("") or (expectation.contains is not None and len(expectation.contains.strip()) < 2):
        return False
    if expectation.equals is None and any(expectation.compare(value) for value in _ORDINARY):
        return False
    if expectation.kind == "css":
        return True
    if not was_read_whole(seen):
        return False
    shown = [part for line in (seen or "").splitlines() for part in (line.strip(), line.partition(": ")[2].strip(), *_QUOTED.findall(line))]
    wanted = expectation.equals or expectation.contains
    return not any(expectation.compare(part) or (wanted and whole_words(wanted).search(part)) for part in shown)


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
