"""#429: a browser that does not start is no fault of the app, and no coding turn is spent on it.

On a machine that is short of memory Chromium may not start within its limit. The page load of an attempt then said
"Application unreachable", the attempt counted as an error, and the coding agent was asked to repair an app that had
nothing wrong with it.

What holds now: a start that fails is tried once more (``browser/launch.py``, tested in ``tests/test_browser_stop.py``).
When that fails too, whichever step needed the browser, the result names the browser, the run ends as needing a person
and the attempt's files stay. An app that does not answer is handled as it was.

The coding agent is scripted. Where Chromium starts, it is the real one; ``_Starts`` decides which starts fail.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp
from contexer.appserver.detect import free_port
from contexer.browser import launch
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.evidence.rundir import RunDir
from contexer.gate import RunResult
from contexer.gate import session as session_module
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController
from contexer.integrations.replay import replay
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import GOOD_JS, copy_todo, fast_runner
from tests.loop_helpers import contract as todo_contract
from tests.test_graph_review import LEAKY_JS
from tests.test_sign_in_retry import project_behind_sign_in

pytestmark = pytest.mark.anyio

SLOW = "the browser did not start within 90 s; the machine may be short of memory"
MISSING = "BrowserType.launch: Executable doesn't exist at /ms-playwright/chromium-1234/chrome\nLooks like Playwright was just installed or updated."


class _Starts:
    """Every start of Chromium, numbered from 1: one that ``fails`` ends as a start that ran out of time, another is real."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fails: Callable[[int], bool], says: str = SLOW) -> None:
        self.count = 0
        real = launch.start_chromium

        async def start(manager: Any, headless: bool = True) -> Any:
            self.count += 1
            if fails(self.count):
                raise launch.BrowserStartError(says)
            return await real(manager, headless)

        monkeypatch.setattr(launch, "start_chromium", start)


def _contract(name: str, text: str) -> Contract:
    check = {"steps": [], "expect": [{"kind": "visible", "target": {"text": text}}]}
    criterion = {"id": "shows", "description": f"The page shows {text}", "verification_method": "interactive_test", "check": check}
    return Contract.model_validate({"version": 1, "id": name, "goal": f"The page says {text}", "criteria": [criterion]}).approved_by("tester")


def _page(text: str) -> str:
    return f"<!doctype html><title>Shop</title><h1>Shop</h1><p>{text}</p>"


def _project(root: Path, *contracts: Contract) -> Path:
    project = root / "shop"
    project.mkdir()
    (project / "index.html").write_text(_page("Closed"), encoding="utf-8")
    for contract in contracts:
        ContractStore(project).save(contract)
    return project


def _runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0)


NEW, EARLIER = _contract("new", "Open"), _contract("earlier", "Shop")


async def _run(project: Path, agent: ScriptedAgent, *others: Contract, url: str | None = None, contract: Contract = NEW) -> Any:
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=2, review=False), runner=_runner(), url=url)
    return await controller.run(contract, list(others))


def _attempt(outcome: Any, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _turns(*texts: str) -> ScriptedAgent:
    return ScriptedAgent([{"index.html": _page(text)} for text in texts])


# -- a run --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("start", [1, 2], ids=["for the page", "for the checks"])
async def test_a_browser_that_fails_to_start_once_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, start: int) -> None:
    starts = _Starts(monkeypatch, lambda number: number == start)  # the page takes the first that works, the checks the next
    agent = _turns("Open", "Broken")
    outcome = await _run(_project(tmp_path), agent)

    assert outcome.terminal == "succeeded", outcome.reason
    assert len(agent.prompts) == 1 and starts.count == 3
    first = _attempt(outcome, 1)
    assert first.decision.outcome == "pass" and not first.decision.flaky and not first.no_browser


async def test_a_browser_that_never_starts_costs_no_repair_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    starts = _Starts(monkeypatch, lambda _number: True)
    project = _project(tmp_path)
    agent = _turns("Open", "Broken", "Broken")
    outcome = await _run(project, agent)

    assert outcome.terminal == "needs_human", outcome.reason
    assert len(agent.prompts) == 1 and len(outcome.attempts) == 1 and starts.count == 2
    assert SLOW in outcome.reason and "No repair turn was sent" in outcome.reason and "contexer verify --contract new" in outcome.reason
    first = _attempt(outcome, 1)
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    for said in (outcome.reason, *first.decision.reasons, report):
        assert "unreachable" not in said.lower() and "did not load" not in said
    assert first.decision.outcome == "needs_action" and SLOW in first.no_browser
    # Not proven, and not held against the change either: what was paid for stays.
    assert (project / "index.html").read_text(encoding="utf-8") == _page("Open") and outcome.best_attempt == 1


