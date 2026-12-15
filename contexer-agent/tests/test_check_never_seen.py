"""A check that fails twice as "present but not visible" while the code changed ends the run (#284).

Seen on a live run: the goal was "the sort control has a Company Z-A option", the approved check expected the
text "Company Z-A" to be visible, and the coding agent added the option on its first turn. An option of a
closed select is never visible, so the check failed the same way on all three attempts: two repair turns
were paid for that no change to the code could have won. After the second identical failure the run now ends
and says the check may be what is wrong. The coding agent is scripted; the app, the browser and the checks
are real.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.verification.near import NOT_VISIBLE
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, RecordingAgent, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

GOAL = "The sort control has a Company Z-A option"
SELECT = '<label for="sort">Sort by</label><select id="sort"><option>Newest</option><option>Company Z-A</option></select>'
OPTION_SEEN = {"id": "sort-has-z-a", "description": "The sort control offers Company Z-A", "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Company Z-A"}}]}}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _page(project: Path, extra: str) -> str:
    """The fixture's page with ``extra`` at the top of its body."""
    return (project / "index.html").read_text(encoding="utf-8").replace("<main>", f"<main>\n{extra}", 1)


def _contract(project: Path, *keep: str) -> Contract:
    """The check from the live run, approved, beside the fixture's checks named in ``keep``."""
    store = ContractStore(project)
    whole = store.load(CONTRACT_ID)
    criteria = [*(c for c in whole.criteria if c.id in keep), OPTION_SEEN]
    made = Contract.model_validate({**whole.model_dump(mode="json"), "goal": GOAL, "criteria": criteria, "approval": None}).approved_by("tester")
    store.save(made)
    return made


def _run(project: Path, agent: Any, events: list[tuple[str, str]] | None = None) -> GraphController:
    said = events if events is not None else []
    return GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=fast_runner(), on_event=lambda kind, message: said.append((kind, message)))


async def test_the_live_run_ends_after_the_second_identical_failure(project: Path) -> None:
    built = _page(project, SELECT)
    agent = RecordingAgent([{"index.html": built}, {"index.html": built + "<!-- tried again -->\n"}, {"index.html": built + "<!-- and again -->\n"}])
    outcome = await _run(project, agent).run(_contract(project))

    assert len(agent.prompts) == 2  # the third coding turn is not spent
    assert outcome.terminal == "needs_human", outcome.reason
    assert [a.outcome for a in outcome.attempts] == ["fail", "fail"]
    assert f"{CONTRACT_ID}/sort-has-z-a" in outcome.reason and "the check may be what is wrong" in outcome.reason
    assert 'text "Company Z-A" is visible' in outcome.reason and NOT_VISIBLE in outcome.reason
    assert 'it is an option of the select "Sort by"' in outcome.reason  # why, as the evidence says it


async def test_another_check_that_still_fails_keeps_the_repairs_going(project: Path) -> None:
    """A check that fails for a reason the code can fix is still repaired, as before."""
    built = _page(project, SELECT)
    turns = [{"index.html": built, "app.js": COUNT_BUG_JS}, {"app.js": COUNT_BUG_JS + "\n// try 2\n"}, {"app.js": COUNT_BUG_JS + "\n// try 3\n"}]
    agent = RecordingAgent(turns)
    outcome = await _run(project, agent).run(_contract(project, "complete-decrements"))

    assert len(agent.prompts) == 3 and outcome.terminal == "failed_checks", outcome.reason


async def test_a_failure_that_changed_between_the_attempts_gets_its_third_turn(project: Path) -> None:
    """Not on the page, then on it and not visible: the turn moved it, so the next one is still worth having."""
    built = _page(project, SELECT)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// nothing yet\n"}, {"index.html": built}, {"index.html": _page(project, "<p>Company Z-A</p>")}])
    outcome = await _run(project, agent).run(_contract(project))

    assert len(agent.prompts) == 3 and outcome.terminal == "succeeded", outcome.reason


async def test_a_repair_turn_that_changed_no_file_is_not_counted(project: Path) -> None:
    """The same failure after a turn that did nothing says nothing about the check."""
    built = _page(project, SELECT)
    agent = RecordingAgent([{"index.html": built}, {}, {"index.html": _page(project, "<p>Company Z-A</p>")}])
    outcome = await _run(project, agent).run(_contract(project))

    assert len(agent.prompts) == 3 and outcome.terminal == "succeeded", outcome.reason
