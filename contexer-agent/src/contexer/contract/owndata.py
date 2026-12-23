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
- ``neutral_names``: a name the check typed that is held so gets a neutral tag in place of the word, by code, before
  anybody sees the draft. No model is asked: what a check types is what it tests, and an answer that changed it
  could make a check weaker in ways code cannot see (a quantity, an address, a name the page already has).
- ``order_flags``: an order by text that puts an item the check leaves alone before one it acts on, under a goal
  that says what is acted on comes first.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from contexer.contract.filters import acted_on, alike_words
from contexer.verification.checks import Check, Expectation, Locator, holds, order_problem, whole_words

HELD_BY_NAME = "the item's own name holds"
NEUTRAL = 'start what the check types with a short tag that shares no word with the goal, such as "q7 alpha"'
ORDER_AGAINST_GOAL = "the goal puts what is acted on first"
ORDER_ASK = (
    "no correct app can pass this order. Make two items, act on the one that sorts first in the alphabet and leave the "
    "other alone, so that ascending order is what the goal asks for; add them so that they are not in that order before the step. "
    "Keep this order expectation as it is, and press the same control"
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


# A goal that says what is acted on goes before the rest: "first", "before the others", "move to the top". Not every
# "before" or "top" is a place in the list: "ask before archiving", "shows a counter at the top".
_FIRST = re.compile(
    r"\bfirst\b|\b(?:before|above)\s+(?:(?:all|every\w*)\b|(?:the\s+|all\s+)*(?:others?|rest|remaining|un\w+ed)\b)"
    r"|\b(?:mov|go|com|jump|ris|ros|float|stay|list|kept|pin|shown|displayed|placed)\w*\s+(?:\w+\s+){0,2}(?:to|at|on)\s+(?:the\s+)?(?:very\s+)?top\b",
    re.IGNORECASE,
)
_NOT_FIRST = re.compile(r"\b(?:not|never|no longer|last|bottom|instead of|rather than)\b|n['’]t\b", re.IGNORECASE)
# A goal that speaks of an order of its own in any way ("in order of name", "keep the order they had", "listed by
# name", "A–Z") may want what the check wants: nothing is said then.
_SORTED_BY = re.compile(
    r"\balphabet\w*|\b(?:ascending|descending)\b|\ba\s*(?:-|–|—|to)\s*z\b|\b(?:sort|order|arrang|rank)\w*"
    r"|\bby\s+(?:\w+\s+){0,2}(?:name|title|author|date|time|day|age|priority|number|size|price|rating)s?\b",
    re.IGNORECASE,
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
        if _FIRST.search(sentence) and not _NOT_FIRST.search(sentence) and alike_words(control, about):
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


def keeps_the_order(old: Check, new: Check, goal: str) -> bool:
    """Whether ``new`` still proves the order ``old`` was flagged for: the same expectation, over an item the same
    control was pressed in and one that was left alone."""
    for expectation, _flag in order_flags(old, goal):
        role = expectation.target.role if expectation.target is not None else None
        controls = {control for scope, control in acted_on(old) if scope.role == role and _puts_first(goal, control)}
        pressed = [scope for scope, control in acted_on(new) if scope.role == role and scope.name and control in controls]
        if expectation not in new.expect or not any(_left_alone(new, scope, pressed) for scope in pressed):
            return False
    return True


# The keys of a check whose words are the language's or the page's code, never a name the check made up.
_NOT_DATA = frozenset({"action", "kind", "role", "css", "test_id", "attribute", "property", "by", "direction", "data"})
# Where a value is compared or typed: a part of a name there means something of its own.
_VALUES = frozenset({"value", "equals", "contains", "matches"})
_TAGS = tuple(f"{letter}{number}" for number in range(1, 10) for letter in "qkzx")
_PLAIN_WORD = re.compile(r"(?=.*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*", re.IGNORECASE)
_MAX_WORD = 60
# In a pattern: what may match a name without saying it.
_LOOSE = re.compile(r"\[|\{|\\[DdSsWw]")


def neutral_names(goal: str, drafts: Sequence[tuple[str, str, Check]], seen: str | None = None, *, keep: Collection[str] = ()) -> list[tuple[str, str, Check]]:
    """``drafts`` with a neutral tag for each word of a typed name that holds what the check looks for in that item (#321).

    "pin-shows-pinned Al" is "q1 Al" wherever it stands in the check, and nothing else is changed. The tag is
    chosen here: nothing in the drafts, the goal or the page (``seen``) has it. A check whose name cannot be
    changed without a doubt is left as it is, with its flag; so is one of ``keep``.
    """
    kept = list(drafts)
    for position, (check_id, description, check) in enumerate(kept):
        if check_id in keep:
            continue
        taken = "\n".join([goal, seen or "", *(other.model_dump_json() for _id, _d, other in kept)]).casefold()
        free = [tag for tag in _TAGS if tag not in taken]
        kept[position] = (check_id, description, _neutral(check_id, check, goal, seen or "", free))
    return kept


def _neutral(check_id: str, check: Check, goal: str, seen: str, free: Sequence[str]) -> Check:
    """``check`` with neutral names, or ``check`` itself where that is not sure to leave it the same check."""
    held = [own for own in held_by_own_name(check, goal) if own.typed]
    if not held or any(e.kind == "order" for e in check.expect):  # another first letter is another place in the order
        return check
    words: dict[str, None] = {}  # each word that holds what is looked for, in the order they stand
    names: dict[str, list[str]] = {}
    for own in held:
        target = own.expectation.target
        scope = own.expectation.within or (target.within if target is not None else None)
        if target is None or scope is None:
            continue
        item = _folded(scope.name or scope.text or "")
        for value in _typed(check):
            if not holds(target, value) or _folded(value) not in item:
                continue
            found = [word for word in value.split() if holds(target, word)]
            known = _folded(value) in _folded(goal) or _folded(value) in _folded(seen)  # not a name this check made up
            if not found or known or _folded(value) == _folded(target.name or target.text or "") or not all(_is_plain(word) for word in found):
                return check
            words.update(dict.fromkeys(found))
            names.setdefault(value, []).extend(word for word in found if word not in names.get(value, []))
    slugs = {word for word in words if word.count("-") >= 2 or ("-" in word and word.casefold() == check_id.casefold())}
    if not words or any(len(name.split()) < 2 and name not in slugs for name in names):
        return check
    while len(free) >= len(words):
        tags = dict(zip(words, free, strict=False))
        free = free[len(words) :]
        renamed = {name: " ".join(tags[word] if word in found else word for word in name.split()) for name, found in names.items()}
        # A slug is nobody's word but the check's, so it is replaced wherever it stands; another word only as part of its name.
        swaps = {word: tags[word] for word in slugs} | {name: now for name, now in renamed.items() if not slugs.issuperset(names[name])}
        new = _swapped(check, swaps)
        if _same_check(check, new, words, slugs, renamed):
            return new if not [own for own in held_by_own_name(new, goal) if own.typed] else check
    return check


def _is_plain(word: str) -> bool:
    """Whether another word can stand for this one: letters, digits and dashes, not an address, a number or a pattern."""
    return len(word) <= _MAX_WORD and _PLAIN_WORD.fullmatch(word) is not None


def _swapped(check: Check, swaps: dict[str, str]) -> Check:
    """``check`` with each name of ``swaps`` replaced where it stands whole; in a pattern also as it is escaped there."""
    ways = {**{re.escape(was): re.escape(now) for was, now in swaps.items()}, **swaps}
    names = "|".join(re.escape(was) for was in sorted(ways, key=len, reverse=True))
    whole = re.compile(rf"(?<![\w-])(?:{names})(?![\w-])")

    def put(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: item if key in _NOT_DATA else put(item) for key, item in value.items()}
        if isinstance(value, list):
            return [put(item) for item in value]
        return whole.sub(lambda found: ways[found.group()], value) if isinstance(value, str) else value

    return Check.model_validate(put(check.model_dump(mode="json", by_alias=True, exclude_none=True)))


def _strings(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _strings(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, key)
    elif isinstance(value, str) and key not in ("action", "kind", "role", "by", "direction"):
        yield key, value


def _same_check(old: Check, new: Check, words: Collection[str], slugs: Collection[str], names: dict[str, str]) -> bool:
    """Whether ``new`` asks of the app what ``old`` asks: no part of an old name is left, and no new one is found by anything else."""
    was_said = _strings(old.model_dump(mode="json", exclude_none=True))
    for (key, before), (_key, said) in zip(was_said, _strings(new.model_dump(mode="json", exclude_none=True)), strict=True):
        flat = _folded(said)
        for word in words:
            if word in slugs and (word.casefold() in flat or re.escape(word).casefold() in flat):
                return False
            in_a_name = len(flat.split()) > 1 and any(flat in _folded(name) or _folded(name) in flat for name in names)
            if word not in slugs and (key in _VALUES or in_a_name) and whole_words(word).search(said) is not None:
                return False
        for was, now in names.items():
            if key == "matches":
                if _LOOSE.search(said) is not None or bool(re.search(before, was)) != bool(re.search(said, now)):
                    return False
            elif flat and flat in _folded(now) and flat not in _folded(was) and flat != _folded(now):
                return False
    return True
