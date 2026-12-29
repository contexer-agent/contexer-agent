"""Without a model, the steps that Contexer prints never end in a PASS for a goal nothing tested (#538).

Tried as a new user: `contract draft` wrote a draft from fixed rules, whose one check is that the page loads, and named
`contract approve` as the next step. That warned of nothing, and `verify` then said "PASS: 1 verified" for a feature the
app does not have.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import Contract, ContractStore
from contexer.contract.models import ONLY_LOADS
from contexer.controller import RunSettings
from contexer.gate.decision import decide
from contexer.gate.models import ContractOutcome
from contexer.graph import GraphController
from contexer.llm.base import LLMNetworkError
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.workflow.criteria import GoalAnalyzer
from tests.fakes import AgentScript, submit
from tests.loop_helpers import RecordingAgent, fast_runner

GOAL = "The total also shows the tip alone"
LOADS = {"steps": [], "expect": [{"kind": "no_errors"}]}
SHOWS_THE_TIP = {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Tip"}}]}
NOTHING_ELSE = "only that the page loads without errors"


def _invoke(*args: str, **more: Any) -> tuple[int, str]:
    result = CliRunner().invoke(cli, list(args), env={"COLUMNS": "400"}, **more)
    return result.exit_code, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _contract(*checks: dict[str, Any] | None, **fields: Any) -> Contract:
    criteria = [{"id": f"c{n}", "description": f"What check {n} says", "check": check} for n, check in enumerate(checks, 1)]
    return Contract.model_validate({"id": "tip", "goal": GOAL, "criteria": criteria, "source": "llm", **fields})


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html><title>Bill</title><h1>Bill</h1>", encoding="utf-8")
    return tmp_path


def test_a_draft_without_a_model_stops_before_the_app_starts_and_saves_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the app was started for a draft that no model can write")

    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(gate_cli, "draft_on_the_app", never)
    code, said = _invoke("contract", "draft", GOAL, "--dir", str(project))
    assert code == 2
    assert "Nothing was drafted" in said and "no model is configured" in said and "`contexer setup`" in said
    assert "docs/usage.md#write-the-checks-yourself" in said
    assert "contract approve" not in said and "Weak draft" not in said
    assert ContractStore(project).list() == [] and not (project / ".contexer").exists()


def test_what_fixed_rules_wrote_is_not_approved_while_no_check_tests_the_goal(project: Path) -> None:
    """An older version left such a draft, or the model could not be reached."""
    store = ContractStore(project)
    drafted = Contract.from_analysis(GoalAnalyzer(llm_provider=None)._dynamic_rule_analysis(GOAL), "tip")
    assert drafted.source == "rules" and any(c.check for c in drafted.criteria)
    store.save(drafted)
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2
    assert "Not approved" in said and "no check of it was written for the goal" in said and NOTHING_ELSE in said
    assert "tip.json" in said and "docs/usage.md#write-the-checks-yourself" in said and "`contexer setup`" in said
    assert store.load("tip").status == "draft"
    code, said = _invoke("verify", "--contract", "tip", "--dir", str(project))
    assert code != 0 and "PASS" not in said


@pytest.mark.parametrize("source", ["rules", "llm", "user"])
def test_checks_that_a_person_added_for_the_goal_are_approved_as_before(project: Path, source: str) -> None:
    store = ContractStore(project)
    store.save(_contract(LOADS, SHOWS_THE_TIP, source=source))
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project), "--by", "ada")
    assert code == 0 and NOTHING_ELSE not in said
    assert store.load("tip").status == "approved"


@pytest.mark.parametrize(("source", "more"), [("llm", []), ("user", []), ("user", [None])], ids=["a model", "a person", "a person, and a part to judge"])
def test_a_goal_that_may_be_the_page_load_is_approved_and_the_person_is_told_what_is_tested(project: Path, source: str, more: list[None]) -> None:
    """"The page loads without errors" is a goal too, and code cannot tell whether that is all."""
    store = ContractStore(project)
    checks = _contract(LOADS, *more, goal="The page loads without errors", source=source)
    checks.criteria[0].description = "The page loads without errors"
    store.save(checks)
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project), "--by", "ada")
    assert code == 0 and NOTHING_ELSE in said and "Approved tip" in said
    assert store.load("tip").status == "approved"


def test_a_goal_that_no_check_is_left_for_is_refused_as_a_run_refuses_it(project: Path) -> None:
    store = ContractStore(project)
    store.save(_contract(LOADS, unobservable=[{"description": "The API key is rotated"}]))
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "Not approved" in said and "(1) The API key is rotated" in said and "a browser check cannot observe" in said
    assert store.load("tip").status == "draft"


def test_a_check_that_is_too_weak_for_what_it_says_is_not_called_a_goal_no_browser_can_see(project: Path) -> None:
    """The first contract of somebody without a model: "The dashboard is shown", and only that nothing errors."""
    store = ContractStore(project)
    weak = _contract(LOADS, source="user", goal="A dashboard")
    weak.criteria[0].description = "The dashboard is shown"
    store.save(weak)
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "Not approved" in said and store.load("tip").status == "draft"
    assert "(1) The dashboard is shown" in said and "it only opens a page and expects no_errors" in said
    assert "tip.json" in said and "docs/usage.md#write-the-checks-yourself" in said
    assert "cannot observe" not in said and "nothing in the app shows it" not in said


def test_a_contract_with_no_check_at_all_is_not_said_to_load_the_page(project: Path) -> None:
    ContractStore(project).save(_contract(None, source="user"))
    _code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert NOTHING_ELSE not in said


# -- a model that wrote no check that can run -----------------------------------------------------------


def _loads(*more: dict[str, Any] | None, **fields: Any) -> Contract:
    """What is saved when a model returned criteria and no usable check: a fixed rule adds the page load (`_ensure_runtime_criterion`)."""
    made = _contract(LOADS, *more, **fields)
    made.criteria[0].description = "Application loads without uncaught JavaScript exceptions or console errors"
    return made


def test_a_page_load_beside_parts_no_check_runs_for_is_not_approved(project: Path) -> None:
    store = ContractStore(project)
    store.save(_loads(None, None))
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "Not approved" in said and store.load("tip").status == "draft", said
    assert "(1) What check 2 says; (2) What check 3 says" in said and NOTHING_ELSE in said and "Fixed rules" not in said
    assert "tip.json" in said and "docs/usage.md#write-the-checks-yourself" in said


def test_a_part_that_a_model_has_to_judge_is_enough_where_the_project_lets_a_judge_block(project: Path) -> None:
    (project / "contexer.toml").write_text('[gate]\njudged = "block"\n', encoding="utf-8")
    store = ContractStore(project)
    store.save(_loads(None))
    code, _said = _invoke("contract", "approve", "tip", "--dir", str(project), "--by", "ada")
    assert code == 0 and store.load("tip").status == "approved"


def test_verify_with_a_goal_is_no_pass_for_it_either() -> None:
    why = gate_cli.goal_not_tested(_loads(None), None)
    assert why is not None and "(1) What check 2 says" in why and "does not prove the goal" in why
    assert gate_cli.goal_not_tested(_loads(), None) is None and gate_cli.goal_not_tested(_loads(SHOWS_THE_TIP, None), None) is None


# -- approved by an earlier version ---------------------------------------------------------------------

EARLIER = [pytest.param({"source": "rules"}, [], id="fixed rules"), pytest.param({"source": "llm"}, [None], id="a model without a check")]


@pytest.mark.parametrize(("fields", "more"), EARLIER)
def test_no_run_starts_on_one_that_was_approved_earlier(project: Path, fields: dict[str, Any], more: list[None]) -> None:
    store = ContractStore(project)
    store.save(_loads(*more, **fields))
    store.approve("tip", by="ada")
    turns = project / "turns.json"
    turns.write_text('[{"index.html": "<h1>Built</h1>"}]', encoding="utf-8")
    code, said = _invoke("run", "--contract", "tip", "--dir", str(project), "--agent", "scripted", "--model", str(turns), "--yes")
    assert code == 2 and "Not started" in said and NOTHING_ELSE in said and "tip.json" in said, said
    assert "Built" not in (project / "index.html").read_text(encoding="utf-8")


@pytest.mark.anyio
@pytest.mark.parametrize(("fields", "more"), EARLIER)
async def test_the_run_loop_refuses_it_whoever_hands_it_over(project: Path, fields: dict[str, Any], more: list[None]) -> None:
    """A resume, an issue's build, the checks an Intent agent drafted."""
    agent = RecordingAgent([{"index.html": "<h1>Built</h1>"}])
    outcome = await GraphController(project, agent, RunSettings()).run(_loads(*more, **fields).approved_by("ada"))
    assert outcome.terminal == "needs_human" and agent.prompts == [] and outcome.attempts == []
    assert NOTHING_ELSE in outcome.reason and "Nothing was built and nothing was spent on the coding agent" in outcome.reason


