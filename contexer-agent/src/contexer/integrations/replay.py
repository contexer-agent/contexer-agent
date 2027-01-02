"""Replaying approved contracts for an agent that asked, and saying what the browser saw.

Shared by the MCP server and the stop hook. Nothing here prints: both callers own their stdout.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from contexer.appserver import AppStartError, RunningApp, open_app
from contexer.appserver.liveserver import ON_A_LIVE_SERVER, live_servers, said_in_a_report
from contexer.config.project import ProjectConfigError, for_an_agent, load_project_config
from contexer.contract import Contract
from contexer.contract.store import unread_readings
from contexer.contract.unproven import note_passed
from contexer.evidence import RunDir, write_evidence
from contexer.gate import GateDecision, RunResult
from contexer.gate.models import BrowserUsed
from contexer.gate.session import VerificationSession
from contexer.verification.access import AccessReport, pages_of, probe_signed_out
from contexer.verification.checks import SEVERAL_BEFORE, THERE_BEFORE, WHICH_ITEM, CheckResult
from contexer.verification.near import leave_them
from contexer.verification.runner import CheckRunner, ReplayProgress
from contexer.verification.verifier import Verifier

logger = logging.getLogger(__name__)

# The two things a replay does before its first check: it starts the app, and it launches the browser.
_STEPS_BEFORE_THE_CHECKS = 2


@dataclass(frozen=True)
class ReplayNote:
    """One thing a replay says while it runs, for an agent or a person who waits for it (issue 237).

    ``start``: it begins, before the app is started. ``app``: the app answers at its address. ``browser``:
    the browser was launched, by the name and version it gives of itself. ``check``: one check ended.
    ``step`` of ``steps`` is how far the replay is, and only goes up; ``checks`` is how many checks it
    replays in all. A note reports and decides nothing: the verdict is the result ``replay`` returns.
    """

    kind: Literal["start", "app", "browser", "check"]
    text: str
    step: int
    steps: int
    checks: int


ReplayListener = Callable[[ReplayNote], None]


def checks_said(count: int) -> str:
    """``7 approved checks``; ``1 approved check``."""
    return f"{count} approved check{'' if count == 1 else 's'}"


class _Narrator:
    """Says a replay as notes, counted over every contract: the runner counts the checks of one contract."""

    def __init__(self, contracts: list[Contract], listener: ReplayListener) -> None:
        self._listener = listener
        self._described = {
            (contract.id, criterion.id): criterion.description
            for contract in contracts
            for criterion in contract.criteria
            if criterion.check is not None
        }
        self._checks = len(self._described)
        self._ended = 0
        self._browser_said = False

    def start(self) -> None:
        doing = f"Replaying {checks_said(self._checks)} in Chromium" if self._checks else "No approved check has steps a browser can replay"
        self._say("start", f"{doing}: starting the app.", 0)

    def app(self, url: str) -> None:
        self._say("app", f"The app is running at {url}.", 1)

    def heard(self, contract_id: str, progress: ReplayProgress) -> None:
        """What the runner reports, as ``gate/session.py: CheckWatcher`` passes it on."""
        if progress.kind == "browser" and not self._browser_said:  # each contract launches one: said once
            self._browser_said = True
            browser = BrowserUsed(name=progress.browser, version=progress.version, headless=progress.headless)
            self._say("browser", f"Launched {browser.describe()}.", _STEPS_BEFORE_THE_CHECKS)
        elif progress.kind == "check-done":
            self._ended += 1
            described = " ".join(self._described.get((contract_id, progress.criterion_id), "").split())[:160]
            ended = "passed" if progress.passed else "failed"
            if progress.passed and progress.flaky:
                ended = "passed on its second replay"
            text = f"Check {self._ended} of {self._checks} {ended}: [{progress.criterion_id}] {described}".rstrip()
            self._say("check", f"{text} ({progress.seconds:.1f} s)", _STEPS_BEFORE_THE_CHECKS + self._ended)

    def _say(self, kind: Literal["start", "app", "browser", "check"], text: str, step: int) -> None:
        note = ReplayNote(kind, text, step, _STEPS_BEFORE_THE_CHECKS + self._checks, self._checks)
        try:
            self._listener(note)
        except Exception as exc:  # noqa: BLE001 - who listens to a replay must never change its result
            logger.debug("A replay listener failed: %s", exc)


async def replay(project: Path, contracts: list[Contract], runner: CheckRunner, on_note: ReplayListener | None = None) -> RunResult:
    """Start the app, replay ``contracts`` with no model, write the evidence. The caller holds the run lock.

    ``on_note`` is told what the replay does as it does it (:class:`ReplayNote`). It listens; the result is
    the same with it and without.
    """
    run = RunDir.create(project)
    session = VerificationSession(project, run, verifier=Verifier(llm_provider=None, runner=runner))
    narrator = _Narrator(contracts, on_note) if on_note is not None else None
    try:
        undefined = session.undefined_data(contracts)
        if undefined is not None:  # known from the contracts and contexer.toml: said before the app is started
            raise AppStartError(undefined)
        if narrator is not None:
            narrator.start()
        with open_app(project, None, log_path=run.server_log) as app:
            if narrator is not None:
                narrator.app(app.shown_url)
            await session.observe(app)
            result = await session.verify(
                app, contracts, require_approval=True, judged_policy="advisory", on_check=narrator.heard if narrator is not None else None
            )
    except AppStartError as exc:
        decision = GateDecision(outcome="error", reasons=[str(exc)])
        result = session.result(None, [], decision, require_approval=True, error=str(exc))
        result.server_log_tail = exc.log_tail
    unrecorded = note_passed(project, result.all_passed())  # a later run holds what passed here as earlier behaviour (#319)
    if unrecorded:
        result.decision.caveats.append(unrecorded)
    result.decision.caveats += _live_servers(project)
    unread = unread_readings(contracts) if result.decision.outcome == "pass" else ""  # true of the result without deciding it (#371)
    if unread:
        result.decision.caveats.insert(0, unread)
    write_evidence(result, run)
    return result


def _live_servers(project: Path) -> list[str]:
    """Nobody is asked here before the app works on a server elsewhere (``cli/live_server.py``), so the report says it."""
    try:
        return said_in_a_report(live_servers(project, load_project_config(project).app))
    except ProjectConfigError:
        return []  # said by who starts the app


async def probe(session: VerificationSession, app: RunningApp, contracts: list[Contract]) -> AccessReport:
    """The signed-out probe of what the contracts' signed-in pages read. It reports; it never decides."""
    state = await session.signed_in_state(app)
    if session.sign_in_error is not None:
        return AccessReport(note="The access probe did not run: the [auth] sign-in failed.")
    if session.auth is None or state is None:
        return AccessReport(
            note="The access probe needs an [auth] sign-in in contexer.toml: it compares what a signed-in account and a visitor are given."
        )
    pages = pages_of([criterion.check for contract in contracts for criterion in contract.criteria])
    try:
        return await probe_signed_out(app.url, pages, state, public_pages=[session.auth.url, "/"])
    except Exception as exc:  # noqa: BLE001 - advice that could not be gathered is said, and nothing else changes
        return AccessReport(note=f"The access probe could not run: {type(exc).__name__}.")


