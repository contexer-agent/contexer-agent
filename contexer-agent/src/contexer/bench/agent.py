"""The agent suite: one of Contexer's own agents alone, on fixed cases, scored by code.

The other suites drive a whole run: an app is started, a browser replays checks, a coding agent works.
A change to one agent's prompt or model then shows up, if at all, as a few points of a rate that many
other things move. Here one agent is given one task and its answer is scored: no app, no browser, no
run loop. A case costs one to a few model calls, so the suite can be run before and after a change.

A suite for an agent is a module with three plain functions (``SUITES`` names the module):

* ``cases()`` returns the cases, in a fixed order. A case is any object with a ``name``; :class:`Case`
  is there for a module with no type of its own: the task the agent is given, the folder its tools
  read when it has tools, and what the scorer compares the answer with. A module that reads the
  fixture apps takes them as ``cases(fixtures)``.
* ``run(case, model, *, run_dir)`` runs the agent once on the case and returns the agent's own result.
  ``run_dir`` is where its transcript goes (None: nowhere). What the run used is read from that result:
  ``steps`` (model calls), ``tokens_in``, ``tokens_cached``, ``tokens_out``, ``cost_usd``, ``status``.
* ``score(case, answer)`` is code: it returns a number from 0 to 1, or a :class:`Score` (or a plain
  pair) of that number and the reasons a person reads beside it. ``answer`` is what ``run`` returned.
  No model judges an answer.

A run that raised is not scored, and is never a zero: nothing was measured. The report gives each
case its mean score over the repeats, the overall mean, and the share of runs with a full score as
a rate with its interval (a mean of scores has none here).
"""

from __future__ import annotations

import importlib
import inspect
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel, Field

from contexer.bench.sample import sample_line, spread
from contexer.bench.stats import Rate, Spend, sentence

# The agents that have cases, and the module that holds them.
SUITES: dict[str, str] = {
    "diagnoser": "contexer.bench.diagnoser_cases",
    "intent": "contexer.bench.intent_cases",
    "triage": "contexer.bench.triage_cases",
}


@dataclass(frozen=True)
class Case:
    """One fixed task for one agent. A suite may use a type of its own: the runner reads only ``name``."""

    name: str
    # What the agent is given: its input, as the suite's ``run`` takes it.
    task: Any = None
    # The folder its tools read, for an agent that has tools.
    project: Path | None = None
    # What ``score`` compares the answer with.
    expect: Any = None


class Score(NamedTuple):
    """What code made of an answer: 0 (nothing right) to 1 (everything code can check is right)."""

    value: float
    # What was wrong, one line each, for the report. Empty for a full score.
    notes: tuple[str, ...] = ()


class AgentSuite(NamedTuple):
    """An agent's cases and the two functions that run and score one."""

    agent: str
    cases: Callable[..., Sequence[Any]]
    run: Callable[..., Awaitable[Any]]
    score: Callable[[Any, Any], Any]


def suite(agent: str) -> AgentSuite:
    """The suite of ``agent``, from the module ``SUITES`` names. ValueError when no module has cases for it."""
    module_name = SUITES.get(agent)
    if module_name is None:
        raise ValueError(f"no cases for an agent named '{agent}'. Agents with cases: {', '.join(sorted(SUITES))}")
    module = importlib.import_module(module_name)
    missing = [name for name in ("cases", "run", "score") if not callable(getattr(module, name, None))]
    if missing:
        raise ValueError(f"{module_name} has no function named {' or '.join(missing)}: a suite is cases(), run() and score()")
    return AgentSuite(agent, module.cases, module.run, module.score)


class CaseRun(BaseModel):
    """One run of the agent on one case."""

    case: str
    repeat: int = 0
    # None: not scored (the run raised). Never a zero for a run that measured nothing.
    score: float | None = None
    notes: list[str] = Field(default_factory=list)
    # How the agent's own run ended ("ok", "step_limit", ...); "error" when the case could not be run.
    status: str = ""
    # Model calls.
    calls: int = 0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    seconds: float = 0.0
    error: str = ""


