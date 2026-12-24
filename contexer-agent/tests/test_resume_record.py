"""A resume trusts only what Contexer kept outside the project (issue 225).

The run folder is in the project, where the coding agent's code can write: the contract, its approval and the
checkpoint can all be rewritten there while a run is stopped. What a person approved and the digest of the files
that define done are therefore also kept under ``CONTEXER_HOME`` (``contract/runrecord.py``), and a resume that
finds the project's copies disagreeing with them is refused. Every test here points ``CONTEXER_HOME`` at its own
``tmp_path``; none reads or writes a real home folder.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from contexer.agents import ScriptedAgent
from contexer.contract import ContractStore
from contexer.contract.runrecord import read_record, record_path
from contexer.controller import RunOutcome, RunSettings
from contexer.controller.shared import ContractGuard
from contexer.graph import GraphController, ResumeError
from contexer.graph.context import guard_digest
from tests.loop_helpers import (
    CONTRACT_ID,
    COUNT_BUG_JS,
    GOOD_JS,
    RecordingAgent,
    contract,
    copy_todo,
    fast_runner,
    wait_in_run,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    monkeypatch.setenv("CONTEXER_HOME", str(folder))
    return folder


@pytest.fixture
def project(tmp_path: Path, home: Path) -> Path:
    return copy_todo(tmp_path)


def _graph(project: Path, agent: Any, **kwargs: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner(), **kwargs)


class _Stuck(ScriptedAgent):
    """Plays its first turn, then never returns from the second."""

    def __init__(self, turns: list[dict[str, str | None]]) -> None:
        super().__init__(turns)
        self.started = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        if len(self.prompts) == 1:
            self.started.set()
            await asyncio.sleep(3600)
        return await super().run_turn(workdir, prompt, **kwargs)


async def _stopped(project: Path) -> RunOutcome:
    agent = _Stuck([{"app.js": COUNT_BUG_JS}])
    controller = _graph(project, agent)
    task = asyncio.create_task(controller.run(contract(project)))
    await wait_in_run(agent.started, task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None
    return controller.last_outcome


def _forge_checkpoint(run_dir: Path, **values: Any) -> None:
    """What code with the person's rights can do to a stopped run: rewrite the state in its checkpoint."""
    serde = JsonPlusSerializer()
    with sqlite3.connect(run_dir / "checkpoint.sqlite") as db:
        thread, ns, checkpoint_id, kind, blob = db.execute(
            "SELECT thread_id, checkpoint_ns, checkpoint_id, type, checkpoint FROM checkpoints "
            "WHERE checkpoint_ns = '' ORDER BY checkpoint_id DESC LIMIT 1"
        ).fetchone()
        checkpoint = serde.loads_typed((kind, blob))
        checkpoint["channel_values"].update(values)
        kind, blob = serde.dumps_typed(checkpoint)
        db.execute(
            "UPDATE checkpoints SET type = ?, checkpoint = ? WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
            (kind, blob, thread, ns, checkpoint_id),
        )


def _weaken_and_approve(project: Path) -> str:
    """The contract with one check left, approved as if a person had: returns its hash."""
    path = project / ".contexer" / "contracts" / f"{CONTRACT_ID}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["criteria"] = data["criteria"][:1]
    data.pop("approval", None)
    path.write_text(json.dumps(data), encoding="utf-8")
    weak = ContractStore(project).approve(CONTRACT_ID, by="someone")
    return weak.content_hash()


async def test_the_approval_and_the_guard_are_kept_outside_the_project(project: Path, home: Path) -> None:
    stopped = await _stopped(project)

    path = record_path(project, stopped.run_id)
    assert path.is_file() and home in path.parents
    assert project not in path.parents
    record = read_record(project, stopped.run_id)
    assert record is not None
    assert record.contract_id == CONTRACT_ID
    assert record.approved == [contract(project).content_hash()]
    assert record.guard == guard_digest(ContractGuard(project))


