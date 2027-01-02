"""Checks that pass whatever the code does, found by reading the check.

A check is proof only if it could have failed. Seen in a live run, four of eight drafted checks could not:
one typed into a box, cleared it and expected the box to be empty; one selected three sort orders and
expected the last to be selected; one pressed a chip twice and expected it not to be pressed; one typed a
filter, pressed "Clear filters" and expected the box to be empty, and never looked at the empty state it was
written for. They were shown for approval like any other check.

Whether a check has one of these shapes is a question about its steps and its expectations, so code answers
it and no model is asked. A flag is said beside the check wherever checks are read before approval. It does
not block: a person may know that reading a field back is the point. The rule is narrow on purpose, and a
check that reads anything else its steps could change gets no flag. Neither does a field the app empties
(type a task, press Enter, expect the box to be empty: that fails when the app does not clear it), nor a
page load that expects no errors under a description that says just that (``coverage.py`` calls it an
honest smoke check, and takes out the ones whose description claims more).

Two flags are about one expectation, not the whole check, and name it (#278). A read-back beside
expectations that read something else: the check can fail, that expectation cannot. And an attribute that
states its own verdict (``data-company-order-valid="true"``, ``data-sort-order="company-asc"``) where no page
the draft was given has the attribute or the test id it is read from: a coding agent passes it by writing
the attribute, whatever the list looks like. Which pages a draft was given is known only where it was just
drafted; the text of those pages is passed in as ``seen``. Without it (``contract approve`` on a contract
drafted earlier, a draft from the goal alone, a page cut at its size limit) the verdict shape is still
flagged, in words that claim less: the flag is shown and never refuses, so saying it costs a line, and not
saying it would leave the one place a contract is approved by hand without it.

One flag is the other way round: an expectation that cannot pass (#284). Seen in a live draft for "the sort
control has a Company Z-A option": ``text "Company Z-A" is visible``. An option of a select is never visible to
the browser while the list is closed, and the browser draws an open list outside the page, so no change to
the code passes it; two repair turns were spent finding that out. It is flagged when the page the draft read
lists the text as an option of a select and shows it nowhere else, and, in words that claim less, when the
goal calls the text an option or the target is ``role: option`` with no step that could open a list. The
flag names the form that does say it: a count of the option.

An ``order`` read from one element cannot pass either (#288): seen live, ``text "Zeta Labs" in descending order
by text``. And a step on a placeholder, a label or a test id that no page the draft read has cannot run
(#287): seen live, ``fill field with placeholder "Search opportunities"`` on a page whose one field has
another placeholder, in four of five checks. Both are read from the check and the pages, before any model.

Two more are read from the names alone. A role's name that is whole words of another name the contract uses
(``button "Save"`` beside ``button "Save draft"``): the runner takes the element called exactly that first,
and where there is none the longer one stands for it (#298). Names the runner tells apart ("Save A" and
"Unsave A": it never matches inside a word) are no pair. Nor is "Delete" in the card of a note, beside a "Delete
note" that no check looks for in an item. It is said once for a contract, by the first check that has it (#478).
And a ``visible`` text that is in the name of what a step of the same check acts on, or of what the check also
expects (#299): seen live, ``text "Frontend Developer 2" is visible`` in three checks that press ``button "Save
Frontend Developer 2"``. It held before the steps ran, so it is said in words that claim that much and no more.

A mark on one item is the same mistake from further away (#299): ``text "Hidden" is visible`` for a badge on a
card, on a page with a "Show hidden" button and a heading "Hidden and niche matches". The badge was taken off
and the check passed. A bare text the goal itself uses, which a longer name of the contract or of the page the
draft read also holds, is flagged with the form that says where the mark is: a ``count`` of it ``within`` the
item. A text the goal does not use is left alone: "Card B is still there" is expected to hold before and after.

One is of the whole check again (#381, ``gone.py``): everything it expects is that something is gone, which an empty page
passes. What it lacks is something that must still be there, and that held before the steps like all that stays. So a text
that names a row of the page, or another item typed into the same field, is not flagged for it in a check that expects
something else to be gone. And one that expects a list to be visible when nothing is left in it is flagged (#476).

Three flags are for a check no correct app can pass: a step inside an item while a filter the check turned on
hides it (#312, ``filters.py``), a word of the check's own data counted as the mark it looks for (#321), and an
order that puts what the goal lists first after the rest (#322; both ``owndata.py``). So is a value of a row that no
step touches, where the page the draft read says another one (#404, ``contract/untouched.py``). What all the checks of a goal leave out together, and two checks that cannot
both pass, are read in ``gaps.py`` and listed here after the last check. Which of all these stop ``--yes`` is in ``kinds.py`` (#317).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from contexer.contract.coverage import about_loading_or_errors, smoke_check
from contexer.contract.everyitem import every_item_flags
from contexer.contract.filters import hidden_item_flags
from contexer.contract.gaps import TAKES_AWAY, gap_flags, opened_after_a_save, saves_nothing
from contexer.contract.gone import (
    ONLY_GONE,
    ONLY_SAYS_GONE,
    another_stays,
    empty_lists,
    held_all_the_time,
    only_says_gone,
)
from contexer.contract.itself import itself_flags, never_changes_flags
from contexer.contract.models import Contract
from contexer.contract.openform import form_flags
from contexer.contract.owndata import (
    held_by_own_name,
    order_already_flags,
    order_flags,
    own_name_flags,
    undecided_orders,
)
from contexer.contract.plainrow import item_flags
from contexer.contract.samename import several_flags, two_lists_flags
from contexer.contract.untouched import OtherValue, value_nobody_changes
from contexer.pagefacts import rows_in, was_cut
from contexer.verification.checks import Check, Expectation, Locator, Step, count_option, whole_words
from contexer.verification.under import ITEMS

READS_BACK = "it only reads back what its own steps typed or selected, so it passes whatever the app does with that"
UNDONE = "its steps put the control back as it began and it reads only that control, so nothing the steps did in between is looked at"
ONLY_NO_ERRORS = "it expects only that nothing errors, so it passes whatever the page shows"

READS_BACK_ONE = "only reads back what a step of this check typed or selected, so this one expectation passes whatever the app does with that"
NO_PAGE_HAS = "on no page the draft read"
WRITES_IT = "and the value is a verdict, so a coding agent passes this by writing the attribute, whatever the page shows"
MAY_BE_WRITTEN = "the value is a verdict, so unless the app already sets it from what it shows, a coding agent passes this by writing the attribute"
OPTION_CANNOT_PASS = "an option of a select is not visible until the list is open, so this cannot pass unless the change shows that text elsewhere too; count the option instead"
ORDER_OVER_ONE_TEXT = "a text names one item and an order of fewer than two items fails, so this cannot pass unless every item holds that text; target every item of the list instead: a test id or a role that each item has"
ORDER_OVER_ONE_SEEN = "the draft read one such element, and an order of fewer than two fails; unless the change makes it one for each item, target every item of the list: a test id or a role that each item has"
STEP_NOT_ON_PAGE = "on no page the draft read and the goal does not name it, so this step cannot run unless the change adds it"
STEP_MAY_NOT_BE_THERE = "on no page the draft read and the goal does not name it; unless the change adds it or an earlier step of this check opens it, this step cannot run"
NAME_IN_ANOTHER = "which these checks name too: on a page where nothing is called exactly the shorter name, the longer one is used in its place"
HELD_BEFORE = "needs that on the page and its name holds this text, so this held before the steps ran: it passes unless the steps take the text away"
ADDS_NOTHING = "which this check also expects, holds this text in its name: this passes whenever that one does"
HELD_ELSEWHERE = "holds this text too, so this passes wherever that is shown, with or without the mark the goal means"
SAVES_NOTHING = "in a form this check opened and puts nothing into, and all it expects then was on the page before: it passes also when that does nothing"
NOBODY_CHANGES = "and no step of this check changes it, so this cannot pass while that row stays as it is"
OPTION_MAY_NOT_PASS = "if this is an option of a select it is not visible until the list is open, and then this cannot pass; count the option instead"

# A value that says how it went instead of what is there. A compound is one when any of its words is:
# "company-asc", "is-sorted", "date_desc".
_VERDICTS = frozenset("true false valid invalid sorted unsorted ascending descending asc desc ok yes no pass passed correct".split())
_VALUE_WORD = re.compile(r"[a-z0-9]+")
_TEST_ID_IN_CSS = re.compile(r"""data-testid\s*=\s*["']?([^"'\]\s]+)""")
# One line of the ARIA tree a page is read as (observer/playwright.py): its indent, its role and its name.
_TREE_LINE = re.compile(r'^(\s*)- (\w+)(?: "((?:[^"\\]|\\.)*)")?')
_QUOTE = r"""["'`“”‘’]?"""

# The states a press switches on and a second press switches off.
_TOGGLE_ATTRIBUTES = {"aria-pressed", "aria-checked", "aria-expanded", "aria-selected", "data-state"}
_PRESSES = {"click", "check", "uncheck"}
# A control whose own name says it puts things back: pressing it after typing is the release of the press.
_PUTS_BACK = re.compile(r"\b(clear|reset|undo)\b", re.IGNORECASE)
# How a flag line starts wherever a check is described, in the column of `do:` and `expect:`.
FLAG_LABEL = "flag:   "


def check_flags(
    check: Check, description: str = "", *, seen: str | None = None, goal: str = "", others: Sequence[Locator] = (), beside: Sequence[Check] = ()
) -> list[str]:
    """Why ``check`` may pass whatever the code does; empty when it reads anything its steps could change.

    ``description`` is what the check is said to prove. A bare page load that expects no errors is not
    flagged under a description that claims only that.

    ``no_errors`` reads nothing of what a goal describes, so it is left out before the others are looked at:
    every expectation that is left must be one of the shapes for the check as a whole to be flagged.

    ``seen`` is the text of the pages the draft was given and ``goal`` the goal it was drafted for: an
    attribute or a test id found in either is not called invented. ``seen`` of None or nothing: not known.
    ``others``: the targets the other checks of the contract name (``named_targets``), for a name that is
    whole words of another. ``beside``: the checks of the contract, for an order that two of them prove together.
    """
    reads = [e for e in check.expect if e.kind != "no_errors"]
    # Last, what no correct app can pass: a step inside an item a filter of this check hides (filters.py), and one inside an item
    # that the page does not have, when the work leaves its rows as they are (plainrow.py).
    absent = _steps_not_seen(check.steps, seen, goal) + list(_names_in_another(check, others).values()) + hidden_item_flags(check, goal)
    absent += item_flags(check, seen) + several_flags(check, seen, goal) + two_lists_flags(check, seen, goal)
    absent += every_item_flags(check, seen, goal) + itself_flags(check) + never_changes_flags(check, f"{goal}\n{description}")
    absent += own_name_flags(held_by_own_name(check, goal)) + [flag for _e, flag in order_flags(check, goal)]  # owndata.py
    absent += order_already_flags(check, goal, beside) + [flag for _e, flag, _ask in undecided_orders(check, goal)]
    if not reads:
        honest = smoke_check(check) and bool(description.strip()) and about_loading_or_errors(description)
        return ([] if honest else [ONLY_NO_ERRORS]) + absent
    back = [e for e in reads if _reads_back(check.steps, e)]
    if len(back) == len(reads):
        flags = [READS_BACK]
    elif all(e in back or _undone(check.steps, e) for e in reads):
        flags = [UNDONE]
    else:  # the check reads something else as well: only these expectations cannot fail
        flags = [f'"{e.describe()}" {READS_BACK_ONE}' for e in back]
    flags += [flag for flag in (_states_its_verdict(e, seen, goal) for e in reads) if flag]
    flags += [flag for flag in (_option_not_seen(check.steps, e, seen, goal) for e in reads) if flag]
    flags += [flag for flag in (_order_over_one(e, seen) for e in reads) if flag]
    flags += [flag for _e, _other, flag in values_nobody_changes(check, seen, goal)] + form_flags(goal, check, seen)
    flags += [flag for _e, flag in held_all_the_time(check, seen, goal) + empty_lists(check, goal, seen)]
    if (saved := saves_nothing(check, seen)) is not None:
        flags.append(f"{saved.describe()} is pressed {SAVES_NOTHING}")
    # That a row is still there is the point in a check that expects something to be gone (#381).
    flags += [flag for e in reads if not another_stays(check, e, seen) and (flag := _was_there(check, e, seen, goal, others))]
    if flag := nothing_stays(check, seen, goal):
        flags.append(flag)
    return list(dict.fromkeys(flags + absent))


def cannot_fail(
    check: Check, description: str = "", *, seen: str | None = None, goal: str = "", others: Sequence[Locator] = ()
) -> list[tuple[Expectation, str]]:
    """The expectations of ``check`` that hold whatever its steps do, each with its flag: what goes back to the drafting model.

    A read-back beside other expectations, and a ``visible`` text that held before the steps or that
    something else on the page holds. The check as a whole can fail; these cannot. A check that is flagged as
    a whole is not here: there is no one expectation to say it of.
    """
    reads = [e for e in check.expect if e.kind != "no_errors"]
    back = [e for e in reads if _reads_back(check.steps, e)]
    found: list[tuple[Expectation, str]] = []
    for expectation in reads:
        if expectation in back:
            if len(back) < len(reads) and not all(e in back or _undone(check.steps, e) for e in reads):
                found.append((expectation, f'"{expectation.describe()}" {READS_BACK_ONE}'))
            continue
        flag = _was_there(check, expectation, seen, goal, others)
        if flag:
            found.append((expectation, flag))
    return found


def nothing_stays(check: Check, seen: str | None, goal: str) -> str:
    """The flag for a check that an empty page passes, because it only says what is gone (#381); '' for any other.

    Not beside ``gone.py: ONLY_GONE``, which asks for the same and for more: something the page did not have before.
    """
    if not only_says_gone(check) or any(ONLY_GONE in flag for _e, flag in held_all_the_time(check, seen, goal)):
        return ""
    return ONLY_SAYS_GONE


def _was_there(check: Check, expectation: Expectation, seen: str | None, goal: str, others: Sequence[Locator]) -> str:
    """The flag for a text that was on the page before the steps, or that another element holds; '' for any other."""
    return _held_before(check, expectation) or _held_elsewhere(check, expectation, seen, goal, others)


def values_nobody_changes(check: Check, seen: str | None, goal: str = "") -> list[tuple[Expectation, OtherValue, str]]:
    """The expectations on a row no step touches that say another value than the page the draft read, each with its flag (#404)."""
    rows = rows_in(seen or "")
    found: list[tuple[Expectation, OtherValue, str]] = []
    for expectation in check.expect if rows else ():
        other = value_nobody_changes(check, expectation, rows, goal)
        if other is not None:
            flag = f'"{expectation.describe()}": the page says "{other.shown}" now, in the row "{other.name}", {NOBODY_CHANGES}'
            found.append((expectation, other, flag))
    return found


def scoped_count(text: str) -> str:
    """The expectation that says an item carries the mark ``text``, as it is written in a check: counted inside the item."""
    target, within = {"text": text}, {"role": "listitem", "name": "<the item's name>"}
    return json.dumps({"kind": "count", "target": target, "within": within, "min": 1}, ensure_ascii=False)


def _held_elsewhere(check: Check, expectation: Expectation, seen: str | None, goal: str, others: Sequence[Locator]) -> str:
    """The flag for a bare ``visible`` text of the goal that another name on the page holds (#299); '' for any other.

    The text is whole words of the goal, so it is something the goal adds or marks, and it is a part of a
    longer name: of a role the contract names, or of a line of the page the draft read. A text is found as a
    part of any text, whatever its case, so the check passes on that element alone. Not said of a text the
    goal does not use ("Card B" must still be there), nor after a ``dismiss_dialog``.
    """
    target = expectation.target
    said = " ".join(((target.text if target is not None else "") or "").split())
    text = _folded(said)
    if expectation.kind != "visible" or len(text) < _MIN_HELD_TEXT or any(s.action == "dismiss_dialog" for s in check.steps):
        return ""
    if whole_words(said).search(goal) is None:
        return ""
    own = [t for t in _targets(check) if t.role and t.name]
    holder = next((t.describe() for t in [*own, *others] if text in _folded(t.name or "") and text != _folded(t.name or "")), "")
    if not holder:
        for line in (seen or "").splitlines():
            found = _TREE_LINE.match(line)
            name = (found[3] or "").replace('\\"', '"') if found else ""
            if found and text in _folded(name) and text != _folded(name):
                holder = f'{found[2]} "{name}"'
                break
    if not holder:
        return ""
    return f'"{expectation.describe()}": {holder} {HELD_ELSEWHERE}; count it inside the item it marks: {scoped_count(said)}'


def named_targets(contract: Contract) -> list[Locator]:
    """Every target of ``contract`` that is a role and a name, for ``check_flags(others=...)``."""
    return [t for c in contract.criteria if c.check is not None for t in _targets(c.check) if t.role and t.name]


def _targets(check: Check) -> list[Locator]:
    found = [s.target for s in check.steps] + [t for e in check.expect for t in (e.target, e.before, e.within)]
    found += [t.within for t in found if t is not None]  # the element a target is inside is named too (#308)
    return [t for t in found if t is not None]


def _names_in_another(check: Check, others: Sequence[Locator]) -> dict[tuple[str, str], str]:
    """A flag for each role and name of ``check`` that is whole words of longer names of the same role (#298), by that role and name.

    The longer names are of this check's own or of ``others``. A name is compared as the runner matches it
    (``whole_words``), so "Save A" beside "Unsave A" is no pair: the runner does not take one for the other.
    A ``count`` or an ``order`` is over every element that holds the name, on purpose: its target is never the
    shorter name of a pair. With ``before`` an order names two items, one with each (#579). Nor is a name looked
    for in an item, where no check looks for the longer one in an item (#478).
    """
    own = [t for t in _targets(check) if t.role and t.name]
    one = [s.target for s in check.steps] + [e.target for e in check.expect if e.kind not in ("count", "order") or e.before] + [e.before for e in check.expect]
    found: dict[tuple[str, str], str] = {}
    for short in (t for t in one if t is not None and t.role and t.name):
        name, wanted = " ".join((short.name or "").split()).casefold(), whole_words(short.name or "")
        longer = [t for t in [*own, *others] if t.role == short.role and " ".join((t.name or "").split()).casefold() != name and wanted.search(t.name or "")]
        said = list(dict.fromkeys(t.describe() for t in longer if _in_an_item(t) or not _in_an_item(short)))
        if said:
            found.setdefault((short.role or "", name), f"{short.describe()} is whole words of {' and '.join(said[:_MAX_LONGER])}, {NAME_IN_ANOTHER}")
    return found


def _in_an_item(target: Locator) -> bool:
    """Whether ``target`` is looked for within one item of a list. A dialog or a region is none."""
    return target.within is not None and (not target.within.role or target.within.role in ITEMS)


# How many of the longer names one flag lists.
_MAX_LONGER = 3
# A text shorter than this is in too many names to say anything of.
_MIN_HELD_TEXT = 3


def _held_before(check: Check, expectation: Expectation) -> str:
    """The flag for a ``visible`` text that was on the page before the steps ran (#299); '' for any other.

    The text is in the name of what a step of this check acts on: the step needs that element, so its name
    was there first. Or it is in the longer name of what the check also expects to see. Not said after a
    ``dismiss_dialog``: "cancelling keeps the item" is a check that the text stays. Nor for a step that begins to
    take the item away ("Delete Buy milk", then the page's own "Cancel"): that it is there still says something (#481).
    """
    target = expectation.target
    text = _folded((target.text if target is not None else "") or "")
    if expectation.kind != "visible" or len(text) < _MIN_HELD_TEXT or any(s.action == "dismiss_dialog" for s in check.steps):
        return ""
    for step in check.steps:
        if step.target is not None and text in _folded(_name(step)) and not step.target.test_id and not _takes_away(step, text):
            return f'"{expectation.describe()}": {step.describe()} {HELD_BEFORE}'
    for other in check.expect:
        held = other.target
        if other is expectation or other.kind != "visible" or held is None:
            continue
        name = _folded(held.name or held.text or "")
        if text in name and text != name:
            return f'"{expectation.describe()}": {held.describe()}, {ADDS_NOTHING}'
    return ""


def _takes_away(step: Step, item: str) -> bool:
    """Whether ``step`` presses a control that is named after taking ``item`` away: "Delete Buy milk"."""
    verb, _, rest = _folded(_name(step)).partition(" ")
    return step.action == "click" and verb in TAKES_AWAY and item in rest


def _order_over_one(expectation: Expectation, seen: str | None) -> str:
    """The flag for an ``order`` read from one element, which fails by rule; '' for any other.

    A ``text`` target names one item of the list, whatever the page holds: said as certain, with or without a
    page. A test id the page the draft read has exactly once (the list itself, not its items) is said in
    words that claim less: the change may make it one for each item. A test id no page has is the goal's to add.
    """
    target = expectation.target
    if expectation.kind != "order" or target is None or expectation.before is not None:
        return ""  # with `before` each of the two is one element, on purpose
    if target.text:
        return f'"{expectation.describe()}": {ORDER_OVER_ONE_TEXT}'
    pages = (seen or "").strip().lower()
    if not target.test_id or not pages or was_cut(pages):
        return ""
    once = pages.count(f'data-testid="{target.test_id}"'.lower()) == 1
    return f'"{expectation.describe()}": {ORDER_OVER_ONE_SEEN}' if once else ""


# A step after which the page may hold what it did not hold when it was read.
_MAY_OPEN = {"click", "goto", "press", "select", "check", "uncheck", "hover", "upload"}


def _steps_not_seen(steps: list[Step], seen: str | None, goal: str) -> list[str]:
    """A flag for each step target whose placeholder, label or test id is on no page the draft read (#287).

    Only where the pages were read whole: with none, or one cut at its size limit, nothing is said. What the
    goal names is the goal's to add. A placeholder or a label is looked for anywhere in what was read, as a
    part of a line and whatever its case, the way the browser matches it; a test id as the page writes it. A
    role or a text target is found by a name the browser computes, and is left to the replay.
    Each target once: three steps on one missing field are one flag.
    """
    pages = _folded((seen or "").strip())
    if not pages or was_cut(pages):
        return []
    said = _folded(goal)
    flags: list[str] = []
    told: list[object] = []
    for position, step in enumerate(steps):
        target = step.target
        if target is None or target in told:
            continue
        if target.test_id:
            what, there = "test id", f'data-testid="{target.test_id}"'.lower() in pages or _named(target.test_id, goal)
        elif target.placeholder or target.label:
            name = _folded(target.placeholder or target.label or "")
            what, there = ("placeholder" if target.placeholder else "label"), name in pages or name in said
        else:
            continue
        if there:
            continue
        told.append(target)
        opened = any(earlier.action in _MAY_OPEN for earlier in steps[:position])
        flags.append(f'"{step.describe()}": the {what} is {STEP_MAY_NOT_BE_THERE if opened else STEP_NOT_ON_PAGE}')
    return flags


def select_options(seen: str) -> list[str]:
    """The options of the selects in ``seen``, the text of a page: the ARIA tree lists them under a combobox."""
    return _options(seen)[0]


def _options(seen: str) -> tuple[list[str], list[str]]:
    """The names of the options under a combobox (a select), and of every other option (a list the page draws)."""
    of_select: list[str] = []
    others: list[str] = []
    above: list[tuple[int, str]] = []  # the lines this one is under: indent and role
    for line in seen.splitlines():
        found = _TREE_LINE.match(line)
        if found is None:
            continue
        indent, role = len(found[1]), found[2]
        while above and above[-1][0] >= indent:
            above.pop()
        if role == "option":
            (of_select if above and above[-1][1] == "combobox" else others).append((found[3] or "").replace('\\"', '"'))
        above.append((indent, role))
    return of_select, others


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


def _option_not_seen(steps: list[Step], expectation: Expectation, seen: str | None, goal: str) -> str:
    """The flag for a ``visible`` expectation on an option of a select, which cannot pass; '' for any other.

    A target is matched as a part of a name, so ``text "Company"`` is every option that contains it. Said as
    certain only when the page the draft read lists it as an option of a select and shows the text nowhere
    else. An option the goal asks for is not on that page yet: then the goal's own word for it ("a Company Z-A
    option") on a page with a select, or ``role: option`` with no click that could open a list the page
    draws itself, is flagged in words that claim less. A page that was read whole and has no select: no flag.
    """
    target = expectation.target
    if expectation.kind != "visible" or target is None:
        return ""
    by_role = target.role == "option"
    wanted = _folded((target.name if by_role else target.text) or "")
    if len(wanted) < 2:
        return ""
    pages = (seen or "").strip()
    of_select, others = _options(pages)
    listed = sum(1 for name in of_select if wanted in _folded(name))
    drawn = any(wanted in _folded(name) for name in others)
    shown = sum(1 for line in pages.splitlines() if wanted in _folded(line)) > listed  # also where a person sees it
    said = (target.name if by_role else target.text) or ""
    certain = f'"{expectation.describe()}": {OPTION_CANNOT_PASS}: {count_option(" ".join(said.split()))}'
    if listed:
        return "" if (drawn if by_role else shown) else certain
    if drawn or shown or (pages and not was_cut(pages) and not of_select):
        return ""
    likely = certain.replace(OPTION_CANNOT_PASS, OPTION_MAY_NOT_PASS, 1)
    if by_role:
        return likely if of_select or not any(s.action == "click" for s in steps) else ""
    name = re.escape(wanted).replace(r"\ ", r"\s+")
    called = rf"{_QUOTE}{name}{_QUOTE}\s+option\b|\boptions?\s+(?:(?:called|named|labelled|labeled)\s+)?{_QUOTE}{name}"
    return likely if re.search(called, goal, re.IGNORECASE) else ""


def is_verdict(value: str) -> bool:
    """True when ``value`` says how it went (``true``, ``sorted``, ``company-asc``) and not what is there."""
    return any(word in _VERDICTS for word in _VALUE_WORD.findall(value.lower()))


def _named(name: str, text: str) -> bool:
    """Whether ``name`` stands in ``text`` as a whole name: ``data-sort`` is not in ``data-sort-order``."""
    return re.search(rf"(?<![\w-]){re.escape(name.lower())}(?![\w-])", text.lower()) is not None


def _states_its_verdict(expectation: Expectation, seen: str | None, goal: str) -> str:
    """The flag for an attribute expectation that states a verdict nothing the draft read has; '' for none.

    Only an attribute the app makes up (``data-*``): ``aria-sort`` or ``aria-pressed`` is a state the browser
    defines and a screen reader reads, and no page text lists those. The kind is compared as a word, so an
    expectation kind this module does not know is never looked at here.
    """
    attribute = (expectation.attribute or "").strip().lower()
    if expectation.kind != "attribute" or not attribute.startswith("data-") or attribute == "data-testid":
        return ""
    said = next((v for v in (expectation.equals, expectation.contains, expectation.matches) if v is not None and is_verdict(v)), None)
    if said is None or _named(attribute, goal):
        return ""
    subject = f'attribute "{expectation.attribute}" expected to say "{said}"'
    pages = (seen or "").strip()
    if not pages or was_cut(pages):
        return "" if _named(attribute, pages) else f"{subject}: {MAY_BE_WRITTEN}"
    test_id = _test_id(expectation)
    missing = [] if _named(attribute, pages) else ["the attribute"]
    if test_id and not (_named(test_id, goal) or f'data-testid="{test_id}"'.lower() in pages.lower()):
        missing.append(f'test id "{test_id}"')
    if not missing:
        return ""
    return f"{subject}: {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} {NO_PAGE_HAS}, {WRITES_IT}"


def _test_id(expectation: Expectation) -> str:
    """The test id an expectation's target is found by, also when it is written as a css selector."""
    target = expectation.target
    if target is None:
        return ""
    if target.test_id:
        return target.test_id
    found = _TEST_ID_IN_CSS.search(target.css or "")
    return found.group(1) if found else ""


def _reads_back(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` holds for the very text the last ``fill`` or ``select`` on its target gave.

    Not when a ``goto`` after it loads the page again: the value has to come from what was saved then (#344).
    """
    if expectation.kind not in ("value", "text") or expectation.changed is not None:
        return False
    given = [(at, s.value) for at, s in enumerate(steps) if s.action in ("fill", "select") and s.target == expectation.target]
    if not given or any(s.action == "goto" for s in steps[given[-1][0] + 1 :]):
        return False
    if opened_after_a_save(steps, given[-1][0]):
        return False  # saved and opened again to edit: the app put the text there, and one that opens empty fails (#326)
    return given[-1][1] is not None and expectation.compare(given[-1][1])


def _undone(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` reads a control the steps changed and put back themselves.

    Pressed an even number of times and asked for its state; or typed into, then a control named for clearing
    is pressed, and the field is expected to be empty. A field the app empties on its own is not this.
    """
    on_target = [s for s in steps if s.target is not None and s.target == expectation.target]
    state = expectation.kind in ("checked", "unchecked") or (
        expectation.kind == "attribute" and (expectation.attribute or "").lower() in _TOGGLE_ATTRIBUTES
    )
    if state:
        presses = sum(1 for s in on_target if s.action in _PRESSES)
        return presses >= 2 and presses % 2 == 0
    typed = [n for n, s in enumerate(steps) if s.action == "fill" and s.target == expectation.target and (s.value or "").strip()]
    if expectation.kind != "value" or not typed:
        return False
    put_back = any(s.action == "click" and _PUTS_BACK.search(_name(s)) for s in steps[typed[-1] + 1 :])
    expects_empty = expectation.equals is not None and not expectation.equals.strip()
    only_that = expectation.contains is None and expectation.matches is None and expectation.changed is None
    return put_back and expects_empty and only_that


def _name(step: Step) -> str:
    """What the control a step acts on is called, by whichever way the step finds it."""
    target = step.target
    if target is None:
        return ""
    return " ".join(str(v) for v in (target.name, target.text, target.label, target.test_id) if v)


def contract_flags(contract: Contract, seen: str | None = None) -> dict[str, list[str]]:
    """The flagged checks of ``contract``: criterion id -> its flags, as they are shown. A check with none is not in it.

    A name that is whole words of another is said under the first check that has it, and not again (#478).
    ``seen``: the text of the pages the contract was just drafted from, when it was (see ``check_flags``).
    """
    names, checks = named_targets(contract), [c.check for c in contract.criteria if c.check is not None]
    found: dict[str, list[str]] = {}
    told: set[tuple[str, str]] = set()
    for c in contract.criteria:
        if c.check is None:
            continue
        pairs = _names_in_another(c.check, names)
        again = {flag for name, flag in pairs.items() if name in told}
        told |= pairs.keys()
        flags = [flag for flag in check_flags(c.check, c.description, seen=seen, goal=contract.goal, others=names, beside=checks) if flag not in again]
        if flags:
            found[c.id] = flags
    return found


def contract_gaps(contract: Contract, seen: str | None = None) -> list[str]:
    """What the checks of ``contract`` leave out together (``gaps.py``): one line each, about no one check."""
    return gap_flags(contract.goal, [(c.id, c.check) for c in contract.criteria if c.check is not None], seen)


def flagged_lines(contract: Contract, seen: str | None = None) -> list[str]:
    """``Contract.describe_lines`` with each flag on a ``flag:`` line under the check it is about."""
    lines: list[str] = []
    flags = contract_flags(contract, seen)
    for criterion in contract.criteria:
        lines.append(f"[{criterion.id}] {criterion.description} ({'check' if criterion.check else 'judged'})")
        if criterion.check is not None:
            lines.extend(f"    {line}" for line in criterion.check.describe_lines())
            lines.extend(f"    {FLAG_LABEL}{flag}" for flag in flags.get(criterion.id, []))
    # After the last check, and each begins "across these checks": it is about none of them alone.
    lines.extend(f"    {FLAG_LABEL}{flag}" for flag in contract_gaps(contract, seen))
    return lines


def approval_flags(contract: Contract, seen: str | None = None) -> list[str]:
    """Every flag ``contract`` is shown with, for the record of a run: "[check id] flag" for each check, then what is about all of them."""
    found = [f"[{criterion}] {flag}" for criterion, flags in contract_flags(contract, seen).items() for flag in flags]
    return found + contract_gaps(contract, seen)


def flag_summary(count: int, together: int = 0) -> str:
    """What is said where the decision is made, when ``count`` checks are flagged and ``together`` flags are about several of them; '' for none.

    Not of a check no correct app can pass: that is said by itself (``kinds.py``).
    """
    said: list[str] = []
    if count > 0:
        which, it = ("1 check is flagged", "it may prove less than it says") if count == 1 else (f"{count} checks are flagged", "they may prove less than they say")
        said.append(f"{which} above: {it}. Where a flag says so, an app that is right may fail.")
    if together > 0:
        said.append(f"{together} {'more ' if said else ''}flag{'' if together == 1 else 's'} above {'is' if together == 1 else 'are'} about the checks together.")
    return f"{' '.join(said)} Approving approves the checks as they are; e edits them." if said else ""
