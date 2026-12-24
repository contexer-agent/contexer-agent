"""An earlier check that fails with nothing to explain it is replayed alone before a repair (REL-20).

A run on a real app (2026-12-04): in attempt 1 a check of an earlier contract failed on a 500 from the dev
server. It was reported as a regression and went through Triage, the Diagnoser, a coding turn that changed
nothing and a full replay, where it passed on identical files: 208 s, and nothing said it went away by itself.

Before Triage the earlier checks that failed are replayed once more, alone, after a restart of the dev server
when its log shows a server error since the checks began. One that passes then is flaky and costs no repair.
A check that passes after a turn that changed no file is flaky too, and the summary says which attempts
changed no file.

The coding agent is scripted; the snapshots, the app, the browser and the checks are real. Which replays of
the earlier check fail is scripted in the runner.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.cli import run_cli, term
from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.gate.models import RunResult
from contexer.graph import GraphController, replays
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult
from tests.loop_helpers import CONTRACT_ID, GOOD_JS, RecordingAgent, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

NEW, EARLIER = "todo-new", "todo-earlier"
DELETE_ID = "delete-removes-right-task"
DELETE = f"{EARLIER}/{DELETE_ID}"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _split(project: Path) -> tuple[Contract, Contract]:
    """The fixture's contract as two: the one this run builds, and one approved earlier."""
    store = ContractStore(project)
    whole = store.load(CONTRACT_ID)
    by_id = {c.id: c for c in whole.criteria}

    def part(cid: str, goal: str, ids: list[str]) -> Contract:
        made = whole.model_copy(update={"id": cid, "goal": goal, "criteria": [by_id[i] for i in ids], "approval": None})
        made = made.approved_by("tester")
        store.save(made)
        return made

    store.path_for(CONTRACT_ID).unlink()
    new = part(NEW, "The app loads and a task can be added", ["add-shows-task", "loads-clean"])
    earlier = part(EARLIER, "Tasks can be completed and deleted", ["complete-decrements", DELETE_ID])
    return new, earlier


class _Unsteady(type(fast_runner())):  # type: ignore[misc]
    """The fast runner, except that the replays of the earlier delete check numbered in ``failing`` fail as a 500 would."""

    failing: set[int] = set()
    calls = 0

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
        if criterion_id == DELETE_ID:
            type(self).calls += 1
            if type(self).calls in type(self).failing:
                lost = ExpectationOutcome(description="the second task is gone", passed=False, actual="HTTP 500 from /api/tasks")
                return CheckResult(criterion_id=criterion_id, passed=False, outcomes=[lost])
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)


def _run(project: Path, agent: Any, failing: set[int], rounds: int = 2) -> tuple[GraphController, type[_Unsteady], list[tuple[str, str]]]:
    runner = type("_Runner", (_Unsteady,), {"failing": failing, "calls": 0})
    events: list[tuple[str, str]] = []
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=rounds),
        runner=runner(action_timeout=1.5, expect_timeout=1.0),
        on_event=lambda kind, message: events.append((kind, message)),
    )
    return controller, runner, events


def _result(outcome: RunOutcome, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _check(result: RunResult, label: str) -> CheckResult:
    cid, criterion = label.split("/", 1)
    outcome = next(o for o in result.contracts if o.contract.id == cid)
    assert outcome.verification is not None
    found = next(r for r in outcome.verification.criteria_results if r.criterion_id == criterion)
    assert found.check_result is not None
    return found.check_result


# -- replayed alone, before Triage ---------------------------------------------------------------------------


async def test_an_earlier_check_that_passes_when_replayed_alone_is_flaky_and_starts_no_repair(project: Path) -> None:
    new, earlier = _split(project)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}])
    # Replay 1 is the baseline (passes); 2 and 3 are attempt 1 and its second try (fail); 4 is the replay alone;
    # 5 is every check again, in order, which is what proves it.
    controller, runner, events = _run(project, agent, failing={2, 3})
    outcome = await controller.run(new, [earlier])

    assert runner.calls == 5
    assert outcome.terminal == "succeeded", outcome.reason
    # The success is not a clean one: the check that failed once is named where the run ends.
    assert any(DELETE in caveat and "flaky" in caveat for caveat in outcome.caveats), outcome.caveats
    assert len(agent.prompts) == 1 and len(outcome.attempts) == 1  # no Triage, no Diagnoser, no repair turn
    first = _result(outcome, 1)
    assert first.decision.outcome == "pass" and first.decision.regressions == {}
    held = _check(first, DELETE)
    assert held.passed and held.flaky and "HTTP 500" in held.first_failure  # marked flaky, with what it saw first
    assert first.decision.flaky == [DELETE]  # and the attempt's decision names it (#216)
    said = [message for _kind, message in events if "replayed alone" in message]
    assert said and DELETE in said[0] and "flaky" in said[0]


