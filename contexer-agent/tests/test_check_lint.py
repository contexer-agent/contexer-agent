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
from contexer.contract.gone import ONLY_SAYS_GONE
from contexer.contract.lint import (
    ADDS_NOTHING,
    HELD_BEFORE,
    MAY_BE_WRITTEN,
    NAME_IN_ANOTHER,
    NO_PAGE_HAS,
    ONLY_NO_ERRORS,
    OPTION_CANNOT_PASS,
    OPTION_MAY_NOT_PASS,
    ORDER_OVER_ONE_SEEN,
    ORDER_OVER_ONE_TEXT,
    READS_BACK,
    READS_BACK_ONE,
    STEP_MAY_NOT_BE_THERE,
    STEP_NOT_ON_PAGE,
    UNDONE,
    WRITES_IT,
    approval_flags,
    check_flags,
    contract_flags,
    flagged_lines,
    is_verdict,
    select_options,
)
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


AMOUNT = {"role": "textbox", "name": "Loan amount"}
SAVED = [{"action": "goto", "value": "/profile"}, {"action": "fill", "target": AMOUNT, "value": "4321"}, {"action": "click", "target": {"role": "button", "name": "Save"}}]
AGAIN = {"action": "goto", "value": "/profile"}
EDITED = {"action": "click", "target": {"role": "button", "name": "Open"}}


@pytest.mark.parametrize(("steps", "flagged"), [
    ([*SAVED, AGAIN], False),  # the value has to come from what was saved
    ([*SAVED, AGAIN, EDITED], False),
    ([*SAVED, {"action": "goto", "value": "/profile#loans"}], False),  # the runner loads the page again for that too
    (SAVED, True),
    ([*SAVED, EDITED], True),
    ([AGAIN, *SAVED], True),
    ([*SAVED, AGAIN, *SAVED[1:]], True),  # typed again on the page that was loaded
])
def test_a_value_read_after_the_page_was_loaded_again_is_not_a_read_back(steps: list[dict[str, Any]], flagged: bool) -> None:
    """Seen live (#344): the check a goal that says "still there after reloading" needs was said to pass whatever the app does."""
    value = {"kind": "value", "target": AMOUNT, "equals": "4321"}
    assert _flags({"steps": steps, "expect": [value, NO_ERRORS]}) == ([READS_BACK] if flagged else [])
    beside = _flags({"steps": steps, "expect": [value, {"kind": "visible", "target": {"text": "Loans"}}]})
    assert any(READS_BACK_ONE in flag for flag in beside) is flagged


def test_a_check_that_only_expects_no_errors_is_flagged() -> None:
    assert _flags({"steps": [{"action": "click", "target": CHIP}], "expect": [NO_ERRORS]}) == [ONLY_NO_ERRORS]
    assert _flags({"expect": [NO_ERRORS, NO_ERRORS]}) == [ONLY_NO_ERRORS]


# -- what is not flagged: a check that reads anything else the steps could change --------------------


@pytest.mark.parametrize(
    "check",
    [
        _with(PRESSED_TWICE, {"kind": "count", "target": CARDS, "min": 3}),
        _with(CLEARED_BY_A_BUTTON, {"kind": "visible", "target": {"text": "No opportunities match"}}),
        # One press, and the state it should have: a chip that does nothing fails this.
        {"steps": [PRESSED_TWICE["steps"][0]], "expect": [{"kind": "attribute", "target": CHIP, "attribute": "aria-pressed", "equals": "true"}]},
        # Typed into one field, read in another place.
        {"steps": [{"action": "fill", "target": BOX, "value": "react"}], "expect": [{"kind": "text", "target": {"role": "list"}, "contains": "react"}]},
        # The value read is not the value typed: the app has to have changed it.
        {"steps": [{"action": "fill", "target": BOX, "value": "  react "}], "expect": [{"kind": "value", "target": BOX, "equals": "REACT"}]},
        {"expect": [{"kind": "visible", "target": {"role": "heading", "name": "Opportunities"}}, NO_ERRORS]},
        # The app empties the field, no step does: a todo app that keeps the text after Enter fails this.
        {
            "steps": [{"action": "fill", "target": BOX, "value": "Buy milk"}, {"action": "press", "target": BOX, "value": "Enter"}],
            "expect": [{"kind": "value", "target": BOX, "equals": ""}],
        },
    ],
    ids=["cards-counted-after-chip", "empty-state-read", "one-press", "read-elsewhere", "changed-by-the-app", "heading", "emptied-by-the-app"],
)
def test_a_check_that_reads_anything_else_is_not_flagged(check: dict[str, Any]) -> None:
    assert _flags(check) == []


def test_two_presses_of_next_are_two_pages_on_and_not_a_press_and_a_release() -> None:
    next_page = {"role": "button", "name": "Next"}
    twice = {"steps": [{"action": "click", "target": next_page}] * 2, "expect": [{"kind": "hidden", "target": next_page}]}
    assert _flags(twice) == [ONLY_SAYS_GONE]  # an empty page passes it (#381), and that is all there is to say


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


