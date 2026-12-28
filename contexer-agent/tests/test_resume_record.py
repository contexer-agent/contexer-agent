"""A resume trusts only what Contexer kept outside the project (issue 225).

The run folder is in the project, where the coding agent's code can write: the contract, its approval and the
checkpoint can all be rewritten there while a run is stopped. What a person approved and the digest of the files
that define done are therefore also kept under ``CONTEXER_HOME`` (``contract/runrecord.py``), and a resume that
finds the project's copies disagreeing with them is refused. Every test here points ``CONTEXER_HOME`` at its own
``tmp_path``; none reads or writes a real home folder.
"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.cli import run_cli
from contexer.contract import ContractStore
from contexer.contract.reading import Narrowed
from contexer.contract.runrecord import keep_guard, read_record, record_path
from contexer.contract.store import AUTOMATIC_APPROVAL, current_user, open_readings, settled_readings
from contexer.controller import RunOutcome, RunSettings
from contexer.controller.shared import ContractGuard
from contexer.graph import GraphController, ResumeError
from contexer.graph.context import guard_digest
from tests.fakes import AgentScript, submit
from tests.loop_helpers import (
    CONTRACT_ID,
    COUNT_BUG_JS,
    GOOD_JS,
    RecordingAgent,
    Replays,
    contract,
    contract_checks,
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
    await wait_in_run(agent.started, task, project)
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


async def test_yes_hands_off_nothing_that_was_built_against_checks_no_correct_app_can_pass(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``--resume RUN --pr --yes`` of a run whose checks only ``--yes`` had approved (#317)."""
    milk = {"role": "listitem", "name": "Buy oat milk"}
    add = [{"action": "fill", "target": {"placeholder": "What needs doing?"}, "value": "Buy oat milk"}, {"action": "click", "target": {"role": "button", "name": "Add"}}]
    two = {
        "is-gone": {"steps": add, "expect": [{"kind": "hidden", "target": milk}, {"kind": "visible", "target": {"text": "1 left"}}]},
        "is-pressed": {"steps": [*add, {"action": "click", "target": milk}], "expect": [{"kind": "visible", "target": {"text": "0 left"}}]},
    }
    store = ContractStore(project)
    data = json.loads(store.path_for(CONTRACT_ID).read_text(encoding="utf-8"))
    data |= {"approval": None, "criteria": [{"id": name, "description": name, "check": check} for name, check in two.items()]}
    store.path_for(CONTRACT_ID).write_text(json.dumps(data), encoding="utf-8")
    store.approve(CONTRACT_ID, by=AUTOMATIC_APPROVAL)
    Replays(monkeypatch).nothing_works = True
    stopped = await _stopped(project)

    def asks(anyway: bool) -> Any:
        activity = type("Activity", (), {"stop": lambda self: None})()
        return run_cli._asker(Console(file=io.StringIO(), width=400), activity, True, store, anyway=anyway)

    agent = RecordingAgent([{"app.js": GOOD_JS}] * 4)
    with pytest.raises(ResumeError) as refused:
        await _graph(project, agent, ask=asks(False)).resume(stopped.run_id, reapprove=True)
    said = str(refused.value)
    assert agent.prompts == [] and "nothing was handed off" in said
    assert "no correct app can pass [is-gone] and [is-pressed]" in said and "--approve-anyway" in said
    await _graph(project, agent, ask=asks(True)).resume(stopped.run_id, reapprove=True)
    assert agent.prompts


# -- checks that only --yes had approved (#371) ------------------------------------------------------

LEFT_OPEN = Narrowed(question="All five values, or only the amount?", taken="Only the amount", left_out="All five values")


class _NeverReturns(ScriptedAgent):
    """Stopped in its first turn: no check is replayed, so these tests need no browser."""

    def __init__(self) -> None:
        super().__init__([])
        self.started = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.started.set()
        await asyncio.sleep(3600)
        return await super().run_turn(workdir, prompt, **kwargs)


