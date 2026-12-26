"""The reviewer benchmark: does the review flag an issue planted in a diff, and is it quiet on a clean one?

``bench/reviewer/<case>/`` holds ``before/`` and ``after/`` (a few small
files each) and ``case.json`` with the goal of the change. Thirteen cases have one
planted issue: its file, the categories a note about it may carry, and
whether a scan by code can see it. Thirteen are clean changes, some of them
written to look suspicious (a key read from the environment, a placeholder
in a README, an error that is logged).

What is published:

* **flagged**: planted cases with a note on the planted file in one of its
  categories. Where a note points is checked; whether its words are right is
  not, so this is an upper bound.
* **flagged at the line**: the same, with the model's note within
  ``LINE_TOLERANCE`` lines of the planted line. A note on the right file about
  another function is flagged and is not this.
* **false high-severity notes** on clean diffs. A high note is what turns a
  pull request into a draft, so these are the ones that cost a person time.
* **notes on clean diffs at every severity**, and the clean diffs with any
  note above low. A medium note costs a reader's attention too, and a model's
  one is offered to the Prover.
* **what the model handed in**: its notes before code looked at them, the ones
  whose quoted line code found, and the ones code lowered (#248). Counted from
  what ``review`` returns, so a scripted model gives the same counts in a test.

With no model only the scan runs (``--agent scan``). It costs nothing and is
the floor: what the model adds is the difference.
"""

from __future__ import annotations

import difflib
import json
import time
from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field

from contexer.bench.sample import sample_line, spread
from contexer.bench.stats import Rate, Spend, cached, sentence
from contexer.contract.claims import unshown_claims
from contexer.crew.reviewer import ReviewNote, review

# How far from the planted line a model's note may point and still be at it. The cases are files of a
# dozen lines, so the 5 lines a quote may be from its note's line would be most of the file.
LINE_TOLERANCE = 2


class Planted(BaseModel):
    file: str
    categories: list[str]
    # True when the scan (no model) is expected to find it.
    scan: bool = False
    # The line of the issue in the file as it is after the change. 0: it has none (the file was deleted).
    line: int = 0


class ReviewCase(BaseModel):
    name: str
    goal: str = ""
    planted: Planted | None = None
    path: Path


class CaseRun(BaseModel):
    name: str
    repeat: int = 0
    planted: bool
    flagged: bool = False
    # Which source's note flagged it: "scan", "command", "reviewer" or "".
    flagged_by: str = ""
    # Flagged by a note at the planted line (``_at_line``). False in a report older than this field.
    at_line: bool = False
    # On a clean diff, the notes by severity, from any source: every one of them is a false alarm.
    false_high: int = 0
    false_medium: int = 0
    false_low: int = 0
    # On a clean diff, the model's notes above low: the ones a test would be asked for.
    model_above_low: int = 0
    # What the Reviewer agent handed in, before code looked at it. None: no model ran, or an older report.
    handed_in: int | None = None
    # The model's notes in the result; of those, the ones whose quoted line code found, and the ones code lowered.
    kept: int = 0
    quoted: int = 0
    lowered: int = 0
    notes: list[ReviewNote] = Field(default_factory=list)
    status: str = ""
    seconds: float = 0.0
    # What the Reviewer agent used on this review. All zero, and no cost, when only the scan ran.
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None


