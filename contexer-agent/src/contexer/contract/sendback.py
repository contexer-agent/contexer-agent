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
- A new check is taken only when, with it, fewer gaps are left. One that closes nothing is dropped, and so is
  one that cannot pass together with a check of the draft (#312: seen live, the round added exactly that).
- A check no correct app can pass (``filters.py``: it acts inside an item a filter hides, or on what another
  check expects gone after the same steps) cannot be mended with the same steps. It may come back with
  others, and is taken when that leaves fewer such findings, no more flags and gaps than before, and a
  check that reads no fewer elements of the page.
- A check whose own data holds the word it looks for (``owndata.py``, #321) needs other names and nothing else.
  It is compared with the draft after the draft's names are replaced by the ones it types, so the names are the
  one thing that can change. An order against the goal (#322) needs other steps, as above.

What is still flagged afterwards is printed as before. Nothing here refuses a draft or an approval.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from contexer.contract.filters import HIDDEN_ASK, contradictions, hidden_item_flags
from contexer.contract.gaps import coverage_gaps
from contexer.contract.lint import HELD_BEFORE, HELD_ELSEWHERE, cannot_fail, check_flags, scoped_count
from contexer.contract.owndata import ORDER_ASK, RENAME_ASK, held_by_own_name, order_flags, own_name_flags, renamed
from contexer.verification.checks import Check, Locator

# A drafted check as both drafters hold it: its id, what it is said to prove, and the check.
Drafted = tuple[str, str, Check]

SAY_WHERE = (
    "this expectation holds before the steps run, or for another element of the page. Say where on the page the mark "
    'is: count the text inside the item\'s own element with "within", for example {form}, naming the role and '
    "the name the item has on the page; or expect something only the steps can have changed"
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
    # The check looks for a word of its own data: it may come back with other names, and is otherwise the same.
    rename: bool = False


def _others(drafts: Sequence[Drafted]) -> list[Locator]:
    found = [s.target for _id, _d, check in drafts for s in check.steps]
    found += [t for _id, _d, check in drafts for e in check.expect for t in (e.target, e.within)]
    found += [t.within for t in found if t is not None]
    return [t for t in found if t is not None and t.role and t.name]


def notes(goal: str, drafts: Sequence[Drafted], seen: str | None = None) -> list[Note]:
    """What goes back to the model for ``drafts``: each expectation that cannot fail, each step no correct app passes, then each gap. Empty: no round."""
    others = _others(drafts)
    found: list[Note] = []
    for check_id, description, check in drafts:
        for expectation, flag in cannot_fail(check, description, seen=seen, goal=goal, others=others):
            held = HELD_BEFORE in flag or HELD_ELSEWHERE in flag
            text = (expectation.target.text if expectation.target is not None else "") or "Saved"
            found.append(Note(check_id, flag, SAY_WHERE.format(form=scoped_count(text)) if held else SAY_WHAT_THE_APP_DID))
        found += [Note(check_id, flag, HIDDEN_ASK, rewrite=True) for flag in hidden_item_flags(check, goal)]
        found += [Note(check_id, flag, ORDER_ASK, rewrite=True) for _e, flag in order_flags(check, goal)]
        # Said once of a check: one new tag answers all of them. A name the check did not type is only flagged.
        named = own_name_flags([held for held in held_by_own_name(check, goal) if held.typed])
        found += [Note(check_id, " And ".join(named), RENAME_ASK, rename=True)] if named else []
    gaps = coverage_gaps(goal, [(check_id, check) for check_id, _d, check in drafts], seen)
    return found + [Note(gap.check_id, gap.flag, gap.ask, rewrite=bool(gap.check_id)) for gap in gaps]


def _cannot_pass(goal: str, drafts: Sequence[Drafted]) -> int:
    """How many findings say a check of ``drafts`` cannot pass on a correct app."""
    pairs = contradictions([(check_id, check) for check_id, _d, check in drafts])
    alone = [len(hidden_item_flags(check, goal)) + len(order_flags(check, goal)) + sum(h.impossible for h in held_by_own_name(check, goal)) for _id, _d, check in drafts]
    return len(pairs) + sum(alone)


def _read(check: Check) -> int:
    """How many expectations of ``check`` read an element of the page."""
    return sum(1 for expectation in check.expect if expectation.target is not None)


def _flags(goal: str, drafts: Sequence[Drafted], check_id: str, seen: str | None) -> int:
    others = _others(drafts)
    return sum(len(check_flags(check, description, seen=seen, goal=goal, others=others)) for name, description, check in drafts if name == check_id)


def _gaps(goal: str, drafts: Sequence[Drafted], seen: str | None) -> int:
    return len(coverage_gaps(goal, [(check_id, check) for check_id, _d, check in drafts], seen))


def settle(goal: str, drafts: Sequence[Drafted], answered: Sequence[Drafted], seen: str | None = None) -> list[Drafted]:
    """``drafts`` after the model's answer to ``notes``: what of ``answered`` code can see is no worse, and nothing else."""
    kept = list(drafts)
    asked = notes(goal, drafts, seen)
    said_of = {note.check_id for note in asked if note.check_id}
    rewritable = {note.check_id for note in asked if note.rewrite}
    renamable = {note.check_id for note in asked if note.rename}
    known = {check_id for check_id, _d, _c in drafts}
    others = _others(drafts)
    for check_id, _description, check in answered:
        if check_id not in said_of:
            continue
        position = next(n for n, (name, _d, _c) in enumerate(kept) if name == check_id)
        _name, description, old = kept[position]
        could_not_fail = [e for e, _flag in cannot_fail(old, description, seen=seen, goal=goal, others=others)]
        as_named = renamed(old, check) if check_id in renamable else old
        same_shape = (as_named.steps, old.login, old.data) == (check.steps, check.login, check.data)
        nothing_lost = all(now in check.expect for e, now in zip(old.expect, as_named.expect, strict=True) if e not in could_not_fail)
        candidate = [*kept[:position], (check_id, description, check), *kept[position + 1 :]]
        if same_shape and nothing_lost and _flags(goal, candidate, check_id, seen) < _flags(goal, kept, check_id, seen):
            kept = candidate
        elif check_id in rewritable and not same_shape:
            # It could not pass as it was, so other steps are allowed: fewer such findings, nothing else worse, no less read.
            fewer = _cannot_pass(goal, candidate) < _cannot_pass(goal, kept)
            no_worse = _flags(goal, candidate, check_id, seen) <= _flags(goal, kept, check_id, seen) and _gaps(goal, candidate, seen) <= _gaps(goal, kept, seen)
            if fewer and no_worse and check.steps and _read(check) >= max(_read(old), 1):
                kept = candidate
        said_of.discard(check_id)  # the first answer for a check is the answer
    if any(not note.check_id for note in asked):
        for check_id, description, check in answered:
            if check_id in known or any(name == check_id for name, _d, _c in kept):
                continue
            candidate = [*kept, (check_id, description, check)]
            closes = _gaps(goal, candidate, seen) < _gaps(goal, kept, seen) and _cannot_pass(goal, candidate) <= _cannot_pass(goal, kept)
            if closes and not _flags(goal, candidate, check_id, seen):
                kept = candidate
    return kept


def ask_text(asked: Sequence[Note], drafts: Sequence[Drafted]) -> str:
    """The round as both drafters send it: the checks something is said of, as they were written, and what is missing."""
    checks = {check_id: check for check_id, _d, check in drafts}
    parts: list[str] = []
    of_checks = [note for note in asked if note.check_id and not (note.rewrite or note.rename)]
    if of_checks:
        parts += ["Expectations that cannot fail. Return each of these checks whole, with the same id, the same steps, and every other expectation as it is:", ""]
        for note in of_checks:
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:1500]]
        parts.append("")
    renames = [note for note in asked if note.rename]
    if renames:
        parts += ["Checks that look for a word of their own data. Return each of these whole, with the same id and other names for what it adds:", ""]
        for note in renames:  # nothing but the names may change, so the check is shown longer than the others
            parts += [f"- {note.check_id}: {note.flag}", f"  {note.ask}.", f"  you wrote: {checks[note.check_id].model_dump_json(exclude_none=True)}"[:4000]]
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
            parts += [f"- {note.flag}", f"  {note.ask}"]
        parts.append("")
    parts.append(
        "A program compares what you return with the draft. It keeps a changed check only when its steps are the same and "
        "nothing that could fail was taken out, a check with other names only when nothing but the names changed, a check no correct app can pass only when its new steps leave it unflagged and "
        "it reads no less, and a new check only when it closes one of the lines above. Return only the "
        "checks you change or add; where the goal gives no way to do what a line asks, return nothing for it."
    )
    return "\n".join(parts)
