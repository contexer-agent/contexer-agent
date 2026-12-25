"""A field of the page's form that no drafted check uses is named, once to the model and then to the person (#409).

Seen live: a goal asked to edit a saved loan. The page's own form for a loan has five fields and the drafted checks used
four. Nobody was told of the fifth, a date; it cannot be edited in what was built, and all 8 checks passed.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.browser.launch import chromium
from contexer.cli.gate_cli import print_checklist
from contexer.contract import Contract, ContractStore
from contexer.contract.sendback import ask_text, notes, settle
from contexer.contract.unused import UnusedField, find_unused, still_unused, unused_lines
from contexer.controller import RunSettings
from contexer.crew.intent import run_intent
from contexer.github.handoff import pull_request_body
from contexer.github.issues import draft_comment
from contexer.graph import GraphController
from contexer.pagefacts import PageFields, PageRow, fact_lines, fields_in
from contexer.verification.checks import Check
from contexer.verification.readfacts import read_facts
from contexer.workflow.criteria import page_data
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import GOAL, OPEN, SAVE, check, fill, shows
from tests.loop_helpers import fast_runner

DATE = "(a date field without a name)"
FORM = PageFields(heading="Quick add loan", names=["Loan name", "Loan amount", "Interest rate (%)", "Monthly payment (0 if deferred)", DATE])
SEEN = "\n".join(["- main", '  - textbox "Loan name"', *fact_lines([], [FORM], GOAL)])
FOUR = [OPEN, fill("Loan name (e.g. Student Loan)", "q1 atlas"), fill("Loan amount", "8123"), fill("Interest rate (%)", "5.1"), fill("Monthly payment", "165"), SAVE]
EDITS = check("edit", "An edit is saved", FOUR, [shows("Balance $8,123 | Rate 5.1%")])
DATED = check("date", "The payment date can be changed", [OPEN, fill("Payment date", "2027-03-01"), SAVE], [shows("First payment 2027-03-01")])
LINE = 'The form "Quick add loan" on the page also has a date field without a name. No check uses it.'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _of(*drafts: dict[str, Any]) -> list[Check]:
    return [Check.model_validate(d["check"]) for d in drafts]


def _lines(drafts: list[dict[str, Any]], *groups: PageFields) -> list[str]:
    return unused_lines(find_unused(_of(*drafts), "\n".join(fact_lines([], groups or [FORM], GOAL))))


# -- the rule ----------------------------------------------------------------------------------------


def test_the_field_no_check_uses_is_named() -> None:
    assert _lines([EDITS]) == [LINE]
    assert _lines([EDITS, DATED]) == []
    named = PageFields(heading="", names=["Loan name", "Loan amount", "Interest rate (%)", "Monthly payment", "Payment date", "Lender"])
    assert _lines([EDITS], named) == ['A form on the page also has "Payment date" and "Lender". No check uses them.']


def test_checks_that_use_one_field_say_nothing_of_the_others() -> None:
    """"The rate of a loan can be changed" is about one field, and nothing is missing from its checks."""
    assert _lines([check("rate", "The rate changes", [OPEN, fill("Interest rate (%)", "5.1"), SAVE], [shows("Rate 5.1%")])]) == []
    search = PageFields(heading="Find", names=["Country", "City"])
    assert _lines([EDITS], search) == []


def test_a_typed_date_or_a_date_that_is_read_uses_the_date_field() -> None:
    for more in (check("d", "d", [OPEN, fill("When", "2027-03-01"), SAVE], [shows("ok")]), check("d", "d", [OPEN], [{"kind": "value", "target": {"label": "First payment date"}, "equals": "x"}])):
        assert _lines([EDITS, more]) == []


def test_a_text_of_the_row_is_no_use_of_the_field_behind_it() -> None:
    """Seen live on the first draft with this rule: the checks expected the row's old date, so nothing was said of the field."""
    old = check("kept", "The rest is kept", FOUR, [shows("Monthly payment $165 | First payment 2027-01-15")])
    assert _lines([old]) == [LINE]
    three = check("three", "Three change", [s for s in FOUR if s["target"].get("label") != "Monthly payment"], [shows("Monthly payment $150")])
    assert _lines([three]) == ['The form "Quick add loan" on the page also has "Monthly payment (0 if deferred)" and a date field without a name. No check uses them.']


