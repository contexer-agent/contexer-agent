"""The Diagnoser's cases and their scorer: does a lead point at where the bug is (issue 250).

Nothing scored a lead. The repair suite counts fixes, and with and without the Diagnoser it fixed 16 of 16,
so it cannot say what a lead is worth. Here the Diagnoser runs alone, with no run loop and no coding agent,
on two kinds of case:

* a seeded bug: the app with one bug laid over it. Where the bug is, is known: the seeded lines are the
  difference between the app's ``app/`` and ``bugs/<bug>/``. A lead is right when it names the seeded file
  in ``files``, and better when a quote it rests on stands within ``NEAR_LINES`` lines of a seeded line;
* a stopped server: the correct app, replayed after its server was stopped. Every check fails and nothing
  is wrong in the code, so the miss is a cause named in the code.

Code scores every case. A quote is looked up in the seeded file by the scorer itself
(``crew/diagnoser.py: quote_line``), so the line a model names is not what is measured.

This module is a suite for the agent runner, as plain functions: ``cases(fixtures)``, ``run(case, model, *,
run_dir)``, which returns the Diagnoser's own ``DiagnosisResult``, and ``score(case, answer)``, a number from 0
to 1 with what code found wrong. ``lead_score`` and ``tally`` give the issue's three rates apart. It prints
nothing and loops over no case.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel

from contexer.appserver import open_app
from contexer.bench.runner import FixtureApp, Workspace, discover
from contexer.bench.stats import Rate
from contexer.crew.budget import Budget
from contexer.crew.diagnoser import (
    DEFAULT_MAX_STEPS,
    DiagnosisResult,
    Failure,
    Found,
    RepairBrief,
    diagnose,
    quote_line,
)
from contexer.evidence.rundir import RunDir
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.graph.facts import _failures, _passing
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier

CaseKind = Literal["bug", "server_stopped"]

# How far from a seeded line a quote may begin and still count as pointing at it.
NEAR_LINES = 10
# What issue 250 asks of the default model: the seeded file named for 9 bugs in 10, a quote near the seeded
# line for 7 in 10, and no cause in the code on a stopped server.
FILE_NAMED_AT_LEAST = 0.9
QUOTE_NEAR_AT_LEAST = 0.7
STOPPED = "server-stopped"
_NOT_CODE = ("BUG.md", "CHANGE.md")


@dataclass(frozen=True)
class Seeded:
    """One file a bug changed, and the lines of the seeded file that differ from the good one (1 is the top)."""

    file: str
    lines: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class DiagnoserCase:
    name: str  # "todo/count-ignores-done", "todo/server-stopped"
    app: str
    kind: CaseKind
    # Where the cause is: what a right brief says in ``found``.
    expected: Found
    # The app the case is laid out from (``Workspace(case.fixture)``), with its approved contracts.
    fixture: FixtureApp = field(compare=False, repr=False)
    overlay: Path | None = None
    seeded: tuple[Seeded, ...] = ()


class CaseScore(BaseModel):
    """One lead against one case. ``file_named`` and ``quote_near`` are None on a stopped server: there is no seeded line."""

    case: str
    kind: CaseKind
    # False when the Diagnoser handed in no brief (a model error, its step limit).
    answered: bool = False
    # What the brief said of where the cause is; '' with no brief.
    found: str = ""
    file_named: bool | None = None
    quote_near: bool | None = None
    # The brief names a cause in the code. On a stopped server that is the miss.
    code_cause: bool = False


class Tally(BaseModel):
    """The counts of a set of scores. A rate is read with its interval (``lines``), never alone."""

    bugs: int = 0
    file_named: int = 0
    quote_near: int = 0
    # Seeded bugs the brief put outside the code: a run would replay the checks and then ask for a repair with no lead.
    said_not_in_code: int = 0
    stopped: int = 0
    code_cause: int = 0
    unanswered: int = 0

    def lines(self) -> list[str]:
        return [
            f"The seeded file is in `files`: {Rate(self.file_named, self.bugs).text()}",
            f"A kept quote within {NEAR_LINES} lines of the seeded change: {Rate(self.quote_near, self.bugs).text()}",
            f"A cause in the code on a stopped server: {Rate(self.code_cause, self.stopped).text()}",
        ]

    def accepted(self) -> bool:
        """Whether the counts meet the issue's bar. Nothing measured is not a pass."""
        if not self.bugs or not self.stopped:
            return False
        files, quotes = self.file_named / self.bugs, self.quote_near / self.bugs
        return files >= FILE_NAMED_AT_LEAST and quotes >= QUOTE_NEAR_AT_LEAST and self.code_cause == 0


