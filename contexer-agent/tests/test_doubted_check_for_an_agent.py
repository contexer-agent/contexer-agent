"""What an agent that asks through MCP or the stop hook reads of a check only a person can judge (#398).

A dialog with a button "Delete" opens and closes, and the check expects "Delete" to be gone. The button "Delete Milk" was
there from the start, and no step acted on it. Whether the page is right is not known (``CheckResult.in_doubt``). An agent that was shown this failure as one to fix changed a right page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from contexer.contract import Contract, ContractStore
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.integrations.mcp_server import build_server
from contexer.integrations.replay import verdict
from contexer.integrations.stop_hook import answer_stop, claude_code_output, opencode_output
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from tests.loop_helpers import fast_runner

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Shop</title><link rel="icon" href="data:,"></head>
<body><h1>Shopping list</h1><button>Clean up</button><p>Milk <button>Delete Milk</button></p>
<div id="dialog"></div><script>
  const dialog = document.getElementById("dialog");
  document.addEventListener("click", ({ target }) => {
    if (target.textContent === "Clean up") dialog.innerHTML = "<button>Delete</button><button>Cancel</button>";
    if (target.textContent === "Cancel") dialog.innerHTML = "";
  });
</script></body></html>"""
WHY = "what still holds a name it expects to be gone was there before its steps"
CLICK = [{"action": "click", "target": {"role": "button", "name": name}} for name in ("Clean up", "Cancel")]
DOUBTED = {
    "id": "no-delete",
    "description": "The dialog closes",
    "verification_method": "interactive_test",
    "check": {"steps": CLICK, "expect": [{"kind": "hidden", "target": {"role": "button", "name": "Delete"}}]},
}
BROKEN = {
    "id": "says-ready",
    "description": "The page says it is ready",
    "verification_method": "interactive_test",
    "check": {"steps": CLICK, "expect": [{"kind": "visible", "target": {"text": "Ready to order"}}]},
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _project(folder: Path, *criteria: dict[str, Any]) -> Path:
    (folder / "index.html").write_text(PAGE, encoding="utf-8")
    contract = Contract.model_validate({"id": "shop", "goal": "A dialog that closes", "criteria": list(criteria)})
    ContractStore(folder).save(contract.approved_by("tester"))
    return folder


async def _asked(project: Path) -> str:
    async with Client(build_server(project, runner=fast_runner())) as client:
        result = await client.call_tool("contexer_verify", {})
    return "\n".join(block.text for block in result.content if getattr(block, "type", "") == "text")


def _tells_nothing_of_the_page(text: str) -> None:
    for seen in ("Delete Milk", 'button "Delete"', "holds that name", "Shopping list"):
        assert seen not in text, text


@pytest.mark.anyio
async def test_mcp_asks_to_fix_only_the_check_that_plainly_failed(tmp_path: Path) -> None:
    text = await _asked(_project(tmp_path, DOUBTED, BROKEN))

    assert text.startswith("FAIL: 0 verified, 2 refuted")
    told, browser = text.split("What the browser saw:")
    assert "Not done: fix what is below." in told and "call contexer_verify again" in told
    assert f"[no-delete] The dialog closes: {WHY}." in told and "A person has to decide" in told
    assert "[says-ready]" in browser and "Ready to order" in browser and "expected:" in browser
    assert "no-delete" not in browser
    assert "holds that name" not in text and "The dialog closes: " in text


@pytest.mark.anyio
async def test_mcp_asks_for_no_change_when_only_a_person_can_judge(tmp_path: Path) -> None:
    text = await _asked(_project(tmp_path, DOUBTED))

    assert text.startswith("FAIL: 0 verified, 1 refuted") and "passed" not in text.replace("did not pass", "")
    assert "fix what is below" not in text and "call contexer_verify again" not in text
    assert "Nothing is left for you to change" in text and "not proven" in text
    assert f"[no-delete] The dialog closes: {WHY}." in text
    assert "contexer contract approve shop" in text  # what the person can do
    assert "report.html" in text
    _tells_nothing_of_the_page(text)


def test_the_stop_hook_does_not_send_the_agent_back_for_it(tmp_path: Path) -> None:
    project = _project(tmp_path, DOUBTED)
    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block and not answer.gave_up
    assert "NOT proven" in answer.message and f"[no-delete] The dialog closes: {WHY}." in answer.message
    _tells_nothing_of_the_page(answer.message)
    assert '"decision"' not in claude_code_output(answer) and '"refuse": false' in opencode_output(answer)

    again = answer_stop(project, {"session_id": "s1"}, make_runner=lambda: pytest.fail("nothing changed, and it was replayed"))
    assert not again.block and "NOT proven" in again.message and "person" in again.message


def test_the_stop_hook_still_holds_an_agent_for_a_check_that_plainly_failed(tmp_path: Path) -> None:
    answer = answer_stop(_project(tmp_path, DOUBTED, BROKEN), {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block and "You are not done" in answer.message
    assert "Ready to order" in answer.message and f"[no-delete] The dialog closes: {WHY}." in answer.message
    assert "holds that name" not in answer.message


# -- what else can be wrong beside it, with no browser -------------------------------------------------------------------


def _result(*others: ContractOutcome, approved: bool = True, advisory: bool = False) -> RunResult:
    contract = Contract.model_validate({"id": "shop", "goal": "A dialog that closes", "criteria": [DOUBTED]})
    contract = contract.approved_by("tester") if approved else contract
    seen = CheckResult(
        criterion_id="no-delete",
        passed=False,
        outcomes=[ExpectationOutcome(description="d", passed=False, actual="what the page had", held_before=True)],
        ui_at_failure='- button "Delete Milk"',
    )
    rows = [CriterionResult(criterion_id="no-delete", description="The dialog closes", passed=False, evidence="what the page had", method="assertion", check_result=seen)]
    if advisory:
        rows.append(CriterionResult(criterion_id="nice", description="It looks nice", passed=False, evidence="nobody looked"))
    outcomes = [ContractOutcome(contract=contract, verification=VerificationResult(passed=False, criteria_results=rows)), *others]
    return RunResult(run_id="r", project_dir="", started_at="", contracts=outcomes, decision=decide(outcomes), server_log_tail="GET /items 200")


def test_an_advisory_criterion_beside_it_gives_the_agent_nothing_to_do() -> None:
    result = _result(advisory=True)
    text = verdict(result, then="Ask again.")
    assert "fix what is below" not in text
    assert "what the page had" not in text and "GET /items" not in text


@pytest.mark.parametrize("kind", ["another contract broke", "not approved"])
def test_whatever_else_is_wrong_is_still_asked_for(kind: str) -> None:
    other = Contract.model_validate({"id": "other", "goal": "g", "criteria": [BROKEN]}).approved_by("tester")
    result = _result(ContractOutcome(contract=other, error="it could not be replayed")) if kind.startswith("another") else _result(approved=False)
    text = verdict(result, then="Ask again.")
    assert result.decision.outcome != "pass"
    assert "Not done: fix what is below. Ask again." in text
    assert ("it could not be replayed" if kind.startswith("another") else "is a draft") in text
    assert "what the page had" not in text and WHY in text
