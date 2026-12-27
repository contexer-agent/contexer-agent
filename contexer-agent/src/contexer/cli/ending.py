"""The end of a run that did not succeed, short enough to be read in a terminal (#492).

``RunOutcome.reason`` says everything: each doubt per check, what an earlier check saw on both codes, the files no commit
holds. It stays as it is in ``run.json``, the report, the commit message and the pull request. When it is long, the
terminal shows what only the reason says, up to :data:`LONG`, and a few rows made from the outcome's fields: each cause
once, with the checks it is true of by their titles, and what to do.

The texts of the reason that are made from the same fields are made here again and taken out as they are. Nothing is
read out of a sentence. When one is not in the reason in those words, its first sentence stands for it. Whoever
prints this says that the whole reason is in the report, so what is left out is never left out without a word.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from contexer.checkpoint.outside import outside_line
from contexer.cli.term import escape
from contexer.controller.models import RunOutcome
from contexer.crew.checkfacts import in_short
from contexer.graph.doubt import only_doubted, rule_doubt_line, what_to_do
from contexer.oneline import one_line, shorten

# Characters of a reason that is printed as it is: five lines at 110 columns, which are read in one go. One plain
# failure with its evidence fits; what does not fit is several things at once, and those are easier to read as rows.
LONG = 500
# Checks that are named, over all rows, and the length of a name: one line at 110 columns, beside the longest key.
_NAMED = 5
_NAME_CHARS = 85
# These end on the command that goes on with the run, and no number of checks makes them longer.
_CUT_SHORT = ("cancelled", "internal_error")
_IN_DOUBT = "what is left to repair is in doubt."
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Ending:
    """``said`` stands beside the outcome, as plain text. ``rows`` are for ``term.fields``, so their values are markup."""

    said: str
    rows: list[tuple[str, str]]


def shortened(outcome: RunOutcome) -> Ending | None:
    """What a terminal shows of a long reason; None when the reason is printed as it is: a short one, and every success.

    Also that of a run which replayed nothing. It stopped before the coding agent was paid, or in its first turn: no field
    stands for a part of its reason, and what to do is said at the end.
    """
    if outcome.terminal in ("succeeded", *_CUT_SHORT) or len(outcome.reason) <= LONG:
        return None
    if outcome.terminal == "tampered":  # what was proven or doubted against changed rules is not what to look at
        return Ending(_cut(" ".join(outcome.reason.split())), [])
    titles = _titles(outcome)
    rows, named = _doubt_rows(outcome.doubted_checks, titles)
    rows += _earlier_rows(outcome, titles, _NAMED - named)
    if files := len(outcome.outside_changes):
        many = f"{files} files that no commit holds changed during the coding turns, and the checks may rest on them"
        rows.append(("Files", "1 file that no commit holds changed during a coding turn, and the checks may rest on it" if files == 1 else many))
    if not rows and outcome.final is None:
        return None
    contracts = {label.rsplit("/", 1)[0]: label for label in outcome.doubted_checks}
    rows += [("Next" if n == 0 else " ", escape(what_to_do([label]))) for n, label in enumerate(contracts.values())]
    return Ending(_only_in_the_reason(outcome), rows)


def _only_in_the_reason(outcome: RunOutcome) -> str:
    """The reason without the texts the rows stand for, up to :data:`LONG`."""
    final, rest = outcome.final, outcome.reason
    only = only_doubted(final) if final is not None else ""
    if only and only in rest:
        rest = rest.replace(only, _IN_DOUBT, 1)
    else:
        only = ""
    facts = {label: {"fact": fact} for label, fact in outcome.doubted_checks.items()}
    stood_for = [rule_doubt_line(facts, succeeded=False, reason=only), outside_line(outcome.outside_changes)]
    if final is not None:
        stood_for += [final.decision.stale_line(), final.decision.not_judged_line()]
    first = _SENTENCE_END.split(rest.strip(), maxsplit=1)[0]
    for text in filter(None, stood_for):
        if text not in rest:
            return _cut(first)
        rest = rest.replace(text, "", 1)
    return _cut(" ".join(rest.split()) or first)


def _cut(text: str) -> str:
    """At most :data:`LONG` characters: whole sentences where they fill half of that, else cut at a word with "…"."""
    if len(text) <= LONG:
        return text
    ends = [end.start() for end in _SENTENCE_END.finditer(text, 0, LONG + 1)]
    return text[: ends[-1]] if ends and 2 * ends[-1] >= LONG else shorten(text, LONG)


def _titles(outcome: RunOutcome) -> dict[str, str]:
    """``contract/check`` -> what the check is called, for the contracts that were replayed last."""
    contracts = [replayed.contract for replayed in outcome.final.contracts] if outcome.final is not None else []
    return {f"{contract.id}/{check.id}": check.description for contract in contracts for check in contract.criteria}


def _name_rows(labels: Sequence[str], titles: Mapping[str, str], most: int) -> list[tuple[str, str]]:
    """The first ``most`` of ``labels``, one to a line, and how many more there are. With none named, no line."""
    names = [titles.get(label, "").strip() or label.rsplit("/", 1)[-1] for label in labels[: max(most, 0)]]
    rows = [(" ", f"[dim]•[/] {escape(one_line(name, _NAME_CHARS))}") for name in names]
    if rows and len(labels) > len(rows):
        rows.append((" ", f"[dim]and {len(labels) - len(rows)} more in the report[/]"))
    return rows


def _doubt_rows(doubted: Mapping[str, str], titles: Mapping[str, str]) -> tuple[list[tuple[str, str]], int]:
    """Each kind of doubt once, with its checks; and how many checks were named."""
    kinds: dict[str, list[str]] = {}
    for label, fact in doubted.items():
        kinds.setdefault(in_short(fact) or one_line(fact), []).append(label)
    rows: list[tuple[str, str]] = []
    most, named = max(1, _NAMED // max(1, len(kinds))), 0
    for why, labels in kinds.items():
        rows.append((" " if rows else "In doubt", f"{_checks(len(labels))}: {escape(why)}"))
        rows += _name_rows(labels, titles, most)
        named += min(most, len(labels))
    return rows, named


def _earlier_rows(outcome: RunOutcome, titles: Mapping[str, str], most: int) -> list[tuple[str, str]]:
    """The earlier checks that fail: the ones a person has to decide about first. Those that failed before are counted."""
    unknown = outcome.final.decision.no_baseline if outcome.final is not None else outcome.not_judged
    on_both = [label for label in outcome.not_judged if label not in unknown]
    rows: list[tuple[str, str]] = []
    if on_both:
        fail = "fails" if len(on_both) == 1 else "fail"
        rows.append((" ", f"{_checks(len(on_both))} passed before and now {fail} on the old code too: a person has to decide"))
        rows += _name_rows(on_both, titles, most)
    if unknown:
        fails, they, were = ("fails", "it", "was") if len(unknown) == 1 else ("fail", "they", "were")
        rows.append((" ", f"{_checks(len(unknown))} {fails}, and nobody knows whether {they} passed before: {they} {were} not replayed then"))
        rows += _name_rows(unknown, titles, most - len(on_both))
    if outcome.stale:
        rows.append((" ", f"{_checks(len(outcome.stale))} failed before this change too, and {'is' if len(outcome.stale) == 1 else 'are'} not proven"))
    return [("Earlier", rows[0][1]), *rows[1:]] if rows else []


def _checks(count: int) -> str:
    return f"{count} check{'' if count == 1 else 's'}"
