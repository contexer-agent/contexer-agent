"""An agent is told when three steps are left, where it reads it: at the end of what it just got back (#247).

The system prompt gives the step cap once. In two recorded runs the Planner read until the notice of
its last step, and handed in what it could write in one call. The line goes on the end of the last
tool result of the step that leaves three: a message the model has not been sent yet, so nothing a
provider has cached changes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage, messages_to_dict
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from contexer.crew import AgentSpec, base, run_agent
from contexer.crew.base import STEPS_LEFT_NOTICE
from contexer.crew.transcript import read_transcript
from tests.fakes import ScriptedChatModel, calls, says, submit

pytestmark = pytest.mark.anyio


class Verdict(BaseModel):
    """What the test agent hands in."""

    summary: str
    bugs: int = Field(ge=0)


def _spec(**overrides: Any) -> AgentSpec:
    values: dict[str, Any] = {"name": "tester", "system_prompt": "You test web apps.", "output_schema": Verdict}
    return AgentSpec(**{**values, **overrides})


@tool
def look(page: str) -> str:
    """Describe a page of the app."""
    return f"{page}: a list with 2 tasks"


def _reads(count: int) -> list[AIMessage]:
    return [calls(("look", {"page": f"p{i}"})) for i in range(count)]


def _told(messages: list[BaseMessage]) -> list[BaseMessage]:
    return [message for message in messages if "steps left" in str(message.content)]


def _bytes(messages: list[BaseMessage]) -> list[bytes]:
    """Each message as bytes, without the id LangChain gives a reply for its own tracing (new at every run, never sent)."""
    items = messages_to_dict(messages)
    for item in items:
        item["data"].pop("id", None)
    return [json.dumps(item, sort_keys=True).encode() for item in items]


def test_the_line_names_the_steps_left_and_what_the_last_one_is_for() -> None:
    assert "3 steps left" in STEPS_LEFT_NOTICE and "`submit`" in STEPS_LEFT_NOTICE
    assert len(STEPS_LEFT_NOTICE) < 120  # a line, not a paragraph: it is sent again at every later step


async def test_the_last_tool_result_of_the_step_that_leaves_three_ends_with_the_line(tmp_path: Path) -> None:
    model = ScriptedChatModel(*_reads(7), submit(summary="seven pages read", bugs=0))
    result = await run_agent(_spec(max_steps=8), model, [look], "Go.", run_dir=tmp_path)

    assert result.status == "ok"
    # Step 5 of 8 leaves three (6, 7 and the last). Its result is the last message of the 6th request.
    told = model.seen[5][-1]
    assert isinstance(told, ToolMessage) and told.status == "success"
    assert str(told.content) == "p4: a list with 2 tasks" + STEPS_LEFT_NOTICE
    # Not before, and on no other message after.
    assert not any(_told(request) for request in model.seen[:5])
    assert all(_told(request) == [request[len(model.seen[5]) - 1]] for request in model.seen[5:])
    [line] = [event for event in read_transcript(tmp_path / "agents" / "tester.jsonl") if event["event"] == "steps_left"]
    assert (line["step"], line["left"]) == (5, 3) and "submit" in line["message"]


async def test_only_the_last_result_of_that_step_carries_the_line(tmp_path: Path) -> None:
    both = calls(("look", {"page": "a"}), ("look", {"page": "b"}))
    model = ScriptedChatModel(*_reads(4), both, submit(summary="read", bugs=0))
    await run_agent(_spec(max_steps=8), model, [look], "Go.", run_dir=tmp_path)

    first, second = model.seen[5][-2:]
    assert str(first.content) == "a: a list with 2 tasks" and str(second.content) == "b: a list with 2 tasks" + STEPS_LEFT_NOTICE


async def test_the_messages_sent_before_are_the_same_bytes_with_and_without_the_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider caches a request by its prefix. The line is on a message it has not seen, and changes no other."""

    async def requests() -> list[list[BaseMessage]]:
        model = ScriptedChatModel(*_reads(7), submit(summary="seven pages read", bugs=0))
        await run_agent(_spec(max_steps=8), model, [look], "Go.", run_dir=None)
        return model.seen

    with_line = await requests()
    monkeypatch.setattr(base, "STEPS_LEFT_MIN_STEPS", 1_000)  # no agent is that long: the line is never added
    without = await requests()

    assert not any(_told(request) for request in without)
    at = len(with_line[5]) - 1  # where the result that carries the line stands
    for told, plain in zip(with_line, without, strict=True):
        ours, theirs = _bytes(told), _bytes(plain)
        assert ours[:at] == theirs[:at] and ours[at + 1 :] == theirs[at + 1 :]
    # Within one run, each request begins with the request before it, byte for byte: nothing sent is rewritten.
    for earlier, later in zip(with_line, with_line[1:], strict=False):
        assert _bytes(later)[: len(earlier)] == _bytes(earlier)
    assert str(with_line[5][at].content) == str(without[5][at].content) + STEPS_LEFT_NOTICE


async def test_a_short_agent_and_an_agent_without_tools_are_not_told(tmp_path: Path) -> None:
    short = ScriptedChatModel(*_reads(6), submit(summary="six pages read", bugs=0))
    await run_agent(_spec(max_steps=7), short, [look], "Go.", run_dir=tmp_path)
    assert not any(_told(request) for request in short.seen)

    talks = ScriptedChatModel(*[says("Let me think.")] * 3)
    await run_agent(_spec(max_steps=8), talks, [], "Go.", run_dir=tmp_path)
    assert not any(_told(request) for request in talks.seen)


async def test_a_step_with_no_tool_result_gets_no_line_and_ends_nothing(tmp_path: Path) -> None:
    """The step that leaves three was talk: it is answered as talk always is, and no message is invented for the line."""
    model = ScriptedChatModel(*_reads(4), says("Let me think."), *_reads(2), submit(summary="read", bugs=0))
    result = await run_agent(_spec(max_steps=8), model, [look], "Go.", run_dir=tmp_path)

    assert result.status == "ok" and not any(_told(request) for request in model.seen)


async def test_an_agent_that_hands_in_before_then_never_sees_it(tmp_path: Path) -> None:
    model = ScriptedChatModel(*_reads(2), submit(summary="two pages read", bugs=0))
    result = await run_agent(_spec(max_steps=12), model, [look], "Go.", run_dir=tmp_path)

    assert result.status == "ok" and not any(_told(request) for request in model.seen)
