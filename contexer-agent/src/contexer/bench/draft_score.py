"""What a drafted check did before the feature and on the correct app after it, and what the draft is worth.

The scoring half of the draft suite (``draft.py`` makes the drafts and replays them). It reads two replays of
the same unedited checks and starts nothing: every label is decided by code from what the browser recorded.

A check that passes on the correct app is ``passes only with the feature``, or ``already true before``: that one
proves nothing about the feature, and is not always a mistake ("the other tasks stay" guards it). A check that
fails there is put down to the first thing that failed:

* ``a new name this app does not have``: a test id, or a control (a button, a field, an option) with a name that is
  in no quoted name of the goal, on no element close to it, and not on the page the drafter was shown. The coding
  agent is told the names of the checks, so an app built to them could have it. Code reads names, not meaning: a
  field the goal calls "Monthly limit" and the check "Limit per month" counts as new too, and a check that fails
  on a new name was not tried any further. So "could pass on an app built to these checks" is the most it can be.
* ``no element``: any other thing that is not there: a row, a list or a heading, which the app has already or the
  goal describes, something the check gives no name, a CSS selector, a control under a name that exists.
* ``text not found``: an expected text is not there. Another wording and a wrong value look the same.
* ``several elements``, and ``expectation not met`` for everything else the check asks and does not get.

A replay that never got to the check (no browser, no page, a rate limit) is no label: ``could_not_run`` says so,
and the draft is not scored.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from contexer.bench.stats import Rate, Spend, sentence
from contexer.contract import Contract
from contexer.contract.models import slugify
from contexer.verification.checks import Check, CheckResult, Locator
from contexer.workflow.criteria import RUNTIME_CRITERION_ID

Label = Literal[
    "passes only with the feature",
    "already true before",
    "a new name this app does not have",
    "no element",
    "text not found",
    "several elements",
    "expectation not met",
    "no check",
]
ONLY_WITH_THE_FEATURE: Label = "passes only with the feature"
ALREADY_TRUE: Label = "already true before"
NEW_NAME: Label = "a new name this app does not have"
NO_ELEMENT: Label = "no element"
NO_TEXT: Label = "text not found"
SEVERAL: Label = "several elements"
NOT_MET: Label = "expectation not met"
NO_CHECK: Label = "no check"  # a criterion for a person to judge, or one whose check was refused

# What a model wrote that is no check of its own.
REFUSED = "refused: not in the check language"
SET_ASIDE = "set aside: it observes nothing of what it describes"
NOT_WRITTEN = "no check was written for it"
DOUBLE_ID = "its id is used twice"
DROPPED = "not on the contract: it repeats another check or was left out"

# The rates of drafts, as the command prints them and `--compare` matches them.
CATCHES_ALL = "drafts that pass on the suite's own app and catch every seeded bug (lower limit)"
USABLE = "drafts usable on the suite's own app (lower limit)"
COULD_BE_USED = "at most: drafts that could be used on an app built to them"
AS_RECORDED = "recorded drafts scored as their file says"

LIMIT = (
    "The checks of one draft depend on each other, so they are counted and get no interval, and only drafts are "
    "compared. Repeats of one case depend on each other too: with --repeats the intervals are too narrow."
)

# How `verification/runner.py` words what it saw.
_NOTHING_THERE = "<no matching element>"
_MATCHED_SEVERAL = re.compile(r" matched \d+ elements\b")
# What a count came to. The runner says after it which elements it counted: ``2 matching: li "Buy milk", span "Buy milk"``.
_COUNT = re.compile(r"(\d+) matching(?=:|$)")
_STEP = re.compile(r"step (\d+) ")
# The roles a person acts on. A name for one of these can be new; a row or a section is the app's own.
_CONTROLS = frozenset(
    "button checkbox combobox link listbox menuitem menuitemcheckbox menuitemradio option radio searchbox slider spinbutton switch tab textbox".split()
)
_NEVER_RAN = ("browser launch", "navigation to", "check execution", "the [app")
_WHY_CHARS = 300


def _line(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= _WHY_CHARS else said[: _WHY_CHARS - 1] + "…"


def could_not_run(result: CheckResult) -> str:
    """Why this replay says nothing about the check, or ''. Then it is not counted, for the check or against it."""
    if result.limited:
        return _line(result.limit_reason())
    step = result.failed_step or ""
    return _line(step) if step.startswith(_NEVER_RAN) else ""


def why_not(check: Check, after: CheckResult, before: CheckResult, goal: str, shown: str = "") -> tuple[Label, str]:
    """What a check that failed on the correct app is put down to, and the replay's own words for it.

    The first thing that failed is the reason: what comes after was judged on a page the check had already lost.
    ``shown`` is the outline of the page the drafter was given.
    """
    step = after.failed_step or ""
    if step:
        if _MATCHED_SEVERAL.search(step):
            return SEVERAL, _line(step)
        numbered = _STEP.match(step)
        target = check.steps[int(numbered.group(1)) - 1].target if numbered else None
        if after.missing_target and target is not None:
            return _missing(target, after, before, goal, shown), _line(after.near or f"{after.missing_target} is not on the page: {step}")
        return NOT_MET, _line(step)
    for outcome in after.outcomes:
        if outcome.passed:
            continue
        said = f"{outcome.description}: {outcome.actual}"
        # The expectation this is the outcome of; none for a step that had no effect or a dialog that never opened.
        expected = next((e for e in check.expect if e.describe() == outcome.description), None)
        count = _COUNT.match(outcome.actual)
        found = int(count.group(1)) if count is not None and expected is not None and expected.kind == "count" else None
        if expected is not None and (outcome.actual.startswith(_NOTHING_THERE) or (found == 0 and (expected.min or 0) > 0)):
            target = expected.within if outcome.actual.endswith("to count in") else expected.target
            if expected.before is not None and after.missing_target in (expected.before.describe(), expected.before.within and expected.before.within.describe()):
                target = expected.before  # of the two of an order, the one that was not found
            if target is not None:
                return _missing(target, after, before, goal, shown, expected=True), _line(f"{said} {after.near}")
        if _MATCHED_SEVERAL.search(outcome.actual) or (found is not None and found > 1 and expected is not None and expected.max == 1):
            return SEVERAL, _line(said)
        if after.ambiguous:  # a step took the first of several, so what was looked at after it was a guess
            return SEVERAL, _line(f"{after.ambiguous[0]}; then {said}")
        return NOT_MET, _line(said)
    return NOT_MET, "the replay recorded no reason"


def _missing(target: Locator, after: CheckResult, before: CheckResult, goal: str, shown: str, *, expected: bool = False) -> Label:
    if target.within is not None and after.missing_target == target.within.describe():
        target = target.within  # what it is in was not found, so the target itself was never looked for
    elif expected and target.text is not None:
        return NO_TEXT
    if target.test_id:
        return NO_ELEMENT if before.passed else NEW_NAME  # nobody reads a test id off a page, so nothing else can be it
    name = _folded(target.name or target.text or target.label or target.placeholder or "")
    if not name or target.role not in (None, *_CONTROLS):
        return NO_ELEMENT
    quoted = any(name in _folded(said) for said in re.findall(r'"([^"]+)"', goal))
    there = f'"{name}"' in _folded(f'{after.near.partition("; closest")[2]} {shown}')  # the whole name: "Add" is not "Add expense"
    return NO_ELEMENT if before.passed or quoted or there else NEW_NAME


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


class CheckScore(BaseModel):
    """One criterion of a draft: whether its check passed on each app, and the one label that follows."""

    id: str
    description: str
    label: Label
    before: bool = False
    after: bool = False
    # For a check that fails on the correct app: the browser's evidence, one line.
    why: str = ""
    # What the replays on the correct app said that a pass or a fail does not: it held only the second time, a
    # step matched several elements and took the first.
    flaky: bool = False
    ambiguous: list[str] = Field(default_factory=list)
    # Added by code, not drafted by the model (``crit-runtime``): in no count of checks. It must still pass.
    added: bool = False

    @property
    def runs(self) -> bool:
        return self.label != NO_CHECK

    @property
    def could(self) -> bool:
        """It passes, or fails only for a name an app built to it could have."""
        return self.after or self.label == NEW_NAME

    def said(self) -> str:
        """The evidence to show beside the label."""
        return self.why or "; ".join([*(["passed only when it was replayed"] if self.flaky else []), *self.ambiguous])


def own_ids(contract: Contract) -> Contract:
    """``contract`` with an id of its own for every check (``same``, ``same-2``): results are kept by id, and of two
    checks with one id the second would answer for both."""
    seen: Counter[str] = Counter()
    criteria = []
    for criterion in contract.criteria:
        seen[criterion.id] += 1
        n = seen[criterion.id]
        criteria.append(criterion.model_copy(update={"id": f"{criterion.id}-{n}"}) if n > 1 else criterion)
    return contract.model_copy(update={"criteria": criteria})


class LeftOut(BaseModel):
    """Something a model wrote as a check that is no check of its own on the contract."""

    id: str
    description: str
    why: str


def left_out(written: Sequence[Any], contract: Contract) -> list[LeftOut]:
    """What of ``written``, the items of the model's reply, is no check of its own on ``contract``, and why."""
    rest = [(slugify(c.id), _folded(c.description), c) for c in contract.criteria]
    aside = {_folded(part.description) for part in contract.unobservable}
    seen: Counter[str] = Counter()
    out: list[LeftOut] = []
    for position, item in enumerate(written, 1):
        if not isinstance(item, dict):
            continue
        cid, description = str(item.get("id") or f"crit-{position}"), str(item.get("description") or "")
        kept = next((row for row in rest if row[:2] == (slugify(cid), _folded(description))), None)
        if kept is not None:
            rest.remove(kept)
            seen[cid] += 1
            if kept[2].check is None:
                why = REFUSED if item.get("check") else NOT_WRITTEN
            elif seen[cid] > 1:
                cid, why = f"{cid}-{seen[cid]}", DOUBLE_ID
            else:
                continue
        else:
            why = SET_ASIDE if _folded(description) in aside else DROPPED
        out.append(LeftOut(id=cid, description=description, why=why))
    return out