async def probe_project(project: Path, contracts: list[Contract]) -> AccessReport:
    """Start the app and probe it. No check is replayed. The caller holds the run lock."""
    run = RunDir.create(project)
    session = VerificationSession(project, run)
    try:
        with open_app(project, None, log_path=run.server_log) as app:
            report = await probe(session, app, contracts)
            if app.install_problem:
                report.note = f"{report.summary()} {app.install_problem}"
    except AppStartError as exc:
        report = AccessReport(note=f"The access probe could not run: the app did not start ({exc}).")
    (run.path / "access.json").write_text(json.dumps(report.as_dict(), indent=2), encoding="utf-8")
    return report


def access_advice(report: AccessReport) -> str:
    """What an agent reads about a probe: the findings, and that they are advice."""
    lines = ["Access probe: advice from asking the app's API as a signed-out visitor. It is not a check and does not decide whether the work is done."]
    lines += [f"- {finding.line()}" for finding in report.findings]
    lines.append(report.summary())
    if report.findings:
        lines.append(
            "If that data is not meant for everyone, the server must check who is asking before it answers. "
            "Say what you found to the person; do not change a check or contexer.toml because of it."
        )
    return "\n".join(lines)


def _a_persons(seen: CheckResult) -> str:
    """Why a person has to judge this failure, or '' when it is the agent's.

    Fewer than a run leaves to a person (``CheckResult.in_doubt``): a run has replayed the code as it was found, and here
    nothing is known of it. So a page that stayed as it was is the agent's, for a button it broke looks the same, and so is a
    page that threw or whose server failed. What the app's rate limit stopped has to be replayed, not judged.
    """
    why = seen.in_doubt()
    broke = bool(seen.page_errors) or seen.server_failed()
    return why if why in (SEVERAL_BEFORE, WHICH_ITEM, THERE_BEFORE) and not broke and not seen.limited else ""


def _in_doubt(result: RunResult) -> dict[str, tuple[str, str]]:
    """The failed checks that are a person's to judge (``_a_persons``), by ``contract/check``: the contract's id, and a line
    with the check's name and why. Nothing in it is of the page or of what the check expected."""
    return {
        f"{held.contract.id}/{item.criterion_id}": (held.contract.id, f"- [{item.criterion_id}] {item.description}: {why}.")
        for held in result.contracts
        for item in (held.verification.criteria_results if held.verification is not None else [])
        if not item.passed and item.check_result is not None and (why := _a_persons(item.check_result))
    }


