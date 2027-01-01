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

from contexer.contract.filters import acted_on, marked, pressed_again, pressed_twice, taken_back, touched
from contexer.contract.marks import puts_first, says_no_other_place
from contexer.verification.checks import Check, Expectation, Locator, holds, order_problem, whole_words
from contexer.verification.under import same_kind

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
# "The button is in the item" is no answer to this one: it is there whatever the second press did.
ORDER_LEFT_OUT_TWICE = (
    "Leave this order out. That it was taken back is what the control then says: expect the item to be there still, and the control in it, with "
    '"within" the item, to have "aria-pressed" equal to "false"'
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


def order_flags(check: Check, goal: str) -> list[tuple[Expectation, str]]:
    """An order by text no correct app shows: it wants an item left alone before one the goal puts first (#322).

    Read only where the order is over the items themselves (the role the steps act inside), because only then is
    what is compared the text that begins with the item's name. One with ``before`` says which two it means.
    """
    if pressed_again(check):
        return []
    acted = [(scope, control) for scope, control in marked(check) if scope.role and scope.name and puts_first(goal, control)]
    undone = [scope for scope, _first, _last in taken_back(check)]
    done = [scope for scope, _names in touched(check) if scope not in undone]
    found: list[tuple[Expectation, str]] = []
    for expectation in check.expect:
        target = expectation.target
        if target is not None and expectation.before is not None:
            second = _acted_as(expectation.before, acted)
            if second is not None and not any(_is_one(check, target, scope) for scope in done) and _an_item(check, target, second[0]):
                found.append((expectation, _against_the_goal(expectation, _called(target), _called(expectation.before))))
            continue
        if expectation.kind != "order" or expectation.by != "text" or expectation.attribute or target is None or target.role is None:
            continue
        first = [scope for scope, _control in acted if same_kind(scope.role, target.role)]
        for scope in first:
            left = next((name for name in _left_alone(check, scope, done) if _wanted_before(name, scope.name or "", expectation)), None)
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
    alike = [(scope, control) for scope, control in acted if said and (item.role is None or same_kind(item.role, scope.role))]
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
    return same_kind(item.role, scope.role) or _typed_at(check, item) is not None


def _newer(check: Check, goal: str) -> dict[str, list[tuple[Expectation, bool | None]]]:
    """The control a goal puts items first with -> each expectation of ``check`` that has one it was pressed in ``before`` one left
    alone, and whether the first of the two is the newer. An item no step types was there before those that are typed. None:
    that cannot be told."""
    acted = [(scope, control) for scope, control in acted_on(check) if scope.name and puts_first(goal, control)]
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
        acted = [(scope, control) for scope, control in acted_on(check) if scope.name and puts_first(goal, control)]
        acted = [(scope, control) for scope, control in acted if target.role is None or same_kind(scope.role, target.role)]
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


def undecided_orders(check: Check, goal: str) -> list[tuple[Expectation, str, str]]:
    """An order of two items that have no mark when it is read, with its flag and what the model is asked for (#579).

    "Unpinning puts it after the others": so it does where new items go first, and a right app that puts them last fails. So
    with two that nothing was done to: "the others stay as they were". Said only where the goal puts the marked ones first and
    speaks of no other place, both items are added the same way, and nothing is pressed that may have moved them.

    One control pressed twice (#601) took the mark off where the check says so (``_off_again``).
    """
    twice = _off_again(check)
    if pressed_again(check) and not twice:
        return []
    back, done = _taken_back(check), [scope for scope, _names in touched(check)]
    others = any(says_no_other_place(goal, control) for _scope, control in marked(check))
    found: list[tuple[Expectation, str, str]] = []
    for expectation in check.expect:
        first, second = expectation.target, expectation.before
        if first is None or second is None or not _added_alike(check, first, second):
            continue
        undone = next((one for item in (second, first) for one in back if _is_one(check, item, one[0])), None)
        if any(_is_one(check, item, scope) and scope not in [one[0] for one in back] for item in (first, second) for scope in done):
            continue
        if not (says_no_other_place(goal, undone[1]) if undone is not None else others):
            continue
        fails = "last" if (_typed_at(check, first) or 0) > (_typed_at(check, second) or 0) else "first"
        why = f'"{undone[2]}" takes back what was done to "{undone[0].name}", so this is' if undone is not None else "nothing is done to either, so this is"
        ask = ORDER_LEFT_OUT if undone is not None else ORDER_OF_OTHERS
        if undone is not None and (undone[0], undone[1]) in twice:
            why, ask = f'"{undone[2]}" pressed again may take back what was done to "{undone[0].name}", and then this is', ORDER_LEFT_OUT_TWICE
        found.append((expectation, f'"{expectation.describe()}": {why} the order new items have, and {ORDER_UNSAID}: a right app that puts new items {fails} fails', ask))
    return found


def _off_again(check: Check) -> list[tuple[Locator, str]]:
    """Each item in which one control was pressed twice, when ``check`` expects one that nothing was done to before it.

    That says the mark is off: with the mark still on, the goal puts the item first. Expected first itself, it may be one that
    counts each press ("Like"), or one that keeps its mark, and that order is what the goal says.
    """
    done = [scope for scope, _names in touched(check)]
    after = [e.before for e in check.expect if e.before is not None and e.target is not None and not any(_is_one(check, e.target, scope) for scope in done)]
    return [(scope, control) for scope, control in pressed_twice(check) if any(_is_one(check, item, scope) for item in after)]


def _taken_back(check: Check) -> list[tuple[Locator, str, str]]:
    """``taken_back``, and what ``_off_again`` finds: the name of that control does not say that it takes anything back."""
    return taken_back(check) + [(scope, control, control) for scope, control in _off_again(check)]


def _says_off(expectation: Expectation, control: str) -> bool:
    """Whether ``expectation`` reads that the control called ``control`` is off."""
    target = expectation.target
    off = expectation.kind == "unchecked" or (expectation.attribute in ("aria-pressed", "aria-checked") and expectation.equals == "false")
    return off and target is not None and _folded(target.name or target.label or "") == control


def _added_alike(check: Check, first: Locator, second: Locator) -> bool:
    """Whether ``check`` adds both items with the same steps but for the name, and presses nothing after that but in items.

    A "Total" that no step types is no item, an answer of the app is none either, and one that was added with "Urgent" ticked
    or with another date has its place from that.
    """
    ways: list[list[tuple[object, ...]]] = []
    ends: list[int] = []
    for item in (first, second):
        at = _typed_at(check, item)
        end = next((n for n in range(at + 1, len(check.steps)) if check.steps[n].action in ("click", "press")), None) if at is not None else None
        if at is None or end is None:
            return False
        begin = next((n + 1 for n in range(at - 1, -1, -1) if check.steps[n].action in ("click", "press", "goto")), 0)
        ways.append([(s.action, s.target, None if n == at else s.value) for n, s in enumerate(check.steps[begin : end + 1], begin) if s.action != "wait"])
        ends.append(end)
    if ways[0] != ways[1] or ends[0] == ends[1]:
        return False
    adds = check.steps[ends[0]].target
    of_items = [scope for scope, _names in touched(check)]
    after = [step for step in check.steps[min(ends) :] if step.action not in ("goto", "wait", "fill") and step.target != adds]
    return all(step.target is not None and (step.target.within in of_items or any(_said_in(step.target, scope) for scope in of_items)) for step in after)


def _said_in(control: Locator, item: Locator) -> bool:
    return bool(item.name) and re.search(rf"(?<!\w){re.escape(_folded(item.name or ''))}(?!\w)", _folded(_called(control))) is not None


def _is_one(check: Check, item: Locator, scope: Locator) -> bool:
    """Whether ``item`` is the element ``scope`` that a control was pressed in: "Milk" is not "Milk chocolate" where both are typed."""
    one, other = _typed_at(check, item), _typed_at(check, scope)
    return _acted_as(item, [(scope, "")]) is not None and (one is None or other is None or one == other)


def turned_round(check: Check, goal: str) -> list[tuple[Expectation, Expectation]]:
    """Each order of two items that stands against the goal, and the same with the two in the other places."""
    pairs = [e for e, _flag in order_flags(check, goal) if e.before is not None]
    return [(e, e.model_copy(update={"target": e.before, "before": e.target})) for e in pairs]


def may_leave_out(old: Check, new: Check, goal: str) -> list[Expectation]:
    """The undecided orders of ``old`` that ``new`` may be without: where something was taken back, only if ``new`` reads in that item.

    "The entry is still there" says nothing of an "Unpin" that does nothing, nor "the button is there" of one that was pressed twice.
    """
    back, twice = [scope for scope, _first, _last in _taken_back(old)], _off_again(old)
    read_in = [(at, e) for e in new.expect for at in (e.within, e.target.within if e.target is not None else None) if at is not None]
    free: list[Expectation] = []
    for expectation, _flag, _ask in undecided_orders(old, goal):
        undone = [scope for scope in back if any(item is not None and _is_one(old, item, scope) for item in (expectation.target, expectation.before))]
        if all(any(_is_one(new, at, scope) and all(_says_off(e, control) for s, control in twice if s == scope) for at, e in read_in) for scope in undone):
            free.append(expectation)
    return free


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
    found = [t.name for t in places if t is not None and same_kind(t.role, scope.role) and t.name]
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
        controls = {control for scope, control in acted_on(old) if role in (None, scope.role) and puts_first(goal, control)}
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
