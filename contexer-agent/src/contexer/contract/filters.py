"""Checks no correct app can pass, and a filter nothing reads while it is on (#312).

Seen in three live contracts in a row. A drafted check turned a filter on ("Starred only", "With notes
only") and then pressed a button inside an item the filter hides. In one contract a sibling check ran the
same first steps and expected that item hidden. In the worst run the repair loop changed a correct filter
until the check passed, and the run said Succeeded. And in four contracts in a row every expectation of the
toggle check was read after the toggle was off again, so a toggle that does nothing passed.

Four things are read here, from the checks and the goal, by code:

- ``contradictions``: two checks that cannot both pass. The steps of one are the first steps of the other,
  it expects something hidden (or a count of none) there, and the other's next step acts on or inside it.
  Steps are compared with each check's own data tag taken out: a check names what it makes after itself
  ("star-while-filtered alpha", "starred-only-empty alpha"), and that is the only difference allowed. A tag that
  is not the check's id may be a value the app is asked about ("q1", "2026-01-01"): ``data_tag`` says when it is
  taken for one, and then the item the two disagree on has to hold it.
- ``opposites``: two checks with the same steps, one of which expects what the other says is not so (#499). Only a
  person is shown it.
- ``hidden_item_flags``: one check, no sibling needed. A step acts inside an item while a filter the check
  turned on is still on, and no earlier step of the check did anything inside that item that was not taken
  back. Nothing gave the item what the filter keeps, so a filter that works hides it. Said only where a
  control the check presses is named like what the filter keeps ("Star" and "Starred only", "Add note"
  and "With notes only"): then an item has it only once that control was pressed. "Active only" keeps
  what an item is before anything is pressed, and is left alone.
- ``unread_filters``: expectations are read after the last step, so a check that turns a filter on and off
  again reads nothing of the filtered page. A filter is read by a check that ends with it on and expects one
  item hidden and another visible.

A filter is a control whose own name says "only", or that the goal says "shows just" or "shows only"
something. Its limits are the price of saying nothing when not sure: a filter with another name that the
goal describes in other words is not seen; neither is one whose name shares no word with the control that
makes its state ("Favourites only" beside "Star"); an item touched earlier for another reason counts as given the
property; an item the starting data already gives the property is not known, so a check that names its own
starting data is never flagged; a step on the item itself (not inside it) is left to the replay; and after
a ``goto`` nothing is taken to be on. A flag is shown and goes back to the drafting model once
(``sendback.py``); it never refuses a person's approval. ``--yes`` stops at two checks that cannot both pass, where the
steps are the same as they are written and time cannot make both true (``Gap.about``, ``kinds.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.contract.marks import form_of, keeps_marked, mark_of
from contexer.verification.checks import Check, Expectation, Locator, Step
from contexer.verification.under import same_kind

# The start of every line that is about the checks together, so it is told from a flag about one check.
ACROSS = "across these checks, "
CANNOT_BOTH = "cannot both pass"
OPPOSITE = "expect the opposite of each other"
HIDDEN_BY_FILTER = "a filter that works hides it"
NOT_READ_ON = "nothing is read while"

# Verbs that undo each other besides "x" and "unx". The first is the one that makes the state.
PAIRS = (("add", "remove"), ("archive", "restore"), ("enable", "disable"))
# A control named for taking something back: "Undo applied" after "Mark applied", "Remove pin" after "Pin".
TAKES_BACK = ("undo", "remove", "delete")

# What a row that was just deleted may offer for a moment.
_BRINGS_BACK = re.compile(
    r"\W*(?:(?:undo|un-?delete|unarchive|restore|recover|cancel|revert|keep)(?:\s+(?:it|this|the|delet\w+|remov\w+|archiv\w+))*|(?:bring|put|take)\s+(?:\w+\s+)?back)\W*(?:\d+\s*s)?\W*",
    re.IGNORECASE,
)

_PRESSES = ("click", "check", "uncheck")
# Steps that need their element on the page.
_ACTS = ("click", "check", "uncheck", "fill", "select", "hover", "upload", "press")
_FILTER_ROLES = ("checkbox", "switch", "button", "radio", "tab")
_SHOWS_ONLY = r"(?:shows?|lists?|displays?|keeps?|leaves?)\s+(?:just|only)\b"
_QUOTE = r"""["'`“”‘’]"""
# A data tag: the check's own id, a slug of three parts or more, or the short one the guide asks for ("q7k3v"), as a
# word of what the check types. A slug with a digit in it may be a date or a version, and is only a tag as an id.
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
_WORDY_SLUG = re.compile(r"[a-z]+(?:-[a-z]+){2,}")
_SHORT_TAG = re.compile(r"[a-z]{1,2}\d{1,3}|[a-z]\d[a-z]\d[a-z]")


@dataclass(frozen=True)
class Gap:
    """One thing the checks together get wrong or leave out: the line a person reads, and what the model is asked for.

    ``check_id``: the check that has to change for the line to go away; '' when a new check is what is missing.
    ``ask`` is '' when only a person can say what is right: the line is shown, and no model is asked.
    ``about``: the two checks no correct app can pass together, where that is sure enough to stop ``--yes`` (``kinds.py``).
    """

    flag: str
    ask: str
    check_id: str = ""
    about: tuple[str, ...] = ()


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


def _name(target: Locator | None) -> str:
    return _folded((target.name or target.text or target.label or "") if target is not None else "")


def takes_back(made: str, undo: str) -> bool:
    """Whether the control called ``undo`` takes back what the one called ``made`` did, by the two names alone.

    "unstar" for "star", "undo applied" for "mark applied", "remove pin" for "pin", "remove x" for "add x".
    """
    if not made or not undo or made == undo:
        return False
    if undo == f"un{made}" or any(undo == f"{word} {made}" for word in TAKES_BACK):
        return True
    verb, _, rest = made.partition(" ")
    other, _, other_rest = undo.partition(" ")
    if rest != other_rest or verb in TAKES_BACK:
        return False
    return other == f"un{verb}" or (verb, other) in PAIRS or (bool(rest) and other in TAKES_BACK)


def is_filter(target: Locator | None, goal: str) -> bool:
    """Whether ``target`` is a control that shows only some of a list: its name says "only", or the goal says it does."""
    name = _name(target)
    if target is None or not name or (target.role is not None and target.role not in _FILTER_ROLES):
        return False
    if "only" in name.split():
        return True
    return re.search(rf"{_named(name)}\s+(?:\w+\s+){{0,2}}{_SHOWS_ONLY}", goal, re.IGNORECASE) is not None


def _named(name: str) -> str:
    """A pattern for ``name`` in a goal, in quotes or not: "Done" is not named by 'Hide done'."""
    said = re.escape(name).replace(r"\ ", r"\s+")
    return rf"(?:{_QUOTE}{said}{_QUOTE}|(?<![\w-]){said})"


def _kept_by(toggle: Locator, goal: str) -> str:
    """What ``toggle`` keeps, in the words of its own name, or of what the goal says it shows; '' where neither says it."""
    kept = _name(toggle)
    if "only" in kept.split():
        return kept
    shown = re.search(rf"{_named(kept)}\s+(?:\w+\s+){{0,2}}{_SHOWS_ONLY}\s+((?:[\w'’-]+[ \t]*){{1,9}})", goal, re.IGNORECASE)
    return shown.group(1) if shown else ""


def _made_by_a_press(check: Check, toggle: Locator, goal: str) -> list[str]:
    """The words for what ``toggle`` keeps, where that is what a control ``check`` presses makes of an item (``marks.py``)."""
    kept = _kept_by(toggle, goal)
    pressed = [step.target for step in check.steps if step.action in _PRESSES and step.target is not None and not is_filter(step.target, goal)]
    return next((mark_of(_name(target)) for target in pressed if keeps_marked(kept, _name(target))), [])


def _holds_name(text: str, item: str) -> bool:
    return bool(item) and re.search(rf"(?<!\w){re.escape(item)}(?!\w)", text) is not None


_MAKES_ONE = re.compile(r"(?:add|new|create|open|save|submit|post|send|sign|write|\+)(?!\w)(?!.*\b(?:all|selected)\b)")


def _may_have(before: Sequence[Step], scope: Locator, mark: Sequence[str], goal: str) -> bool:
    """Whether a step of ``before`` may have given the item ``scope`` the ``mark`` a filter keeps, though it was not pressed inside it.

    The item is named otherwise there ("Pin q7 one"; the item "Pinned q7 one"), or a field or a box that is named like what
    is kept was filled in outside any item, as an item is added. Not where another item was the last one acted in: what is
    typed then is that one's, until the name of this one is typed. A control outside the items that does not make one can be
    for several of them ("Complete all", "Mark done" for those that are ticked), or for one that a css names.
    """
    item, of_another, was_typed = _name(scope), False, False
    typed: list[str] = []
    added = any(step.action == "fill" and _holds_name(item, _folded(step.value or "")) for step in before)
    for step in before:
        target = step.target
        if target is None or step.action not in _ACTS:
            continue
        inside = target.within if target.within is not None and same_kind(target.within.role, scope.role) else None
        name, after_a_value, was_typed = _name(target), was_typed, step.action == "fill"
        if inside is not None:
            of_another = not (_holds_name(_name(inside), item) or _holds_name(item, _name(inside)))
            if not of_another and inside != scope:  # what was done inside the item as it is called here is read by ``_given``
                return True
            continue
        if _holds_name(name, item) and (target.role in ("checkbox", "switch") or re.search("[a-z]{3}", name.replace(item, " "))):
            return True
        value = _folded(step.value or "")
        if step.action == "fill" and value:
            typed.append(value)
            of_another = of_another and not _holds_name(item, value)
            if _holds_name(item, value):  # the field for its name says "What needs to be done?", and gives it no mark
                continue
        elif any(_holds_name(name, other) and not _holds_name(item, other) for other in typed):
            of_another = True  # "Pin q7 two"
        elif step.action in _PRESSES and not after_a_value and not _holds_name(name, item) and not is_filter(target, goal):
            # One the check adds: a press before that cannot be for it. One it does not add may be made, with its mark, by any press.
            if any(_holds_name(item, value) for value in typed) and not _MAKES_ONE.match(name) if added else not typed or not _MAKES_ONE.match(name):
                return True
        said = f"{name} {_folded(target.placeholder or '')}" + (f" {value}" if step.action == "select" else "")
        if not of_another and not is_filter(target, goal) and any(form_of(key, word) for key in mark for word in re.findall(r"[a-z]+", said)):
            return True
    return False


def _is_beside_others(toggle: Locator) -> bool:
    return toggle.role in ("checkbox", "switch") or ("only" in _name(toggle).split() and toggle.role not in ("radio", "tab"))


def _walk(check: Check, goal: str, surely: bool = False) -> list[tuple[int, Step, dict[str, Locator]]]:
    """Each step with its place and the filters that are on when it runs; last, what is on when the expectations are read.

    A click switches a filter over, ``check`` turns it on and ``uncheck`` off. One of a row of them takes the place of the one
    before it, "Active" of "Completed", and "All" of any; two that say "only", or that are boxes, may be on together. After a
    ``goto`` nothing is taken to be on: whether a page keeps its filter when it is opened again is the app's to say. ``surely``:
    only what no step can have turned off. "All tasks", "Clear filter" and "Reset" do, and any other control outside the items may,
    another filter too.
    """
    on: dict[str, Locator] = {}
    found: list[tuple[int, Step, dict[str, Locator]]] = []
    for at, step in enumerate(check.steps):
        found.append((at, step, dict(on)))
        if step.action == "goto":
            on.clear()
        elif not surely and step.action in _PRESSES and step.target is not None and _name(step.target) in ("all", "any", "everything", "show all"):
            on = {name: toggle for name, toggle in on.items() if _is_beside_others(toggle)}
        elif step.action in _PRESSES and step.target is not None and is_filter(step.target, goal):
            name = _name(step.target)
            beside = not surely and _is_beside_others(step.target)
            on = {other: toggle for other, toggle in on.items() if other == name or beside or (not surely and _is_beside_others(toggle))}
            if step.action == "uncheck" or (step.action == "click" and name in on):
                on.pop(name, None)
            else:
                on[name] = step.target
        elif surely and step.action in {*_PRESSES, "press", "select"} and step.target is not None and step.target.within is None:
            on.clear()
    found.append((len(check.steps), Step(action="wait", value="0"), dict(on)))  # what is on when the expectations are read
    return found


def ends_filtered(check: Check, goal: str) -> bool:
    """Whether a filter that ``check`` turned on is still on when its expectations are read."""
    return bool(_walk(check, goal)[-1][2])


def _stands(done: Sequence[tuple[str, str]]) -> bool:
    """Whether something of ``done``, the controls and actions of one item in turn, was not taken back by a later one."""
    standing: list[str] = []
    for control, action in done:
        name = control if action in _PRESSES else ""  # typed into: done to it, and no name says what
        undone = next((n for n in reversed(standing) if name and (takes_back(n, name) or (n == name and action == "uncheck"))), None)
        if undone is not None:
            standing.remove(undone)
        else:
            standing.append(name)
    return bool(standing)


def _given(before: Sequence[Step], scope: Locator) -> bool:
    """Whether a step of ``before`` did something inside ``scope`` that no later one of them took back."""
    inside = [step for step in before if step.target is not None and step.target.within == scope and step.action in _ACTS]
    return _stands([(_name(step.target), step.action) for step in inside])


def _without_item(control: str, item: str) -> str:
    """The name of a control without that of its item: "pin" of "pin q7 one", so a word of the item is not taken for what it does."""
    left = re.sub(rf"(?<!\w){re.escape(item)}(?!\w)", " ", control) if item else control
    return " ".join(left.split()).strip(" :,-–—\"'“”()")


def _done_to_items(check: Check) -> list[tuple[Locator, str, str]]:
    """What each step does to an item: the item, the name of the control without the item's, and the action.

    Inside the item, or outside any with a control that is named with it: "Pin q7 one", for a "q7 one" that the check typed
    and that it names with a role somewhere, or that an order over a role is about.
    """
    typed = {_folded(step.value) for step in check.steps if step.action == "fill" and step.value and step.value.strip()}
    targets = [step.target for step in check.steps if step.target is not None]
    places = [target.within for target in targets if target.within is not None]
    places += [at for e in check.expect for at in (e.target, e.before, e.within) if at is not None]
    named = {_folded(at.name): at for at in reversed(places) if at.role and at.name and _folded(at.name) in typed}
    listed = next((e.target.role for e in check.expect if e.kind == "order" and e.target is not None and e.target.role), None)
    items = {name: named.get(name) or Locator(role=listed, name=name) for name in typed if name in named or listed}
    done: list[tuple[Locator, str, str]] = []
    adds = [step.target for before, step in zip(check.steps, check.steps[1:], strict=False) if before.action == "fill" and step.action in _PRESSES]
    for at, step in enumerate(check.steps):
        if step.target is None or step.action not in _ACTS:
            continue
        control = _name(step.target)
        if step.target.within is not None:
            done.append((step.target.within, _without_item(control, _name(step.target.within)) or control, step.action))
        elif step.action in _PRESSES and not (at and check.steps[at - 1].action == "fill" and adds.count(step.target) > 1):  # "Add new task", beside a "new task"
            item = max((name for name in items if _holds_name(control, name) and _without_item(control, name)), key=len, default=None)
            if item is not None:
                done.append((items[item], _without_item(control, item), step.action))
    return done


def acted_on(check: Check) -> list[tuple[Locator, str]]:
    """Each item a control was pressed for and not taken back, with the name of the first control pressed there."""
    done = _done_to_items(check)
    found: list[tuple[Locator, str]] = []
    for scope, control, action in done:
        if action in _PRESSES and scope not in [s for s, _control in found] and _stands([(c, a) for s, c, a in done if s == scope]):
            found.append((scope, control))
    return found


def touched(check: Check) -> list[tuple[Locator, list[str]]]:
    """Each item something was done to, and the names of the controls that were used for it, in turn."""
    found: list[tuple[Locator, list[str]]] = []
    for scope, control, _action in _done_to_items(check):
        names = next((names for s, names in found if s == scope), None)
        if names is None:
            found.append((scope, names := []))
        names.append(control)
    return found


def marked(check: Check) -> list[tuple[Locator, str]]:
    """``acted_on`` where one control was used and no other: "Reopen" after "Complete" may take that back, and its name does not say it."""
    alone = [scope for scope, names in touched(check) if len(set(names)) == 1]
    return [(scope, control) for scope, control in acted_on(check) if scope in alone]


def taken_back(check: Check) -> list[tuple[Locator, str, str]]:
    """Each item a control was pressed for and nothing of that stands, with the names of the first and the last one pressed there."""
    standing = [scope for scope, _control in acted_on(check)]
    pressed = [(scope, control) for scope, control, action in _done_to_items(check) if action in _PRESSES]
    found = [(scope, [control for s, control in pressed if s == scope]) for scope, _names in touched(check) if scope not in standing]
    return [(scope, names[0], names[-1]) for scope, names in found if names]


def pressed_again(check: Check) -> bool:
    """Whether ``check`` clicks one control of an item twice, or four times: whether that takes it back is the app's to say."""
    clicks = [(scope, control) for scope, control, action in _done_to_items(check) if action == "click"]
    return any(clicks.count(one) % 2 == 0 for one in clicks)


def pressed_twice(check: Check) -> list[tuple[Locator, str]]:
    """Each item in which one control was clicked twice, or four times, and nothing else was done, with the name of that control."""
    done = _done_to_items(check)
    clicks = [(scope, control) for scope, control, action in done if action == "click"]
    twice = [one for at, one in enumerate(clicks) if one not in clicks[:at] and clicks.count(one) % 2 == 0]
    return [(scope, control) for scope, control in twice if clicks.count((scope, control)) == sum(s == scope for s, _control, _action in done)]


def hidden_item_flags(check: Check, goal: str) -> list[str]:
    """A flag for each item a step of ``check`` acts inside while a filter is on and nothing gave the item what it keeps."""
    if check.data is not None:
        return []  # other starting data may hold an item that already has the property
    flags: list[str] = []
    told: list[Locator] = []
    for at, step, on in _walk(check, goal, surely=True)[:-1]:
        scope = step.target.within if step.target is not None else None
        if not on or scope is None or step.action not in _ACTS or scope in told:
            continue
        if is_filter(step.target, goal) or _given(check.steps[:at], scope):
            continue
        toggle, mark = next(((t, made) for t in on.values() if (made := _made_by_a_press(check, t, goal))), (None, []))
        if toggle is None or _may_have(check.steps[:at], scope, mark, goal):
            continue  # it may keep what an item is before anything is pressed: "Active only"
        told.append(scope)
        flags.append(
            f"step {at + 1} acts inside {scope.describe()} while {toggle.describe()} is on, and no earlier step of this "
            f"check gave that item what the filter keeps: {HIDDEN_BY_FILTER}, so no correct app passes this check unless the item had that already"
        )
    return flags


HIDDEN_ASK = (
    "no correct app can pass this: the filter hides the item the step acts inside. Give the item what the filter keeps "
    "before the filter is turned on, or act on it before the filter is on, and end with the filter on: expect an item it "
    "keeps to be visible and one it hides to be hidden"
)


def is_gone(expectation: Expectation) -> bool:
    """Whether ``expectation`` says that something is not there: ``hidden``, or a count of none."""
    return expectation.target is not None and (expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0))


