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
- ``neutral_names``: a slug the check made up that is held so gets a neutral tag in its place, by code, before
  anybody sees the draft. No model is asked: what a check types is what it tests, and an answer that changed it
  could make a check weaker in ways code cannot see (a quantity, an address, a name the page already has). For the
  same reason a plain word is never changed, and nothing is where the goal or the check may read the name itself.
- ``order_flags``: an order by text that puts an item the check leaves alone before one it acts on, under a goal
  that says what is acted on comes first; and one the items already have as they are added, which proves nothing.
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
ORDER_ALREADY = "the items are added in that order"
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


def order_already_flags(check: Check, goal: str) -> list[str]:
    """An order the items have before anything is done to them: a list that puts new items last passes with a control that does nothing."""
    found: list[str] = []
    for expectation in check.expect:
        target = expectation.target
        if expectation.kind != "order" or expectation.by != "text" or expectation.attribute or target is None or target.role is None:
            continue
        acted = [(scope, control) for scope, control in acted_on(check) if scope.role == target.role and scope.name and _puts_first(goal, control)]
        for scope, control in acted[:1]:
            fills = [step for step in check.steps if step.action == "fill" and (step.value or "").strip()]
            heads = [step.target for step in fills if _starts(scope.name or "", step.value or "")]
            added = [step.value or "" for step in fills if step.target in heads]
            against = any(flagged is expectation for flagged, _flag in order_flags(check, goal))
            if len(added) > 1 and not against and not order_problem(added, "text", expectation.direction or "ascending"):
                found.append(
                    f'"{expectation.describe()}": {ORDER_ALREADY} ("{added[0]}" first), so where new items go last this passes '
                    f'even if "{control}" moves nothing; add them the other way round'
                )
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
    control was pressed in and one that it adds and leaves alone."""
    for expectation, _flag in order_flags(old, goal):
        role = expectation.target.role if expectation.target is not None else None
        controls = {control for scope, control in acted_on(old) if scope.role == role and _puts_first(goal, control)}
        pressed = [scope for scope, control in acted_on(new) if scope.role == role and scope.name and control in controls]
        # The one left alone is typed by the check: one that is only named may not be on the page.
        left = [name for scope in pressed for name in _left_alone(new, scope, pressed) if any(_starts(name, value) for value in _typed(new))]
        if expectation not in new.expect or not left:
            return False
    return True


# Free tags, short ones first: more than a project has contracts for.
_TAGS = tuple(f"{letter}{number}" for number in range(1, 100) for letter in "qkzx")
_SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", re.IGNORECASE)
_MAX_SLUG = 60
# A goal that reads what is typed: its length, its letters, a search, an order, a duplicate, a rule for it. Another
# name could then be another case. A word too many here costs a flag; one too few could change what a check proves.
_READS_A_NAME = re.compile(
    r"\b(?:length|long\w*|short\w*|character\w*|letters?|words?|keywords?|limit\w*|maximum|minimum|truncat\w*|search\w*|find\w*|sort\w*|order\w*"
    r"|alphabet\w*|initials?|avatar\w*|duplicat\w*|unique\w*|same|already|twice|valid\w*|invalid\w*|reject\w*|refus\w*|format\w*|contain\w*"
    r"|match\w*|mention\w*|(?:start|begin|end)\w*\s+with|upper\s*case|lower\s*case|capital\w*|case|slugs?|urls?|links?|address\w*|hash\w*|tag\w*)\b",
    re.IGNORECASE,
)
# Steps whose value is an address, a file, an option or a key: never a name the check made up.
_NOT_TYPED = ("goto", "upload", "select", "request", "press")


def neutral_names(
    goal: str, drafts: Sequence[tuple[str, str, Check]], seen: str | None = None, *, keep: Collection[str] = (), taken: str = ""
) -> list[tuple[str, str, Check]]:
    """``drafts`` with a neutral tag for each slug a check made up that holds what the check looks for in that item (#321).

    "pin-shows-pinned Al" is "q1 Al" wherever it stands in the check, and nothing else is changed. The tag is
    chosen here: nothing in the drafts, the goal, the page (``seen``) or the project's other contracts (``taken``)
    has it. Only where nothing in the check or the goal could make the app treat the two names differently; any
    other check is left as it is, with its flag, and so is one of ``keep``.
    """
    kept = list(drafts)
    for position, (check_id, description, check) in enumerate(kept):
        if check_id in keep:
            continue
        used = "\n".join([goal, seen or "", taken, *(other.model_dump_json() for _id, _d, other in kept)]).casefold()
        kept[position] = (check_id, description, _neutral(check_id, check, goal, seen or "", (tag for tag in _TAGS if tag not in used)))
    return kept


def _neutral(check_id: str, check: Check, goal: str, seen: str, free: Iterator[str]) -> Check:
    """``check`` with neutral names, or ``check`` itself where another name might be another check."""
    held = [own for own in held_by_own_name(check, goal) if own.typed]
    typed = [_folded(value) for value in _typed(check)]
    if not held or _READS_A_NAME.search(goal) or len(set(typed)) < len(typed):
        return check
    slugs: dict[str, None] = {}  # in the order they stand
    looked_for: set[str] = set()
    for own in held:
        target = own.expectation.target
        if target is None:
            continue
        looked_for.add(_folded(target.name or target.text or ""))
        for value in _typed(check):
            if holds(target, value):
                slugs.update(dict.fromkeys(word for word in value.split() if holds(target, word)))
                if not any(holds(target, word) for word in value.split()):  # two words of the name hold it together
                    return check
    if not slugs or not all(_made_up(slug, check_id, f"{goal}\n{seen}") for slug in slugs):
        return check
    if any(one != other and one.casefold() in other.casefold() for one in slugs for other in slugs):
        return check  # one begins the other: that may be what the check is about
    if _said_by_the_app(check, slugs) or not all(_does_not_read_the_name(e, slugs, typed, looked_for, goal) for e in check.expect):
        return check
    # Nothing done to the item: a mark on it can only come from its name.
    if not any(step.target is not None and step.target.within is not None and _says(step.target.within, slugs) for step in check.steps):
        return check
    swaps = dict(zip(slugs, free, strict=False))
    if len(swaps) < len(slugs):
        return check
    new = _swapped(check, swaps)
    # Left in another case or as a part of a longer word, or still held: the slug is the very text that is looked for.
    left = _folded(new.model_dump_json())
    return check if any(slug.casefold() in left for slug in slugs) or any(own.typed for own in held_by_own_name(new, goal)) else new


def _made_up(word: str, check_id: str, known: str) -> bool:
    """Whether ``word`` is a slug only this check has: its own id, or three or more dashed parts. A plain word never is."""
    slug = len(word) <= _MAX_SLUG and _SLUG.fullmatch(word) is not None
    return slug and (word.count("-") >= 2 or word.casefold() == check_id.casefold()) and word.casefold() not in known.casefold()


def _says(target: Locator, slugs: Collection[str]) -> bool:
    said = f"{target.name or ''} {target.text or ''}".split()
    return any(slug in said for slug in slugs)


def _said_by_the_app(check: Check, slugs: Collection[str]) -> bool:
    """Whether a slug, or a part of one, stands where the app's own words do: an address, a file, an option, a selector, a pattern, the starting data."""
    places = [t for e in check.expect for t in (e.target, e.within)] + [step.target for step in check.steps]
    places += [t.within for t in places if t is not None]
    said = [step.value or "" for step in check.steps if step.action in _NOT_TYPED]
    said += [e.matches or "" for e in check.expect] + [check.data or ""]
    said += [text for t in places if t is not None for text in (t.css or "", t.test_id or "")]
    parts = {part for slug in slugs for part in slug.casefold().split("-")}
    return any(part in text.casefold() for text in said for part in parts) or any(_BY_PLACE.search(t.css or "") for t in places if t is not None)


# A selector that says which one by its place: another name can stand in another place.
_BY_PLACE = re.compile(r"nth|first|last|only-|[+~]", re.IGNORECASE)


def _does_not_read_the_name(expectation: Expectation, slugs: Collection[str], typed: Sequence[str], looked_for: Collection[str], goal: str) -> bool:
    """Whether ``expectation`` asks the same of the app under another name.

    It does where it holds a whole typed name, which changes with it, and where it asks how many there are of a
    role, of the text that was looked for, or in the item of a mark the goal names. An order, a number, any other
    text may be read off the name.
    """
    if expectation.kind == "no_errors":
        return True
    target = expectation.target
    scopes = [scope for scope in (expectation.within, target.within if target is not None else None) if scope is not None]
    if not all(scope.role or _says(scope, slugs) for scope in scopes):
        return False
    if expectation.kind in ("count", "visible", "hidden"):
        text = _folded(target.text or "") if target is not None else ""
        mark = any(_says(scope, slugs) for scope in scopes) and re.search(r"[^\W\d_]", text) is not None and whole_words(text).search(goal) is not None
        return target is not None and (bool(target.role) or text in {*looked_for, *typed} or mark)
    compared = [_folded(text) for text in (expectation.equals, expectation.contains) if text is not None]
    if expectation.kind == "order" or expectation.matches is not None or expectation.changed is not None or not compared:
        return False
    names = [name for name in typed if any(slug.casefold() in name.split() for slug in slugs)]
    return all(any(name in text for name in names) for text in compared)


def _swapped(check: Check, swaps: dict[str, str]) -> Check:
    """``check`` with each slug of ``swaps`` replaced where it stands whole."""
    whole = re.compile(rf"(?<![\w-])(?:{'|'.join(re.escape(was) for was in sorted(swaps, key=len, reverse=True))})(?![\w-])")

    def put(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: put(item) for key, item in value.items()}
        if isinstance(value, list):
            return [put(item) for item in value]
        return whole.sub(lambda found: swaps[found.group()], value) if isinstance(value, str) else value

    return Check.model_validate(put(check.model_dump(mode="json", by_alias=True, exclude_none=True)))