# -- an attribute that only states its own verdict, on a page that does not have it (#278) -----------
#
# Seen in a live draft for "results sorted by company name across all sources": expectations on attributes
# the app did not have, each of which says the result instead of showing it. A coding agent passes them by
# writing the attribute. And a read-back of the selected sort order, hidden by the expectations beside it.

RESULTS = {"test_id": "opportunity-results"}
SORT_FIELD = {"label": "Sort"}
SORT_GOAL = "Results are sorted by company name across all sources"
# What the draft was given of the page: no such test id, no such attribute.
PAGE = '- heading "Opportunities" [level=1]\n- combobox "Sort"\n- list:\n  - listitem: Acme\n- [data-testid="result-count"] text="3 results"'
# The same page once it has them (the attribute names are the line observer/playwright.py adds).
PAGE_WITH_THEM = PAGE + '\n- [data-testid="opportunity-results"] text="Acme"\n- data attributes on the page: data-sort-order, data-company-order-valid'


def _says(attribute: str, value: str, target: dict[str, Any] = RESULTS) -> dict[str, Any]:
    return {"kind": "attribute", "target": target, "attribute": attribute, "equals": value}


LIVE_VERDICTS = [
    _says("data-company-order-valid", "true"),
    _says("data-source-merge-sorted", "true"),
    _says("data-each-card-has-single-posted-date", "true"),
    _says("data-sort-order", "company-asc"),
]
LIVE_SORT = {
    "steps": [{"action": "select", "target": SORT_FIELD, "value": "Company A-Z"}],
    "expect": [{"kind": "value", "target": SORT_FIELD, "equals": "Company A-Z"}, {"kind": "count", "target": CARDS, "min": 1}, NO_ERRORS],
}


def _seen_flags(check: dict[str, Any], seen: str | None = PAGE, goal: str = SORT_GOAL) -> list[str]:
    return check_flags(Check.model_validate(check), seen=seen, goal=goal)


def test_each_verdict_attribute_of_the_live_draft_is_flagged_by_its_own_expectation() -> None:
    flags = _seen_flags({"expect": [*LIVE_VERDICTS, {"kind": "count", "target": CARDS, "min": 1}]})
    assert len(flags) == 4
    for flag, expectation in zip(flags, LIVE_VERDICTS, strict=True):
        assert f'attribute "{expectation["attribute"]}"' in flag and NO_PAGE_HAS in flag and WRITES_IT in flag
    assert not any("listitem" in flag for flag in flags)  # the count beside them is not what is flagged


@pytest.mark.parametrize(
    ("value", "verdict"),
    [
        ("true", True), ("false", True), ("valid", True), ("sorted", True), ("ascending", True), ("descending", True),
        ("ok", True), ("yes", True), ("TRUE", True), ("company-asc", True), ("date_desc", True), ("is-sorted", True),
        ("company", False), ("3", False), ("Acme", False), ("grid", False), ("okay-then", False), ("truest", False),
    ],
)  # fmt: skip
def test_a_value_is_a_verdict_by_its_words(value: str, verdict: bool) -> None:
    assert is_verdict(value) is verdict
    assert bool(_seen_flags({"expect": [_says("data-result", value)]})) is verdict


def test_an_attribute_the_page_already_has_is_not_flagged() -> None:
    check = {"expect": [_says("data-sort-order", "company-asc"), _says("data-company-order-valid", "true")]}
    assert _seen_flags(check, PAGE_WITH_THEM) == []
    # The attribute is on a page, the test id it is read from is on none: still nothing the draft read.
    elsewhere = _seen_flags({"expect": [_says("data-sort-order", "company-asc", {"test_id": "merged-results"})]}, PAGE_WITH_THEM)
    assert len(elsewhere) == 1 and 'test id "merged-results"' in elsewhere[0] and NO_PAGE_HAS in elsewhere[0]
    # A longer name that starts the same is another attribute.
    assert len(_seen_flags({"expect": [_says("data-sort", "asc")]}, PAGE_WITH_THEM)) == 1


def test_what_the_goal_names_and_what_the_browser_defines_are_not_flagged() -> None:
    named = "The list has data-sort-order set to company-asc once sorted"
    assert _seen_flags({"expect": [_says("data-sort-order", "company-asc", {"role": "list"})]}, goal=named) == []
    # aria-sort, aria-pressed and the like are states a browser and a screen reader read: not invented, and no snapshot lists them.
    for attribute, value in (("aria-sort", "ascending"), ("aria-pressed", "true"), ("aria-invalid", "false"), ("open", "true")):
        assert _seen_flags({"expect": [_says(attribute, value, {"role": "columnheader", "name": "Company"})]}) == []
    # Not a verdict, and a comparison with before the steps is not one either.
    assert _seen_flags({"expect": [_says("data-count", "3")]}) == []
    assert _seen_flags({"expect": [{"kind": "attribute", "target": RESULTS, "attribute": "data-sorted", "changed": True}]}) == []


