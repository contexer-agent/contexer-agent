"""The Planner and the Reviewer hand in at a token mark (#241).

Each step of an agent sends its whole conversation again. On a real repository (four recorded runs,
2026-12-02 and -03) the Planner used all 12 of its steps in three runs and 140k to 214k input tokens a
run; the Reviewer made 6 to 12 calls and used 88k to 196k. On a small app the Planner needs 3 calls
and 8k. The step cap alone did not make them converge. The mark does what the Prover's does
(``crew/proofs.py: PROVER_HAND_IN_TOKENS``): past it, the next call is the one for the answer.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from contexer.contract import ContractStore
from contexer.crew.planner import PLANNER_HAND_IN_TOKENS, plan_task
from contexer.crew.reviewer import REVIEWER_HAND_IN_TOKENS, review
from contexer.crew.transcript import read_transcript
from tests.fakes import ScriptedChatModel, calls, submit

pytestmark = pytest.mark.anyio

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo" / "app"
# What was measured: the small run, and the least and the most a run on the real repository used.
SMALL_RUN_TOKENS = 8_000
PLANNER_LARGE = (140_000, 214_000)
REVIEWER_LARGE = (88_000, 196_000)
LARGEST_CALL = 29_000
DIFF = "\n".join(
    ["diff --git a/app.js b/app.js", "--- a/app.js", "+++ b/app.js", "@@ -2,1 +2,1 @@", "-  return open.length;", "+  return tasks.length;", ""]
)


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "todo"
    shutil.copytree(FIXTURE, project, ignore=shutil.ignore_patterns("runs"))
    return project


def _reads(count: int, tokens: int) -> list[AIMessage]:
    """``count`` replies that each read something else, each call carrying ``tokens``."""
    return [calls(("read_file", {"path": "app.js", "start": 1 + n}), tokens=(tokens - 100, 100)) for n in range(count)]


def _last_steps(run_dir: Path, agent: str) -> list[dict[str, Any]]:
    return [line for line in read_transcript(run_dir / "agents" / f"{agent}.jsonl") if line["event"] == "last_step"]


def _told(messages: list[Any]) -> bool:
    return any(isinstance(m, HumanMessage) and "last step" in str(m.content) for m in messages)


def test_the_marks_leave_a_small_run_alone_and_end_a_large_one_at_about_half() -> None:
    for mark, (least, most) in ((PLANNER_HAND_IN_TOKENS, PLANNER_LARGE), (REVIEWER_HAND_IN_TOKENS, REVIEWER_LARGE)):
        assert mark >= 5 * SMALL_RUN_TOKENS  # the small run is nowhere near it
        # The call that passes the mark, then one more for the answer: with the largest call measured, the
        # most a run can use is the mark and two of those. That is about half of the dearest run, at the worst.
        assert mark + 2 * LARGEST_CALL <= 0.65 * most
        assert mark < least  # and the cheapest of the large runs would have met it too


async def test_a_planner_past_its_token_mark_is_given_its_last_step(tmp_path: Path) -> None:
    project = _project(tmp_path)
    contract = ContractStore(project).load("todo-basics")
    per_call = PLANNER_HAND_IN_TOKENS // 3 + 1_000  # three calls pass the mark
    model = ScriptedChatModel(*_reads(3, per_call), submit(change=["app.js"]), *_reads(6, per_call))

    result = await plan_task(contract, model, project, run_dir=tmp_path / "run")

    assert result.status == "ok" and result.brief is not None and result.brief.change == ["app.js"]
    assert result.steps == 4  # of 12: the step cap was far away
    assert model.offered[:3] == [["read_file", "grep", "submit"]] * 3 and model.offered[3] == ["submit"]
    assert not _told(model.seen[2]) and _told(model.seen[3])
    [sent] = _last_steps(tmp_path / "run", "planner")
    assert sent["step"] == 4


async def test_a_planner_on_a_small_app_is_never_cut(tmp_path: Path) -> None:
    project = _project(tmp_path)
    contract = ContractStore(project).load("todo-basics")
    # The run that was measured: three calls, 8k tokens in all.
    model = ScriptedChatModel(*_reads(2, SMALL_RUN_TOKENS // 3), submit(change=["app.js"]))

    result = await plan_task(contract, model, project, run_dir=tmp_path / "run")

    assert result.status == "ok" and result.steps == 3
    assert model.offered == [["read_file", "grep", "submit"]] * 3
    assert not _last_steps(tmp_path / "run", "planner")


async def test_a_reviewer_past_its_token_mark_is_given_its_last_step(tmp_path: Path) -> None:
    project = _project(tmp_path)
    per_call = REVIEWER_HAND_IN_TOKENS // 3 + 1_000
    model = ScriptedChatModel(*_reads(3, per_call), submit(notes=[]), *_reads(6, per_call))

    result = await review(DIFF, project, model, run_project_commands=False, dependency_lookup=False, run_dir=tmp_path / "run")

    assert result.status == "ok" and result.steps == 4
    assert model.offered[3] == ["submit"] and "read_file" in model.offered[2]
    [sent] = _last_steps(tmp_path / "run", "reviewer")
    assert sent["step"] == 4


async def test_a_reviewer_of_a_small_change_is_never_cut(tmp_path: Path) -> None:
    project = _project(tmp_path)
    model = ScriptedChatModel(*_reads(2, SMALL_RUN_TOKENS // 3), submit(notes=[]))

    result = await review(DIFF, project, model, run_project_commands=False, dependency_lookup=False, run_dir=tmp_path / "run")

    assert result.status == "ok" and result.steps == 3
    assert all("read_file" in offered for offered in model.offered)
    assert not _last_steps(tmp_path / "run", "reviewer")