def score_checks(contract: Contract, before: dict[str, CheckResult], after: dict[str, CheckResult], shown: str = "") -> list[CheckScore]:
    """A label for every criterion of ``contract`` from its two replays, each by criterion id."""
    scored: list[CheckScore] = []
    for criterion in contract.criteria:
        row = CheckScore(id=criterion.id, description=criterion.description, label=NO_CHECK, added=criterion.id == RUNTIME_CRITERION_ID)
        scored.append(row)
        if criterion.check is None:
            continue
        was, now = before[criterion.id], after[criterion.id]
        row.before, row.after, row.flaky, row.ambiguous = was.passed, now.passed, now.flaky, now.ambiguous
        if row.after:
            row.label = ALREADY_TRUE if row.before else ONLY_WITH_THE_FEATURE
        else:
            row.label, row.why = why_not(criterion.check, now, was, contract.goal, shown)
    return scored


def not_usable(contract: Contract, checks: list[CheckScore]) -> str:
    """Why a person could not approve this draft as it is and build this app against it; '' when they could."""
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
    verdict: Literal["caught", "flagged", "missed", "not measured"]
    by: list[str] = Field(default_factory=list)
    why: str = ""  # for "not measured"


class DraftRun(BaseModel):
    """One draft of one case."""

    case: str
    draft: str = ""  # the recorded draft's name; '' for a draft a model wrote now
    repeat: int = 0
    # Why there is nothing to score (the app did not start, the model never answered). Never a score of 0.
    error: str = ""
    # "rules" when the model answered with nothing usable: such checks are shown, and are in no count of checks.
    source: str = ""
    model: str = ""
    # The pages the drafter was shown, as the command says them ("/login.html", "/ (after sign-in)").
    pages: list[str] = Field(default_factory=list)
    # What project the scores are of, when it is not the case's own: see `draft.py: _score`.
    scored_on: str = ""
    usable: bool = False
    why_not: str = ""
    checks: list[CheckScore] = Field(default_factory=list)
    left_out: list[LeftOut] = Field(default_factory=list)
    seeded: int = 0  # the bugs of the case; `bugs` is what a usable draft made of them
    bugs: list[BugRun] = Field(default_factory=list)
    redraft: str = ""  # what the command says when it asked the model once more after trying the draft
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    seconds: float = 0.0
    contract: dict[str, Any] | None = None  # the draft itself, as the command would save it
    mismatches: list[str] = Field(default_factory=list)  # a recorded draft only: where the scoring differs from its file

    def drafted(self) -> list[CheckScore]:
        """The checks a model wrote that a browser can run: what the counts of checks are of."""
        return [c for c in self.checks if c.runs and not c.added] if not self.error and self.source != "rules" else []

    def shown(self) -> list[CheckScore]:
        """The checks to list: not the page-load check code adds, unless it fails, nor what ``left_out`` lists."""
        return [c for c in self.checks if c.runs and not (c.added and c.after)]

    @property
    def could_be_used(self) -> bool:
        """Usable, or it would be on an app that has the new names its checks give."""
        return self.usable or (any(c.label == NEW_NAME for c in self.drafted()) and all(c.could for c in self.checks if c.runs))

    @property
    def unmeasured(self) -> list[BugRun]:
        return [bug for bug in self.bugs if bug.verdict == "not measured"]