@pytest.mark.parametrize("seen", [None, "", PAGE[:60] + "\n- ... (truncated)"], ids=["no-page", "blind-draft", "cut-short"])
def test_without_a_whole_page_to_compare_with_the_flag_says_less(seen: str | None) -> None:
    """``contract approve`` on a contract drafted earlier, a draft from the goal alone, a page cut at its limit."""
    flags = _seen_flags({"expect": [_says("data-company-order-valid", "true")]}, seen)
    assert len(flags) == 1 and NO_PAGE_HAS not in flags[0]
    assert 'attribute "data-company-order-valid"' in flags[0] and MAY_BE_WRITTEN in flags[0]


def test_a_read_back_is_flagged_beside_other_expectations_and_names_itself() -> None:
    flags = _seen_flags(LIVE_SORT)
    assert len(flags) == 1 and flags[0] != READS_BACK  # the check as a whole is not called unfailable
    assert 'value of field labelled "Sort" equals "Company A-Z"' in flags[0] and READS_BACK_ONE in flags[0]
    assert "listitem" not in flags[0]
    # Read in another place, nothing is read back.
    assert _seen_flags({**LIVE_SORT, "expect": [{"kind": "text", "target": {"test_id": "result-count"}, "contains": "3"}]}) == []


def test_the_live_draft_as_a_contract_has_a_flag_line_for_each(tmp_path: Path) -> None:
    contract = Contract.model_validate(
        {
            "id": "sorted",
            "goal": SORT_GOAL,
            "criteria": [
                {"id": "merged", "description": "Results from every source are in one sorted list", "check": {"expect": LIVE_VERDICTS}},
                {"id": "sort", "description": "Sorting by company orders the cards", "check": LIVE_SORT},
                {"id": "heading", "description": "The heading is shown", "check": REAL},
            ],
        }
    )
    assert {criterion: len(flags) for criterion, flags in contract_flags(contract, PAGE).items()} == {"merged": 4, "sort": 1}
    lines = flagged_lines(contract, PAGE)
    assert sum(1 for line in lines if line.startswith("    flag:")) == 5
    assert [line for line in lines if not line.startswith("    flag:")] == contract.describe_lines()
    left = contract_flags(contract, PAGE_WITH_THEM)["merged"]  # the two the page has are gone
    assert len(left) == 2 and "data-source-merge-sorted" in left[0] and "data-each-card-has-single-posted-date" in left[1]


def test_the_drafting_models_are_told_not_to_invent_an_attribute_that_states_the_result() -> None:
    """Help for an honest model. The guardrail is the flag above: a scripted model that ignores this is still flagged."""
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "Never invent an attribute that states the result" in plain
        assert "Name only elements, test ids and attributes that are" in plain
        assert "just typed or selected" in plain


def _sorted_reply() -> str:
    """What a scripted drafting model answers: exactly the checks of the live draft."""
    criteria = [
        *({"id": c["id"], "description": c["description"], "check": c["check"]} for c in contract_checks()),
        {"id": "merged", "description": "Tasks from every source are in one list sorted by name", "check": {"expect": [*LIVE_VERDICTS[:2], LIVE_VERDICTS[3]]}},
    ]
    return json.dumps({"summary": "todo", "acceptance_criteria": criteria})


def _todo_without_contracts(tmp_path: Path) -> Path:
    project = copy_todo(tmp_path)
    for contract in (project / ".contexer" / "contracts").glob("*.json"):
        contract.unlink()
    return project


def test_contract_draft_flags_what_a_model_invented_and_not_what_the_page_has(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    from contexer.cli import gate_cli

    project = _todo_without_contracts(tmp_path)
    index = project / "index.html"
    # The page has one of the three already, on the element the check reads it from.
    index.write_text(
        index.read_text(encoding="utf-8").replace("<body>", '<body>\n<div data-testid="opportunity-results" data-sort-order="company-asc">sorted</div>', 1),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: fake_llm(_sorted_reply()))

    result = CliRunner().invoke(cli, ["contract", "draft", "Tasks from every source are sorted by name", "--dir", str(project), "--id", "sorted"])
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert out.count("flag:") == 2 and out.count(NO_PAGE_HAS) == 2
    assert 'flag: attribute "data-company-order-valid"' in out and 'flag: attribute "data-source-merge-sorted"' in out
    assert 'flag: attribute "data-sort-order"' not in out  # the page has it: a check that reads it can fail


def test_a_run_with_no_model_of_its_own_flags_it_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    project = _todo_without_contracts(tmp_path)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(_sorted_reply()))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")

    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns)], input="n\n")
    out = _plain(result.output)

    assert out.count("flag:") == 3 and out.count(NO_PAGE_HAS) == 3, result.output
    assert out.index("flag:") < out.index("1 check is flagged") < out.index("Approve these checks")


def test_the_approval_of_a_run_flags_what_the_intent_agent_invented(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _todo_without_contracts(tmp_path)
    invented = {"id": "merged", "description": "Tasks are in one list sorted by name", "check": {"expect": LIVE_VERDICTS[:1]}}
    model = AgentScript(intent=[submit(behaviours=["Tasks can be added"], checks=[*contract_checks(), invented])] * 3)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")

    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns)], input="n\n")
    out = _plain(result.output)

    assert result.exit_code == 2, result.output
    assert out.count("flag:") == 1 and 'flag: attribute "data-company-order-valid"' in out and NO_PAGE_HAS in out
    assert out.index("flag:") < out.index("1 check is flagged") < out.index("Approve these checks")


