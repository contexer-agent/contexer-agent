"""A field of the page's form that no drafted check uses is named, once to the model and then to the person (#409).

Seen live: a goal asked to edit a saved loan. The page's own form for a loan has five fields and the drafted checks used
four. Nobody was told of the fifth, a date; it cannot be edited in what was built, and all 8 checks passed.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.browser.launch import chromium
from contexer.cli.gate_cli import print_checklist
from contexer.contract import Contract, ContractStore
from contexer.contract.lint import READS_BACK_ONE, approval_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.contract.unused import UnusedField, find_unused, still_unused, unused_lines
from contexer.controller import RunSettings
from contexer.crew.intent import run_intent
from contexer.gate.redraft import redraft_once
from contexer.github.handoff import pull_request_body
from contexer.github.issues import draft_comment
from contexer.graph import GraphController
from contexer.pagefacts import PageFields, PageRow, fact_lines, fields_in
from contexer.verification.checks import Check
from contexer.verification.readfacts import read_facts
from contexer.workflow.criteria import GoalAnalyzer, page_data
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
LINE = 'The form "Quick add loan" on the page also has a date field without a name. No check changes it.'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _of(*drafts: dict[str, Any]) -> list[Check]:
    return [Check.model_validate(d["check"]) for d in drafts]


def _lines(drafts: list[dict[str, Any]], *groups: PageFields) -> list[str]:
    return unused_lines(find_unused(_of(*drafts), "\n".join(fact_lines([], groups or [FORM], GOAL))))


LOANS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines]) for name, *lines in (loan_page.CAR, loan_page.STUDENT)]


def _lines_of_a_row(goal: str, drafts: list[dict[str, Any]], *groups: PageFields) -> list[str]:
    """As ``_lines``, on a page that has the list too, for ``goal``."""
    return unused_lines(find_unused(_of(*drafts), "\n".join(fact_lines(LOANS, groups or [FORM], goal)), goal))


def test_a_field_that_no_check_changes_is_counted_among_what_is_left(fake_llm: Any) -> None:
    """It is said on a line of its own, and not as the flag of a check (#497)."""
    amount = {"kind": "value", "target": fill("Loan amount", "8123")["target"], "equals": "8123"}  # it reads back what it typed
    flagged = {**EDITS["check"], "expect": [amount, *EDITS["check"]["expect"]]}
    contract = Contract.model_validate({"id": "c", "goal": GOAL, "criteria": [{"id": "edit", "description": EDITS["description"], "check": flagged}]})
    model = fake_llm(json.dumps({"checks": [{"id": "edit", "description": "An edit is saved", "check": EDITS["check"]}]}))

    async def trial(_contract: Contract) -> None:
        return None

    tried = asyncio.run(redraft_once(GoalAnalyzer(llm_provider=model), contract, None, trial, ui_snapshot=SEEN))
    shown = approval_flags(tried.contract, SEEN)
    assert len(model.prompts) == 1 and not any(READS_BACK_ONE in flag for flag in shown) and _lines([EDITS]) == [LINE]
    assert tried.line.endswith(f"The redraft is kept: {len(shown) + 1} flags are left.")


# -- the rule ----------------------------------------------------------------------------------------


def test_the_field_no_check_uses_is_named() -> None:
    assert _lines([EDITS]) == [LINE]
    assert _lines([EDITS, DATED]) == []
    named = PageFields(heading="", names=["Loan name", "Loan amount", "Interest rate (%)", "Monthly payment", "Payment date", "Lender"])
    assert _lines([EDITS], named) == ['A form on the page also has "Payment date" and "Lender". No check changes them.']


AMOUNT = check("amount", "The amount is saved", [OPEN, {"action": "fill", "target": {"placeholder": "Loan amount"}, "value": "8100"}, SAVE], [shows("Balance $8,100")])
ALL_FOUR = 'The form "Quick add loan" on the page also has "Loan name", "Interest rate (%)", "Monthly payment (0 if deferred)" and a date field without a name. No check changes them.'


def test_a_row_that_is_edited_in_one_field_only_names_all_the_others() -> None:
    """Seen live: "Edit" was to open the values of a loan. Every check typed the amount, nothing was said, and the form that was
    built had the amount and nothing else. The less the checks use, the more there is to say."""
    assert _lines_of_a_row(GOAL, [AMOUNT]) == [ALL_FOUR]
    assert _lines_of_a_row(GOAL, [check("typed", "Opens", [OPEN, *AMOUNT["check"]["steps"]], [shows("x")])]) == [ALL_FOUR]
    assert _lines_of_a_row(GOAL, [EDITS]) == [LINE]


@pytest.mark.parametrize(
    ("goal", "field"),
    [
        ('In "Saved loans", let me change the interest rate of a loan I saved with an "Edit" button.', "Interest rate (%)"),
        ("Let me correct the amount of a saved loan. The button is called Edit.", "Loan amount"),
        ("I want to update a loan's monthly payment.", "Monthly payment"),
        ("Set the date of a saved loan by hand.", "Payment date"),
        ("Let me change every loan's interest rate.", "Interest rate (%)"),
        ("Users can open a saved loan and change the interest rate.", "Interest rate (%)"),
        ("Let me change the amount of a loan but not its name.", "Loan amount"),
    ],
)
def test_a_goal_that_names_the_field_to_change_says_which_one_it_means(goal: str, field: str) -> None:
    typed = check("one", "It is changed", [OPEN, fill(field, "2027-03-01" if field == "Payment date" else "9"), SAVE], [shows("9")])
    assert _lines_of_a_row(goal, [typed]) == []
    if field != "Loan amount":  # and a check of another field leaves out the one it means
        assert len(_lines_of_a_row(goal, [AMOUNT])) == 1 and "and" not in _lines_of_a_row(goal, [AMOUNT])[0]


def test_a_goal_that_lists_the_fields_means_each_of_them_and_no_other() -> None:
    line = 'The form "Quick add loan" on the page also has "Interest rate (%)" and "Monthly payment (0 if deferred)". No check changes them.'
    assert _lines_of_a_row("Let me edit a loan's amount, interest rate and monthly payment.", [AMOUNT]) == [line]


@pytest.mark.parametrize(
    "said",
    [
        "Each loan shows the correct amount.",
        "Loans with a fixed rate can be edited.",
        "The updated amount is shown.",
        'The "Edit" amount button is blue.',
        "Changing the amount recalculates the monthly payment.",
        "The balance updates when the amount changes.",
        "The list shows correct amounts after that.",
        "Add Edit button next to the amount of each loan.",
        "Let me change everything but the date.",
        "Let me edit all the values of a loan, the rate too.",
        "Let me edit the details, the rate and the amount too.",
        "Do it without changing the name of the loan.",
        "Do not change the name of the loan.",
        "It must work without having to change the name.",
        "Let me edit a loan. I can change the rate there.",
        "The page is called Change of rate.",
    ],
)
def test_a_goal_that_speaks_of_the_whole_names_no_field(said: str) -> None:
    """Alone too, not only beside the sentence that asks for the whole: a line that is lost is one nobody can miss."""
    assert _lines_of_a_row(f"{GOAL} {said}", [AMOUNT]) == [ALL_FOUR], said
    assert _lines_of_a_row(f'In "Saved loans" there is an "Edit" button. {said}', [AMOUNT]) == [ALL_FOUR], said


def test_the_fields_a_goal_names_are_the_ones_that_count_however_many_are_used() -> None:
    goal = "Let me edit a loan's amount, interest rate and monthly payment."
    steps = [fill("Loan amount", "8123"), fill("Interest rate (%)", "5.1"), fill("Monthly payment", "165")]
    two, three = (check("e", "e", [OPEN, *steps[:n], SAVE], [shows("Balance $8,123")]) for n in (2, 3))
    assert _lines_of_a_row(goal, [two]) == ['The form "Quick add loan" on the page also has "Monthly payment (0 if deferred)". No check changes it.']
    assert _lines_of_a_row(goal, [three]) == []


def test_the_model_is_told_every_field_and_a_person_the_first_few() -> None:
    names = ["Name", "Email", "Phone", "Street", "City", "Team", "Manager", "Office"]
    rows = [PageRow(heading="Users", name="Ann Lee", texts=["Ann Lee", "Team Red"])]
    goal = 'Let me edit a user in "Users" with an "Edit" button.'
    seen = "\n".join(fact_lines(rows, [PageFields(heading="Add user", names=names)], goal))
    typed = check("e", "e", [{"action": "click", "target": {"role": "button", "name": "Edit Ann Lee"}}, fill("Email", "q@x.example"), SAVE], [shows("q@x.example")])
    [note] = [n for n in notes(goal, [("e", "e", _of(typed)[0])], seen) if "No check changes" in n.flag]
    assert all(f'"{name}"' in note.flag for name in names if name != "Email") and "more" not in note.flag
    [line] = unused_lines(find_unused(_of(typed), seen, goal))
    assert line.endswith('"Name", "Phone", "Street", "City" and 3 more. No check changes them.')


@pytest.mark.parametrize(("listed", "form"), [("My appointments", "My profile"), ("All appointments", "Search all visits"), ("Your appointments", "Edit your profile"), ("New appointments", "Add a new person")])
def test_a_form_under_a_heading_that_shares_an_empty_word_is_not_the_lists(listed: str, form: str) -> None:
    rows = [PageRow(heading=listed, name="Dr. Lee", texts=["Dr. Lee", "Tuesday 10:00"])]
    groups = [PageFields(heading=form, names=["Name", "Email", "Phone"])]
    typed = check("e", "e", [{"action": "click", "target": {"role": "button", "name": "Change Dr. Lee"}}, fill("Phone for the reminder", "1"), SAVE], [shows("1")])
    goal = "Let me change an appointment."
    assert find_unused(_of(typed), "\n".join(fact_lines(rows, groups, goal)), goal) == []


def test_a_goal_of_brackets_is_read_in_a_moment() -> None:
    began = time.process_time()
    _lines_of_a_row("Let me change the amount " + "(" * 40_000, [AMOUNT])
    assert time.process_time() - began < 1


def test_a_field_the_check_calls_by_a_part_of_its_name_is_that_field() -> None:
    amount = check("amount", "The amount is saved", [OPEN, fill("Amount", "8100"), SAVE], [shows("Balance $8,100")])
    assert _lines_of_a_row(GOAL, [amount]) == [ALL_FOUR]


def test_without_a_goal_one_field_says_nothing() -> None:
    assert _lines_of_a_row("", [AMOUNT]) == []


def test_one_field_is_no_sign_of_a_form_unless_a_row_of_its_list_is_edited_in_it() -> None:
    typed = AMOUNT["check"]["steps"][1]
    add = check("add", "A loan is added", [typed, {"action": "click", "target": {"role": "button", "name": "Add loan"}}], [shows("Balance $8,100")])
    other = check("details", "Details", [{"action": "click", "target": {"role": "button", "name": "Details of Car loan"}}, typed], [shows("x")])
    before = check("before", "The form is not open yet", [typed, OPEN], [shows("x")])
    for made in (add, other, before):
        assert _lines_of_a_row(GOAL, [made]) == [], made["id"]
    # "Name" of a person is no field of a loan, though the loan's form may have a "Name" too.
    person = PageFields(heading="Personal", names=["Name", "Country", "University"])
    named = check("name", "The name is saved", [OPEN, fill("Name", "q1"), SAVE], [shows("q1")])
    assert _lines_of_a_row(GOAL, [named], person) == []


def test_checks_that_use_one_field_say_nothing_of_the_others() -> None:
    """"The rate of a loan can be changed" is about one field, and nothing is missing from its checks."""
    assert _lines([check("rate", "The rate changes", [OPEN, fill("Interest rate (%)", "5.1"), SAVE], [shows("Rate 5.1%")])]) == []
    search = PageFields(heading="Find", names=["Country", "City"])
    assert _lines([EDITS], search) == []


def test_a_typed_date_uses_the_date_field_and_one_that_is_read_does_not() -> None:
    """A field that is only read may be one the app shows and does not save."""
    assert _lines([EDITS, check("d", "d", [OPEN, fill("When", "2027-03-01"), SAVE], [shows("ok")])]) == []
    read = check("d", "d", [OPEN], [{"kind": "value", "target": {"label": "First payment date"}, "equals": "x"}])
    assert _lines([EDITS, read]) == [LINE]
    assert still_unused([UnusedField(form="Quick add loan", field=DATE)], _of(EDITS, read))


def test_a_text_of_the_row_is_no_use_of_the_field_behind_it() -> None:
    """Seen live on the first draft with this rule: the checks expected the row's old date, so nothing was said of the field."""
    old = check("kept", "The rest is kept", FOUR, [shows("Monthly payment $165 | First payment 2027-01-15")])
    assert _lines([old]) == [LINE]
    three = check("three", "Three change", [s for s in FOUR if s["target"].get("label") != "Monthly payment"], [shows("Monthly payment $150")])
    assert _lines([three]) == ['The form "Quick add loan" on the page also has "Monthly payment (0 if deferred)" and a date field without a name. No check changes them.']


def test_a_field_without_a_name_and_a_kind_is_not_reported() -> None:
    assert _lines([EDITS], PageFields(heading="Quick add loan", names=[*FORM.names[:4], "(a field without a name)"])) == []


def test_a_check_added_later_takes_the_line_away() -> None:
    left = [UnusedField(form="Quick add loan", field=DATE)]
    assert still_unused(left, _of(EDITS)) == left and still_unused(left, _of(EDITS, DATED)) == []


def test_a_field_is_used_by_the_name_that_is_closest_to_it() -> None:
    """Found in review: a check that types an e-mail address hid that no check types the address."""
    form = PageFields(heading="Contact", names=["Email address", "Address", "Name", "Name on card"])
    typed = [check("c", "c", [OPEN, fill("Email address", "a@b.example"), fill("Name on card", "Q One"), fill("Name", "q"), SAVE], [shows("ok")])]
    assert _lines(typed, form) == ['The form "Contact" on the page also has "Address". No check changes it.']
    [left] = find_unused(_of(*typed), "\n".join(fact_lines([], [form], GOAL)))
    assert left.beside == ["Email address"] and still_unused([left], _of(*typed)) == [left]  # it still knows of the other after the draft
    assert still_unused([left], _of(check("a", "a", [OPEN, fill("Address", "Elm 1"), SAVE], [shows("Elm 1")]))) == []


def test_a_field_is_used_by_its_placeholder_or_its_test_id() -> None:
    also = {"First payment": ["YYYY-MM-DD", "due-input"]}
    form = PageFields(heading="Quick add loan", names=[*FORM.names[:4], "First payment"], also=also)
    line = 'The form "Quick add loan" on the page also has "First payment". No check changes it.'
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


def test_the_other_fields_are_asked_for_in_one_line_and_one_check_may_change_them_all() -> None:
    """Four lines would bring four more checks, each a replay of its own."""
    seen = "\n".join(["- main", *fact_lines(LOANS, [FORM], GOAL)])
    asked = notes(GOAL, _drafts(AMOUNT), seen)
    [mine] = [note for note in asked if "No check changes" in note.flag]
    assert mine.flag == ALL_FOUR and "one check that changes all of them" in mine.ask
    steps = [OPEN, fill("Loan name", "q1 atlas"), fill("Interest rate (%)", "5.1"), fill("Monthly payment", "165"), fill("Payment date", "2027-03-01"), SAVE]
    all_four = check("rest", "The other values are saved", steps, [shows("q1 atlas"), shows("Rate 5.1%"), shows("Monthly payment $165 | First payment 2027-03-01")])
    reads = check("reads", "Opens with its values", [OPEN], [{"kind": "value", "target": {"placeholder": "Interest rate (%)"}, "equals": "4.5"}])
    kept = settle(GOAL, _drafts(AMOUNT), _drafts(reads, all_four), seen)  # one that reads the fields takes nothing from it
    assert {"amount", "rest"} <= {name for name, _d, _c in kept}
    assert not [note for note in notes(GOAL, kept, seen) if "No check changes" in note.flag]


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
    assert LINE in _printed(again) and "No check changes" not in _printed(plain)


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
    said = 'The form "Quick add loan" on the page also has "Monthly payment (0 if deferred)" and a date field without a name. No check changes them.'
    assert shown[0]["unused_fields"] == [said] and outcome.unused_fields == [said]
    contract = ContractStore(root).load(outcome.contract_id)
    assert contract.unused_lines() == [said]
    assert "a date field without a name" in (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "a date field without a name" in pull_request_body(outcome, contract)
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["unused_fields"] == [said]