@pytest.mark.parametrize(
    ("contract", "said"),
    [(_loads(source="rules"), True), (_loads(None), True), (_loads(), False), (_loads(None, source="user"), False), (_loads(SHOWS_THE_TIP, None), False)],
    ids=["fixed rules", "a model without a check", "a model that meant it", "a person", "a check for the goal"],
)
def test_the_gate_still_passes_it_and_says_what_the_pass_is_worth(contract: Contract, said: bool) -> None:
    """A gate that was green does not turn red with an update; that its pass says nothing of the goal stands beside it."""
    rows = [
        CriterionResult(criterion_id=c.id, description=c.description, passed=True, method="assertion" if c.check else "judgment")
        for c in contract.criteria
    ]
    decision = decide([ContractOutcome(contract=contract.approved_by("ada"), verification=VerificationResult(passed=True, criteria_results=rows))])
    assert decision.outcome == "pass"
    assert any("[tip]" in line and NOTHING_ELSE in line for line in decision.caveats) is said


# -- the checks an Intent agent drafted ------------------------------------------------------------------


@pytest.mark.parametrize("only", [True, False])
def test_a_run_says_beside_its_checks_that_they_only_load_the_page(only: bool) -> None:
    out = io.StringIO()
    request = {"kind": "approve", "contract_id": "tip", "checks": ["[c1] The page loads"], "shows_little": ONLY_LOADS if only else ""}
    answer = run_cli._asker(Console(file=out, width=400, color_system=None), SimpleNamespace(stop=lambda: None), True)(request)
    assert answer["approve"] is True and (NOTHING_ELSE in " ".join(out.getvalue().split())) is only


