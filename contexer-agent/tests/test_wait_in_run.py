"""``loop_helpers.wait_in_run``: a test that waits for a point in a run says what the run did when it does not come.

A wait of a resume test failed once on a loaded machine and never again, and what was kept of it did not say how far
the run had come. No browser here: a run is a folder with its ``trace.jsonl``, and once a real run that ends at once.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController
from tests.loop_helpers import contract, copy_todo, wait_in_run

pytestmark = pytest.mark.anyio

PROVING = {"event": "phase", "at": 1.02, "message": "Attempt 1: proving 7 checks in Chromium", "n": 1}


def _trace(project: Path, *events: dict[str, Any], run: str = "20261225-120000-aaaa") -> Path:
    """What a run leaves of itself while it works."""
    folder = project / ".contexer" / "runs" / run
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "trace.jsonl"
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return path


async def _hangs() -> None:
    await asyncio.sleep(3600)


async def _wait(project: Path, run: Callable[[], Awaitable[Any]], timeout: float = 0.05) -> None:
    async def running() -> Any:
        return await run()

    task = asyncio.create_task(running())
    try:
        await wait_in_run(asyncio.Event(), task, project, timeout)
    finally:
        task.cancel()


async def test_when_time_runs_out_it_says_what_the_run_had_done_and_when(tmp_path: Path) -> None:
    _trace(tmp_path, {"event": "attempt-start", "at": 0.57, "n": 1}, PROVING)
    with pytest.raises(TimeoutError) as caught:
        await _wait(tmp_path, _hangs)
    said = str(caught.value)
    assert "0.05 s" in said and "still going" in said
    assert "0.57 s attempt-start" in said and "1.02 s phase: Attempt 1: proving 7 checks in Chromium" in said


async def test_a_run_that_ended_first_says_how_it_ended_and_what_it_had_done(tmp_path: Path) -> None:
    _trace(tmp_path, PROVING)

    async def ends() -> RunOutcome:
        return RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="needs_human", reason="A port is taken.")

    with pytest.raises(AssertionError) as caught:
        await _wait(tmp_path, ends, timeout=30)
    said = str(caught.value)
    assert "ended before" in said and "needs_human" in said and "A port is taken." in said
    assert "proving 7 checks in Chromium" in said


async def test_the_error_a_run_ended_with_stays_that_error_and_says_what_was_done(tmp_path: Path) -> None:
    """Itself, not one of the helper's: with ``--no-browser`` it is the skip of the browser the run asked for."""
    _trace(tmp_path, PROVING)

    async def breaks() -> None:
        raise PermissionError("checkpoint.sqlite is in use")

    with pytest.raises(PermissionError, match="in use") as caught:
        await _wait(tmp_path, breaks, timeout=30)
    assert "proving 7 checks in Chromium" in "\n".join(caught.value.__notes__)


async def test_a_run_that_wrote_nothing_yet_is_said_to_have_written_nothing(tmp_path: Path) -> None:
    with pytest.raises(TimeoutError, match="no event"):
        await _wait(tmp_path, _hangs)


async def test_a_line_that_is_half_written_does_not_hide_the_ones_before_it(tmp_path: Path) -> None:
    path = _trace(tmp_path, PROVING)
    with path.open("a", encoding="utf-8") as trace:
        trace.write('{"event": "verd')
    with pytest.raises(TimeoutError, match="proving 7 checks in Chromium"):
        await _wait(tmp_path, _hangs)


async def test_only_the_last_events_of_a_long_run_are_named(tmp_path: Path) -> None:
    _trace(tmp_path, *({"event": "agent", "at": float(n), "message": f"step {n}."} for n in range(100)))
    with pytest.raises(TimeoutError) as caught:
        await _wait(tmp_path, _hangs)
    said = str(caught.value)
    assert "step 99." in said and "step 0." not in said and len(said) < 3000


async def test_a_point_that_is_reached_ends_the_wait_whatever_became_of_the_run(tmp_path: Path) -> None:
    reached = asyncio.Event()

    async def reaches_and_ends() -> None:
        reached.set()

    run = asyncio.create_task(reaches_and_ends())
    await run
    await wait_in_run(reached, run, tmp_path, 0.05)


async def test_the_events_of_a_real_run_are_the_ones_that_are_named(tmp_path: Path) -> None:
    """The trace above is written by hand; this one by the engine. No browser: the agent gives up in its first turn."""

    class GivesUp(ScriptedAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
            return AgentTurn(status="failed", error="no credit left")

    project = copy_todo(tmp_path)
    run = asyncio.create_task(GraphController(project, GivesUp([]), RunSettings()).run(contract(project)))
    with pytest.raises(AssertionError) as caught:
        await wait_in_run(asyncio.Event(), run, project)
    said = str(caught.value)
    assert "agent_error" in said and "no credit left" in said
    assert " s phase: Attempt 1: implementing with scripted" in said