def test_a_field_without_a_name_and_a_kind_is_not_reported() -> None:
    assert _lines([EDITS], PageFields(heading="Quick add loan", names=[*FORM.names[:4], "(a field without a name)"])) == []


def test_a_check_added_later_takes_the_line_away() -> None:
    left = [UnusedField(form="Quick add loan", field=DATE)]
    assert still_unused(left, _of(EDITS)) == left and still_unused(left, _of(EDITS, DATED)) == []


def test_a_field_is_used_by_the_name_that_is_closest_to_it() -> None:
    """Found in review: a check that types an e-mail address hid that no check types the address."""
    form = PageFields(heading="Contact", names=["Email address", "Address", "Name", "Name on card"])
    typed = [check("c", "c", [OPEN, fill("Email address", "a@b.example"), fill("Name on card", "Q One"), fill("Name", "q"), SAVE], [shows("ok")])]
    assert _lines(typed, form) == ['The form "Contact" on the page also has "Address". No check uses it.']
    [left] = find_unused(_of(*typed), "\n".join(fact_lines([], [form], GOAL)))
    assert left.beside == ["Email address"] and still_unused([left], _of(*typed)) == [left]  # it still knows of the other after the draft
    assert still_unused([left], _of(check("a", "a", [OPEN, fill("Address", "Elm 1"), SAVE], [shows("Elm 1")]))) == []


def test_a_field_is_used_by_its_placeholder_or_its_test_id() -> None:
    also = {"First payment": ["YYYY-MM-DD", "due-input"]}
    form = PageFields(heading="Quick add loan", names=[*FORM.names[:4], "First payment"], also=also)
    line = 'The form "Quick add loan" on the page also has "First payment". No check uses it.'
    assert _lines([EDITS], form) == [line]
    for target in ({"placeholder": "YYYY-MM-DD"}, {"test_id": "due-input"}, {"role": "textbox", "name": "First payment"}):
        dated = check("d", "d", [OPEN, {"action": "fill", "target": target, "value": "2027-03-01"}, SAVE], [shows("ok")])
        assert _lines([EDITS, dated], form) == [], target


@pytest.mark.parametrize("target", [{"css": "form input:nth-child(5)"}, {"test_id": "field-9"}])
def test_nothing_is_said_when_a_step_types_into_a_field_nobody_can_name(target: dict[str, str]) -> None:
    unknown = check("d", "d", [OPEN, {"action": "fill", "target": target, "value": "9"}, SAVE], [shows("ok")])
    assert _lines([EDITS, unknown]) == []


def test_that_a_field_is_there_is_no_use_of_it() -> None:
    seen = check("d", "The form has a date", [OPEN], [{"kind": "visible", "target": {"label": "Payment date"}}, shows("Payment date")])
    assert _lines([EDITS, seen]) == [LINE]


@pytest.mark.anyio
async def test_what_a_field_is_called_besides_its_label_is_read_and_a_box_to_tick_is_not() -> None:
    html = (
        "<h2>Loan</h2><form><label>Name <input placeholder='e.g. Car'></label><label>Amount <input data-testid=amt></label>"
        "<label><input type=checkbox> Keep me posted</label><label><input type=radio name=r> Fixed</label></form>"
    )
    async with chromium() as browser:
        page = await browser.new_page()
        await page.set_content(html)
        _rows, fields = await read_facts(page)
    assert fields == [PageFields(heading="Loan", names=["Name", "Amount"], also={"Name": ["e.g. Car"], "Amount": ["amt"]})]
    assert fields_in("\n".join(fact_lines([], fields, GOAL))) == fields