# -- a check that cannot pass: an option of a select expected to be visible (#284) -----------------------------
#
# Seen in a live draft for "the sort control has a Company Z-A option": `text "Company Z-A" is visible`. An
# option of a closed select is never visible to the browser, so no change to the code could pass it, and two
# repair turns were spent finding that out.

OPTION_GOAL = "The sort control has a Company Z-A option"
# What the draft was given of the page (the ARIA tree lists a select as a combobox with its options).
SELECT_PAGE = '- text: Sort by\n- combobox "Sort by":\n  - option "Newest" [selected]\n  - option "Company A-Z"\n- heading "Company A-Z guide" [level=2]'
LISTBOX_PAGE = '- listbox "Pick":\n  - option "Alpha"\n  - option "Beta"'
COUNT_Z_A = '{"kind": "count", "target": {"role": "option", "name": "Company Z-A"}, "min": 1}'


def _visible(target: dict[str, Any], *steps: dict[str, Any]) -> dict[str, Any]:
    return {"steps": list(steps), "expect": [{"kind": "visible", "target": target}]}


def test_the_live_draft_is_flagged_and_told_the_form_that_can_pass() -> None:
    """The option is not on the page yet: the goal calls it an option, and the page has a select."""
    [flag] = _seen_flags(_visible({"text": "Company Z-A"}), SELECT_PAGE, OPTION_GOAL)
    assert flag == f'"text "Company Z-A" is visible": {OPTION_MAY_NOT_PASS}: {COUNT_Z_A}'
    assert "is not visible until the list is open" in flag and "count the option instead" in flag


def test_the_form_the_flag_names_is_not_flagged() -> None:
    counted = {"expect": [{"kind": "count", "target": {"role": "option", "name": "Company Z-A"}, "min": 1}]}
    assert _seen_flags(counted, SELECT_PAGE, OPTION_GOAL) == []
    assert Check.model_validate(counted).expect[0].model_dump(mode="json", exclude_none=True) == json.loads(COUNT_Z_A)


def test_the_text_of_an_option_the_page_lists_cannot_be_visible() -> None:
    [flag] = _seen_flags(_visible({"text": "Newest"}), SELECT_PAGE)
    assert OPTION_CANNOT_PASS in flag and '"name": "Newest"' in flag
    # The same text is also shown somewhere a person sees it: the expectation can pass on that.
    assert _seen_flags(_visible({"text": "Company A-Z"}), SELECT_PAGE) == []
    # Nothing the page lists and nothing the goal calls an option.
    assert _seen_flags(_visible({"text": "Sort by"}), SELECT_PAGE) == []
    assert _seen_flags(_visible({"text": "Company Z-A"}), SELECT_PAGE, "The page says Company Z-A at the top") == []


def test_an_option_found_by_its_role_is_flagged_unless_a_step_may_open_a_list() -> None:
    by_role = {"role": "option", "name": "Newest"}
    assert OPTION_CANNOT_PASS in _seen_flags(_visible(by_role), SELECT_PAGE)[0]
    # A select in the page stays closed whatever a step clicks: still flagged.
    opened = {"action": "click", "target": {"role": "combobox", "name": "Sort by"}}
    assert OPTION_CANNOT_PASS in _seen_flags(_visible(by_role, opened), SELECT_PAGE)[0]
    # With no page to compare with, the role alone says it, in words that claim less.
    for seen in (None, ""):
        assert OPTION_MAY_NOT_PASS in _seen_flags(_visible({"role": "option", "name": "Beta"}), seen)[0]
    # A list the page draws itself has options a person sees, and a click may open one.
    assert _seen_flags(_visible({"role": "option", "name": "Beta"}), LISTBOX_PAGE) == []
    assert _seen_flags(_visible({"role": "option", "name": "Beta"}, {"action": "click", "target": {"role": "button", "name": "Pick"}}), None) == []


def test_a_goal_that_calls_it_an_option_is_not_enough_on_a_page_with_no_select() -> None:
    assert _seen_flags(_visible({"text": "Company Z-A"}), PAGE, OPTION_GOAL) == []
    # Where the page is not known the flag is said, in the words that claim less.
    assert OPTION_MAY_NOT_PASS in _seen_flags(_visible({"text": "Company Z-A"}), None, OPTION_GOAL)[0]
    assert OPTION_MAY_NOT_PASS in _seen_flags(_visible({"text": "Company Z-A"}), None, 'Add the option "Company Z-A" to the sort control')[0]


def test_the_other_flags_and_the_other_kinds_are_as_they_were() -> None:
    hidden = {"expect": [{"kind": "hidden", "target": {"text": "Newest"}}]}
    assert _seen_flags(hidden, SELECT_PAGE) == [ONLY_SAYS_GONE]
    both = {"expect": [{"kind": "visible", "target": {"text": "Newest"}}, _says("data-sort-order", "company-asc")]}
    flags = _seen_flags(both, SELECT_PAGE)
    assert len(flags) == 2 and NO_PAGE_HAS in flags[0] and OPTION_CANNOT_PASS in flags[1]


