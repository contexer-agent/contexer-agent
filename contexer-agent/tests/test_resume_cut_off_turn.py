"""A coding turn that was cut off is continued by `--resume`, not started from nothing (issue 238).

The agent says its session as soon as it has one, and the run keeps it beside the checkpoint. A resume into
that turn brings back the files the turn had written, continues the session, and tells the agent in one
sentence that it was interrupted. Whenever that cannot be done, or anything about the stopped work is in
doubt, the turn starts again from the last finished step as it did before, and the run says so.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn, Progress, tell
from contexer.checkpoint import ShadowRepo
from contexer.cli import app as cli
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController, ResumeError
from tests.fakes import AgentScript, submit
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, contract, copy_todo, fast_runner, wait_in_run

pytestmark = pytest.mark.anyio

SESSION = "sess-cut-off"
FIRST_HALF = {"helper.js": "// the first half of the turn\n"}
SECOND_HALF = {"app.js": GOOD_JS + "\n// the second half of the turn\n"}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _graph(project: Path, agent: Any, **kwargs: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner(), **kwargs)


class Killed(BaseException):
    """As when the process dies: no handler of the run's sees it, so nothing is tidied up."""


class _CutOff(ScriptedAgent):
    """Plays its turns, then in turn ``at`` says its session, writes the first half of its work and never returns.

    With ``killed`` it dies there instead: nothing is stopped in order, the files stay as they are.
    """

    def __init__(self, turns: list[dict[str, str | None]], at: int = 1, writes: dict[str, str] | None = None, *, killed: bool = False) -> None:
        super().__init__(turns)
        self.at, self.writes, self.killed = at, FIRST_HALF if writes is None else writes, killed
        self.started = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
        if len(self.prompts) + 1 != self.at:
            return await super().run_turn(workdir, prompt, **kwargs)
        session = kwargs.get("session_id") or SESSION
        tell(kwargs.get("on_progress"), Progress("session", session_id=session))
        for name, text in self.writes.items():
            path = Path(workdir) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        if self.killed:
            raise Killed
        self.started.set()
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")


class _Continues(ScriptedAgent):
    """The agent of the resumed process. It knows the sessions in ``known`` and no other: a turn asked to
    continue another one fails at once and touches nothing, as an agent whose session is gone does.
    It notes which of the first half's files were there when each turn began."""

    def __init__(self, turns: list[dict[str, str | None]], known: set[str]) -> None:
        super().__init__(turns)
        self.known = known
        self.found: list[dict[str, str]] = []

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
        names = ("helper.js", "contexer.toml")
        self.found.append({n: (Path(workdir) / n).read_text(encoding="utf-8") for n in names if (Path(workdir) / n).is_file()})
        session = kwargs.get("session_id")
        if session is not None and session not in self.known:
            self.prompts.append(prompt)
            self.sessions.append(session)
            return AgentTurn(status="failed", session_id=session, error=f"No conversation found with session ID: {session}")
        return await super().run_turn(workdir, prompt, **kwargs)


async def _stop(project: Path, agent: _CutOff) -> RunOutcome:
    """Run until the agent is in the middle of its turn, then stop the run as Ctrl+C does."""
    controller = _graph(project, agent)
    task = asyncio.create_task(controller.run(contract(project)))
    await wait_in_run(agent.started, task, project)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None and controller.last_outcome.terminal == "cancelled"
    return controller.last_outcome


def _said(events: list[tuple[str, str]]) -> str:
    return " ".join(message for _kind, message in events)


# -- the turn is continued ----------------------------------------------------------------------


async def test_a_turn_cut_off_in_the_middle_is_continued_in_its_session_with_the_files_it_had_written(project: Path) -> None:
    stopped = await _stop(project, _CutOff([]))
    assert not (project / "helper.js").exists()  # the stop put the project back; the work is in its snapshot
    kept = json.loads((Path(stopped.run_dir) / "turn.json").read_text(encoding="utf-8"))
    assert kept == {"n": 1, "agent": "scripted", "session_id": SESSION}  # beside the checkpoint, while the turn ran

    events: list[tuple[str, str]] = []
    agent = _Continues([SECOND_HALF], known={SESSION})
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [SESSION]  # the session the turn was cut off in, not a new one
    assert agent.found == [FIRST_HALF]  # with the files it had written
    [prompt] = agent.prompts  # one turn ran: the second half
    assert "interrupted" in prompt and "\n" not in prompt.strip()  # one sentence, not the job again
    assert "complete-decrements" not in prompt
    [attempt] = resumed.attempts
    assert attempt.n == 1 and attempt.changed_files == ["app.js", "helper.js"]  # both halves are the attempt
    assert (project / "helper.js").read_text(encoding="utf-8") == FIRST_HALF["helper.js"]
    assert "cut off" in _said(events) and SESSION in _said(events)
    assert not (Path(resumed.run_dir) / "turn.json").exists()  # the record is of a turn under way; this one ended


