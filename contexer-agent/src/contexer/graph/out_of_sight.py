"""A message that answers a press and stands outside the window, as a note beside a run that passed (#508).

The replay measures it (``verification/sight.py``) and no model has a part in it, so it is a fact. It is no failure: the text
is on the page, and what a check says decides. It is a note for a person and no turn of the coding agent is paid for it: an app
may show a text there on purpose, and no program can tell that from the goal. It never stands in the place of "Succeeded".
"""

from __future__ import annotations

from collections.abc import Sequence

from contexer.crew.reviewer import ReviewNote
from contexer.verification.checks import CheckResult, OutOfSight

_MOST_NAMED = 2
_MOST_LISTED = 6


def out_of_sight_notes(results: Sequence[CheckResult]) -> list[ReviewNote]:
    """One note for a person of what the replays of ``results`` measured, each text once."""
    facts: dict[tuple[str, str], OutOfSight] = {}
    for fact in (one for result in results if result.passed for one in result.out_of_sight):
        known = facts.get((fact.pressed, fact.text))
        if known is None or fact.away > known.away:
            facts[fact.pressed, fact.text] = fact
    if not facts:
        return []
    lines = [fact.line() for fact in facts.values()]
    named = "; ".join([lines[0], *(line.replace("When", "when", 1) for line in lines[1:_MOST_NAMED])])
    more = f"; and {len(lines) - _MOST_NAMED} more" if len(lines) > _MOST_NAMED else ""
    note = ReviewNote(
        severity="medium",
        category="other",
        source="sight",
        backed=True,
        for_person=True,
        explanation=f"{named}{more}. Whoever pressed it does not see it there. The checks pass, as it is on the page.",
        evidence="\n".join([*lines[:_MOST_LISTED], *([f"and {len(lines) - _MOST_LISTED} more"] if len(lines) > _MOST_LISTED else [])]),
    )
    return [note]
