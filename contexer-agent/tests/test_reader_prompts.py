"""The Planner's and the Reviewer's prompts say to ask for several reads in one reply (#241).

The loop runs up to 25 tool calls from one reply (crew/base.py: MAX_TOOL_CALLS_PER_REPLY), and a step that
reads three files costs one sending of the conversation where three steps cost three. The prompts did not
say so. The new text is after the start of each prompt, which a provider caches from its first token.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.crew.planner import planner_prompt
from contexer.crew.reviewer import reviewer_prompt

# How each prompt began before this change. A provider caches a request from its first token, so the
# start of a system prompt is not where a new sentence goes.
PLANNER_START = (
    "You are the Planner. A coding agent is about to change a project so that a set of acceptance checks passes in a real "
    "browser. Before it starts, you read the project and write the brief a senior engineer who knows this codebase would "
    "give it. You do not change anything yourself."
)
REVIEWER_START = (
    "You are the Reviewer. A coding agent changed a project, and every acceptance check passed in a real browser. You read "
    "the change before a person does and say what a browser cannot see."
)


@pytest.mark.parametrize(("prompt", "start"), [(planner_prompt, PLANNER_START), (reviewer_prompt, REVIEWER_START)], ids=["planner", "reviewer"])
def test_the_prompt_says_to_ask_for_several_reads_in_one_reply_and_starts_as_it_did(prompt: Any, start: str) -> None:
    text = prompt()

    assert text.startswith(start)
    said = text.index("in one reply")
    assert said > len(text) // 4  # not at the start
    assert "every step sends" in text and "100 lines" in text
    assert "limited number of steps" in text and "tokens" in text[text.index("limited number of steps") :]


def test_the_planners_prompt_starts_from_the_map() -> None:
    text = planner_prompt()

    assert "map of the repository" in text
    assert text.index("map of the repository") < text.index("Stop when you can name the files")