def _for_the_agent(result: RunResult) -> list[str]:
    """Why the checks did not pass, without what is a person's to decide: a reason quotes what the browser saw."""
    persons = tuple(f"[{check}] " for check in _in_doubt(result))
    return [for_an_agent(reason) for reason in result.decision.reasons if not reason.startswith(persons)]


def only_for_a_person(result: RunResult) -> bool:
    """Whether the checks did not pass and every reason is a check that only a person can judge: the agent has nothing to fix."""
    return result.decision.outcome != "pass" and bool(_in_doubt(result)) and not _for_the_agent(result)


def for_a_person(result: RunResult) -> list[str]:
    """The checks a person has to decide about, and what they can do; [] when there is none."""
    doubted = _in_doubt(result)
    if not doubted:
        return []
    ids = ", ".join(f"`contexer contract approve {contract}`" for contract in dict.fromkeys(contract for contract, _line in doubted.values()))
    return [
        f"A person has to decide about {'this check' if len(doubted) == 1 else 'these checks'}. {'It' if len(doubted) == 1 else 'Each'} "
        "did not pass, and the page may be right:",
        *(line for _contract, line in doubted.values()),
        "For the person: the report shows what the browser saw. If the page is right, correct the check in .contexer/contracts and approve it "
        f"again ({ids}); if it is wrong, say what is to change.",
    ]


def verdict(result: RunResult, *, then: str) -> str:
    """What the agent reads: the browser the checks ran in, each check, and for a failing one what was expected
    and what the browser saw.

    A check only a person can judge is named apart with the reason alone: an agent that was shown what such a check expected
    changed a page that was right (#312, #398). ``then`` is what happens after a fix, in the caller's words ("call
    contexer_verify again").
    """
    decision = result.decision
    doubted, persons = _in_doubt(result), only_for_a_person(result)
    lines = [decision.headline()]
    if result.browser is not None:  # none: no check was replayed, and nothing here says one was
        lines.append(f"Replayed in a real browser: {result.browser.describe()}.")
    failures: list[str] = []
    unclear: list[str] = []  # its `within` matched several elements: "fix what is below" is not to leave one of them
    for held in result.contracts:
        for item in held.verification.criteria_results if held.verification is not None else []:
            line = f"- [{item.criterion_id}] {item.verdict}: {item.description}"
            if item.check_result is not None and item.check_result.flaky:
                line += " (flaky: it failed on the first replay and passed on the second)"
            if item.passed and item.check_result is not None and item.check_result.stubbed:
                line += f" (stubbed, not the live service: {', '.join(item.check_result.stubbed)})"
            lines.append(line)
            if not item.passed and f"{held.contract.id}/{item.criterion_id}" not in doubted:
                seen = item.check_result
                if seen is not None and seen.several:
                    unclear.append(item.criterion_id)
                if seen is not None and seen.in_doubt():  # the page may be right: it is not shown as what to change
                    seen = seen.model_copy(update={"ui_at_failure": ""})
                failures.append(seen.failure_report() if seen is not None else f"[{item.criterion_id}] {item.evidence}")
        if held.error:
            failures.append(f"[{held.contract.id}] {held.error}")
    if decision.outcome == "pass":
        lines.append("Every approved check passed in the browser.")
        unread = unread_readings(held.contract for held in result.contracts)
        if unread:
            lines.append(f"{unread} You cannot approve it.")
    elif persons:
        lines.append("Nothing is left for you to change: do not change the app or a check for this. The work is not proven; tell the person.")
    else:
        leave = " Change nothing for what a person has to decide." if doubted else ""
        lines.append(f"Not done: fix what is below. {then} Do not edit the checks.{leave}")
    if decision.outcome != "pass":
        lines.extend(for_a_person(result))
    lines.extend(caveat for caveat in decision.caveats if caveat.startswith(ON_A_LIVE_SERVER))  # on a pass too (#406)
    if result.install_problem:  # on a pass too: it is what the browser saw, on packages that may not be the project's
        lines.append(result.install_problem)
    if decision.outcome != "pass" and not persons:
        lines.extend(reason for reason in _for_the_agent(result) if reason not in lines)
        if unclear:
            lines.append(leave_them(unclear))
        if failures:
            lines.append("\nWhat the browser saw:")
            lines.extend(failures)
        if result.server_log_tail:
            lines.append("\nThe end of the app's log:\n" + result.server_log_tail[-2000:])
    if result.run_dir:
        lines.append(f"\nEvidence: {Path(result.run_dir) / 'report.html'}")
    return "\n".join(lines)