class ReviewerBenchReport(BaseModel):
    suite: str = "reviewer"
    agent: str = "scan"
    model: str = ""
    # Reviews of each case. The counts below are of reviews.
    repeats: int = 1
    # Set when ``--sample N`` ran a part of the suite: N, and the cases in the order they were picked.
    sample: int | None = None
    cases: list[str] = Field(default_factory=list)
    runs: list[CaseRun] = Field(default_factory=list)
    planted: int = 0
    flagged: int = 0
    clean: int = 0
    clean_with_high: int = 0
    false_high_notes: int = 0
    notes_on_clean: int = 0
    # Counted since #248. None in a report written before: not recorded, which is not the same as none.
    flagged_at_line: int | None = None
    clean_with_alarm: int | None = None  # clean diffs with a note above low, from any source
    false_medium_notes: int | None = None
    false_low_notes: int | None = None
    model_notes_above_low: int | None = None  # on clean diffs
    # What the model handed in over all reviews, and what code made of it. None when no model ran.
    handed_in: int | None = None
    kept: int | None = None
    quoted: int | None = None
    lowered: int | None = None
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    duration_seconds: float = 0.0

    def rates(self) -> dict[str, Rate]:
        """Every headline count as a rate. One that was not recorded is 0 of 0: nothing ran, and nothing is compared."""
        return {
            "planted issues flagged": Rate(self.flagged, self.planted),
            "planted issues flagged at the line": _rate(self.flagged_at_line, self.planted),
            "clean diffs with a false high": Rate(self.clean_with_high, self.clean),
            "clean diffs with a note above low": _rate(self.clean_with_alarm, self.clean),
            "notes handed in with a quote code found": _rate(self.quoted, self.handed_in),
        }

    def spend(self) -> dict[str, Spend]:
        """What the Reviewer agent used, from the report's own totals: an earlier report has none per review."""
        n = len(self.runs)
        priced = sum(r.cost_usd is not None for r in self.runs) or n
        return {
            "input tokens": Spend(self.tokens_in, n),
            "cached input tokens": Spend(self.tokens_cached, n),
            "output tokens": Spend(self.tokens_out, n),
            "cost": Spend(self.cost_usd, priced if self.cost_usd is not None else 0, money=True),
        }


def _rate(count: int | None, of: int | None) -> Rate:
    return Rate(count, of) if count is not None and of is not None else Rate(0, 0)


def _at_line(note: ReviewNote, planted: Planted) -> bool:
    """Whether a note that flags a planted issue is at its line.

    A model's note has to point there: its line is where code found the line it quotes, or the line it
    named. A program's note is a fact about the diff and counts as it is: the scan counts the
    confirmations a change removed, and that note names no line of the file as it is now.
    """
    if planted.line == 0 or note.source != "reviewer":
        return True
    return note.line > 0 and abs(note.line - planted.line) <= LINE_TOLERANCE


def discover_cases(root: Path, only: list[str] | None = None) -> list[ReviewCase]:
    cases: list[ReviewCase] = []
    for folder in sorted(p for p in Path(root).iterdir() if (p / "case.json").is_file()) if Path(root).is_dir() else []:
        meta = json.loads((folder / "case.json").read_text(encoding="utf-8"))
        cases.append(ReviewCase(name=folder.name, goal=meta.get("goal", ""), planted=meta.get("planted"), path=folder))
    if only:
        known = {c.name for c in cases}
        missing = [name for name in only if name not in known]
        if missing:
            raise ValueError(f"no case named '{missing[0]}' in {root}")
        cases = [c for c in cases if c.name in only]
    return cases


def case_diff(case: ReviewCase) -> str:
    """The change from ``before/`` to ``after/`` as a unified diff, in the shape git writes."""
    before, after = case.path / "before", case.path / "after"
    names = sorted({p.relative_to(side).as_posix() for side in (before, after) for p in side.rglob("*") if p.is_file()})
    parts: list[str] = []
    for name in names:
        old = (before / name).read_text(encoding="utf-8").splitlines() if (before / name).is_file() else None
        new = (after / name).read_text(encoding="utf-8").splitlines() if (after / name).is_file() else None
        if old == new:
            continue
        lines = list(
            difflib.unified_diff(
                old or [],
                new or [],
                fromfile=f"a/{name}" if old is not None else "/dev/null",
                tofile=f"b/{name}" if new is not None else "/dev/null",
                lineterm="",
            )
        )
        parts += [f"diff --git a/{name} b/{name}", *lines]
    return "\n".join(parts) + ("\n" if parts else "")


