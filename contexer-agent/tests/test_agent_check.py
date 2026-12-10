"""An answer that fits its shape can still be one the caller will discard: ``AgentSpec.check`` says so (#247).

A caller filters an agent's answer after the run: a file that is not there, a move that is not allowed.
Before, the model was told "Accepted." and the part was dropped in silence, though steps were left.
``check`` is the caller's own filter, asked while the model can still act on it. It never replaces the
filter: on a last step the answer is taken as it is and the caller filters as it always did.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel

from contexer.crew import AgentSpec, run_agent
from contexer.crew.base import MAX_CORRECTIONS
from contexer.crew.transcript import read_transcript
from tests.fakes import ScriptedChatModel, calls, says, submit

pytestmark = pytest.mark.anyio

FILES = ("app.js", "index.html")


class Pick(BaseModel):
    """What the test agent hands in."""

    file: str
    why: str = ""


def _there(answer: BaseModel) -> str:
    """The caller's filter: a file the project does not have is a problem."""
    assert isinstance(answer, Pick)
    return "" if answer.file in FILES else f"there is no file '{answer.file}'. The files are: {', '.join(FILES)}"


def _spec(**overrides: Any) -> AgentSpec:
    values: dict[str, Any] = {"name": "picker", "system_prompt": "You pick a file.", "output_schema": Pick, "check": _there}
    return AgentSpec(**{**values, **overrides})


@tool
def look(page: str) -> str:
    """Describe a page of the app."""
    return f"{page}: a list with 2 tasks"


async def test_a_problem_from_the_check_comes_back_as_a_correction_and_the_second_answer_is_used(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(file="nope.js"), submit(file="app.js", why="it holds the list"))
    result = await run_agent(_spec(), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.output == Pick(file="app.js", why="it holds the list")
    assert (result.steps, result.corrections) == (2, 1)
    # The model was told what was wrong and what to do, under the id of the call it made.
    correction = model.seen[1][-1]
    assert isinstance(correction, ToolMessage) and correction.status == "error"
    assert "there is no file 'nope.js'" in str(correction.content) and "app.js, index.html" in str(correction.content)
    assert "`submit`" in str(correction.content) and "Accepted" not in str(correction.content)
    # A reader of the transcript sees the refusal and why.
    [refused] = [event for event in read_transcript(tmp_path / "agents" / "picker.jsonl") if event["event"] == "check"]
    assert refused["step"] == 1 and "nope.js" in refused["problem"]


async def test_an_answer_written_as_text_is_checked_too(tmp_path: Path) -> None:
    model = ScriptedChatModel(says('{"file": "nope.js"}'), submit(file="index.html"))
    result = await run_agent(_spec(), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.output == Pick(file="index.html")
    correction = model.seen[1][-1]
    assert isinstance(correction, HumanMessage) and "there is no file 'nope.js'" in str(correction.content)


async def test_on_a_last_step_the_first_answer_is_accepted_and_the_caller_filters(tmp_path: Path) -> None:
    """Told to hand in, the model has no step left to act on a correction: what it read must not be lost."""
    model = ScriptedChatModel(calls(("look", {"page": "home"})), submit(file="nope.js", why="read one page"))
    result = await run_agent(_spec(max_steps=2), model, [look], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.told_to_hand_in == "steps"
    assert result.output == Pick(file="nope.js", why="read one page") and result.corrections == 0


async def test_past_its_token_mark_the_first_answer_is_accepted_too(tmp_path: Path) -> None:
    model = ScriptedChatModel(calls(("look", {"page": "home"}), tokens=(900, 200)), submit(file="nope.js"))
    result = await run_agent(_spec(max_steps=9, hand_in_at_tokens=1_000), model, [look], "Pick.", run_dir=tmp_path)

    assert result.status == "ok" and result.told_to_hand_in == "tokens" and result.output == Pick(file="nope.js")


async def test_an_agent_with_no_tools_is_not_corrected_on_the_last_step_it_is_allowed(tmp_path: Path) -> None:
    """It is never told to hand in, and a correction nobody can answer would only throw the answer away."""
    model = ScriptedChatModel(submit(file="nope.js"), submit(file="still-nope.js"))
    result = await run_agent(_spec(max_steps=2), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.output == Pick(file="still-nope.js")
    assert (result.steps, result.corrections) == (2, 1)


async def test_a_model_that_repeats_the_refused_answer_runs_out_of_corrections(tmp_path: Path) -> None:
    """A check is no way around the limit on mistakes in a row: the run ends as it does for any other mistake."""
    model = ScriptedChatModel(*[submit(file="nope.js")] * 6)
    result = await run_agent(_spec(max_steps=10), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "invalid_output" and result.output is None
    assert result.corrections == MAX_CORRECTIONS and len(model.seen) == MAX_CORRECTIONS + 1
    assert "there is no file 'nope.js'" in result.error


async def test_the_check_is_asked_only_about_an_answer_that_fits_the_shape(tmp_path: Path) -> None:
    asked: list[BaseModel] = []

    def check(answer: BaseModel) -> str:
        asked.append(answer)
        return ""

    model = ScriptedChatModel(submit(why="no file named"), submit(file="app.js"))
    result = await run_agent(_spec(check=check), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and asked == [Pick(file="app.js")]


async def test_a_check_that_raises_does_not_end_the_run(tmp_path: Path) -> None:
    """The check is the caller's code. If it breaks, the answer is taken as before and the caller's filter still runs."""

    def check(answer: BaseModel) -> str:
        raise RuntimeError("the filter broke")

    model = ScriptedChatModel(submit(file="nope.js"))
    result = await run_agent(_spec(check=check), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.output == Pick(file="nope.js") and result.corrections == 0


async def test_a_secret_in_the_problem_is_masked_before_the_model_reads_it(tmp_path: Path) -> None:
    def check(answer: BaseModel) -> str:
        return "the file is not there (the page showed hunter2-password)"

    model = ScriptedChatModel(submit(file="nope.js"), submit(file="nope.js"))
    await run_agent(_spec(check=check, max_steps=2), model, [], "Pick.", run_dir=tmp_path, secrets=["hunter2-password"])

    assert "hunter2-password" not in str(model.seen[1][-1].content)
    assert "hunter2-password" not in (tmp_path / "agents" / "picker.jsonl").read_text(encoding="utf-8")


async def test_without_a_check_an_answer_that_fits_is_accepted_as_before(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(file="nope.js"))
    result = await run_agent(_spec(check=None), model, [], "Pick the file.", run_dir=tmp_path)

    assert result.status == "ok" and result.output == Pick(file="nope.js")
