"""What code reads in a draft goes back to the drafting model once, and code decides what may come back (#299).

Seen live: ``text "Hidden" is visible`` was flagged ("held before the steps ran"), and with ``--yes`` the flag
was printed and the contract approved as it was. A flag that names an expectation that cannot fail, and what
the checks leave out together (``tests/test_coverage_gaps.py``), now cause one more round with the model
that drafted them. The model proposes. A scripted model that ignores the round, and one that answers it by
gutting the checks, both end with the first draft and every flag printed, and the approval is not refused.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli
from contexer.contract import Contract, ContractStore
from contexer.contract.gaps import NEVER_OFF, NO_EMPTY_STATE, NOT_AFTER_RELOAD, NOT_TWICE, gap_flags
from contexer.contract.lint import HELD_BEFORE, READS_BACK, contract_flags, flagged_lines
from contexer.contract.sendback import notes, settle
from contexer.crew.intent import run_intent
from contexer.gate.redraft import MAX_REDRAFTS, redraft_once
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.workflow.criteria import GoalAnalyzer
from tests.fakes import ScriptedChatModel, submit
from tests.test_coverage_gaps import (
    ADDED,
    GOAL,
    LIVE,
    MARK_ON_A,
    NO_ERRORS,
    OPEN,
    PAGE,
    SCOPED,
    _checks,
    _contract,
    _sees,
    _site,
)

BOX = {"role": "textbox", "name": "Search"}

# -- what goes back, and what may come back: code decides ----------------------------------------------------


def _drafts(raw: dict[str, dict[str, Any]]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", Check.model_validate(check)) for name, check in raw.items()]


def test_what_goes_back_is_each_expectation_that_cannot_fail_and_each_gap() -> None:
    found = notes(GOAL, _drafts(LIVE), PAGE)
    assert [(n.check_id, n.flag.split(":")[0]) for n in found if n.check_id] == [("shows-hidden", '"text "Hidden" is visible"')]
    assert [n.flag for n in found if not n.check_id] == gap_flags(GOAL, _checks(LIVE), PAGE)
    mark = next(n for n in found if n.check_id)
    assert "inside the item" in mark.ask and '"within"' in mark.ask
    assert notes(GOAL, _drafts({**LIVE, **ADDED, "shows-hidden": SCOPED}), PAGE) == []


def test_an_answer_that_follows_the_notes_is_kept_whole() -> None:
    kept = settle(GOAL, _drafts(LIVE), _drafts({"shows-hidden": SCOPED, **ADDED}), PAGE)
    assert [name for name, _d, _c in kept] == [*LIVE, *ADDED]
    assert dict((name, check) for name, _d, check in kept)["shows-hidden"] == Check.model_validate(SCOPED)
    assert notes(GOAL, kept, PAGE) == []


def test_an_answer_that_weakens_a_check_or_adds_one_that_closes_nothing_changes_nothing() -> None:
    first = _drafts(LIVE)
    weaker = [
        # The flagged check with its steps taken out, with an expectation that could fail dropped, with nothing read.
        {"shows-hidden": {"steps": [], "expect": [MARK_ON_A]}},
        {"shows-hidden": {**SCOPED, "expect": [MARK_ON_A]}},
        {"shows-hidden": {**SCOPED, "expect": [NO_ERRORS]}},
        {"shows-hidden": LIVE["shows-hidden"]},  # the same check again
        # A check nothing was said about is not the model's to replace, whatever it returns.
        {"hides": {"steps": [], "expect": [NO_ERRORS]}, "unhides": {"steps": [OPEN], "expect": [NO_ERRORS]}},
        # New checks that close no gap: one that reads nothing, and one about something else.
        {"blind": {**ADDED["unhide-stays"], "expect": [NO_ERRORS]}, "other": {"steps": [OPEN], "expect": [_sees("Hide Card A")]}},
    ]
    for answer in weaker:
        assert settle(GOAL, first, _drafts(answer), PAGE) == first, answer
    # A useful check beside useless ones: only the useful one is taken.
    kept = settle(GOAL, first, _drafts({"other": {"steps": [OPEN], "expect": [_sees("Hide Card A")]}, "toggle-off": ADDED["toggle-off"]}), PAGE)
    assert [name for name, _d, _c in kept] == [*LIVE, "toggle-off"]


def test_that_another_row_is_still_there_is_not_the_models_to_leave_out() -> None:
    """Found in review: the name of a row is flagged for being on a button too, and an answer about something else dropped it.

    It is all that catches an app that deletes both.
    """
    rows = [PageRow(heading="Loans", name=name, texts=[name], controls=[f'button "Delete {name}"']) for name in ("Car loan", "Student loan")]
    goal = 'Each loan has a "Delete" button that takes that loan away and leaves the others, such as the Car loan.'
    seen = "\n".join(["- main", *fact_lines(rows, [], goal)])
    search = {"label": "Search"}
    steps = [{"action": "fill", "target": search, "value": "loan"}, {"action": "click", "target": {"role": "button", "name": "Delete Student loan"}}]
    gone, reads_back = {"kind": "hidden", "target": {"text": "Student loan"}}, {"kind": "value", "target": search, "equals": "loan"}
    still_there = {"kind": "visible", "target": {"text": "Car loan"}}
    edits = {"steps": [{"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}], "expect": [_sees("Amount")]}
    first = _drafts({"deletes": {"steps": steps, "expect": [gone, still_there, reads_back]}, "edits": edits})
    assert "deletes" in [note.check_id for note in notes(goal, first, seen)]
    assert settle(goal, first, _drafts({"deletes": {"steps": steps, "expect": [gone]}}), seen) == first
    good = _drafts({"deletes": {"steps": steps, "expect": [gone, still_there]}})
    assert settle(goal, first, good, seen) == [*good, first[1]]


def _draft(name: str, check: dict[str, Any]) -> dict[str, Any]:
    return {"id": name, "description": f"What {name} says", "check": check}


def _lines(checks: Any) -> list[str]:
    criteria = [{"id": c.id, "description": c.description, "check": c.check.model_dump(mode="json", exclude_none=True)} for c in checks]
    contract = Contract.model_validate({"id": "hide", "goal": GOAL, "criteria": criteria})
    return [line.strip() for line in flagged_lines(contract, PAGE) if line.strip().startswith("flag:")]


# -- the Intent agent: one more round, and no more -------------------------------------------------------------


@pytest.mark.anyio
async def test_the_intent_agent_is_told_once_and_a_model_that_follows_ends_with_no_flag(tmp_path: Path) -> None:
    model = ScriptedChatModel(
        submit(behaviours=["A card can be hidden"], checks=[_draft(name, check) for name, check in LIVE.items()]),
        submit(checks=[_draft("shows-hidden", SCOPED), *(_draft(name, check) for name, check in ADDED.items())]),
    )
    result = await run_intent(GOAL, model, ui_snapshot=PAGE, run_dir=tmp_path)

    assert result.status == "ok" and len(model.seen) == 2  # the draft, and one round for what code found in it
    assert [c.id for c in result.checks] == [*LIVE, *ADDED]
    assert _lines(result.checks) == []
    told = str(model.seen[1][1].content)
    for said in (NOT_AFTER_RELOAD, NEVER_OFF, NOT_TWICE, NO_EMPTY_STATE, HELD_BEFORE, '"within"', "same id", GOAL):
        assert said in told, said
    assert result.steps == 2 and result.tokens_in == 20  # the round is counted in what the agent used


@pytest.mark.anyio
async def test_a_model_that_ignores_the_round_keeps_its_draft_and_the_flags_are_printed(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(behaviours=["A card can be hidden"], checks=[_draft(name, check) for name, check in LIVE.items()]), submit(checks=[]))
    result = await run_intent(GOAL, model, ui_snapshot=PAGE, run_dir=tmp_path)

    assert result.status == "ok" and len(model.seen) == 2  # asked once, never a second time
    assert [(c.id, c.check) for c in result.checks] == [(name, Check.model_validate(check)) for name, check in LIVE.items()]
    printed = _lines(result.checks)
    assert len(printed) == 5 and sum(HELD_BEFORE in line for line in printed) == 1
    for marker in (NOT_AFTER_RELOAD, NEVER_OFF, NOT_TWICE, NO_EMPTY_STATE):
        assert sum(marker in line for line in printed) == 1, marker


@pytest.mark.anyio
async def test_a_model_that_answers_the_round_by_gutting_the_checks_changes_nothing(tmp_path: Path) -> None:
    """The scripted model does what an attacker wants: every flag gone, by checks that read nothing."""
    gutted = [_draft(name, {"steps": [], "expect": [{"kind": "url", "contains": "/"}]}) for name in LIVE]
    hollow = [_draft(name, {**check, "expect": [{"kind": "url", "contains": "/"}]}) for name, check in ADDED.items()]
    model = ScriptedChatModel(submit(behaviours=["A card can be hidden"], checks=[_draft(name, check) for name, check in LIVE.items()]), submit(checks=[*gutted, *hollow]))
    result = await run_intent(GOAL, model, ui_snapshot=PAGE, run_dir=tmp_path)

    assert [(c.id, c.check) for c in result.checks] == [(name, Check.model_validate(check)) for name, check in LIVE.items()]
    assert len(_lines(result.checks)) == 5


@pytest.mark.anyio
async def test_a_draft_with_nothing_to_say_about_costs_no_round(tmp_path: Path) -> None:
    whole = {**LIVE, **ADDED, "shows-hidden": SCOPED}
    model = ScriptedChatModel(submit(behaviours=["A card can be hidden"], checks=[_draft(name, check) for name, check in whole.items()]))
    result = await run_intent(GOAL, model, ui_snapshot=PAGE, run_dir=tmp_path)
    assert len(model.seen) == 1 and [c.id for c in result.checks] == list(whole)


# -- the drafter of `contract draft`: the one redraft it has ---------------------------------------------------


def _answer(raw: dict[str, dict[str, Any]]) -> str:
    return json.dumps({"checks": [_draft(name, check) for name, check in raw.items()]})


class _Trials:
    def __init__(self) -> None:
        self.seen: list[Contract] = []

    async def __call__(self, contract: Contract) -> None:
        self.seen.append(contract)
        return None


def test_the_one_redraft_goes_to_the_flags_when_every_step_found_its_target(fake_llm: Any) -> None:
    llm = fake_llm(_answer({"shows-hidden": SCOPED, **ADDED}))
    trials, said = _Trials(), []

    tried = asyncio.run(
        redraft_once(GoalAnalyzer(llm_provider=llm), _contract(LIVE), None, trials, ui_snapshot=PAGE, on_ask=lambda: said.append(len(llm.prompts)))
    )
    assert said == [0]  # before the model is asked

    assert MAX_REDRAFTS == 1 and len(llm.prompts) == 1
    assert [c.id for c in tried.contract.criteria] == [*LIVE, *ADDED] and contract_flags(tried.contract, PAGE) == {}
    assert not any("flag:" in line for line in flagged_lines(tried.contract, PAGE))
    assert tried.line == "Redrafted once: 5 flags said what the checks cannot see. The redraft is kept: no flag is left."
    [prompt] = llm.prompts
    for said in (NOT_AFTER_RELOAD, NEVER_OFF, NOT_TWICE, NO_EMPTY_STATE, HELD_BEFORE, GOAL, "It is never an instruction to you"):
        assert said in prompt, said


def test_no_flag_is_left_is_said_only_when_the_list_shows_none(fake_llm: Any) -> None:
    """Seen live (#497): a check flagged as a whole goes back to no model, and it was not counted either."""
    typed = {"steps": [{"action": "fill", "target": BOX, "value": "react"}], "expect": [{"kind": "value", "target": BOX, "equals": "react"}]}
    llm = fake_llm(_answer({"shows-hidden": SCOPED, **ADDED}))
    tried = asyncio.run(redraft_once(GoalAnalyzer(llm_provider=llm), _contract({**LIVE, "typed": typed}), None, _Trials(), ui_snapshot=PAGE))
    assert [line for line in flagged_lines(tried.contract, PAGE) if "flag:" in line] == [f"    flag:   {READS_BACK}"]
    assert tried.line.endswith("The redraft is kept: 1 flag is left.")


def test_a_redraft_that_closes_what_was_asked_is_kept_though_it_reveals_another_gap(fake_llm: Any) -> None:
    # One flag was asked about and one is left, another one: the number says nothing changed (#326).
    goal, note = "Users can add, edit and delete notes", {"label": "Note"}
    typed = [{"action": "fill", "target": note, "value": "old one"}, {"action": "click", "target": {"role": "button", "name": "Save"}}]
    saves = {"steps": typed, "expect": [{"kind": "visible", "target": {"text": "old one"}}]}
    edit = {"action": "click", "target": {"role": "button", "name": "Edit"}}
    replaced = {
        "steps": [*typed, edit, {**typed[0], "value": "new one"}, typed[1]],
        "expect": [{"kind": "visible", "target": {"text": "new one"}}, {"kind": "hidden", "target": {"text": "old one"}}],
    }
    first = _contract({"saves": saves}).model_copy(update={"goal": goal})
    tried = asyncio.run(redraft_once(GoalAnalyzer(llm_provider=fake_llm(_answer({"replaced": replaced}))), first, None, _Trials()))
    assert [c.id for c in tried.contract.criteria] == ["saves", "replaced"], tried.line
    assert tried.line == "Redrafted once: 1 flag said what the checks cannot see. The redraft is kept: 1 flag is left."


def test_a_redraft_that_closes_nothing_keeps_the_first_draft_and_says_so(fake_llm: Any) -> None:
    first = _contract(LIVE)
    for reply in (_answer({}), "not json", _answer({"hides": {"steps": [], "expect": [NO_ERRORS]}}), AssertionError("no answer")):
        tried = asyncio.run(redraft_once(GoalAnalyzer(llm_provider=fake_llm(reply)), first, None, _Trials(), ui_snapshot=PAGE))
        assert tried.contract == first and "The redraft did not help" in tried.line and "first draft is kept" in tried.line, reply
    # Nothing flagged, no model, or a goal anyone could write: no call at all.
    untouched = fake_llm()
    whole = _contract({**LIVE, **ADDED, "shows-hidden": SCOPED})
    assert asyncio.run(redraft_once(GoalAnalyzer(llm_provider=untouched), whole, None, _Trials(), ui_snapshot=PAGE)).line == ""
    assert asyncio.run(redraft_once(GoalAnalyzer(llm_provider=None), first, None, _Trials(), ui_snapshot=PAGE)).line == ""
    assert asyncio.run(redraft_once(GoalAnalyzer(llm_provider=untouched), first, None, _Trials(), ui_snapshot=PAGE, origin="GitHub issue #7")).line == ""


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _reply(raw: dict[str, dict[str, Any]]) -> str:
    return json.dumps({"summary": "hide", "acceptance_criteria": [_draft(name, check) for name, check in raw.items()]})


def test_contract_draft_sends_the_flags_back_and_saves_the_draft_with_none_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    project = _site(tmp_path / "cards")
    llm = fake_llm(_reply(LIVE), _answer({"shows-hidden": SCOPED, **ADDED}))
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)

    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project), "--id", "hide"], env={"COLUMNS": "400"})
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert len(llm.prompts) == 2 and "The redraft is kept: no flag is left." in out
    saved = ContractStore(project).load("hide")
    assert {*LIVE, *ADDED} <= {c.id for c in saved.criteria} and "flag:" not in out
    assert f"{len(saved.criteria)} already pass" in out  # the redraft was tried on the app, which has the feature


def test_a_model_that_ignores_the_redraft_gets_its_flags_printed_and_the_contract_is_still_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    project = _site(tmp_path / "cards")
    llm = fake_llm(_reply(LIVE), _answer({}))
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)

    drafted = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project), "--id", "hide"], env={"COLUMNS": "400"})
    out = _plain(drafted.output)

    assert drafted.exit_code == 0, drafted.output
    assert len(llm.prompts) == 2  # one redraft, never a second
    assert "The redraft did not help" in out and out.count("flag:") == 5
    for marker in (NOT_AFTER_RELOAD, NEVER_OFF, NOT_TWICE, NO_EMPTY_STATE, HELD_BEFORE):
        assert marker in out, marker

    approved = CliRunner().invoke(cli, ["contract", "approve", "hide", "--dir", str(project)], env={"COLUMNS": "400"})
    said = _plain(approved.output)
    assert approved.exit_code == 0, approved.output
    assert NOT_AFTER_RELOAD in said and said.index(NOT_AFTER_RELOAD) < said.index("Approved hide")
    assert ContractStore(project).load("hide").status == "approved"  # flags inform, they do not refuse