@pytest.mark.anyio
async def test_a_sign_in_and_a_search_are_no_forms_to_ask_about() -> None:
    html = (
        "<h2>Sign in</h2><form><label>Email <input type=email></label><label>Password <input type=password></label></form>"
        "<h2>Find</h2><form role=search><input placeholder=Word><input placeholder=Place></form>"
        "<h2>One</h2><form><input placeholder=Only></form><h2>Loan</h2><div><input placeholder=Name><input type=date><input type=hidden name=t></div>"
    )
    async with chromium() as browser:
        page = await browser.new_page()
        await page.set_content(html)
        _rows, fields = await read_facts(page)
    assert fields == [PageFields(heading="Loan", names=["Name", DATE])]


# -- once to the model, and code decides what comes back ------------------------------------------------


def _drafts(*made: dict[str, Any]) -> list[tuple[str, str, Check]]:
    return [(d["id"], d["description"], Check.model_validate(d["check"])) for d in made]


def test_the_model_is_asked_once_and_a_check_that_uses_the_field_is_taken() -> None:
    asked = notes(GOAL, _drafts(EDITS), SEEN)
    mine = [note for note in asked if "date field without a name" in note.flag]
    assert len(mine) == 1 and not mine[0].check_id and "return nothing" in ask_text(asked, _drafts(EDITS), page_data)
    assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(DATED), SEEN)} == {"edit", "date"}
    other = check("more", "Another edit", [OPEN, fill("Loan amount", "9000"), SAVE], [shows("Balance $9,000")])
    assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(other), SEEN)} == {"edit"}


def test_a_check_that_only_names_the_field_is_not_taken() -> None:
    """Found in review: a model silences the note with a check that proves nothing about the field."""
    date = fill("Payment date", "2027-03-01")
    unseen = check("a", "A date", [OPEN, date, SAVE], [shows("Loan name")])
    there = check("b", "A date", [OPEN], [{"kind": "visible", "target": {"label": "Payment date"}}])
    elsewhere = check("c", "A date", [OPEN, date, fill("Colour of the lender", "red"), SAVE], [shows("First payment 2027-03-01")])
    echo = check("f", "A date", [OPEN, date, SAVE], [{"kind": "value", "target": {"label": "Payment date"}, "equals": "2027-03-01"}])
    for bad in (unseen, there, elsewhere, echo):
        assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(bad), SEEN)} == {"edit"}, bad["id"]
    read = check("d", "A date", [OPEN, date, SAVE, {"action": "goto", "value": "/"}, OPEN], [{"kind": "value", "target": {"label": "Payment date"}, "equals": "2027-03-01"}])
    long = check("e", "A date", [OPEN, date, SAVE], [shows("First payment March 1, 2027")])
    for good in (read, long):
        assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(good), SEEN)} == {"edit", good["id"]}, good["id"]


def test_a_check_that_passes_whatever_the_field_does_is_not_taken() -> None:
    """Found in review: "5" is a part of "4.5%", and what the page said all along says nothing of the field."""
    form = PageFields(heading="Quick add loan", names=["Loan name", "Loan amount", "Interest rate (%)", "Monthly payment (0 if deferred)", "Due day", DATE])
    rows = [PageRow(heading="Saved loans", name="Car loan", texts=["Car loan", "Balance $8,000 | Rate 4.5% | first paid 2026-01-15 | due on 9"])]
    seen = "\n".join(["- main", *fact_lines(rows, [form], GOAL)])
    for typed, said in (("5", "Rate 4.5%"), ("8", "Balance $8,000"), ("6", "Rate 6.1%"), ("9", "due on 9"), ("1", "q1 atlas")):
        bad = check("day", "The due day", [OPEN, fill("Loan name", "q1 atlas"), fill("Due day", typed), SAVE], [shows(said)])
        assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(bad), seen)} == {"edit"}, said
    main = {"kind": "text", "target": {"role": "main"}}
    for typed, seen_again in (
        ("2026-01-20", shows("first paid 2026-01-15")),
        ("2026-01-15", {**main, "contains": "first paid 2026-01-15"}),  # in whatever way it is read
        ("2026-01-20", {**main, "contains": "first paid 2026-01-16"}),  # the day is another one
    ):
        date = check("date", "The date", [OPEN, fill("Payment date", typed), SAVE], [seen_again])
        assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(date), seen)} == {"edit"}, seen_again
    # "due on 1" is only a part of what the page has, "due on 17".
    later = seen.replace("due on 9", "due on 17")
    for typed, said in (("17", "due on 17"), ("1", "due on 1")):
        good = check("day", "The due day", [OPEN, fill("Due day", typed), SAVE], [shows(said)])
        assert {name for name, _d, _c in settle(GOAL, _drafts(EDITS), _drafts(good), seen if typed == "17" else later)} == {"edit", "day"}


