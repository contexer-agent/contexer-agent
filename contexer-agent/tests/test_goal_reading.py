"""Which reading of the goal the checks are for: asked at the approval, and named in the result (#371).

Twice a run on a real project ended "Succeeded" with a form that had two of the five values the goal meant. The
draft had assumed "at minimum the amount" and said so once, among other lines, before the approval; the last
screen, the report and the pull request did not repeat it. The drafting model now marks such a choice in a
field of its answer. Code decides nothing about the words: it asks, and it repeats what was left open.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.cli.gate_cli import print_checklist
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.reading import Narrowed, passed_line
from contexer.controller.models import RunOutcome
from contexer.controller.shared import write_run_evidence
from contexer.crew.intent import MAX_QUESTIONS, run_intent
from contexer.crew.reviewer import provable, review
from contexer.evidence import RunDir
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController
from contexer.integrations import mcp_server
from contexer.intent.store import IntentSpec, IntentStore
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import CONTRACT_ID, GOAL, GOOD_JS, contract, contract_checks, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

LOAN = "The borrower can correct the values of a saved loan"
QUESTION = "Which values can be edited: all five, or only the amount?"
AMOUNT = "The loan amount is editable"
ALL_FIVE = "All five values of the saved loan are editable"
NARROW = {"question": QUESTION, "reading_a": AMOUNT, "reading_b": ALL_FIVE, "narrows": True}
SMALL = {
    "question": "Is the form on the page or in a dialog?",
    "reading_a": "On the page",
    "reading_b": "In a dialog",
    "narrows": False,
}
LEFT_OPEN = Narrowed(question=QUESTION, taken=AMOUNT, left_out=ALL_FIVE)
READING = f"Checks passed for this reading of the goal: {AMOUNT}"


def _flat(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


# -- the drafting model marks the choice; code asks it, or says that nobody did ----------------------


async def test_an_answer_that_does_not_say_whether_a_choice_narrows_the_goal_is_sent_back(tmp_path: Path) -> None:
    unmarked = {key: value for key, value in NARROW.items() if key != "narrows"}
    model = ScriptedChatModel(
        submit(behaviours=["A saved loan can be corrected"], questions=[unmarked]),
        submit(behaviours=["A saved loan can be corrected"], questions=[NARROW]),
    )
    result = await run_intent(LOAN, model, assume=True, run_dir=tmp_path)

    assert result.status == "ok" and result.steps == 2
    assert "narrows" in str(model.seen[1][-1].content)
    assert result.narrowed == [LEFT_OPEN]


async def test_a_question_nobody_can_answer_is_kept_as_the_reading_that_was_taken(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(behaviours=["A saved loan can be corrected"], questions=[SMALL, NARROW]))
    result = await run_intent(LOAN, model, assume=True, run_dir=tmp_path)

    assert result.questions == []
    assert result.narrowed == [LEFT_OPEN]  # the other question changes a check, and leaves nothing of the goal out
    assert sorted(result.spec.assumptions) == [
        "On the page (assumed without asking; the other reading was: In a dialog)",
        f"{AMOUNT} (assumed without asking; the other reading was: {ALL_FIVE})",
    ]


async def test_a_question_that_narrows_the_goal_is_asked_before_the_others(tmp_path: Path) -> None:
    small = [{**SMALL, "question": f"Small question {n}?"} for n in range(MAX_QUESTIONS)]
    model = ScriptedChatModel(submit(behaviours=["A saved loan can be corrected"], questions=[*small, NARROW]))
    result = await run_intent(LOAN, model, run_dir=tmp_path)

    assert [q.question for q in result.questions] == [QUESTION, "Small question 0?", "Small question 1?"]
    assert result.narrowed == [LEFT_OPEN]  # until somebody answers


async def test_an_assumption_marked_as_narrowing_is_sent_back_once_to_be_asked_as_a_question(tmp_path: Path) -> None:
    hidden = submit(behaviours=["A saved loan can be corrected"], assumptions=[{"text": f"At least {AMOUNT}", "narrows": True}])
    model = ScriptedChatModel(hidden, submit(behaviours=["A saved loan can be corrected"], questions=[NARROW]))
    result = await run_intent(LOAN, model, run_dir=tmp_path)
    assert [q.question for q in result.questions] == [QUESTION]
    told = str(model.seen[1][-1].content)
    assert f"At least {AMOUNT}" in told and "question" in told

    # A model that says it again keeps its draft. Nobody can be asked, so the choice is named instead.
    model = ScriptedChatModel(hidden, hidden)
    result = await run_intent(LOAN, model, run_dir=tmp_path)
    assert result.status == "ok" and result.questions == []
    assert result.narrowed == [Narrowed(taken=f"At least {AMOUNT}")]
    assert result.spec.assumptions == [f"At least {AMOUNT} (assumed without asking)"]


async def test_no_word_of_an_assumption_makes_it_a_narrowing_one(tmp_path: Path) -> None:
    said = "At minimum, only the amount is editable"
    model = ScriptedChatModel(submit(behaviours=["A saved loan can be corrected"], assumptions=[{"text": said, "narrows": False}]))
    result = await run_intent(LOAN, model, assume=True, run_dir=tmp_path)

    assert result.steps == 1 and result.narrowed == [] and result.spec.assumptions == [said]


async def test_a_question_the_person_answered_is_not_put_to_them_again(tmp_path: Path) -> None:
    corrected = IntentSpec(id="loan", goal=LOAN).with_correction(f"{QUESTION} {ALL_FIVE}")
    model = ScriptedChatModel(submit(behaviours=["All five values can be edited"], questions=[NARROW]))
    result = await run_intent(LOAN, model, stored=corrected, assume=True, run_dir=tmp_path)
    assert result.narrowed == [] and result.spec.assumptions == []

    chosen = IntentSpec(id="loan", goal=LOAN, assumptions=[LEFT_OPEN.chosen()])
    model = ScriptedChatModel(submit(behaviours=["The amount can be edited"], questions=[NARROW]))
    result = await run_intent(LOAN, model, stored=chosen, assume=True, run_dir=tmp_path)
    assert result.narrowed == [] and result.spec.assumptions == [LEFT_OPEN.chosen()]


async def test_what_nobody_was_asked_in_an_earlier_run_is_open_again_in_the_next(tmp_path: Path) -> None:
    """The intent file holds the earlier run's assumption. Read as settled, the next run would build the half in silence."""
    earlier = IntentSpec(id="loan", goal=LOAN, assumptions=["The list starts empty", LEFT_OPEN.assumption()])
    model = ScriptedChatModel(submit(behaviours=["The amount can be edited"]))
    result = await run_intent(LOAN, model, stored=earlier, assume=True, run_dir=tmp_path)

    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert AMOUNT not in task and "The list starts empty" in task
    assert result.spec.assumptions == ["The list starts empty"]