async def _stop_in_the_first_turn(project: Path, run_id: str = "", *, ask: Any = None, **resume: Any) -> RunOutcome:
    """Run the project's contract, or resume ``run_id``, and stop it once the coding agent is at work."""
    agent = _NeverReturns()
    controller = _graph(project, agent, ask=ask)
    run = controller.resume(run_id, **resume) if run_id else controller.run(contract(project))
    task = asyncio.create_task(run)
    await wait_in_run(agent.started, task, project)  # refused before the turn: the error is the test's to see
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None
    return controller.last_outcome


def _with_a_reading(project: Path, by: str) -> Path:
    """The project's contract with a reading of the goal that was left open, approved by ``by``."""
    store = ContractStore(project)
    store.save(contract(project).model_copy(update={"narrowed": [LEFT_OPEN]}).approved_by(by))
    return store.path_for(CONTRACT_ID)


async def test_a_yes_at_a_resume_is_the_persons_approval_of_what_only_yes_had_approved(project: Path) -> None:
    """They read "covers / does not cover" and said yes; the result went on to say that nobody was asked."""
    _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    assert open_readings(contract(project)) == [LEFT_OPEN]

    asked: list[dict[str, Any]] = []
    again = await _stop_in_the_first_turn(
        project, stopped.run_id, ask=lambda request: asked.append(request) or {"approve": True}, reapprove=True
    )
    assert again.terminal == "cancelled", again.reason
    held = contract(project)
    assert held.status == "approved" and held.approval is not None and held.approval.by == current_user(project)
    assert open_readings(held) == [] and settled_readings(held) == [LEFT_OPEN]

    # The contract is one of the files that define done, and Contexer wrote it: the record outside the project
    # knows the new one, or the next resume says that somebody changed it.
    record = read_record(project, stopped.run_id)
    assert record is not None and record.guard == guard_digest(ContractGuard(project))
    third = await _stop_in_the_first_turn(project, stopped.run_id)
    assert third.terminal == "cancelled" and third.run_id == stopped.run_id, third.reason
    assert [(r["kind"], r["approved_by"]) for r in asked] == [("approve", AUTOMATIC_APPROVAL)]


@pytest.mark.parametrize(
    ("by", "answer"),
    [(AUTOMATIC_APPROVAL, {"approve": True, "by": AUTOMATIC_APPROVAL}), ("Ada", {"approve": True})],
    ids=["--yes again", "a person had approved them"],
)
async def test_a_resume_writes_no_approval_that_says_nothing_new(project: Path, by: str, answer: dict[str, Any]) -> None:
    path = _with_a_reading(project, by)
    stopped = await _stop_in_the_first_turn(project)
    before = path.read_bytes()
    again = await _stop_in_the_first_turn(project, stopped.run_id, ask=lambda _request: answer, reapprove=True)
    assert again.terminal == "cancelled" and path.read_bytes() == before


async def test_checks_edited_while_they_are_asked_about_again_are_put_back_and_not_approved(project: Path) -> None:
    """In another window: the prompt offers no `e`. The run was built against the checks as they were."""
    path = _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    before = path.read_bytes()

    def edits(_request: dict[str, Any]) -> dict[str, Any]:
        _weaken_and_approve(project)
        return {"approve": True}

    with pytest.raises(ResumeError, match="edited while"):
        await _stop_in_the_first_turn(project, stopped.run_id, ask=edits, reapprove=True)
    assert path.read_bytes() == before
    # Nothing is lost by it: the run can still be continued.
    assert (await _stop_in_the_first_turn(project, stopped.run_id)).terminal == "cancelled"


async def test_ctrl_c_with_the_yes_at_a_resume_writes_nothing_and_the_run_still_resumes(project: Path) -> None:
    """The cancel waits until the run first gives way. That was after the approval was written, with the checkpoint behind."""
    path = _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    before = path.read_bytes()

    def yes_and_ctrl_c(_request: dict[str, Any]) -> dict[str, Any]:
        task = asyncio.current_task()
        assert task is not None
        asyncio.get_running_loop().call_soon_threadsafe(task.cancel)  # as the signal handler of `contexer run` does
        return {"approve": True}

    with pytest.raises(asyncio.CancelledError):
        await _stop_in_the_first_turn(project, stopped.run_id, ask=yes_and_ctrl_c, reapprove=True)
    assert path.read_bytes() == before
    record = read_record(project, stopped.run_id)
    assert record is not None and record.guard == guard_digest(ContractGuard(project))
    assert (await _stop_in_the_first_turn(project, stopped.run_id)).terminal == "cancelled"