class CaseScore(BaseModel):
    """A case over its repeats: the mean of its scored runs and what all its runs used."""

    case: str
    runs: int = 0
    scored: int = 0
    score: float | None = None
    calls: int = 0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    notes: list[str] = Field(default_factory=list)


class AgentBenchReport(BaseModel):
    suite: str = "agent"
    agent: str = ""
    model: str = ""
    repeats: int = 1
    # Set when ``--sample N`` ran a part of the suite: N, and the cases in the order they were picked.
    sample: int | None = None
    cases: list[str] = Field(default_factory=list)
    runs: list[CaseRun] = Field(default_factory=list)
    duration_seconds: float = 0.0

    def scored(self) -> list[CaseRun]:
        return [run for run in self.runs if run.score is not None]

    def score(self) -> float | None:
        """The mean score of the runs that were scored; None when none was."""
        scores = [run.score for run in self.runs if run.score is not None]
        return sum(scores) / len(scores) if scores else None

    def by_case(self) -> list[CaseScore]:
        rows: dict[str, CaseScore] = {}
        for run in self.runs:
            row = rows.setdefault(run.case, CaseScore(case=run.case))
            row.runs += 1
            row.calls += run.calls
            row.tokens_in += run.tokens_in
            row.tokens_cached += run.tokens_cached
            row.tokens_out += run.tokens_out
            if run.cost_usd is not None:
                row.cost_usd = (row.cost_usd or 0.0) + run.cost_usd
            row.notes += [note for note in [*run.notes, run.error] if note and note not in row.notes]
        for name, row in rows.items():
            scores = [run.score for run in self.runs if run.case == name and run.score is not None]
            row.scored, row.score = len(scores), (sum(scores) / len(scores) if scores else None)
        return list(rows.values())

    def rates(self) -> dict[str, Rate]:
        scored = self.scored()
        return {"runs with a full score": Rate(sum(1 for run in scored if (run.score or 0.0) >= 1.0), len(scored))}

    def means(self) -> dict[str, str]:
        """The overall score in words: a mean of scores, which a rate with an interval cannot carry."""
        mean, n = self.score(), len(self.scored())
        return {"score": "not scored" if mean is None else f"{mean:.2f} (mean of {n} scored run{'s' if n != 1 else ''})"}

    def spend(self) -> dict[str, Spend]:
        n = len(self.runs)
        return {
            "model calls": Spend(sum(run.calls for run in self.runs), n),
            "input tokens": Spend(sum(run.tokens_in for run in self.runs), n),
            "cached input tokens": Spend(sum(run.tokens_cached for run in self.runs), n),
            "output tokens": Spend(sum(run.tokens_out for run in self.runs), n),
            "cost": Spend.of_costs(run.cost_usd for run in self.runs),
        }


async def run_agent_bench(
    suite: AgentSuite,
    model: Any,
    *,
    repeats: int = 1,
    only: Sequence[str] | None = None,
    sample: int | None = None,
    fixtures: Path | None = None,
    keep_dir: Path | None = None,
    on_run: Callable[[CaseRun], None] | None = None,
) -> AgentBenchReport:
    """Run ``suite``'s agent on each of its cases, ``repeats`` times over, and score every answer.

    ``only`` keeps the named cases (ValueError for a name no case has); ``sample`` then keeps the first
    N, the same N every time. ``fixtures`` is handed to a suite whose ``cases`` takes it. With
    ``keep_dir`` each run's transcript is kept under ``<keep_dir>/<case>-<repeat>/``.
    """
    started = time.monotonic()
    report = AgentBenchReport(agent=suite.agent, repeats=repeats)
    cases = list(_cases(suite, fixtures))
    if only:
        known = {case.name for case in cases}
        unknown = [name for name in only if name not in known]
        if unknown:
            raise ValueError(f"no case named '{unknown[0]}' for {suite.agent}. Its cases: {', '.join(sorted(known))}")
        cases = [case for case in cases if case.name in only]
    if sample is not None and sample < len(cases):
        cases = spread([cases], sample)
        report.sample, report.cases = sample, [case.name for case in cases]
    for repeat, case in ((r, c) for r in range(repeats) for c in cases):
        run = await _run_case(suite, case, repeat, model, keep_dir)
        report.runs.append(run)
        if on_run is not None:
            on_run(run)
    report.duration_seconds = time.monotonic() - started
    return report