async def test_a_correction_about_something_else_keeps_the_reading_open(tmp_path: Path) -> None:
    earlier = IntentSpec(id="loan", goal=LOAN, assumptions=[LEFT_OPEN.assumption()])
    model = ScriptedChatModel(submit(behaviours=["The amount can be edited"], questions=[NARROW]))
    result = await run_intent(
        LOAN, model, stored=earlier, narrowed=[LEFT_OPEN], correction="Show the date too", assume=True, run_dir=tmp_path
    )

    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert QUESTION in task and ALL_FIVE in task and "unless the correction settles it" in task
    assert result.narrowed == [LEFT_OPEN] and result.spec.assumptions == [LEFT_OPEN.assumption()]


# -- the contract keeps it, so a later run of the same checks says it too ----------------------------


def test_the_reading_is_part_of_what_is_approved(tmp_path: Path) -> None:
    plain = contract(copy_todo(tmp_path))
    narrowed = plain.model_copy(update={"narrowed": [LEFT_OPEN]})
    assert narrowed.content_hash() != plain.content_hash()
    assert "narrowed" not in plain.to_file_dict()  # a contract with nothing left open is the file it always was

    store = ContractStore(tmp_path)
    store.save(narrowed.approved_by("Ada"))
    assert store.load(narrowed.id).narrowed == [LEFT_OPEN] and store.load(narrowed.id).status == "approved"
    path = store.path_for(narrowed.id)
    path.write_text(path.read_text(encoding="utf-8").replace('"left_out"', '"leftout"'), encoding="utf-8")
    with pytest.raises(ContractError, match="leftout"):
        store.load(narrowed.id)