def _there(expectation: Expectation, toggle: Locator) -> bool:
    if expectation.target is None or expectation.target == toggle:
        return False
    return expectation.kind == "visible" or (expectation.kind == "count" and (expectation.min or 0) >= 1)


def unread_filters(goal: str, checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """A gap for each filter a check turns on that no check reads while it is on, over a list with both kinds of item."""
    turned_on: dict[str, Locator] = {}
    off_again: dict[str, list[str]] = {}
    read: set[str] = set()
    for check_id, check in checks:
        walked = _walk(check, goal)
        at_end = walked[-1][2]
        for _at, step, _on in walked[:-1]:
            if step.action in ("click", "check") and step.target is not None and is_filter(step.target, goal):
                name = _name(step.target)
                turned_on.setdefault(name, step.target)
                if name not in at_end and check_id not in off_again.setdefault(name, []):
                    off_again[name].append(check_id)
        for name, toggle in at_end.items():
            if any(is_gone(e) for e in check.expect) and any(_there(e, toggle) for e in check.expect):
                read.add(name)
    gaps: list[Gap] = []
    for name, toggle in turned_on.items():
        if name in read:
            continue
        said = toggle.describe()
        back = off_again.get(name, [])
        ended = f"{', '.join(f'[{check_id}]' for check_id in back)} {'does' if len(back) == 1 else 'do'} not end with it on, and " if back else ""
        gaps.append(
            Gap(
                f"{ACROSS}{NOT_READ_ON} {said} is on, over an item it hides and one it keeps: {ended}expectations are read "
                "after the last step, so a filter that does nothing, or one that hides everything, can pass",
                f"Add a check that makes two items, gives one of them what {said} keeps, turns {said} on and ends with it on: "
                "its last step leaves the filter on. It expects the item the filter keeps to be visible and the other one to be "
                "hidden. No step acts inside an item while the filter hides it.",
            )
        )
    return gaps


def _typed_words(check: Check) -> list[list[str]]:
    return [(step.value or "").lower().split() for step in check.steps if step.action == "fill"]


def id_tag(check_id: str, check: Check) -> list[str]:
    """The id of ``check`` where it types it: the one tag that is surely its own."""
    return [check_id.lower()] if _SLUG.fullmatch(check_id.lower()) and any(check_id.lower() in words for words in _typed_words(check)) else []


def data_tag(check_id: str, check: Check) -> list[str]:
    """The one other word ``check`` starts its names with, "q7" or a slug of three words; none when that is not sure.

    Only where it is the only such word the check types, every time as the first of several: "q1" typed into a
    search field alone, "Plan q1", or "q1 plans" beside "q2 plans" are values the app is asked about.
    """
    typed = _typed_words(check)
    found = {word for words in typed for word in words if word != check_id.lower() and (_SHORT_TAG.fullmatch(word) or _WORDY_SLUG.fullmatch(word))}
    begins = all(len(words) > 1 and not found & set(words[1:]) for words in typed if found & set(words))
    return sorted(found) if len(found) == 1 and begins else []


def _canon(part: Step | Locator, tags: Sequence[str]) -> str:
    text = json.dumps(part.model_dump(mode="json", exclude_none=True), sort_keys=True).lower()
    for tag in tags:
        text = re.sub(rf"(?<![\w-]){re.escape(tag)}(?![\w-])", "§", text)
    return text


def _one_of(wanted: Locator, target: Locator) -> bool:
    """Whether ``target`` is one of the elements ``wanted`` names: every way ``wanted`` finds it, ``target`` has the same."""
    ways = wanted.model_dump(exclude_none=True, exclude={"within"})
    has = target.model_dump(exclude_none=True, exclude={"within"})
    return bool(ways) and all(_folded(str(has.get(key, ""))) == _folded(str(value)) for key, value in ways.items())


def _same_start(first: Sequence[Step], second: Sequence[Step], theirs: Sequence[str], mine: Sequence[str]) -> bool:
    return [_canon(step, mine) for step in second[: len(first)]] == [_canon(step, theirs) for step in first]


def _holds_tag(expectation: Expectation, tags: Sequence[str]) -> bool:
    return any(part is not None and "§" in _canon(part, tags) for part in (expectation.target, expectation.within))


def _acts_on(step: Step, expectation: Expectation, mine: Sequence[str], theirs: Sequence[str]) -> str:
    """"on" or "inside" when ``step`` needs what ``expectation`` says is gone; '' when it does not."""
    target, gone = step.target, expectation.target
    if target is None or gone is None or step.action not in _ACTS:
        return ""
    if expectation.kind == "hidden":
        if _canon(target, mine) == _canon(gone, theirs):
            return "on"
        return "inside" if target.within is not None and _canon(target.within.bare(), mine) == _canon(gone, theirs) else ""
    # A count of none: of every such element, or of every such element inside ``within``.
    scope = expectation.within
    named = Locator.model_validate(json.loads(_canon(gone, theirs)))
    same_scope = scope is None or (target.within is not None and _canon(target.within, mine) == _canon(scope, theirs))
    if same_scope and _one_of(named, Locator.model_validate(json.loads(_canon(target, mine)))):
        return "on"
    inside = target.within is not None and scope is None and _one_of(named, Locator.model_validate(json.loads(_canon(target.within, mine))))
    return "inside" if inside else ""


def _just_taken_away(check: Check, expectation: Expectation, tags: Sequence[str]) -> bool:
    """Whether the last step of ``check`` is for the item that is gone then: in it, named with it ("Delete Milk"), or the "Yes, delete" after that."""
    item = _name(expectation.target)
    steps = list(check.steps)
    if len(steps) > 1 and steps[-1].action == "click" and re.match(r"(?:yes|ok|confirm|delete|remove)\b", _name(steps[-1].target)):
        if not _acts_on(steps[-1], expectation, tags, tags) and not _holds_name(_name(steps[-1].target), item):
            del steps[-1]
    return bool(_acts_on(steps[-1], expectation, tags, tags)) or (steps[-1].action in _PRESSES and _holds_name(_name(steps[-1].target), item))


def _is_what_they_made(expectation: Expectation, steps: Sequence[Step]) -> bool:
    """Whether the target is what ``steps`` made: it has a role, and its name is a text that they typed.

    Only of that can two checks not say both that it is there and that it is not (#317). Anything else can be there for a moment,
    whatever it is: a "Stop" while a reply is written, "Copied", an "Undo", also inside the item that was made. And a message says
    more than the name ("Milk added"). A server can take a tick back, so whether a box is ticked is nothing of this kind either.
    """
    target = expectation.target
    if target is None or not target.name or expectation.kind in ("checked", "unchecked"):  # a name is only read with a role
        return False
    return _folded(target.name) in {_folded(step.value) for step in steps if step.action == "fill" and step.value}


def _as_written(steps: Sequence[Step], own: str) -> list[str]:
    """``steps`` as they are written, a capital letter too: "secret" and "Secret" are two passwords. Only ``own`` is left out (``_typed_id``)."""
    return [_without(step.describe(), own) for step in steps]


def contradictions(checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """A gap for each two checks that cannot both pass: one expects gone what the other's next step acts on."""
    gaps: list[Gap] = []
    for first_id, first in checks:
        if not first.steps:
            continue
        for second_id, second in checks:
            if second_id == first_id or len(second.steps) <= len(first.steps) or (first.login, first.data) != (second.login, second.data):
                continue
            theirs, mine = id_tag(first_id, first), id_tag(second_id, second)
            by_id = _same_start(first.steps, second.steps, theirs, mine)
            if not by_id:
                theirs, mine = theirs + data_tag(first_id, first), mine + data_tag(second_id, second)
                if not _same_start(first.steps, second.steps, theirs, mine):
                    continue
            step = second.steps[len(first.steps)]
            for expectation in first.expect:
                if not by_id and not _holds_tag(expectation, theirs):
                    continue  # the two are alike only without their tags, and this says nothing of what is named with one
                where = _acts_on(step, expectation, mine, theirs) if is_gone(expectation) else ""
                if not where:
                    continue
                at = len(first.steps) + 1
                # Steps that are alike are enough for a flag. "Exactly that one" is gone while a longer name is there, which the step may act on (#346).
                same = _as_written(first.steps, _typed_id(first_id, first)) == _as_written(second.steps[: at - 1], _typed_id(second_id, second))
                never = same and not expectation.exactly and _is_what_they_made(expectation, first.steps)
                # "Undo" in the row that the last step took away: it is there for a moment, and gone after that (#568).
                never = never and not (
                    where == "inside" and step.action == "click" and _BRINGS_BACK.fullmatch(_without_item(_name(step.target), _name(expectation.target))) and _just_taken_away(first, expectation, theirs)
                )
                gaps.append(
                    Gap(
                        f'{ACROSS}[{first_id}] and [{second_id}] {CANNOT_BOTH}: after the same steps [{first_id}] expects '
                        f'"{expectation.describe()}", and step {at} of [{second_id}] acts {where} it{"" if never else ". Both can pass where that is there for a moment"}',
                        f"no correct app can pass this and [{first_id}]: step {at} needs what [{first_id}] expects to be gone after "
                        "the same steps. Change the steps so that nothing acts on or inside an element another check expects "
                        "to be hidden at that point",
                        second_id,
                        about=(first_id, second_id) if never else (),
                    )
                )
                break
    return gaps


_NOT_SO = {"visible": "hidden", "checked": "unchecked"}


def opposites(checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """A gap for each two checks that do the same and expect the opposite of one element. Which of the two is wrong is not known
    to code, and a model that is asked could keep the wrong one, so a person reads it and no model is asked."""
    gaps: list[Gap] = []
    for at, (first_id, first) in enumerate(checks):
        for second_id, second in checks[at + 1 :]:
            found = opposed(first_id, first, second_id, second)
            never = [pair for pair in found if _is_what_they_made(pair[0], first.steps)]
            for one, other in (never or found)[:1]:
                flag = (
                    f'{ACROSS}[{first_id}] and [{second_id}] {OPPOSITE}: after the same steps [{first_id}] expects "{one.describe()}" and '
                    f'[{second_id}] expects "{other.describe()}". Both pass only on what is shown for a moment'
                )
                gaps.append(Gap(flag, "", about=(first_id, second_id) if never else ()))
    return gaps


def opposed(first_id: str, first: Check, second_id: str, second: Check) -> list[tuple[Expectation, Expectation]]:
    """What the two expect of one element that no page meets, after the same steps from the same start.

    The approval and the repair (``crew/checkfacts.py``) both ask this, and in a repair the answer ends the run: a failure is then
    the check's and not the app's. So the steps are compared as they are written (``_as_written``). All that is left out is the
    check's own id where the check names its data with it ("Buy milk adds-task").
    """
    if len(first.steps) != len(second.steps) or (first.login is False, first.data) != (second.login is False, second.data):
        return []
    theirs, mine = _typed_id(first_id, first), _typed_id(second_id, second)
    if _as_written(first.steps, theirs) != _as_written(second.steps, mine):
        return []
    return [
        (one, other)
        for one in first.expect
        for other in second.expect
        if one.target is not None and other.target is not None
        if _without(one.target.describe(), theirs) == _without(other.target.describe(), mine)
        if _says_no(one, other) or _says_no(other, one)
    ]


def _typed_id(check_id: str, check: Check) -> str:
    """The id of ``check`` where it types it as the name of its data: an id of several words, "adds-task", in a field.

    '' for one word: "overdue" in "overdue invoices" is what the check is about. And for two that are all a check types: "in-progress"
    may be a state it looks for. Three words with dashes between them are nobody's text.
    """
    typed = [(step.value or "").strip() for step in check.steps if step.action == "fill"]
    named = "-" in check_id and any(_without(said, check_id) != said and (said != check_id or _WORDY_SLUG.fullmatch(check_id)) for said in typed)
    return check_id if named else ""


def _without(said: str, own: str) -> str:
    return re.sub(rf"(?<![\w-]){re.escape(own)}(?![\w-])", "§", said) if own else said


def _says_no(there: Expectation, other: Expectation) -> bool:
    if there.kind == "visible" and other.kind == "count":  # a text is counted otherwise than it is seen (verification/runner.py: _counted)
        return other.max == 0 and other.within is None and there.target is not None and not there.target.text
    return _NOT_SO.get(there.kind) == other.kind and not other.exactly