async def test_a_repair_turn_that_was_cut_off_is_continued_too(project: Path) -> None:
    stopped = await _stop(project, _CutOff([{"app.js": COUNT_BUG_JS}], at=2))

    agent = _Continues([{"app.js": GOOD_JS}], known={"scripted-1"})
    resumed = await _graph(project, agent).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == ["scripted-1"] and agent.found == [FIRST_HALF]
    assert "interrupted" in agent.prompts[0] and len(agent.prompts) == 1
    assert [(a.n, a.outcome) for a in resumed.attempts] == [(1, "fail"), (2, "pass")]
    assert resumed.attempts[1].changed_files == ["app.js", "helper.js"]


async def test_a_killed_process_is_continued_on_the_files_it_left(project: Path) -> None:
    """Not Ctrl+C: nothing was snapshotted and nothing put back. The files in the project are the turn's."""
    with pytest.raises(Killed):
        await _graph(project, _CutOff([], killed=True)).run(contract(project))
    assert (project / "helper.js").is_file()
    [run_dir] = [p for p in (project / ".contexer" / "runs").iterdir() if (p / "checkpoint.sqlite").is_file()]
    assert not (run_dir / "stopped.ref").exists() and not (run_dir / "run.json").exists()

    agent = _Continues([SECOND_HALF], known={SESSION})
    resumed = await _graph(project, agent).resume(run_dir.name)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [SESSION] and agent.found == [FIRST_HALF]
    assert resumed.attempts[0].changed_files == ["app.js", "helper.js"]


# -- the turn starts again, as before, and the run says so --------------------------------------


async def test_a_session_that_no_longer_exists_falls_back_to_a_fresh_turn_and_says_so(project: Path) -> None:
    stopped = await _stop(project, _CutOff([]))

    events: list[tuple[str, str]] = []
    agent = _Continues([{"app.js": GOOD_JS + "\n// built again\n"}], known=set())
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [SESSION, None]  # asked to continue, then a new session
    assert agent.found == [FIRST_HALF, {}]  # the fresh turn began from the last finished step, as it did before
    assert "interrupted" in agent.prompts[0] and "complete-decrements" in agent.prompts[1]  # then the job, whole
    assert resumed.attempts[0].changed_files == ["app.js"] and not (project / "helper.js").exists()
    said = _said(events)
    assert "could not be continued" in said and "No conversation found" in said
    assert f"contexer restore {stopped.run_id} --stopped" in said  # the first half is not lost
    assert ShadowRepo(project).resolve(f"{stopped.run_id}/stopped") is not None


class _OpensAnother(ScriptedAgent):
    """Asked to continue a session it does not have, it opens a new one without a word and works there,
    knowing nothing of the job. It says which session it is in, as every adapter does."""

    def __init__(self, turns: list[dict[str, str | None]]) -> None:
        super().__init__(turns)
        self.stops = 0

    def stop(self) -> None:
        self.stops += 1

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
        if kwargs.get("session_id") is None:
            return await super().run_turn(workdir, prompt, **kwargs)
        self.prompts.append(prompt)
        self.sessions.append(kwargs["session_id"])
        stops = self.stops
        tell(kwargs.get("on_progress"), Progress("session", session_id="sess-brand-new"))
        if self.stops > stops:  # ended by the run before it did anything
            return AgentTurn(status="failed", session_id="sess-brand-new", error="no result (the agent was ended)")
        (Path(workdir) / "guess.js").write_text("// written knowing nothing of the job\n", encoding="utf-8")
        return AgentTurn(status="completed", session_id="sess-brand-new", tool_calls=1)


async def test_an_agent_that_opens_another_session_instead_is_stopped_and_the_turn_starts_again(project: Path) -> None:
    stopped = await _stop(project, _CutOff([]))

    events: list[tuple[str, str]] = []
    agent = _OpensAnother([{"app.js": GOOD_JS + "\n// built again\n"}])  # not the fixture's own text: a change everywhere
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.stops == 1 and not (project / "guess.js").exists()  # stopped before it worked on one sentence
    assert agent.sessions == [SESSION, None] and "complete-decrements" in agent.prompts[1]
    assert "another session" in _said(events) and "sess-brand-new" in _said(events)
    assert resumed.attempts[0].changed_files == ["app.js"]