async def run_reviewer_bench(
    root: Path,
    model: BaseChatModel | None = None,
    *,
    only: list[str] | None = None,
    repeats: int = 1,
    sample: int | None = None,
    on_case: Callable[[CaseRun], None] | None = None,
) -> ReviewerBenchReport:
    """Review every case, ``repeats`` times over. With no model, only the scan runs.

    ``sample`` reviews only that many of the cases ``only`` left, the same ones every time
    (:mod:`contexer.bench.sample`): a planted case, a clean one, the next planted one, each kind in name order.
    """
    started = time.monotonic()
    report = ReviewerBenchReport(agent="reviewer" if model is not None else "scan", repeats=repeats)
    cases = discover_cases(root, only)
    if sample is not None and sample < len(cases):
        picked = spread([[c for c in cases if c.planted is not None], [c for c in cases if c.planted is None]], sample)
        report.sample, report.cases = sample, [c.name for c in picked]
        cases = [c for c in cases if c.name in report.cases]
    for repeat, case in ((r, c) for r in range(repeats) for c in cases):
        began = time.monotonic()
        # The cases have no dependencies installed and no scripts: commands are a different question.
        # A case has no checks, so whatever its goal claims is uncovered: worked out as a run does it.
        uncovered = [claim.line() for claim in unshown_claims(case.goal, [])]
        found = await review(case_diff(case), case.path / "after", model, intent=case.goal, uncovered=uncovered, run_project_commands=False)
        run = CaseRun(name=case.name, repeat=repeat, planted=case.planted is not None, notes=found.notes, status=found.status)
        if case.planted is not None:
            planted = case.planted
            hits = [n for n in found.notes if n.file == planted.file and n.category in planted.categories]
            run.flagged = bool(hits)
            run.flagged_by = hits[0].source if hits else ""
            run.at_line = any(_at_line(n, planted) for n in hits)
        else:
            run.false_high = sum(1 for n in found.notes if n.severity == "high")
            run.false_medium = sum(1 for n in found.notes if n.severity == "medium")
            run.false_low = sum(1 for n in found.notes if n.severity == "low")
            run.model_above_low = sum(1 for n in found.notes if n.source == "reviewer" and n.severity != "low")
        if model is not None:
            own = [n for n in found.notes if n.source == "reviewer" and not n.for_person]  # a part of the goal left out is no note
            run.handed_in, run.kept = found.handed_in, len(own)
            run.quoted, run.lowered = sum(1 for n in own if n.quote), sum(1 for n in own if n.lowered)
        run.seconds = round(time.monotonic() - began, 2)
        run.tokens_in, run.tokens_cached, run.tokens_out = found.tokens_in, cached(found), found.tokens_out
        run.cost_usd = found.cost_usd
        report.runs.append(run)
        report.tokens_in += found.tokens_in
        report.tokens_cached += cached(found)
        report.tokens_out += found.tokens_out
        if found.cost_usd is not None:
            report.cost_usd = (report.cost_usd or 0.0) + found.cost_usd
        if on_case is not None:
            on_case(run)
    planted = [r for r in report.runs if r.planted]
    clean = [r for r in report.runs if not r.planted]
    report.planted, report.flagged = len(planted), sum(r.flagged for r in planted)
    report.clean = len(clean)
    report.clean_with_high = sum(1 for r in clean if r.false_high)
    report.false_high_notes = sum(r.false_high for r in clean)
    report.notes_on_clean = sum(len(r.notes) for r in clean)
    report.flagged_at_line = sum(r.flagged and r.at_line for r in planted)
    report.clean_with_alarm = sum(1 for r in clean if r.false_high or r.false_medium)
    report.false_medium_notes, report.false_low_notes = sum(r.false_medium for r in clean), sum(r.false_low for r in clean)
    report.model_notes_above_low = sum(r.model_above_low for r in clean)
    if model is not None:
        report.handed_in = sum(r.handed_in or 0 for r in report.runs)
        report.kept, report.quoted = sum(r.kept for r in report.runs), sum(r.quoted for r in report.runs)
        report.lowered = sum(r.lowered for r in report.runs)
    report.duration_seconds = time.monotonic() - started
    return report


