"""Which findings say that no correct app can pass a check, and which only that it may prove too little (#317).

Both were a flag beside the check, and ``--yes`` read neither: a run was approved and paid for although Contexer itself
had said that two of its checks cannot both pass. Now the first kind stops ``--yes`` before any coding turn. A person at
the prompt is told of both, each in its own words, and decides.

Four findings are of the first kind (``cannot_pass``). Each follows from the steps and expectations as they are written:

- two checks of which one expects gone what the other's next step acts on (``filters.py: contradictions``);
- two checks with the same steps that expect the opposite of one element (``filters.py: opposites``);
- a step inside an item that a filter hides, when the check made the item and gave it nothing the filter keeps
  (``filters.py: hidden_items``);
- an order that puts an item the check made and left alone before one the goal puts first
  (``owndata.py: orders_against_the_goal``).

They can be wrong all the same: something may be shown only for a moment, a control called "... only" may be no filter,
and the third and fourth read words of the goal. So the refusal says that a rule can be wrong and names the way on.

Every other flag is of the second kind, also one that says a right app may fail the check. Those rest on what the page was
before the change (an option of a select, a placeholder that is not there, the value of a row, an empty list, a longer
name), on how the page is built (the item's own name, a form in place of its row) or on the app's own data (an item the
check did not make), and code cannot tell whether that holds for the app that comes. Their words say on what they rest.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field

from contexer.contract.filters import contradictions, hidden_items, opposites
from contexer.contract.lint import contract_flags, contract_gaps
from contexer.contract.models import Contract
from contexer.contract.owndata import orders_against_the_goal

# How many checks one line names.
_MAX_NAMED = 6


class CannotPass(BaseModel):
    """One finding that no correct app can pass what it is about: the checks it names, and the flag they are shown with."""

    checks: list[str]
    flag: str


class InShort(BaseModel):
    """What is flagged in a contract, by kind, for the place where it is approved."""

    cannot_pass: list[CannotPass] = Field(default_factory=list)
    others: int = 0  # checks with a flag of the other kind
    together: int = 0  # lines of the other kind that are about the checks together


def cannot_pass(contract: Contract, seen: str | None = None) -> list[CannotPass]:
    """The findings that no correct app can pass a check of ``contract``. ``seen``: the pages it was drafted from (``lint.py``)."""
    checks = [(c.id, c.check) for c in contract.criteria if c.check is not None]
    found: list[CannotPass] = []
    for check_id, check in checks:
        found += [CannotPass(checks=[check_id], flag=item.flag) for item in hidden_items(check, contract.goal, seen) if item.sure]
        found += [CannotPass(checks=[check_id], flag=order.flag) for order in orders_against_the_goal(check, contract.goal) if order.sure]
    pairs = [*opposites(checks), *contradictions(checks)]
    return found + [CannotPass(checks=list(pair.about), flag=pair.flag) for pair in pairs if pair.about]


def in_short(contract: Contract, seen: str | None = None) -> InShort:
    """The flags of ``contract`` counted by kind. A check that has both kinds is in both."""
    first = cannot_pass(contract, seen)
    said = {one.flag for one in first}
    others = sum(any(flag not in said for flag in flags) for flags in contract_flags(contract, seen).values())
    return InShort(cannot_pass=first, others=others, together=sum(flag not in said for flag in contract_gaps(contract, seen)))


def named(checks: Sequence[str], most: int = _MAX_NAMED) -> str:
    """``[a]``, ``[a] and [b]``, ``[a], [b] and [c]``: each once, and not without end."""
    ids = [f"[{check_id}]" for check_id in dict.fromkeys(checks)]
    if len(ids) > most:
        return f"{', '.join(ids[:most])} and {len(ids) - most} more"
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}" if ids else ""


def none_can_pass(found: Sequence[CannotPass]) -> str:
    """``no correct app can pass [a] and [b] as they are written, as far as code can tell``; '' for none."""
    checks = list(dict.fromkeys(check_id for one in found for check_id in one.checks))
    if not checks:
        return ""
    return f"no correct app can pass {named(checks)} as {'it is' if len(checks) == 1 else 'they are'} written, as far as code can tell"


def approved_with(flags: Sequence[str], found: Sequence[CannotPass]) -> str:
    """What the end of a run that did not succeed says of the flags it was approved with (``lint.py: approval_flags``); '' for none.

    A flag is no reason of the failure by itself, so the line only names the checks. Their flags are in the report.
    """
    if not flags:
        return ""
    first = none_can_pass(found)
    said = {one.flag for one in found}
    others = [flag[1:].partition("] ")[0] for flag in flags if flag.startswith("[") and flag[1:].partition("] ")[2] not in said]
    parts = [first] if first else []
    if others:
        parts.append(f"{named(others)} {'was' if len(set(others)) == 1 else 'were'} flagged when the checks were approved")
    return "; ".join(parts) or "the checks were flagged together when they were approved"
