"""The agent suite: one of Contexer's own agents alone, on fixed cases, scored by code (#247).

Every other suite drives a whole run, so a change to one agent's prompt or model could not be judged
on its own. Here a case is the agent's task, the fixture its tools read (when it has tools) and a scorer
in code; the runner repeats it and reports the score, the model calls and the tokens. No test here
starts an app, a browser or a run loop, and the model is a script.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel
from typer.testing import CliRunner

from contexer.bench import intent_cases, triage_cases
from contexer.bench.agent import SUITES, AgentSuite, Case, Score, results_markdown, run_agent_bench, suite
from contexer.bench.stats import Rate
from contexer.cli import app as cli
from contexer.crew import AgentSpec, run_agent
from contexer.crew.triage import MOVES, legal_moves
from tests.fakes import AgentScript, ScriptedChatModel, says, submit

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).resolve().parents[1] / "bench" / "fixtures"


class Echo(BaseModel):
    value: str


def _task(messages: list[BaseMessage]) -> str:
    return next(str(m.content) for m in messages if isinstance(m, HumanMessage))


async def _run(case: Case, model: Any, *, run_dir: Path | None) -> Any:
    """One agent, one task: no app, no browser, no run loop."""
    return await run_agent(AgentSpec(name="echo", system_prompt="Say it back.", output_schema=Echo), model, [], case.task, run_dir=run_dir)


def _score(case: Case, answer: Any) -> Score:
    said = answer.output.value if answer.output is not None else ""
    return Score(1.0, ()) if said == case.expect else Score(0.0, (f"said {said!r}, not {case.expect!r}",))


def _echo(cases: list[Case] | None = None) -> AgentSuite:
    listed = cases or [Case(name="one", task="Say 1.", expect="1"), Case(name="two", task="Say 2.", expect="2")]
    return AgentSuite(agent="echo", cases=lambda: listed, run=_run, score=_score)


def _always(value: str, calls: int = 20) -> ScriptedChatModel:
    return ScriptedChatModel(*[submit(value=value)] * calls)


# -- the runner ------------------------------------------------------------------------------------


async def test_a_case_runs_one_agent_once_and_code_scores_what_it_answered(tmp_path: Path) -> None:
    model = _always("1")
    seen: list[str] = []
    report = await run_agent_bench(_echo(), model, on_run=lambda run: seen.append(run.case))

    assert seen == ["one", "two"] and len(model.seen) == 2  # one model call a case: nothing else ran
    one, two = report.runs
    assert (one.case, one.score, one.notes, one.calls, one.status) == ("one", 1.0, [], 1, "ok")
    assert (two.case, two.score, two.notes) == ("two", 0.0, ["said '1', not '2'"])
    assert (one.tokens_in, one.tokens_out) == (10, 5)
    assert (report.suite, report.agent, report.repeats) == ("agent", "echo", 1)
    assert report.score() == 0.5
    assert report.rates() == {"runs with a full score": Rate(1, 2)}
    assert report.spend()["model calls"].total == 2 and report.spend()["input tokens"].total == 20


async def test_repeats_run_every_case_again_and_a_case_is_reported_once_with_its_mean(tmp_path: Path) -> None:
    answers = iter(["1", "2", "1", "1", "x", "2"])  # case one: right, right, wrong; case two: right, wrong, right
    model = ScriptedChatModel(*[lambda _messages: submit(value=next(answers))] * 6)
    report = await run_agent_bench(_echo(), model, repeats=3)

    assert [(r.case, r.repeat) for r in report.runs] == [("one", 0), ("two", 0), ("one", 1), ("two", 1), ("one", 2), ("two", 2)]
    one, two = report.by_case()
    assert (one.case, one.runs, one.calls, one.tokens_in) == ("one", 3, 3, 30)
    assert one.score == pytest.approx(2 / 3) and two.score == pytest.approx(2 / 3)
    assert report.score() == pytest.approx(4 / 6) and report.rates() == {"runs with a full score": Rate(4, 6)}
    page = results_markdown(report)
    assert "| one | 0.67 | 3 |" in page and "--suite agent --agent echo --repeats 3" in page
    assert "runs with a full score 4/6, 67% (95% interval" in page


async def test_a_run_that_could_not_be_scored_is_not_a_zero(tmp_path: Path) -> None:
    """A case whose run raised says nothing about the agent's answer: it is counted as not scored, never as 0."""

    async def run(case: Case, model: Any, *, run_dir: Path | None) -> Any:
        if case.name == "two":
            raise RuntimeError("the fixture is missing")
        return await _run(case, model, run_dir=run_dir)

    report = await run_agent_bench(AgentSuite("echo", _echo().cases, run, _score), _always("1"))

    one, two = report.runs
    assert (two.score, two.status) == (None, "error") and "the fixture is missing" in two.error
    assert report.score() == 1.0 and report.rates() == {"runs with a full score": Rate(1, 1)}
    assert "1 run was not scored" in results_markdown(report)


