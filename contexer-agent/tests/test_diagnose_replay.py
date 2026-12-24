"""A cause the Diagnoser did not find in the code is not handed to a coding agent as one (issue 250).

The one real diagnosis on record (2026-12-04) was right: a check failed on a 500 and the Diagnoser wrote "I
could not find a cause in the code". The run printed that under "Likely cause", "Restart the dev server" under
"Suggested change" for a coding agent that may not, and paid for a turn that changed no file. The next replay
passed.

Now the brief says where the cause is (`found`). On `not_in_code` the app is restarted and the failing checks
are replayed once, alone and then with every check, before a coding turn is paid for. When they pass no turn is
spent and the run says so; when they still fail the repair prompt carries what the browser saw and the files
that were read, and no cause. A fresh session is told what the earlier leads were.

The coding agent and the models are scripted; the snapshots, the app, the browser and the checks are real.
Which replays of one check fail is scripted in the runner.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contexer.appserver import RunningApp
from contexer.appserver.devserver import DevServerError
from contexer.controller import RunOutcome, RunSettings
from contexer.gate.models import RunResult
from contexer.graph import GraphController, replays
from contexer.graph.facts import _failures, _passing
from contexer.graph.routing import EDGES, TARGETS
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult
from tests.fakes import AgentScript, StandInServer, calls, submit
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner
from tests.test_repair_prompt import _refuted, run_result

pytestmark = pytest.mark.anyio

COMPLETE_ID = "complete-decrements"
COMPLETE = f"{CONTRACT_ID}/{COMPLETE_ID}"
BUILT = {"app.js": GOOD_JS + "\n// built\n"}
# What a steered or simply mistaken Diagnoser hands in with a cause it did not find in the code.
NOT_IN_CODE = submit(
    evidence=[{"file": "app.js", "line": 33, "quote": "const left = tasks.filter((t) => !t.done).length;"}],
    found="not_in_code",
    cause="I could not find a cause in the code. The dev server's fetch failed.",
    files=["index.html"],
    instruction="Restart the dev server with npm run dev.",
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


class _Unsteady(type(fast_runner())):  # type: ignore[misc]
    """The fast runner, except that the replays of one check numbered in ``failing`` fail as a 500 from the server would."""

    failing: set[int] = set()
    calls = 0

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
        if criterion_id == COMPLETE_ID:
            type(self).calls += 1
            if type(self).calls in type(self).failing:
                lost = ExpectationOutcome(description="no failed requests to the app", passed=False, actual="1 failed request")
                return CheckResult(criterion_id=criterion_id, passed=False, outcomes=[lost], network_errors=["GET /api/tasks 500"])
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)


def _run(project: Path, agent: Any, failing: set[int], model: Any, rounds: int = 2) -> tuple[GraphController, type[_Unsteady], list[tuple[str, str]]]:
    runner = type("_Runner", (_Unsteady,), {"failing": failing, "calls": 0})
    events: list[tuple[str, str]] = []
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=rounds),
        runner=runner(action_timeout=1.5, expect_timeout=1.0),
        model=model,
        on_event=lambda kind, message: events.append((kind, message)),
    )
    return controller, runner, events


def _result(outcome: RunOutcome, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _check(result: RunResult, check_id: str) -> CheckResult:
    [found] = [r for o in result.contracts for r in (o.verification.criteria_results if o.verification else []) if r.criterion_id == check_id]
    assert found.check_result is not None
    return found.check_result


# -- not in the code: replayed before a turn is paid for -------------------------------------------------------


async def test_a_cause_that_is_not_in_the_code_and_a_replay_that_passes_spend_no_coding_turn(project: Path) -> None:
    model = AgentScript(diagnoser=[calls(("read_file", {"path": "app.js"})), NOT_IN_CODE])
    agent = RecordingAgent([BUILT])
    # Replays 1 and 2 are attempt 1 and its second try (fail); 3 is the replay alone; 4 is every check again.
    controller, runner, events = _run(project, agent, {1, 2}, model)
    outcome = await controller.run(contract(project))

    assert runner.calls == 4
    assert outcome.terminal == "succeeded", outcome.reason
    assert len(agent.prompts) == 1 and len(outcome.attempts) == 1  # no repair turn was paid for
    assert outcome.attempts[0].outcome == "pass" and outcome.attempts[0].refuted == 0  # the attempt is scored on what stands
    first = _result(outcome, 1)
    held = _check(first, COMPLETE_ID)
    assert first.decision.outcome == "pass" and first.decision.flaky == [COMPLETE]
    assert held.passed and held.flaky and "1 failed request" in held.first_failure  # with what it saw when it failed
    # The pass is not a clean one, and the run says so where it ends and where it happened.
    assert any(COMPLETE in caveat and "flaky" in caveat for caveat in outcome.caveats), outcome.caveats
    said = [message for kind, message in events if kind == "strategy" and "no coding turn" in message.lower()]
    assert len(said) == 1 and COMPLETE in said[0] and "replayed" in said[0]
    assert {usage.agent for usage in outcome.agents} >= {"diagnoser"}  # what the reading cost is still counted
    # The Diagnoser was shown what code had: the failed request, and the checks that pass.
    task = str(model.seen["diagnoser"][0][1].content)
    assert "failed request: GET /api/tasks 500" in task
    assert f"{CONTRACT_ID}/loads-clean" in task[task.index("## Checks that pass now") :]


async def test_when_the_replay_still_fails_the_prompt_carries_the_facts_and_the_files_read_and_no_cause(project: Path) -> None:
    model = AgentScript(diagnoser=[calls(("read_file", {"path": "app.js"})), NOT_IN_CODE])
    agent = RecordingAgent([BUILT, {"app.js": GOOD_JS + "\n// repaired\n"}])
    controller, runner, events = _run(project, agent, {1, 2, 3}, model)  # 3 is the replay alone: it fails again
    outcome = await controller.run(contract(project))

    assert runner.calls == 4 and outcome.terminal == "succeeded", outcome.reason  # 4 is attempt 2
    assert len(agent.prompts) == 2
    prompt = agent.prompts[1]
    assert COMPLETE in prompt and "request: GET /api/tasks 500" in prompt  # what the browser saw
    assert "found no cause" in prompt and "`app.js`" in prompt and "`index.html`" in prompt  # the files that were read
    assert "replayed" in prompt and "still fail" in prompt
    for absent in ("Likely cause", "Suggested change", "Restart the dev server", "npm run dev", "I could not find", "fetch failed"):
        assert absent not in prompt, absent
    assert not _check(_result(outcome, 1), COMPLETE_ID).flaky and _result(outcome, 1).decision.outcome == "fail"
    said = [message for kind, message in events if kind == "strategy" and "still fail" in message]
    assert len(said) == 1 and COMPLETE in said[0]


async def test_a_check_that_passes_alone_and_fails_with_the_others_still_goes_to_a_repair(project: Path) -> None:
    """A lone pass proves nothing by itself, as for an earlier check (REL-20): what counts is every check, in order."""
    model = AgentScript(diagnoser=[NOT_IN_CODE])
    agent = RecordingAgent([BUILT, {"app.js": GOOD_JS + "\n// repaired\n"}])
    controller, runner, _events = _run(project, agent, {1, 2, 4}, model)  # 3 alone passes, 4 with every check fails
    outcome = await controller.run(contract(project))

    assert runner.calls == 5 and len(agent.prompts) == 2
    first = _result(outcome, 1)
    assert first.decision.outcome == "fail" and not _check(first, COMPLETE_ID).flaky
    assert "Likely cause" not in agent.prompts[1] and "failed again with the other checks" in agent.prompts[1]


async def test_a_diagnoser_that_always_says_not_in_the_code_cannot_pass_a_run_or_stop_its_repairs(project: Path) -> None:
    """Assume the model is compromised: its `not_in_code` buys one replay of a failure, and the verdict stays the checks'."""
    model = AgentScript(diagnoser=[NOT_IN_CODE, NOT_IN_CODE, NOT_IN_CODE])
    agent = RecordingAgent([BUILT, {"app.js": GOOD_JS + "\n// two\n"}, {"app.js": GOOD_JS + "\n// three\n"}])
    controller, runner, _events = _run(project, agent, set(range(1, 40)), model)
    outcome = await controller.run(contract(project))

    assert outcome.terminal == "failed_checks" and len(agent.prompts) == 3  # every repair round was used
    assert runner.calls == 7  # two for each attempt, and one replay: attempt 2 fails as that replay did


