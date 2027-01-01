"""What both engines share: scoring an attempt, failure signatures, the tamper guard, the evidence."""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from pathlib import Path
from typing import Literal

from contexer import __version__
from contexer.agents.base import AgentTurn
from contexer.config.project import CONFIG_FILE, ProjectConfigError, parse_project_config
from contexer.contract import Contract
from contexer.contract.store import CONTEXER_DIR, CONTRACTS_DIR
from contexer.controller.models import RunOutcome
from contexer.crew.reviewer import found_by
from contexer.evidence.report import write_evidence
from contexer.evidence.rundir import RunDir, write_whole
from contexer.gate.models import (
    AgentRow,
    AgentRunSummary,
    AttemptRow,
    CommandRow,
    GateDecision,
    ReviewRow,
    RunResult,
    TriageRow,
)
from contexer.intent.store import INTENT_DIR
from contexer.skills.store import SKILLS_DIR
from contexer.verification.routes import RouteRefused, fixture_file, fixture_paths

# The files that say which packages there are. An install may write the lock files itself.
LOCK_FILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"}
DEPENDENCY_FILES = {"package.json", *LOCK_FILES}


def write_run_evidence(project: Path, outcome: RunOutcome, run: RunDir) -> None:
    """``run.json`` (the whole outcome) and a report for the state the run left behind."""
    summary = AgentRunSummary(
        agent=outcome.agent,
        terminal=outcome.terminal,
        reason=outcome.reason,
        best_attempt=outcome.best_attempt,
        cost_usd=outcome.cost_usd,
        diff=outcome.diff,
        engine=outcome.engine,
        triage=[
            TriageRow(attempt=d.attempt, move=d.move, reason=d.reason, source=d.source, rejected=d.rejected)
            for d in outcome.triage
        ],
        agents=[AgentRow(**usage.model_dump()) for usage in outcome.agents],
        intent_id=outcome.intent_id,
        corrections=list(outcome.corrections),
        review=[ReviewRow(**note.model_dump(exclude={"evidence", "proof", "check"}), found_by=found_by(note)) for note in outcome.review],
        note_repair=outcome.note_repair,
        commands=[CommandRow(**ran.model_dump(exclude={"name"})) for ran in outcome.commands],
        caveats=list(outcome.caveats),
        disputed=outcome.disputed,
        flagged=outcome.flagged_line,
        approved_flags=list(outcome.approved_flags),
        narrowed=list(outcome.narrowed),
        approved_readings=list(outcome.approved_readings),
        assumed=list(outcome.assumed),
        unused_fields=list(outcome.unused_fields),
        read_first=list(outcome.read_first),
        records_read=outcome.records_read,
        baseline_ran=outcome.baseline["ran"] if outcome.baseline else None,
        baseline_why=str(outcome.baseline.get("why") or "") if outcome.baseline else "",
        limit_waits=dict(outcome.limit_waits),
        look=outcome.look,
        attempts=[
            AttemptRow(
                n=a.n,
                kind=a.kind,
                fresh_session=a.fresh_session,
                model=a.model if outcome.escalated_at is not None else None,
                agent_status=a.agent.status,
                agent_summary=a.agent.summary[:1500],
                agent_error=a.agent.error,
                changed_files=a.changed_files,
                outcome=a.outcome,
                verified=a.verified,
                refuted=a.refuted,
                unverified=a.unverified,
                note=a.note,
                duration_seconds=a.agent.duration_seconds,
                cost_usd=a.agent.cost_usd,
            )
            for a in outcome.attempts
        ],
    )
    if outcome.final is not None:
        # The run's start beside the run's duration: the final replay's own start is minutes later.
        started = outcome.started_at or outcome.final.started_at
        report = outcome.final.model_copy(
            update={"run_id": run.run_id, "run_dir": str(run.path), "agent_run": summary, "started_at": started}
        )
    else:
        decision = GateDecision(outcome="error", reasons=[outcome.reason or outcome.terminal])
        report = RunResult(
            run_id=run.run_id,
            project_dir=str(project),
            started_at=outcome.started_at,
            decision=decision,
            contracts=[],
            contexer_version=__version__,
            run_dir=str(run.path),
            error=outcome.reason,
            agent_run=summary,
        )
    report.duration_seconds = outcome.duration_seconds
    write_evidence(report, run)
    write_whole(run.path / "run.json", outcome.model_dump_json(indent=2, exclude={"final"}))