def test_the_page_a_draft_reads_lists_a_select_with_its_options() -> None:
    """What the lint reads is what the observer writes: checked against a real page, not a string made up here."""
    import asyncio

    from playwright.async_api import async_playwright

    from contexer.observer.playwright import capture_ui_snapshot

    async def read() -> str:
        async with async_playwright() as started:
            browser = await started.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content('<label for="s">Sort by</label><select id="s"><option>Newest</option><option>Company A-Z</option></select>')
                return await capture_ui_snapshot(page)
            finally:
                await browser.close()

    seen = asyncio.run(read())
    assert select_options(seen) == ["Newest", "Company A-Z"]
    assert OPTION_CANNOT_PASS in _seen_flags(_visible({"text": "Company A-Z"}), seen)[0]


def test_the_drafting_models_are_told_how_to_say_a_select_has_an_option() -> None:
    """Help for an honest model. The guardrail is the flag above."""
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "An option of a select is never visible" in plain
        assert '{"kind": "count", "target": {"role": "option", "name": "Company Z-A"}, "min": 1}' in plain


# -- a check that cannot pass: an order over one item (#288) ----------------------------------------------------
#
# Seen in a live draft for "companies sorted Z to A": `text "Zeta Labs" in descending order by text`. A text
# names one item, and an order of fewer than two items fails by rule, so no change to the code passes it.

ORDER_GOAL = "The company list can be sorted Z to A"
COMPANY_PAGE = '- list:\n  - listitem: Zeta Labs\n  - listitem: Acme\n- [data-testid="company-list"] text="Zeta Labs Acme"\n- [data-testid="company-name"] text="Zeta Labs"\n- [data-testid="company-name"] text="Acme"'


def _order(target: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"expect": [{"kind": "order", "target": target, "by": "text", "direction": "descending", **more}]}


def test_an_order_over_one_literal_text_is_flagged_and_told_what_to_target() -> None:
    for seen in (COMPANY_PAGE, None, ""):  # the shape alone says it: no page is needed
        [flag] = _seen_flags(_order({"text": "Zeta Labs"}), seen, ORDER_GOAL)
        assert flag.startswith('"text "Zeta Labs" in descending order by text": ')
        assert ORDER_OVER_ONE_TEXT in flag
        assert "cannot pass" in flag and "a test id or a role" in flag


def test_an_order_over_a_test_id_or_a_role_is_not_flagged() -> None:
    assert _seen_flags(_order({"test_id": "company-name"}), COMPANY_PAGE, ORDER_GOAL) == []
    assert _seen_flags(_order({"role": "listitem"}), COMPANY_PAGE, ORDER_GOAL) == []
    # A test id the page does not have yet is the goal's to add, and one read with no page is not known.
    assert _seen_flags(_order({"test_id": "company-row"}), COMPANY_PAGE, ORDER_GOAL) == []
    for seen in (None, ""):
        assert _seen_flags(_order({"test_id": "company-list"}), seen, ORDER_GOAL) == []
    # Only an order is about a list: the same text counted or seen is as it was.
    assert _seen_flags({"expect": [{"kind": "visible", "target": {"text": "Zeta Labs"}}]}, COMPANY_PAGE, ORDER_GOAL) == []


def test_an_order_over_a_test_id_the_page_has_once_says_so_in_words_that_claim_less() -> None:
    [flag] = _seen_flags(_order({"test_id": "company-list"}), COMPANY_PAGE, ORDER_GOAL)
    assert ORDER_OVER_ONE_SEEN in flag and "cannot pass" not in flag.replace(ORDER_OVER_ONE_SEEN, "")
    assert '[data-testid="company-list"]' in flag
    # A page cut at its size limit may hold more of them than were read.
    assert _seen_flags(_order({"test_id": "company-list"}), COMPANY_PAGE + "\n- ... (truncated)", ORDER_GOAL) == []


def test_the_drafting_models_are_told_what_an_order_is_read_from() -> None:
    """Help for an honest model. The guardrail is the flag above."""
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "matches every item of the list" in plain and "never the text of one item" in plain


# -- a step on something no page the draft read has (#287) -----------------------------------------------------
#
# Seen in a live draft: `fill field with placeholder "Search opportunities"` on a page whose one field has the
# placeholder "Search role, skill, internship, company, or hiring phrase". Four of five checks could not run.

SEARCH_GOAL = "Searching the opportunities shows the matching roles"
SEARCH_PAGE = (
    '- heading "Opportunities" [level=1]\n- textbox "Search role, skill, internship, company, or hiring phrase"\n'
    '- button "Search listings"\n- text: Sort by\n- combobox "Sort by"\n'
    '- [data-testid="result-count"] text="3 results"\n- placeholder="Search role, skill, internship, company, or hiring phrase"'
)


