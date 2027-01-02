"""A check that changes one item of a list and expects what it typed in every one (#343).

Seen live in the first drafts for two apps: "Tablets left" of one article is set to 12, and "12 left" is expected in each article. A count
taken ``within`` something holds only when it holds in every element of that kind, so a right app passes it while the list has one item and fails it with two.

It is flagged for the person, and nothing more. It does not go back to the drafting model: whether a value is one item's or everyone's is
for the goal to say, in any words ("the discount is global"), and a check that came back counted in the one item would pass an app that
shows it nowhere else. Nor does it stop ``--yes``: with one item on the page the check is right, and how many there are code often cannot tell.

Nothing is said where every item may have it: two items are acted in, a filter or a search left those that say it, a press or the goal is about
all of them, or the page has no second item. Nor of what a check presses and does not type: "after Done each card says Done" may be so by itself.
"""

from __future__ import annotations

import re

from contexer.contract.gone import outline, page_after, was_read_whole
from contexer.verification.checks import Check, Expectation, Locator, whole_words
from contexer.verification.under import ITEM_ROLES

EVERY_ITEM = "is expected in every one of them, and this check types it into one only: unless the goal wants it in all, a right app fails this as soon as there is a second one"
_FINDS = re.compile(r"\b(?:search|filter|find|show only|look ?up)", re.IGNORECASE)
_ALL = re.compile(r"\b(?:all|every|each|everyone|everything|everywhere)\b", re.IGNORECASE)
# A goal that wants it in more than the one: "Changing one renames all", "shows on all cards", "the discount is global", "the others too".
_CHANGES_ALL = re.compile(
    r"\b(?:chang|appl|updat|set|sync|shar|renam|show|appear|display|ha[sd]\b|have\b|get|see|reach|carr|giv|add|put|mark|spread|cop(?:y|ie)|go(?:es)?\b)\w*\b[^.!?\n]{0,60}\b(?:all|every)\b"
    r"|\b(?:show|appear|display)\w*\s+(?:up\s+)?(?:on|in|for)\s+each\b"
    r"|\b(?:whole|entire|others?|too|as well|same|shar(?:e|es|ed|ing)|global\w*|both|every(?:where|one|body)|site-?wide|in common|at once)\b",
    re.IGNORECASE,
)
# A test id or a selector that is called after one of many. "profile-form" is one of a page.
_ONE_OF_MANY = re.compile(r"(?<![a-z])(?:item|row|entry|record|listitem|li|tr|article)(?![a-z])", re.IGNORECASE)
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3})")


def in_every_item(check: Check, seen: str | None = None, goal: str = "") -> list[Expectation]:
    """The counts of ``check`` that want in each item what its steps typed into one."""
    return [] if _CHANGES_ALL.search(goal) else [e for e in check.expect if e.within is not None and _typed_into_one(check, e, e.within, seen)]


def every_item_flags(check: Check, seen: str | None = None, goal: str = "") -> list[str]:
    return [f'"{e.describe()}" {EVERY_ITEM}' for e in in_every_item(check, seen, goal)]


def _typed_into_one(check: Check, expectation: Expectation, every: Locator, seen: str | None) -> bool:
    if expectation.kind != "count" or not expectation.min or every.name or expectation.target is None or not _may_be_many(check, every, seen):
        return False
    said = _plain(expectation.target.text or expectation.target.name)
    return any(whole_words(value).search(said) for value in _typed(check, every))


def _typed(check: Check, every: Locator | None) -> list[str]:
    """What ``check`` types once it is in an item of the kind ``every``, when that is one item and nothing says that it goes into all."""
    acted = [(at, step.target.within) for at, step in enumerate(check.steps) if step.target is not None and _same_kind(step.target.within, every)]
    if every is None or not acted or len({place.name for _at, place in acted if place is not None}) > 1:
        return []
    typed: list[str] = []
    for at, step in enumerate(check.steps):
        called = " ".join(str(part) for part in (step.target.name, step.target.label, step.target.placeholder, step.target.text, step.target.test_id) if part) if step.target else ""
        if step.action in ("fill", "select"):
            if _FINDS.search(called) or (step.target is not None and step.target.role == "searchbox"):
                return []
            if at >= acted[0][0] and _plain(step.value):
                typed.append(_plain(step.value))
        elif step.action in ("click", "check") and _ALL.search(called):
            return []
    return typed


def _may_be_many(check: Check, every: Locator, seen: str | None) -> bool:
    """Whether there can be a second element of the kind ``every``: no, when the page was read whole and has one at most, also after the check added its own."""
    page = page_after(check.steps, seen)
    if every.role:
        if every.role not in ITEM_ROLES:
            return False
        there = len(outline(page, every.role))
    elif every.test_id:
        there = page.count(f'[data-testid="{every.test_id}"]')
    else:
        there = -1
    if there < 0 or not was_read_whole(page):
        return bool(every.role) or there > 1 or _ONE_OF_MANY.search(every.test_id or every.css or "") is not None
    first = next(at for at, step in enumerate(check.steps) if step.target is not None and _same_kind(step.target.within, every)) if _acts_in(check, every) else 0
    adds = any(step.action == "fill" for step in check.steps[:first])
    return there + adds > 1


def _acts_in(check: Check, every: Locator) -> bool:
    return any(step.target is not None and _same_kind(step.target.within, every) for step in check.steps)


def _same_kind(one: Locator | None, other: Locator | None) -> bool:
    return one is not None and other is not None and (one.role, one.test_id, one.css) == (other.role, other.test_id, other.css)


def _plain(text: str | None) -> str:
    return _THOUSANDS.sub("", " ".join((text or "").split())).casefold()
