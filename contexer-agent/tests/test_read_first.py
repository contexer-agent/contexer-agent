"""What a person has to read before merging stands in the first line of a run that passed (#355).

On a real project a check failed because `button "Save" is hidden` also matched the page's own button "Save profile
and spending". The repair turn renamed that button. Every check passed, the run said "Succeeded", and the renamed
button was only to be found in the diff. Code can see that much without knowing what the page is for: a text that
was there before the run, that the failure named, that the repair took out, and that the goal never mentions.
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from rich.console import Console

from contexer.agents.base import AgentTurn
from contexer.checkpoint.shadow import ShadowRepo
from contexer.cli import run_cli
from contexer.contract import Contract, ContractStore
from contexer.contract.reading import Narrowed, passed_line
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.controller import RunOutcome, RunSettings
from contexer.controller.models import Attempt
from contexer.controller.shared import write_run_evidence
from contexer.crew.reviewer import ReviewNote, blocking_notes, holds_pull_request, review
from contexer.crew.to_read import RepairTurn, taken_out, to_read
from contexer.evidence import RunDir
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController, nodes
from contexer.integrations import mcp_server
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import CONTRACT_ID, FIXTURE, GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

GOAL = "The borrower can correct the values of a saved loan"
PAGE = "app/dashboard/profile/page.tsx"
LABEL = "Save profile and spending"
# The failure as the coding agent was given it on the live run.
FAILURE = """[loans/cancel-closes] Cancel closes the loan edit form and leaves the loan unchanged. — REFUTED
  expected: button "Save" is hidden or absent
  actual:   visible: button "Save profile and spending" holds that name

[loans/empty-amount] An empty amount is blocked. — REFUTED
  no text "Balance $8,000 | Rate 4.5%" on the page; closest: a p with text "Balance $20,000 | Rate 6%", a label with text "Minimum hourly rate"
  expected: attribute "aria-invalid" of the field is "true"