def _fills(target: dict[str, Any], *before: dict[str, Any]) -> dict[str, Any]:
    return {"steps": [*before, {"action": "fill", "target": target, "value": "react"}], "expect": [{"kind": "count", "target": CARDS, "min": 1}]}


def test_a_step_on_a_placeholder_a_label_or_a_test_id_no_page_has_is_flagged() -> None:
    [flag] = _seen_flags(_fills({"placeholder": "Search opportunities"}), SEARCH_PAGE, SEARCH_GOAL)
    assert flag == f'"fill field with placeholder "Search opportunities" with "react"": the placeholder is {STEP_NOT_ON_PAGE}'
    assert NO_PAGE_HAS in flag and "cannot run" in flag
    assert "the label" in _seen_flags(_fills({"label": "Keywords"}), SEARCH_PAGE, SEARCH_GOAL)[0]
    assert "the test id" in _seen_flags(_fills({"test_id": "search-box"}), SEARCH_PAGE, SEARCH_GOAL)[0]


def test_a_step_on_what_the_page_has_or_the_goal_names_is_not_flagged() -> None:
    assert _seen_flags(_fills({"placeholder": "Search role, skill"}), SEARCH_PAGE, SEARCH_GOAL) == []  # a part of it, as the browser matches
    assert _seen_flags(_fills({"placeholder": "search ROLE,  skill"}), SEARCH_PAGE, SEARCH_GOAL) == []
    assert _seen_flags(_fills({"label": "Sort by"}), SEARCH_PAGE, SEARCH_GOAL) == []
    assert _seen_flags(_fills({"test_id": "result-count"}), SEARCH_PAGE, SEARCH_GOAL) == []
    # What the goal names is the goal's to add: it is not on the page yet, and that is the point.
    adds = 'Add a field with the placeholder "Search opportunities" above the list'
    assert _seen_flags(_fills({"placeholder": "Search opportunities"}), SEARCH_PAGE, adds) == []
    assert _seen_flags(_fills({"test_id": "search-box"}), SEARCH_PAGE, "The field has the test id search-box") == []
    # A role or a text is looked for by a name the page computes; this flag does not guess at those.
    assert _seen_flags(_fills({"role": "textbox", "name": "Search opportunities"}), SEARCH_PAGE, SEARCH_GOAL) == []


def test_without_a_whole_page_nothing_is_said_about_a_step() -> None:
    for seen in (None, "", SEARCH_PAGE + "\n- ... (truncated)"):
        assert _seen_flags(_fills({"placeholder": "Search opportunities"}), seen, SEARCH_GOAL) == []


def test_after_a_step_that_may_open_something_the_flag_says_less() -> None:
    opens = {"action": "click", "target": {"role": "button", "name": "Search listings"}}
    [flag] = _seen_flags(_fills({"placeholder": "Search opportunities"}, opens), SEARCH_PAGE, SEARCH_GOAL)
    assert STEP_MAY_NOT_BE_THERE in flag and STEP_NOT_ON_PAGE not in flag
    # An expectation on such a target is what the goal may add: only steps are looked at here.
    expects = {"expect": [{"kind": "visible", "target": {"placeholder": "Search opportunities"}}]}
    assert _seen_flags(expects, SEARCH_PAGE, SEARCH_GOAL) == []


def test_the_same_missing_target_is_flagged_once_a_check() -> None:
    target = {"placeholder": "Search opportunities"}
    twice = _fills(target, {"action": "fill", "target": target, "value": "vue"})
    twice["steps"].append({"action": "press", "target": target, "value": "Enter"})
    assert len(_seen_flags(twice, SEARCH_PAGE, SEARCH_GOAL)) == 1


def test_the_page_a_draft_reads_lists_its_placeholders_labels_and_test_ids() -> None:
    """What the flag reads is what the observer writes: checked against a real page."""
    import asyncio

    from playwright.async_api import async_playwright

    from contexer.observer.playwright import capture_ui_snapshot

    html = (
        '<label for="k">Keywords</label><input id="k" placeholder="Search role, skill, or company">'
        '<button data-testid="go">Search listings</button>'
    )

    async def read() -> str:
        async with async_playwright() as started:
            browser = await started.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content(html)
                return await capture_ui_snapshot(page)
            finally:
                await browser.close()

    seen = asyncio.run(read())
    for there in ({"placeholder": "Search role, skill"}, {"label": "Keywords"}, {"test_id": "go"}):
        assert _seen_flags(_fills(there), seen, SEARCH_GOAL) == [], there
    for absent in ({"placeholder": "Search opportunities"}, {"label": "Query"}, {"test_id": "search"}):
        assert STEP_NOT_ON_PAGE in _seen_flags(_fills(absent), seen, SEARCH_GOAL)[0], absent


# -- one name that is whole words of another (#298) ---------------------------------------------------
# A role's name is matched as whole words of a name, and the element called exactly that is used first. Where
# no element is called exactly that, a longer name the same contract uses stands for it, and nothing fails.


def _press(name: str, role: str = "button") -> dict[str, Any]:
    return {"action": "click", "target": {"role": role, "name": name}}