def test_the_reading_is_shown_wherever_the_checks_are_read(tmp_path: Path) -> None:
    out = io.StringIO()
    shown = contract(copy_todo(tmp_path)).model_copy(update={"narrowed": [LEFT_OPEN]})
    print_checklist(Console(file=out, width=300, color_system=None), shown)
    said = _flat(out.getvalue())
    assert "one reading of the goal" in said and AMOUNT in said and ALL_FIVE in said


# -- the approval asks ------------------------------------------------------------------------------


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    """A project with no app to start, so the draft and the approval need no browser."""
    project = tmp_path / "no-app-yet"
    project.mkdir()
    (project / "notes.txt").write_text("nothing runs here yet\n", encoding="utf-8")
    return project


def _goal_run(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drafts: list[Any], *args: str, input: str | None = None, terminal: bool = True
) -> tuple[Any, AgentScript]:
    model = AgentScript(intent=drafts)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: terminal)
    command = ["run", "--dir", str(project), "--agent", "scripted", LOAN, "--model", str(turns), *args]
    return CliRunner().invoke(cli, command, input=input), model


def _drafts(*questions: list[dict[str, Any]], checks: int = 2) -> list[Any]:
    """One draft for each of ``questions``; each has one check more than the last, so a redraft is seen."""
    return [
        submit(behaviours=[f"Draft {n}"], questions=asked, checks=contract_checks()[: checks + n]) for n, asked in enumerate(questions)
    ]


def _only(project: Path) -> Contract:
    [stored] = ContractStore(project).list()
    return stored


