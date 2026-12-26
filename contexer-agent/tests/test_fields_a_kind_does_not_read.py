"""An expectation with a field its kind does not read is refused when it is drafted or approved (#427).

``visible`` with ``contains: "Bread"`` was taken, the text was never looked for, and the check passed without it.
A contract that was approved with one earlier runs as before and says which part of it is not checked.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from contexer.cli import app
from contexer.contract import Contract, ContractError, ContractStore
from contexer.crew.intent import DraftCheck, _validated
from contexer.github.issues import IssueFlowError, draft_comment, find_draft
from contexer.verification.checks import DRAFTED, Check, Expectation
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import parse_check

ITEM = {"role": "listitem"}
BOX = {"role": "checkbox"}
PAGE = """<!doctype html><title>Shopping</title><ul><li>Milk</li></ul><button>Add</button>
<label><input type="checkbox" checked> Bought</label>"""

# What was written, the field nobody read, and the kind that reads it.
REFUSED: list[tuple[dict[str, Any], str, str]] = [
    ({"kind": "visible", "target": ITEM, "equals": "Bread"}, "equals", "'text'"),
    ({"kind": "visible", "target": ITEM, "contains": "Bread"}, "contains", "'text'"),
    ({"kind": "hidden", "target": {"text": "Bread"}, "matches": "Br.*"}, "matches", "'text'"),
    ({"kind": "count", "target": ITEM, "min": 1, "contains": "Bread"}, "contains", "'text'"),
    ({"kind": "count", "target": ITEM, "min": 1, "changed": True}, "changed", "'text'"),
    ({"kind": "checked", "target": BOX, "equals": "false"}, "equals", "'unchecked'"),
    ({"kind": "unchecked", "target": BOX, "equals": "false"}, "equals", "'unchecked'"),
    ({"kind": "no_errors", "contains": "failed"}, "contains", "'text'"),
    ({"kind": "text", "target": ITEM, "contains": "Milk", "min": 5}, "min", "'count'"),
    ({"kind": "visible", "target": ITEM, "max": 0}, "max", "'count'"),
    ({"kind": "text", "target": ITEM, "contains": "Milk", "attribute": "title"}, "attribute", "'attribute'"),
    ({"kind": "visible", "target": ITEM, "property": "color"}, "property", "'css'"),
    ({"kind": "url", "contains": "/", "target": ITEM}, "target", "'text'"),
]
# Every kind with all it reads.
TAKEN: list[dict[str, Any]] = [
    {"kind": "visible", "target": ITEM},
    {"kind": "count", "target": ITEM, "min": 1, "max": 3, "within": {"role": "list"}},
    {"kind": "text", "target": ITEM, "equals": "Milk", "contains": "Milk", "matches": "M", "changed": False},
    {"kind": "value", "target": BOX, "changed": True},
    {"kind": "attribute", "target": ITEM, "attribute": "title", "equals": "Milk"},
    {"kind": "attribute", "target": BOX, "attribute": "checked", "equals": "true"},  # read as `checked`
    {"kind": "css", "target": ITEM, "property": "color", "contains": "rgb"},
    {"kind": "order", "target": ITEM, "attribute": "data-date", "by": "date"},
    {"kind": "url", "contains": "/"},
    {"kind": "title", "equals": "Shopping"},
    {"kind": "status", "equals": "200"},
    {"kind": "body", "contains": "Milk"},
    {"kind": "no_errors"},
    {"kind": "visible", "target": ITEM, "contains": None, "min": None},
]


def _steps(expect: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"action": "request", "value": "GET /"}] if expect["kind"] in ("status", "body") else []


@pytest.mark.parametrize(("expect", "field", "kind"), REFUSED)
def test_a_draft_with_a_field_its_kind_does_not_read_is_sent_back(expect: dict[str, Any], field: str, kind: str) -> None:
    raw = {"steps": [], "expect": [expect]}
    assert parse_check("c", raw) is None
    valid, [(_id, _raw, why)] = _validated([DraftCheck(id="c", description="d", check=raw)])
    assert not valid
    assert f"'{expect['kind']}'" in why and field in why and kind in why, why
    assert why.startswith("expect.0: ") and "Value error" not in why


@pytest.mark.parametrize("expect", TAKEN)
def test_what_a_kind_reads_is_taken(expect: dict[str, Any]) -> None:
    assert parse_check("c", {"steps": _steps(expect), "expect": [expect]}) is not None


def _contract(*expect: dict[str, Any]) -> Contract:
    criterion = AcceptanceCriterion(id="bread", description="Bread is on the list", check=Check.model_validate({"steps": [], "expect": list(expect)}))
    return Contract(id="bread-is-added", goal="Bread is added", criteria=[criterion], source="user")


@pytest.mark.parametrize(("expect", "field", "kind"), REFUSED)
def test_one_written_by_hand_is_not_approved(tmp_path: Path, expect: dict[str, Any], field: str, kind: str) -> None:
    store = ContractStore(tmp_path)
    store.save(_contract({"kind": "title", "contains": "Shop"}, expect))
    result = CliRunner().invoke(app, ["contract", "approve", "bread-is-added", "--dir", str(tmp_path)])
    said = " ".join(result.output.split())
    assert result.exit_code == 3 and store.load("bread-is-added").status == "draft"
    assert "bread" in said and "criterion 1 (bread), expectation 2:" in said and field in said and kind in said and "Traceback" not in said


def test_one_that_was_approved_before_runs_and_says_what_is_not_checked(tmp_path: Path) -> None:
    store = ContractStore(tmp_path)
    store.save(_contract({"kind": "visible", "target": ITEM, "contains": "Bread"}).approved_by("Kim"))
    contract = store.load("bread-is-added")
    assert contract.status == "approved" and contract.criteria[0].check is not None
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(tmp_path) as server:
        [result] = asyncio.run(CheckRunner().run(server.url, [("bread", contract.criteria[0].check)]))
    assert result.passed
    assert result.outcomes[0].description == 'any listitem is visible (not checked: contains "Bread")'
    assert store.approve("bread-is-added").status == "approved"  # the same content was approved already
    listed = CliRunner().invoke(app, ["contract", "show", "bread-is-added", "--dir", str(tmp_path)])
    assert 'not checked: contains "Bread"' in " ".join(listed.output.split())


def test_changed_afterwards_it_has_to_be_approved_like_a_new_one(tmp_path: Path) -> None:
    store = ContractStore(tmp_path)
    contract = _contract({"kind": "visible", "target": ITEM, "contains": "Bread"}).approved_by("Kim")
    store.save(contract)
    path = store.path_for(contract.id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["criteria"][0]["check"]["expect"][0]["contains"] = "Butter"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert store.load(contract.id).status == "modified"
    with pytest.raises(ContractError, match="contains"):
        store.approve(contract.id)


def test_checks_edited_in_the_comment_of_an_issue_are_refused_with_the_reason() -> None:
    kept, edited, without = (
        draft_comment(_contract(expect), None)
        for expect in ({"kind": "visible", "target": ITEM}, {"kind": "visible", "target": ITEM, "contains": "Bread"}, {"kind": "count", "target": ITEM, "min": 1})
    )
    assert find_draft([_comment(kept)])[1].criteria
    with pytest.raises(IssueFlowError, match="'visible' expectation has no use for contains"):
        find_draft([_comment(edited)])
    with pytest.raises(IssueFlowError, match="needs min or max"):  # and not "1 validation error for Contract"
        find_draft([_comment(without.replace('"min": 1', '"min": null'))])


def _comment(body: str) -> dict[str, Any]:
    return {"id": 1, "body": body, "user": {"login": "github-actions[bot]", "type": "Bot"}}


@pytest.mark.parametrize(
    ("expect", "said"),
    [
        ({"kind": "count", "target": ITEM, "min": 1, "equals": "2", "changed": True}, 'at least 1 × any listitem (not checked: equals "2" and changes)'),
        ({"kind": "text", "target": ITEM, "contains": "Milk", "min": 5, "max": 6}, 'text of any listitem contains "Milk" (not checked: min 5 and max 6)'),
        ({"kind": "checked", "target": BOX, "equals": "false"}, 'any checkbox is checked (not checked: equals "false")'),
        ({"kind": "text", "target": ITEM, "contains": "Milk"}, 'text of any listitem contains "Milk"'),
        ({"kind": "order", "target": ITEM, "attribute": "data-date"}, 'attribute "data-date" of any listitem in ascending order by text'),
    ],
)
def test_the_line_of_an_expectation_names_each_part_that_is_not_checked(expect: dict[str, Any], said: str) -> None:
    assert Expectation.model_validate(expect).describe() == said


def test_the_refusal_is_for_new_checks_only() -> None:
    written = {"kind": "visible", "target": ITEM, "contains": "Bread"}
    assert Expectation.model_validate(written).contains == "Bread"
    with pytest.raises(ValidationError):
        Expectation.model_validate(written, context=DRAFTED)