def _shows(name: str, role: str = "button") -> dict[str, Any]:
    return {"kind": "visible", "target": {"role": role, "name": name}}


def test_a_name_that_is_whole_words_of_another_name_of_the_contract_names_the_pair() -> None:
    contract = _contract(
        {"steps": [_press("Save")], "expect": [{"kind": "visible", "target": {"text": "Saved to your list"}}]},
        {"steps": [_press("Save draft")], "expect": [{"kind": "visible", "target": {"text": "Draft kept"}}]},
    )
    flags = contract_flags(contract)
    assert list(flags) == ["c1"]  # the check that uses the shorter name: the longer one is found as itself
    [flag] = flags["c1"]
    assert flag.startswith('button "Save" is whole words of button "Save draft"') and NAME_IN_ANOTHER in flag
    assert f"    flag:   {flag}" in flagged_lines(contract)

    out = io.StringIO()
    print_checklist(Console(file=out, width=400, color_system=None), contract)
    assert _plain(flag) in _plain(out.getvalue())  # where a draft is read before approval


def test_the_pair_is_named_within_one_check_and_once() -> None:
    check = Check.model_validate({"steps": [_press("Upload"), _press("Cancel upload"), _press("Upload")], "expect": [_shows("Upload")]})
    [flag] = check_flags(check)
    assert 'button "Upload" is whole words of button "Cancel upload"' in flag


def _in(item: str, name: str, role: str = "article") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, "within": {"role": role, "name": item}}}


def _pairs(*checks: dict[str, Any]) -> dict[str, int]:
    found = contract_flags(_contract(*checks))
    return {name: count for name, flags in found.items() if (count := sum(NAME_IN_ANOTHER in flag for flag in flags))}


def test_a_name_that_is_looked_for_in_an_item_is_no_part_of_one_that_no_check_has_in_an_item() -> None:
    """Seen live: twelve such flags under seven checks, for "Delete" in the card of a note and "Delete note" in the dialog it opens (#478)."""
    asks = {"steps": [_in("q1 alpha", "Delete")], "expect": [_shows("Delete note"), _shows("Cancel")]}
    deletes = {"steps": [_in("q2 beta", "Delete"), _press("Delete note")], "expect": [{"kind": "visible", "target": {"role": "article", "name": "q2 alpha"}}]}
    by_name = {"steps": [_press("Delete q7 beta kept"), _press("Cancel")], "expect": [_shows("Notes", "heading")]}
    in_dialog = {"steps": [_in("q3 alpha", "Delete"), _in("Delete this note?", "Delete note", "dialog")], "expect": [_shows("Notes", "heading")]}
    assert _pairs(asks, deletes, by_name, in_dialog) == {}
    # A longer name in an item may be in this one, and a dialog is no item.
    in_card = {"steps": [_in("q4 alpha", "Delete for good")], "expect": [_shows("Notes", "heading")]}
    assert _pairs(asks, deletes, in_card) == {"c1": 1}
    assert _pairs({"steps": [_in("Edit", "Save", "dialog")], "expect": [_shows("Save draft")]}) == {"c1": 1}


def test_a_shorter_name_is_said_once_for_the_contract_wherever_the_flags_are_read() -> None:
    presses = [{"steps": [_press("Delete")], "expect": [_shows(name)]} for name in ("Delete all", "Undo", "Delete old ones", "Redo")]
    contract = _contract(*presses, {"steps": [_press("Save")], "expect": [_shows("Save draft")]})
    flags = contract_flags(contract)
    assert list(flags) == ["c1", "c5"] and all(len(of_check) == 1 for of_check in flags.values())  # "Save" is another name
    assert flags["c1"][0].startswith('button "Delete" is whole words of button "Delete all" and button "Delete old ones", which')

    out = io.StringIO()
    print_checklist(Console(file=out, width=400, color_system=None), contract)
    for read in (out.getvalue(), "\n".join(flagged_lines(contract)), "\n".join(approval_flags(contract))):
        assert read.count(NAME_IN_ANOTHER) == 2 and read.count('button "Delete" is whole words') == 1


def test_names_the_runner_tells_apart_are_not_a_pair() -> None:
    # "Save A" is not found in "Unsave A" (the runner matches whole words), so a do-and-undo contract has no flag.
    undo = {"steps": [_press("Save A"), _press("Unsave A")], "expect": [_shows("Save A"), {"kind": "hidden", "target": {"role": "button", "name": "Unsave A"}}]}
    others = {"steps": [_press("Save B")], "expect": [_shows("Unsave B"), _shows("Save A")]}
    another_role = {"steps": [_press("Reports", "link")], "expect": [_shows("Reports and letters", "heading")]}
    same = {"steps": [_press("add")], "expect": [_shows("Add")]}  # one name, written twice
    counted = {"steps": [_press("Delete Buy milk")], "expect": [{"kind": "count", "target": {"role": "button", "name": "Delete"}, "max": 1}]}  # every Delete button, on purpose
    assert contract_flags(_contract(undo, others, another_role, same, counted)) == {}