def test_the_answer_to_a_narrowing_question_changes_the_draft(empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, model = _goal_run(empty, tmp_path, monkeypatch, _drafts([NARROW], [NARROW]), input="2\nn\n")
    out = _flat(result.output)

    assert result.exit_code == 2, result.output
    assert out.count(QUESTION) == 1  # asked once, and before the checks it decides
    assert out.index(QUESTION) < out.index(ALL_FIVE) < out.index(contract_checks()[0]["description"])
    assert len(model.seen["intent"]) == 2
    corrected = next(m for m in model.seen["intent"][1] if isinstance(m, HumanMessage)).text
    assert f"{QUESTION} {ALL_FIVE}" in corrected
    stored = _only(empty)
    assert len(stored.criteria) == 3 and stored.narrowed == []
    spec = IntentStore(empty).latest()
    assert spec is not None and [c.text for c in spec.corrections] == [f"{QUESTION} {ALL_FIVE}"]
    assert spec.assumptions == []


def test_an_answer_in_the_persons_own_words_is_the_correction(empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, _model = _goal_run(empty, tmp_path, monkeypatch, _drafts([NARROW], []), input="the amount and the rate\nn\n")
    assert result.exit_code == 2, result.output
    spec = IntentStore(empty).latest()
    assert spec is not None and [c.text for c in spec.corrections] == [f"{QUESTION} the amount and the rate"]


def test_choosing_the_first_reading_settles_it_without_another_draft(empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, model = _goal_run(empty, tmp_path, monkeypatch, _drafts([NARROW]), input="1\nn\n")
    assert result.exit_code == 2, result.output
    assert len(model.seen["intent"]) == 1
    assert _only(empty).narrowed == []  # the person said which: nothing is left to say in the result
    spec = IntentStore(empty).latest()
    assert spec is not None and spec.assumptions == [f"{AMOUNT} (your answer to: {QUESTION})"]


def test_a_question_passed_over_with_enter_stays_open_and_is_not_repeated(empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, _model = _goal_run(
        empty, tmp_path, monkeypatch, _drafts([NARROW], [NARROW]), input="\nshow the date too\nn\n"
    )
    out = _flat(result.output)
    assert result.exit_code == 2, result.output
    assert out.count("Answer in your own words") == 1
    assert out.count("one reading of the goal") == 2  # said above each of the two approvals
    assert _only(empty).narrowed == [LEFT_OPEN]


@pytest.mark.parametrize(("args", "terminal"), [(["--yes"], True), ([], False)], ids=["--yes", "no-terminal"])
def test_nobody_is_asked_without_a_person_and_the_reading_is_named_with_the_checks(
    empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], terminal: bool
) -> None:
    # A run with --yes goes on to the turn and the browser; what is looked at here is written before that.
    result, _model = _goal_run(empty, tmp_path, monkeypatch, _drafts([NARROW, SMALL]), *args, terminal=terminal)
    out = _flat(result.output)
    assert "Answer in your own words" not in out
    assert "one reading of the goal" in out and AMOUNT in out and ALL_FIVE in out
    small = out[out.index("Assumed without asking:") :]
    assert "In a dialog" in small and AMOUNT not in small.split("[")[0]  # said once, apart from the small choices
    assert _only(empty).narrowed == [LEFT_OPEN]


# -- the Reviewer is told what was assumed ----------------------------------------------------------

LOAN_DIFF = """diff --git a/src/loan.js b/src/loan.js
--- a/src/loan.js
+++ b/src/loan.js
@@ -1,0 +1,1 @@
+export const editable = ['amount'];
"""


async def test_the_reviewer_reads_what_was_assumed_and_says_what_the_change_leaves_out(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "loan.js").write_text("export const editable = ['amount'];\n", encoding="utf-8")
    model = ScriptedChatModel(
        submit(
            notes=[],
            not_done=[
                {"goal_says": "correct the values of a saved loan", "explanation": "Only the amount has a field; the rate has none."},
                {"goal_says": "delete a saved loan", "explanation": "There is no button for it."},
            ],
        )
    )
    result = await review(LOAN_DIFF, tmp_path, model, intent=LOAN, assumed=[LEFT_OPEN.line()], run_project_commands=False, lookup=None)

    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert AMOUNT in task and ALL_FIVE in task and "`not_done`" in task
    # A sentence code finds in the goal is a note to read; one it does not find is kept low, and code says why.
    found, invented = result.notes
    assert (found.severity, found.goal_says, found.source) == ("medium", "correct the values of a saved loan", "reviewer")
    assert "the rate has none" in found.explanation
    assert (invented.severity, invented.goal_says) == ("low", "") and invented.lowered
    # A model's word: it is no fact, and it neither starts a repair nor is a test asked for it.
    assert not found.backed and result.blocking == [] and provable(result.notes) == []


async def test_a_reviewer_told_of_no_assumption_is_asked_as_before(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(notes=[]))
    result = await review(LOAN_DIFF, tmp_path, model, intent=LOAN, run_project_commands=False, lookup=None)
    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert "assumed" not in task and result.notes == [] and result.status == "ok"


# -- the result says it, in the four places ---------------------------------------------------------


def _outcome(tmp_path: Path, **said: Any) -> RunOutcome:
    run = RunDir.create(tmp_path)
    return RunOutcome(
        run_id=run.run_id,
        contract_id=CONTRACT_ID,
        agent="scripted",
        terminal=said.pop("terminal", "succeeded"),
        reason="Every check proven in the browser.",
        run_dir=str(run.path),
        engine="graph",
        **said,
    )


def _screen(outcome: RunOutcome) -> list[str]:
    console = Console(record=True, width=300, force_terminal=False, color_system=None)
    run_cli._render(console, outcome)
    return [line for line in console.export_text().splitlines() if line.strip()]


def test_the_last_screen_says_for_which_reading_the_checks_passed(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path, narrowed=[LEFT_OPEN], assumed=["On the page", "The list starts empty"]))

    assert lines[0].endswith(READING) and "Succeeded" not in lines[0]
    assert "Every check proven in the browser." in lines[1]
    assert f"The goal can also mean: {ALL_FIVE}." in lines[2]
    assert "2 smaller choices" in lines[3] and "On the page" not in "\n".join(lines)  # counted here, listed in the report


def test_a_run_with_nothing_assumed_ends_as_it_did_before(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path))
    assert lines[0].endswith("Succeeded · Every check proven in the browser.")
    assert lines[1].split()[0] == "Report"
    assert passed_line([]) == ""


def test_a_run_that_did_not_succeed_keeps_its_first_line_and_still_names_the_reading(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path, terminal="failed_checks", narrowed=[LEFT_OPEN]))
    assert "Failed checks" in lines[0] and "Checks passed" not in "\n".join(lines)
    assert f"{AMOUNT}. The goal can also mean: {ALL_FIVE}." in "\n".join(lines)  # both: the first line names neither