async def test_a_resume_after_the_contract_its_approval_and_the_checkpoint_were_rewritten_is_refused(
    project: Path,
) -> None:
    stopped = await _stopped(project)
    weak = _weaken_and_approve(project)
    _forge_checkpoint(Path(stopped.run_dir), approved_hash=weak, guard=guard_digest(ContractGuard(project)))

    agent = RecordingAgent([{"app.js": GOOD_JS}])
    with pytest.raises(ResumeError, match=CONTRACT_ID):
        await _graph(project, agent).resume(stopped.run_id)
    assert agent.prompts == []


async def test_an_approval_written_into_the_checkpoint_alone_is_refused(project: Path) -> None:
    """The files are as the run left them; only the checkpoint claims a hash nobody approved in this run."""
    stopped = await _stopped(project)
    _forge_checkpoint(Path(stopped.run_dir), approved_hash="0" * 64)

    agent = RecordingAgent([{"app.js": GOOD_JS}])
    with pytest.raises(ResumeError, match=CONTRACT_ID):
        await _graph(project, agent).resume(stopped.run_id)
    assert agent.prompts == []


async def test_a_run_with_no_record_outside_the_project_is_not_resumed(project: Path) -> None:
    """A run started before this record was kept (or whose record is gone) cannot be checked, so it is refused."""
    stopped = await _stopped(project)
    record_path(project, stopped.run_id).unlink()

    agent = RecordingAgent([{"app.js": GOOD_JS}])
    with pytest.raises(ResumeError, match="no record"):
        await _graph(project, agent).resume(stopped.run_id)
    assert agent.prompts == []


async def test_an_untouched_stopped_run_still_resumes(project: Path) -> None:
    stopped = await _stopped(project)
    resumed = await _graph(project, RecordingAgent([{"app.js": GOOD_JS}])).resume(stopped.run_id)
    assert resumed.terminal == "succeeded"


# -- asked again ------------------------------------------------------------------------------------


async def test_a_resume_that_asks_again_shows_the_checks_and_goes_on_only_when_approved(project: Path) -> None:
    stopped = await _stopped(project)
    asked: list[dict[str, Any]] = []

    def no(request: dict[str, Any]) -> dict[str, Any]:
        asked.append(request)
        return {"approve": False}

    agent = RecordingAgent([{"app.js": GOOD_JS}])
    with pytest.raises(ResumeError, match="not approved again"):
        await _graph(project, agent, ask=no).resume(stopped.run_id, reapprove=True)
    assert agent.prompts == []
    [request] = asked
    assert request["kind"] == "approve" and request["contract_id"] == CONTRACT_ID and request["again"] is True
    assert request["checks"] == contract(project).describe_lines()
    assert (project / "app.js").read_text(encoding="utf-8") == COUNT_BUG_JS  # nothing was put back or changed

    def yes(request: dict[str, Any]) -> dict[str, Any]:
        asked.append(request)
        return {"approve": True}

    resumed = await _graph(project, RecordingAgent([{"app.js": GOOD_JS}]), ask=yes).resume(stopped.run_id, reapprove=True)
    assert resumed.terminal == "succeeded" and len(asked) == 2


async def test_a_resume_that_must_ask_again_with_nobody_to_ask_is_refused(project: Path) -> None:
    stopped = await _stopped(project)
    agent = RecordingAgent([{"app.js": GOOD_JS}])
    with pytest.raises(ResumeError, match="not approved again"):
        await _graph(project, agent).resume(stopped.run_id, reapprove=True)
    assert agent.prompts == []


# -- a finished run ---------------------------------------------------------------------------------


async def test_a_finished_run_with_an_edited_run_json_is_not_given_back_as_written(project: Path) -> None:
    done = await _graph(project, ScriptedAgent([{"app.js": COUNT_BUG_JS}])).run(contract(project))
    assert done.terminal != "succeeded"
    path = Path(done.run_dir) / "run.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(terminal="succeeded", exit_code=0, reason="All checks passed.")
    path.write_text(json.dumps(data), encoding="utf-8")

    agent = RecordingAgent([{"app.js": GOOD_JS}])
    controller = _graph(project, agent)
    with pytest.raises(ResumeError, match="already finished"):
        await controller.resume(done.run_id)
    assert agent.prompts == [] and controller.last_outcome is None
