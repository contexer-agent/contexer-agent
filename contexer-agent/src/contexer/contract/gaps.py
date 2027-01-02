"""What a set of checks leaves out, read from the checks and the goal together (#299).

Twice, ten one-line bugs were seeded into a feature Contexer had built and its drafted checks replayed; both
times six were caught. The four that passed had the same shapes both times, and each is a check nobody wrote:

- the state was saved on hide and not on unhide: no check undid a change and then loaded the page again;
- the "Show hidden" toggle could not be turned off: no check pressed it twice;
- hiding a second card showed the first again: no check did the action to two items;
- the filter with nothing that matched showed a blank panel: every check made a match first.

Later runs added three more (#312). "Cancel saves the typed text" passed: no check typed, pressed Cancel and
expected the text gone. Two checks that cannot both pass, and a filter nothing reads while it is on, are read
in ``filters.py`` and listed here with the rest. And a pair is also read from the names the contract uses
("Mark applied" and "Undo applied"), which a fixed list of verbs missed.

A run on a goal with an "Edit note" button passed five more bugs (#326): an edit that was not saved, an edit box
that opened empty, a Cancel that deleted the note being edited, a second note that erased the first. No rule
started from an edit, or from "each". Those are read at the end of this file.

And a live draft left out two things its goal said: that a change is still there after a reload (#443; the first rule above
knew only a change that is undone), and two of the three values that are refused (#444).

``lint.py`` reads one check. These are about all the checks of a goal at once, so they are read here,
by code, from the names the checks press and the words of the goal. Each rule says nothing when it is not
sure: a control is a pair only by its name ("Hide A" and "Unhide A"), a toggle only by its role, its name or
the goal's own word for it, and a check covers a shape only when it also reads something (``no_errors``
alone reads nothing). A gap is said like a flag, where the checks are shown before approval, and it does not
refuse: a person may know the goal does not need it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.contract.amounts import (
    ask_for_a_number,
    cancels_a_number,
    letters_typed,
    no_cents,
    only_numbers,
    shows_as_another,
)
from contexer.contract.emptied import never_emptied
from contexer.contract.filters import (
    ACROSS,
    PAIRS,
    TAKES_BACK,
    Gap,
    _made_by_a_press,
    contradictions,
    is_filter,
    opposites,
    unread_filters,
)
from contexer.pagefacts import rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words
from contexer.verification.under import ITEMS, same_kind

NOT_AFTER_RELOAD = "nothing checks the undone state after a reload"
NEVER_OFF = "nothing checks turning"
NOT_TWICE = "to two items"
NO_EMPTY_STATE = "nothing checks the empty state"
NOT_CANCELLED = "nothing checks that what was typed is gone after"
NOT_REPLACED = "nothing checks that a saved edit replaces the old value"
NOT_OPENED_WITH = "nothing checks that the saved value is there to edit"
EDIT_NOT_CANCELLED = "nothing checks that a cancelled edit keeps the old value"
NOT_OWN_VALUE = "nothing checks that two items keep their own values"
NOT_KEPT = "nothing checks that a saved change is still there after the page is opened again"
NOT_REFUSED = "nothing checks that"
# For a check that is asked for because something has to be gone: alone, an empty page passes it (gone.py, #381).
_AND_WHAT_STAYS = " Expect also something that is still there then, by its role and its whole name, such as the heading of the list."

# A goal that says a state is kept. "still" and "stays" alone are said of too much else to count.
_KEPT = re.compile(r"\b(reload\w*|refresh\w*|persist\w*|remember\w*|surviv\w*)\b", re.IGNORECASE)
_PRESSES = ("click", "check", "uncheck")
# A control the goal names for leaving things as they were. What it cancels did not happen.
_CANCELS = ("cancel", "close", "dismiss", "discard")
# What a control is called that takes something away. A cancel right after it answers the question it asks.
TAKES_AWAY = ("delete", "remove", "clear", "erase")
_QUOTED = re.compile(r"""["'`“‘]([^"'`“”‘’]{2,40})["'`”’]""")
# A control whose own name says it switches something over a list.
_TOGGLE_WORDS = frozenset({"only", "toggle"})
_TOGGLE_NOUNS = r"(?:toggle|filter|switch|checkbox)"
_EMPTY_WORDS = re.compile(r"\b(no|nothing|none|empty|zero)\b", re.IGNORECASE)
_TREE_LINE = re.compile(r'^\s*- (\w+) "((?:[^"\\]|\\.)*)"', re.MULTILINE)


@dataclass(frozen=True)
class _Press:
    at: int  # its place among the steps, from 0
    action: str
    role: str
    name: str  # folded: lower case, single spaces
    target: Locator

    @property
    def verb(self) -> str:
        return self.name.split(" ", 1)[0]

    @property
    def item(self) -> str:
        return _verb_item(self.target)[1]

    @property
    def said(self) -> str:
        return self.target.describe()


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


def _verb_item(target: Locator) -> tuple[str, str]:
    """The verb and the item of what ``target`` names: ("hide", "card a") for "Hide Card A".

    A control that is the same on every item names its item by what it is ``within`` (#308): "Hide" within
    the article "Card A" is ("hide", "in card a"), so the same button in two cards is two items.
    """
    verb, _, item = _folded(target.name or target.text or target.label or "").partition(" ")
    scope = target.within
    inside = _folded((scope.name or scope.text or scope.label or scope.test_id or "") if scope is not None else "")
    inside += f" under {_folded(scope.under)}" if scope is not None and scope.under else ""  # the item of that list (#350)
    return verb, " ".join(part for part in (item, f"in {inside}" if inside else "") if part)


def _presses(check: Check) -> list[_Press]:
    found: list[_Press] = []
    for at, step in enumerate(check.steps):
        target = step.target
        name = _folded((target.name or target.text or target.label or "") if target is not None else "")
        if step.action in _PRESSES and target is not None and name:
            found.append(_Press(at, step.action, target.role or "", name, target))
    return found


Pairs = frozenset[tuple[str, str]]


def _named_pairs(checks: Sequence[tuple[str, Check]]) -> Pairs:
    """The verbs that undo each other by the names these checks use (#312): ("mark", "undo") for "Mark applied" and "Undo applied".

    ``PAIRS`` is a fixed list and missed that one. A name and the same name under "undo", "remove" or
    "delete" is a pair when the rest of the name has one other verb: beside "Add note" and "Edit note",
    which of them "Delete note" takes back is not sure, and nothing is said.
    """
    verbs: dict[str, set[str]] = {}
    for _id, check in checks:
        for target in _targets(check):
            verb, _, rest = _folded(target.name or "").partition(" ")
            if target.role and rest:
                verbs.setdefault(rest, set()).add(verb)
    found: set[tuple[str, str]] = set()
    for of_rest in verbs.values():
        back = [verb for verb in of_rest if verb in TAKES_BACK]
        made = [verb for verb in of_rest if verb not in TAKES_BACK]
        if len(back) == 1 and len(made) == 1:
            found.add((made[0], back[0]))
    return frozenset(found)


def _made_by(verb: str, other: str, pairs: Pairs = frozenset()) -> bool:
    """Whether ``other`` undoes ``verb``: "unhide" for "hide", "remove" for "add", and the pairs the names give."""
    return other == f"un{verb}" or (verb, other) in PAIRS or (verb, other) in pairs


def _undoes(first: _Press, second: _Press, pairs: Pairs = frozenset()) -> bool:
    """Whether ``second`` takes back what ``first`` did: the same item under the opposite verb, or a box unticked."""
    if first.name == second.name:
        return {first.action, second.action} == {"check", "uncheck"}
    same_kind = not first.role or not second.role or first.role == second.role
    if same_kind and first.target.within == second.target.within and _whole_name(first.name, second.name):
        return True  # "Remove pin" after "Pin": the whole name, under a word for taking back
    return same_kind and first.item == second.item and (_made_by(first.verb, second.verb, pairs) or _made_by(second.verb, first.verb, pairs))


def _whole_name(one: str, other: str) -> bool:
    """Whether one of the two names is the other under "undo", "remove" or "delete"."""
    return any(f"{word} {one}" == other or f"{word} {other}" == one for word in TAKES_BACK)


def _undone(presses: Sequence[_Press], pairs: Pairs = frozenset()) -> list[tuple[_Press, _Press]]:
    """Each press that takes back an earlier one of the same check, with the one it takes back."""
    found: list[tuple[_Press, _Press]] = []
    for position, press in enumerate(presses):
        earlier = next((p for p in presses[:position] if _undoes(p, press, pairs)), None)
        if earlier is not None:
            found.append((earlier, press))
    return found


def _reads(check: Check) -> bool:
    """Whether ``check`` reads an element of the page, or an answer: no errors, an address or a title says nothing of a list."""
    return any(e.target is not None or e.kind in ("status", "body") for e in check.expect)


def _not_after_reload(goal: str, checks: Sequence[tuple[str, Check]], pairs: Pairs = frozenset()) -> Gap | None:
    """A goal that says the state is kept, a check that undoes a change, and no check that then loads the page again."""
    if not _KEPT.search(goal):
        return None
    first: tuple[str, _Press, _Press] | None = None
    for check_id, check in checks:
        for made, undo in _undone(_presses(check), pairs):
            if _reads(check) and any(step.action == "goto" for step in check.steps[undo.at + 1 :]):
                return None
            first = first or (check_id, made, undo)
    if first is None:
        return None
    check_id, made, undo = first
    return Gap(
        f"{ACROSS}{NOT_AFTER_RELOAD}: [{check_id}] presses {undo.said} after {made.said}, and no check opens the page again after that",
        f"Add a check that presses {made.said}, then {undo.said}, then opens the page again with a goto step, and expects "
        f"what the page showed before {made.said} was pressed.",
    )


def _families(checks: Sequence[tuple[str, Check]], seen: str | None) -> dict[tuple[str, str], set[str]]:
    """The items each verb is offered for: (role, verb) -> the rest of each name, from the checks and the page read."""
    found: dict[tuple[str, str], set[str]] = {}
    named = [(t.role, *_verb_item(t)) for _id, check in checks for t in _targets(check) if t.role and t.name]
    named += [(role, *_folded(name.replace('\\"', '"')).partition(" ")[::2]) for role, name in _TREE_LINE.findall(seen or "")]
    for role, verb, item in named:
        if verb and item:
            found.setdefault((role or "", verb), set()).add(item)
    return found


def _targets(check: Check) -> list[Locator]:
    found = [s.target for s in check.steps] + [t for e in check.expect for t in (e.target, e.before, e.within)]
    found += [t.within for t in found if t is not None]  # the element a target is inside is named too (#308)
    return [t for t in found if t is not None]


def _is_toggle(press: _Press, goal: str, families: dict[tuple[str, str], set[str]], verbs: set[str]) -> bool:
    """Whether what ``press`` presses switches a view on and off: by its role, its name, or the goal's word for it.

    Never one of several like-named controls ("Save A", "Save B"), nor one half of a pair ("Hide A"): those
    change an item, and the way back is another control.
    """
    if len(families.get((press.role, press.verb), ())) > 1 or press.verb in verbs:
        return False
    if press.role == "switch" or _TOGGLE_WORDS & set(press.name.split()):
        return True
    name = re.escape(press.name).replace(r"\ ", r"\s+")
    quote = r"""["'`“”‘’]?"""
    said = rf"{quote}{name}{quote}\s+{_TOGGLE_NOUNS}\b|\b{_TOGGLE_NOUNS}\s+(?:(?:called|named|labelled|labeled)\s+)?{quote}{name}{quote}"
    return re.search(said, goal, re.IGNORECASE) is not None


def _paired_verbs(checks: Sequence[tuple[str, Check]], pairs: Pairs = frozenset()) -> dict[str, str]:
    """The verbs with their opposite among the names the checks use, for the same item: verb -> the one that makes the state."""
    items: dict[str, set[str]] = {}
    names: set[str] = set()
    for _id, check in checks:
        for target in _targets(check):
            if target.role and target.name:
                verb, item = _verb_item(target)
                items.setdefault(verb, set()).add(item)
                names.add(_folded(target.name))
    found: dict[str, str] = {}
    for verb, of_verb in items.items():
        for other, of_other in items.items():
            if _made_by(verb, other, pairs) and of_verb & of_other:
                found[verb], found[other] = verb, verb
    for name in names:  # a whole name under a word for taking back: "Pin" and "Remove pin"
        for word in TAKES_BACK:
            if f"{word} {name}" in names and name.split(" ", 1)[0] not in TAKES_BACK:
                verb = name.split(" ", 1)[0]
                found[verb] = found[word] = verb
    return found


def coverage_gaps(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None = None) -> list[Gap]:
    """What ``checks`` (id and check) get wrong or leave out together, of the shapes above. Empty when nothing is sure.

    ``seen`` is the text of the pages the draft read, when it is known: the controls it lists say whether the
    page has several items an action could be done to.
    """
    checks = [(check_id, check) for check_id, check in checks if check.steps]
    pressed = {check_id: _presses(check) for check_id, check in checks}
    families = _families(checks, seen)
    pairs = _named_pairs(checks)
    paired = _paired_verbs(checks, pairs)
    # First what cannot be: two checks no one app passes (filters.py). Then what is missing.
    gaps: list[Gap] = contradictions(checks)
    reload = _not_after_reload(goal, checks, pairs)
    if reload is not None:
        gaps.append(reload)
    kept = _change_not_kept(goal, checks)
    if kept is not None:
        gaps.append(kept)

    toggles: dict[str, _Press] = {}
    for presses in pressed.values():
        for press in presses:
            if press.name not in toggles and _is_toggle(press, goal, families, set(paired)):
                toggles[press.name] = press
    for name, toggle in toggles.items():
        off_again = False
        for check_id, check in checks:
            times = [p for p in pressed[check_id] if p.name == name]
            reads_else = any(e.target is not None and e.target != toggle.target for e in check.expect)
            off_again = off_again or (len(times) >= 2 and len(times) % 2 == 0 and reads_else)
        if not off_again:
            gaps.append(
                Gap(
                    f"{ACROSS}{NEVER_OFF} {toggle.said} off again: no check presses it a second time and then reads the page",
                    f"Add a check that presses {toggle.said}, presses it again, and expects what it had shown to be gone again "
                    f"(a `hidden` expectation on something only the switched-on view shows).{_AND_WHAT_STAYS}",
                )
            )

    # An action with a way back, done to one item in every check, on a page that has several.
    for verb in sorted({made for made in paired.values()}):
        used = [(check_id, {p.item for p in presses if p.verb == verb and p.item}) for check_id, presses in pressed.items()]
        used = [(check_id, items) for check_id, items in used if items]
        role = next((p.role for presses in pressed.values() for p in presses if p.verb == verb), "")
        several = len(families.get((role, verb), ())) > 1 or any(
            len(items) > 1 and any(used_items & items for _id, used_items in used) for items in families.values()
        )
        twice = any((len(items) > 1 or _typed_for_two(dict(checks)[check_id], verb)) and _reads(dict(checks)[check_id]) for check_id, items in used)
        if used and several and not twice:
            gaps.append(
                Gap(
                    f'{ACROSS}nothing does "{verb}" {NOT_TWICE}: every check presses it on one item, and the page has several',
                    f'Add a check that presses the "{verb}" control of two different items, one after the other, and expects '
                    "the result for both of them (the first must still be as it was left when the second is done).",
                )
            )

    # A toggle or a filter that every check switches on only after it made something for it to show.
    for name, toggle in toggles.items():
        on = [(check_id, check) for check_id, check in checks if any(p.name == name for p in pressed[check_id])]
        makes = [p for check_id, _check in on for p in pressed[check_id] if paired.get(p.verb) == p.verb]
        if not makes and is_filter(toggle.target, goal):
            # No pair among the names: what makes a match is a control named like what the filter keeps ("Add note").
            makes = [p for check_id, check in on for p in pressed[check_id] if p.name != name and _gives_a_match(check, p, toggle, goal)]
        if not makes:
            continue  # no check makes a match itself: nothing says what the starting data holds
        made = {p.name for p in makes}
        if not any(_with_nothing(check, any(p.name in made for p in pressed[check_id])) for check_id, check in on):
            gaps.append(
                Gap(
                    f"{ACROSS}{NO_EMPTY_STATE}: every check that presses {toggle.said} also presses {makes[0].said}, so what it shows with nothing that matches is never read",
                    f"Add a check that presses {toggle.said} and nothing else that changes an item "
                    f"and expects exactly what the page shows then: the empty message, or that no item is listed.{_AND_WHAT_STAYS}",
                )
            )
    gaps += unread_filters(goal, checks) + _never_cancelled(goal, checks, seen) + _edits(goal, checks) + _own_values(goal, checks, seen)
    gaps += never_emptied(plain(goal), [(check_id, check, _saved_in(check)) for check_id, check in checks], seen)
    return gaps + _not_refused(goal, checks) + letters_in_amounts(goal, checks, seen) + no_cents(plain(goal), _all_saved(checks), seen)


def _all_saved(checks: Sequence[tuple[str, Check]]) -> list[tuple[str, Check, list[Step]]]:
    """The checks that read something, each with what it puts into fields and saves."""
    return [(check_id, check, [step for step, _at in _saved_in(check)]) for check_id, check in checks if _reads(check)]


def letters_in_amounts(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None) -> list[Gap]:
    """``amounts.letters_typed`` of ``checks``."""
    return letters_typed(goal, checks, _all_saved(checks), seen)


def _typed_for_two(check: Check, verb: str) -> bool:
    """Whether ``check`` presses one control of ``verb`` twice, with another text typed before each press: "Save note" for two notes (#477).

    Between the two it presses only what it had pressed before the first one ("New note"), and no "Edit": that changes one item.
    """
    presses = _presses(check)
    for first in (p for p in presses if p.verb == verb):
        second = next((p for p in presses if p.at > first.at and p.target == first.target), None)
        if second is None:
            continue
        before, between = ({_folded(s.value or "") for s in steps if s.action == "fill"} for steps in (check.steps[: first.at], check.steps[first.at : second.at]))
        led_to, again = {p.name for p in presses if p.at < first.at}, {p.name for p in presses if first.at < p.at < second.at}
        if before and between - before - {""} and again <= led_to and not any(_EDIT_NAME.search(name) for name in again):
            return True
    return False


def _gives_a_match(check: Check, press: _Press, toggle: _Press, goal: str) -> bool:
    """Whether ``press`` alone is named like what the filter ``toggle`` keeps."""
    return bool(_made_by_a_press(check.model_copy(update={"steps": [check.steps[press.at]]}), toggle.target, goal))


def _never_cancelled(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None) -> list[Gap]:
    """A gap for each control the goal names that cancels, when no check types, presses it and expects the text gone (#312).

    Seen live: the goal named "Cancel", one check pressed it right after opening the text box, and the seeded
    bug "Cancel saves the typed text" passed green. Said only of a name the goal uses, and only where some
    check types into a field. Not of a Cancel that answers a question, which has nothing typed to lose: every check that
    presses it does so right after "Delete" or the like (#477).
    """
    if not any(step.action == "fill" and (step.value or "").strip() for _id, check in checks for step in check.steps):
        return []
    said: dict[str, str] = {}
    for _id, check in checks:
        for target in _targets(check):
            name = " ".join((target.name or target.text or "").split())
            if name and _folded(name).split()[0] in _CANCELS and whole_words(name).search(goal):
                said.setdefault(_folded(name), f'{target.role} "{name}"' if target.role else f'"{name}"')
    for quoted in _QUOTED.findall(goal):
        name = " ".join(quoted.split())
        if name and _folded(name).split()[0] in _CANCELS:
            said.setdefault(_folded(name), f'"{name}"')
    gaps: list[Gap] = []
    commas = any(_THOUSANDS.search(text) for row in rows_in(seen or "") for text in row.texts)
    letters = {gap.check_id for gap in letters_in_amounts(goal, checks, seen)}  # a right app may not be able to run those
    numbers, saved = only_numbers(checks, letters), _all_saved(checks)
    for name, control in said.items():
        answers = [_answers_a_question(check, press) for _id, check in checks for press in _presses(check) if press.name == name]
        if (answers and all(answers)) or any(check_id not in letters and ((_cancels_typed(check, name, commas) and not shows_as_another(check, saved, seen)) or _cancels_an_amount(check, name, saved, seen)) for check_id, check in checks):
            continue
        gaps.append(
            Gap(
                f"{ACROSS}{NOT_CANCELLED} {control}: no check types into a field, presses it and expects the typed text to be hidden",
                f"Add a check that opens what {control} belongs to, {ask_for_a_number(control, checks, saved, seen)}."
                if numbers
                else f"Add a check that opens what {control} belongs to, types a text no other check uses, presses {control}, and "
                "expects that text to be hidden (a `hidden` expectation on the text"
                f"{', a number with its commas as the page writes it' if commas else ''}). Where something was there before "
                f"(a saved note being edited), expect it to be visible still.{_AND_WHAT_STAYS}",
            )
        )
    return gaps


def _answers_a_question(check: Check, press: _Press) -> bool:
    """Whether ``press`` comes right after one of a control that takes something away. A wait between them is nothing done."""
    before = next((p for p in reversed(_presses(check)) if p.at < press.at), None)
    return before is not None and before.verb in TAKES_AWAY and all(step.action == "wait" for step in check.steps[before.at + 1 : press.at])


def _cancels_typed(check: Check, name: str, commas: bool) -> bool:
    """Whether ``check`` types a text, then presses the control called ``name``, and expects that text gone.

    ``commas``: the rows of the page have numbers with commas. "9999" is then never there, saved or not: it reads "9,999".
    """
    pressed = next((p.at for p in _presses(check) if p.name == name), None)
    if pressed is None:
        return False
    typed = [_as_typed(s.value or "") for s in check.steps[:pressed] if s.action == "fill" and (s.value or "").strip()]
    typed = [_with_commas(text) if commas else text for text in typed]
    for expectation in check.expect:
        target = expectation.target
        gone = expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)
        said = _folded(((target.text or target.name) if target is not None else None) or "")
        if gone and any(_has(said, text) or (not commas and _has(_as_typed(said), text)) for text in typed):
            return True
    return False


def proves_a_cancel(checks: Sequence[tuple[str, Check]], check: Check, seen: str | None) -> bool:
    """Whether ``check`` types an amount, cancels, and reads that the number of its row, as the others of ``checks`` say which, is as it was."""
    return any(_CANCEL_NAME.search(p.name) and _cancels_an_amount(check, p.name, _all_saved(checks), seen) for p in _presses(check))


def _cancels_an_amount(check: Check, name: str, saved: Sequence[tuple[str, Check, Sequence[Step]]], seen: str | None) -> bool:
    pressed = next((p.at for p in _presses(check) if p.name == name), None)
    return pressed is not None and cancels_a_number(check, pressed, saved, seen)


def _with_nothing(check: Check, makes: bool) -> bool:
    """Whether ``check`` reads the page with nothing that matches: it makes nothing, starts from other data, or expects an empty message.

    A check that makes a match and takes it back ends with nothing that matches too, but what it reads then is
    the item that came back, not the empty view: it does not count. ``makes``: whether it makes a match.
    """
    if not _reads(check):
        return False
    words = " ".join(str(v) for e in check.expect for v in ((e.target.text or e.target.name) if e.target else "", e.equals, e.contains) if v)
    return check.data is not None or not makes or _EMPTY_WORDS.search(words) is not None


def gap_flags(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None = None) -> list[str]:
    """``coverage_gaps`` as the lines a person reads, and before them what no model is asked about."""
    return [*(pair.flag for pair in opposites(checks)), *(gap.flag for gap in coverage_gaps(goal, checks, seen))]


# The gaps said with the name of a control, or an id, that changes with the checks. The marker is what stays the same.
_SAME_GAP = (NOT_REPLACED, NOT_OPENED_WITH, EDIT_NOT_CANCELLED, NOT_OWN_VALUE)
_CHECK_ID = re.compile(r"\[[^\]]*\]")
_ROLE_OF = re.compile(rf'(?<={NOT_CANCELLED} )\w+ (?=")')  # 'button "Cancel"' once a check names it, '"Cancel"' before


def open_gaps(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None = None) -> Counter[str]:
    """How many gaps of each kind ``coverage_gaps`` finds: a kind is what a flag says before its colon, with no check id.

    What follows the colon lists the checks and changes with each one that is added, while the gap stays.
    """
    said = [gap.flag.removeprefix(ACROSS) for gap in coverage_gaps(goal, checks, seen)]
    return Counter(next((marker for marker in _SAME_GAP if marker in flag), _ROLE_OF.sub("", _CHECK_ID.sub("", flag.split(": ")[0]))) for flag in said)


_EMPHASIS = re.compile(r"\*{2,3}|(?<=\S)\*|\*(?=\S)|(?<!\w)_{1,3}(?=\w)|(?<=\w)_{1,3}(?!\w)")


def plain(goal: str) -> str:
    """``goal`` without the marks of Markdown emphasis: an issue writes "must be **private**"."""
    return _EMPHASIS.sub("", goal)


# -- editing a saved value, and items that keep their own (#326) ----------------------------------------------------

_EDIT_NAME = re.compile(r"^\W*(?:edit|rename)\b", re.IGNORECASE)
_EDIT_ROLES = ("button", "link", "menuitem", None)
_CANCEL_NAME = re.compile(rf"^\W*(?:{'|'.join(_CANCELS)})\b", re.IGNORECASE)
_NOT_WORDS = r"(?:no|not|never|nobody|without|cannot|can['’]?t|don['’]?t|doesn['’]?t|instead\s+of)"
# An edit a user of the app makes. "edit" is said of much else (a form, a date, a video, an order to the coding agent), so
# it counts only after the words that give it to a user, or as a control the goal puts on the page. Silence otherwise.
_SAYS_EDIT = re.compile(r"\bedit(?:s|ed|ing)?\b(?![^.;:\n]{0,30}\bon\s+git)", re.IGNORECASE)
_BEFORE = 100  # characters read before the word, so a long goal is read once
_CLAUSE = re.compile(r"[.!?;:]\s|\n\s*(?:\n|[-*+•]\s|\d+[.)]\s)")
_NEGATED = re.compile(rf"\b{_NOT_WORDS}(?:\s+[\w'’]+){{0,3}}\s+[\"'`“‘]?$", re.IGNORECASE)
_WITH_EDIT = r"(?:add|create|make|write|post|view|see|read|open|save|delete|remove|archive|rename|reorder|share|update|list)"
_MAY = r"(?:can|could|may|able\s+to|(?:lets?|allows?)\s+(?:\w+\s+){1,2}?(?:to\s+)?|(?:want|wants|like|way|ability|option)\s+to)"
_A_USER_EDITS = re.compile(
    rf"(?<!who )\b{_MAY}\s*(?:(?:also|then|only|later|always|still|quickly|easily)\s+)?$"
    rf"|\b{_MAY}\b.*(?:,|/|&|\band|\bor|\bthen)\s*(?:(?:also|then|later)\s+)?$"
    rf"|\b{_WITH_EDIT}(?:ing)?\s*(?:,|/|&|,?\s+and|,?\s+or)\s*$"
    r"|\b(?:users?|members?|people|admins?|owners?|authors?)\s+$"
    r"|\bwhen\s+(?:they|I|you|we)\s+$",
    re.IGNORECASE | re.DOTALL,
)
_EDITING = re.compile(r"\b(?:when|while|support|supports|allow|allows|enable|cancel|cancels|cancelling|inline)\s+$", re.IGNORECASE)
_ITS_OBJECT = re.compile(r"editing\s+(?:an?|the|its?|them|their|one|my|of)\b", re.IGNORECASE)
_EDITED = re.compile(r"\b(?:can|could|may)\s+(?:(?:also|only|then|later|still)\s+)?be\s+(?:\w+\s*(?:,|and|or)\s*){0,3}$", re.IGNORECASE)
_NAMED_EDIT = re.compile(r"edit(?:\s+\w+)?[\"'`”’]?\s+(?:button|link|icon)\b", re.IGNORECASE)
# How a goal puts a control on the page, or uses it. "Hide the Edit button" and "make the Edit button blue" do neither.
_OFFERS = re.compile(
    r"\b(?:an|has|have|with|gets?|offers?|(?:press|click|tap|select|choos|us)(?:e|es|s|ing)?)\s+(?:(?:the|its|an?|on|small)\s+){0,2}[\"'`“‘]?$"
    r"|\b(?:has|have|with|gets?|offers?)\b.*(?:,|&|/|\band|\bor)\s*(?:an\s+)?[\"'`“‘]?$",
    re.IGNORECASE | re.DOTALL,
)
_TAKEN_AWAY = re.compile(r"\b(?:hid(?:e|es|den|ing)|remov(?:e|es|ed|ing)|disabl(?:e|es|ed|ing)|align|restyle|recolou?r|move|tooltip)\b", re.IGNORECASE)
_HIDES_IT = re.compile(rf"{_TAKEN_AWAY.pattern}[^.;:\n]{{0,40}}\bedit(?:\s+\w+)?[\"'`”’]?\s+(?:button|link|icon|form)\b", re.IGNORECASE)
# A goal that takes editing away: "remove the ability to", "stop letting users", "prevent users from". Between that word
# and the edit stand only words of who and of being able to, or other things a user does: "remove the old form and let
# users edit" takes away a form, and "no longer lose text when they edit" a loss.
_MODAL = r"(?:can|could|may|might|should|shall|must|will|would)"
_TAKES = (
    r"(?:remov(?:e|es|ed|ing)|disabl(?:e|es|ed|ing)|disallow\w*|forbid\w*|prohibit\w*|revok(?:e|es|ed|ing)|drop(?:s|ped|ping)?|eliminat\w+"
    r"|den(?:y|ies|ied|ying)|block(?:s|ed|ing)?|ban(?:s|ned|ning)?|prevent\w*|stop(?:s|ped|ping)?|los(?:e|es|ing)|unable|impossible|hid(?:e|es|den|ing)"
    r"|tak(?:e|es|en|ing)\s+away|get(?:s|ting)?\s+rid|(?:turn|switch)(?:s|es|ed|ing)?\s+off|no\s+longer"
    rf"|(?:no\s*body|no\s+one)(?:\s+else)?(?:\s+{_MODAL})?|no(?=\s+(?:way|ways|option|ability|possibility|permission|right)\b)"
    r"|(?:not|\w+n['’]t|never|without)(?=\s+(?:(?:be|being)\s+)?(?:able|allowed|permitted|have|let|letting|allow|allowing|permit)\b))"
)
_KEEPS_FROM = r"(?:keep(?:s|ing)?|kept|restrict\w*|barred|prevent\w*|stop(?:s|ped|ping)?|block(?:s|ed|ing)?)(?:\s+[\w'’-]+){0,4}?\s+from"
_TO_WHOM = (
    r"(?:the|an?|their|any|all|of|for|from|to|be|being|able|allowed|permitted|possible|have|having|let|letting|allow|allowing|permit|permitting"
    r"|ability|options?|possibility|permissions?|rights?|ways?|access|support|feature|functionality|other|else|them|(?:every|any)(?:one|body)"
    r"|buttons?|links?|icons?|forms?|controls?|that|which|lets|allows"  # "remove the button that lets users edit"
    r"|(?:users?|members?|people|persons?|customers?|admins?|owners?|authors?|guests?|visitors?|viewers?)['’]?s?)"
)
_ALSO_DOES = r"(?:add|creat|mak|writ|post|view|see|read|open|sav|delet|remov|archiv|renam|reorder|shar|updat|list)(?:e|ing)?(?:\s+\w+)?\s*(?:,\s*(?:and\b|or\b)?|/|&|\band\b|\bor\b)"
_TAKING = re.compile(rf"\b(?:{_KEEPS_FROM}|{_TAKES})", re.IGNORECASE)
_TAKEN_FROM_USERS = re.compile(rf"\b(?:{_KEEPS_FROM}|{_TAKES})(?:\s+{_TO_WHOM})*(?:\s+{_ALSO_DOES}(?:\s*{_ALSO_DOES})*)?\s*$", re.IGNORECASE)
# "Disable inline editing", "remove task editing": what is edited, before the word.
_EDITING_OF = re.compile(
    r"\b(?:remov|disabl|disallow|forbid|prohibit|drop|eliminat|block|turn(?:ing)?\s+off)\w*(?:\s+(?!(?:when|while|if|after|before|on|in|by|and|or|for)\b)[\w'’-]+){0,3}\s+$",
    re.IGNORECASE,
)
_NAMES_ABILITY = re.compile(r"\b(?:ability|option|possibility|permission|right|way)\s+to\s+$", re.IGNORECASE)
_IS_TAKEN = re.compile(
    r"edit(?:ing)?\b(?:(?!\b(?:that|which|whose|who|when|if|while|until|once|after|before|and|or)\b)[^.;:,\n]){0,60}?\b(?:is|are|be|been|gets?|becomes?)\s+"
    r"(?:disabled|blocked|forbidden|prohibited|prevented|disallowed|removed|impossible|turned\s+off|taken\s+away|(?:not|no\s+longer)\s+(?:allowed|possible|permitted|available|supported))\b",
    re.IGNORECASE,
)
_READ_ONLY = re.compile(r"\b(?:(?:read|view)[- ]?only|(?:un|non-?|not\s+|no\s+longer\s+)editable)\b(?!\s+(?:until|unless|while|by\s+default|at\s+first)\b)", re.IGNORECASE)
_NEAR_IT = 60  # characters around "read-only"
# "Prevent other users from editing my notes" says that I edit them.
_SOMEBODY_ELSE = re.compile(r"\b(?:others?|else|another|guests?|visitors?|viewers?|strangers?|anonymous|non-\w+)\b", re.IGNORECASE)
# "each card", "every entry". Not "every time" or "each click", which are about when.
_EACH = re.compile(
    r"\b(?:each|every)\s+(?!(?:time|second|minute|hour|day|night|week|month|year|other|change|click|press|keystroke|visit|load|reload|page|user|\d+)s?\b)\w+",
    re.IGNORECASE,
)
# What a list is made of. A form or a dialog a field is in is not an item.
_ITEM_ROLES = (*ITEMS, "treeitem")


def _is_gone(expectation: Expectation) -> bool:
    return expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)


# "8,100" on a page is the 8100 somebody typed.
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


_A_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _as_typed(text: str) -> str:
    return _THOUSANDS.sub("", _folded(text))


def _with_commas(text: str) -> str:
    """``text`` as a page with commas writes it, when it is a number: "9999.50" is "9,999.50"."""
    number = re.fullmatch(r"(\d{4,15})(\.\d+)?", text)
    return f"{int(number[1]):,}{number[2] or ''}" if number else text


def _has(text: str, value: str) -> bool:
    """Whether ``text`` has ``value``, and all of a number: "9102" is in "$9102.00", and not in "$19102" or "9102.5"."""
    if not _A_NUMBER.fullmatch(value):
        return value in text
    return re.search(rf"(?<![\d])(?<!\d[.,]){re.escape(value)}(?!\d|,\d{{3}}|\.\d*[1-9])", text) is not None


def _said_by(expectation: Expectation) -> list[str]:
    """The texts ``expectation`` names, folded, numbers without commas: of its element and of what it compares with."""
    named = [text for target in (expectation.target, expectation.before) if target is not None for text in (target.text, target.name)]
    return [_as_typed(text) for text in (*named, expectation.equals, expectation.contains) if text and text.strip()]


def _names_value(expectation: Expectation, value: str, others: Sequence[str] = ()) -> bool:
    """Whether ``expectation`` names ``value``, whole or a part of it that is in none of ``others``."""
    return any(_has(text, value) or (len(text) > 2 and text in value and not any(text in other for other in others)) for text in _said_by(expectation))


def _shows_value(check: Check, value: str, others: Sequence[str] = ()) -> bool:
    return any(not _is_gone(e) and e.kind not in ("url", "title") and _names_value(e, value, others) for e in check.expect)


@dataclass(frozen=True)
class _Edit:
    """The last edit of a check, the one its expectations are read after."""

    before: list[str]  # what was typed before the edit control was pressed
    typed: list[str]  # what was typed after it
    after: list[Step]  # every step after it


def opens_an_edit(step: Step) -> bool:
    """Whether ``step`` presses a control named for editing: the field it opens is filled by the app, not by the check."""
    return step.action == "click" and step.target is not None and _EDIT_NAME.search(step.target.name or step.target.text or "") is not None


# A field that keeps its text whatever is pressed: it looks for things, or orders them.
STAYS_FILLED = re.compile(r"\b(?:search|filter|find|look\s+up|query|sort(?:ed)?\s+by|group\s+by)\b", re.IGNORECASE)
_EMPTIES = re.compile(r"^\W*(?:delete|remove|clear|reset|discard)\b", re.IGNORECASE)
_SWITCHES = ("checkbox", "switch", "radio", "tab", "option")


def _called(target: Locator | None) -> str:
    return " ".join(v for v in (target.name, target.label, target.text, target.placeholder, target.test_id) if v) if target is not None else ""


def _may_save(step: Step) -> bool:
    """Whether ``step`` may keep what was typed: Enter, or a click on anything but a switch, a cancel, a delete or an edit."""
    if step.action == "press":
        return _folded(step.value or "") == "enter"
    if step.action != "click" or step.target is None or step.target.role in _SWITCHES:
        return False
    name = _called(step.target)
    return not opens_an_edit(step) and _CANCEL_NAME.search(name) is None and _EMPTIES.search(name) is None


def opened_after_a_save(steps: Sequence[Step], typed_at: int) -> bool:
    """Whether what step ``typed_at`` typed may have been saved and an edit opened after that, so the app filled the field.

    A button can be named anything ("Track", "Share"), and "Edit profile" may be the edit of a bio or of something
    else, so neither name is judged: a good check that is flagged is dropped, and its gap can then never close. The
    price is a hollow check with any other press before the edit ("Add photo"), which is not flagged.
    """
    opened = next((at for at in range(len(steps) - 1, typed_at, -1) if opens_an_edit(steps[at])), None)
    if opened is None or STAYS_FILLED.search(_called(steps[typed_at].target)):
        return False
    return any(_may_save(step) for step in steps[typed_at + 1 : opened])


def _typed(steps: Sequence[Step]) -> list[str]:
    return [_as_typed(step.value) for step in steps if step.action in ("fill", "select") and step.value and step.value.strip()]


# "Still there after a reload", "survives a refresh". Not "without reloading", nor a button that is called "Refresh".
_SAYS_KEPT = re.compile(
    r"\b(?:(?:after|across|upon|on|between|through|despite|survives?|survived|surviving)\s+(?:\w+\s+){0,2}?(?:reload|refresh)\w*|persist\w*"
    r"|remember(?:s|ed|ing)?\b(?!\s+me\b))",
    re.IGNORECASE,
)
_NOT_KEPT_BEFORE = re.compile(r"\b(?:no|not|never|nothing|without|cannot|\w+n['’]t|instead\s+of)\b[^,;]{0,40}$", re.IGNORECASE)


def says_kept(goal: str) -> bool:
    """Whether ``goal`` says that a change is still there after the page is opened again."""
    return any(_NOT_KEPT_BEFORE.search(_CLAUSE.split(goal[max(0, m.start() - _BEFORE) : m.start()])[-1]) is None for m in _SAYS_KEPT.finditer(goal))


def _saved_in(check: Check) -> list[tuple[Step, int]]:
    """Each step of ``check`` that puts a value into a field, and where the step is that may save it: the first one after it.

    Of two that fill the same field before that, the last. A box that searches or sorts saves nothing.
    """
    found: list[tuple[Step, int]] = []
    for at, step in enumerate(check.steps):
        if step.action not in ("fill", "select") or STAYS_FILLED.search(_called(step.target)):
            continue
        for later in range(at + 1, len(check.steps)):
            after = check.steps[later]
            if _may_save(after):
                found.append((step, later))
            if _may_save(after) or after.action == "goto" or (after.action == step.action and after.target == step.target):
                break
            if after.action == "click" and _CANCEL_NAME.search(_called(after.target)):
                break
    return found


def saved_and_seen(goal: str, check: Check) -> list[tuple[Step, int]]:
    """Those of :func:`_saved_in` whose value ``check`` then expects to be shown: the app has saved it when the check passes."""
    found: list[tuple[Step, int]] = []
    for step, at in _saved_in(check):
        value = _as_typed(step.value or "")
        # The message of a refusal may hold the value: "greater than 0". The goal quotes it.
        shown = [e for e in check.expect if not any(said != value and said in _as_typed(goal) for said in _said_by(e))]
        if value and _shows_value(check.model_copy(update={"expect": shown}), value):
            found.append((step, at))
    return found


def _change_not_kept(goal: str, checks: Sequence[tuple[str, Check]]) -> Gap | None:
    """A goal that says a change is kept, a check that saves a value and sees it, and none that sees one after the page is opened again (#443)."""
    if not says_kept(goal):
        return None
    first: tuple[str, str] | None = None
    for check_id, check in checks:
        for step, at in saved_and_seen(goal, check):
            if any(later.action in ("goto", "request") for later in check.steps[at + 1 :]):
                return None
            first = first or (check_id, step.value or "")
    if first is None:
        return None
    check_id, typed = first
    return Gap(
        f"{ACROSS}{NOT_KEPT}: [{check_id}] saves \"{typed}\" and reads it on the page it is on, so an app that never stores it passes",
        f"Add a check that saves a value no other check uses in the way [{check_id}] does, then opens the page again with a goto step, "
        "and expects that value to be shown.",
    )


# The values a goal refuses, in its own words, next to each other: "empty, zero or negative". One alone needs no list.
_REFUSABLE = {"empty": r"empty|blank|missing", "zero": r"zero|0", "negative": r"negative"}
_ANY_REFUSABLE = rf"(?:{'|'.join(_REFUSABLE.values())})"
_SEVERAL = re.compile(rf"\b{_ANY_REFUSABLE}\b(?:(?:\s*(?:,|/)\s*(?:(?:or|and|nor)\s+)?|\s+(?:or|and|nor)\s+)(?:an?\s+)?{_ANY_REFUSABLE}\b)+", re.IGNORECASE)
_REFUSES = re.compile(
    r"\b(?:reject\w*|refus\w+|invalid|errors?|warn\w*|(?:not|never|cannot|\w+n['’]t)\s+(?:be\s+)?(?:saved?|accept\w*|allow\w*|valid|possible|stored?|added?|submit\w*)"
    r"|(?:must|may|can|should)\s*(?:not|n['’]t)\s+be)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?;])[\"'”’]?\s+|\n+")
_SAID_VALUE = {
    "empty": ("an empty value", "an empty `value` in the fill step"),
    "zero": ("a zero value", 'the value "0"'),
    "negative": ("a negative value", 'the value "-5"'),
}


def _kind_of(value: str | None) -> str:
    """Which of the refusable values ``value`` is, or ''."""
    text = _as_typed(value or "")
    if not text:
        return "empty"
    try:
        number = float(text)
    except ValueError:
        return ""
    return "zero" if number == 0 else "negative" if number < 0 else ""


def _not_refused(goal: str, checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """Each of several values the goal refuses in one breath that no check saves, when a check saves anything (#444)."""
    named: list[str] = []
    for sentence in _SENTENCE.split(plain(goal)):
        if _REFUSES.search(sentence):
            for several in _SEVERAL.finditer(sentence):
                words = re.findall(rf"\b{_ANY_REFUSABLE}\b", several.group(), re.IGNORECASE)
                named += [kind for word in words for kind, said in _REFUSABLE.items() if re.fullmatch(said, word, re.IGNORECASE)]
    named = list(dict.fromkeys(named))
    saves = [(check_id, _kind_of(step.value)) for check_id, check in checks if _reads(check) for step, _at in _saved_in(check)]
    if not saves:
        return []
    tried = {kind: check_id for check_id, kind in reversed(saves) if kind}
    if untouched := _saves_an_untouched_form(goal, checks):
        tried.setdefault("empty", untouched)
    like = next((f"the same steps as [{tried[kind]}]" for kind in named if kind in tried), "a check that types it into that field, saves")
    return [
        Gap(
            f"{ACROSS}{NOT_REFUSED} {_SAID_VALUE[kind][0]} is refused: the goal names it, and no check saves it",
            f"Add a check with {like}, and {_SAID_VALUE[kind][1]}, and expect what the goal says is shown then.",
        )
        for kind in named
        if kind not in tried
    ]


def _saves_an_untouched_form(goal: str, checks: Sequence[tuple[str, Check]]) -> str:
    """The check that opens a form, types nothing, presses what another check saves it with, and expects words the goal quotes; '' for none.

    That is the empty value too. Not with an "Edit", whose form opens with a value in it.
    """
    savers = {_called(check.steps[at].target) for _id, check in checks for _step, at in _saved_in(check)} - {""}
    quoted = {_folded(said) for said in _QUOTED_LONG.findall(goal)}
    for check_id, check in checks:
        if any(step.action in ("fill", "select") or opens_an_edit(step) for step in check.steps):
            continue
        presses = [_called(step.target) for step in check.steps if step.action == "click"]
        if len(presses) > 1 and presses[-1] in savers and any(not _is_gone(e) and (quoted - {_folded(name) for name in presses}) & {_folded(said) for said in _said_by(e)} for e in check.expect):
            return check_id
    return ""


_QUOTED_LONG = re.compile(r"""["“]([^"“”\n]{4,160})["”]""")


def saves_nothing(check: Check, seen: str | None) -> Step | None:
    """The "Save" that ``check`` presses in a form it opened and put nothing into, when all it then expects was on the page before.

    None when anything it expects can fail for it: another text, something that is gone, an answer of the server.
    """
    page = _folded((seen or "").replace('\\"', '"'))
    opened = max((at for at, step in enumerate(check.steps) if opens_an_edit(step)), default=None)
    reads = [e for e in check.expect if e.kind != "no_errors"]
    if opened is None or not reads:
        return None
    after = check.steps[opened + 1 :]
    if any(step.action not in ("click", "goto", "wait") for step in after):
        return None
    saved = next((step for step in after if _may_save(step) and _SAVE_NAME.search(_called(step.target))), None)
    had = all(e.kind in ("visible", "text") and (said := _said_by(e)) and all(text in _as_typed(page) for text in said) for e in reads)
    return saved if had else None


_SAVE_NAME = re.compile(r"^\W*(?:save|update|apply|submit|confirm|done|ok)\b", re.IGNORECASE)


def _edit_of(check: Check) -> _Edit | None:
    opened = [at for at, step in enumerate(check.steps) if opens_an_edit(step)]
    if not opened:
        return None
    before, after = check.steps[: opened[-1]], check.steps[opened[-1] + 1 :]
    return _Edit(_typed(before), _typed(after), after)


def _cancelled(edit: _Edit) -> bool:
    """Whether a cancel is pressed after something was typed into the opened box."""
    typed = False
    for step in edit.after:
        typed = typed or step.action == "fill"
        name = (step.target.name or step.target.text or "") if step.target is not None else ""
        if typed and step.action == "click" and _CANCEL_NAME.search(name):
            return True
    return False


def _replaces(check: Check) -> bool:
    """Whether ``check`` saves another value over an old one, and expects the new one there and the old one not."""
    edit = _edit_of(check)
    return edit is not None and not _cancelled(edit) and _new_for_old(check, edit.typed, edit.before)


def _new_for_old(check: Check, new: Sequence[str], old: Sequence[str]) -> bool:
    new = [value for value in new if value not in old]
    if not any(_shows_value(check, value, old) for value in new):
        return False
    whole = any(e.kind in ("text", "value") and e.equals and _as_typed(e.equals) in new for e in check.expect)
    gone = [e for e in check.expect if e.target is not None and _is_gone(e) and _said_by(e)]
    # A value the app started with is not known here: anything named as gone counts for it.
    return whole or any(any(_names_value(e, value, new) for value in old) if old else True for e in gone)


def _types_over(check: Check) -> bool:
    """The same with no edit control among the names: one field filled twice, the second value for the first."""
    fills = [step for step in check.steps if step.action == "fill" and step.value]
    return any(
        first.target == second.target and _new_for_old(check, _typed([second]), _typed([first]))
        for at, first in enumerate(fills)
        for second in fills[at + 1 :]
    )


def _opens_with_value(check: Check) -> bool:
    """Whether ``check`` ends with the edit box open and nothing typed into it, and reads a value in it."""
    edit = _edit_of(check)
    if edit is None or any(step.action != "wait" for step in edit.after):
        return False
    for e in check.expect:
        if e.kind == "value" and (e.equals or e.contains or e.matches or "").strip():
            if not edit.before:
                return True  # a value the app started with
            typed = [at for at, s in enumerate(check.steps) if s.action in ("fill", "select") and (s.value or "").strip()]
            held = [at for at in typed if e.matches or _names_value(e, _as_typed(check.steps[at].value or ""))]
            if held and opened_after_a_save(check.steps, held[-1]):
                return True
    return False


def _keeps_old(check: Check) -> bool:
    """Whether ``check`` types over a saved value, cancels, and expects the saved one still there."""
    edit = _edit_of(check)
    if edit is None or not _cancelled(edit):
        return False
    if edit.before:
        return any(_shows_value(check, value, edit.typed) for value in edit.before if value not in edit.typed)
    # The value was there from the start, and its text is not known here: any text that is not the typed one counts.
    return any(
        (e.kind in ("visible", "text") or (e.kind == "count" and (e.min or 0) > 0)) and ((e.target is not None and e.target.text) or e.equals or e.contains)
        and not any(_names_value(e, value) for value in edit.typed)
        for e in check.expect
    )


def _taken_away(goal: str, at: int, word: str, before: str) -> bool:
    """Whether the edit named at ``at``, after ``before``, is one the goal takes from users."""
    if _TAKEN_FROM_USERS.search(before) or (word == "editing" and _EDITING_OF.search(before)):
        return True
    return (word == "editing" or _NAMES_ABILITY.search(before) is not None) and _IS_TAKEN.match(goal, at) is not None


def _edit_in_goal(goal: str) -> tuple[str | None, bool]:
    """How ``goal`` names an edit a user makes, and whether it takes editing away from everybody.

    The first is its control when it names one, "an edit", or None when it names none: an edit that is taken away
    is none. The second says that a control the checks name is no edit to ask for either.
    """
    quoted: dict[int, str] | None = None
    taken = any(
        _SOMEBODY_ELSE.search(goal, max(0, said.start() - _NEAR_IT), said.end() + _NEAR_IT) is None for said in _READ_ONLY.finditer(goal)
    )
    takes = _TAKING.search(goal) is not None or _IS_TAKEN.search(goal) is not None  # asked once: most goals take nothing away
    for found in _SAYS_EDIT.finditer(goal):
        at, word = found.start(), found.group().lower()
        before = _CLAUSE.split(goal[max(0, at - _BEFORE) : at])[-1]
        if takes and _taken_away(goal, at, word, before):
            taken = taken or _SOMEBODY_ELSE.search(before) is None
            continue
        if _NEGATED.search(before):
            continue
        if word == "edit":
            if quoted is None:
                quoted = {q.start(1): " ".join(q.group(1).split()) for q in _QUOTED.finditer(goal)}
            named = _NAMED_EDIT.match(goal, at) is not None
            if (at in quoted or named) and _OFFERS.search(before) and not _TAKEN_AWAY.search(before):
                return (f'"{quoted[at]}"' if at in quoted else "the edit control"), taken
            if at in quoted or named:
                continue
        if (
            _A_USER_EDITS.search(before)
            if word == "edit"
            else _EDITED.search(before)
            if word == "edited"
            else word == "editing" and (_EDITING.search(before) or _ITS_OBJECT.match(goal, at))
        ):
            return "an edit", taken
    return None, taken


def _edits(goal: str, checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """The gaps of an edit the goal or a check names: the new value for the old, the box that opens with it, and the cancel."""
    goal = plain(goal)
    in_goal, taken = _edit_in_goal(goal)
    if in_goal is None and (taken or _HIDES_IT.search(goal) or not any(_typed(check.steps) for _id, check in checks)):
        return []  # the goal takes editing or its control away, or no check types a value that could be edited
    named = [
        t
        for _id, check in checks
        for t in (*(s.target for s in check.steps), *(t for e in check.expect if not _is_gone(e) for t in (e.target, e.before)))
        if t is not None and t.role in _EDIT_ROLES and _EDIT_NAME.search(t.name or t.text or "")
    ]
    said = named[0].alone() if named else in_goal
    if said is None:
        return []
    held = [check for _id, check in checks]
    gaps: list[Gap] = []
    if not any(_replaces(check) or (not named and _types_over(check)) for check in held):
        gaps.append(
            Gap(
                f"{ACROSS}{NOT_REPLACED}: no check uses {said}, saves another value and expects the new one shown and the old one gone",
                f"Add a check that saves a text, uses {said} to change it to another text no other check uses, saves that, and "
                "expects the new text to be visible and the old one to be hidden.",
            )
        )
    if said == "an edit":
        return gaps  # no control is named: whether a box opens, or can be cancelled, is not known
    if not any(_opens_with_value(check) for check in held):
        gaps.append(
            Gap(
                f"{ACROSS}{NOT_OPENED_WITH}: no check uses {said} and then reads the value of the field, so a box that opens empty passes",
                f"Add a check that saves a text, uses {said} and ends there, and expects the field to hold that text (a `value` "
                "expectation on the field that `equals` the text). An expectation that the field is visible does not see an empty one.",
            )
        )
    cancel = _cancel_named(goal, checks)
    if cancel and not any(_keeps_old(check) for check in held):
        gaps.append(
            Gap(
                f"{ACROSS}{EDIT_NOT_CANCELLED}: no check uses {said}, types another text, presses {cancel} and expects the saved one to be there still",
                f"Add a check that saves a text, uses {said}, types another text no other check uses, presses {cancel}, and expects "
                "the saved text to be visible and the other one to be hidden.",
            )
        )
    return gaps


def _cancel_named(goal: str, checks: Sequence[tuple[str, Check]]) -> str:
    """The control for cancelling that a check presses or expects, or that the goal names; '' for none."""
    for _id, check in checks:
        for target in _targets(check):
            if target.role in _EDIT_ROLES and _CANCEL_NAME.search(target.name or target.text or ""):
                return target.alone()
    quoted = next((" ".join(q.split()) for q in _QUOTED.findall(goal) if _CANCEL_NAME.search(q)), "")
    return f'"{quoted}"' if quoted else ('"Cancel"' if re.search(r"\bCancel\b", goal) else "")


def _own_values(goal: str, checks: Sequence[tuple[str, Check]], seen: str | None) -> list[Gap]:
    """A gap when the goal says each item, a check types into one, and none expects two items to keep what each was given.

    Said only of a value typed ``within`` an item of a list, where the checks or the page name a second item:
    "each card has a Save button" gives a card no value, and what a pair of buttons does to two items is
    ``NOT_TWICE``. A check that expects both texts somewhere on the page does not say which item has which.
    """
    each = _EACH.search(goal)
    if each is None:
        return []
    into = [
        step.target.within
        for _id, check in checks
        for step in check.steps
        if step.action == "fill" and step.target is not None and step.target.within is not None and step.target.within.role in _ITEM_ROLES
    ]
    if not into:
        return []
    role = into[0].role
    known = {_folded(t.name) for _id, check in checks for t in _targets(check) if same_kind(t.role, role) and t.name}
    known |= {_folded(name.replace('\\"', '"')) for found, name in _TREE_LINE.findall(seen or "") if same_kind(found, role)}
    if len(known) < 2 or any(_two_own(check) for _id, check in checks):
        return []
    item = into[0].describe()
    return [
        Gap(
            f'{ACROSS}{NOT_OWN_VALUE}: the goal says "{each.group().split()[0].lower()}", and no check gives two of them a value and expects each value inside its own',
            f"Add a check that does for two different items what the checks do for {item}, with a different text for each, one after the "
            'other, and expects each text to be visible inside its own item (a target with "within" naming that item).',
        )
    ]


def _two_own(check: Check) -> bool:
    """Whether ``check`` types a text of its own into two items and expects each text inside its item."""
    kept: list[tuple[Locator, str]] = []
    for step in check.steps:
        scope = step.target.within if step.target is not None else None
        if step.action != "fill" or scope is None or not (step.value or "").strip():
            continue
        value = _as_typed(step.value or "")
        inside = [e for e in check.expect if not _is_gone(e) and scope in (e.within, e.target.within if e.target is not None else None)]
        if any(_names_value(e, value) for e in inside):
            kept.append((scope, value))
    return any(one[0] != other[0] and one[1] != other[1] for at, one in enumerate(kept) for other in kept[at + 1 :])