async def test_an_earlier_check_that_passes_alone_but_fails_with_the_others_is_not_flaky(project: Path) -> None:
    """A lone replay leaves out what this change may break it with (the new checks' data, the server's state): it
    proves nothing by itself. A check that passes alone and fails again when every check runs goes to a repair."""
    new, earlier = _split(project)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}, {"app.js": GOOD_JS + "\n// repaired\n"}])
    controller, runner, events = _run(project, agent, failing={2, 3, 5})
    outcome = await controller.run(new, [earlier])

    first = _result(outcome, 1)
    assert first.decision.outcome == "fail" and first.decision.regressions == {DELETE: 1}
    assert not _check(first, DELETE).flaky
    assert len(agent.prompts) == 2 and DELETE in agent.prompts[1]  # the repair is asked for
    assert not [message for _kind, message in events if "flaky" in message]


async def test_an_earlier_check_that_fails_again_alone_goes_to_triage_as_before(project: Path) -> None:
    new, earlier = _split(project)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}, {"app.js": GOOD_JS + "\n// repaired\n"}])
    controller, runner, events = _run(project, agent, failing={2, 3, 4})
    outcome = await controller.run(new, [earlier])

    first = _result(outcome, 1)
    assert first.decision.outcome == "fail" and first.decision.regressions == {DELETE: 1}
    assert not _check(first, DELETE).flaky
    assert len(agent.prompts) == 2 and DELETE in agent.prompts[1]  # the repair is asked for, as before
    assert outcome.terminal == "succeeded", outcome.reason
    assert not [message for _kind, message in events if "flaky" in message]


async def test_a_check_that_passes_after_a_turn_that_changed_no_file_is_flaky_and_the_summary_says_so(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new, earlier = _split(project)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}, {}])  # the repair changes nothing
    controller, _runner, events = _run(project, agent, failing={2, 3, 4})
    outcome = await controller.run(new, [earlier])

    assert outcome.terminal == "succeeded", outcome.reason
    assert [a.outcome for a in outcome.attempts] == ["fail", "pass"] and outcome.attempts[1].changed_files == []
    second = _result(outcome, 2)
    held = _check(second, DELETE)
    assert held.passed and held.flaky and "attempt 1" in held.first_failure
    assert second.decision.outcome == "pass" and second.decision.flaky == [DELETE]  # the decision names it (#216)
    said = [message for _kind, message in events if "changed no file" in message]
    assert said and DELETE in said[0] and "flaky" in said[0]

    monkeypatch.setattr(term, "_encodable", lambda char: True)
    out = io.StringIO()
    run_cli._render(term.plain_console(out), outcome)
    row = next(line for line in out.getvalue().splitlines() if "Attempts" in line)
    assert "attempt 2 kept" in row and "attempt 2 changed no file" in row and "attempt 1's" in row


# -- the dev server is restarted first when its log shows a server error ----------------------------------------


async def test_the_dev_server_is_restarted_only_when_its_log_shows_a_server_error_since_the_checks_began(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "server.log"
    log.write_text("GET /api/tasks 500 in 12ms\n", encoding="utf-8")  # before the checks began: not counted
    since = log.stat().st_size
    asked: list[bool] = []

    async def replay(_ctx: Any, _state: Any, _result: Any, failed: Any, so_far: Any, *, restart: bool, why: str) -> Any:
        assert list(failed) == [DELETE] and why == "A check that passed before this change fails"
        asked.append(restart)
        return so_far

    monkeypatch.setattr(replays, "_replay_failing", replay)
    lost = CheckResult(criterion_id=DELETE_ID, passed=False, outcomes=[ExpectationOutcome(description="gone", passed=False, actual="still there")])
    row = CriterionResult(criterion_id=DELETE_ID, description="d", passed=False, method="assertion", check_result=lost)
    monkeypatch.setattr(replays, "_failing_now", lambda *_: {DELETE: row})
    monkeypatch.setattr(replays, "_failure_keys", lambda _result: set())
    ctx: Any = SimpleNamespace(contract=SimpleNamespace(id=NEW), run=SimpleNamespace(server_log=log))

    for line in ("", "GET /api/tasks 200 in 4ms\n", "TypeError: fetch failed\n    at miniflare\n"):
        with log.open("a", encoding="utf-8") as f:
            f.write(line)
        await replays._replay_before_repair(ctx, {"n": 1}, None, since)  # type: ignore[arg-type]
    assert asked == [False, False, True]


@pytest.mark.parametrize(
    "line",
    ["GET /api/tasks 500 in 12ms", "POST /login 502", "Internal Server Error", "TypeError: fetch failed", "Unhandled rejection: boom", "Error: connect ECONNREFUSED"],
)
def test_what_counts_as_a_server_error_in_the_log(line: str) -> None:
    assert replays._server_error(line)


@pytest.mark.parametrize("line", ["GET /api/tasks 200 in 4ms", "ready in 512 ms", "compiled /app in 503ms", "  VITE v5.0.0  ready"])
def test_what_does_not_count_as_a_server_error(line: str) -> None:
    assert not replays._server_error(line)
