"""An expectation with a field its kind does not read is refused when it is drafted or approved (#427).

``visible`` with ``contains: "Bread"`` was taken, the text was never looked for, and the check passed without it.
A contract that was approved with one earlier runs as before and says which part of it is not checked.

A key that no kind has is refused in the same places (#498). Seen live: a model wrote ``"negate": true`` beside the error a form
must not show when it opens. The word was dropped, and a person was asked to approve that the error is shown.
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
from contexer.verification.checks import DRAFTED, Check, Expectation, lost_its_not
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


# -- a key no kind has (#498) --------------------------------------------------------------------------

ERROR = {"text": "Enter an amount greater than 0."}
OPEN = {"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}
# The part of the check with the key, the key, and what the model has to read to put it right.
NO_KEY: list[tuple[dict[str, Any], str, str]] = [
    ({"expect": [{"kind": "visible", "target": ERROR, "negate": True}]}, "negate", "'hidden'"),
    ({"expect": [{"kind": "hidden", "target": ERROR, "not": True}]}, "not", "'visible'"),
    ({"expect": [{"kind": "checked", "target": BOX, "negated": True}]}, "negated", "'unchecked'"),
    ({"expect": [{"kind": "text", "target": ITEM, "contains": "Bread", "negate": True}]}, "negate", "'hidden'"),
    ({"expect": [{"kind": "visible", "target": ERROR, "timeout": 500}]}, "timeout", "kind, target"),
    ({"steps": [{**OPEN, "if_visible": True}]}, "if_visible", "action, target, value"),
    ({"setup": [OPEN]}, "setup", "steps, expect"),
    # Written as a note, and still a word that turns the check around. Nor is "expected: false" nothing, as "negate: false" is.
    ({"expect": [{"kind": "visible", "target": ERROR, "$not": True}]}, "$not", "'hidden'"),
    ({"expect": [{"kind": "visible", "target": ERROR, "_Negate": True}]}, "_Negate", "'hidden'"),
    ({"expect": [{"kind": "visible", "target": ERROR, "expected": False}]}, "expected", "kind, target"),
    ({"expect": [{"kind": "visible", "target": ERROR, "optional": True}]}, "optional", "kind, target"),
]


def _whole(part: dict[str, Any]) -> dict[str, Any]:
    return {"steps": [], "expect": [{"kind": "no_errors"}], **part}


@pytest.mark.parametrize(("part", "key", "told"), NO_KEY)
def test_a_draft_with_a_key_nothing_reads_is_sent_back(part: dict[str, Any], key: str, told: str) -> None:
    raw = _whole(part)
    assert parse_check("c", raw) is None
    valid, [(_id, _raw, why)] = _validated([DraftCheck(id="c", description="d", check=raw)])
    assert not valid
    assert f'"{key}" is not a key of' in why and told in why and "Value error" not in why, why


# What came back for a check with such a key, and whether it still says what the key had turned around.
TURNED: list[tuple[dict[str, Any], dict[str, Any], bool]] = [
    ({"expect": [{"kind": "visible", "target": ERROR, "negate": True}]}, {"expect": [{"kind": "visible", "target": ERROR}]}, True),
    ({"expect": [{"kind": "visible", "target": ERROR, "negate": True}]}, {"expect": [{"kind": "hidden", "target": ERROR}]}, False),
    ({"expect": [{"kind": "visible", "target": ERROR, "expected": False}]}, {"expect": [{"kind": "visible", "target": ERROR}]}, True),
    # Beside one that was right, which stays as it is.
    (
        {"expect": [{"kind": "visible", "target": ITEM}, {"kind": "visible", "target": ERROR, "$not": True}]},
        {"expect": [{"kind": "visible", "target": ITEM}, {"kind": "hidden", "target": ERROR}]},
        False,
    ),
    (
        {"expect": [{"kind": "visible", "target": ITEM}, {"kind": "visible", "target": ERROR, "$not": True}]},
        {"steps": [OPEN], "expect": [{"kind": "visible", "target": ERROR}, {"kind": "visible", "target": ITEM}]},
        True,
    ),
    # A key that says nothing about it may be dropped: that is what was asked for. So may "negate: false", which was no fault.
    ({"expect": [{"kind": "visible", "target": ERROR, "timeout": 500}]}, {"expect": [{"kind": "visible", "target": ERROR}]}, False),
    ({"expect": [{"kind": "visible", "target": ERROR, "negate": False, "timeout": 5}]}, {"expect": [{"kind": "visible", "target": ERROR}]}, False),
    ({"expect": [{"kind": "visible", "target": ERROR, "optional": False}]}, {"expect": [{"kind": "visible", "target": ERROR}]}, False),
    # Said of the whole check, it is about everything the check expects.
    ({"expect": [{"kind": "visible", "target": ERROR}], "negate": True}, {"expect": [{"kind": "visible", "target": ERROR}]}, True),
    ({"expect": "not a list", "negate": True}, {"expect": [{"kind": "visible", "target": ERROR}]}, False),
    # A kind that says "not" by itself has not lost it. Seen in the third review: a right check was thrown away.
    ({"expect": [{"kind": "hidden", "target": ERROR, "visible": False}]}, {"expect": [{"kind": "hidden", "target": ERROR}]}, False),
    ({"expect": [{"kind": "unchecked", "target": ITEM, "expected": False}]}, {"expect": [{"kind": "unchecked", "target": ITEM}]}, False),
    ({"expect": [{"kind": "count", "target": ERROR, "max": 0, "exists": False}]}, {"expect": [{"kind": "count", "target": ERROR, "max": 0}]}, False),
    ({"expect": [{"kind": "hidden", "target": ERROR}], "expected": False}, {"expect": [{"kind": "hidden", "target": ERROR}]}, False),
    # Another expectation of the draft could not be read at all: that says nothing about this one.
    (
        {"expect": [{"kind": "text", "target": ITEM}, {"kind": "visible", "target": ERROR, "negate": True}]},
        {"expect": [{"kind": "visible", "target": ERROR}, {"kind": "text", "target": ITEM, "contains": "Milk"}]},
        True,
    ),
    # "not" beside such a kind turns it around, and nobody knows what was meant: it does not count as put right.
    ({"expect": [{"kind": "hidden", "target": ERROR, "negate": True}]}, {"expect": [{"kind": "hidden", "target": ERROR}]}, True),
    ({"expect": [{"kind": "count", "target": ERROR, "min": 1, "exists": False}]}, {"expect": [{"kind": "count", "target": ERROR, "min": 1}]}, True),
]


@pytest.mark.parametrize(("raw", "answer", "still"), TURNED)
def test_an_answer_that_only_drops_the_word_not_says_the_opposite(raw: dict[str, Any], answer: dict[str, Any], still: bool) -> None:
    assert lost_its_not(_whole(raw), Check.model_validate(_whole(answer))) is still


def test_a_step_may_say_that_it_means_the_one_called_exactly_that() -> None:
    save = {"action": "click", "target": {"role": "button", "name": "Save"}}
    said = Check.model_validate(_whole({"steps": [{**save, "exactly": True}]}), context=DRAFTED)
    assert said.steps[0].describe() == 'click button "Save" (the one called exactly that)'
    assert "exactly" not in Check.model_validate(_whole({"steps": [{**save, "exactly": False}]})).model_dump_json(exclude_none=True)  # and keeps its hash
    for step in ({"action": "fill", "target": {"label": "Amount"}, "value": "1"}, {"action": "click", "target": {"text": "Save"}}, {**save, "target": {**save["target"], "within": {"role": "form"}}}):
        with pytest.raises(ValidationError, match="'exactly' belongs to a 'click'"):
            Check.model_validate(_whole({"steps": [{**step, "exactly": True}]}))


@pytest.mark.parametrize(("part", "key", "told"), NO_KEY)
def test_what_is_saved_already_loads_as_it_did(part: dict[str, Any], key: str, told: str) -> None:
    """The gate reads contracts that were approved before: such a key has been dropped from them, and the hash knows nothing of it."""
    assert Check.model_validate(_whole(part)).expect


def test_a_saved_check_with_a_dropped_key_has_the_hash_it_had() -> None:
    """Else each contract that was approved with one would have to be approved again."""
    said = {"kind": "visible", "target": ERROR}
    assert _contract({**said, "negate": True}).content_hash() == _contract(said).content_hash()


@pytest.mark.parametrize("key", ["negate", "not", "Inverted", "_negate"])
@pytest.mark.parametrize("kind", ["visible", "hidden"])
def test_not_turned_around_is_what_the_kind_says(kind: str, key: str) -> None:
    """The hint for ``negate`` is to use the opposite kind. A model that followed it for ``false`` turned a right check around."""
    said = {"kind": kind, "target": ERROR}
    assert parse_check("c", _whole({"expect": [{**said, key: False}]})) == Check.model_validate(_whole({"expect": [said]}))


@pytest.mark.parametrize("key", ["_why", "//", "$comment", "note", "comment", "description", "reason", "id", "step", "rationale", "Purpose", "covers", "behaviour"])
def test_a_note_of_the_model_s_own_is_no_misspelling(key: str) -> None:
    noted = {key: "the form is closed again"}
    raw = {"steps": [{**OPEN, **noted}], "expect": [{"kind": "hidden", "target": ERROR, **noted}], **noted}
    assert parse_check("c", raw) == Check.model_validate({"steps": [OPEN], "expect": [{"kind": "hidden", "target": ERROR}]})


def test_a_check_may_hold_its_own_id_and_name_again() -> None:
    assert parse_check("c", _whole({"id": "c", "name": "The form opens", "Title": "The form opens", "verification_method": "interactive_test"})) is not None
    assert parse_check("c", _whole({"expect": [{"kind": "visible", "target": ITEM, "name": "Bread"}]})) is None  # which item: that is the target's


def test_a_key_with_nothing_in_it_says_nothing() -> None:
    """A model that fills in a form writes ``null`` where it has nothing to say."""
    assert parse_check("c", _whole({"expect": [{"kind": "visible", "target": ITEM, "negate": None}], "steps": [{**OPEN, "timeout": None}]})) is not None


def test_the_within_of_a_step_and_the_names_a_key_has_besides_are_read() -> None:
    step = {"action": "click", "target": {"role": "button", "name": "Edit"}, "within": {"role": "listitem", "name": "Car loan"}}
    styled = [{"kind": "css", "target": ITEM, name: "color", "contains": "rgb"} for name in ("property", "css_property")]
    ticked = {"kind": "attribute", "target": BOX, "attribute": "checked", "equals": "true", "within": {"role": "list"}}
    made = parse_check("c", {"steps": [step], "expect": [*styled, ticked]})
    assert made is not None and made.steps[0].describe() == 'click button "Edit" in listitem "Car loan"'
    assert parse_check("c", {"steps": [], "expect": [{**ticked, "negate": True}]}) is None  # read as `checked`, and the key is still seen


def test_a_key_nothing_reads_in_the_comment_of_an_issue_is_refused() -> None:
    body = draft_comment(_contract({"kind": "visible", "target": ERROR}), None)
    assert '"kind": "visible"' in body
    edited = body.replace('"kind": "visible"', '"kind": "visible", "negate": true')
    with pytest.raises(IssueFlowError, match='"negate" is not a key of an expectation'):
        find_draft([_comment(edited)])