async def test_a_cause_in_the_code_or_an_unknown_one_starts_no_replay(project: Path) -> None:
    answers = [submit(found="code", cause="The count is wrong.", instruction="Fix the count."), submit(found="unknown", files=["app.js"])]
    for number, answer in enumerate(answers):
        target = copy_todo(project.parent, name=f"todo-{number}")
        agent = RecordingAgent([BUILT, {"app.js": GOOD_JS + "\n// repaired\n"}])
        controller, runner, events = _run(target, agent, {1, 2}, AgentScript(diagnoser=[answer]))
        outcome = await controller.run(contract(target))

        assert runner.calls == 3 and len(agent.prompts) == 2 and outcome.terminal == "succeeded"
        assert not [message for _kind, message in events if "replayed" in message]


# -- the restart ---------------------------------------------------------------------------------------------


class _Server(StandInServer):
    """One whose first ``fails`` restarts do not work."""

    def __init__(self, fails: int = 0, quick: bool = False) -> None:
        super().__init__("port 5173 is taken")
        self.fails, self.quick = fails, quick

    def restart(self, install: bool = True) -> str:
        if self.restarts >= self.fails:
            self.problem = ""
        try:
            return super().restart(install)
        except DevServerError as exc:
            exc.quick = self.quick
            raise