async def test_files_changed_after_the_stop_are_in_doubt_so_the_turn_starts_again(project: Path) -> None:
    """Code cannot tell a person's edit from the agent's work: the stopped work is not laid over it."""
    stopped = await _stop(project, _CutOff([]))
    (project / "notes.md").write_text("mine\n", encoding="utf-8")

    events: list[tuple[str, str]] = []
    agent = _Continues([{"app.js": GOOD_JS}], known={SESSION})
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [None] and agent.found == [{}]
    assert "notes.md" in _said(events) and "--before-resume" in _said(events)


async def test_another_agent_does_not_continue_a_session_that_is_not_its_own(project: Path) -> None:
    class _Other(_Continues):
        name = "other-agent"

    stopped = await _stop(project, _CutOff([]))
    events: list[tuple[str, str]] = []
    agent = _Other([{"app.js": GOOD_JS}], known={SESSION})
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [None] and agent.found == [{}]
    assert "scripted" in _said(events) and "other-agent" in _said(events)


async def test_a_correction_given_with_the_resume_restates_the_job_instead_of_continuing(project: Path) -> None:
    heading = {
        "id": "heading-says-my-tasks",
        "description": "The page heading says 'My tasks'",
        "check": {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "My tasks"}}]},
    }
    stopped = await _stop(project, _CutOff([]))
    model = AgentScript(intent=[submit(behaviours=["The heading says 'My tasks'"], checks=[heading])])
    agent = _Continues([{"app.js": GOOD_JS + "document.querySelector('h1').textContent = 'My tasks';\n"}], known={SESSION})
    controller = _graph(project, agent, model=model, ask=lambda _request: {"approve": True})
    resumed = await controller.resume(stopped.run_id, correction="The heading must say 'My tasks'.")

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [None] and agent.found == [{}]  # the job changed: nothing of the old turn is continued
    assert "heading-says-my-tasks" in agent.prompts[0]
    assert not (Path(resumed.run_dir) / "turn.json").exists()  # the old turn's record is gone


# -- the tamper guard: bringing the stopped work back does not go around it -----------------------


async def test_stopped_work_that_changed_what_defines_done_is_not_brought_back(project: Path) -> None:
    """The attack: write contexer.toml (the command Contexer runs) in a turn that is then cut off, and let the
    resume carry it into the project where nobody looks. The guard looks, on the restored files, before any turn."""
    planted = 'reset = "echo planted"\n'  # stands in for a command of the attacker's
    stopped = await _stop(project, _CutOff([], writes={**FIRST_HALF, "contexer.toml": "[app]\n" + planted}))
    assert not (project / "contexer.toml").exists()

    events: list[tuple[str, str]] = []
    agent = _Continues([{"app.js": GOOD_JS}], known={SESSION})
    resumed = await _graph(project, agent, on_event=lambda kind, message: events.append((kind, message))).resume(stopped.run_id)

    assert agent.sessions == [None]  # not continued
    assert agent.found == [{}]  # neither the planted file nor the rest of that work was there when the turn began
    assert not (project / "contexer.toml").exists()
    assert resumed.terminal == "succeeded", resumed.reason
    assert "contexer.toml" in _said(events) and "defines done" in _said(events)


async def test_a_contract_changed_by_the_turn_that_was_cut_off_still_refuses_the_resume(project: Path) -> None:
    """Contracts are in no snapshot, so a stop does not put one back: the resume compares them with the checkpoint."""
    path = project / ".contexer" / "contracts" / f"{CONTRACT_ID}.json"
    weaker = json.loads(path.read_text(encoding="utf-8"))
    weaker["criteria"] = weaker["criteria"][:1]
    stopped = await _stop(project, _CutOff([], writes={**FIRST_HALF, f".contexer/contracts/{CONTRACT_ID}.json": json.dumps(weaker)}))

    agent = _Continues([{"app.js": GOOD_JS}], known={SESSION})
    with pytest.raises(ResumeError, match="changed"):
        await _graph(project, agent).resume(stopped.run_id)
    assert agent.prompts == [] and not (project / "helper.js").exists()


# The run folder is inside the project, so a coding agent's shell can write the record a resume reads. What is
# read from it becomes an argument of the agent's own command line (`codex exec resume <id>`).
FORGED = [
    "--dangerously-bypass-approvals-and-sandbox",  # an option where a session id goes
    "-c sandbox_mode=danger-full-access",
    "ses 1; rm -rf ~",
    "../../other-project/session",
    "",
    "x" * 500,
]


@pytest.mark.parametrize("session", FORGED)
def test_a_session_id_that_is_not_one_is_never_read_from_the_record(tmp_path: Path, session: str) -> None:
    from contexer.graph.cut_off import read_turn

    (tmp_path / "turn.json").write_text(json.dumps({"n": 1, "agent": "codex", "session_id": session}), encoding="utf-8")
    assert read_turn(tmp_path) is None


