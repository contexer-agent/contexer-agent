"""A run does not have the app repaired for a value that was never on the page (#404).

The check edits one loan and expects "Rate 0%" of another, which has always said 6%. A program sees that the page said the
same before the change. So the check is doubted: no coding turn is spent on it, and a person is told which text to
correct. The coding agent and the models are scripted; the app, the browser and the checks are real.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.graph import GraphController
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import GOAL, OPEN, SAVE, STUDENT, check, fill, shows
from tests.loop_helpers import fast_runner

pytestmark = pytest.mark.anyio

WRONG = "Balance $20,000 | Rate 0%"
EDIT = [OPEN, fill("Loan name", "q1 atlas"), fill("Loan amount", "8123"), fill("Interest rate", "5.1"), SAVE]
OTHERS = check("others-stay", "The other loan stays as it is", EDIT, [shows("q1 atlas"), shows("Student loan"), shows(WRONG)])
SAVES = check("saves", "Save updates the loan", EDIT, [shows("Balance $8,123 | Rate 5.1%")])


def _project(tmp_path: Path, *checks: dict[str, Any]) -> tuple[Path, Contract | None]:
    root = loan_page.project(tmp_path / "loans")
    if not checks:
        return root, None
    store = ContractStore(root)
    criteria = [{**c, "verification_method": "interactive_test"} for c in checks]
    store.save(Contract.model_validate({"version": 1, "id": "loans", "goal": GOAL, "criteria": criteria}))
    return root, store.approve("loans", by="test")


def _run(root: Path, agent: ScriptedAgent, events: list[str], **kwargs: Any) -> GraphController:
    settings = RunSettings(max_repair_rounds=2, review=False)
    return GraphController(root, agent, settings, runner=fast_runner(), on_event=lambda _kind, said: events.append(said), **kwargs)


async def test_an_approved_check_with_a_value_the_page_never_had_is_not_repaired(tmp_path: Path) -> None:
    root, made = _project(tmp_path, SAVES, OTHERS)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit()}] * 3), list[str]()
    outcome = await _run(root, agent, events).run(made)

    assert len(agent.prompts) == 1, outcome.reason  # nothing was repaired for it
    assert outcome.terminal == "needs_human" and outcome.final is not None
    assert outcome.doubted_checks.keys() == {"loans/others-stay"}
    assert "that none of its steps acts on" in outcome.reason and "said the same before the change" in outcome.reason
    assert (outcome.final.decision.verified, outcome.final.decision.total) == (1, 2)  # nothing was passed or dropped
    # The person sees both texts, and the files of the attempt are the ones that are left.
    [failed] = [r for o in outcome.final.contracts for r in o.verification.criteria_results if r.verdict != "verified"]  # type: ignore[union-attr]
    assert failed.check_result is not None and STUDENT[1] in failed.check_result.outcomes[-1].actual
    assert "Edit Car loan" in (root / "index.html").read_text(encoding="utf-8")
    assert sum("on the code as it was found" in said and "replayed once" in said for said in events) == 1


async def test_a_check_drafted_in_the_run_is_compared_with_the_page_it_was_drafted_from(tmp_path: Path) -> None:
    """The page was read before the change, so nothing has to be replayed on the old code."""
    root, _none = _project(tmp_path)
    model = AgentScript(intent=[submit(behaviours=["A loan can be corrected"], checks=[SAVES, OTHERS])] * 3)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit()}] * 3), list[str]()

    outcome = await _run(root, agent, events, model=model, ask=lambda _request: {"approve": True}).run_goal(GOAL)
    assert len(agent.prompts) == 1, outcome.reason
    assert outcome.terminal == "needs_human" and len(outcome.doubted_checks) == 1
    assert not any("replayed once on the code" in said for said in events)


async def test_a_row_the_change_broke_is_repaired(tmp_path: Path) -> None:
    right = check("others-stay", "The other loan stays as it is", EDIT, [shows("q1 atlas"), shows(STUDENT[1])])
    root, made = _project(tmp_path, right)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit("0%")}, {"index.html": loan_page.with_edit()}]), list[str]()
    outcome = await _run(root, agent, events).run(made)
    assert len(agent.prompts) == 2 and outcome.terminal == "succeeded", outcome.reason
    assert not outcome.doubted_checks


async def test_a_feature_that_does_nothing_is_repaired_whatever_the_other_row_says(tmp_path: Path) -> None:
    """Nothing the check expects of its own row holds: the app did not do it, and that comes first."""
    root, made = _project(tmp_path, check("others-stay", "Only that loan changes", EDIT, [shows("q1 atlas"), shows(WRONG)]))
    dead = "const b=document.createElement('button');b.textContent='Edit Car loan';document.body.append(b)"
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit(script=dead)}, {"index.html": loan_page.with_edit()}] * 2), list[str]()
    outcome = await _run(root, agent, events).run(made)
    assert len(agent.prompts) == 2 and outcome.terminal == "needs_human", outcome.reason