class ContractGuard:
    """Keeps the files that say what "done" means, and puts them back if an agent edits them.

    Those are the contracts, the intent (the written goal, its corrections and its checks) and
    ``contexer.toml``. An agent that could rewrite the first two could make any work pass; one that
    could write ``contexer.toml`` could choose the command Contexer runs to start or reset the app.

    The fixture files ``[checks.routes]`` answers requests from are kept with them (#265): a check that
    expects what a service answers passes when the answer is rewritten to fit. Which files those are is read
    from the ``contexer.toml`` that was kept, never from the one on disk, so a route an agent adds cannot
    name a file for the guard to put back or remove.

    The project's skills (advice the Tester reads on a later run) are put back the same way, so an agent
    cannot leave instructions there. They are kept apart from ``saved``: ``saved`` is what a resume compares
    with the checkpoint, and ``contexer test`` may save a skill while a run is stopped.
    """

    def __init__(self, project: Path) -> None:
        self.base = project
        self.saved = self._read()
        self.skills = self._folder(SKILLS_DIR, "*.md")

    def _folder(self, folder: str, pattern: str) -> dict[str, bytes]:
        root = self.base / CONTEXER_DIR / folder
        if not root.is_dir():
            return {}
        return {f"{CONTEXER_DIR}/{folder}/{p.name}": p.read_bytes() for p in sorted(root.glob(pattern)) if p.is_file()}

    def _read(self, kept_config: bytes | None = None) -> dict[str, bytes]:
        """The files as they are now. ``kept_config``: the ``contexer.toml`` whose routes say which fixtures to read."""
        files: dict[str, bytes] = {}
        for folder, pattern in ((CONTRACTS_DIR, "*.json"), (INTENT_DIR, "*")):
            files.update(self._folder(folder, pattern))
        config = self.base / CONFIG_FILE
        if config.is_file():
            files[CONFIG_FILE] = config.read_bytes()
        files.update(self._fixtures(files.get(CONFIG_FILE) if kept_config is None else kept_config))
        return files

    def _fixtures(self, config: bytes | None) -> dict[str, bytes]:
        """The fixture files the routes of ``config`` name, by their path in the project; one that may not be read is left out."""
        try:
            routes = parse_project_config(config, self.base / CONFIG_FILE).checks.routes
        except ProjectConfigError:
            return {}
        found: dict[str, bytes] = {}
        for path in fixture_paths(routes):
            try:
                found[path] = fixture_file(self.base, path).read_bytes()
            except (RouteRefused, OSError):
                continue  # the replay refuses it and says why (verification/routes.py)
        return found

    def restore_if_changed(self) -> list[str]:
        # The fixtures of the routes that were kept: when the file on disk names others, those are not this guard's.
        kept = self.saved.get(CONFIG_FILE)
        current = {**self._read(kept if kept is not None else b""), **self._folder(SKILLS_DIR, "*.md")}
        saved = {**self.saved, **self.skills}
        touched = sorted(name for name in set(current) | set(saved) if current.get(name) != saved.get(name))
        root = self.base.resolve()
        for name in touched:
            path = self.base / name
            try:
                inside = path.parent.resolve().is_relative_to(root)
            except OSError:
                inside = False
            if not inside:
                continue  # its folder is now a link out of the project: reported, and never written through
            if path.is_symlink():
                path.unlink()  # put the file back, not what a link in its place points at
            if name in saved:
                path.parent.mkdir(parents=True, exist_ok=True)  # the whole folder may have been deleted
                path.write_bytes(saved[name])
            else:
                path.unlink(missing_ok=True)
        return touched