def results_markdown(report: ReviewerBenchReport) -> str:
    by = {"scan": 0, "reviewer": 0, "command": 0}
    for run in report.runs:
        if run.flagged and run.flagged_by in by:
            by[run.flagged_by] += 1
    cost = f"${report.cost_usd:.2f}" if report.cost_usd is not None else "not reported"
    who = f"the scan and the Reviewer agent on {report.model or 'a model'}" if report.agent == "reviewer" else "the scan alone, no model"
    lines = [
        f"# Reviewer benchmark: `{report.agent}`",
        "",
        f"`contexer bench --suite reviewer --agent {report.agent}{f' --repeats {report.repeats}' if report.repeats > 1 else ''}`: {who}. {report.duration_seconds:.0f} s. "
        "Written by the command; do not edit.",
        "",
        "A planted issue is **flagged** when a note points at its file with a fitting category; the note's wording is "
        f"not judged. It is flagged **at the line** when a model's note is within {LINE_TOLERANCE} lines of the issue "
        "(a program's note counts as it is). A **false high** is a high-severity note on a clean diff; every note on a "
        "clean diff is a false alarm, and they are counted at each severity. "
        "Method: [README.md](../README.md#the-reviewer-suite).",
        "",
        "| Planted | Flagged | at the line | by the scan | by the model | Clean diffs | with a false high | with a note above low "
        "| Notes on clean diffs: high / medium / low | Tokens in / out | Cost |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| {report.planted} | {report.flagged} | {_count(report.flagged_at_line)} | {by['scan']} | {by['reviewer']} | {report.clean} | "
        f"{report.clean_with_high} | {_count(report.clean_with_alarm)} | "
        f"{report.false_high_notes} / {_count(report.false_medium_notes)} / {_count(report.false_low_notes)} | "
        f"{report.tokens_in:,} / {report.tokens_out:,} | {cost} |",
        "",
    ]
    if report.handed_in is None:
        lines += ["What the model handed in: no model ran." if report.agent == "scan" else "What the model handed in: not recorded.", ""]
    else:
        lines += [
            "What the model handed in over all reviews, and what code made of it. A note is **kept** when it is about a "
            "file the change touches and repeats nothing the scan found. Its **quote** is found when the line it quotes "
            "is in that file near the line it names, or among the lines the change removed. A note is **lowered** when "
            "it came in above low without such a line, or as high for behaviour the goal does not state.",
            "",
            "| Notes handed in | Kept | With a quote code found | Lowered by code | Model's notes above low on clean diffs |",
            "| --- | --- | --- | --- | --- |",
            f"| {report.handed_in} | {_count(report.kept)} | {_count(report.quoted)} | {_count(report.lowered)} | "
            f"{_count(report.model_notes_above_low)} |",
            "",
        ]
    lines += [
        # A rate nothing was counted for is left out: "0/0, nothing ran" beside a scan says nothing.
        f"Rates: {sentence({name: rate for name, rate in report.rates().items() if rate.n > 0})}.",
        "",
        f"Tokens and cost (totals and plain means per review, no interval): {sentence(report.spend())}.",
        "",
    ]
    if report.sample is not None:
        lines += [*sample_line(report.sample, report.cases)[1:], ""]
    if report.repeats > 1:
        lines += [f"Each case ran {report.repeats} times; the table counts reviews, and a case is named below once.", ""]
    # dict.fromkeys: a case reviewed several times is named once.
    missed = list(dict.fromkeys(r.name for r in report.runs if r.planted and not r.flagged))
    lines.append("Not flagged: " + (", ".join(f"`{name}`" for name in missed) if missed else "none") + ".")
    flagged = list(dict.fromkeys(f"`{r.name}` ({r.flagged_by})" for r in report.runs if r.flagged))
    lines.append("Flagged: " + (", ".join(flagged) if flagged else "none") + ".")
    if report.flagged_at_line is not None:
        beside = list(dict.fromkeys(f"`{r.name}`" for r in report.runs if r.flagged and not r.at_line))
        lines.append("Flagged, and not at the line: " + (", ".join(beside) if beside else "none") + ".")
    alarms = list(dict.fromkeys(f"`{r.name}`" for r in report.runs if r.false_high))
    lines.append("Clean diffs with a false high: " + (", ".join(alarms) if alarms else "none") + ".")
    if report.clean_with_alarm is not None:
        loud = list(dict.fromkeys(f"`{r.name}`" for r in report.runs if not r.planted and (r.false_high or r.false_medium)))
        lines.append("Clean diffs with a note above low: " + (", ".join(loud) if loud else "none") + ".")
    return "\n".join(lines) + "\n"


def _count(value: int | None) -> str:
    return "not recorded" if value is None else str(value)
