"""Checks that were already failing before the change are not replayed in every attempt (COST-10).

A run on a real app (2026-12-04): two checks of an earlier contract failed at the baseline, for a reason the
change could not touch, and were replayed twice each in every attempt: 178 of the 290 s of check time and 16
of the 41 data resets. They cannot change the verdict.

A check that failed at the baseline is not replayed in the attempts. Its baseline verdict stands in for it
there, said as not replayed. It is replayed once, with no second try, on the attempt that is kept, so the
hand-over can still say whether the change happened to fix it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.gate.models import RunResult
from contexer.graph import GraphController
from tests.loop_helpers import BROKEN_JS, CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, RecordingAgent, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

NEW, EARLIER = "todo-new", "todo-earlier"
COUNT_ID = "complete-decrements"
COUNT = f"{EARLIER}/{COUNT_ID}"
DELETE = f"{EARLIER}/delete-removes-right-task"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _split(project: Path) -> tuple[Contract, Contract]:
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
    earlier = part(EARLIER, "Tasks can be completed and deleted", [COUNT_ID, "delete-removes-right-task"])
    return new, earlier


class _Counting(type(fast_runner())):  # type: ignore[misc]
    """The fast runner, noting each replay of the earlier count check and whether it may have a second try."""

    replays: list[bool] = []

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> Any:
        if criterion_id == COUNT_ID:
            type(self).replays.append(self.replay_failed)
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)


def _run(project: Path, agent: Any) -> tuple[GraphController, type[_Counting], list[str]]:
    runner = type("_Runner", (_Counting,), {"replays": []})
    events: list[str] = []
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=2),
        runner=runner(action_timeout=1.5, expect_timeout=1.0),
        on_event=lambda _kind, message: events.append(message),
    )
    return controller, runner, events


def _result(outcome: RunOutcome, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _evidence(result: RunResult, label: str) -> str:
    cid, criterion = label.split("/", 1)
    outcome = next(o for o in result.contracts if o.contract.id == cid)
    assert outcome.verification is not None
    return next(r.evidence for r in outcome.verification.criteria_results if r.criterion_id == criterion)


async def test_a_check_failing_at_the_baseline_runs_there_and_once_at_the_end_and_the_verdict_is_unchanged(project: Path) -> None:
    new, earlier = _split(project)
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")  # broken before the run began
    controller, runner, events = _run(project, RecordingAgent([{"app.js": BROKEN_JS}, {"app.js": COUNT_BUG_JS + "\n// done\n"}]))
    outcome = await controller.run(new, [earlier])

    assert outcome.terminal == "succeeded", outcome.reason
    assert [a.outcome for a in outcome.attempts] == ["fail", "pass"]
    # The baseline: a replay and its second try. The attempts: none. The kept attempt: one, with no second try.
    assert runner.replays == [True, True, False]

    first = _result(outcome, 1)
    assert first.decision.stale == [COUNT]  # still listed as already failing in the attempt it was not replayed in
    assert "not replayed" in _evidence(first, COUNT).lower()
    assert first.decision.regressions == {DELETE: 1}

    # The verdict and the "already failing" line are as they were.
    assert outcome.stale == [COUNT] and outcome.final is not None
    assert outcome.final.decision.outcome == "pass" and outcome.final.decision.verified == 3
    assert "1 earlier check was already failing before this change" in outcome.reason
    assert "not replayed" not in _evidence(outcome.final, COUNT).lower()  # at the end it was replayed
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["stale"] == [COUNT]
    assert any("replayed once on the attempt that is kept" in message and "still fail" in message for message in events)


async def test_a_check_the_change_happened_to_fix_is_proven_in_the_hand_over(project: Path) -> None:
    new, earlier = _split(project)
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
    controller, runner, events = _run(project, RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}]))
    outcome = await controller.run(new, [earlier])

    assert runner.replays == [True, True, False]
    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.stale == [] and outcome.final is not None and outcome.final.decision.verified == 4
    assert "already failing" not in outcome.reason
    assert any("replayed once on the attempt that is kept" in message and "now passing" in message for message in events)
