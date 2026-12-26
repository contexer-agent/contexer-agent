"""What the tests of the run loop share: the todo fixture, its seeded bug, and scripted coding agents."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.contract.store import CONTEXER_DIR
from contexer.controller import RunOutcome
from contexer.evidence.rundir import RUNS_DIR, TRACE_FILE
from contexer.gate import ContractOutcome, decide
from contexer.gate.session import VerificationSession
from contexer.verification.checks import CheckResult
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo"
GOOD_JS = (FIXTURE / "app" / "app.js").read_text(encoding="utf-8")
COUNT_BUG_JS = (FIXTURE / "bugs" / "count-ignores-done" / "app.js").read_text(encoding="utf-8")
BROKEN_JS = "throw new Error('half-finished refactor');\n"
CONTRACT_ID = "todo-basics"
GOAL = "A todo list: add tasks, complete them, delete them, and see how many are left"


def copy_todo(tmp_path: Path, name: str = "todo") -> Path:
    target = tmp_path / name
    shutil.copytree(FIXTURE / "app", target, ignore=shutil.ignore_patterns("runs"))
    (target / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    return target


def fast_runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.5, expect_timeout=1.0)


def contract(project: Path) -> Contract:
    return ContractStore(project).load(CONTRACT_ID)


def contract_checks() -> list[dict[str, Any]]:
    """The fixture's checks, in the shape the Intent agent submits them."""
    data = json.loads((FIXTURE / "app" / ".contexer" / "contracts" / f"{CONTRACT_ID}.json").read_text(encoding="utf-8"))
    return [{"id": c["id"], "description": c["description"], "check": c["check"]} for c in data["criteria"]]


# A wait for a point in a run is there to catch a hang: it ends as soon as the run does, so its limit costs nothing
# until something hangs. A run reaches its second turn after 20 to 45 s on a laptop, nearly all of it Chromium, whose first
# page alone took 17 s once while the machine did other work: with 60 s a test failed now and then.
HANGS_AFTER = 300.0


async def wait_in_run(reached: asyncio.Event, run: asyncio.Task[Any], project: Path, timeout: float = HANGS_AFTER) -> None:
    """Wait until ``run`` has set ``reached``, or has ended without it.

    The error it ended with is raised here. With ``--no-browser`` that is the skip of the browser it asked for.
    Whatever is raised says what the run had done in ``project`` by then (:func:`what_a_run_did`).
    """
    waiting = asyncio.create_task(reached.wait())
    try:
        await asyncio.wait({waiting, run}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiting.cancel()
    if reached.is_set():
        return
    did = what_a_run_did(project)
    if not run.done():
        raise TimeoutError(f"the run did not reach the point this test waits for within {timeout:g} s, and is still going. {did}")
    try:
        ended = run.result()
    except BaseException as exc:
        exc.add_note(did)
        raise
    how = f"{ended.terminal}: {ended.reason}" if isinstance(ended, RunOutcome) else repr(ended)
    raise AssertionError(f"the run ended before the point this test waits for ({how}). {did}")


def what_a_run_did(project: Path, last: int = 15) -> str:
    """The last events of the newest run in ``project``, each with its second, from the trace a run writes as it works."""
    traces = sorted((project / CONTEXER_DIR / RUNS_DIR).glob(f"*/{TRACE_FILE}"), key=lambda path: path.stat().st_mtime)
    said: list[str] = []
    for line in traces[-1].read_text(encoding="utf-8").splitlines() if traces else []:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # the run is writing it now
        if isinstance(event.get("at"), (int, float)):  # not the first line, which is about the file
            said.append(f"{event['at']:.2f} s {event['event']}" + (f": {event['message']}" if event.get("message") else ""))
    if not said:
        return f"It wrote no event in {project}."
    return f"Its last events, in seconds since it began ({traces[-1]}):\n  " + "\n  ".join(said[-last:])


class Replays:
    """Every replay of a run, answered from ``failing`` with no browser. ``asked``: the checks each one was given."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[list[str]] = []
        self.failing: set[str] = set()
        self.nothing_works = False
        self.unreachable = 0  # how many replays, from the first, find no app

        async def verify(session: VerificationSession, app: Any, contracts: list[Contract], **kwargs: Any) -> Any:
            undefined = session.undefined_data(contracts)
            self.asked.append([f"{c.id}/{k.id}" for c in contracts for k in c.criteria])
            if undefined or len(self.asked) <= self.unreachable:
                return session.result(app, [], decide([], app_error=undefined or "the page did not load"))
            outcomes = [ContractOutcome(contract=c, verification=VerificationResult(passed=True, criteria_results=self._rows(c))) for c in contracts]
            return session.result(app, outcomes, decide(outcomes, require_approval=kwargs.get("require_approval", True)))

        monkeypatch.setattr(VerificationSession, "verify", verify)

    def _rows(self, contract: Contract) -> list[CriterionResult]:
        rows: list[CriterionResult] = []
        for c in contract.criteria:
            held = f"{contract.id}/{c.id}" not in self.failing and not self.nothing_works
            seen = CheckResult(criterion_id=c.id, passed=held)
            evidence = "seen" if held else "expected '0 left', got '1 left'"
            rows.append(CriterionResult(criterion_id=c.id, description=c.description, passed=held, evidence=evidence, method="assertion", check_result=seen))
        return rows


class RecordingAgent(ScriptedAgent):
    """A scripted agent that also notes what ``app.js`` held when each turn began."""

    def __init__(self, turns: list[dict[str, str | None]], **kwargs: Any) -> None:
        super().__init__(turns, **kwargs)
        self.found: list[str] = []

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.found.append((Path(workdir) / "app.js").read_text(encoding="utf-8"))
        return await super().run_turn(workdir, prompt, **kwargs)


def passed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """What an app gets whose project says ``[app] pass_env = true``. Without it, nothing of a ``.env`` (#442)."""
    from contexer.config.project import AppSettings, given_to_the_app
    from contexer.procutil import child_env

    return child_env({**given_to_the_app(AppSettings(pass_env=True)), **(extra or {})})
