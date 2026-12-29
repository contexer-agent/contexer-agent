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
  It is only flagged: a person changes the name. Another name can be another case to the app (a filter that is typed
  a part of it, initials, a length, a duplicate), so neither code nor a model puts one in its place.
- ``order_flags``: an order by text that puts an item the check leaves alone before one it acts on, under a goal
  that says what is acted on comes first.
- ``order_already_flags``: one the items may have as they are added, in a list that puts new items last or in one that puts
  them first (#367). It proves nothing there. Two checks that add them in opposite ways, each ordering only the items it
  added, prove it for both.

An order that names two items, one ``before`` the other (#579), is read by the same two rules and needs no alphabet: of three
items the one added in the middle is before both of the others in neither kind of list. ``undecided_orders``: one of two
items that have no mark, or none any more, which only says where the app puts new ones.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.contract.filters import AS_ADDED, acted_on, pressed_again, pressed_beside_items, says_state, taken_back
from contexer.verification.checks import Check, Expectation, Locator, holds, order_problem, whole_words

HELD_BY_NAME = "the item's own name holds"
NO_APP_PASSES = "is counted too and no correct app passes this"
NEUTRAL = 'start what the check types with a short tag that shares no word with the goal, such as "q7k3v alpha"'
ORDER_AGAINST_GOAL = "the goal puts what is acted on first"
ORDER_ALREADY = "the items may be in that order before the step"
ORDER_UNSAID = "the goal does not say where those go"
ORDER_LEFT_OUT = (
    "Leave this order out. That it was taken back is what the item then says: expect the control that does it to be in the item again, or the "
    'one that takes it back to be gone from it, each with "within" the item'
)
ORDER_OF_OTHERS = "Leave this order out, or expect the item that was acted on before each of the two"
ORDER_ASK = (
    "no correct app can pass this order. Add three items, act on the one added second with the same control, and leave the other two "
    'alone. In place of this order expect it before each of them, in two expectations: {"kind": "order", "target": <the one acted on>, '
    '"before": <one of the others>}. How the names sort says nothing then, and no list has it before both by itself'
)
# What settles an order that may be there already.
MIDDLE_OF_THREE = (
    "to settle it, add a third item, act on the one added in the middle, and expect it before each of the other two: "
    '{"kind": "order", "target": <that one>, "before": <another>}'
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
    claim = f"{where} {NO_APP_PASSES}{there}" if impossible else f"{where} is enough, and this passes with or without the mark"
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
_SAID_AGAIN = re.compile(r"\b(it|they|them|these|those)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_CLAUSE = re.compile(r"[,:]\s+|\s+(?=followed by\b)")


def _puts_first(goal: str, control: str) -> bool:
    """Whether a sentence of ``goal`` says that what ``control`` was pressed on comes first: "pinned entries are listed before the others".

    What comes first is read from the words before "first", in the same part of the sentence, or from those after it where
    there are none. "Open tasks are shown first, then the completed ones" puts what nothing was done to first.
    """
    if _SORTED_BY.search(goal):
        return False
    before = ""
    for sentence in _SENTENCE.split(goal):
        if not _NOT_FIRST.search(sentence):
            for clause in _CLAUSE.split(sentence):
                first = _FIRST.search(clause)
                if first is not None:
                    about = clause[: first.end()] if clause[: first.start()].strip() else clause
                    about = f"{before} {about}" if _SAID_AGAIN.search(clause) else about
                    if not AS_ADDED.search(about) and says_state(control, about, goal):
                        return True
                before = f"{before} {clause}"
        before = sentence
    return False


def order_flags(check: Check, goal: str) -> list[tuple[Expectation, str]]:
    """An order by text no correct app shows: it wants an item left alone before one the goal puts first (#322).

    Read only where the order is over the items themselves (the role the steps act inside), because only then is
    what is compared the text that begins with the item's name. One with ``before`` says which two it means.
    """
    if pressed_again(check):
        return []
    acted = [(scope, control) for scope, control in acted_on(check) if scope.role and scope.name and _puts_first(goal, control)]
    found: list[tuple[Expectation, str]] = []
    for expectation in check.expect:
        target = expectation.target
        if target is not None and expectation.before is not None:
            second = _acted_as(expectation.before, acted)
            if second is not None and _acted_as(target, acted) is None and _an_item(check, target, second[0]):
                found.append((expectation, _against_the_goal(expectation, _called(target), _called(expectation.before))))
            continue
        if expectation.kind != "order" or expectation.by != "text" or expectation.attribute or target is None or target.role is None:
            continue
        first = [scope for scope, _control in acted if scope.role == target.role]
        for scope in first:
            left = next((name for name in _left_alone(check, scope, first) if _wanted_before(name, scope.name or "", expectation)), None)
            if left is not None:
                found.append((expectation, _against_the_goal(expectation, left, scope.name or "")))
                break
    return found


def _against_the_goal(expectation: Expectation, left: str, acted: str) -> str:
    return (
        f'"{expectation.describe()}" wants "{left}" before "{acted}", but the steps act on the second and leave '
        f"the first alone, and {ORDER_AGAINST_GOAL}: no correct app passes this unless that was done to the first one before; "
        "expect the item acted on before the others instead"
    )


def _called(item: Locator) -> str:
    return item.name or item.text or ""


def _acted_as(item: Locator, acted: Sequence[tuple[Locator, str]]) -> tuple[Locator, str] | None:
    """The one of ``acted`` (an element a control was pressed in, and that control) that ``item`` names; None when it names none."""
    said = _called(item)
    alike = [(scope, control) for scope, control in acted if said and item.role in (None, scope.role)]
    same = [one for one in alike if _folded(one[0].name or "") == _folded(said)]
    return next(iter(same or [one for one in alike if _starts(one[0].name or "", said) or _starts(said, one[0].name or "")]), None)


def _typed_at(check: Check, item: Locator) -> int | None:
    """The step that types the name of ``item``: all of it before the start of it, for a search may be given the tag alone."""
    said, found = _called(item), None
    for at, step in enumerate(check.steps):
        typed = (step.value or "").strip()
        if step.action != "fill" or not typed or not said or not (_starts(said, typed) or _starts(typed, said)):
            continue
        fits = (_folded(typed) == _folded(said), _starts(said, typed), len(typed))
        if found is None or fits > found[0]:
            found = fits, at
    return found[1] if found is not None else None


def _an_item(check: Check, item: Locator, scope: Locator) -> bool:
    """Whether ``item`` is one of the list ``scope`` is in, as far as the check says. "Above the heading" is another place."""
    return item.role == scope.role or _typed_at(check, item) is not None


def _newer(check: Check, goal: str) -> dict[str, list[tuple[Expectation, bool | None]]]:
    """The control a goal puts items first with -> each expectation of ``check`` that has one it was pressed in ``before`` one left
    alone, and whether the first of the two is the newer. An item no step types was there before those that are typed. None:
    that cannot be told."""
    acted = [(scope, control) for scope, control in acted_on(check) if scope.name and _puts_first(goal, control)]
    found: dict[str, list[tuple[Expectation, bool | None]]] = {}
    for expectation in check.expect:
        first, second = expectation.target, expectation.before
        moved = _acted_as(first, acted) if first is not None else None
        if first is None or second is None or moved is None or _acted_as(second, acted) is not None:
            continue
        one, other = _typed_at(check, first), _typed_at(check, second)
        known = _an_item(check, second, moved[0]) and (one, other) != (None, None)
        newer = (-1 if one is None else one) > (-1 if other is None else other)
        found.setdefault(moved[1], []).append((expectation, newer if known else None))
    return found


def _added(check: Check, scope: Locator) -> list[str]:
    """What ``check`` types into the field that gave ``scope`` the start of its name: how the items it adds begin, in that order."""
    fills = [step for step in check.steps if step.action == "fill" and (step.value or "").strip()]
    heads = [step.target for step in fills if _starts(scope.name or "", step.value or "")]
    return [step.value or "" for step in fills if step.target in heads]


def _holds_unmoved(check: Check, goal: str) -> dict[str, tuple[Expectation, list[str], bool]]:
    """The control a goal puts items first with -> the order ``check`` expects of them, the items it adds, and whether that
    order is there before the press in a list that puts new items first (True) or last (False).

    With two items it always is in one of the two, and which one an app has is not known from the check (#367). The order may
    be over a test id or css too, as in the check seen live: what such an element reads is not known, and the flag says so.
    """
    found: dict[str, tuple[Expectation, list[str], bool]] = {}
    for expectation in check.expect:
        target = expectation.target
        if expectation.kind != "order" or expectation.by != "text" or expectation.attribute or target is None:
            continue
        if not (target.role or target.test_id or target.css):
            continue  # a text or a label is that of one element, and has a flag of its own (lint.py)
        acted = [(scope, control) for scope, control in acted_on(check) if scope.name and _puts_first(goal, control)]
        acted = [(scope, control) for scope, control in acted if target.role is None or scope.role == target.role]
        for scope, control in acted[:1]:
            added = _added(check, scope)
            if len(added) < 2 or any(_wanted_before(name, scope.name or "", expectation) for name in _left_alone(check, scope, [s for s, _c in acted])):
                continue
            direction = expectation.direction or "ascending"
            for new_first, shown in ((False, added), (True, added[::-1])):
                if not order_problem(shown, "text", direction):
                    found.setdefault(control, (expectation, added, new_first))
    return found


def _only_its_own(order: Expectation, added: Sequence[str], check: Check, beside: Sequence[Check]) -> bool:
    """Whether ``order`` is over the items ``check`` adds and no other check of the contract types: all of them have its name."""
    tag = order.target.name if order.target is not None and order.target.role else None
    if not tag or not all(_folded(tag) in _folded(name) for name in added):
        return False
    return not any(_folded(tag) in _folded(typed) for other in beside if other is not check for typed in _typed(other))


def _but_for_its_names(check: Check, order: Expectation, added: Sequence[str]) -> tuple[object, ...]:
    """What ``check`` begins with and does, without the names of its items and its tag: the same in two that differ in nothing else."""
    names = [*added, (order.target.name if order.target is not None else None) or added[0]]
    own = re.compile("|".join(rf"(?<!\w){re.escape(name)}(?!\w)" for name in sorted(names, key=len, reverse=True)), re.IGNORECASE)
    return check.data, check.login, *(own.sub("#", step.model_dump_json(exclude_none=True)) for step in check.steps)


def order_already_flags(check: Check, goal: str, beside: Sequence[Check] = ()) -> list[str]:
    """An order the items may have before anything is done to them: such a check passes with a control that does nothing (#322, #367).

    Not said of a check that has an item acted on ``before`` an older one and one ``before`` a newer one (#579): a list with the
    newest first fails the one, and a list with the newest last the other. Nor when one of ``beside``, the other checks of the
    contract, does the same and adds the items the other way round: a list that is not sorted then fails one of the two,
    whichever end it puts new items at. Each has to order only its own items: in an app that keeps its rows a right one fails
    when the order is over what the other added too.
    """
    if pressed_again(check):
        return []
    found: list[str] = []
    named = _newer(check, goal)
    settled = {control for control, told in named.items() if {True, False} <= {newer for _e, newer in told}}
    for control, told in named.items():
        if control in settled or any(newer is None for _e, newer in told):
            continue
        (expectation, newer), more = told[0], len(told) - 1
        one, other = (_called(item) for item in (expectation.target, expectation.before) if item is not None)
        found.append(
            f'"{expectation.describe()}": {ORDER_ALREADY}. "{one}" is added {"after" if newer else "before"} "{other}", so where new items go '
            f'{"first" if newer else "last"} this passes even if "{control}" moves nothing'
            f"{f' (and {more} more like it in this check)' if more else ''}; {MIDDLE_OF_THREE}"
        )
    for control, (expectation, added, new_first) in _holds_unmoved(check, goal).items():
        if control in settled or any(_settles(check, other, control, goal, beside) for other in beside if other is not check):
            continue
        reads = "" if expectation.target is not None and expectation.target.role else ", if what it reads begins with that name"
        found.append(
            f'"{expectation.describe()}": {ORDER_ALREADY}. "{added[0]}" is added first, so where new items go {"first" if new_first else "last"} '
            f'this passes even if "{control}" moves nothing{reads}; {MIDDLE_OF_THREE}'
        )
    return found


def _settles(check: Check, other: Check, control: str, goal: str, beside: Sequence[Check]) -> bool:
    """Whether ``other`` is ``check`` with its items added the other way round, and each of the two orders only its own."""
    one, two = _holds_unmoved(check, goal).get(control), _holds_unmoved(other, goal).get(control)
    if one is None or two is None or one[2] is two[2]:
        return False
    alike = _but_for_its_names(check, one[0], one[1]) == _but_for_its_names(other, two[0], two[1])
    return alike and _only_its_own(one[0], one[1], check, beside) and _only_its_own(two[0], two[1], other, beside)


# A goal that says where a new item goes, or what is newest, decides the order of two that have no mark.
_NEW_ONES = re.compile(r"\b(?:new\w*|latest|recent\w*|old(?:er|est)|added|created)\b", re.IGNORECASE)


def undecided_orders(check: Check, goal: str) -> list[tuple[Expectation, str, str]]:
    """An order of two items that have no mark when it is read, with its flag and what the model is asked for (#579).

    "Unpinning puts it after the others": so it does where new items go first, and a right app that puts them last fails. So
    with two that nothing was done to: "the others stay as they were". Not said where the goal has an order of its own, nor of
    an item something else was done to, nor of two untouched ones after a press that may have moved them.
    """
    if _SORTED_BY.search(goal) or _NEW_ONES.search(goal) or pressed_again(check):
        return []
    acted, back = acted_on(check), taken_back(check)
    found: list[tuple[Expectation, str, str]] = []
    for expectation in check.expect:
        first, second = expectation.target, expectation.before
        if first is None or second is None or _acted_as(first, acted) or _acted_as(second, acted):
            continue
        undone = _acted_as(second, back) or _acted_as(first, back)
        if undone is None and (first.role != second.role or pressed_beside_items(check)):
            continue
        beside = undone[0] if undone is not None else first
        if not all(_acted_as(item, back) or (_an_item(check, item, beside) and not _named_in_a_step(check, item)) for item in (first, second)):
            continue
        one, other = _typed_at(check, first), _typed_at(check, second)
        if (one, other) != (None, None):
            fails = "last" if (-1 if one is None else one) > (-1 if other is None else other) else "first"
            why = f'"{undone[1]}" takes back what was done to "{undone[0].name}"' if undone is not None else "nothing is done to either"
            flag = f'"{expectation.describe()}": {why}, so this is the order new items have, and {ORDER_UNSAID}: a right app that puts new items {fails} fails'
            found.append((expectation, flag, ORDER_LEFT_OUT if undone is not None else ORDER_OF_OTHERS))
    return found


def _named_in_a_step(check: Check, item: Locator) -> bool:
    """Whether a step that types nothing names ``item``: something may have been done to it."""
    said = _folded(_called(item))
    targets = [step.target for step in check.steps if step.action != "fill" and step.target is not None]
    return any(said in _folded(_called(at)) for target in targets for at in (target, target.within) if at is not None)


def _wanted_before(left: str, acted: str, expectation: Expectation) -> bool:
    """Whether the order puts ``left`` before ``acted``, compared as the replay compares them."""
    direction = expectation.direction or "ascending"
    return not order_problem([left, acted], "text", direction) and bool(order_problem([acted, left], "text", direction))


def _left_alone(check: Check, scope: Locator, acted: Sequence[Locator]) -> list[str]:
    """The other items of the check nothing was done to: named in it, or typed into the field that gave ``scope`` the start of its name.

    A name that an item acted on holds too, as the tag "q7" of an order over the check's own items, is no other item.
    """
    names = [scope.name or "" for scope in acted]
    places = [t for e in check.expect for t in (e.target, e.before, e.within)]
    places += [t.within for t in places if t is not None]
    places += [step.target.within for step in check.steps if step.target is not None]
    found = [t.name for t in places if t is not None and t.role == scope.role and t.name]
    found = [name for name in found if not any(_folded(name) in _folded(held) for held in names)]
    found += [typed for typed in _added(check, scope) if not any(_starts(name, typed) for name in names)]
    return list(dict.fromkeys(found))


def _starts(name: str, typed: str) -> bool:
    return f"{_folded(name)} ".startswith(f"{_folded(typed)} ")


def keeps_the_order(old: Check, new: Check, goal: str) -> bool:
    """Whether ``new`` still proves the order ``old`` was flagged for: an item the same control was pressed in is expected
    ``before`` one that the check adds and leaves alone, or the same order by text is, over two such items."""
    for expectation, _flag in order_flags(old, goal):
        role = expectation.target.role if expectation.target is not None and expectation.before is None else None
        controls = {control for scope, control in acted_on(old) if role in (None, scope.role) and _puts_first(goal, control)}
        pressed = [scope for scope, control in acted_on(new) if role in (None, scope.role) and scope.name and control in controls]
        # The one left alone is typed by the check: one that is only named may not be on the page.
        if _puts_before(new, pressed):
            continue
        left = [name for scope in pressed for name in _left_alone(new, scope, pressed) if any(_starts(name, value) for value in _typed(new))]
        if expectation.before is not None or expectation not in new.expect or not left:
            return False
    return True


def _puts_before(check: Check, pressed: Sequence[Locator]) -> bool:
    """Whether ``check`` expects one of ``pressed`` before an item that it adds and that is none of them."""
    acted = [(scope, "") for scope in pressed]
    pairs = [(e.target, e.before) for e in check.expect if e.target is not None and e.before is not None]
    return any(_acted_as(one, acted) and not _acted_as(other, acted) and _typed_at(check, other) is not None for one, other in pairs)