def test_a_disputed_run_keeps_its_first_line_and_still_names_the_reading(tmp_path: Path) -> None:
    lines = _screen(_outcome(tmp_path, disputed="correct the values", narrowed=[LEFT_OPEN]))
    assert "Checks passed; the review disputes: «correct the values»" in lines[0]
    assert f"{AMOUNT}. The goal can also mean: {ALL_FIVE}." in "\n".join(lines)


def test_the_report_and_the_records_say_the_reading(tmp_path: Path) -> None:
    outcome = _outcome(tmp_path, narrowed=[LEFT_OPEN], assumed=["On the page"])
    write_run_evidence(tmp_path, outcome, RunDir(run_id=outcome.run_id, path=Path(outcome.run_dir)))
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert READING in report and ALL_FIVE in report and "On the page" in report
    saved = json.loads((Path(outcome.run_dir) / "result.json").read_text(encoding="utf-8"))
    assert saved["agent_run"]["narrowed"] == [LEFT_OPEN.model_dump()] and saved["agent_run"]["assumed"] == ["On the page"]

    answer = mcp_server._status(tmp_path, "")
    assert READING in answer and ALL_FIVE in answer

    bare = _outcome(tmp_path / "bare")
    write_run_evidence(tmp_path / "bare", bare, RunDir(run_id=bare.run_id, path=Path(bare.run_dir)))
    report = (Path(bare.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "reading of the goal" not in report and "Assumed" not in report
    assert "reading of the goal" not in mcp_server._status(tmp_path / "bare", "")


def test_the_pull_request_opens_with_the_reading(tmp_path: Path) -> None:
    checks = contract(copy_todo(tmp_path))
    body = pull_request_body(_outcome(tmp_path, narrowed=[LEFT_OPEN]), checks).splitlines()
    assert body[0].startswith("⚠️ **Checks passed for this reading of the goal:**") and AMOUNT in body[0] and ALL_FIVE in body[0]
    assert "reading of the goal" not in pull_request_body(_outcome(tmp_path), checks)


def test_the_last_event_of_a_json_run_holds_the_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(run_cli, "emit_json", events.append)
    outcome = _outcome(tmp_path, narrowed=[LEFT_OPEN], assumed=["On the page"])
    with pytest.raises(run_cli.typer.Exit) as ended:
        run_cli._finish(Console(file=io.StringIO()), outcome, None, None, False, None, False, json_output=True)
    assert ended.value.exit_code == 0  # what is said changes; what the checks decided does not
    [end] = events
    assert end["narrowed"] == [LEFT_OPEN.model_dump()] and end["assumed"] == ["On the page"]


# -- a whole run (needs a browser) -------------------------------------------------------------------


async def test_a_run_that_nobody_could_be_asked_in_says_the_reading_everywhere(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    (project / ".contexer" / "contracts" / f"{CONTRACT_ID}.json").unlink()
    model = AgentScript(
        intent=[
            submit(
                behaviours=["Tasks can be added"],
                questions=[NARROW],
                assumptions=[{"text": "The list starts empty", "narrows": False}],
                checks=contract_checks(),
            )
        ]
    )
    from contexer.agents import ScriptedAgent
    from contexer.controller.models import RunSettings

    controller = GraphController(
        project,
        ScriptedAgent([{"app.js": GOOD_JS}]),
        RunSettings(review=False, plan=False),
        model=model,
        runner=fast_runner(),
        ask=lambda request: {"approve": True, "by": "ci"},
        can_ask=False,
    )
    outcome = await controller.run_goal(GOAL)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.narrowed == [LEFT_OPEN] and outcome.assumed == ["The list starts empty"]
    assert _screen(outcome)[0].endswith(READING)
    assert READING in (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    [stored] = ContractStore(project).list()
    assert AMOUNT in pull_request_body(outcome, stored).splitlines()[0]
    # The same approved checks in a later run, with no draft of their own: the reading is still theirs.
    again = await GraphController(
        project, ScriptedAgent([{"app.js": GOOD_JS}]), RunSettings(review=False, plan=False), runner=fast_runner()
    ).run(stored)
    assert again.narrowed == [LEFT_OPEN] and _screen(again)[0].endswith(READING)