class DraftBenchReport(BaseModel):
    suite: str = "draft"
    started_at: str
    drafter: str  # "contract-draft" or "run": whose drafts these are
    recorded: bool = False  # recorded drafts test the scoring and say nothing about how well a model drafts
    model: str = ""
    repeats: int = 1
    cases: list[str] = Field(default_factory=list)
    digests: dict[str, str] = Field(default_factory=dict)  # case -> a hash of its file: a changed case is another case
    runs: list[DraftRun] = Field(default_factory=list)
    duration_seconds: float = 0.0

    def scored(self) -> list[DraftRun]:
        return [run for run in self.runs if not run.error]

    def beside(self) -> dict[str, str]:
        """What is read before the rates: how many drafts they leave out, and how much a draft had to get right."""
        runs = self.scored()
        sizes = [len(run.drafted()) for run in runs]
        said = {"drafts not scored": f"{len(self.runs) - len(runs)} of {len(self.runs)}"}
        if sizes and not self.recorded:
            said["checks per draft"] = f"{sum(sizes) / len(sizes):.1f} on average ({', '.join(map(str, sizes))})"
        return said

    @property
    def about(self) -> str:
        """What the rates are of, said above them."""
        return "" if self.recorded else f"{len(self.cases)} made-up case{'s' if len(self.cases) != 1 else ''} by one author: no sample of real apps or goals."

    @property
    def note(self) -> str:
        return "" if self.recorded else LIMIT

    def whole(self) -> bool:
        """Whether everything that was started was measured. Anything less is no baseline."""
        return bool(self.runs) and not any(run.error or run.unmeasured for run in self.runs)

    def rates(self) -> dict[str, Rate]:
        """The rates of drafts: all that has an interval, and all that is compared."""
        if self.recorded:
            return {AS_RECORDED: Rate(sum(1 for run in self.runs if not run.error and not run.mismatches), len(self.runs))}
        runs = self.scored()
        whole = [run for run in runs if not run.unmeasured]
        return {
            CATCHES_ALL: Rate(sum(1 for run in whole if run.usable and all(bug.verdict == "caught" for bug in run.bugs)), len(whole)),
            USABLE: Rate(sum(1 for run in runs if run.usable), len(runs)),
            COULD_BE_USED: Rate(sum(1 for run in runs if run.could_be_used), len(runs)),
        }

    def counts(self) -> dict[str, str]:
        """What the drafts are made of, as plain counts: see ``LIMIT``."""
        runs = self.scored()
        checks = [check for run in runs for check in run.drafted()]
        bugs = [bug for run in runs for bug in run.bugs]
        n, out = len(checks), Counter(item.why.partition(":")[0] for run in runs for item in run.left_out)
        measured = [bug for bug in bugs if bug.verdict != "not measured"]
        return {
            "pass on this app": f"{sum(1 for c in checks if c.after)} of {n}",
            "could pass on an app built to these checks": f"at most {sum(1 for c in checks if c.could)} of {n}",
            "fail before the feature and pass with it": f"{sum(1 for c in checks if c.label == ONLY_WITH_THE_FEATURE)} of {n}",
            "already true before": f"{sum(1 for c in checks if c.label == ALREADY_TRUE)} of {n}",
            "written, and no check of its own": f"{sum(out.values())}" + (f" ({', '.join(f'{why} {k}' for why, k in out.items())})" if out else ""),
            "seeded bugs caught by the usable drafts": f"{sum(1 for bug in measured if bug.verdict == 'caught')} of {len(measured)}"
            + (f", {len(bugs) - len(measured)} not measured" if len(bugs) > len(measured) else ""),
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

    def reasons(self) -> str:
        """How many drafted checks fail on the correct app, by what they failed on: ``several elements 5, ...``."""
        counted = Counter(c.label for run in self.scored() for c in run.drafted() if not c.after)
        return ", ".join(f"{label} {n}" for label, n in counted.most_common())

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
        changed = [case for case in self.cases if self.digests.get(case) != other.digests.get(case)]
        return f"these cases were changed between the two: {', '.join(changed)}" if changed else ""


def results_markdown(report: DraftBenchReport) -> str:
    """A live run as a page: the rates of drafts, the counts of checks, and every draft with what failed in it."""
    repeats = f" --repeats {report.repeats}" if report.repeats > 1 else ""
    lines = [
        f"# Draft benchmark: `{report.drafter}` on {report.model or 'a model'}, {report.started_at[:10]}",
        "",
        f"`contexer bench --suite draft --live --drafter {report.drafter}{repeats}`, {report.duration_seconds:.0f} s. Written by the "
        "command; do not edit. What the numbers mean and how they mislead: [README.md](../README.md#the-draft-suite).",
        "",
        report.about,
        "",
        "| Drafts | Count, with its 95% interval |",
        "| --- | --- |",
        *(f"| {name} | {said} |" for name, said in report.beside().items()),
        *(f"| {name} | {rate.text()} |" for name, rate in report.rates().items()),
        "",
        "| Checks | Count |",
        "| --- | --- |",
        *(f"| {name} | {count} |" for name, count in report.counts().items()),
        "",
        LIMIT,
        "",
        f"Why checks fail on the correct app: {report.reasons() or 'none does'}.",
    ]
    for run in report.runs:
        worth = "not scored" if run.error else "usable" if run.usable else "not usable"
        lines += ["", f"## {run.case}{f' #{run.repeat + 1}' if report.repeats > 1 else ''}: {worth}", ""]
        lines.append(" ".join(filter(None, [f"Drafted from {_cell(', '.join(run.pages)) or 'no page'}.", run.scored_on, _cell(run.error or run.why_not)])))
        lines += ["", *(f"- `{c.id}`, {c.label}{': ' if c.said() else ''}{_cell(c.said())}" for c in run.shown())]
        lines += [f"- {_cell(item.id)}, {item.why}: {_cell(item.description)}" for item in run.left_out]
        lines += [f"- seeded bug `{bug.bug}`: {bug.verdict}{f', by {_cell(chr(32).join(bug.by))}' if bug.by else ''}" for bug in run.bugs]
    lines += ["", f"Calls, tokens and cost (totals and plain means per draft, no interval): {sentence(report.spend())}."]
    return "\n".join(lines) + "\n"


def _cell(text: str) -> str:
    """A line of evidence for a page: it may quote the app's own text, so nothing in it is markup."""
    return "`" + _line(text).replace("`", "'").replace("|", "/") + "`" if text else ""