def score(result: RunResult, target_id: str) -> int:
    """Verified target checks, minus double for every broken regression check.

    A check that was already failing before the run (``decision.stale``) costs nothing: the change did not break it.
    Neither does one that could not be judged (``decision.not_judged``): it fails with no baseline to judge it by
    (#304), or on the code as it was found too (#370).
    """
    if result.decision.outcome == "error":
        return -(10**6)
    total = 0
    stale = set(result.decision.set_aside)
    for outcome in result.contracts:
        is_target = outcome.contract.id == target_id
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if not r.proven or f"{outcome.contract.id}/{r.criterion_id}" in stale or r.limited:
                continue
            if r.verdict == "verified":
                total += 1 if is_target else 0
            elif not is_target:
                total -= 2
    return total


def not_passed(result: RunResult, checks: Collection[str]) -> set[str]:
    """The checks (``contract/check``) held against an attempt: each of ``checks`` that did not pass in ``result``.

    Two kinds are not held against it. A check that was already failing before the run (``decision.stale``):
    the change did not break it; one that could not be judged (``decision.not_judged``) is treated the same.
    And a check the app stopped, by its rate limit or by ending the session
    (``RunResult.not_checked``): it could not be checked, which says nothing about the code (#292).

    Everything else is: a check that ran and failed, a regression among them, and a check with no verdict
    at all (the sign-in failed, the app did not start, a step could not act). Nothing was seen of those
    either, but not because the app refused the replay, so an attempt is never kept for what did not run.
    """
    passed: set[str] = set()
    stopped = {label for label, _r in result.not_checked()}
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if r.proven and r.verdict == "verified":
                passed.add(f"{outcome.contract.id}/{r.criterion_id}")
    return set(checks) - set(result.decision.set_aside) - passed - stopped


def _passed(result: RunResult, checks: Collection[str]) -> set[str]:
    """The checks of ``checks`` that a replay of ``result`` proved."""
    return {
        label
        for outcome in result.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.proven and r.verdict == "verified" and (label := f"{outcome.contract.id}/{r.criterion_id}") in checks
    }


def expectations_met(result: RunResult, checks: Collection[str]) -> int:
    """How many expectations of the run's checks held when ``result`` was replayed (#309).

    Counted from what each check recorded (``CheckResult.outcomes``). An expectation that was not looked at
    is not one that was met: nothing is counted after a step that could not act (there are no outcomes), for
    a check the app stopped (a 429, signed out: what it saw says nothing of the code), or for a check that
    was already failing before the run.
    """
    stale = set(result.decision.set_aside)
    met = 0
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            label = f"{outcome.contract.id}/{r.criterion_id}"
            if label not in checks or label in stale or not r.proven or r.limited or r.check_result is None:
                continue
            if r.check_result.blocked or r.check_result.failed_step:
                continue
            met += sum(1 for o in r.check_result.outcomes if o.passed)
    return met


Kept = Literal["better", "later", "neither", "worse"]