async def test_a_browser_that_does_not_start_for_the_checks_costs_no_repair_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _Starts(monkeypatch, lambda number: number > 1)  # the page of the first attempt was still loaded
    project = _project(tmp_path)
    agent = _turns("Open", "Broken", "Broken")
    outcome = await _run(project, agent)

    assert outcome.terminal == "needs_human" and len(agent.prompts) == 1, outcome.reason
    assert SLOW in outcome.reason and (project / "index.html").read_text(encoding="utf-8") == _page("Open")


async def test_the_files_of_a_repair_that_could_not_be_checked_stay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first attempt proved the earlier check, and nothing is known of the second: that is no reason to undo it."""
    project = _project(tmp_path, EARLIER)
    agent = _turns("Closing", "Open", "Broken")
    _Starts(monkeypatch, lambda _number: len(agent.prompts) > 1)
    outcome = await _run(project, agent, EARLIER)

    assert outcome.terminal == "needs_human" and len(agent.prompts) == 2, outcome.reason
    assert SLOW in outcome.reason and _attempt(outcome, 1).decision.refuted == 1
    assert (project / "index.html").read_text(encoding="utf-8") == _page("Open") and outcome.best_attempt == 2


async def test_a_repair_a_review_asked_for_is_not_said_to_have_broken_a_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The work had passed, and the repair of a review cannot take that away: here the files go back, as they did."""
    project = copy_todo(tmp_path)
    agent = ScriptedAgent([{"app.js": LEAKY_JS}, {"app.js": GOOD_JS}])
    _Starts(monkeypatch, lambda _number: len(agent.prompts) > 1)
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner()).run(todo_contract(project))

    assert outcome.terminal == "succeeded" and outcome.best_attempt == 1 and len(agent.prompts) == 2, outcome.reason
    assert "The repair the review asked for could not be checked" in outcome.attempts[1].note
    assert (project / "app.js").read_text(encoding="utf-8") == LEAKY_JS


async def test_a_browser_that_does_not_start_for_the_earlier_checks_ends_the_run_before_a_turn_is_paid_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Starts(monkeypatch, lambda _number: True)
    agent = _turns("Open")
    outcome = await _run(_project(tmp_path, EARLIER), agent, EARLIER)

    assert outcome.terminal == "needs_human" and agent.prompts == [], outcome.reason
    assert SLOW in outcome.reason and "nothing was spent on the coding agent" in outcome.reason


async def test_a_browser_that_does_not_start_is_not_a_sign_in_that_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: False")
    agent = ScriptedAgent([{"login.html": "changed"}, {"notes.md": "two"}])  # the change touches the sign-in
    starts = _Starts(monkeypatch, lambda _number: bool(agent.prompts))
    outcome = await _run(project, agent, contract=contract)

    assert outcome.terminal == "needs_human" and len(agent.prompts) == 1, outcome.reason
    assert SLOW in outcome.reason and "sign in" not in outcome.reason
    first = _attempt(outcome, 1)
    assert first.sign_in_failed == "" and not outcome.attempts[0].could_not_sign_in
    assert starts.count == 3  # one before the turn, and two for the attempt: not two for every try of the sign-in

    _Starts(monkeypatch, lambda _number: True)
    before = await _run(project, agent, contract=contract)
    assert before.terminal == "needs_human" and len(agent.prompts) == 1
    assert SLOW in before.reason and "nothing was spent" in before.reason and "sign in" not in before.reason


async def test_an_app_that_does_not_answer_is_repaired_as_before(tmp_path: Path) -> None:
    agent = _turns("Open", "Open now", "Open again")
    outcome = await _run(_project(tmp_path), agent, url=f"http://127.0.0.1:{free_port()}")

    assert len(agent.prompts) > 1
    first = _attempt(outcome, 1)
    assert first.decision.outcome == "error" and first.decision.reasons[0].startswith("Application unreachable at http://127.0.0.1:")


# -- `contexer verify` and the MCP replay ------------------------------------------------------------------------


@pytest.mark.parametrize(("says", "told"), [(SLOW, SLOW), (MISSING, "contexer setup --browser")], ids=["too slow", "not installed"])
async def test_a_verification_names_the_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, says: str, told: str) -> None:
    _Starts(monkeypatch, lambda _number: True, says)
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    result = await session.verify(RunningApp(url="http://127.0.0.1:9/", kind="external"), [NEW])

    [reason] = result.decision.reasons
    assert result.decision.outcome == "error" and told in reason and "unreachable" not in reason and "\n" not in reason


async def test_the_mcp_replay_names_the_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _Starts(monkeypatch, lambda _number: True)
    result = await replay(_project(tmp_path, NEW), [NEW], _runner())

    [reason] = result.decision.reasons
    assert result.decision.outcome == "error" and SLOW in reason and "unreachable" not in reason