async def test_an_agent_that_gave_no_answer_is_scored_by_the_scorer_and_its_calls_are_counted(tmp_path: Path) -> None:
    model = ScriptedChatModel(*[says("I would rather not.")] * 9)
    report = await run_agent_bench(_echo([Case(name="one", task="Say 1.", expect="1")]), model)

    [run] = report.runs
    assert (run.score, run.status, run.calls) == (0.0, "invalid_output", 3)


async def test_only_some_cases_or_a_sample_and_a_case_nobody_has(tmp_path: Path) -> None:
    report = await run_agent_bench(_echo(), _always("2"), only=["two"])
    assert [r.case for r in report.runs] == ["two"] and report.sample is None

    sampled = await run_agent_bench(_echo(), _always("2"), sample=1)
    assert [r.case for r in sampled.runs] == ["one"] and (sampled.sample, sampled.cases) == (1, ["one"])

    with pytest.raises(ValueError, match="no case named 'three'"):
        await run_agent_bench(_echo(), _always("2"), only=["three"])


async def test_the_transcripts_are_kept_when_a_folder_is_given(tmp_path: Path) -> None:
    await run_agent_bench(_echo(), _always("1"), repeats=2, keep_dir=tmp_path / "kept")

    assert (tmp_path / "kept" / "one-0" / "agents" / "echo.jsonl").is_file()
    assert (tmp_path / "kept" / "two-1" / "agents" / "echo.jsonl").is_file()


async def test_a_scorer_may_answer_with_a_bare_number_and_a_score_stays_between_0_and_1(tmp_path: Path) -> None:
    report = await run_agent_bench(AgentSuite("echo", _echo().cases, _run, lambda case, answer: 7), _always("1"))

    assert [r.score for r in report.runs] == [1.0, 1.0]

    # A pair of the number and the reasons is read like a Score, so a module needs nothing of the runner's to be a suite.
    paired = await run_agent_bench(AgentSuite("echo", _echo().cases, _run, lambda case, answer: (0.25, ["a quarter right"])), _always("1"))
    assert [(r.score, r.notes) for r in paired.runs] == [(0.25, ["a quarter right"])] * 2


def test_a_suite_is_three_plain_functions_of_a_module_and_an_unknown_agent_is_refused() -> None:
    assert set(SUITES) >= {"triage", "intent", "diagnoser"}
    diagnoser = suite("diagnoser")  # its cases are read from the fixture apps, as the runner hands them
    assert {case.name for case in diagnoser.cases(FIXTURES)} >= {"todo/count-ignores-done"}
    found = suite("triage")
    assert (found.agent, found.run, found.score) == ("triage", triage_cases.run, triage_cases.score)
    with pytest.raises(ValueError, match="no cases for an agent named 'nobody'.*intent.*triage"):
        suite("nobody")


# -- Triage: the move for a set of situations ----------------------------------------------------------