def kept_over(result: RunResult, kept: RunResult, target_id: str, checks: Collection[str]) -> Kept:
    """Whether a later attempt (``result``) is kept instead of the one kept so far (``kept``): the one order there is.

    1. Less held against it wins (:func:`not_passed`; a check of another contract counts double, as a
       regression does in :func:`score`): a check that failed counts worse than one that could not be
       checked. Seen on a real app (#292): a repair fixed the one failing check, another check was rate
       limited in its replay, both attempts scored 19, and the run put the first one back.
    2. With as much, the higher :func:`score` wins (the number proven, less regressions).
    3. With as much, an attempt that no longer passes a check the kept one passed is not preferred, whatever
       else it did: the earlier one stays (``neither``). This is the tie of #292, an attempt that fails
       another check instead, and a pass that was proven is not given up for a count.
    4. Otherwise the one that met more of what the checks expect wins (:func:`expectations_met`). Seen on a
       live run (#309): attempt 1 found no card at all, attempts 2 and 3 missed 7 of 15 expectations in the
       same three checks, the checks tied, and attempt 1 was kept. One that met fewer is ``neither``, not
       ``worse``: the earlier one stays, and the turn is not undone on a count of expectations.
    5. With as much met, the later attempt is kept (``later``) when it failed in another way: more work
       went into it, and nothing that was seen speaks for the earlier one. When it failed in exactly the
       same way (the same :func:`signatures`) the earlier one stays (``neither``): the repair changed
       nothing a check saw, and it is what Triage may go back from (``rollback_and_retry`` is offered only
       while the kept attempt is not the latest).

    ``better`` and ``later`` both make ``result`` the kept attempt; only ``better`` is progress (what the
    switch to a second model waits for). ``worse`` puts the files back to the kept attempt; ``neither``
    leaves them. ``checks`` is every check of the run, as ``contract/check``. One that is set aside in either
    attempt (``decision.fails_as_found``, #370) says nothing in 3 and 4: a pass of it in the other attempt is no
    more than luck. In 1 and 2 it is left out only of the attempt it is set aside in: one that breaks it is held to it.
    """
    mine, theirs = not_passed(result, checks), not_passed(kept, checks)
    own = f"{target_id}/"
    held, held_before = (sum(1 if label.startswith(own) else 2 for label in labels) for labels in (mine, theirs))
    if held != held_before:
        return "better" if held < held_before else "worse"
    new, old = score(result, target_id), score(kept, target_id)
    if new != old:
        return "better" if new > old else "worse"
    checks = set(checks) - set(result.decision.fails_as_found) - set(kept.decision.fails_as_found)
    if _passed(kept, checks) - _passed(result, checks):
        return "neither"
    met, met_before = expectations_met(result, checks), expectations_met(kept, checks)
    if met != met_before:
        return "better" if met > met_before else "neither"
    return "neither" if signatures(result) == signatures(kept) else "later"


def signatures(result: RunResult) -> set[str]:
    """One signature per check that failed and counts against the change; a stale check is not among them.

    Neither is a check the app's rate limit stopped (#283): it could not be checked, so it is no regression,
    no failure that repeats, and nothing a repair is asked for.
    """
    sigs: set[str] = set()
    stale = set(result.decision.set_aside)
    for outcome in result.contracts:
        for r in outcome.verification.criteria_results if outcome.verification else []:
            if not r.proven or r.verdict == "verified" or f"{outcome.contract.id}/{r.criterion_id}" in stale or r.limited:
                continue
            check = r.check_result
            evidence = ""
            if check is not None:
                evidence = "|".join(f"{o.description}={o.actual}" for o in check.outcomes if not o.passed)
                evidence += f"|{check.failed_step or ''}|{(check.page_errors or [''])[0]}"
            digest = hashlib.sha1(f"{r.verdict}|{evidence}".encode()).hexdigest()[:10]
            sigs.add(f"{outcome.contract.id}/{r.criterion_id}#{digest}")
    return sigs


def sig_label(signature: str) -> str:
    return signature.split("#", 1)[0]


def check_count(contracts: list[Contract]) -> int:
    return sum(1 for c in contracts for crit in c.criteria if crit.check)


def turn_line(turn: AgentTurn, changed: list[str]) -> str:
    cost = f", ${turn.cost_usd:.2f}" if turn.cost_usd else ""
    files = f"{len(changed)} file(s) changed" if changed else "no file changes"
    status = "done" if turn.ok else f"{turn.status}: {turn.error or ''}".strip()
    return f"Agent {status} — {files} ({turn.duration_seconds:.0f}s{cost})"