"""


def _diff(path: str, removed: list[str], added: list[str]) -> str:
    return "\n".join(
        [
            f"diff --git a/{path} b/{path}",
            f"--- a/{path}",
            f"+++ b/{path}",
            f"@@ -10,{len(removed)} +10,{len(added)} @@",
            *[f"-{line}" for line in removed],
            *[f"+{line}" for line in added],
            "",
        ]
    )


RENAMED = _diff(
    PAGE,
    ["            {saving ? 'Saving...' : 'Save profile and spending'}"],
    ["            {saving ? 'Updating...' : 'Update profile and spending'}"],
)


# -- a text the repair took out ----------------------------------------------------------------------


def test_a_text_the_failure_named_and_the_repair_took_out_is_a_note_for_a_person() -> None:
    [note] = taken_out([RepairTurn(3, FAILURE, RENAMED)], RENAMED, [GOAL])

    assert note.file == PAGE and f'"{LABEL}"' in note.explanation and "attempt 3" in note.explanation
    assert (note.source, note.severity, note.backed, note.for_person) == ("scan", "medium", True, True)
    assert "the goal does not name it" in note.explanation  # what code can see; what the goal asks for it cannot
    # It never starts a repair, and it holds no pull request: whether the text may go is a person's to say.
    assert blocking_notes([note]) == [] and not holds_pull_request([note])


@pytest.mark.parametrize(
    ("turns", "change", "goal"),
    [
        ([RepairTurn(3, FAILURE, RENAMED)], RENAMED, f"{GOAL}. Rename save profile and spending to Update."),
        ([RepairTurn(3, "expected: heading \"Loans\" is visible", RENAMED)], RENAMED, GOAL),
        ([], RENAMED, GOAL),
        ([RepairTurn(3, FAILURE, _diff("app/x.tsx", ["<p>one</p>"], ["<p>two</p>"]))], RENAMED, GOAL),
        ([RepairTurn(2, FAILURE, RENAMED)], _diff("app/x.tsx", ["<p>one</p>"], ["<p>two</p>"]), GOAL),
        (
            [RepairTurn(3, FAILURE, RENAMED + _diff("app/save-bar.tsx", [], [f"  {LABEL}"]))],
            RENAMED + _diff("app/save-bar.tsx", [], [f"  {LABEL}"]),
            GOAL,
        ),
        ([RepairTurn(3, FAILURE, RENAMED.replace(PAGE, "tests/profile.test.tsx"))], RENAMED.replace(PAGE, "tests/profile.test.tsx"), GOAL),
        (
            [RepairTurn(3, FAILURE, _diff(PAGE, ["<input aria-invalid=\"true\" />"], ["<input />"]))],
            _diff(PAGE, ["<input aria-invalid=\"true\" />"], ["<input />"]),
            GOAL,
        ),
    ],
    ids=[
        "the goal names it",
        "no failure named it",
        "no repair turn",
        "another turn took it out",
        "it is back at the end",
        "it was moved",
        "only in a test",
        "a value of an attribute, not a text",
    ],
)
def test_other_changes_are_no_such_note(turns: list[RepairTurn], change: str, goal: str) -> None:
    assert taken_out(turns, change, [goal]) == []


TWO = f'The click matched 2 elements: button "Save", button "{LABEL}".'
BUTTON = f"  <Button>{LABEL}</Button>"


@pytest.mark.parametrize(
    ("failure", "removed", "added", "goal"),
    [
        ('the page has button "Post comment"', ["<button>Post comment</button>"], ["<button>Send</button>"], 'The button should read "Send"'),
        (TWO, [BUTTON], ["  <Button", "    disabled={saving}", "  >", "    Save profile", "    and spending", "  </Button>"], GOAL),
        (TWO, [BUTTON], ["  <Button>", '    Save profile{" "}', "    and spending", "  </Button>"], GOAL),
        (TWO, [BUTTON], ["  <Button><Icon /> Save profile and spending ✓</Button>"], GOAL),
        (TWO, [BUTTON], ["  <Button>Save Profile and Spending</Button>"], GOAL),
        (TWO, [BUTTON], ["  <Button>{t('profile.save')}</Button>"], GOAL),
        (TWO, ["  label={`Save profile and spending`}"], ["  label={`Save ${name}`}"], GOAL),
        (TWO, ["  <b>{{ 'Save profile and spending' }}</b>"], ["  <b>{{ label }}</b>"], GOAL),
        (
            'Pressing "Enter" did nothing; request "POST" /api failed; button "Enter" is there',
            ["  if (e.key === 'Enter') {", "  method: 'POST',"],
            ["  if (submit) {", "  method: 'PUT',"],
            GOAL,
        ),
        ('button "Terms &amp; rates" and button "Terms & rates"', ["<button>Terms & rates</button>"], ["<button>Terms &amp; rates</button>"], GOAL),
    ],
    ids=[
        "the goal asked for the new text",
        "wrapped over two lines",
        "wrapped with a space in braces",
        "an icon in the same tag",
        "another case",
        "a key of a message file",
        "a template literal",
        "a template of the server",
        "a key and a method in code",
        "written as an entity",
    ],
)
def test_what_a_program_cannot_be_sure_of_is_no_fact(failure: str, removed: list[str], added: list[str], goal: str) -> None:
    diff = _diff("src/Profile.tsx", removed, added)
    assert taken_out([RepairTurn(1, failure, diff)], diff, [goal]) == []


def test_code_beside_the_new_text_does_not_hide_that_the_old_one_is_gone() -> None:
    """A handler, a style or a class is no value that could bring the text back."""
    added = ["  <Button onClick={() => { update(form) }} disabled={busy} style={{ color: tone }}>", "    Update details", "  </Button>"]
    diff = _diff("src/Profile.tsx", [BUTTON], added)
    assert len(taken_out([RepairTurn(1, TWO, diff)], diff, [GOAL], final=lambda: added)) == 1


def test_a_text_that_still_stands_in_a_file_the_change_did_not_touch_was_not_taken_out() -> None:
    diff = _diff("src/Old.tsx", [BUTTON], [])
    turns = [RepairTurn(1, TWO, diff)]
    looked: list[int] = []

    def source(*texts: str) -> Any:
        return lambda: looked.append(1) or iter(texts)

    assert taken_out(turns, diff, [GOAL], final=source("const a = 1;", "<b>\n  Save profile\n  and spending\n</b>")) == []
    assert len(taken_out(turns, diff, [GOAL], final=source("const a = 1;", "Save profile and spendings"))) == 1
    assert len(looked) == 2
    # The source is read only when there is a text to look for.
    assert taken_out(turns, diff, [f"{GOAL}: {LABEL}"], final=source()) == [] and len(looked) == 2


def test_a_word_of_the_goal_that_only_holds_the_text_does_not_name_it() -> None:
    diff = _diff("src/P.tsx", ["  <button>Add</button>"], ["  <button>New</button>"])
    failure = 'matched 2 elements: button "Add", button "Add loan".'
    assert len(taken_out([RepairTurn(1, failure, diff)], diff, ["The address of the borrower can be edited"])) == 1
    assert taken_out([RepairTurn(1, failure, diff)], diff, ["The borrower can add a loan"]) == []
    # One word is code as often as it is a text: any use of it, spelt the same, leaves it open.
    assert len(taken_out([RepairTurn(1, failure, diff)], diff, [GOAL], final=lambda: ["list.add(1); address"])) == 1
    assert taken_out([RepairTurn(1, failure, diff)], diff, [GOAL], final=lambda: ["<p>Add</p>"]) == []


def test_two_things_the_person_said_do_not_make_a_name_together() -> None:
    diff = _diff("src/P.tsx", ["  <button>Save profile</button>"], ["  <button>Update</button>"])
    turn = RepairTurn(1, 'matched 2 elements: button "Save", button "Save profile".', diff)
    assert len(taken_out([turn], diff, ["Every change is one the borrower can save", "Profile pictures stay"])) == 1


def test_a_text_that_an_approved_check_wants_gone_was_asked_for() -> None:
    """The person approved "button Old offer is hidden or absent": that the repair removed it is no surprise to them."""
    failure = 'expected: button "Old offer" is hidden or absent\n  actual:   visible: button "Old offer"'
    diff = _diff("src/P.tsx", ["  <button>Old offer</button>"], [])
    turn = RepairTurn(1, failure, diff)
    assert len(taken_out([turn], diff, [GOAL])) == 1
    assert taken_out([turn], diff, [GOAL], wanted_gone=["Old offer"]) == []
    # The live run: the check wants "Save" gone, and that says nothing about the page's own longer button.
    assert len(taken_out([RepairTurn(3, FAILURE, RENAMED)], RENAMED, [GOAL], wanted_gone=["Save"])) == 1
    # Such a name is not one that the goal asked to see in the place of another.
    other = _diff("src/P.tsx", ["  <button>Save profile</button>"], ["  <button>Old offer</button>"])
    assert len(taken_out([RepairTurn(1, 'button "Save profile"', other)], other, [GOAL], wanted_gone=["Old offer"])) == 1


@pytest.mark.parametrize(("by", "names"), [("Ada", ["Old offer", "Sold out"]), (AUTOMATIC_APPROVAL, [])], ids=["a person", "--yes"])
def test_only_what_an_approved_check_wants_gone_counts_and_only_when_a_person_approved_it(tmp_path: Path, by: str, names: list[str]) -> None:
    """Not every name in a check: one it clicks or wants to see is a text the page has to keep."""
    project = copy_todo(tmp_path)
    check = {
        "steps": [{"action": "click", "target": {"role": "button", "name": "Add"}}],
        "expect": [
            {"kind": "hidden", "target": {"role": "button", "name": "Old offer"}},
            {"kind": "count", "target": {"text": "Sold out"}, "max": 0},
            {"kind": "count", "target": {"text": "Offer"}, "max": 2},
            {"kind": "visible", "target": {"role": "button", "name": "New offer"}},
        ],
    }
    criterion = {"id": "offers", "description": "The old offer is gone", "verification_method": "interactive_test", "check": check}
    checks = Contract.model_validate({"id": "offers", "goal": GOAL, "criteria": [criterion]}).approved_by(by)
    ctx = GraphController(project, RecordingAgent([]))._context(RunDir.create(project))
    ctx.contract = checks
    assert ctx.wanted_gone() == names


def test_a_name_that_was_cut_is_completed_from_the_source_and_masked_again() -> None:
    """The failure holds the first 60 characters of a name, so a password after them was never there to be masked."""
    name = "Sign in with the demo account demo@example.test and password hunter2-password"
    diff = _diff("src/L.tsx", [f"  <button>{name}</button>"], ["  <button>Demo</button>"])
    [note] = taken_out([RepairTurn(1, f'matched 2: button "{name[:59]}…"', diff)], diff, [GOAL], secrets=["hunter2-password"])
    assert "hunter2" not in note.explanation and "Sign in with the demo account" in note.explanation
    assert "hunter2" not in " ".join(to_read([note]))


def test_a_name_that_is_only_part_of_a_longer_text_was_not_taken_out() -> None:
    """The check's own name, "Save", is in the line that went; the page had no text "Save"."""
    assert [note.explanation.count('"Save"') for note in taken_out([RepairTurn(3, FAILURE, RENAMED)], RENAMED, [GOAL])] == [0]


