"""A model answer cut off at the output limit does not count as a finished turn (#425).

Seen on 2026-12-25 with OpenCode 1.4.3 on an Azure deployment that stops at 4,096 output tokens: 8 of the 12
answers in one session ended on ``finish: "length"``, each in the middle of a file, and after 491 s no file had
been written. OpenCode ends the turn there and reports no error.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.agents.opencode_agent as module
from contexer.agents.base import AgentTurn, Progress, TurnWatcher
from contexer.agents.opencode_agent import OpenCodeAgent
from contexer.opencode.models import (
    ExecutionStatus,
    OpenCodeExecutionResult,
    OpenCodeMessage,
    OpenCodeMessageInfo,
    OpenCodePart,
)

pytestmark = pytest.mark.anyio

MODEL = "azure/a-model"
JOB = "Build the booking page"


@pytest.fixture(autouse=True)
def quick_looks(monkeypatch: pytest.MonkeyPatch) -> None:
    original = module._ToolWatch.__init__

    def fast(self: Any, workdir: Path, interval: float = 0.05) -> None:
        original(self, workdir, interval)

    monkeypatch.setattr(module._ToolWatch, "__init__", fast)


class _Server:
    """An `opencode serve` that answers each prompt with the next of ``answers``: how the answer ended, and the files
    it wrote before that. The last one is repeated."""

    def __init__(self, *answers: tuple[str, list[str]], error: str | None = None, takes: float = 0.0) -> None:
        self.answers = list(answers)
        self.error = error
        self.takes = takes
        self.prompts: list[str] = []
        self.timeouts: list[float] = []
        self.messages: list[OpenCodeMessage] = []

    async def create_session(self, title: str, directory: str) -> SimpleNamespace:
        return SimpleNamespace(id="ses_1")

    async def get_messages(self, session_id: str) -> list[OpenCodeMessage]:
        return list(self.messages)

    async def get_status(self, session_id: str) -> None:
        return None

    async def pending_permissions(self, session_id: str, directory: str) -> list[Any]:
        return []

    async def abort(self, session_id: str) -> bool:
        return True

    def _say(self, role: str, finish: str | None, parts: list[dict[str, Any]]) -> None:
        n = len(self.messages)
        held = [OpenCodePart.model_validate({"id": f"p{n}_{k}", **part}) for k, part in enumerate(parts)]
        self.messages.append(OpenCodeMessage(info=OpenCodeMessageInfo(id=f"msg_{n}", role=role, finish=finish), parts=held))

    async def send_prompt(self, session_id: str, prompt: str, wait: bool, timeout: float) -> OpenCodeExecutionResult:
        self.prompts.append(prompt)
        self.timeouts.append(timeout)
        finish, wrote = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        self._say("user", None, [{"type": "text", "text": prompt}])
        for name in wrote:
            call = {"status": "completed", "input": {"filePath": name}}
            self._say("assistant", "tool-calls", [{"type": "tool", "tool": "write", "callID": f"c{len(self.messages)}", "state": call}])
        self._say("assistant", finish, [{"type": "step-finish", "tokens": {"input": 200, "output": 4096 if finish == "length" else 30}}])
        await asyncio.sleep(self.takes)
        status = ExecutionStatus.FAILED if self.error else ExecutionStatus.COMPLETED
        return OpenCodeExecutionResult(session_id=session_id, status=status, response_text="Done", error=self.error)


async def _turn(server: _Server, tmp_path: Path, timeout: float = 60, on_progress: Callable[[Progress], None] | None = None) -> AgentTurn:
    agent = OpenCodeAgent(model=MODEL, start_server=False)
    agent._ensure_server = lambda workdir: server  # type: ignore[method-assign,assignment,return-value]
    return await asyncio.wait_for(agent.run_turn(tmp_path, JOB, timeout=timeout, on_progress=on_progress), 20)


async def test_a_session_cut_off_once_goes_on_and_is_one_finished_turn(tmp_path: Path) -> None:
    server, seen = _Server(("length", []), ("stop", ["style.css"])), []
    turn = await _turn(server, tmp_path, on_progress=TurnWatcher(seen.append))

    assert turn.status == "completed" and not turn.stopped_early and turn.error is None
    assert len(server.prompts) == 2 and server.prompts[0] == JOB
    assert JOB not in server.prompts[1]  # the session holds the job; it is asked for smaller pieces only
    assert "smaller" in server.prompts[1] and "not saved" in server.prompts[1]
    assert turn.tool_calls == 1 and turn.usage is not None and turn.usage.calls == 2  # both parts are counted
    assert turn.usage.output == 4096 + 30
    said = [p.text for p in seen if p.kind == "notice"]
    assert len(said) == 1 and "4,096 tokens" in said[0], said


async def test_a_session_cut_off_again_with_nothing_written_ends_and_names_the_limit(tmp_path: Path) -> None:
    server = _Server(("length", []))
    turn = await _turn(server, tmp_path)

    assert turn.status == "failed" and len(server.prompts) == 2
    assert MODEL in (turn.error or "") and "output limit" in (turn.error or "") and "4,096 tokens" in (turn.error or "")
    assert "--model" in (turn.error or "") and "docs/usage.md" in (turn.error or "")  # what a person can do about it
    assert "output limit" in turn.stopped_early and turn.session_id == "ses_1"
    assert turn.usage is not None and turn.usage.calls == 2


async def test_a_session_that_wrote_a_file_since_the_last_cut_may_go_on_and_not_for_ever(tmp_path: Path) -> None:
    server = _Server(("length", ["a.css"]), ("length", ["b.css"]), ("stop", ["c.css"]))
    turn = await _turn(server, tmp_path)
    assert turn.status == "completed" and len(server.prompts) == 3

    server = _Server(("length", ["again.css"]))  # the same file each time is still a file written
    turn = await _turn(server, tmp_path)
    assert turn.status == "failed" and len(server.prompts) == 1 + module._MOST_CUTS
    assert "output limit" in turn.stopped_early
    assert turn.files_touched == ["again.css"]  # what it did write is not lost from the report


@pytest.mark.parametrize("finish", ["stop", "tool-calls", "", "unknown"])
async def test_a_turn_that_ends_otherwise_is_left_as_it_is(tmp_path: Path, finish: str) -> None:
    server = _Server((finish, []))
    turn = await _turn(server, tmp_path)
    assert turn.status == "completed" and not turn.stopped_early and server.prompts == [JOB]
    assert server.timeouts == [60]


async def test_a_cut_in_an_earlier_step_that_the_session_got_past_is_not_asked_about(tmp_path: Path) -> None:
    server = _Server(("stop", []))
    server._say("assistant", "length", [{"type": "text", "text": "an earlier turn"}])  # held before this turn began
    agent = OpenCodeAgent(model=MODEL, start_server=False)
    agent._ensure_server = lambda workdir: server  # type: ignore[method-assign,assignment,return-value]
    turn = await agent.run_turn(tmp_path, JOB, session_id="ses_1", timeout=60)
    assert turn.status == "completed" and server.prompts == [JOB]


async def test_an_error_the_server_reports_stays_the_reason(tmp_path: Path) -> None:
    server = _Server(("length", []), error="ProviderAuthError: the key was refused")
    turn = await _turn(server, tmp_path)
    assert turn.status == "failed" and turn.error == "ProviderAuthError: the key was refused" and server.prompts == [JOB]


async def test_going_on_does_not_buy_the_turn_more_time(tmp_path: Path) -> None:
    server = _Server(("length", ["a.css"]), takes=0.4)
    turn = await _turn(server, tmp_path, timeout=1.0)
    assert server.timeouts[0] == 1.0 and server.timeouts[1] < 0.7  # what is left of the turn's limit, not a new one
    assert turn.status == "failed" and turn.duration_seconds < 2.5
    assert len(server.prompts) <= 3


def test_what_the_session_is_asked_holds_nothing_of_the_run() -> None:
    # It goes into the session as it is: no path, no address, no word of a page or a file.
    assert len(module._GO_ON_SMALLER) < 500 and json.dumps(module._GO_ON_SMALLER).count("\\n") == 0