async def test_a_run_whose_checkpoint_is_behind_its_record_goes_on(project: Path) -> None:
    """Stopped between the two: Contexer wrote the contract and the record, and the step that holds the digest was not stored."""
    _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    ContractStore(project).approve(CONTRACT_ID, by="Ada")
    keep_guard(project, stopped.run_id, guard_digest(ContractGuard(project)))
    again = await _stop_in_the_first_turn(project, stopped.run_id)
    assert again.terminal == "cancelled" and again.run_id == stopped.run_id, again.reason


@pytest.mark.parametrize("more", ["other checks", "another file"])
async def test_a_checkpoint_that_is_behind_in_more_than_who_approved_is_refused(project: Path, more: str) -> None:
    _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    if more == "other checks":
        _weaken_and_approve(project)
    else:
        ContractStore(project).approve(CONTRACT_ID, by="Ada")
        config = project / "contexer.toml"
        config.write_text((config.read_text(encoding="utf-8") if config.is_file() else "") + "\n# a line more\n", encoding="utf-8")
    keep_guard(project, stopped.run_id, guard_digest(ContractGuard(project)))
    with pytest.raises(ResumeError, match="What defines done changed"):
        await _stop_in_the_first_turn(project, stopped.run_id)


async def test_an_answer_that_a_kill_took_is_not_dropped_without_a_word(tmp_path: Path, home: Path) -> None:
    """Two questions, answered "1" and "2", and the process died before the step was stored: the contract held the first
    answer and the record knew it, and the second was only in the state. A resume found nothing left to ask."""
    empty = tmp_path / "no-app-yet"
    empty.mkdir()
    (empty / "notes.txt").write_text("nothing runs here yet\n", encoding="utf-8")
    questions = [
        {"question": LEFT_OPEN.question, "reading_a": LEFT_OPEN.taken, "reading_b": LEFT_OPEN.left_out, "narrows": True},
        {"question": "Every loan, or only today's?", "reading_a": "Only today's loans", "reading_b": "Every loan", "narrows": True},
    ]
    draft = submit(behaviours=["A loan can be corrected"], questions=questions, checks=contract_checks()[:2])

    class Left(Exception):
        """The person closed the terminal at the question."""

    def leaves(_request: dict[str, Any]) -> dict[str, Any]:
        raise Left

    def controller(ask: Any) -> GraphController:
        return GraphController(empty, ScriptedAgent([]), RunSettings(review=False, plan=False), model=AgentScript(intent=[draft]), ask=ask)

    first = controller(leaves)
    with pytest.raises(Left):
        await first.run_goal("The borrower can correct the values of a saved loan")
    assert first.last_outcome is not None
    run_id = first.last_outcome.run_id
    store = ContractStore(empty)
    [held] = store.list()
    assert len(held.narrowed) == 2
    # What the `reading` node writes for these answers, before its state is stored.
    store.save(held.model_copy(update={"narrowed": [held.narrowed[0].model_copy(update={"chosen": True})]}))
    keep_guard(empty, run_id, guard_digest(ContractGuard(empty)))

    asked: list[dict[str, Any]] = []
    with pytest.raises(ResumeError, match="What defines done changed"):
        await controller(lambda request: asked.append(request) or {"approve": False}).resume(run_id)
    assert asked == []


async def test_a_contract_that_its_record_does_not_know_is_refused_as_before(project: Path) -> None:
    """The same change to the file, by somebody else: the record outside the project says nothing of it."""
    _with_a_reading(project, AUTOMATIC_APPROVAL)
    stopped = await _stop_in_the_first_turn(project)
    ContractStore(project).approve(CONTRACT_ID, by="Ada")  # not one check is another: only who approved them
    with pytest.raises(ResumeError, match="What defines done changed"):
        await _stop_in_the_first_turn(project, stopped.run_id)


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