@pytest.mark.anyio
async def test_the_run_loop_tells_it_to_whoever_approves(project: Path) -> None:
    asked: list[dict[str, Any]] = []

    def no(request: dict[str, Any]) -> dict[str, Any]:
        asked.append(request)
        return {"approve": False}

    drafts = submit(behaviours=["The page loads without errors"], checks=[{"id": "loads", "description": "The page loads without errors", "check": LOADS}])
    model = AgentScript(intent=[drafts, submit(checks=[])])
    outcome = await GraphController(project, RecordingAgent([]), RunSettings(), runner=fast_runner(), model=model, ask=no).run_goal("The page loads without errors")
    assert [request["shows_little"] for request in asked] == [ONLY_LOADS], outcome.reason


@pytest.mark.anyio
async def test_a_yes_to_checks_that_were_edited_down_to_a_page_load_builds_nothing(project: Path) -> None:
    """The checks are read again after the yes: a person can open and change them before it."""
    model = AgentScript(intent=[submit(behaviours=["The tip is shown"], checks=[{"id": "tip", "description": "The tip is shown", "check": SHOWS_THE_TIP}])])
    store = ContractStore(project)

    def edits(request: dict[str, Any]) -> dict[str, Any]:
        store.save(_loads(None).model_copy(update={"id": request["contract_id"]}))
        return {"approve": True, "by": "ada"}

    agent = RecordingAgent([])
    outcome = await GraphController(project, agent, RunSettings(), runner=fast_runner(), model=model, ask=edits).run_goal(GOAL)
    assert outcome.terminal == "needs_human" and agent.prompts == [] and NOTHING_ELSE in outcome.reason, outcome.reason
    assert [c.status for c in store.list()] == ["draft"]


