"""A check that is doubted by a rule that compared the checks' steps (#250, #312).

Seen live: a check no correct page passes was repaired three times, a correct filter was removed to make it
pass, and the run said Succeeded.

When a failure is one of the facts ``crew/checkfacts.py`` computes (its step acts inside an item a
"... only" filter just hid, or a sibling check expects that item hidden), no coding turn is spent on that
check and no lead about it reaches the coding agent. Other failures are still repaired; when only doubted
ones are left the run ends as ``needs_human``. The check is replayed as before and still decides: nothing
here passes a run, fails one or drops a check.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from contexer.controller.shared import sig_label, signatures
from contexer.crew.diagnoser import Failure
from contexer.gate.models import RunResult
from contexer.graph.facts import _failures

# Doubted checks a reason names; the rest are counted.
_MAX_NAMED = 2


def set_aside(failures: Sequence[Failure]) -> list[Failure]:
    """The failures a rule doubts: each is the fact code computed from the checks (``Failure.suspect``)."""
    return [failure for failure in failures if failure.suspect]


def doubted_labels(result: RunResult) -> dict[str, str]:
    """``contract/check`` -> the fact, for every failure of ``result`` a rule doubts."""
    return {failure.label: failure.suspect for failure in set_aside(_failures(result))}


def what_to_do(labels: Sequence[str]) -> str:
    """How a person corrects a doubted check: the file, and the command that approves it again."""
    contracts = list(dict.fromkeys(label.rsplit("/", 1)[0] for label in labels))
    one = contracts[0] if contracts else "ID"
    return (
        f"Correct the check in .contexer/contracts/{one}.json (or take it out), approve it again with "
        f"`contexer contract approve {one}`, and run again."
    )


def _named(doubted: Mapping[str, str]) -> str:
    names = list(doubted)
    more = f" (and {len(names) - _MAX_NAMED} more)" if len(names) > _MAX_NAMED else ""
    return " ".join(f"[{label}] {doubted[label]}" for label in names[:_MAX_NAMED]) + more


def only_doubted(result: RunResult) -> str:
    """What to say when every failure that counts is one a rule doubts: no coding turn is worth it. '' otherwise."""
    doubted = doubted_labels(result)
    if not doubted or {sig_label(s) for s in signatures(result)} != set(doubted):
        return ""
    return (
        f"the check may be one no correct page can pass. {_named(doubted)} A program compared the checks' steps; "
        f"no model said so, and no check was passed or dropped. {what_to_do(list(doubted))}"
    )


def with_doubts(known: Mapping[str, Any], result: RunResult, n: int) -> dict[str, Any]:
    """The run's doubted checks with those of attempt ``n``: ``contract/check`` -> the fact and the attempt it was first seen in."""
    return {**{label: {"attempt": n, "fact": fact} for label, fact in doubted_labels(result).items()}, **known}


def rule_doubt_line(known: Mapping[str, Any], *, succeeded: bool, reason: str = "") -> str:
    """What the end of a run says of the checks a rule doubted; '' with none, or when the reason says it already.

    On a run that succeeded the doubted check passes now, and that is the thing to read: a repair may have
    changed what the goal asks for to get there.
    """
    left = {label: str(seen.get("fact") or "") for label, seen in known.items() if str(seen.get("fact") or "") not in reason}
    if not left:
        return ""
    if succeeded:
        first = min(int(seen.get("attempt") or 1) for seen in known.values())
        return (
            f"A rule doubted a check after attempt {first} and it passes now: {_named(left)} Read what the change does "
            "there before you merge: a repair may have changed what the goal asks for to make it pass."
        )
    return f"A rule doubts a check, by its steps alone: {_named(left)} {what_to_do(list(left))}"