def test_the_triage_cases_are_situations_whose_expected_moves_code_allows() -> None:
    cases = triage_cases.cases()

    assert len(cases) >= 10 and len({case.name for case in cases}) == len(cases)
    for case in cases:
        assert case.expect and set(case.expect) <= set(legal_moves(case.task)), case.name  # a scorer never asks for an illegal move
        assert set(case.expect) < set(MOVES), case.name  # and never accepts every move


async def test_triage_is_scored_on_the_move_the_model_chose_and_not_on_what_the_rules_then_did(tmp_path: Path) -> None:
    cases = {case.name: case for case in triage_cases.cases()}

    def right(messages: list[BaseMessage]) -> Any:
        task = _task(messages)
        case = next(c for c in cases.values() if triage_cases.task_text(c) == task)
        return submit(move=sorted(case.expect)[0], reason="What the history shows.")

    report = await run_agent_bench(suite("triage"), ScriptedChatModel(*[right] * len(cases)))
    assert report.score() == 1.0 and all(run.calls == 1 for run in report.runs)

    # A model that answers one move whatever it is shown: right where that move is right, and where the move
    # is not allowed it is told twice, the rules decide, and the case scores 0 even when the rules' move is the expected one.
    stuck = await run_agent_bench(suite("triage"), AgentScript())
    by_name = {run.case: run for run in stuck.runs}
    for name, case in cases.items():
        run = by_name[name]
        if "repair_same_session" in case.expect:
            assert (run.score, run.calls) == (1.0, 1), name
        elif "repair_same_session" not in legal_moves(case.task):
            assert (run.score, run.calls) == (0.0, 3) and "the rules decided" in " ".join(run.notes), name
        else:
            assert run.score == 0.0 and "repair_same_session" in " ".join(run.notes), name
    assert 0.0 < (stuck.score() or 0.0) < 1.0


# -- Intent: checks drafted from the fixture apps' goals ------------------------------------------------


def test_the_intent_cases_are_the_fixture_apps_whose_page_code_can_read() -> None:
    cases = {case.name: case for case in intent_cases.cases(FIXTURES)}

    assert {"todo", "signup", "notes", "shop", "bookings"} <= set(cases)
    todo = cases["todo"]
    assert todo.task.goal == "Users can add, complete and delete tasks, and the remaining count stays correct"
    for line in ('heading "Todo"', 'textbox "What needs doing?"', 'button "Add"', 'button "Clear completed"', "remaining-count"):
        assert line in todo.task.page, line
    assert "no browser ran" in todo.task.page  # said to the agent: this is the page's source, not a live page
    assert "app.js" not in todo.task.page and "<script" not in todo.task.page


def test_code_can_tell_whether_a_locator_names_something_the_page_has() -> None:
    page = intent_cases.read_page((FIXTURES / "todo" / "app" / "index.html").read_text(encoding="utf-8"))

    for there in (
        {"placeholder": "What needs doing?"}, {"role": "button", "name": "add"}, {"role": "heading"}, {"text": "0 left"},
        {"test_id": "remaining-count"}, {"label": "Tasks"}, {"css": "#task-input"}, {"css": "[data-testid='remaining-count']"},
    ):  # fmt: skip
        assert page.has(there) is True, there
    for missing in ({"role": "button", "name": "Remove everything"}, {"placeholder": "Search"}, {"test_id": "total"}, {"css": "#nope"}):
        assert page.has(missing) is False, missing
    assert page.has({"css": "main > form input:first-child"}) is None  # code does not judge what it cannot read


