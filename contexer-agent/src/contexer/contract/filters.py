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
starting data is never flagged, and for an item the check did not make the flag says so (``HiddenItem.sure``); a
step on the item itself (not inside it) is left to the replay; and after a ``goto`` nothing is taken to be on. A flag is
shown and goes back to the drafting model once (``sendback.py``); it never refuses a person's approval. ``--yes`` stops
on the ones no correct app can pass (``kinds.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words
from contexer.verification.under import ITEM_ROLES

# The start of every line that is about the checks together, so it is told from a flag about one check.
ACROSS = "across these checks, "
CANNOT_BOTH = "cannot both pass"
OPPOSITE = "expect the opposite of each other"
HIDDEN_BY_FILTER = "a filter that works hides it"
UNLESS_IT_HAS_THAT = "unless the item had that already"
NOT_READ_ON = "nothing is read while"

# Verbs that undo each other besides "x" and "unx". The first is the one that makes the state.
PAIRS = (("add", "remove"), ("archive", "restore"), ("enable", "disable"))
# A control named for taking something back: "Undo applied" after "Mark applied", "Remove pin" after "Pin".
TAKES_BACK = ("undo", "remove", "delete")

_PRESSES = ("click", "check", "uncheck")
# Steps that need their element on the page.
_ACTS = ("click", "check", "uncheck", "fill", "select", "hover", "upload", "press")
_FILTER_ROLES = ("checkbox", "switch", "button", "radio", "tab")
_SHOWS_ONLY = r"(?:shows?|lists?|displays?|keeps?|leaves?)\s+(?:just|only)\b"
_QUOTE = r"""["'`“”‘’]?"""
# A data tag: the check's own id, a slug of three parts or more, or the short one the guide asks for ("q7"), as a
# word of what the check types. A slug with a digit in it may be a date or a version, and is only a tag as an id.
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
_WORDY_SLUG = re.compile(r"[a-z]+(?:-[a-z]+){2,}")
_SHORT_TAG = re.compile(r"[a-z]{1,2}\d{1,3}")


@dataclass(frozen=True)
class Gap:
    """One thing the checks together get wrong or leave out: the line a person reads, and what the model is asked for.

    ``check_id``: the check that has to change for the line to go away; '' when a new check is what is missing.
    ``ask`` is '' when only a person can say what is right: the line is shown, and no model is asked.
    ``about``: the checks no correct app can pass together (``kinds.py``); empty when something is only left out.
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
    said = re.escape(name).replace(r"\ ", r"\s+")
    return re.search(rf"{_QUOTE}{said}{_QUOTE}\s+(?:\w+\s+){{0,2}}{_SHOWS_ONLY}", goal, re.IGNORECASE) is not None


# Words of a filter's name, or of what the goal says it shows, that say nothing of what it keeps.
_PLAIN = frozenset("only with show shows just the all and that which have has are not".split())


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z]+", text.lower()) if len(word) >= 3 and word not in _PLAIN}


def _alike(one: str, other: str) -> bool:
    """Whether two words are forms of one: "star" and "starred", "note" and "notes", "apply" and "applied"."""
    shared = next((n for n, (a, b) in enumerate(zip(one, other, strict=False)) if a != b), min(len(one), len(other)))
    return shared == min(len(one), len(other)) or shared >= 4


def _kept_by(toggle: Locator, goal: str) -> set[str]:
    """The words for what ``toggle`` keeps: of its own name, and where that says nothing, of what the goal says it shows."""
    name = _name(toggle)
    words = _words(name)
    if "only" not in name.split():
        said = re.escape(name).replace(r"\ ", r"\s+")
        shown = re.search(rf"{_QUOTE}{said}{_QUOTE}\s+(?:\w+\s+){{0,2}}{_SHOWS_ONLY}\s+((?:[\w'-]+[ \t]*){{1,6}})", goal, re.IGNORECASE)
        words = _words(shown.group(1)) if shown else set()
    return words


def _made_by_a_press(check: Check, toggle: Locator, goal: str) -> bool:
    """Whether a control ``check`` presses is named like what ``toggle`` keeps: the state is made by pressing it."""
    kept = _kept_by(toggle, goal)
    pressed = {
        word
        for step in check.steps
        if step.action in _PRESSES and step.target is not None and not is_filter(step.target, goal)
        for word in _words(_name(step.target))
    }
    return any(_alike(word, other) for word in pressed for other in kept)


def _walk(check: Check, goal: str) -> list[tuple[int, Step, dict[str, Locator]]]:
    """Each step with its place and the filters that are on when it runs; last, what is on when the expectations are read.

    A click switches a filter over, ``check`` turns it on and ``uncheck`` off. After a ``goto`` nothing is
    taken to be on: whether a page keeps its filter when it is opened again is the app's to say.
    """
    on: dict[str, Locator] = {}
    found: list[tuple[int, Step, dict[str, Locator]]] = []
    for at, step in enumerate(check.steps):
        found.append((at, step, dict(on)))
        if step.action == "goto":
            on.clear()
        elif step.action in _PRESSES and step.target is not None and is_filter(step.target, goal):
            name = _name(step.target)
            if step.action == "uncheck" or (step.action == "click" and name in on):
                on.pop(name, None)
            else:
                on[name] = step.target
    found.append((len(check.steps), Step(action="wait", value="0"), dict(on)))  # what is on when the expectations are read
    return found


def ends_filtered(check: Check, goal: str) -> bool:
    """Whether a filter that ``check`` turned on is still on when its expectations are read."""
    return bool(_walk(check, goal)[-1][2])


def _given(before: Sequence[Step], scope: Locator) -> bool:
    """Whether a step of ``before`` did something inside ``scope`` that no later one of them took back."""
    standing: list[str] = []
    for step in before:
        if step.target is None or step.target.within != scope or step.action not in _ACTS:
            continue
        name = _name(step.target) if step.action in _PRESSES else ""  # typed into: done to it, and no name says what
        undone = next((n for n in reversed(standing) if name and (takes_back(n, name) or (n == name and step.action == "uncheck"))), None)
        if undone is not None:
            standing.remove(undone)
        else:
            standing.append(name)
    return bool(standing)


def acted_on(check: Check) -> list[tuple[Locator, str]]:
    """Each item a control was pressed inside and not taken back, with the name of the first control pressed there."""
    found: list[tuple[Locator, str]] = []
    for step in check.steps:
        scope = step.target.within if step.target is not None else None
        if scope is not None and step.action in _PRESSES and scope not in [s for s, _name_ in found] and _given(check.steps, scope):
            found.append((scope, _name(step.target)))
    return found


def alike_words(one: str, other: str) -> bool:
    """Whether a word of ``one`` is a form of a word of ``other``: "Pin" and "pinned entries are listed first"."""
    return any(_alike(word, of_other) for word in _words(one) for of_other in _words(other))


@dataclass(frozen=True)
class HiddenItem:
    """An item that a filter hides from a step inside it. ``sure``: whatever the app's own data is, because the check made it."""

    flag: str
    sure: bool


def hidden_item_flags(check: Check, goal: str, seen: str | None = None) -> list[str]:
    """A flag for each item a step of ``check`` acts inside while a filter is on and nothing gave the item what it keeps."""
    return [item.flag for item in hidden_items(check, goal, seen)]


def _in_no_item(steps: Sequence[Step], goal: str) -> list[tuple[int, Step]]:
    """The steps on something that is in no item of a list and is no filter, each with its place."""
    outside = [(n, s) for n, s in enumerate(steps) if s.target is not None and not is_filter(s.target, goal)]
    return [(n, s) for n, s in outside if s.target is not None and (s.target.within is None or s.target.within.role not in (None, *ITEM_ROLES))]


def given_outside(steps: Sequence[Step], what: str, goal: str) -> bool:
    """Whether one of ``steps`` that is in no item of a list is named after ``what``, or chooses it.

    A form may give an item what a control in the item gives it as well: a "Starred" box ticked before "Add", a "Note" field.
    """
    return any(alike_words(f"{_name(s.target)} {s.value or ''}" if s.action == "select" else _name(s.target), what) for _n, s in _in_no_item(steps, goal))


def _made_without_it(before: Sequence[Step], item: Locator, toggle: Locator, goal: str, seen: str | None) -> bool:
    """Whether ``before`` made ``item`` and gave it nothing that ``toggle`` keeps, so that no data of the app matters.

    Made: a part of its name was typed and a control outside every item was pressed then, before the filter was on. A control
    that is pressed with the filter on may send a form in which "Members only" is a field. An item ``seen`` names was there.
    """
    name = item.name or item.text or ""
    at = next((n for n, step in enumerate(before) if step.target is not None and _name(step.target) == _name(toggle)), len(before))
    sent = [n for n, s in _in_no_item(before, goal) if s.action in ("click", "press")]
    typed = [n for n, s in enumerate(before[:at]) if s.action == "fill" and (s.value or "").strip() and whole_words(s.value or "").search(name)]
    if not any(n < press < at for n in typed for press in sent) or any(press > at for press in sent):
        return False
    return _folded(name) not in _folded(seen or "") and not given_outside(before, " ".join(_kept_by(toggle, goal)), goal)


def hidden_items(check: Check, goal: str, seen: str | None = None) -> list[HiddenItem]:
    """The items of ``hidden_item_flags``. ``seen``: the text of the pages the draft read, when it is known."""
    if check.data is not None:
        return []  # other starting data may hold an item that already has the property
    found: list[HiddenItem] = []
    told: list[Locator] = []
    for at, step, on in _walk(check, goal)[:-1]:
        scope = step.target.within if step.target is not None else None
        if not on or scope is None or step.action not in _ACTS or scope in told:
            continue
        if is_filter(step.target, goal) or _given(check.steps[:at], scope):
            continue
        toggle = next((t for t in on.values() if _made_by_a_press(check, t, goal)), None)
        if toggle is None:
            continue  # it may keep what an item is before anything is pressed: "Active only"
        told.append(scope)
        sure = _made_without_it(check.steps[:at], scope, toggle, goal, seen)
        flag = (
            f"step {at + 1} acts inside {scope.describe()} while {toggle.describe()} is on, and no earlier step of this "
            f"check gave that item what the filter keeps: {HIDDEN_BY_FILTER}, so no correct app passes this check"
        )
        found.append(HiddenItem(flag if sure else f"{flag} {UNLESS_IT_HAS_THAT}", sure))
    return found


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
                gaps.append(
                    Gap(
                        f'{ACROSS}[{first_id}] and [{second_id}] {CANNOT_BOTH}: after the same steps [{first_id}] expects '
                        f'"{expectation.describe()}", and step {at} of [{second_id}] acts {where} it',
                        f"no correct app can pass this and [{first_id}]: step {at} needs what [{first_id}] expects to be gone after "
                        "the same steps. Change the steps so that nothing acts on or inside an element another check expects "
                        "to be hidden at that point",
                        second_id,
                        # "Exactly that one" is gone while a longer name is there, and the step may act on that (#346).
                        about=() if expectation.exactly else (first_id, second_id),
                    )
                )
                break
    return gaps


_NOT_SO = {"visible": "hidden", "checked": "unchecked"}


def opposites(checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """A gap for each two checks that do the same and expect the opposite of one element. Which of the two is wrong is not known
    to code, and a model that is asked could keep the wrong one, so a person reads it and no model is asked."""
    return [
        Gap(
            f'{ACROSS}[{first_id}] and [{second_id}] {OPPOSITE}: after the same steps [{first_id}] expects "{found[0][0].describe()}" and '
            f'[{second_id}] expects "{found[0][1].describe()}". Both pass only on what is shown for a moment',
            "",
            about=(first_id, second_id),
        )
        for at, (first_id, first) in enumerate(checks)
        for second_id, second in checks[at + 1 :]
        if (found := opposed(first_id, first, second_id, second))
    ]


def opposed(first_id: str, first: Check, second_id: str, second: Check) -> list[tuple[Expectation, Expectation]]:
    """What the two expect of one element that no page meets, after the same steps from the same start.

    The approval and the repair (``crew/checkfacts.py``) both ask this, and in a repair the answer ends the run: a failure is then
    the check's and not the app's. So the steps are compared as they are written, a capital letter too: "secret" and "Secret" are
    two passwords. All that is left out is the check's own id where the check names its data with it ("Buy milk adds-task").
    """
    if len(first.steps) != len(second.steps) or (first.login is False, first.data) != (second.login is False, second.data):
        return []
    theirs, mine = _typed_id(first_id, first), _typed_id(second_id, second)
    if [_without(step.describe(), theirs) for step in first.steps] != [_without(step.describe(), mine) for step in second.steps]:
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
