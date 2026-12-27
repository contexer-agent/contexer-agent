"""A limit a caller applies to an answer is said in the schema the model is sent (#247, #244).

Code caps what an agent hands in after the run: 8 items of 300 characters in a brief, 25 behaviours,
a 300-character reason. Recorded on a real repository: a Planner brief with 10 steps and 11 edge cases
lost five of them, and step one was cut mid-sentence, because nothing the model read said so. Each cap
below is a constant in code; its number must stand in the description of the field it cuts, as that
description reaches the model in the ``submit`` tool.
"""

from __future__ import annotations

import re
from types import ModuleType
from typing import Any

import pytest
from pydantic import BaseModel

from contexer.crew import AgentSpec, challenger, intent, planner, reviewer, run_agent, tester, triage
from contexer.skills import store as skills
from tests.fakes import ScriptedChatModel

pytestmark = pytest.mark.anyio

# The answer a model is sent, the field a caller cuts, and the constants it cuts by: (module, name).
CAPS: list[tuple[type[BaseModel], str, list[tuple[ModuleType, str]]]] = [
    (planner.TaskBrief, "change", [(planner, "MAX_FILES")]),
    (planner.TaskBrief, "read_first", [(planner, "MAX_FILES")]),
    (planner.TaskBrief, "reuse", [(planner, "MAX_ITEMS"), (planner, "MAX_ITEM_CHARS")]),
    (planner.TaskBrief, "order", [(planner, "MAX_ITEMS"), (planner, "MAX_ITEM_CHARS")]),
    (planner.TaskBrief, "edge_cases", [(planner, "MAX_ITEMS"), (planner, "MAX_ITEM_CHARS")]),
    (planner.TaskBrief, "keep", [(planner, "MAX_ITEMS"), (planner, "MAX_ITEM_CHARS")]),
    (planner.TaskBrief, "conventions", [(planner, "MAX_ITEMS"), (planner, "MAX_QUOTE_CHARS")]),
    (intent.IntentDraft, "behaviours", [(intent, "MAX_BEHAVIOURS"), (intent, "MAX_BEHAVIOUR_CHARS")]),
    (intent.IntentDraft, "questions", [(intent, "MAX_QUESTIONS")]),
    (intent.IntentDraft, "not_checkable", [(intent, "MAX_BEHAVIOURS"), (intent, "MAX_BEHAVIOUR_CHARS")]),
    (intent._Covering, "reason", [(intent, "MAX_BEHAVIOUR_CHARS")]),
    (triage._Choice, "reason", [(triage, "_MAX_REASON_CHARS")]),
    (challenger.Verdicts, "reason", [(challenger, "_MAX_REASON_CHARS")]),
    (reviewer.Review, "not_done", [(reviewer, "MAX_NOT_DONE")]),
    (tester.TesterSummary, "skills", [(skills, "MAX_PROPOSED")]),
    (tester.TesterSummary, "description", [(skills, "MAX_DESCRIPTION_CHARS")]),
    (tester.TesterSummary, "body", [(skills, "MAX_BODY_CHARS")]),
]
# Constants of the same modules that bound something else: what the agent is shown, how long it runs.
NOT_ABOUT_THE_ANSWER = {
    (planner, "DEFAULT_MAX_STEPS"),
    (intent, "DEFAULT_MAX_STEPS"),
    (intent, "_MAX_OUTPUT_TOKENS"),
    (intent, "MAX_CHECK_LINE"),  # a step of a saved check, as a correction is shown it (#501)
    (triage, "DEFAULT_MAX_STEPS"),
    (triage, "MAX_ASKS"),  # how often a run may ask its user: a rule of `legal_moves`, not a cut
    (triage, "_MAX_FINDINGS_CHARS"),  # the failures Triage is shown
    (triage, "_MAX_KNOWN_NAMES"),  # the changed files and check names Triage is shown (#304)
}


async def _sent(schema: type[BaseModel]) -> dict[str, Any]:
    """The ``submit`` tool as the loop sends it to a model for an agent that answers with ``schema``."""
    model = ScriptedChatModel(RuntimeError("no call is needed: the tools are bound before the first one"))
    await run_agent(AgentSpec(name="any", system_prompt="x", output_schema=schema, max_steps=1), model, [], "x", run_dir=None)
    return next(tool["function"] for tool in model.bound_schemas if tool["function"]["name"] == "submit")


def _descriptions(node: Any, field: str) -> list[str]:
    """Every description a property named ``field`` has, anywhere in a JSON schema."""
    found: list[str] = []
    if isinstance(node, dict):
        for name, value in (node.get("properties") or {}).items():
            if name == field and isinstance(value, dict):
                found.append(str(value.get("description", "")))
        for value in node.values():
            found += _descriptions(value, field)
    elif isinstance(node, list):
        for value in node:
            found += _descriptions(value, field)
    return found


async def _unsaid() -> list[str]:
    """The caps whose number is not in the description of the field they cut."""
    missing: list[str] = []
    for schema, field, caps in CAPS:
        said = " ".join(_descriptions(await _sent(schema), field))
        for module, name in caps:
            number = f"{getattr(module, name):,}"
            if not re.search(rf"(?<![\d,]){re.escape(number)}(?!\d|,\d)", said):  # the number itself, not a part of 8,000 or 18
                missing.append(f"{schema.__name__}.{field}: {name} = {number} is not in {said!r}")
    return missing


async def test_every_cap_on_an_answer_is_in_the_description_the_model_is_sent() -> None:
    assert await _unsaid() == []


async def test_a_cap_that_changes_without_its_description_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test above has teeth: a description that only happens to hold the number fails once the constant moves."""
    monkeypatch.setattr(planner, "MAX_ITEMS", planner.MAX_ITEMS + 1)
    monkeypatch.setattr(triage, "_MAX_REASON_CHARS", triage._MAX_REASON_CHARS + 50)

    unsaid = await _unsaid()

    assert any(line.startswith("TaskBrief.order: MAX_ITEMS") for line in unsaid)
    assert any(line.startswith("_Choice.reason: _MAX_REASON_CHARS") for line in unsaid)


def test_a_new_cap_constant_must_be_said_or_set_aside() -> None:
    """A limit added to the Planner, the Intent agent or Triage is in the table above, or named as not about the answer."""
    covered = {cap for _schema, _field, caps in CAPS for cap in caps} | NOT_ABOUT_THE_ANSWER
    limit = re.compile(r"^_?(MAX|MIN)_|_MAX_|_CHARS$")
    unknown = [
        f"{module.__name__}.{name}"
        for module in (planner, intent, triage)
        for name, value in vars(module).items()
        if limit.search(name) and isinstance(value, int) and (module, name) not in covered
    ]

    assert unknown == []


async def test_the_brief_says_to_put_the_most_important_first() -> None:
    """What is past the cap is cut from the end, so the order is the model's to choose."""
    sent = await _sent(planner.TaskBrief)

    for field in ("reuse", "order", "edge_cases", "keep"):
        [said] = _descriptions(sent, field)
        assert "cut" in said, field
    assert "most important first" in " ".join(_descriptions(sent, "edge_cases"))
