"""What a drafted check did before the feature and on the correct app after it, and what the draft is worth.

The scoring half of the draft suite (``draft.py`` makes the drafts and replays them). It reads two replays of
the same unedited checks and starts nothing: every label is decided by code from what the browser recorded.

A check has one label:

* ``passes only with the feature``: it failed on the app before and passes on the correct app after.
* ``already true before``: it passes on both. It would pass whatever is built, so it proves nothing about the
  feature. It is not always a mistake: "the other tasks stay" is true before too, and guards it.
* and for a check that fails on the correct app, the first thing that failed: ``no element`` (nothing on the
  page is what the check names), ``several elements`` (more than one is), ``expectation not met`` (it was
  there, and was not as the check says), ``could not run`` (the page or the check never got that far).
* ``no check``: a criterion for a person or a model to judge. It is counted and in no rate.

A draft is **usable as it is** when every check that runs passes on the correct app and at least one of them
failed before the feature. The second half is there because a draft of checks that hold for any app passes too.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, Field

from contexer.bench.stats import Rate, Spend, sentence
from contexer.contract import Contract
from contexer.verification.checks import Check, CheckResult
from contexer.workflow.criteria import RUNTIME_CRITERION_ID

Label = Literal[
    "passes only with the feature",
    "already true before",
    "no element",
    "several elements",
    "expectation not met",
    "could not run",
    "no check",
]
ONLY_WITH_THE_FEATURE: Label = "passes only with the feature"
ALREADY_TRUE: Label = "already true before"
NO_ELEMENT: Label = "no element"
SEVERAL: Label = "several elements"
NOT_MET: Label = "expectation not met"
COULD_NOT_RUN: Label = "could not run"
NO_CHECK: Label = "no check"
# The reasons a check fails on the correct app, in the order a page lists them.
FAILURES: tuple[Label, ...] = (NO_ELEMENT, SEVERAL, NOT_MET, COULD_NOT_RUN)

# The names of the rates, as the command prints them and `--compare` matches them.
PASS = "checks that pass on the correct app"
NEEDS_FEATURE = "checks that fail before the feature and pass with it"
ALREADY = "checks that already pass before the feature"
USABLE = "drafts usable as they are"
CAUGHT = "seeded bugs caught by the usable drafts"
CAUGHT_OF_ALL = "seeded bugs caught, an unusable draft catching none"
AS_RECORDED = "recorded drafts scored as their file says"

IN_OUTLINE, NOT_IN_OUTLINE = "in the outline", "not in the outline"

# How `verification/runner.py` words what it saw.
_NOTHING_THERE = "<no matching element>"
_MATCHED_SEVERAL = re.compile(r" matched \d+ elements\b")
_COUNT = re.compile(r"(\d+) matching")
_WHY_CHARS = 300


def _line(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= _WHY_CHARS else said[: _WHY_CHARS - 1] + "…"


def why_not(check: Check, result: CheckResult) -> tuple[Label, str]:
    """What a check that failed is put down to, and the replay's own words for it.

    The first thing that failed is the reason; what comes after it was judged on a page the check had already
    lost. A step whose target matched several elements took the first of them. When an expectation fails after
    that, both are said and the label is ``several elements``: what the check looked at was a guess.
    """
    if result.limited:
        return COULD_NOT_RUN, _line(result.limit_reason())
    step = result.failed_step or ""
    if step:
        if _MATCHED_SEVERAL.search(step):
            return SEVERAL, _line(step)
        if result.missing_target:
            return NO_ELEMENT, _line(f"{result.missing_target} is not on the page: {step}")
        return COULD_NOT_RUN, _line(step)
    for outcome in result.outcomes:
        if outcome.passed:
            continue
        said = f"{outcome.description}: {outcome.actual}"
        # The expectation this is the outcome of; none for a step that had no effect or a dialog that never opened.
        expected = next((e for e in check.expect if e.describe() == outcome.description), None)
        count = _COUNT.fullmatch(outcome.actual)
        if count is not None and expected is not None and expected.kind == "count":
            found = int(count.group(1))
            if found == 0 and (expected.min or 0) > 0:
                return NO_ELEMENT, _line(said)
            if found > 1 and expected.max == 1:
                return SEVERAL, _line(said)
        if outcome.actual.startswith(_NOTHING_THERE):
            return NO_ELEMENT, _line(said)
        if _MATCHED_SEVERAL.search(outcome.actual):
            return SEVERAL, _line(said)
        if result.ambiguous:
            return SEVERAL, _line(f"{result.ambiguous[0]}; then {said}")
        return NOT_MET, _line(said)
    return COULD_NOT_RUN, "the replay recorded no reason"


class CheckScore(BaseModel):
    """One criterion of a draft: whether its check passed on each app, and the one label that follows."""

    id: str
    description: str
    label: Label
    # Whether it passed on the app before the feature, and on the correct app after it.
    before: bool = False
    after: bool = False
    # For a check that fails on the correct app: the browser's evidence, one line.
    why: str = ""
    # Added by code, not drafted by the model (``crit-runtime``): in no rate of checks. It must still pass.
    added: bool = False

    @property
    def runs(self) -> bool:
        return self.label != NO_CHECK


def score_checks(contract: Contract, before: dict[str, CheckResult], after: dict[str, CheckResult]) -> list[CheckScore]:
    """A label for every criterion of ``contract`` from its two replays, each by criterion id."""
    scored: list[CheckScore] = []
    for criterion in contract.criteria:
        row = CheckScore(id=criterion.id, description=criterion.description, label=NO_CHECK, added=criterion.id == RUNTIME_CRITERION_ID)
        scored.append(row)
        if criterion.check is None:
            continue
        row.before, row.after = before[criterion.id].passed, after[criterion.id].passed
        if row.after:
            row.label = ALREADY_TRUE if row.before else ONLY_WITH_THE_FEATURE
        else:
            row.label, row.why = why_not(criterion.check, after[criterion.id])
    return scored


def not_usable(contract: Contract, checks: list[CheckScore]) -> str:
    """Why a person could not approve this draft as it is and build against it; '' when they could."""
    if contract.source == "rules":
        return "the model gave nothing usable, so these checks came from fixed rules"
    if contract.nothing_tests_the_goal():
        return "no check tests the goal, so the command saves no such draft"
    running = [c for c in checks if c.runs]
    failing = [c.id for c in running if not c.after]
    if failing:
        return f"{len(failing)} of {len(running)} checks fail{'s' if len(failing) == 1 else ''} on the correct app: {', '.join(failing)}"
    if not any(c.label == ONLY_WITH_THE_FEATURE for c in running if not c.added):
        return "every check already passes before the feature, so the draft proves nothing"
    return ""


class BugRun(BaseModel):
    """A usable draft replayed on the correct app with one seeded bug, scored as the gate suite scores one."""

    bug: str
    verdict: Literal["caught", "flagged", "missed"]
    by: list[str] = Field(default_factory=list)


class DraftRun(BaseModel):
    """One draft of one case."""

    case: str
    # The recorded draft's name; '' for a draft a model wrote now.
    draft: str = ""
    repeat: int = 0
    # Why there is nothing to score (the app did not start, the model never answered). Never a score of 0.
    error: str = ""
    # "rules" when the model answered with nothing usable: such checks are shown, and are in no rate of checks.
    source: str = ""
    model: str = ""
    usable: bool = False
    why_not: str = ""
    checks: list[CheckScore] = Field(default_factory=list)
    # The bugs seeded in the case, and what a usable draft made of them.
    seeded: int = 0
    bugs: list[BugRun] = Field(default_factory=list)
    # Whether the outline the drafter was given had the text the goal is about; '' when that is not known.
    section: str = ""
    # What the command says when it asked the model once more after trying the draft.
    redraft: str = ""
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    seconds: float = 0.0
    # The draft itself, as the command would save it.
    contract: dict[str, Any] | None = None
    # A recorded draft only: where the scoring differs from what its file says.
    mismatches: list[str] = Field(default_factory=list)

    @property
    def scored(self) -> bool:
        return not self.error

    def drafted(self) -> list[CheckScore]:
        """The checks a model wrote that a browser can run: what the rates of checks are of."""
        return [c for c in self.checks if c.runs and not c.added] if self.scored and self.source != "rules" else []


class DraftBenchReport(BaseModel):
    suite: str = "draft"
    started_at: str
    # "contract-draft" or "run": whose drafts these are.
    drafter: str
    # Recorded drafts test the scoring. They say nothing about how well a model drafts.
    recorded: bool = False
    model: str = ""
    repeats: int = 1
    cases: list[str] = Field(default_factory=list)
    runs: list[DraftRun] = Field(default_factory=list)
    duration_seconds: float = 0.0

    def scored(self) -> list[DraftRun]:
        return [run for run in self.runs if run.scored]

    def rates(self) -> dict[str, Rate]:
        if self.recorded:
            return {AS_RECORDED: Rate(sum(1 for run in self.runs if run.scored and not run.mismatches), len(self.runs))}
        runs = self.scored()
        checks = [check for run in runs for check in run.drafted()]
        bugs = [bug for run in runs for bug in run.bugs]
        caught = sum(1 for bug in bugs if bug.verdict == "caught")
        return {
            PASS: Rate(sum(1 for c in checks if c.after), len(checks)),
            NEEDS_FEATURE: Rate(sum(1 for c in checks if c.label == ONLY_WITH_THE_FEATURE), len(checks)),
            ALREADY: Rate(sum(1 for c in checks if c.before), len(checks)),
            USABLE: Rate(sum(1 for run in runs if run.usable), len(runs)),
            CAUGHT: Rate(caught, len(bugs)),
            CAUGHT_OF_ALL: Rate(caught, sum(run.seeded for run in runs)),
        }

    def spend(self) -> dict[str, Spend]:
        if self.recorded:
            return {}
        n = len(self.runs)
        return {
            "model calls": Spend(sum(run.calls for run in self.runs), n),
            "input tokens": Spend(sum(run.tokens_in for run in self.runs), n),
            "output tokens": Spend(sum(run.tokens_out for run in self.runs), n),
            "cost": Spend.of_costs(run.cost_usd for run in self.runs),
        }

    def reasons(self) -> dict[Label, int]:
        """How many drafted checks fail on the correct app, by what they failed on."""
        counted = Counter(c.label for run in self.scored() for c in run.drafted() if not c.after)
        return {label: counted[label] for label in FAILURES if counted[label]}

    def label(self) -> str:
        """What a comparison names each report by."""
        return f"{self.drafter}, recorded drafts" if self.recorded else f"{self.drafter} on {self.model or 'a model'}"

    def unlike(self, other: DraftBenchReport) -> str:
        """Why the two are not like for like. Empty when they are."""
        if self.recorded != other.recorded:
            return "one of the two scored recorded drafts, which measure no drafter"
        if self.drafter != other.drafter:
            return f"this report is of {self.drafter} and that one of {other.drafter}: they draft by different ways"
        if set(self.cases) != set(other.cases):
            return "the two are of different cases"
        return ""


# What a person runs to get such a draft, for the pages and the command's own output.
PATHS = {
    "contract-draft": "`contexer contract draft`: one drafting call, the draft tried on the app, at most one redraft",
    "run": "`contexer run` with a model for its own agents: the Intent agent, up to the question whether to approve the checks",
}


def results_markdown(report: DraftBenchReport) -> str:
    """A live run as a page: the rates, a row a case, and why each check failed on the correct app."""
    repeats = f" --repeats {report.repeats}" if report.repeats > 1 else ""
    lines = [
        f"# Draft benchmark: `{report.drafter}`",
        "",
        f"`contexer bench --suite draft --live --drafter {report.drafter}{repeats}`, {report.started_at[:10]}, on "
        f"{report.model or 'a model'}. {report.duration_seconds:.0f} s. Written by the command; do not edit.",
        "",
        f"Drafts of {PATHS.get(report.drafter, report.drafter)}. Each was made on the app before the feature and replayed, "
        "unedited, on the correct app after it. What the numbers mean and how they can mislead: "
        "[README.md](../README.md#the-draft-suite).",
        "",
        "| Rate | Count, with its 95% interval |",
        "| --- | --- |",
    ]
    lines += [f"| {name} | {rate.text()} |" for name, rate in report.rates().items()]
    lines += [
        "",
        "| Case | Usable drafts | Checks that pass on the correct app | Of those, already true before | Seeded bugs caught | Model calls |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in report.cases:
        runs = [run for run in report.runs if run.case == case]
        scored = [run for run in runs if run.scored]
        if not scored:
            lines.append(f"| {case} | not scored | | | | {sum(run.calls for run in runs)} |")
            continue
        checks = [check for run in scored for check in run.drafted()]
        caught = sum(1 for run in scored for bug in run.bugs if bug.verdict == "caught")
        lines.append(
            f"| {case} | {sum(1 for run in scored if run.usable)} of {len(scored)} | {sum(1 for c in checks if c.after)} of {len(checks)} "
            f"| {sum(1 for c in checks if c.label == ALREADY_TRUE)} | {caught} of {sum(run.seeded for run in scored)} | {sum(run.calls for run in runs)} |"
        )
    failed = [(run, check) for run in report.scored() for check in run.drafted() if not check.after]
    if failed:
        lines += ["", f"Why {len(failed)} check{'s' if len(failed) != 1 else ''} failed on the correct app: " + ", ".join(f"{label} {n}" for label, n in report.reasons().items()) + ".", ""]
        lines += [f"- {_named(run, report)} `{check.id}`, {check.label}: {_cell(check.why)}" for run, check in failed]
    others = [(run, run.error or run.why_not) for run in report.runs if run.error or (run.why_not and not any(not c.after for c in run.drafted()))]
    if others:
        lines += ["", "Other drafts that were not usable or not scored:", ""]
        lines += [f"- {_named(run, report)}: {'not scored, ' if run.error else ''}{_cell(run.error or why)}" for run, why in others]
    lines += ["", f"Calls, tokens and cost (totals and plain means per draft, no interval): {sentence(report.spend())}."]
    return "\n".join(lines) + "\n"


def _named(run: DraftRun, report: DraftBenchReport) -> str:
    return f"{run.case}{f' #{run.repeat + 1}' if report.repeats > 1 else ''}"


def _cell(text: str) -> str:
    """A line of evidence for a page: it may quote the app's own text, so nothing in it is markup."""
    return "`" + _line(text).replace("`", "'") + "`" if text else ""
