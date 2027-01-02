"""Which findings say that no correct app can pass, and which only that a check may prove too little (#317).

Both were a flag beside the check, and ``--yes`` read neither: a run was approved and paid for although Contexer itself
had said that two of its checks cannot both pass. Now the first kind stops ``--yes`` before any coding turn. A person at
the prompt is told of both, each in its own words, and decides.

Three findings are of the first kind. One is about one check alone: it expects something to have changed and only opens a page
(``itself.py: never_changes``, #607). Two are about two checks that start with the same steps (``filters.py``): one expects gone
what the other's next step acts on (``contradictions``), or one expects the opposite of the other (``opposites``). And only about
what these steps made: an element with the name that they typed. Anything else can be there for a moment, and an app that is right
passed both. They can be wrong all the same, about an item that is taken back when the server refuses it, so the refusal names the
way on.

Every other flag of one check is of the second kind, also one that says no app that is right passes. Those read words of the goal, or rest on
what the page was before the change and on the app's own data, and each of them has flagged checks that an app does pass.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from pydantic import BaseModel, Field

from contexer.contract.filters import ACROSS, contradictions, opposites
from contexer.contract.itself import surely_never_changes
from contexer.contract.lint import contract_flags, contract_gaps
from contexer.contract.models import Contract
from contexer.oneline import one_line

# How many checks one line names, and with how many characters each; how many findings are told in full, and in how many.
_MAX_NAMED, _MAX_ID_CHARS = 6, 80
_MAX_TOLD, _MAX_FLAG_CHARS = 3, 420


class CannotPass(BaseModel):
    """One finding that no correct app can pass what it is about: the checks it names, and the flag they are shown with."""

    checks: list[str]
    flag: str


class InShort(BaseModel):
    """What is flagged in a contract, by kind, for the place where it is approved."""

    cannot_pass: list[CannotPass] = Field(default_factory=list)
    others: int = 0  # checks with a flag of their own
    together: int = 0  # lines of the other kind that are about the checks together


def cannot_pass(contract: Contract) -> list[CannotPass]:
    """The findings that no correct app can pass a check of ``contract``, or two of them."""
    alone = [
        CannotPass(checks=[c.id], flag=flag)
        for c in contract.criteria
        if c.check is not None
        for flag in surely_never_changes(c.check, f"{contract.goal}\n{c.description}")
    ]
    checks = [(c.id, c.check) for c in contract.criteria if c.check is not None]
    return alone + [CannotPass(checks=list(pair.about), flag=pair.flag) for pair in [*opposites(checks), *contradictions(checks)] if pair.about]


def in_short(contract: Contract, seen: str | None = None) -> InShort:
    """The flags of ``contract`` by kind. ``seen``: the text of the pages it was drafted from (``lint.py``)."""
    first = cannot_pass(contract)
    said = {one.flag for one in first}
    return InShort(cannot_pass=first, others=sum(any(flag not in said for flag in flags) for flags in contract_flags(contract, seen).values()), together=sum(flag not in said for flag in contract_gaps(contract, seen)))


def named(checks: Sequence[str], most: int = _MAX_NAMED) -> str:
    """``[a]``, ``[a] and [b]``, ``[a], [b] and [c]``: each once, and not without end."""
    ids = [f"[{one_line(check_id, _MAX_ID_CHARS)}]" for check_id in dict.fromkeys(checks)]
    if len(ids) > most:
        return f"{', '.join(ids[:most])} and {len(ids) - most} more"
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}" if ids else ""


def none_can_pass(found: Sequence[CannotPass]) -> str:
    """``no correct app can pass [a] and [b] as they are written, as far as code can tell``; '' for none."""
    checks = list(dict.fromkeys(check_id for one in found for check_id in one.checks))
    written = "it is written" if len(checks) == 1 else "they are written"
    return f"no correct app can pass {named(checks)} as {written}, as far as code can tell" if checks else ""


def why_none(found: Sequence[CannotPass]) -> str:
    """The reasons of ``found``, for a place where no flag stands beside the checks. A check's text is a model's: cut, and one line."""
    told = " ".join(f"{one_line(one.flag, _MAX_FLAG_CHARS)}." for one in found[:_MAX_TOLD])
    return f"{told} And {len(found) - _MAX_TOLD} more like it." if len(found) > _MAX_TOLD else told


def approved_with(flags: Sequence[str], found: Sequence[CannotPass], proven: Collection[str] = ()) -> str:
    """What the end of a run that did not succeed says of the flags it was approved with (``lint.py: approval_flags``); '' for none.

    A flag is no reason of the failure by itself, so the line only names the checks. Their flags are in the report. A check
    that is ``proven`` is not named: the rule was wrong about it, or it is no part of what failed.
    """
    both = [one for one in found if not set(one.checks) & set(proven)]
    first = none_can_pass(both)
    said = {check_id for one in both for check_id in one.checks}
    others = [flag[1:].partition("] ")[0] for flag in flags if flag.startswith("[")] + [check_id for one in found for check_id in one.checks]
    others = [check_id for check_id in dict.fromkeys(others) if check_id not in said and check_id not in proven]
    parts = [first] if first else []
    if others:
        parts.append(f"{named(others)} {'was' if len(others) == 1 else 'were'} flagged when the checks were approved")
    if not parts and any(flag.startswith(ACROSS) for flag in set(flags) - {one.flag for one in found}):
        return "the checks were flagged together when they were approved"
    return "; ".join(parts)
