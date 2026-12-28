"""Without a model, the steps that Contexer prints never end in a PASS for a goal nothing tested (#538).

Tried as a new user: `contract draft` wrote a draft from fixed rules, whose one check is that the page loads, and named
`contract approve` as the next step. That warned of nothing, and `verify` then said "PASS: 1 verified" for a feature the
app does not have.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import Contract, ContractStore
from contexer.llm.base import LLMNetworkError
from contexer.workflow.criteria import GoalAnalyzer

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
    assert "Not approved" in said and "no check of it tests the goal" in said and NOTHING_ELSE in said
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


@pytest.mark.parametrize("source", ["llm", "user"])
def test_a_goal_that_may_be_the_page_load_is_approved_and_the_person_is_told_what_is_tested(project: Path, source: str) -> None:
    """"The page loads without errors" is a goal too, and code cannot tell whether that is all."""
    store = ContractStore(project)
    checks = _contract(LOADS, None, goal="The page loads without errors", source=source)
    checks.criteria[0].description = "The page loads without errors"
    store.save(checks)
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project), "--by", "ada")
    assert code == 0 and NOTHING_ELSE in said and "Approved tip" in said
    assert store.load("tip").status == "approved"


@pytest.mark.parametrize(
    ("fields", "named"),
    [({"unobservable": [{"description": "The API key is rotated"}]}, "(1) The API key is rotated"), ({"source": "user"}, "(1) What check 1 says")],
    ids=["a part was set aside", "a page load under another description"],
)
def test_a_goal_that_no_check_is_left_for_is_refused_as_a_run_refuses_it(project: Path, fields: dict[str, Any], named: str) -> None:
    store = ContractStore(project)
    store.save(_contract(LOADS, **fields))
    code, said = _invoke("contract", "approve", "tip", "--dir", str(project))
    assert code == 2 and "Not approved" in said and named in said
    assert store.load("tip").status == "draft"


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
    assert code == 2 and "Not approved" in said and "no check of it tests the goal" in said, said
    [stored] = ContractStore(project).list()
    assert stored.status == "draft" and "Built" not in (project / "index.html").read_text(encoding="utf-8")