# -- an expectation that held before the steps (#299) -------------------------------------------------
# Seen in a live draft: `text "Frontend Developer 2" is visible` in three checks whose steps press
# `button "Save Frontend Developer 2"`. The text is in the name of the button the step needs, before any step.

TITLE = {"kind": "visible", "target": {"text": "Frontend Developer 2"}}


def test_a_text_that_is_in_the_name_of_what_a_step_presses_is_flagged_by_its_expectation() -> None:
    check = Check.model_validate({"steps": [_press("Save Frontend Developer 2")], "expect": [TITLE, _shows("Unsave Frontend Developer 2")]})
    [flag] = check_flags(check)
    assert flag.startswith('"text "Frontend Developer 2" is visible": click button "Save Frontend Developer 2"')
    assert HELD_BEFORE in flag


def test_a_text_that_is_in_a_name_the_check_also_expects_is_flagged_as_adding_nothing() -> None:
    check = Check.model_validate({"steps": [_press("Save")], "expect": [TITLE, _shows("Unsave Frontend Developer 2")]})
    [flag] = check_flags(check)
    assert 'button "Unsave Frontend Developer 2"' in flag and ADDS_NOTHING in flag


def test_what_the_steps_could_have_put_on_the_page_is_not_flagged() -> None:
    gone = Check.model_validate({"steps": [_press("Save Frontend Developer 2")], "expect": [{"kind": "hidden", "target": {"text": "Frontend Developer 2"}}]})
    assert check_flags(gone) == [ONLY_SAYS_GONE]  # it fails when the item stays
    kept = {"steps": [{"action": "dismiss_dialog"}, _press("Delete Buy milk")], "expect": [{"kind": "visible", "target": {"text": "Buy milk"}}]}
    typed = {"steps": [{"action": "fill", "target": {"label": "New task"}, "value": "Buy milk"}, _press("Add")], "expect": [{"kind": "visible", "target": {"text": "Buy milk"}}]}
    short = {"steps": [_press("Save A")], "expect": [{"kind": "visible", "target": {"text": "A"}}]}  # too short to say anything of
    for check in (kept, typed, short):
        assert check_flags(Check.model_validate(check)) == [], check
    assert [check_flags(Check.model_validate(c["check"]), c["description"]) for c in contract_checks()] == [[] for _ in contract_checks()]


def test_an_item_that_a_step_begins_to_delete_and_that_stays_is_not_flagged() -> None:
    """Seen live (#481): "Cancel keeps the note", asked by the page's own question and not by one of the browser."""

    def flags(*presses: str) -> list[str]:
        return check_flags(Check.model_validate({"steps": [_press(name) for name in presses], "expect": [{"kind": "visible", "target": {"text": "q4 alpha"}}]}))

    for name in ("Delete q4 alpha", "Remove q4 alpha", 'Delete "q4 alpha"'):
        assert flags(name, "Cancel") == [] and flags(name) == [], name  # nor when it only has to ask first
    for others in (["Save q4 alpha"], ["Open q4 alpha", "Delete q4 alpha", "Cancel"], ["Undelete q4 alpha"]):
        [flag] = flags(*others)
        assert HELD_BEFORE in flag and others[0] in flag
    [verb] = check_flags(Check.model_validate({"steps": [_press("Delete q4 alpha")], "expect": [{"kind": "visible", "target": {"text": "Delete"}}]}))
    assert HELD_BEFORE in verb  # the word on the button is no item


def test_the_drafting_models_are_told_to_check_the_way_back_the_neighbour_and_nothing_already_true() -> None:
    """Help for an honest model (#299). What code can read from a check is flagged above, whatever the model does."""
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "the way back" in plain and "did not touch stayed as it was" in plain
        assert "after each kind of change" in plain  # a state the goal says is kept
        assert "ends with it on" in plain and "with nothing that matches" in plain  # the filter read while it is on (#312)
        assert "already true before the steps ran" in plain
        # The four shapes two measurements missed, each named as something to do (#299).
        assert "to two items in one check" in plain  # do it twice
        assert "undo it, open the page again" in plain  # undo, then reload
        assert "off again" in plain  # a toggle switched back
        assert "right after the way back, before anything else is pressed" in plain  # look right after the undo
        assert "inside that item" in plain and '"within": {"role": "listitem"' in plain  # a mark scoped to its item
    assert "Every assumption that changes what a page shows" in " ".join(intent_prompt().split())


def test_naming_the_four_shapes_added_less_than_900_characters_to_each_prompt() -> None:
    """The rules were sharpened in place: 6,995 and 8,970 characters at a719a7d, before the four shapes were named.

    The paragraph on ``narrows`` came later, for a goal that can ask for more than one thing (#371): 332 more.
    """
    from contexer.crew.intent import _PROMPT
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    # And 550 for the heading an item is under and the name of a control in a plain row (#350). 180 for what must still be there (#381).
    # And 220 for a list item that the page does not have (#501).
    assert len(_PROMPT.read_text(encoding="utf-8")) <= 6995 + 900 + 332 + 550 + 180 + 220
    assert len(CHECK_DSL_GUIDE) <= 8970 + 900 + 550 + 180 + 220
