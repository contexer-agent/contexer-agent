"""A repair where it is cheapest, in a run (issue 241, step 5).

Every coding turn's first model call is kept with the attempt, and from the counts the run decides whether the
next repair continues the session or starts a fresh one. The rule itself is tested in ``test_session_cost.py``;
here a scripted coding agent reports its calls and the run is watched from outside.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.agents.base import AgentTurn, Progress, TokenCounts, tell
from contexer.controller import RunOutcome, RunSettings
from contexer.crew import session_cost
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from tests.fakes import AgentScript, submit
from tests.loop_helpers import COUNT_BUG_JS, GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio


def _call(fresh: int, read: int, output: int) -> TokenCounts:
    return TokenCounts(input=fresh, cache_read=read, output=output, calls=1)


# A first request of 26k, as measured for OpenCode 1.4.3 on 2026-12-09, then calls that read it from the cache.
FIRST = _call(26_000, 0, 100)
SMALL = [FIRST, _call(1_000, 26_100, 200)]  # the session ends 1.3k past its first request
LARGE = [FIRST, _call(2_000, 54_000, 500)]  # 30.5k past it: more than the request, less than three times it
OUTGROWN = [FIRST, _call(2_000, 120_000, 500)]  # 96.5k past it
REPAIR = [_call(2_000, 27_300, 100)]


class _Counted(RecordingAgent):
    """Reports the counts so far after each model call, as the adapters do, and the turn's total at its end."""

    model = "azure/DeepSeek-V4.1-Flash-1017"

    def __init__(self, turns: list[dict[str, str | None]], calls: list[list[TokenCounts]]) -> None:
        super().__init__(turns)
        self.calls = list(calls)

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        so_far = TokenCounts(calls=0)
        for call in self.calls.pop(0):
            so_far = so_far.plus(call)
            tell(kwargs["on_progress"], Progress("usage", tokens=so_far.total, usage=so_far))
        turn: AgentTurn = await super().run_turn(workdir, prompt, **kwargs)
        return turn.model_copy(update={"tokens": so_far.total, "usage": so_far})


class _Run:
    def __init__(self, tmp_path: Path, first_turn: list[TokenCounts], **kwargs: Any) -> None:
        self.project = copy_todo(tmp_path)
        self.agent = _Counted([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}], [first_turn, REPAIR])
        self.seen: list[RunEvent] = []
        self.words: list[tuple[str, str]] = []
        self.controller = GraphController(
            self.project, self.agent, RunSettings(max_repair_rounds=2, review=False, plan=False), runner=fast_runner(),
            on_detail=self.seen.append, on_event=lambda kind, message: self.words.append((kind, message)), **kwargs,
        )  # fmt: skip

    async def run(self) -> RunOutcome:
        outcome = await self.controller.run(contract(self.project))
        assert outcome.terminal == "succeeded", outcome.reason
        return outcome

    def strategy(self) -> list[str]:
        return [message for kind, message in self.words if kind == "strategy"]


async def test_a_turns_first_call_is_kept_with_the_attempt_the_trace_and_run_json(tmp_path: Path) -> None:
    run = _Run(tmp_path, SMALL)
    outcome = await run.run()

    first, repair = outcome.attempts
    assert first.agent.first_call == FIRST and first.agent.last_call == SMALL[1]
    assert repair.agent.first_call == REPAIR[0]  # what the repair read from the cache: 27.3k of 29.3k
    # How long the session had waited when the repair began: the figure the cache's lifetime is measured against.
    assert first.idle_seconds is None and repair.idle_seconds is not None and 0 <= repair.idle_seconds < 600

    folder = run.project / ".contexer" / "runs" / outcome.run_id
    kept = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert kept["attempts"][1]["agent"]["first_call"] == {"input": 2_000, "cache_read": 27_300, "cache_write": 0, "output": 100, "calls": 1}
    assert kept["attempts"][1]["idle_seconds"] == repair.idle_seconds

    done = [e.data for e in run.seen if e.kind == "agent-done"]
    assert done[0]["first_call"] == FIRST.model_dump() and done[0]["idle_seconds"] is None
    assert done[1]["first_call"] == REPAIR[0].model_dump() and done[1]["idle_seconds"] == repair.idle_seconds
    trace = [json.loads(line) for line in (folder / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [line["first_call"]["cache_read"] for line in trace if line["event"] == "agent-done"] == [0, 27_300]


async def test_a_small_history_on_a_warm_cache_continues_the_session_and_says_why(tmp_path: Path) -> None:
    run = _Run(tmp_path, SMALL)
    outcome = await run.run()

    assert run.agent.sessions == [None, "scripted-1"] and not outcome.attempts[1].fresh_session
    assert "Acceptance checks" not in run.agent.prompts[1]  # the session has the job already
    [said] = [line for line in run.strategy() if line.startswith("Continuing the session")]
    assert "1.3k" in said and "26.0k" in said
    chosen = next(e for e in run.seen if e.kind == "strategy" and e.message == said)
    assert chosen.data["session"] == "continue" and chosen.data["fixed"] == 26_000 and chosen.data["history"] == 1_300


async def test_a_history_that_outgrew_the_fixed_cost_starts_a_fresh_session_and_says_why(tmp_path: Path) -> None:
    run = _Run(tmp_path, OUTGROWN)
    outcome = await run.run()

    assert run.agent.sessions == [None, None] and outcome.attempts[1].fresh_session
    assert "Acceptance checks" in run.agent.prompts[1]  # a fresh session needs the job
    assert (outcome.triage[0].move, outcome.triage[0].source) == ("fresh_approach", "rules")
    [said] = [line for line in run.strategy() if "fresh session" in line]
    assert "96.5k" in said and "26.0k" in said and said == outcome.triage[0].reason


@pytest.mark.parametrize(("lifetime", "sessions"), [(0.0, [None, None]), (300.0, [None, "scripted-1"])])
async def test_a_large_history_starts_fresh_only_once_the_cache_has_gone_cold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lifetime: float, sessions: list[str | None]
) -> None:
    monkeypatch.setattr(session_cost, "CACHE_LIFETIME_SECONDS", lifetime)
    run = _Run(tmp_path, LARGE)
    await run.run()
    assert run.agent.sessions == sessions


async def test_a_model_cannot_bring_back_the_session_the_rule_took_away(tmp_path: Path) -> None:
    model = AgentScript(triage=[submit(move="repair_same_session", reason="It remembers what it tried.")])
    run = _Run(tmp_path, OUTGROWN, model=model)
    outcome = await run.run()

    assert run.agent.sessions == [None, None]
    assert "not allowed now" in outcome.triage[0].rejected and outcome.triage[0].source == "rules"


async def test_an_agent_that_reports_no_calls_is_repaired_as_before(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    agent = RecordingAgent([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}])
    words: list[tuple[str, str]] = []
    outcome = await GraphController(
        project, agent, RunSettings(max_repair_rounds=2, review=False, plan=False), runner=fast_runner(),
        on_event=lambda kind, message: words.append((kind, message)),
    ).run(contract(project))  # fmt: skip

    assert outcome.terminal == "succeeded" and agent.sessions == [None, "scripted-1"]
    assert outcome.attempts[0].agent.first_call is None
    assert not [message for kind, message in words if kind == "strategy" and "session" in message]