# -- what a person reads -----------------------------------------------------------------------------


def _printed(contract: Contract) -> str:
    out = io.StringIO()
    print_checklist(Console(file=out, width=200, force_terminal=False), contract)
    return out.getvalue()


def _contract(**more: Any) -> Contract:
    return Contract.model_validate({"id": "loans", "goal": GOAL, "criteria": [{**EDITS, "verification_method": "interactive_test"}], **more})


def test_the_contract_keeps_it_and_says_it_at_the_approval(tmp_path: Path) -> None:
    plain, noted = _contract(), _contract(unused_fields=[{"form": "Quick add loan", "field": DATE}])
    assert "unused_fields" not in plain.to_file_dict() and plain.content_hash() != noted.content_hash()
    store = ContractStore(tmp_path)
    store.save(noted)
    again = store.approve("loans", by="test")
    assert again.status == "approved" and again.unused_lines() == [LINE]
    assert LINE in _printed(again) and "No check uses" not in _printed(plain)


def test_the_comment_on_an_issue_shows_the_pages_words_and_does_nothing_with_them() -> None:
    field = "Due @octocat #12 [x](https://evil.example) <img src=x>"
    body = draft_comment(_contract(unused_fields=[{"form": "Quick add", "field": field}]), None)
    said = next(line for line in body.splitlines() if line.startswith("ℹ️"))
    assert "Due" in said
    for live in ("@octocat", "#12", "](http", "://", "<img"):
        assert live not in said, live


@pytest.mark.anyio
async def test_the_intent_agents_draft_carries_it() -> None:
    model = AgentScript(intent=[submit(behaviours=["A loan can be corrected"], checks=[EDITS])] * 3)
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)
    assert unused_lines(result.unused_fields) == [LINE]


@pytest.mark.anyio
async def test_a_run_says_it_in_its_result_its_report_and_its_pull_request(tmp_path: Path) -> None:
    root = loan_page.project(tmp_path / "loans")
    one = check("saves", "Save updates the loan", [OPEN, fill("Loan name", "q1 atlas"), fill("Loan amount", "8123"), fill("Interest rate", "5.1"), SAVE], [shows("Balance $8,123 | Rate 5.1%")])
    model = AgentScript(intent=[submit(behaviours=["A loan can be corrected"], checks=[one])] * 3)
    shown: list[dict[str, Any]] = []
    controller = GraphController(
        root, ScriptedAgent([{"index.html": loan_page.with_edit()}]), RunSettings(review=False), runner=fast_runner(), model=model,
        ask=lambda request: shown.append(request) or {"approve": True},
    )  # fmt: skip
    outcome = await controller.run_goal(GOAL)
    assert outcome.terminal == "succeeded", outcome.reason  # a note, and no verdict
    said = 'The form "Quick add loan" on the page also has "Monthly payment (0 if deferred)" and a date field without a name. No check uses them.'
    assert shown[0]["unused_fields"] == [said] and outcome.unused_fields == [said]
    contract = ContractStore(root).load(outcome.contract_id)
    assert contract.unused_lines() == [said]
    assert "a date field without a name" in (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "a date field without a name" in pull_request_body(outcome, contract)
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["unused_fields"] == [said]