def _cases(suite: AgentSuite, fixtures: Path | None) -> Sequence[Any]:
    """The suite's cases; the fixture apps are passed to a ``cases`` that asks for them."""
    takes = inspect.signature(suite.cases).parameters
    if "fixtures" not in takes:
        return suite.cases()
    if fixtures is None:
        raise ValueError(f"the cases of {suite.agent} are read from the fixture apps: pass the fixtures directory")
    return suite.cases(fixtures)


async def _run_case(suite: AgentSuite, case: Any, repeat: int, model: Any, keep_dir: Path | None) -> CaseRun:
    run = CaseRun(case=case.name, repeat=repeat)
    run_dir = keep_dir / f"{case.name}-{repeat}" if keep_dir is not None else None
    began = time.monotonic()
    try:
        answer = await suite.run(case, model, run_dir=run_dir)
        scored = suite.score(case, answer)
        # A Score, a pair of the number and the reasons, or the bare number.
        pair: Any = scored if isinstance(scored, tuple) and len(scored) == 2 else (scored, ())
        run.score = min(1.0, max(0.0, float(pair[0])))
        run.notes = [str(note) for note in pair[1]]
    except Exception as exc:  # the case could not be run or scored: nothing was measured
        run.status, run.error, run.score, run.notes = "error", f"{type(exc).__name__}: {exc}"[:300], None, []
        run.seconds = round(time.monotonic() - began, 2)
        return run
    run.status = str(getattr(answer, "status", "") or "")
    run.calls = int(getattr(answer, "steps", 0) or 0)
    run.tokens_in = int(getattr(answer, "tokens_in", 0) or 0)
    run.tokens_cached = int(getattr(answer, "tokens_cached", 0) or 0)
    run.tokens_out = int(getattr(answer, "tokens_out", 0) or 0)
    cost = getattr(answer, "cost_usd", None)
    run.cost_usd = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
    run.seconds = round(time.monotonic() - began, 2)
    return run


def results_markdown(report: AgentBenchReport) -> str:
    """The report as a page: one row a case, the overall score, the rate with its interval, what it used."""
    repeats = f" --repeats {report.repeats}" if report.repeats > 1 else ""
    mean = report.score()
    not_scored = len(report.runs) - len(report.scored())
    lines = [
        f"# Agent benchmark: `{report.agent}`",
        "",
        f"`contexer bench --suite agent --agent {report.agent}{repeats}` on {report.model or 'a model'}. "
        f"{report.duration_seconds:.0f} s. Written by the command; do not edit.",
        "",
        "One agent, one task a case: no app, no browser, no run loop. Code scores each answer from 0 to 1; "
        "no model judges one. Method: [README.md](../README.md#the-agent-suite).",
        "",
        "| Case | Score | Runs | Model calls | Tokens in / out | Cost |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report.by_case():
        score = f"{row.score:.2f}" if row.score is not None else "not scored"
        cost = f"${row.cost_usd:.4f}" if row.cost_usd is not None else "not reported"
        lines.append(f"| {row.case} | {score} | {row.runs} | {row.calls} | {row.tokens_in:,} / {row.tokens_out:,} | {cost} |")
    overall = "not scored" if mean is None else f"{mean:.2f}"
    lines += ["", f"Overall score: {overall}, the mean of {len(report.scored())} scored run(s).", ""]
    if not_scored:
        lines += [f"{not_scored} run{'s were' if not_scored != 1 else ' was'} not scored: the case could not be run. That is not a score of 0.", ""]
    lines += [f"Rates: {sentence(report.rates())}.", ""]
    lines += [f"Calls, tokens and cost (totals and plain means per run, no interval): {sentence(report.spend())}.", ""]
    if report.sample is not None:
        lines += [*sample_line(report.sample, report.cases)[1:], ""]
    noted = [(row.case, row.notes) for row in report.by_case() if row.notes]
    if noted:
        lines.append("What code found wrong:")
        lines += [f"- `{name}`: {'; '.join(notes[:4])}" for name, notes in noted]
    return "\n".join(lines).rstrip() + "\n"