# -- what is read first ------------------------------------------------------------------------------


def test_the_turn_after_one_that_was_stopped_is_read_with_the_failure_both_were_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A turn that was stopped in a command before it changed a file has no result (#324). The next one gets its prompt again."""
    monkeypatch.setattr(nodes, "failure_report", lambda failure: failure)
    shadow, page = ShadowRepo(tmp_path), tmp_path / "page.tsx"
    page.write_text(f"<button>{LABEL}</button>\n", encoding="utf-8")
    found = shadow.snapshot("r/1")
    page.write_text("<button>Update profile and spending</button>\n", encoding="utf-8")
    renamed = shadow.snapshot("r/3")

    def attempt(n: int, snapshot: str, *changed: str) -> dict[str, Any]:
        made = Attempt(
            n=n, kind="repair", fresh_session=False, agent=AgentTurn(status="completed"), snapshot=snapshot, changed_files=list(changed),
            outcome="error", score=0,
        )  # fmt: skip
        return made.model_dump(mode="json")

    ctx: Any = SimpleNamespace(result={1: FAILURE, 3: "nothing failed"}.get, shadow=shadow, secrets=lambda: [])
    state: Any = {
        "attempts": [attempt(1, found, "page.tsx"), attempt(2, found), attempt(3, renamed, "page.tsx")],
        "snapshots": {"1": found, "2": found, "3": renamed},
    }
    turns = nodes._repair_turns(ctx, state)
    assert [(turn.n, turn.failure, bool(turn.diff.strip())) for turn in turns] == [(2, FAILURE, False), (3, FAILURE, True)]
    [note] = taken_out(turns, shadow.diff(found, renamed, max_chars=None), [GOAL])
    assert LABEL in note.explanation


@pytest.mark.parametrize("unit", ["a-b", "{{", "${", "<%=", "> {", "'Some text' ", "className=\""])
def test_a_built_bundle_beside_a_text_that_is_gone_is_read_in_little_time(unit: str) -> None:
    """The whole diff is read, and a bundle is one line of any length."""
    change = _diff(PAGE, [f"<button>{LABEL}</button>"], [unit * (200_000 // len(unit))])
    began = time.process_time()
    [note] = taken_out([RepairTurn(3, FAILURE, change)], change, [GOAL])
    assert time.process_time() - began < 10 and LABEL in note.explanation


def _note(**over: Any) -> ReviewNote:
    note = {"file": "app/api/financial-data.ts", "line": 116, "severity": "medium", "category": "logic", "explanation": "The rate is dropped. It is not sent."}
    return ReviewNote.model_validate({**note, **over})


NOT_DONE = {"file": "", "line": 0, "for_person": True, "explanation": "Only the amount has a field. The rate has none."}


def test_a_program_s_fact_comes_before_a_model_s_reading_and_each_says_which_it_is() -> None:
    [gone] = taken_out([RepairTurn(3, FAILURE, RENAMED)], RENAMED, [GOAL])
    left_out = _note(**NOT_DONE, goal_says="correct the values")
    assert to_read([_note(severity="high", category="security", explanation="Anyone can read it."), left_out, gone]) == [
        f'The text "{LABEL}" was taken out of profile/page.tsx',
        "api/financial-data.ts:116, a model's reading: Anyone can read it",
        "a model's reading: Only the amount has a field",
    ]
    # Its own test failed when a program ran it. What the note says is a model's all the same.
    [said] = to_read([_note(severity="high", backed=True)])
    assert said == "api/financial-data.ts:116, a model's reading: The rate is dropped"


def test_a_medium_opinion_is_a_row_and_does_not_turn_the_first_line_yellow(tmp_path: Path) -> None:
    """All three good runs on record had one. A warning on every run is read by nobody."""
    notes = [_note(), _note(line=9, backed=True), _note(**NOT_DONE)]  # the last quotes nothing of the goal
    assert to_read(notes) == []
    lines = _screen(_outcome(tmp_path, review=notes, read_first=to_read(notes)))
    assert lines[0].endswith("Succeeded · Every check proven in the browser.")
    rows = [line for line in lines if "The rate is dropped" in line or "Only the amount" in line]
    assert len(rows) == 3 and all("a model's reading:" in row for row in rows)


def test_a_model_s_note_is_one_line_on_the_screen_and_whole_in_the_report(tmp_path: Path) -> None:
    long = "The rate is dropped " + "and the term too " * 30 + "at the end."
    outcome = _outcome(tmp_path, review=[_note(explanation=long)])
    [row] = [line for line in _screen(outcome) if "The rate is dropped" in line]
    assert "…" in row and "at the end." not in row and len(row) < 260
    write_run_evidence(tmp_path, outcome, RunDir(run_id=outcome.run_id, path=Path(outcome.run_dir)))
    assert "at the end." in (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "over",
    [
        {"severity": "low"},
        {"source": "command", "backed": True, "severity": "high", "unfinished": True},  # the reason of the run says it
        {"proof": {"file": "a.test.js", "code": "c", "quote": "q", "status": "passed"}},  # its own test did not support it
        {"proof": {"file": "a.test.js", "code": "c", "quote": "q", "status": "kept"}},  # the repair fixed it
        {"check": {"quote": "q", "status": "passed", "said": ""}},  # answered in the browser
        {"check": {"quote": "q", "status": "fixed", "said": ""}},
    ],
    ids=["low", "unfinished", "test passed", "test kept", "check passed", "check fixed"],
)
def test_a_note_that_asks_nothing_of_a_person_is_not_among_them(over: dict[str, Any]) -> None:
    assert to_read([_note(**over)]) == []


def test_a_long_note_is_cut_at_a_word_and_shows_that_it_was() -> None:
    [said] = to_read([_note(severity="high", explanation="The interest rate " + "of the saved loan " * 20)])
    assert said.endswith("loan…") or said.endswith("saved…") or said.endswith("the…") or said.endswith("of…")
    assert len(said) <= 160


def test_a_secret_is_masked_before_a_line_is_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cut first, what is left of a key is no key any more: nothing finds it, and its start is shown."""
    monkeypatch.setenv("OPENAI_API_KEY", "correct-horse-battery-staple-99")

    def said(letters: int) -> str:
        return f"See {'x' * letters}correct-horse-battery-staple-99 in the log"

    [first] = to_read([_note(severity="high", explanation=said(70))])
    line = passed_line([Narrowed(taken=said(85), left_out="All of it")], [])
    rows = "\n".join(_screen(_outcome(tmp_path, review=[_note(explanation=said(140))])))
    for shown in (first, line, rows):
        assert "See xxx" in shown and "correct-ho" not in shown


def test_the_note_the_headline_disputes_with_is_not_said_twice() -> None:
    disputes = _note(severity="high", goal_says="correct the values of a saved loan")
    assert to_read([disputes, _note(line=9, severity="high")]) == ["api/financial-data.ts:9, a model's reading: The rate is dropped"]


# -- the first line, in every place ------------------------------------------------------------------

READING = Narrowed(question="All five, or only the amount?", taken="The loan amount is editable", left_out="All five values are editable")


def test_the_first_line_names_at_most_two_things() -> None:
    assert passed_line([], []) == ""
    assert passed_line([], ["A"]) == "Checks passed · read 1 thing before merging: A"
    assert passed_line([], ["A", "B"]) == "Checks passed · read 2 things before merging: A; B"
    assert passed_line([], ["A", "B", "C", "D"]) == "Checks passed · read 4 things before merging: A; B and 2 more"
    # The reading of the goal is one of the two.
    first = "Checks passed for a model's reading of the goal: The loan amount is editable"
    assert passed_line([READING], []) == first
    assert passed_line([READING], ["A"]) == f"{first} · read 1 thing before merging: A"
    assert passed_line([READING], ["A", "B"]) == f"{first} · read 2 things before merging: A and 1 more"


def _outcome(tmp_path: Path, **said: Any) -> RunOutcome:
    run = RunDir.create(tmp_path)
    return RunOutcome(
        run_id=run.run_id, contract_id=CONTRACT_ID, agent="scripted", terminal=said.pop("terminal", "succeeded"),
        reason="Every check proven in the browser.", run_dir=str(run.path), engine="graph", **said,
    )  # fmt: skip


def _screen(outcome: RunOutcome) -> list[str]:
    console = Console(record=True, width=400, force_terminal=False, color_system=None)
    run_cli._render(console, outcome)
    return [line for line in console.export_text().splitlines() if line.strip()]


def test_the_notes_are_right_under_the_first_line_that_counts_them(tmp_path: Path) -> None:
    notes = [_note(severity="high")]
    lines = _screen(_outcome(tmp_path, review=notes, read_first=to_read(notes), assumed=["The list starts empty"]))
    assert lines[0].endswith("Checks passed · read 1 thing before merging: api/financial-data.ts:116, a model's reading: The rate is dropped")
    assert lines[1].split()[0] == "Checks" and "Every check proven in the browser." in lines[1]
    assert lines[2].split()[0] == "Review" and "It is not sent." in lines[2]


def test_a_run_with_nothing_to_read_ends_as_it_did_before(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path, review=[_note(severity="low")]))
    assert lines[0].endswith("Succeeded · Every check proven in the browser.") and "read" not in lines[0]


def test_a_disputed_run_keeps_its_line_and_the_rest_to_read_is_in_the_pull_request(tmp_path: Path) -> None:
    outcome = _outcome(tmp_path, disputed="delete them", read_first=["A"])
    assert "Checks passed; the review disputes: «delete them» · Every check proven" in _screen(outcome)[0]
    body = pull_request_body(outcome, contract(copy_todo(tmp_path))).splitlines()
    assert body[0].startswith("⚠️ **Checks passed; the review disputes:**") and "**Read before merging:** A" in "\n".join(body[:4])


def test_the_pull_request_the_report_and_the_records_say_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcome = _outcome(tmp_path, review=[_note()], read_first=["The text \"Save all\" was taken out of page.tsx", "B"])
    line = 'read 2 things before merging: The text "Save all" was taken out of page.tsx; B'
    first = pull_request_body(outcome, contract(copy_todo(tmp_path))).splitlines()[0]
    assert first.startswith("⚠️ **Checks passed · read 2 things before merging:**") and '"Save all"' in first

    write_run_evidence(tmp_path, outcome, RunDir(run_id=outcome.run_id, path=Path(outcome.run_dir)))
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "read 2 things before merging" in report and "Save all" in report
    saved = json.loads((Path(outcome.run_dir) / "result.json").read_text(encoding="utf-8"))
    assert saved["agent_run"]["read_first"] == outcome.read_first
    assert line in mcp_server._status(tmp_path, "")

    events: list[dict[str, Any]] = []
    monkeypatch.setattr(run_cli, "emit_json", events.append)
    with pytest.raises(run_cli.typer.Exit) as ended:
        run_cli._finish(Console(file=io.StringIO()), outcome, None, None, False, None, False, json_output=True)
    assert ended.value.exit_code == 0 and events[0]["read_first"] == outcome.read_first


def test_a_run_that_did_not_succeed_keeps_its_first_line(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path, terminal="failed_checks", review=[_note()], read_first=[]))
    assert "Failed checks" in lines[0] and "before merging" not in "\n".join(lines)


# -- the Reviewer reads what code found --------------------------------------------------------------


async def test_the_reviewer_is_given_the_texts_that_were_taken_out(tmp_path: Path) -> None:
    gone = taken_out([RepairTurn(3, FAILURE, RENAMED)], RENAMED, [GOAL])
    model = ScriptedChatModel(submit(notes=[]))
    result = await review(RENAMED, tmp_path, model, intent=GOAL, known=gone, run_project_commands=False, lookup=None)

    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert "Already found by a program" in task and f'The text "{LABEL}" was taken out of' in task
    assert result.notes == gone and result.blocking == []


# -- a whole run (needs a browser) -------------------------------------------------------------------


def _with_a_check_the_label_trips(project: Path) -> Contract:
    """The todo app's checks, and one like the live run's: its name is also the start of the page's own button."""
    checks = contract(project)
    extra = {
        "id": "no-clear",
        "description": "There is no Clear button in the list",
        "verification_method": "interactive_test",
        "check": {"steps": [], "expect": [{"kind": "hidden", "target": {"role": "button", "name": "Clear"}}]},
    }
    store = ContractStore(project)
    data = checks.model_dump(mode="json", by_alias=True, exclude_none=True)
    store.save(Contract.model_validate({**data, "criteria": [*data["criteria"], extra], "approval": None}))
    return store.approve(CONTRACT_ID, by="tester")


async def test_a_run_that_renamed_a_label_to_pass_a_check_names_the_label_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    project = copy_todo(tmp_path)
    approved = _with_a_check_the_label_trips(project)
    page = (FIXTURE / "app" / "index.html").read_text(encoding="utf-8")
    agent = RecordingAgent([{"app.js": GOOD_JS + "// one\n"}, {"index.html": page.replace("Clear completed", "Remove completed")}])
    model = AgentScript(reviewer=[submit(notes=[])])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2, plan=False), runner=fast_runner(), model=model).run(approved)

    # What the checks decided is what it was: they passed, and the note costs no turn.
    assert outcome.terminal == "succeeded" and outcome.exit_code == 0, outcome.reason
    assert len(agent.prompts) == 2 and 'button "Clear completed" holds that name' in agent.prompts[1]
    assert outcome.read_first == ['The text "Clear completed" was taken out of index.html']
    first = _screen(outcome)[0]
    assert "Checks passed · read 1 thing before merging:" in first and '"Clear completed"' in first
    assert "Clear completed" in pull_request_body(outcome, approved).splitlines()[0]


async def test_a_run_that_removed_what_the_person_approved_removing_is_not_yellow_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    project = copy_todo(tmp_path)
    page = (project / "index.html").read_text(encoding="utf-8")
    (project / "index.html").write_text(page.replace("</body>", "<p>Old offer</p>\n</body>"), encoding="utf-8")
    extra = {
        "id": "offer-gone",
        "description": "The old offer is gone",
        "verification_method": "interactive_test",
        "check": {"steps": [], "expect": [{"kind": "hidden", "target": {"text": "Old offer"}}]},
    }
    store = ContractStore(project)
    data = contract(project).model_dump(mode="json", by_alias=True, exclude_none=True)
    store.save(Contract.model_validate({**data, "criteria": [*data["criteria"], extra], "approval": None}))
    approved = store.approve(CONTRACT_ID, by="tester")
    agent = RecordingAgent([{"app.js": GOOD_JS + "// one\n"}, {"index.html": page}])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2, plan=False), runner=fast_runner()).run(approved)

    assert outcome.terminal == "succeeded" and len(agent.prompts) == 2, outcome.reason
    assert "Old offer" in agent.prompts[1]
    assert outcome.read_first == [] and "Succeeded" in _screen(outcome)[0]


async def test_a_run_that_renamed_nothing_says_what_it_said_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    project = copy_todo(tmp_path)
    agent = RecordingAgent([{"app.js": "throw new Error('half');\n"}, {"app.js": GOOD_JS + "// done\n"}])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2, plan=False), runner=fast_runner()).run(contract(project))

    assert outcome.terminal == "succeeded" and outcome.read_first == [], outcome.review
    assert "Succeeded · Every check proven in the browser." in _screen(outcome)[0]