async def test_only_a_server_contexer_started_is_restarted_and_a_failed_restart_means_no_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    replayed: list[set[str]] = []

    async def replay(_ctx: Any, _n: int, labels: set[str]) -> dict[str, Any]:
        replayed.append(labels)
        return {}

    monkeypatch.setattr(replays, "_replay_only", replay)
    monkeypatch.setattr(replays, "_put_rows", lambda *_: None)
    monkeypatch.setattr(replays, "_failing_now", lambda *_: {})
    row = CriterionResult(criterion_id=COMPLETE_ID, description="d", passed=False, method="assertion", check_result=_refuted(COMPLETE_ID))
    result, so_far = run_result({COMPLETE_ID: _refuted(COMPLETE_ID)}), {"n": 1, "said": "", "checks": [], "again": [], "left": []}

    approved = contract(copy_todo(tmp_path))

    async def ask(app: RunningApp) -> tuple[Any, dict[str, Any]]:
        said.clear()
        replayed.clear()
        ctx: Any = SimpleNamespace(
            app=app,
            app_is_new=True,
            contract=approved,
            others=[],
            run=SimpleNamespace(server_log=tmp_path / "server.log"),
            event=lambda _kind, message, **_: said.append(message),
        )
        return ctx, await replays._replay_failing(ctx, {"n": 1}, result, {COMPLETE: row}, so_far, restart=True, why="Why")

    server: Any = _Server()
    ctx, came = await ask(RunningApp(url="http://127.0.0.1:5173", kind="dev", server=server))
    assert server.restarts == 1 and ctx.app.url == "http://127.0.0.1:5999" and replayed == [{COMPLETE}] and came["checks"] == [COMPLETE]
    # A static site and an app at --url are someone else's to restart: the checks are replayed on it as it runs.
    await ask(RunningApp(url="x", kind="static"))
    assert replayed == [{COMPLETE}] and not any("estart" in message for message in said)
    # A server that does not come back is not replayed on: the next replay, or the next attempt, starts it first.
    gone: Any = _Server(fails=1)
    ctx, came = await ask(RunningApp(url="x", kind="dev", server=gone))
    assert gone.restarts == 1 and "port 5173 is taken" in said[-1]  # a wait that ran out would run out again
    assert replayed == [] and came == so_far and not ctx.app_is_new and not replays._app_answers(ctx)
    # One that failed at once, on a port the old process still held, is tried once more, as every restart of a run is.
    held: Any = _Server(fails=1, quick=True)
    ctx, _came = await ask(RunningApp(url="x", kind="dev", server=held))
    assert held.restarts == 2 and replayed == [{COMPLETE}] and ctx.app_is_new