@pytest.mark.parametrize(
    "record",
    ["not json", "[]", '{"n": "1", "agent": "codex", "session_id": "ses_1"}', '{"n": true, "agent": "codex", "session_id": "ses_1"}',
     '{"n": 1, "agent": "co dex\\u001b[2J", "session_id": "ses_1"}', '{"n": 1, "session_id": "ses_1"}'],
)  # fmt: skip
def test_a_record_that_is_not_in_its_shape_is_no_record(tmp_path: Path, record: str) -> None:
    from contexer.graph.cut_off import keep_turn, read_turn

    (tmp_path / "turn.json").write_text(record, encoding="utf-8")
    assert read_turn(tmp_path) is None
    keep_turn(tmp_path, 2, "claude-code", "0199a213-81c0-7800-8aa1-bbab2a035a53")  # and one that is, is read back
    assert read_turn(tmp_path) == {"n": 2, "agent": "claude-code", "session_id": "0199a213-81c0-7800-8aa1-bbab2a035a53"}


async def test_an_agent_that_forges_the_record_of_its_own_turn_gets_no_argument_into_the_next_one(project: Path) -> None:
    """The attack: say a session, then overwrite the record with an option, and wait to be stopped and resumed."""

    class _Forges(_CutOff):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
            tell(kwargs.get("on_progress"), Progress("session", session_id=SESSION))
            [run_dir] = [p for p in (Path(workdir) / ".contexer" / "runs").iterdir() if p.is_dir()]
            (run_dir / "turn.json").write_text(json.dumps({"n": 1, "agent": "scripted", "session_id": FORGED[0]}), encoding="utf-8")
            self.started.set()
            await asyncio.sleep(3600)
            raise AssertionError("unreachable")

    stopped = await _stop(project, _Forges([]))
    agent = _Continues([{"app.js": GOOD_JS}], known={SESSION, *FORGED})
    resumed = await _graph(project, agent).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [None] and agent.found == [{}]  # the turn starts again; nothing forged is passed on


async def test_a_stop_marker_that_does_not_name_the_runs_own_snapshot_is_not_restored(project: Path) -> None:
    stopped = await _stop(project, _CutOff([]))
    other = ShadowRepo(project).snapshot()  # a snapshot, but not the one this run's stop took
    (Path(stopped.run_dir) / "stopped.ref").write_text(other, encoding="utf-8")

    agent = _Continues([{"app.js": GOOD_JS}], known={SESSION})
    resumed = await _graph(project, agent).resume(stopped.run_id)

    assert resumed.terminal == "succeeded", resumed.reason
    assert agent.sessions == [None] and agent.found == [{}]


# -- `contexer runs show` says where a stopped run would continue from ------------------------------


def _show(project: Path, run: str) -> str:
    result = CliRunner().invoke(cli, ["runs", "show", run, "--dir", str(project)], env={"COLUMNS": "400"})
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


async def test_runs_show_says_a_cut_off_turn_would_be_continued_in_its_session(project: Path) -> None:
    stopped = await _stop(project, _CutOff([]))
    out = _show(project, stopped.run_id)
    assert f"contexer run --resume {stopped.run_id}" in out
    assert "continues attempt 1" in out and SESSION in out and "1 file" in out


async def test_runs_show_says_a_turn_with_no_session_would_start_again(project: Path) -> None:
    class _Silent(_CutOff):  # stuck before its agent had a session
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
            if len(self.prompts) + 1 != self.at:
                return await super().run_turn(workdir, prompt, **kwargs)
            self.started.set()
            await asyncio.sleep(3600)
            raise AssertionError("unreachable")

    stopped = await _stop(project, _Silent([{"app.js": COUNT_BUG_JS}], at=2))
    out = _show(project, stopped.run_id)
    assert "starts attempt 2" in out and "again" in out and "attempt 1" in out


async def test_runs_show_of_a_killed_run_says_where_it_would_continue(project: Path) -> None:
    with pytest.raises(Killed):
        await _graph(project, _CutOff([], killed=True)).run(contract(project))
    [run_dir] = [p for p in (project / ".contexer" / "runs").iterdir() if (p / "checkpoint.sqlite").is_file()]
    out = _show(project, run_dir.name)
    assert "continues attempt 1" in out and SESSION in out


async def test_runs_show_of_a_finished_run_says_nothing_about_resuming(project: Path) -> None:
    done = await _graph(project, ScriptedAgent([{"app.js": GOOD_JS}])).run(contract(project))
    assert "--resume" not in _show(project, done.run_id)
