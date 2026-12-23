"""Checks whose own data decides them, whatever the app does (#321, #322).

Seen in two live runs. A check names what it adds after itself ("pin-entry-shows-pinned-state Alice") and then
counts a word of that name inside the item: "exactly 1 × text Pinned". The badge is one and the name is the
second, so no correct page passes; with "at least 1" the name alone passes. And a check for "pinned entries come
first" pinned Beta and Gamma, left Alpha alone and expected ascending order, which puts Alpha first.

Each repair turn spent on such a check changes code that was right. Two rules, read from the check and the goal:

- ``held_by_own_name``: a ``count``, ``visible`` or ``hidden`` read inside an item whose name holds the text, or
  the role's name, that is looked for. What holds what is asked of ``checks.py: holds``, the replay's own rule.
  A flag says what it depends on: a text is counted where the page shows the item's name as text, a role only
  where another such element is labelled with that name. Whether that is so is seen during the replay
  (``ExpectationOutcome.by_own_name``), and only then does a run stop repairing for it (``crew/checkfacts.py``).
- ``order_flags``: an order by text that puts an item the check leaves alone before one it acts on, under a goal
  that says what is acted on comes first.

``renamed`` is how the round of ``sendback.py`` tells the same check with other data from another check.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from contexer.contract.filters import acted_on, alike_words
from contexer.verification.checks import Check, Expectation, Locator, holds, order_problem, whole_words

HELD_BY_NAME = "the item's own name holds"
NEUTRAL = 'start what the check types with a short tag that shares no word with the goal, such as "q7 alpha"'
RENAME_ASK = (
    'keep the check and change only the text the check types: start each name with a short tag that shares no word with the goal, '
    'a letter and a digit no other check uses ("q7 alpha", "q7 beta"), and write the new name everywhere the old one stands'
)
ORDER_AGAINST_GOAL = "the goal puts what is acted on first"
ORDER_ASK = (
    "no correct app can pass this order. Make two items, act on the one that sorts first in the alphabet and leave the "
    "other alone, so that ascending order is what the goal asks for; add them so that they are not in that order before the step"
)


@dataclass(frozen=True)
class OwnName:
    """One expectation the item's own name answers."""

    expectation: Expectation
    flag: str
    # With an upper limit it cannot pass (where the flag says); without one it cannot fail.
    impossible: bool
    # The part of the name that answers it is text this check typed: another tag mends it.
    typed: bool


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def _typed(check: Check) -> list[str]:
    return [step.value or "" for step in check.steps if step.action == "fill" and (step.value or "").strip()]


def _limits(expectation: Expectation) -> tuple[int, int | None] | None:
    """The least and the most an expectation allows, for the three kinds that ask how many there are."""
    if expectation.kind == "count":
        return expectation.min or 0, expectation.max
    return {"visible": (1, None), "hidden": (0, 0)}.get(expectation.kind)


def _is_what_it_typed(said: str, item: str, typed: Sequence[str], goal: str) -> bool:
    """Whether ``said`` is the item's own text, asked for on purpose: "the entry that was added shows its name".

    All of the name or of what was typed; or words of the name as they were typed, that the goal does not use.
    "Pinned" is not such a word of "pin-shows-pinned Al".
    """
    if _folded(said) in (_folded(item), *map(_folded, typed)):
        return True
    as_typed = re.search(rf"(?<!\S){re.escape(' '.join(said.split()))}(?!\S)", " ".join(item.split())) is not None
    return as_typed and whole_words(said).search(goal) is None


def held_by_own_name(check: Check, goal: str = "") -> list[OwnName]:
    """The expectations of ``check`` that read inside an item whose own name holds what they look for."""
    typed = _typed(check)
    found: list[OwnName] = []
    for expectation in check.expect:
        target, limits = expectation.target, _limits(expectation)
        scope = expectation.within or (target.within if target is not None else None)
        if target is None or limits is None or scope is None:
            continue
        said, item = target.text or target.name or "", scope.name or scope.text or ""
        least, most = limits
        # Two or more allowed: whoever wrote it may have counted the name.
        if not said or not item or not holds(target, item) or (most is None and least > 1) or (most is not None and most > 1):
            continue
        if not (expectation.kind == "count" and most == 0) and _is_what_it_typed(said, item, typed, goal):
            continue
        own = any(holds(target, value) and _folded(value) in _folded(item) for value in typed)
        found.append(OwnName(expectation, _own_name_flag(expectation, target, said, item, own), most is not None, own))
    return found


def own_name_flags(found: Sequence[OwnName]) -> list[str]:
    """One line for each thing looked for, however many expectations of the check look for it: one other tag answers them all."""
    first: dict[tuple[str, bool], list[str]] = {}
    for held in found:
        target = held.expectation.target
        first.setdefault((target.alone() if target is not None else "", held.impossible), []).append(held.flag)
    return [flags[0] + (f" (and {len(flags) - 1} more like it in this check)" if len(flags) > 1 else "") for flags in first.values()]


def _own_name_flag(expectation: Expectation, target: Locator, said: str, item: str, own: bool) -> str:
    short = item if len(item) <= 60 else item[:60].rstrip() + "…"
    begins = f'"{expectation.describe()}": {HELD_BY_NAME} "{said}"'
    impossible = expectation.kind == "hidden" or expectation.max is not None
    if target.role:
        where = f'if another {target.role} in the item is labelled with that name ("Delete {short}"), it'
        begins += " as a word"
    else:
        where = "where the page shows that name as text, the name"
    there = " while the item is there" if expectation.kind == "hidden" else ""
    claim = f"{where} is counted too and no correct app passes this{there}" if impossible else f"{where} is enough, and this passes with or without the mark"
    return f"{begins}: {claim}; {NEUTRAL if own else 'read an item whose name does not hold it'}"