# -- the edge, and what the nodes read from a result ------------------------------------------------------------


def test_a_replay_that_changed_what_fails_leads_to_the_score_and_anything_else_to_the_coding_turn() -> None:
    assert set(TARGETS["diagnose"]) == {"coder_turn", "score", "finalize"}
    assert EDGES["diagnose"]({"n": 2, "score_again": 2}) == "score"  # type: ignore[typeddict-item]
    assert EDGES["diagnose"]({"n": 3, "score_again": 2}) == "coder_turn"  # type: ignore[typeddict-item]
    assert EDGES["diagnose"]({"n": 2, "score_again": None}) == "coder_turn"  # type: ignore[typeddict-item]
    assert EDGES["diagnose"]({"n": 2, "score_again": 2, "terminal": "cancelled"}) == "finalize"  # type: ignore[typeddict-item]


def test_a_failure_is_named_as_the_run_names_it_with_the_attempt_that_broke_it_and_the_passing_checks_too() -> None:
    result = run_result({COMPLETE_ID: _refuted(COMPLETE_ID), "loads-clean": _refuted("loads-clean")})
    result.decision.regressions = {COMPLETE: 2}  # an approved behaviour that passed before the change

    broken, new_work = _failures(result)

    assert (broken.label, broken.broken_in) == (COMPLETE, 2) and (new_work.label, new_work.broken_in) == (f"{CONTRACT_ID}/loads-clean", None)
    assert _passing(result) == [f"{CONTRACT_ID}/{name}" for name in ("add-shows-task", "add-clears-input", "empty-not-added", "count-tracks-adds", "delete-removes-right-task")]


# -- a fresh session is told what was tried ----------------------------------------------------------------------


async def test_a_fresh_sessions_repair_prompt_lists_the_earlier_leads_and_what_came_of_them(project: Path) -> None:
    leads = ["remaining() counts every task, including the completed ones.", "render() never calls remaining() after a task is completed."]
    model = AgentScript(
        triage=[submit(move="repair_same_session", reason="A first failure."), submit(move="fresh_approach", reason="The first idea was a dead end.")],
        diagnoser=[submit(cause=cause, files=["app.js"], instruction=f"Fix number {n}.") for n, cause in enumerate(leads, 1)],
    )
    agent = RecordingAgent([{"app.js": COUNT_BUG_JS}, {"app.js": COUNT_BUG_JS + "\n// try\n"}, {"app.js": GOOD_JS}])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=3), runner=fast_runner(), model=model).run(contract(project))

    assert outcome.terminal == "succeeded", outcome.reason
    continued, fresh = agent.prompts[1], agent.prompts[2]
    assert "The lead after attempt" not in continued  # the session that made attempt 1 remembers it
    assert "Acceptance checks" in fresh  # a fresh session: the job again
    told = fresh[fresh.index("Earlier attempts did not pass") : fresh.index("Here is what Contexer observed")]
    assert "The lead after attempt 1" in told and leads[0] in told and "Fix number 1." in told
    assert "Attempt 2 changed: app.js" in told and f"Still failing: {COMPLETE}" in told
    assert '<untrusted source="earlier-lead">' in told  # a model wrote it: it comes back as data
    assert leads[1] not in told and leads[1] in fresh[fresh.index("A lead from reading the code") :]  # the new lead is the lead