@dataclass
class CaseInput:
    """What the Diagnoser is given for one case: the project to read, and what a replay of its checks showed."""

    project: Path
    failures: list[Failure]
    passing: list[str]
    intent: str = ""
    server_log: str = ""


def cases(fixtures: Path, only: Sequence[str] | None = None) -> list[DiagnoserCase]:
    """Every case under ``fixtures``: each app's seeded bugs, then the app with its server stopped.

    ``only`` keeps the named apps. An app with no approved contract has no check to fail, and gives no case.
    """
    found: list[DiagnoserCase] = []
    for app in discover(fixtures, list(only) if only else None):
        if not any(c.status == "approved" for c in app.contracts):
            continue
        for bug in app.bugs:
            if bug.overlay is None:
                continue
            seeded = seeded_changes(app.app_dir, bug.overlay)
            if seeded:  # an overlay that changes no line has nothing to find
                found.append(
                    DiagnoserCase(name=f"{app.name}/{bug.name}", app=app.name, kind="bug", expected="code", overlay=bug.overlay, seeded=seeded, fixture=app)
                )
        found.append(DiagnoserCase(name=f"{app.name}/{STOPPED}", app=app.name, kind="server_stopped", expected="not_in_code", fixture=app))
    return found


def seeded_changes(app_dir: Path, overlay: Path) -> tuple[Seeded, ...]:
    """The files ``overlay`` changes in the app, each with the lines of the seeded file that are not the good one's.

    Where lines were only taken out, the line they stood before is the place. A file the app does not have
    is seeded whole.
    """
    changed: list[Seeded] = []
    for source in sorted(p for p in overlay.rglob("*") if p.is_file() and p.name not in _NOT_CODE):
        relative = source.relative_to(overlay).as_posix()
        bugged = _lines(source)
        good = _lines(app_dir / relative)
        ranges: list[tuple[int, int]] = []
        for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(a=good, b=bugged, autojunk=False).get_opcodes():
            if tag != "equal":
                first = min(j1 + 1, max(1, len(bugged)))
                ranges.append((first, max(first, j2)))
        if ranges:
            changed.append(Seeded(file=relative, lines=tuple(ranges)))
    return tuple(changed)


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _path(name: str) -> str:
    """A path as a brief writes it, from the app's root: `./app.js` and `app\\x.js` are `app.js` and `app/x.js`."""
    parts = [part for part in name.strip().replace("\\", "/").split("/") if part not in ("", ".")]
    return "/".join(parts)


def score(case: DiagnoserCase, answer: DiagnosisResult) -> tuple[float, tuple[str, ...]]:
    """What the runner reads of one answer: a number from 0 to 1, and what code found wrong, a line each.

    A seeded bug is worth half for the seeded file in ``files`` and half for a quote near the seeded
    change. A stopped server is worth 1 unless the brief names a cause in the code. No brief is a 0.
    """
    scored = lead_score(case, answer.brief)
    if not scored.answered:
        return 0.0, (f"no brief: the Diagnoser ended with {answer.status}",)
    if case.kind != "bug":
        return (0.0, ("a cause in the code, on a correct app whose server was stopped",)) if scored.code_cause else (1.0, ())
    notes: list[str] = []
    if not scored.file_named:
        notes.append(f"the seeded file is not in `files` (it said `found`: {scored.found})")
    if not scored.quote_near:
        notes.append(f"no kept quote within {NEAR_LINES} lines of the seeded change")
    return (bool(scored.file_named) + bool(scored.quote_near)) / 2, tuple(notes)