# A goal that says what is acted on goes before the rest, and one that asks for an order of its own.
_FIRST = re.compile(r"\b(first|before|top)\b", re.IGNORECASE)
_SORTED_BY = re.compile(
    r"\balphabet\w*|\b(?:ascending|descending)\b|\ba\s*(?:-|–|to)\s*z\b|\b(?:sort\w*|order(?:s|ed)?|arrange\w*)\s+(?:\w+\s+){0,3}by\b", re.IGNORECASE
)
_SAID_AGAIN = re.compile(r"\b(it|they|them|these|those|ones)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def _puts_first(goal: str, control: str) -> bool:
    """Whether a sentence of ``goal`` says that what ``control`` was pressed on comes first: "pinned entries are listed before the others"."""
    if _SORTED_BY.search(goal):
        return False
    before = ""
    for sentence in _SENTENCE.split(goal):
        about = f"{before} {sentence}" if _SAID_AGAIN.search(sentence) else sentence
        if _FIRST.search(sentence) and alike_words(control, about):
            return True
        before = sentence
    return False


def order_flags(check: Check, goal: str) -> list[tuple[Expectation, str]]:
    """An order by text no correct app shows: it wants an item left alone before one the goal puts first (#322).

    Read only where the order is over the items themselves (the role the steps act inside), because only then is
    what is compared the text that begins with the item's name.
    """
    acted = [(scope, control) for scope, control in acted_on(check) if scope.role and scope.name and _puts_first(goal, control)]
    found: list[tuple[Expectation, str]] = []
    for expectation in check.expect:
        target = expectation.target
        if expectation.kind != "order" or expectation.by != "text" or expectation.attribute or target is None or target.role is None:
            continue
        first = [scope for scope, _control in acted if scope.role == target.role]
        for scope in first:
            left = next((name for name in _left_alone(check, scope, first) if _wanted_before(name, scope.name or "", expectation)), None)
            if left is not None:
                found.append(
                    (
                        expectation,
                        f'"{expectation.describe()}" wants "{left}" before "{scope.name}", but the steps act on the second and leave '
                        f"the first alone, and {ORDER_AGAINST_GOAL}: no correct app passes this; act on the item that sorts first instead",
                    )
                )
                break
    return found


def _wanted_before(left: str, acted: str, expectation: Expectation) -> bool:
    """Whether the order puts ``left`` before ``acted``, compared as the replay compares them."""
    direction = expectation.direction or "ascending"
    return not order_problem([left, acted], "text", direction) and bool(order_problem([acted, left], "text", direction))


def _left_alone(check: Check, scope: Locator, acted: Sequence[Locator]) -> list[str]:
    """The other items of the check nothing was done to: named in it, or typed into the field that gave ``scope`` the start of its name."""
    names = [scope.name or "" for scope in acted]
    places = [t for e in check.expect for t in (e.target, e.within, e.target.within if e.target is not None else None)]
    places += [step.target.within for step in check.steps if step.target is not None]
    found = [t.name for t in places if t is not None and t.role == scope.role and t.name and t.name not in names]
    fills = [step for step in check.steps if step.action == "fill" and (step.value or "").strip()]
    heads = [step.target for step in fills if _starts(scope.name or "", step.value or "")]
    found += [step.value or "" for step in fills if step.target in heads and not any(_starts(name, step.value or "") for name in names)]
    return list(dict.fromkeys(found))


def _starts(name: str, typed: str) -> bool:
    return f"{_folded(name)} ".startswith(f"{_folded(typed)} ")


def renamed(old: Check, new: Check) -> Check:
    """``old`` with what it types replaced, everywhere it stands, by what ``new`` types in the same steps.

    ``old`` itself when the two do not have the same steps to type in: then ``new`` is another check, and is
    compared as one.
    """
    if len(old.steps) != len(new.steps) or [s.action for s in old.steps] != [s.action for s in new.steps]:
        return old
    swaps: dict[str, str] = {}
    for was, now in zip(old.steps, new.steps, strict=True):
        if was.action == "fill" and (was.value or "").strip() and (now.value or "").strip() and was.target == now.target:
            if swaps.setdefault(was.value or "", now.value or "") != now.value:
                return old  # one name became two
    if len(set(swaps.values())) != len(swaps) or all(was == now for was, now in swaps.items()):
        return old
    words = "|".join(re.escape(was) for was in sorted(swaps, key=len, reverse=True))
    whole = re.compile(rf"(?<![\w-])(?:{words})(?![\w-])")

    def put(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: item if key in _NOT_DATA else put(item) for key, item in value.items()}
        if isinstance(value, list):
            return [put(item) for item in value]
        return whole.sub(lambda m: swaps[m.group()], value) if isinstance(value, str) else value

    return Check.model_validate(put(old.model_dump(mode="json", by_alias=True, exclude_none=True)))


# The keys of a check whose words are the language's or the page's code, never a name the check made up.
_NOT_DATA = frozenset({"action", "kind", "role", "css", "test_id", "attribute", "property", "by", "direction", "data"})