async def test_intent_is_scored_on_checks_that_validate_and_begin_on_something_the_page_has(tmp_path: Path) -> None:
    there = {
        "id": "add-shows-task",
        "description": "Adding a task shows it in the list",
        "check": {
            "steps": [
                {"action": "fill", "target": {"placeholder": "What needs doing?"}, "value": "Buy milk"},
                {"action": "click", "target": {"role": "button", "name": "Add"}},
            ],
            "expect": [{"kind": "visible", "target": {"text": "Buy milk"}}],
        },
    }
    not_there = {
        "id": "remove-everything",
        "description": "Removing everything leaves an empty list",
        "check": {
            "steps": [{"action": "click", "target": {"role": "button", "name": "Remove everything"}}],
            # With something that stays: a check that only says what is gone is sent back, and that is another call (#381).
            "expect": [{"kind": "count", "target": {"role": "listitem"}, "max": 0}, {"kind": "visible", "target": {"role": "heading", "name": "Todo"}}],
        },
    }
    invalid = {"id": "teleports", "description": "The app teleports", "check": {"steps": [{"action": "teleport"}], "expect": []}}
    model = ScriptedChatModel(
        submit(behaviours=["A task can be added."], checks=[there, not_there, invalid]),
        submit(checks=[]),  # asked once to fix the invalid one, it leaves it out
    )
    report = await run_agent_bench(suite("intent"), model, only=["todo"], fixtures=FIXTURES)

    [run] = report.runs
    assert run.status == "ok" and run.calls == 2
    # Two of three drafted checks validate; of those two, one begins on an element the page has.
    assert run.score == pytest.approx((2 / 3 + 1 / 2) / 2)
    said = " ".join(run.notes)
    assert "teleports" in said and "remove-everything" in said and "Remove everything" in said and "add-shows-task" not in said


async def test_an_intent_agent_that_drafts_nothing_scores_nothing(tmp_path: Path) -> None:
    report = await run_agent_bench(suite("intent"), ScriptedChatModel(submit(behaviours=["x"], checks=[])), only=["todo"], fixtures=FIXTURES)

    [run] = report.runs
    assert run.score == 0.0 and "no check" in " ".join(run.notes)


# -- the command ------------------------------------------------------------------------------------------


def _crew(monkeypatch: pytest.MonkeyPatch, model: Any) -> None:
    from contexer.cli import run_cli

    monkeypatch.setattr(run_cli, "crew_model", lambda _project, *_args, **_kwargs: model)


def test_the_command_runs_one_agent_on_its_cases_and_writes_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _crew(monkeypatch, AgentScript())
    (tmp_path / "fixtures").mkdir()
    out = tmp_path / "triage.json"

    result = CliRunner().invoke(
        cli, ["bench", "--suite", "agent", "--agent", "triage", "--repeats", "2", "--fixtures", str(tmp_path / "fixtures"), "--out", str(out)]
    )

    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    cases = triage_cases.cases()
    assert (data["suite"], data["agent"], data["repeats"], len(data["runs"])) == ("agent", "triage", 2, 2 * len(cases))
    shown = " ".join(result.output.split())
    assert "first-failure" in shown and "runs with a full score" in shown and "model calls" in shown
    assert out.with_suffix(".md").is_file()
    assert (tmp_path / "triage-transcripts").is_dir()  # why a case scored as it did is in the agent's transcript
    assert not (tmp_path / "agent-results").exists()  # a results page is written only next to the repository's own RESULTS.md

    # The report can be compared with itself, like any suite's.
    again = CliRunner().invoke(cli, ["bench", "--suite", "agent", "--compare", str(out), "--compare", str(out)])
    assert again.exit_code == 0 and "cannot be told apart" in " ".join(again.output.split())


def test_the_command_refuses_an_agent_it_has_no_cases_for_and_a_run_without_a_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "fixtures").mkdir()
    base = ["bench", "--suite", "agent", "--fixtures", str(tmp_path / "fixtures")]

    _crew(monkeypatch, AgentScript())
    unknown = CliRunner().invoke(cli, [*base, "--agent", "nobody"])
    assert unknown.exit_code == 2 and "triage" in unknown.output and "intent" in unknown.output
    unnamed = CliRunner().invoke(cli, base)
    assert unnamed.exit_code == 2 and "--agent" in unnamed.output

    _crew(monkeypatch, None)
    no_model = CliRunner().invoke(cli, [*base, "--agent", "triage"])
    assert no_model.exit_code == 2 and "needs a model" in " ".join(no_model.output.split())