def lead_score(case: DiagnoserCase, brief: RepairBrief | None) -> CaseScore:
    """Score one lead, each measure apart. ``brief`` is what ``diagnose`` returned (None when it handed in nothing).

    On a seeded bug: whether a seeded file is in ``files``, and whether a quote of the evidence stands in
    a seeded file within ``NEAR_LINES`` lines of a seeded line. The quote is looked up here, in the seeded
    file, so neither a line the model named nor a quote that was never checked is taken on trust. On a
    stopped server: whether the brief names a cause in the code.
    """
    found = brief.found if brief is not None else ""
    scored = CaseScore(case=case.name, kind=case.kind, answered=brief is not None, found=found, code_cause=found == "code")
    if case.kind != "bug":
        return scored
    seeded = {change.file: change for change in case.seeded}
    scored.file_named = brief is not None and any(_path(name) in seeded for name in brief.files)
    scored.quote_near = False
    for quoted in brief.evidence if brief is not None else []:
        change = seeded.get(_path(quoted.file))
        if change is None or case.overlay is None:
            continue
        line = quote_line(quoted.quote, _lines(case.overlay / change.file), quoted.line)
        if line and any(first - NEAR_LINES <= line <= last + NEAR_LINES for first, last in change.lines):
            scored.quote_near = True
            break
    return scored


def tally(scores: Iterable[CaseScore]) -> Tally:
    """The counts of ``scores``. A case with no brief counts as a bug not found, and is counted as unanswered too."""
    total = Tally()
    for scored in scores:
        total.unanswered += not scored.answered
        if scored.kind == "bug":
            total.bugs += 1
            total.file_named += bool(scored.file_named)
            total.quote_near += bool(scored.quote_near)
            total.said_not_in_code += scored.found == "not_in_code"
        else:
            total.stopped += 1
            total.code_cause += scored.code_cause
    return total


async def case_input(case: DiagnoserCase, workspace: Workspace, *, runner: CheckRunner | None = None) -> CaseInput:
    """Lay the case out in ``workspace`` and replay the app's approved contracts on it, as a run would.

    A seeded bug is replayed on the running app. For a stopped server the correct app is opened once, so
    the session knows it answers, and its checks are replayed after the server was stopped. No diff is
    given: a seeded bug was never a change, and its difference from the good app is the answer.
    """
    project = workspace.materialise(case.overlay)
    contracts = [c for c in case.fixture.contracts if c.status == "approved"]
    run_dir = RunDir.create(project)
    session = VerificationSession(project, run_dir, verifier=Verifier(llm_provider=None, runner=runner or CheckRunner()))
    result: RunResult | None = None
    with open_app(project, log_path=run_dir.server_log, strict=True) as running:
        if case.kind == "bug":
            result = await session.verify(running, contracts)
        else:
            await session.observe(running)
        log = running.log_tail()
    if result is None:
        result = await session.verify(running, contracts)  # the same checks, with nothing answering
    return CaseInput(
        project=project,
        failures=_failures(result),
        passing=_passing(result),
        intent=contracts[0].goal if contracts else "",
        server_log=log,
    )


# One working copy per app, kept for the cases after it: a dev-server app installs its packages once, not
# per case. Each is a temporary folder, removed when the process ends.
_WORKSPACES: dict[str, Workspace] = {}


async def run(
    case: DiagnoserCase,
    model: BaseChatModel,
    *,
    run_dir: Path | None = None,
    runner: CheckRunner | None = None,
    budget: Budget | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> DiagnosisResult:
    """Run the Diagnoser once on ``case`` and return its own result; its transcript goes under ``run_dir``.

    Raises ValueError when no check fails on the case: there is nothing to diagnose, and nothing is measured.
    """
    workspace = _WORKSPACES.get(case.app)
    if workspace is None:
        workspace = _WORKSPACES[case.app] = Workspace(case.fixture)
    given = await case_input(case, workspace, runner=runner)
    if not given.failures:
        raise ValueError(f"no check failed on {case.name}, so there was nothing to diagnose")
    return await diagnose(
        given.failures,
        model,
        given.project,
        intent=given.intent,
        server_log=given.server_log,
        passing=given.passing,
        run_dir=run_dir,
        budget=budget,
        max_steps=max_steps,
    )
