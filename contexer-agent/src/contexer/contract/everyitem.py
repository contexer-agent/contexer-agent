"""A check that changes one item of a list and expects what it typed in every one (#343).

Seen live in the first drafts for two apps: "Tablets left" of one article is set to 12, and "12 left" is expected in each article. A count
taken ``within`` something holds only when it holds in every element of that kind, so a right app passes it while the list has one item and fails it with two.

It is flagged, and goes back to the drafting model once: the count has to be taken in the one item that was changed, by its name. It does
not stop ``--yes``: with one item on the page the check is right, and how many there are code often cannot tell.

Nothing is said where every item may have it: two items are acted in, a filter or a search left those that say it, a press or the goal is about
all of them, or the page has no second item. Nor of what a check presses and does not type: "after Done each card says Done" may be so by itself.
"""

from __future__ import annotations

import re

from contexer.contract.gone import outline, page_after, was_read_whole
from contexer.verification.checks import Check, Expectation, Locator, whole_words
from contexer.verification.under import ITEM_ROLES

EVERY_ITEM = "is expected in every one of them, and this check types it into one only, so a right app fails this as soon as there is a second one"
SAY_WHICH_ITEM = (
    'A count with "within" is taken in every element that matches. Name the one item that is changed, by its role and the name it has on the page, in the '
    '"within" of the steps in it and of this count: {"role": "listitem", "name": "<the item\'s name>"}. Change nothing else'
)
_FINDS = re.compile(r"\b(?:search|filter|find|show only|look ?up)", re.IGNORECASE)
_ALL = re.compile(r"\b(?:all|every|each|everyone|everything|everywhere)\b", re.IGNORECASE)
_CHANGES_ALL = re.compile(r"\b(?:chang|appl|updat|set|sync|shar|renam)\w*\b[^.!?\n]{0,60}\b(?:all|every|everywhere)\b", re.IGNORECASE)
# A test id or a selector that is called after one of many. "profile-form" is one of a page.
_ONE_OF_MANY = re.compile(r"(?<![a-z])(?:item|row|entry|record|listitem|li|tr|article)(?![a-z])", re.IGNORECASE)
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3})")


def in_every_item(check: Check, seen: str | None = None, goal: str = "") -> list[Expectation]:
    """The counts of ``check`` that want in each item what its steps typed into one."""
    return [] if _CHANGES_ALL.search(goal) else [e for e in check.expect if e.within is not None and _typed_into_one(check, e, e.within, seen)]


def every_item_flags(check: Check, seen: str | None = None, goal: str = "") -> list[str]:
    return [f'"{e.describe()}" {EVERY_ITEM}' for e in in_every_item(check, seen, goal)]


def with_the_item(old: Check, answered: Check, seen: str | None = None, goal: str = "") -> Check:
    """``old`` with the one item named, in its steps and in such a count, as ``answered`` says it; else ``old``. Nothing else of ``answered`` is taken.

    The item is the one the steps of ``old`` name, when they do. Its name does not hold what was typed: the count would hold by the name alone.
    """
    wrong = in_every_item(old, seen, goal)
    items = [e.within for e in answered.expect if e.within is not None and e.within.role in ITEM_ROLES and e.within.name]
    if not wrong or not items:
        return old
    item, every = items[0], [e.within for e in wrong]
    named = [w for w in _places(old) if w.name and any(_same_kind(w, one) for one in every if one is not None)]
    page = page_after(old.steps, seen)
    if any(w.bare() != item.bare() for w in named) or (was_read_whole(page) and not any(whole_words(item.name or "").search(line) for line in page.split("\n"))):
        return old
    if any(whole_words(value).search(_plain(item.name)) for value in _typed(old, every[0])):
        return old

    def inside(target: Locator | None) -> Locator | None:
        return target.model_copy(update={"within": item}) if target is not None and target.within in every else target

    steps = [step.model_copy(update={"target": inside(step.target)}) for step in old.steps]
    expect = [e.model_copy(update={"target": inside(e.target), "before": inside(e.before), "within": item if e in wrong else e.within}) for e in old.expect]
    right = old.model_copy(update={"steps": steps, "expect": expect})
    return right if steps == answered.steps and all(now in answered.expect for now, was in zip(expect, old.expect, strict=True) if was in wrong) else old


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


def _places(check: Check) -> list[Locator]:
    return [step.target.within for step in check.steps if step.target is not None and step.target.within is not None]


def _same_kind(one: Locator | None, other: Locator | None) -> bool:
    return one is not None and other is not None and (one.role, one.test_id, one.css) == (other.role, other.test_id, other.css)


def _plain(text: str | None) -> str:
    return _THOUSANDS.sub("", " ".join((text or "").split())).casefold()
