"""A check that is doubted: by a rule in code, and by the coding agent in its own words (#250, #312).

Seen live: a check no correct page passes was repaired three times, a correct filter was removed to make it
pass, and the run said Succeeded. The coding agent had written "this weakens the feature semantics", and
nothing read it.

Two things, kept apart:

* **A rule stops repairs.** When a failure is one of the facts ``crew/checkfacts.py`` computes (its step acts
  inside an item a "... only" filter just hid, or a sibling check expects that item hidden, or all that holds a
  name it expects to be gone is an older element, or the page does not tell which item is under a heading, or the value it
  expects of a row it does not touch was never on the page), no coding turn is spent on that check and no lead about it
  reaches the coding agent. Other failures are still repaired; when only doubted ones are left the run ends as
  ``needs_human``. The check is replayed as before and still decides: nothing here passes a run, fails one or
  drops a check.
* **A remark is shown.** A sentence of the coding agent that doubts a check is put beside the result, on a run
  that succeeded too. It is a phrase list, so it is a signal to read and never a verdict.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from contexer.controller.models import Attempt
from contexer.controller.shared import sig_label, signatures
from contexer.crew.checkfacts import SEEN_IN_REPLAY
from contexer.crew.diagnoser import Failure
from contexer.gate.models import RunResult
from contexer.graph.facts import _failures

# What a coding agent writes when it thinks a check asks for the wrong thing. Small and explainable on purpose.
DOUBT_PHRASES = (
    "contradict",
    "weakens the feature",
    "weaken the feature",
    "cannot both",
    "can't both",
    "mutually exclusive",
    "check is wrong",
    "check itself is wrong",
    "check seems wrong",
    "check looks wrong",
    "check may be wrong",
    "conflicts with the goal",
    "conflict with the goal",
    "contrary to the goal",
    "impossible to satisfy",
    "cannot be satisfied",
)
# Sentences kept of one turn, lines said of one run, and the length of a sentence.
MAX_AGENT_DOUBTS = 3
MAX_DOUBT_CHARS = 300
# Doubted checks a reason names; the rest are counted.
_MAX_NAMED = 2

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def doubt_sentences(text: str) -> list[str]:
    """The sentences of ``text`` that hold one of :data:`DOUBT_PHRASES`, each on one line and cut to length."""
    found: list[str] = []
    for sentence in _SENTENCE.split(text or ""):
        said = " ".join(sentence.split())
        if said and any(phrase in said.lower() for phrase in DOUBT_PHRASES):
            found.append(said if len(said) <= MAX_DOUBT_CHARS else said[: MAX_DOUBT_CHARS - 1].rstrip() + "…")
        if len(found) == MAX_AGENT_DOUBTS:
            break
    return found


def turn_doubts(during: Sequence[str], summary: str) -> list[str]:
    """What one turn said that doubts a check: while it worked (``during``) and in its last message. Text that is already masked."""
    return list(dict.fromkeys([*during, *doubt_sentences(summary)]))[:MAX_AGENT_DOUBTS]


def agent_doubt_lines(attempts: Sequence[Attempt]) -> list[str]:
    """One line for each remark, for the summary, ``run.json`` and the pull request: at most :data:`MAX_AGENT_DOUBTS`."""
    lines = [
        f'The coding agent doubted a check: "{said}" (attempt {attempt.n}). That is its own remark, not a verified fact.'
        for attempt in attempts
        for said in attempt.agent.doubts
    ]
    return lines[-MAX_AGENT_DOUBTS:]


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
    or_app = ", or the app did not do it" if any(f.suspect_kind in SEEN_IN_REPLAY for f in set_aside(_failures(result))) else ""
    return (
        f"the check may be one no correct page can pass{or_app}. {_named(doubted)} A program read this from the checks and "
        f"what the browser saw; no model said so, and no check was passed or dropped. {what_to_do(list(doubted))}"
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
    return f"A rule doubts a check, and no model said so: {_named(left)} {what_to_do(list(left))}"

