"""Checks that pass whatever the code does are flagged where they are read, before anybody approves them.

Seen in a live run: four of eight drafted checks could not fail. One typed into a box, cleared it and
expected the box to be empty; one selected three sort orders and expected the last one to be selected; one
pressed a chip twice and expected it not to be pressed; one typed a filter, pressed "Clear filters" and
expected the box to be empty, never looking at the empty state it was written for. The approval showed
them like any other check. Code reads the check now and says so. It flags; a person still decides.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.cli.gate_cli import print_checklist
from contexer.contract import Contract, ContractStore
from contexer.contract.lint import ONLY_NO_ERRORS, READS_BACK, UNDONE, check_flags, contract_flags, flagged_lines
from contexer.verification.checks import Check
from tests.fakes import AgentScript, submit
from tests.loop_helpers import CONTRACT_ID, GOAL, GOOD_JS, contract_checks, copy_todo

BOX = {"role": "textbox", "name": "Filter results"}
SORT = {"role": "combobox", "name": "Sort by"}
CHIP = {"role": "button", "name": "Remote"}
CLEAR = {"role": "button", "name": "Clear filters"}
CARDS = {"role": "listitem"}
NO_ERRORS = {"kind": "no_errors"}

TYPED_THEN_CLEARED = {
    "steps": [{"action": "fill", "target": BOX, "value": "react"}, {"action": "fill", "target": BOX, "value": ""}],
    "expect": [{"kind": "value", "target": BOX, "equals": ""}],
}
LAST_SORT_SELECTED = {
    "steps": [{"action": "select", "target": SORT, "value": v} for v in ("Newest", "Company A-Z", "Best match")],
    "expect": [{"kind": "value", "target": SORT, "equals": "Best match"}],
}
PRESSED_TWICE = {
    "steps": [{"action": "click", "target": CHIP}, {"action": "click", "target": CHIP}],
    "expect": [{"kind": "attribute", "target": CHIP, "attribute": "aria-pressed", "equals": "false"}],
}
CLEARED_BY_A_BUTTON = {
    "steps": [{"action": "fill", "target": BOX, "value": "zzzz-no-such-job"}, {"action": "click", "target": CLEAR}],
    "expect": [{"kind": "value", "target": BOX, "equals": ""}],
}


def _flags(check: dict[str, Any]) -> list[str]:
    return check_flags(Check.model_validate(check))


def _with(check: dict[str, Any], *more: dict[str, Any]) -> dict[str, Any]:
    return {**check, "expect": [*check["expect"], *more]}


# -- the four shapes of the live run -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("check", "flag"),
    [(TYPED_THEN_CLEARED, READS_BACK), (LAST_SORT_SELECTED, READS_BACK), (PRESSED_TWICE, UNDONE), (CLEARED_BY_A_BUTTON, UNDONE)],
    ids=["typed-then-cleared", "last-sort-selected", "pressed-twice", "cleared-by-a-button"],
)
def test_each_shape_from_the_live_run_is_flagged(check: dict[str, Any], flag: str) -> None:
    assert _flags(check) == [flag]
    assert _flags(_with(check, NO_ERRORS)) == [flag]  # "and nothing errors" beside it reads nothing of the goal


def test_the_sort_shape_is_flagged_however_the_last_value_is_read_back() -> None:
    for expectation in (
        {"kind": "text", "target": SORT, "contains": "best match"},  # contains ignores case, as the runner does
        {"kind": "value", "target": SORT, "matches": "^Best"},
    ):
        assert _flags({**LAST_SORT_SELECTED, "expect": [expectation]}) == [READS_BACK]


def test_a_check_that_only_expects_no_errors_is_flagged() -> None:
    assert _flags({"steps": [{"action": "click", "target": CHIP}], "expect": [NO_ERRORS]}) == [ONLY_NO_ERRORS]
    assert _flags({"expect": [NO_ERRORS, NO_ERRORS]}) == [ONLY_NO_ERRORS]


# -- what is not flagged: a check that reads anything else the steps could change --------------------


@pytest.mark.parametrize(
    "check",
    [
        _with(TYPED_THEN_CLEARED, {"kind": "count", "target": CARDS, "min": 3}),
        _with(LAST_SORT_SELECTED, {"kind": "text", "target": {"test_id": "first-card"}, "contains": "Acme"}),
        _with(PRESSED_TWICE, {"kind": "count", "target": CARDS, "min": 3}),
        _with(CLEARED_BY_A_BUTTON, {"kind": "visible", "target": {"text": "No opportunities match"}}),
        # One press, and the state it should have: a chip that does nothing fails this.
        {"steps": [PRESSED_TWICE["steps"][0]], "expect": [{"kind": "attribute", "target": CHIP, "attribute": "aria-pressed", "equals": "true"}]},
        # Typed into one field, read in another place.
        {"steps": [{"action": "fill", "target": BOX, "value": "react"}], "expect": [{"kind": "text", "target": {"role": "list"}, "contains": "react"}]},
        # The value read is not the value typed: the app has to have changed it.
        {"steps": [{"action": "fill", "target": BOX, "value": "  react "}], "expect": [{"kind": "value", "target": BOX, "equals": "REACT"}]},
        # Two presses of "Next" are two pages on, not a press and a release.
        {
            "steps": [{"action": "click", "target": {"role": "button", "name": "Next"}}] * 2,
            "expect": [{"kind": "hidden", "target": {"role": "button", "name": "Next"}}],
        },
        {"expect": [{"kind": "visible", "target": {"role": "heading", "name": "Opportunities"}}, NO_ERRORS]},
        # The app empties the field, no step does: a todo app that keeps the text after Enter fails this.
        {
            "steps": [{"action": "fill", "target": BOX, "value": "Buy milk"}, {"action": "press", "target": BOX, "value": "Enter"}],
            "expect": [{"kind": "value", "target": BOX, "equals": ""}],
        },
    ],
    ids=["cards-counted", "first-card-read", "cards-counted-after-chip", "empty-state-read", "one-press", "read-elsewhere", "changed-by-the-app", "next-twice", "heading", "emptied-by-the-app"],
)
def test_a_check_that_reads_anything_else_is_not_flagged(check: dict[str, Any]) -> None:
    assert _flags(check) == []


def test_a_page_load_that_says_it_is_one_is_not_flagged() -> None:
    smoke = Check.model_validate({"expect": [NO_ERRORS]})
    assert check_flags(smoke, "The app loads without console errors") == []
    assert check_flags(smoke, "Results can be filtered by chip") == [ONLY_NO_ERRORS]  # the description claims more
    acts = Check.model_validate({"steps": [{"action": "click", "target": CHIP}], "expect": [NO_ERRORS]})
    assert check_flags(acts, "The page works without errors") == [ONLY_NO_ERRORS]  # it has steps, and reads nothing after them


def test_the_fixture_contract_has_no_flag() -> None:
    assert [check_flags(Check.model_validate(c["check"]), c["description"]) for c in contract_checks()] == [[] for _ in contract_checks()]


# -- where the flag is shown -------------------------------------------------------------------------


def _contract(*checks: dict[str, Any]) -> Contract:
    criteria = [{"id": f"c{n}", "description": f"Check {n}", "check": check} for n, check in enumerate(checks, 1)]
    return Contract.model_validate({"id": "filters", "goal": "Filter chips", "criteria": criteria})


REAL = {"expect": [{"kind": "visible", "target": {"role": "heading", "name": "Todo"}}]}


def test_a_contract_lists_its_flags_by_check_and_beside_the_check() -> None:
    contract = _contract(REAL, PRESSED_TWICE, {"expect": [NO_ERRORS]})
    assert contract_flags(contract) == {"c2": [UNDONE], "c3": [ONLY_NO_ERRORS]}
    lines = flagged_lines(contract)
    assert [line for line in lines if not line.startswith("    flag:")] == contract.describe_lines()  # nothing else changed
    assert lines[lines.index(f"    flag:   {UNDONE}") - 1].startswith("    expect: ")  # under the check it is about
    assert not any("flag:" in line for line in lines[: lines.index("[c2] Check 2 (check)")])


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def test_the_checklist_of_a_draft_shows_the_flag_under_its_check() -> None:
    out = io.StringIO()
    print_checklist(Console(file=out, width=300, color_system=None), _contract(REAL, TYPED_THEN_CLEARED))
    shown = _plain(out.getvalue())
    assert f"flag: {READS_BACK}" in shown
    assert shown.index("Check 2") < shown.index("flag:") and shown.count("flag:") == 1


def test_contract_approve_names_the_flagged_checks_and_still_approves(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    ContractStore(project).save(_contract(REAL, PRESSED_TWICE))

    result = CliRunner().invoke(cli, ["contract", "approve", "filters", "--dir", str(project)])
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert "[c2]" in out and UNDONE in out
    assert "Approved filters" in out and out.index(UNDONE) < out.index("Approved filters")
    assert ContractStore(project).load("filters").status == "approved"  # it flags, it does not block

    quiet = CliRunner().invoke(cli, ["contract", "approve", CONTRACT_ID, "--dir", str(project)])
    assert quiet.exit_code == 0 and "flag" not in _plain(quiet.output).lower()


def test_the_approval_prompt_of_a_run_shows_the_flag_and_says_so_before_the_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = copy_todo(tmp_path)
    (project / ".contexer" / "contracts" / f"{CONTRACT_ID}.json").unlink()
    add = {"role": "button", "name": "Add"}
    twice = {
        "id": "add-twice",
        "description": "The Add button can be pressed and released",
        "check": {
            "steps": [{"action": "click", "target": add}, {"action": "click", "target": add}],
            "expect": [{"kind": "attribute", "target": add, "attribute": "aria-pressed", "equals": "false"}],
        },
    }
    model = AgentScript(intent=[submit(behaviours=["Tasks can be added"], checks=[*contract_checks(), twice])] * 3)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")

    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns)], input="n\n")
    out = _plain(result.output)

    assert result.exit_code == 2, result.output
    assert f"flag: {UNDONE}" in out and out.count("flag:") == 1
    assert out.index("The Add button can be pressed and released") < out.index("flag:") < out.index("Approve these checks")
    # Said once more where the decision is made, with how many.
    assert "1 check is flagged" in out and out.index("flag:") < out.index("1 check is flagged") < out.index("Approve these checks")
