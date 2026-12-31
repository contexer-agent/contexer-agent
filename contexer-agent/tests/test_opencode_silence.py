"""A turn in which OpenCode's model sends nothing ends early and says why.

Seen on 2026-12-05: the session was created, nothing arrived for 904 s (no tool call, no text, no file), and
the run ended "Execution timed out after 900.0 seconds" with no word about the model. Now the turn is stopped
once the session has gained nothing for ``[agent] silence_timeout`` seconds, and the error names the model,
the time, and what the server said when it said something (a rate limit, a refused key).

An agent inside a command it announced, and a model that has begun to answer, are not silent. A command that
runs well past the timeout it was started with is ended all the same (#324): seen on 2026-12-23, a `find /`
given 60 seconds ran for 700, until the turn's own limit.
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.agents.opencode_agent as module
from contexer.agents.base import Progress, TurnWatcher, quoted_command
from contexer.agents.opencode_agent import OpenCodeAgent
from contexer.opencode.models import (
    ExecutionStatus,
    OpenCodeExecutionResult,
    OpenCodeMessage,
    OpenCodeMessageInfo,
    OpenCodePart,
    OpenCodeSessionStatus,
)
from contexer.procutil import spawn_tree

pytestmark = pytest.mark.anyio

MODEL = "opencode/nemotron-3.5-lightning-free"
ADVICE = "The model may be rate-limited or not available: try another with --model, or run `contexer setup`."


@pytest.fixture(autouse=True)
def quick_looks(monkeypatch: pytest.MonkeyPatch) -> None:
    original = module._ToolWatch.__init__

    def fast(self: Any, workdir: Path, interval: float = 0.05) -> None:
        original(self, workdir, interval)

    monkeypatch.setattr(module._ToolWatch, "__init__", fast)


def _part(part_id: str, kind: str, **fields: Any) -> OpenCodePart:
    return OpenCodePart.model_validate({"id": part_id, "type": kind, **fields})


def _tool(part_id: str, tool: str, status: str, **params: Any) -> OpenCodePart:
    return _part(part_id, "tool", callID=f"call_{part_id}", tool=tool, state={"status": status, "input": params})


class _Server:
    """An `opencode serve` whose turn is written by the test: ``script`` runs as the turn, adding parts and waiting."""

    def __init__(self, script: Any = None, error: dict[str, Any] | None = None) -> None:
        self.parts: list[OpenCodePart] = []
        self.script = script
        self.error = error
        self.status: OpenCodeSessionStatus | None = OpenCodeSessionStatus(type=ExecutionStatus.BUSY)
        self.aborted: list[str] = []
        self.given_up = False
        self.out_of_time = False  # the scripted turn ends at the turn's own time limit

    async def create_session(self, title: str, directory: str) -> SimpleNamespace:
        return SimpleNamespace(id="ses_1")

    async def get_messages(self, session_id: str) -> list[OpenCodeMessage]:
        prompt = OpenCodeMessage(info=OpenCodeMessageInfo(id="msg_0", role="user"), parts=[_part("u1", "text", text="Add delete buttons")])
        return [prompt, OpenCodeMessage(info=OpenCodeMessageInfo(id="msg_1", role="assistant", error=self.error), parts=list(self.parts))]

    async def get_status(self, session_id: str) -> OpenCodeSessionStatus | None:
        return self.status

    async def send_prompt(self, session_id: str, prompt: str, wait: bool, timeout: float) -> OpenCodeExecutionResult:
        try:
            if self.script is not None:
                await self.script(self)
            else:
                await asyncio.sleep(timeout)  # the model never answers
        except asyncio.CancelledError:
            self.given_up = True  # Contexer stopped waiting for the answer
            raise
        if self.script is None or self.out_of_time:
            return OpenCodeExecutionResult(session_id=session_id, status=ExecutionStatus.FAILED, error=f"Execution timed out after {timeout:.1f} seconds.")
        return OpenCodeExecutionResult(session_id=session_id, status=ExecutionStatus.COMPLETED, response_text="Done")

    async def abort(self, session_id: str) -> bool:
        self.aborted.append(session_id)
        return True


def _agent(server: _Server) -> OpenCodeAgent:
    agent = OpenCodeAgent(model=MODEL, start_server=False)
    agent._ensure_server = lambda workdir: server  # type: ignore[method-assign]
    return agent


async def test_a_model_that_sends_nothing_ends_the_turn_early_and_the_error_says_who_and_how_long(tmp_path: Path) -> None:
    server = _Server()
    turn = await asyncio.wait_for(_agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=0.3), 10)
    assert turn.status == "failed" and turn.duration_seconds < 5  # not the whole 60 s
    assert re.fullmatch(re.escape(MODEL) + r" sent nothing for \d+s, so the turn was stopped\. " + re.escape(ADVICE), turn.error or ""), turn.error
    assert server.given_up and server.aborted == ["ses_1"]  # and the server is told to stop, so it edits nothing later
    assert turn.session_id == "ses_1" and turn.tool_calls == 0


def test_the_sentence_as_a_person_reads_it() -> None:
    assert module._stopped_silent(MODEL, 240, "") == f"{MODEL} sent nothing for 4m 00s, so the turn was stopped. {ADVICE}"
    assert module._stopped_silent("azure/gpt-5.4", 241.6, "Too Many Requests (retry 6)") == (
        "azure/gpt-5.4 sent nothing for 4m 02s, so the turn was stopped. OpenCode reported: Too Many Requests (retry 6). "
        "Try another model with --model, or run `contexer setup`."
    )


@pytest.mark.parametrize(
    "begun",
    [
        _tool("c1", "bash", "running", command="npm install"),  # a long command the agent announced
        _tool("c1", "write", "pending"),  # the model is writing a call's input: a long file takes minutes
        _part("r1", "reasoning", text="", time={"start": 1}),  # the model is thinking
        _part("t1", "text", text="", time={"start": 1}),  # the model is writing its answer
    ],
    ids=["a running command", "a call being written", "a thought", "a message"],
)
async def test_an_agent_that_is_inside_something_it_began_is_not_silent(tmp_path: Path, begun: OpenCodePart) -> None:
    async def turn(server: _Server) -> None:
        server.parts.append(begun)
        await asyncio.sleep(1.0)  # three times the limit, with nothing new in the session

    server = _Server(turn)
    result = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=0.3)
    assert result.status == "completed" and not server.aborted and not server.given_up


async def test_silence_is_counted_from_the_last_thing_the_agent_sent(tmp_path: Path) -> None:
    async def turn(server: _Server) -> None:
        for n in range(4):  # something new every 0.5 s: never 1.5 s without any
            server.parts.append(_tool(f"c{n}", "read", "completed", filePath=str(tmp_path / f"file{n}.js")))
            await asyncio.sleep(0.5)
        server.parts.append(_part("f1", "step-finish", tokens={"input": 900, "output": 100}))
        await asyncio.sleep(60)  # and then the model is gone

    server, seen = _Server(turn), []
    turn_ = await asyncio.wait_for(
        _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=1.5, on_progress=TurnWatcher(seen.append)), 30
    )
    assert turn_.status == "failed" and "sent nothing for" in (turn_.error or "")
    assert turn_.tool_calls == 4 and turn_.tokens == 1000  # what it did before it went quiet is kept
    assert [p.text for p in seen if p.kind == "tool"] == [f"read file{n}.js" for n in range(4)]
    assert turn_.duration_seconds >= 2.0 + 1.5  # the four reads, then the whole limit


async def test_a_limit_of_zero_turns_it_off(tmp_path: Path) -> None:
    server = _Server()
    turn = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=0.6, silence_timeout=0)
    assert turn.status == "timeout" and turn.error == "Execution timed out after 0.6 seconds."
    assert not server.given_up


async def test_what_the_server_says_about_a_rate_limit_is_in_the_error(tmp_path: Path) -> None:
    server = _Server()
    server.status = OpenCodeSessionStatus.model_validate({"type": "retry", "attempt": 6, "message": "Too Many Requests", "next": 1765000000000})
    turn = await asyncio.wait_for(_agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=0.3), 10)
    assert turn.status == "failed"
    assert re.fullmatch(
        re.escape(MODEL) + r" sent nothing for \d+s, so the turn was stopped\. OpenCode reported: Too Many Requests \(retry 6\)\. "
        r"Try another model with --model, or run `contexer setup`\.",
        turn.error or "",
    ), turn.error

    # The same when the turn's own time limit comes first: not a bare timeout.
    turn = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=0.6, silence_timeout=0)
    assert turn.status == "timeout"
    assert turn.error == "Execution timed out after 0.6 seconds. OpenCode reported: Too Many Requests (retry 6)."


async def test_a_rate_limit_the_model_got_past_is_not_blamed_for_a_later_time_limit(tmp_path: Path) -> None:
    async def turn(server: _Server) -> None:
        server.status = OpenCodeSessionStatus.model_validate({"type": "retry", "attempt": 1, "message": "Too Many Requests", "next": 0})
        await asyncio.sleep(0.4)  # one try was refused ...
        server.status = OpenCodeSessionStatus(type=ExecutionStatus.BUSY)
        server.parts.append(_tool("c1", "bash", "running", command="npm test"))  # ... the next one answered, and worked
        await asyncio.sleep(0.4)

    server = _Server(turn)
    server.out_of_time = True
    result = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=30)
    assert result.status == "timeout" and result.error == "Execution timed out after 60.0 seconds."


async def test_an_error_on_the_message_is_passed_on_too(tmp_path: Path) -> None:
    refused = {"name": "ProviderAuthError", "data": {"providerID": "azure", "message": "Access denied due to invalid subscription key."}}
    server = _Server(error=refused)
    server.status = None  # idle, as the server leaves a session whose message failed
    turn = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=0.6, silence_timeout=0)
    assert turn.error == (
        "Execution timed out after 0.6 seconds. OpenCode reported: ProviderAuthError: Access denied due to invalid subscription key."
    )


async def test_a_server_that_cannot_say_its_status_does_not_break_the_turn(tmp_path: Path) -> None:
    async def turn(server: _Server) -> None:
        await asyncio.sleep(0.3)

    server = _Server(turn)
    server.get_status = None  # type: ignore[method-assign, assignment]  # an older server, or a stand-in without it
    result = await _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=5)
    assert result.status == "completed"


async def test_a_watcher_is_not_told_twice_what_was_said_before_the_silence(tmp_path: Path) -> None:
    async def turn(server: _Server) -> None:
        server.parts.append(_part("t1", "text", text="I'll look at the list first.", time={"start": 1, "end": 2}))
        await asyncio.sleep(30)

    server, seen = _Server(turn), []
    await asyncio.wait_for(
        _agent(server).run_turn(tmp_path, "Add delete buttons", timeout=60, silence_timeout=0.3, on_progress=TurnWatcher(seen.append)), 10
    )
    assert [p for p in seen if p.kind == "message"] == [Progress("message", "I'll look at the list first.")]


# -- a command that does not end (#324) ----------------------------------------------------------------

FIND = 'find / -name "cockatiel*" -not -path "*/node_modules/*" 2>/dev/null | head'


def _running(seconds: float, *parts: OpenCodePart) -> Any:
    """A turn that begins ``parts`` and is inside them for ``seconds``; what ran is then over."""

    async def turn(server: _Server) -> None:
        server.parts.extend(parts)
        await asyncio.sleep(seconds)

    return turn


async def test_a_command_well_past_the_timeout_it_asked_for_ends_the_turn_and_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "CALL_GRACE", 0.5)
    edit = _tool("c0", "edit", "completed", filePath=str(tmp_path / "app.js"))
    # The shape OpenCode 1.4.3 stores: the bash tool's own `timeout`, in milliseconds, beside its command.
    server = _Server(_running(30, edit, _tool("c1", "bash", "running", command=FIND, timeout=200, description="Look for it")))
    agent = _agent(server)
    agent._server = _Tree()  # type: ignore[assignment]  # the server is Contexer's own
    turn = await asyncio.wait_for(agent.run_turn(tmp_path, "Add", timeout=60, silence_timeout=0.3, call_timeout=60), 10)
    assert turn.status == "failed" and turn.duration_seconds < 8
    assert re.fullmatch(
        r"OpenCode's command was still running after \d+s, past the 0s it asked for, so the turn was stopped\.",
        turn.error or "",
    ), turn.error
    # Whole, and in a field of its own: the run knows the secrets, so it masks the command first and cuts it then.
    assert turn.stopped_command == FIND and turn.stopped_early.startswith("its command was still running")
    assert server.aborted == ["ses_1"] and server.given_up
    assert turn.files_touched == ["app.js"] and turn.tool_calls == 2  # what the turn did before it is kept


def test_the_sentence_about_a_command_as_a_person_reads_it() -> None:
    over = module._Overrun(FIND, 121.0, 60.0, asked=True)
    assert over.said().startswith("command was still running after 2m 01s, past the 1m 00s it asked for")
    assert "past the 10m 00s a command may take ([agent] call_timeout)" in module._Overrun(FIND, 601.0, 600.0, asked=False).said()


def test_a_command_is_quoted_as_one_short_line_and_masked_before_it_is_cut() -> None:
    secret = 'pass "word"\n' + "z" * 40
    for before in range(120, 200, 7):
        said = quoted_command("x" * before + secret + "\n" + "y" * 500, lambda text: text.replace(secret, "[MASKED]"))
        assert "zz" not in said and "pass" not in said and "\n" not in said and '"' not in said and len(said) <= 200


async def test_a_long_command_within_its_own_timeout_is_left_alone(tmp_path: Path) -> None:
    server = _Server(_running(1.0, _tool("c1", "bash", "running", command="npm run build", timeout=600_000)))
    turn = await _agent(server).run_turn(tmp_path, "Add", timeout=60, silence_timeout=0.3, call_timeout=0.3)
    assert turn.status == "completed" and not server.aborted  # its own timeout is what counts, not the project's


@pytest.mark.parametrize("asked", [None, 0, -1, "soon", True, float("nan"), float("inf")])
async def test_a_command_with_no_usable_timeout_gets_the_projects_limit(tmp_path: Path, asked: Any) -> None:
    given = {} if asked is None else {"timeout": asked}  # a model writes this value: nonsense is no way past the limit
    server = _Server(_running(30, _tool("c1", "bash", "running", command="npm test", **given)))
    turn = await asyncio.wait_for(_agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=0.4), 10)
    assert turn.status == "failed" and "[agent] call_timeout" in (turn.error or "") and turn.stopped_command == "npm test"


async def test_commands_one_after_another_are_each_timed_on_their_own(tmp_path: Path) -> None:
    async def turn(server: _Server) -> None:
        for n in range(4):
            server.parts.append(_tool(f"c{n}", "bash", "running", command="npm test"))
            await asyncio.sleep(0.4)
            server.parts[-1] = _tool(f"c{n}", "bash", "completed", command="npm test")

    server = _Server(turn)
    assert (await _agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=1.0)).status == "completed"


@pytest.mark.parametrize(
    ("tool", "limit"), [("task", 0.3), ("playwright_browser_wait", 0.3), ("batch", 0.3), ("bash", 0.0)], ids=["a sub-agent", "an MCP call", "a batch", "a limit of zero"]
)
async def test_what_the_limit_is_not_for(tmp_path: Path, tool: str, limit: float) -> None:
    server = _Server(_running(1.0, _tool("c1", tool, "running", command="x")))
    assert (await _agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=limit)).status == "completed"


async def test_a_command_a_little_past_its_own_timeout_is_given_a_moment_to_end(tmp_path: Path) -> None:
    server = _Server(_running(1.0, _tool("c1", "bash", "running", command="npm test", timeout=200)))
    assert module.CALL_GRACE >= 30  # OpenCode ends a command at its timeout itself, then waits 3 s before it kills it
    assert (await _agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=60)).status == "completed"


async def test_time_the_machine_slept_is_not_the_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slept = [0.0]
    real = time.monotonic
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: real() + slept[0], sleep=time.sleep))

    async def turn(server: _Server) -> None:
        server.parts.append(_tool("c1", "bash", "running", command="npm install"))
        await asyncio.sleep(0.3)
        slept[0] = 600.0  # the lid was closed for ten minutes
        await asyncio.sleep(0.5)

    server = _Server(turn)
    assert (await _agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=60)).status == "completed"
    assert not server.aborted


async def test_a_command_held_by_a_permission_is_ended_for_the_permission(tmp_path: Path) -> None:
    async def pending(session_id: str, directory: str) -> list[Any]:
        return [SimpleNamespace(id="per_1", permission="external_directory", patterns=["C:/*"], metadata={})]

    async def refuse(request_id: str, why: str, directory: str) -> bool:
        return False  # the refusal does not take

    server = _Server(_running(30, _tool("c1", "bash", "running", command="ls /")))
    server.pending_permissions, server.refuse_permission = pending, refuse  # type: ignore[attr-defined]
    turn = await asyncio.wait_for(_agent(server).run_turn(tmp_path, "Add", timeout=60, silence_timeout=0.6, call_timeout=0.2), 10)
    assert "permission nobody could give" in turn.stopped_early and not turn.stopped_command


async def test_a_command_on_a_server_the_person_started_is_said_to_go_on(tmp_path: Path) -> None:
    server = _Server(_running(30, _tool("c1", "bash", "running", command=FIND)))
    turn = await asyncio.wait_for(_agent(server).run_turn(tmp_path, "Add", timeout=60, call_timeout=0.3), 10)
    for said in (turn.error or "", turn.stopped_early):
        assert "the command may still be running" in said and "not started by Contexer" in said


class _Tree:
    """The process tree of a server Contexer started."""

    ends_detached = False

    def __init__(self) -> None:
        self.killed = 0

    def poll(self) -> int | None:
        return 0 if self.killed else None

    def note_detached(self) -> None:
        pass

    def kill(self, grace: float = 10.0) -> None:
        self.killed += 1


@pytest.mark.parametrize("status", ["running", "completed"])
async def test_the_turns_own_limit_inside_a_command_ends_the_server_too(tmp_path: Path, status: str) -> None:
    server, tree = _Server(_running(0.4, _tool("c1", "bash", status, command="npm test"))), _Tree()
    server.out_of_time = True
    agent = _agent(server)
    agent._server = tree  # type: ignore[assignment]
    turn = await agent.run_turn(tmp_path, "Add", timeout=60, call_timeout=60)
    assert turn.status == "timeout" and tree.killed == (1 if status == "running" else 0)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups; on Windows the job object ends every process")
async def test_a_command_in_a_process_group_of_its_own_is_ended_with_the_turn(tmp_path: Path) -> None:
    """OpenCode starts a command detached, in a session of its own: the signal to the server's group misses it.

    Its abort ends the command's shell, and here not the command, which ignores the signal: by the time the server
    is ended, nothing says that it was the server's.
    """
    beat, led = tmp_path / "beat.txt", tmp_path / "group.txt"
    child = f"import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.05)\n"
    shell = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {child!r}])\ntime.sleep(120)\n"
    parent = (
        f"import subprocess, sys, time\nc = subprocess.Popen([sys.executable, '-c', {shell!r}], start_new_session=True)\n"
        f"open({str(led)!r}, 'w').write(str(c.pid))\nc.wait()\ntime.sleep(120)\n"
    )
    exe = tmp_path / "opencode"
    exe.write_text(f"#!{sys.executable}\n{parent}", encoding="utf-8")
    exe.chmod(0o755)
    server = _Server(_running(30, _tool("c1", "bash", "running", command=FIND)))

    async def abort(session_id: str) -> bool:
        os.killpg(int(led.read_text()), signal.SIGTERM)  # type: ignore[attr-defined,unused-ignore]
        await asyncio.sleep(0.5)
        return True

    server.abort = abort  # type: ignore[method-assign]
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("OPENCODE_SERVER_URL", raising=False)
        agent = OpenCodeAgent(model=MODEL)

        patch.setattr(module.shutil, "which", lambda name: str(exe))
        patch.setattr(module, "_healthy", lambda url: beat.exists())
        patch.setattr(module, "OpenCodeAdapter", lambda **_kwargs: server)
        turn = await asyncio.wait_for(agent.run_turn(tmp_path, "Add", timeout=60, call_timeout=0.3), 60)
    assert turn.stopped_command == FIND
    await asyncio.sleep(0.3)  # as below
    size = beat.stat().st_size
    await asyncio.sleep(0.5)
    assert beat.stat().st_size == size


async def test_the_commands_process_is_ended_with_the_turn_and_the_next_turn_starts_a_server(tmp_path: Path) -> None:
    beat = tmp_path / "beat.txt"
    child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.05)\n"
    parent = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {child!r}])\ntime.sleep(120)\n"
    tree = spawn_tree([sys.executable, "-c", parent], tmp_path)  # a server, and a command its abort does not end
    try:
        until = time.monotonic() + 30
        while not beat.exists() and time.monotonic() < until:
            await asyncio.sleep(0.05)
        assert beat.exists()
        server = _Server(_running(30, _tool("c1", "bash", "running", command=FIND)))
        agent = _agent(server)
        agent._server, agent._adapter = tree, server  # type: ignore[assignment]
        turn = await asyncio.wait_for(agent.run_turn(tmp_path, "Add", timeout=60, call_timeout=0.3), 25)
        assert turn.status == "failed" and server.aborted == ["ses_1"]
        assert tree.poll() is not None
        await asyncio.sleep(0.3)  # a write that was on its way when the process was ended may still land
        size = beat.stat().st_size
        await asyncio.sleep(0.5)
        assert beat.stat().st_size == size  # nothing writes into the project while the checks run
        assert agent._server is None and agent._adapter is None  # the next turn does not talk to a server that is gone
    finally:
        tree.kill(grace=2)