def test_a_yes_in_a_run_approves_no_such_draft_either(project: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    """The model could not be reached, and the draft came from fixed rules: a coding agent would be paid for a page load."""
    down = LLMNetworkError("Network error: connection refused")
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(down, down))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = project / "turns.json"
    turns.write_text('[{"index.html": "<h1>Built</h1>"}]', encoding="utf-8")
    code, said = _invoke("run", GOAL, "--dir", str(project), "--agent", "scripted", "--model", str(turns), input="y\ny\n")
    assert code == 2 and "Not approved" in said and "no check of it was written for the goal" in said, said
    [stored] = ContractStore(project).list()
    assert stored.status == "draft" and "Built" not in (project / "index.html").read_text(encoding="utf-8")


# -- a word the goal has in quotes (#571) ------------------------------------------------------------------

QUOTED = 'The "Bill" page also shows the tip alone'


def _by_rules(goal: str = QUOTED) -> Contract:
    return Contract.from_analysis(GoalAnalyzer(llm_provider=None)._dynamic_rule_analysis(goal), "tip")


def test_a_word_that_the_page_says_already_is_no_silent_pass(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`verify` with a goal saved such a draft. "Bill" is on the page before anything is built."""
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: None)
    ContractStore(project).save(_by_rules())
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project), "--by", "ada")
    assert code == 0 and "No model wrote these checks" in said and '"Bill"' in said and "nothing tests it" in said
    rows = [CriterionResult(criterion_id=c.id, description=c.description, passed=True, method="assertion" if c.check else "judgment") for c in _by_rules().criteria]
    outcome = ContractOutcome(contract=ContractStore(project).load("tip"), verification=VerificationResult(passed=True, criteria_results=rows))
    assert any('"Bill"' in line and "pass where the page says that already" in line for line in decide([outcome]).caveats)


def test_nothing_is_said_of_checks_that_a_person_or_a_model_wrote() -> None:
    drafted = _by_rules()
    assert drafted.only_finds_quoted_words() == ["Bill"]
    added = drafted.model_copy(update={"criteria": [*drafted.criteria, *_contract(SHOWS_THE_TIP).criteria]})
    for other in (added, drafted.model_copy(update={"source": "llm"}), drafted.model_copy(update={"source": "user"}), _contract(SHOWS_THE_TIP, source="rules")):
        assert other.what_little_it_shows() == ""


def test_a_run_on_such_a_draft_says_that_there_is_no_model(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: None)
    ContractStore(project).save(_by_rules())
    turns = project / "turns.json"
    turns.write_text("[]", encoding="utf-8")
    code, said = _invoke("run", "--contract", "tip", "--dir", str(project), "--agent", "scripted", "--model", str(turns), "--yes")
    assert code == 2 and "No model is configured" in said and "did not return usable checks" not in said, said


def test_the_refusal_of_an_approved_one_says_what_its_approval_means(project: Path) -> None:
    store = ContractStore(project)
    store.save(_contract(LOADS, source="rules"))
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "earlier approval" not in said
    store.approve("tip", by="ada")
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "Its earlier approval stands" in said and "says nothing about the goal" in said
