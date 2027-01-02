"""What code found in a draft goes back to the drafting model once, and code decides what may come back (#299).

A flag used to be printed and nothing else: with ``--yes`` the contract was approved as it was, with an
expectation that could not fail in it. Now two kinds of finding are sent back, once, before the checks are
shown: an expectation that holds whatever the steps do (``lint.py: cannot_fail``), and what all the checks
leave out together (``gaps.py``). Both drafters use this module: the Intent agent (``crew/intent.py``) and
the drafter of ``contract draft`` (``gate/redraft.py``).

The model is asked; it is not trusted. What it returns is kept only as far as code can see it is no worse:

- A check that had such an expectation may come back with the same id. It is taken when its steps are the
  same, every expectation that could fail is still there, and it has fewer flags than before. So the one
  thing that can change is the expectation that proved nothing.
- A check nothing was said about is never replaced, whatever comes back under its id.
- A new check is taken only when it closes a gap. One that closes nothing is dropped; a gap that only its new
  names reveal ("Edit") does not count against it (#326). Dropped too is one that cannot pass together with a
  check of the draft (#312: seen live, the round added exactly that). There are never more new checks than gaps
  that were asked about and gaps the checks kept for those reveal.
- A check no correct app can pass (``filters.py``: it acts inside an item a filter hides, or on what another
  check expects gone after the same steps) cannot be mended with the same steps. It may come back with
  others, and is taken when that leaves fewer such findings, no more flags than before, no gap that the
  old check covered, and a check that reads no fewer elements of the page.
- An order of two items that have no mark, or none any more (``owndata.py``, #579), may be left out: where new items go is
  not in the goal. Something else has to be expected then, or the check reads nothing.
- An order against the goal (``owndata.py``, #322) needs other steps, as above, and must still prove it: the same
  control pressed in one item, another item left alone, and the first expected before the second (#579), or the same
  order expectation over the two.

- A value of a row no step touches that is not what the page says (#404) may be corrected to the text the page has
  there, and to nothing else. Taken out, it would leave nothing that watches that row. That is asked only of a check that
  says the other rows stay as they are: a share or a total has to change, and the page's value would then be the wrong one.

- A value the open form's fields hold, expected as a text (``openform.py``, #405), may come back read from the fields: each
  value from a field of its own, by a name, and none that held it before the form was open. The steps are the same, nothing
  else is gone, and there is no flag that was not there before.
- That a row is still there may be said in a new check, and closes no gap: a button of the page may hold that name.
- A check that only says what is gone (``gone.py``, #381) may come back with what must still be there. All it expected is still
  in it, the steps are the same, and code can tell that a right app shows all that it adds (``gone.py: still_there``). A
  heading held before the steps, and here that is right: found by its role it has no flag. That a check only says what is
  gone refuses no other answer: not a new check that closes a gap, nor one with other steps for a check that could not pass.

- A list that is empty then and is expected to be visible (``gone.py: empty_lists``, #476) may be left out. What comes in its
  place has to pass the same rule, and the check must not be one that only says what is gone.

- What is looked for inside a list item that the page does not have (``plainrow.py``, #501) may come back named as the page has
  it, and that is the one change of a step taken in a check that could pass. What else the answer changes is then compared as
  above. It is not asked after a person's correction: how a control is called and where it is looked for may be what they said.

- A check that acts in an item the page has several times (``samename.py``, #604) needs other steps, as above: it adds its own.

- A check that acts in an item whose name is in two lists (``samename.py``, #577) may come back with the heading of the one it means, and
  that is the one thing taken. Not asked after a person's correction. A new check with that fault is kept with its flag.
- What a check typed into one item and expects in each (``everyitem.py``, #343) may come back counted in that item, by its name, and
  that is the one thing taken.
- That something has changed, in a check that only opens a page (``itself.py``, #607), may come back as the value that it has to have:
  the same kind, of the same element, and none that an empty text meets.

A check whose own data holds the word it looks for (#321) is not sent back. It can only be mended with other steps,
and code cannot tell another name from a weaker check (a quantity that is 0, a valid address, a name the page has).
Nor is one that expects a control to be gone while the page has another that holds its name (``gone.py``, #346): code
cannot tell another control that is gone from one that never was there. Each keeps its flag, which says what a person has
to change.

What is still flagged afterwards is printed as before. Nothing here refuses a draft or an approval.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from contexer.contract.amounts import LETTERS, with_a_number
from contexer.contract.everyitem import SAY_WHICH_ITEM, every_item_flags, with_the_item
from contexer.contract.filters import HIDDEN_ASK, contradictions, hidden_item_flags, is_gone
from contexer.contract.gaps import coverage_gaps, letters_in_amounts, open_gaps, proves_a_cancel
from contexer.contract.gone import (
    ONLY_SAYS_GONE,
    another_stays,
    empty_lists,
    held_all_the_time,
    may_say_exactly,
    only_says_gone,
    page_at_the_end,
    still_there,
)
from contexer.contract.itself import (
    EVERY_PAGE,
    SAY_NONE,
    SAY_THE_VALUE,
    itself_flags,
    never_changes,
    never_changes_flags,
    says_gone_instead,
    says_the_value,
)
from contexer.contract.lint import (
    HELD_BEFORE,
    HELD_ELSEWHERE,
    READS_BACK_ONE,
    STEP_MAY_NOT_BE_THERE,
    cannot_fail,
    check_flags,
    nothing_stays,
    scoped_count,
    values_nobody_changes,
)
from contexer.contract.openform import field_flags, form_flags, read_from_fields, values_of_the_open_form
from contexer.contract.owndata import (
    ORDER_ALREADY,
    ORDER_ASK,
    keeps_the_order,
    may_leave_out,
    order_flags,
    turned_round,
    undecided_orders,
)
from contexer.contract.plainrow import NOT_AN_ITEM, SAY_WHERE_IT_IS, corrections, item_flags, with_what_was_corrected
from contexer.contract.samename import (
    ADD_ONE,
    SAY_WHICH_LIST,
    TWO_LISTS,
    acts_in_its_own,
    several_flags,
    two_lists_flags,
    with_its_list,
)
from contexer.contract.untouched import OtherValue, holds_still
from contexer.contract.unused import UnusedField, asked_line, find_unused, is_the_field, tries
from contexer.pagefacts import rows_in
from contexer.verification.checks import Check, Expectation, Locator

# A drafted check as both drafters hold it: its id, what it is said to prove, and the check.
Drafted = tuple[str, str, Check]

_UNUSED = "no check changes "  # how such a field is counted among the gaps

SAY_WHERE = (
    "this expectation holds before the steps run, or for another element of the page. Say where on the page the mark "
    'is: count the text inside the item\'s own element with "within", for example {form}, naming the role and '
    "the name the item has on the page; or expect something only the steps can have changed"
)
SAY_WHAT_THE_PAGE_SAYS = (
    "When the check means that this row stays as it is, expect the text the page has there now, as it is quoted above. When the goal "
    "changes that row, return nothing for this line"
)
USE_THE_FIELD = (
    "Unless the goal says that only the others are changed, it means this one too. Add one check that changes it, saves, and expects what "
    "the page then shows of it. Call a field without a name what the page or the goal calls its value. When the goal does not mean it, "
    "return nothing for this line: the person is told which field no check changes"
)
USE_THE_FIELDS = (
    "Unless the goal says that only the others are changed, it means these too. Add one check that changes all of them at once, saves, and "
    "expects what the page then shows of each. Call a field without a name what the page or the goal calls its value. The person is told "
    "which fields no check changes"
)
READ_THE_FIELDS = (
    "Put a `value` expectation on the field in place of each of these, and of every other value of that row this check expects to see in "
    'the form: {"kind": "value", "target": {"label": "Amount"}, "equals": "8000"}, with the name the goal or the page has for the field, '
    "each value in a field of its own"
)
SAY_EXACTLY = (
    'When this is about the one called exactly that, which the steps bring up and take away, add "exactly": true to this expectation and '
    'change nothing else: {"kind": "hidden", "target": {"role": "button", "name": "Save"}, "exactly": true}. When it is about the longer '
    "one, return nothing for this line"
)
SAY_WHAT_STAYS = (
    "Add one expectation for something that has to be there still after these steps, by its role and the whole name it has on the page: "
    'the heading of the list, or another row that stays, as in {"kind": "visible", "target": {"role": "heading", "name": "<its name on '
    'the page>"}}, and not the list itself, which is not visible when it is empty. Where the list ends empty, the message that the page or the goal has for that will do too: {"kind": "visible", '
    '"target": {"text": "<the message>"}}. That it was there before the steps is right here: what counts is that it is still there'
)
SAY_WHAT_THE_EMPTY_LIST_HAS = (
    "Put in its place something that is there when the list is empty too: the heading of the list, by its role and the whole name it has "
    'on the page, as in {"kind": "visible", "target": {"role": "heading", "name": "<its name on the page>"}}. When another expectation of '
    "this check says what must still be there, leave this one out"
)
SAY_WHAT_THE_APP_DID = "this reads back what the check itself typed or selected. Expect what the app did with the value: a text, a count, a list that changed"


@dataclass(frozen=True)
class Note:
    """One finding that goes back: the check it is about ('' when it is about all of them), the flag, and what is asked."""

    check_id: str
    flag: str
    ask: str
    # The check cannot pass as it is: it may come back with other steps.
    rewrite: bool = False
    # The page says another value than the check expects. The flag quotes it.
    against_the_page: bool = False
    # The flag quotes the page, and the page is data to a model.
    of_the_page: bool = False
    # A field of the open form holds what the check expects as text.
    in_a_field: bool = False
    # Nothing in the check is wrong: it comes back with one expectation more.
    one_more: bool = False
    # An order that the goal does not decide: it may be left out.
    undecided: bool = False
    # It looks inside a list item that the page does not have. The flag says how the page has each of them.
    placed: bool = False
    # The item it looks inside is in two lists. The flag quotes their headings.
    which_list: bool = False
    # It changes one item and expects that of every item.
    every_item: bool = False
    # A line of it says nothing (itself.py).
    itself: bool = False
    # It expects that something changed, and does nothing.
    unmoved: bool = False


def _others(drafts: Sequence[Drafted]) -> list[Locator]:
    found = [s.target for _id, _d, check in drafts for s in check.steps]
    found += [t for _id, _d, check in drafts for e in check.expect for t in (e.target, e.before, e.within)]
    found += [t.within for t in found if t is not None]
    return [t for t in found if t is not None and t.role and t.name]


def notes(goal: str, drafts: Sequence[Drafted], seen: str | None = None, *, corrected: bool = False) -> list[Note]:
    """What goes back to the model for ``drafts``: each expectation that cannot fail, each step no correct app passes, then each gap. Empty: no round.

    ``corrected``: a person has just said how the checks should be, so nothing is asked about where they look.
    """
    others = _others(drafts)
    gaps = coverage_gaps(goal, [(check_id, check) for check_id, _d, check in drafts], seen)
    found: list[Note] = []
    for check_id, description, check in drafts:
        if not corrected and (lines := corrections(check, seen)):
            found.append(Note(check_id, "\n".join([*item_flags(check, seen), *lines]), SAY_WHERE_IT_IS, placed=True))
        if not corrected:
            found += [Note(check_id, flag, SAY_WHICH_LIST, which_list=True) for flag in two_lists_flags(check, seen, goal)]
        for expectation, flag in _says_nothing(check, description, seen, goal, others):
            held = HELD_BEFORE in flag or HELD_ELSEWHERE in flag
            text = (expectation.target.text if expectation.target is not None else "") or "Saved"
            found.append(Note(check_id, flag, SAY_WHERE.format(form=scoped_count(text)) if held else SAY_WHAT_THE_APP_DID))
        for _expectation, _other, flag in _to_correct(check, description, seen, goal):
            found.append(Note(check_id, flag, SAY_WHAT_THE_PAGE_SAYS, against_the_page=True))
        found += [Note(check_id, flag, SAY_EXACTLY, against_the_page=True) for _expectation, flag in _which_one(check, seen, goal)]
        found += [Note(check_id, flag, READ_THE_FIELDS, in_a_field=True) for flag in field_flags(goal, check, seen)]
        found += [Note(check_id, flag, SAY_NONE, itself=True) for flag in itself_flags(check) if flag.endswith(EVERY_PAGE)]
        found += [Note(check_id, flag, SAY_WHICH_ITEM, every_item=True) for flag in every_item_flags(check, seen, goal)]
        found += [Note(check_id, flag, SAY_THE_VALUE, unmoved=True) for flag in never_changes_flags(check, f"{goal}\n{description}")]
        found += [Note(check_id, flag, ask, undecided=True) for _e, flag, ask in undecided_orders(check, goal)]
        rewrites = [Note(check_id, flag, HIDDEN_ASK, rewrite=True) for flag in hidden_item_flags(check, goal)]
        rewrites += [Note(check_id, flag, ORDER_ASK, rewrite=True) for _e, flag in order_flags(check, goal)]
        if not corrected:  # a person may have named that item
            rewrites += [Note(check_id, flag, ADD_ONE, rewrite=True) for flag in several_flags(check, seen, goal)]
        found += rewrites
        # Alone, or not at all: "change nothing else", "other steps" and "one more" are orders that cannot all be followed.
        # Where the check looks is no such order: it is the same check in another place.
        if check_id in {note.check_id for note in found if not (note.placed or note.which_list)} | {gap.check_id for gap in gaps}:
            continue
        if flag := nothing_stays(check, seen, goal):
            found.append(Note(check_id, flag, SAY_WHAT_STAYS, one_more=True))
        found += [Note(check_id, flag, SAY_WHAT_THE_EMPTY_LIST_HAS, against_the_page=True) for _expectation, flag in empty_lists(check, goal, seen)]
    unused = find_unused([check for _id, _d, check in drafts], seen, goal)
    for form in dict.fromkeys(field.form for field in unused):  # one line for a form: one check can change all of its fields
        fields = [field for field in unused if field.form == form]
        found.append(Note("", asked_line(fields), USE_THE_FIELD if len(fields) == 1 else USE_THE_FIELDS, of_the_page=True))
    return found + [Note(gap.check_id, gap.flag, gap.ask, rewrite=bool(gap.check_id)) for gap in gaps if gap.ask]  # without one, only a person can say what is right


def _says_nothing(check: Check, description: str, seen: str | None, goal: str, others: Sequence[Locator]) -> list[tuple[Expectation, str]]:
    """The expectations of ``check`` that hold whatever its steps do, each with its flag: what may be said otherwise or left out.

    Not the name of a row, though a button of the page may hold it: that is no mark on the row, it says that the row is there.
    Nor that of another item typed into the same field, where one is expected to be gone (``gone.py: another_stays``).
    """
    rows = {" ".join(row.name.split()).casefold() for row in rows_in(seen or "")}

    def says_it_is_there(e: Expectation) -> bool:
        return e.target is not None and (" ".join((e.target.text or "").split()).casefold() in rows or another_stays(check, e, seen))

    found = cannot_fail(check, description, seen=seen, goal=goal, others=others)
    return [(e, flag) for e, flag in found if READS_BACK_ONE in flag or not says_it_is_there(e)]


def _names_of_rows(check: Check, description: str, seen: str | None, goal: str, others: Sequence[Locator]) -> list[tuple[Expectation, str]]:
    """The other ones that hold whatever its steps do: that a row is still there. They may be said, and close no gap."""
    nothing = _says_nothing(check, description, seen, goal, others)
    return [found for found in cannot_fail(check, description, seen=seen, goal=goal, others=others) if found not in nothing]


def _cannot_pass(goal: str, drafts: Sequence[Drafted], seen: str | None) -> int:
    """How many findings say a check of ``drafts`` cannot pass on a correct app."""
    checks = [(check_id, check) for check_id, _d, check in drafts]
    alone = [len(hidden_item_flags(check, goal)) + len(order_flags(check, goal)) + len(several_flags(check, seen, goal)) for _id, _d, check in drafts]
    return len(contradictions(checks)) + len(letters_in_amounts(goal, checks, seen)) + sum(alone)


def _faults(check: Check, description: str, seen: str | None, goal: str, others: Sequence[Locator]) -> list[str]:
    """The flags of ``check`` that count against an answer. That the page has no such item does not: the goal may ask for one, and
    a new check that says what the row reads then was thrown away for it. The person has that flag. Nor does that its item is in two lists
    (#577), for which there is no second round. Nor does an order the items
    may have already (#367): a third item settles it (#579), but a check with two proves the order in one of the two kinds of
    list, and the person has the flag, which says what is missing."""
    found = check_flags(check, description, seen=seen, goal=goal, others=others)
    return [flag for flag in found if not flag.endswith((NOT_AN_ITEM, TWO_LISTS)) and ORDER_ALREADY not in flag]


def _is_clean(goal: str, drafts: Sequence[Drafted], check_id: str, seen: str | None, fields: Sequence[UnusedField]) -> bool:
    """Whether a new check has no flag. One for ``fields``, which no check used, may call such a field what the goal's own form will.

    That a row is still there may be said: its name is flagged when a button has it too, and it is no mark (``_says_nothing``).
    One that only says what is gone is kept with its flag: it closes a gap, and without it nothing would (#381).
    """
    others = _others(drafts)
    for _name, said, check in (draft for draft in drafts if draft[0] == check_id):
        its = [f'"{step.describe()}": ' for step in check.steps if any(is_the_field(step, field) for field in fields)]
        of_a_row = {flag for _e, flag in _names_of_rows(check, said, seen, goal, others)}
        for flag in _faults(check, said, seen, goal, others):
            if flag in of_a_row or flag == ONLY_SAYS_GONE:
                continue
            if STEP_MAY_NOT_BE_THERE not in flag or not any(flag.startswith(step) for step in its):
                return False
    return True


def _proven(closes: Counter[str], check: Check, unused: dict[str, UnusedField], seen: str | None) -> Counter[str]:
    """``closes`` without the fields that ``check`` only names: it has to change one and to see what it typed again."""
    return Counter({gap: n for gap, n in closes.items() if gap not in unused or tries(check, unused[gap], seen)})


def _read(check: Check) -> int:
    """How many expectations of ``check`` read an element of the page."""
    return sum(1 for expectation in check.expect if expectation.target is not None)


def _flags(goal: str, drafts: Sequence[Drafted], check_id: str, seen: str | None, *, but: str = "") -> int:
    """How many flags the check has, ``but`` that one left out."""
    others = _others(drafts)
    found = [_faults(check, description, seen, goal, others) for name, description, check in drafts if name == check_id]
    return sum(flag != but for flags in found for flag in flags)


def _reads_the_form(goal: str, old: Check, new: Check, description: str, seen: str | None, others: Sequence[Locator]) -> bool:
    """Whether ``new`` expects fewer texts that a field of the open form holds, and has no flag that ``old`` has not.

    What it still expects as a text may now be flagged as one of the list: that is no fault it brings.
    """

    def flags(check: Check) -> Counter[str]:
        return Counter(_faults(check, description, seen, goal, others)) - Counter(form_flags(goal, check, seen))

    return len(values_of_the_open_form(goal, new, seen)) < len(values_of_the_open_form(goal, old, seen)) and not flags(new) - flags(old)


def _says_what_stays(goal: str, old: Check, new: Check, seen: str | None) -> bool:
    """Whether all that ``new`` expects more than ``old`` is something that is still there, as far as code can tell (#381).

    Errors aside. And that the one called exactly that has to be gone is no more than ``old`` said (#346).
    """
    said = [e for e in old.expect if is_gone(e)]
    more = [e for e in new.expect if e.kind != "no_errors" and e not in old.expect and not (e.exactly and e.model_copy(update={"exactly": None}) in said)]
    return all(still_there(new, e, goal, page_at_the_end(new, seen)) for e in more)


def _gaps(goal: str, drafts: Sequence[Drafted], seen: str | None) -> Counter[str]:
    return open_gaps(goal, [(check_id, check) for check_id, _d, check in drafts], seen) + Counter(_unused(goal, drafts, seen).keys())


def _unused(goal: str, drafts: Sequence[Drafted], seen: str | None) -> dict[str, UnusedField]:
    """The fields no check of ``drafts`` changes, by how each is counted among the gaps."""
    return {f"{_UNUSED}{u.form}: {u.field}": u for u in find_unused([check for _id, _d, check in drafts], seen, goal)}


def _to_correct(check: Check, description: str, seen: str | None, goal: str) -> list[tuple[Expectation, OtherValue, str]]:
    """The values of ``check`` that have to be the page's: no step changes them, and the check says that such rows stay."""
    return [found for found in values_nobody_changes(check, seen, goal) if holds_still(found[1], description, goal)]


def _which_one(check: Check, seen: str | None, goal: str) -> list[tuple[Expectation, str]]:
    """The controls ``check`` expects to be gone while a longer name on the page holds theirs, where it may say which it means (#346)."""
    if not may_say_exactly(check, seen):
        return []
    return [(expectation, flag) for expectation, flag in held_all_the_time(check, seen, goal) if not expectation.exactly]


def _with_the_pages_values(check: Check, description: str, seen: str | None, goal: str) -> Check:
    """``check`` as a model may correct it, and in no other way: each such value as the page says it (#404), and each control
    that has to be gone as the one called exactly that (#346)."""
    corrected = {id(expectation): other.shown for expectation, other, _flag in _to_correct(check, description, seen, goal)}
    exactly = {id(expectation) for expectation, _flag in _which_one(check, seen, goal)}

    def right(e: Expectation) -> Expectation:
        if id(e) in corrected and e.target is not None:
            return e.model_copy(update={"target": e.target.model_copy(update={"text": corrected[id(e)]})})
        return e.model_copy(update={"exactly": True}) if id(e) in exactly else e

    return check.model_copy(update={"expect": [right(e) for e in check.expect]})


def settle(goal: str, drafts: Sequence[Drafted], answered: Sequence[Drafted], seen: str | None = None, *, corrected: bool = False) -> list[Drafted]:
    """``drafts`` after the model's answer to ``notes``: what of ``answered`` code can see is no worse, and nothing else."""
    kept = list(drafts)
    asked = notes(goal, drafts, seen, corrected=corrected)
    placed = {note.check_id for note in asked if note.placed}
    in_two = {note.check_id for note in asked if note.which_list}
    in_each = {note.check_id for note in asked if note.every_item}
    said_of = {note.check_id for note in asked if note.check_id}
    rewritable = {note.check_id for note in asked if note.rewrite}
    known = {check_id for check_id, _d, _c in drafts}
    others = _others(drafts)
    for check_id, _description, check in answered:
        if check_id not in said_of:
            continue
        position = next(n for n, (name, _d, _c) in enumerate(kept) if name == check_id)
        _name, description, old = kept[position]
        if check_id in placed:  # first where it looks; the rest of the answer is compared with that
            right = with_what_was_corrected(old, check, seen)
            if right != old:
                check = check.model_copy(update={"steps": right.steps})  # its steps are these, but for a word it may have left out
            old = right
            kept[position] = (check_id, description, old)
        if check_id in in_two and (right := with_its_list(old, check, seen, goal)) != old:
            old = right
            kept[position] = (check_id, description, old)
        if check_id in in_each and (right := with_the_item(old, check, seen, goal)) != old:
            old = right
            kept[position] = (check_id, description, old)
        could_not_fail = [e for e, _flag in _says_nothing(old, description, seen, goal, others)]
        same_shape = (old.steps, old.login, old.data) == (check.steps, check.login, check.data)
        as_the_page_says = _with_the_pages_values(old, description, seen, goal).expect
        in_fields = values_of_the_open_form(goal, old, seen)
        in_empty_lists = [e for e, flag in empty_lists(old, goal, seen) if (check_id, flag) in {(note.check_id, note.flag) for note in asked}]
        undecided = may_leave_out(old, check, goal) if _read(check) else []
        exchanged = [e for e, turned in turned_round(old, goal) if turned in check.expect]
        unmoved = [e for e in never_changes(old, f"{goal}\n{description}") if says_the_value(e, old, check)]
        nothing_lost = read_from_fields(in_fields, check, seen) and all(
            e in check.expect or right in check.expect or says_gone_instead(e, old, check)
            for e, right in zip(old.expect, as_the_page_says, strict=True)
            if e not in could_not_fail and e not in in_fields and e not in in_empty_lists and e not in undecided and e not in exchanged and e not in unmoved
        )
        candidate = [*kept[:position], (check_id, description, check), *kept[position + 1 :]]
        if in_fields:
            better = _reads_the_form(goal, old, check, description, seen, others)
        else:
            better = _flags(goal, candidate, check_id, seen) < _flags(goal, kept, check_id, seen)
        if in_empty_lists or (only_says_gone(old) and not only_says_gone(check)):
            better = better and _says_what_stays(goal, old, check, seen)
        if same_shape and nothing_lost and better:
            kept = candidate
        elif check_id in rewritable and not same_shape:
            # It could not pass as it was, so other steps are allowed: fewer such findings, nothing else worse, no less read.
            fewer = _cannot_pass(goal, candidate, seen) < _cannot_pass(goal, kept, seen)
            # A gap that is there with the old check still beside the new one is only revealed. Any other was covered, and is lost.
            beside = [*kept, (f"{check_id} as returned", description, check)]  # an id of its own: checks are looked up by id
            lost = _gaps(goal, candidate, seen) - _gaps(goal, kept, seen) - _gaps(goal, beside, seen)
            now, before = (_flags(goal, drafted, check_id, seen, but=ONLY_SAYS_GONE) for drafted in (candidate, kept))
            no_worse = now <= before and not lost
            as_pairs = [(name, c) for name, _d, c in kept]
            no_less = (with_a_number(old, check) and proves_a_cancel(as_pairs, check, seen)) if any(n.check_id == check_id and LETTERS in n.flag for n in asked) else _read(check) >= max(_read(old), 1)
            if fewer and no_worse and no_less and keeps_the_order(old, check, goal) and acts_in_its_own(old, check, seen) and check.steps:
                kept = candidate
        said_of.discard(check_id)  # the first answer for a check is the answer
    if any(not note.check_id for note in asked):
        # First for the gaps that were asked about, then for those the checks kept so far reveal ("Edit"). A gap lets in
        # one check and is then off the list, also when a later check opens it again: an answer cannot grow the draft without end.
        asked_about = _gaps(goal, drafts, seen)
        for first in (True, False):
            wanted = asked_about if first else _gaps(goal, kept, seen) - asked_about
            for check_id, description, check in answered:
                if check_id in known or any(name == check_id for name, _d, _c in kept):
                    continue
                candidate = [*kept, (check_id, description, check)]
                unused = _unused(goal, kept, seen)
                still_there = [e for e, _flag in _names_of_rows(check, description, seen, goal, _others(candidate))]
                proves = check.model_copy(update={"expect": [e for e in check.expect if e not in still_there]})
                closes = _proven((_gaps(goal, kept, seen) - _gaps(goal, [*kept, (check_id, description, proves)], seen)) & wanted, check, unused, seen)
                fields = [unused[gap] for gap in closes if gap in unused]
                if closes and _cannot_pass(goal, candidate, seen) <= _cannot_pass(goal, kept, seen) and _is_clean(goal, candidate, check_id, seen, fields):
                    kept, wanted = candidate, wanted - closes
    return kept


def ask_text(asked: Sequence[Note], drafts: Sequence[Drafted], as_data: Callable[[str], str]) -> str:
    """The round as both drafters send it: the checks something is said of, as they were written, and what is missing.

    ``as_data`` marks what a page says as data (``crew/untrusted.py``): the name of a field can read like an order.
    """
    checks = {check_id: check for check_id, _d, check in drafts}
    parts: list[str] = []
    of_checks = [n for n in asked if n.check_id and not (n.rewrite or n.against_the_page or n.in_a_field or n.one_more or n.placed or n.undecided or n.itself or n.unmoved or n.which_list or n.every_item)]
    if of_checks:
        parts += ["Expectations that cannot fail. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in of_checks:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    elsewhere = [note for note in asked if note.placed]
    if elsewhere:
        parts += ["Checks that look inside a list item the page does not have. Return each of these checks whole, with the same id, and change only this and what another line asks for. This change is right also where another line says to keep the steps:", ""]
        for note in elsewhere:
            parts += [f"- {note.check_id}:", as_data(note.flag), f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    in_two = [note for note in asked if note.which_list]
    if in_two:
        parts += ["Checks that look inside an item whose name is in two lists of the page. Return each of these checks whole, with the same id, and change only this and what another line asks for. This change is right also where another line says to keep the steps:", ""]
        for note in in_two:
            parts += [f"- {note.check_id}:", as_data(note.flag), f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    in_each = [note for note in asked if note.every_item]
    if in_each:
        parts += ["Checks that change one item and expect the change in every item. Return each of these checks whole, with the same id, and change only where it looks, as its line says:", ""]
        for note in in_each:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    against = [note for note in asked if note.against_the_page]
    if against:
        parts += ["Expectations that what the page has keeps from holding. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in against:
            parts += [f"- {note.check_id}:", as_data(note.flag), f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    in_fields = [note for note in asked if note.in_a_field]
    if in_fields:
        parts += ["Expectations that look for what a field holds as if it were text. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in in_fields:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    undecided = [note for note in asked if note.undecided]
    if undecided:
        parts += ["Orders the goal does not decide. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in undecided:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    itself = [note for note in asked if note.itself]
    if itself:
        parts += ["Checks with a line that says nothing. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in itself:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    unmoved = [note for note in asked if note.unmoved]
    if unmoved:
        parts += ["Expectations that something changed in a check that does nothing. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in unmoved:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    one_more = [note for note in asked if note.one_more]
    if one_more:
        parts += ["Checks that only say what is gone. Return each of these checks whole, with the same id, the same steps, every expectation as it is, and one more:", ""]
        for note in one_more:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    rewrites = [note for note in asked if note.rewrite]
    if rewrites:
        parts += ["Checks no correct app can pass. Return each of these whole, with the same id and other steps, so that it still reads what it describes:", ""]
        for note in rewrites:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    missing = [note for note in asked if not note.check_id]
    if missing:
        parts += ["What no check does. For each line add one new check with a new id, and leave the checks you already wrote as they are:", ""]
        for note in missing:
            parts += [*(["- what the page has:", as_data(note.flag)] if note.of_the_page else [f"- {note.flag}"]), f"  {note.ask}"]
        parts.append("")
    parts.append(
        "A program compares what you return with the draft. It keeps a changed check only when its steps are the same, or as they stand after an "
        "arrow or with the heading or the item that a line above asks for, and nothing that could fail was taken out, a check no correct app can pass only when its new steps leave it unflagged and "
        "it reads no less, and a new check only when it closes one of the lines above. Return only the "
        "checks you change or add; where the goal gives no way to do what a line asks, return nothing for it."
    )
    return "\n".join(parts)
