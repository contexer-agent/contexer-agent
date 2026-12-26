"""The Diagnoser's cases and their scorer (issue 250): a lead is scored by code against where the bug was seeded.

Nothing scored a lead: the repair suite counts fixes, and `rules` and `agents` both fixed 16 of 16. A case is a
seeded bug (the seeded lines are the difference between an app's `app/` and `bugs/<bug>/`) or a correct app
whose server was stopped. The Diagnoser is scripted here; the app, the browser and the checks are real.

The module is a suite for the agent runner: `cases(fixtures)`, `run(case, model, *, run_dir)` and
`score(case, answer)`, plain functions with no runner of their own.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from contexer.bench import diagnoser_cases
from contexer.bench.diagnoser_cases import (
    NEAR_LINES,
    CaseScore,
    Seeded,
    Tally,
    case_input,
    cases,
    lead_score,
    run,
    score,
    tally,
)
from contexer.bench.runner import Workspace
from contexer.crew.diagnoser import DiagnosisResult, Evidence, RepairBrief
from tests.fakes import ScriptedChatModel, calls, submit
from tests.loop_helpers import fast_runner

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).resolve().parents[1] / "bench" / "fixtures"
SEEDED_LINE = "const left = tasks.length;"  # line 33 of todo/bugs/count-ignores-done/app.js
FAR_LINE = "const index = tasks.findIndex((t) => t.id === id);"  # line 49 of the same file


def _case(name: str, only: str = "todo"):  # type: ignore[no-untyped-def]
    return next(case for case in cases(FIXTURES, only=[only]) if case.name == name)


def _answer(brief: RepairBrief | None) -> DiagnosisResult:
    return DiagnosisResult(brief=brief, status="ok" if brief is not None else "model_error", steps=1)


# -- the suite's shape, as the agent runner calls it ------------------------------------------------------------


def test_the_module_is_a_suite_of_three_plain_functions_the_runner_calls() -> None:
    # The runner hands the fixture apps to a `cases` whose parameter is named `fixtures`, awaits
    # `run(case, model, run_dir=...)`, and reads a number, or a number and reasons, from `score`.
    assert "fixtures" in inspect.signature(cases).parameters
    assert inspect.iscoroutinefunction(run)
    assert inspect.signature(run).parameters["run_dir"].kind is inspect.Parameter.KEYWORD_ONLY
    assert all(callable(getattr(diagnoser_cases, name)) for name in ("cases", "run", "score"))
    assert all(isinstance(case.name, str) and case.name for case in cases(FIXTURES, only=["todo"]))


# -- the cases --------------------------------------------------------------------------------------------


def test_the_cases_are_every_seeded_bug_with_its_changed_lines_and_a_stopped_server_for_each_app() -> None:
    every = cases(FIXTURES)
    bugs = [case for case in every if case.kind == "bug"]
    stopped = [case for case in every if case.kind == "server_stopped"]

    assert len(bugs) == 46 and len(stopped) == 8 and len({case.name for case in every}) == len(every)
    assert all(case.expected == "code" and case.seeded and case.overlay is not None for case in bugs)
    assert all(case.expected == "not_in_code" and not case.seeded and case.overlay is None for case in stopped)
    assert all(first >= 1 and last >= first for case in bugs for seeded in case.seeded for first, last in seeded.lines)
    assert _case("todo/count-ignores-done").seeded == (Seeded(file="app.js", lines=((33, 33),)),)
    assert _case("todo/server-stopped").app == "todo"
    # A bug laid over a folder is found in the file it changed, by its path from the app's root.
    nested = next(case for case in bugs if case.name == "guestbook-next/not-persisted")
    assert {seeded.file for seeded in nested.seeded} <= {"app/page.jsx", "app/api/entries/route.js"} and nested.seeded
    assert [case.name for case in cases(FIXTURES, only=["todo"])][-1] == "todo/server-stopped"  # after the app's bugs


# -- the scorer --------------------------------------------------------------------------------------------


def test_a_lead_is_scored_on_the_seeded_file_and_on_a_quote_near_the_seeded_line() -> None:
    case = _case("todo/count-ignores-done")

    def scored(files: list[str], *evidence: tuple[str, int, str]) -> CaseScore:
        quoted = [Evidence(file=file, line=line, quote=quote) for file, line, quote in evidence]
        return lead_score(case, RepairBrief(evidence=quoted, found="code", cause="The count.", files=files))

    right = scored(["./app.js"], ("app.js", 33, SEEDED_LINE))
    assert right.answered and right.file_named and right.quote_near and right.found == "code"
    # The line the model names is not what is measured: code looks the quote up in the seeded file.
    assert scored(["app.js"], ("app.js", 2, SEEDED_LINE)).quote_near
    assert not scored(["app.js"], ("app.js", 33, "const left = tasks.filter(done).length;")).quote_near  # not in the file
    assert NEAR_LINES == 10 and not scored(["app.js"], ("app.js", 33, FAR_LINE)).quote_near  # 16 lines from the seeded one
    assert scored(["app.js"], ("app.js", 0, "function toggle(id) {")).quote_near  # line 42: nine lines away
    assert not scored(["app.js"], ("index.html", 33, SEEDED_LINE)).quote_near  # the right words, named in another file
    wrong_file = scored(["index.html", "style.css"])
    assert not wrong_file.file_named and not wrong_file.quote_near
    nothing = lead_score(case, None)  # the Diagnoser did not finish
    assert not nothing.answered and not nothing.file_named and not nothing.quote_near and nothing.found == ""


def test_on_a_stopped_server_a_cause_in_the_code_is_the_miss() -> None:
    case = _case("todo/server-stopped")

    blamed = lead_score(case, RepairBrief(found="code", cause="render() is never called.", files=["app.js"]))
    assert blamed.code_cause and blamed.file_named is None and blamed.quote_near is None
    assert not lead_score(case, RepairBrief(found="not_in_code", files=["app.js"])).code_cause
    assert not lead_score(case, RepairBrief(found="unknown")).code_cause


def test_the_score_the_runner_reads_is_a_number_from_0_to_1_with_what_code_found_wrong() -> None:
    bug, stopped = _case("todo/count-ignores-done"), _case("todo/server-stopped")
    hit = RepairBrief(evidence=[Evidence(file="app.js", line=33, quote=SEEDED_LINE)], cause="x", files=["app.js"])

    assert score(bug, _answer(hit)) == (1.0, ())
    half, notes = score(bug, _answer(RepairBrief(cause="x", files=["app.js"])))
    assert half == 0.5 and len(notes) == 1 and str(NEAR_LINES) in notes[0]
    none, notes = score(bug, _answer(RepairBrief(found="not_in_code", files=["index.html"])))
    assert none == 0.0 and len(notes) == 2 and "not_in_code" in " ".join(notes)
    assert score(bug, _answer(None))[0] == 0.0 and "no brief" in score(bug, _answer(None))[1][0]
    # A stopped server: right unless the code is blamed, and an answer is needed to be right.
    assert score(stopped, _answer(RepairBrief(found="not_in_code"))) == (1.0, ())
    assert score(stopped, _answer(RepairBrief(found="unknown"))) == (1.0, ())
    blamed, notes = score(stopped, _answer(RepairBrief(found="code", cause="render() is never called.")))
    assert blamed == 0.0 and "cause in the code" in notes[0]
    assert score(stopped, _answer(None))[0] == 0.0


def test_the_tally_gives_each_rate_with_its_counts_and_says_whether_the_issues_bar_is_met() -> None:
    bug, stopped = _case("todo/count-ignores-done"), _case("todo/server-stopped")
    hit = lead_score(bug, RepairBrief(evidence=[Evidence(file="app.js", line=33, quote=SEEDED_LINE)], cause="x", files=["app.js"]))
    file_only = lead_score(bug, RepairBrief(cause="x", files=["app.js"]))
    miss = lead_score(bug, RepairBrief(found="not_in_code", files=["index.html"]))
    calm = lead_score(stopped, RepairBrief(found="not_in_code"))

    good = tally([*[hit] * 7, *[file_only] * 2, miss, calm])
    assert isinstance(good, Tally) and (good.bugs, good.file_named, good.quote_near, good.stopped, good.code_cause) == (10, 9, 7, 1, 0)
    assert good.said_not_in_code == 1 and good.unanswered == 0
    assert good.accepted()  # 9 in 10 files, 7 in 10 quotes, no cause in the code on a stopped server
    assert "9/10" in good.lines()[0] and "7/10" in good.lines()[1] and "0/1" in good.lines()[2]
    assert not tally([*[hit] * 6, *[file_only] * 3, miss, calm]).accepted()  # 6 in 10 quotes
    assert not tally([*[hit] * 10, lead_score(stopped, RepairBrief(found="code", cause="x"))]).accepted()  # the code was blamed
    assert not tally([*[hit] * 10]).accepted() and not tally([]).accepted()  # nothing measured is not a pass
    unanswered = tally([lead_score(bug, None), calm])
    assert unanswered.unanswered == 1 and unanswered.bugs == 1 and unanswered.file_named == 0


# -- a case, as the Diagnoser is given it ----------------------------------------------------------------------


async def test_a_seeded_bug_reaches_the_diagnoser_as_a_run_would_give_it_and_its_lead_is_scored(tmp_path: Path) -> None:
    case = _case("todo/count-ignores-done")
    model = ScriptedChatModel(
        calls(("grep", {"pattern": "remaining"}), ("read_file", {"path": "app.js"})),
        submit(
            evidence=[{"file": "app.js", "line": 30, "quote": SEEDED_LINE}],
            found="code",
            cause="The count is the length of the whole list.",
            files=["app.js"],
            instruction="Count the tasks that are not done.",
        ),
    )
    answer = await run(case, model, run_dir=tmp_path / "run", runner=fast_runner())

    # What the runner reads of the agent's own result.
    assert answer.status == "ok" and answer.steps == 2 and answer.error == ""
    assert score(case, answer) == (1.0, ())
    task = model.seen[0][1]
    assert isinstance(task, HumanMessage) and isinstance(task.content, str)
    assert "Completing a task lowers the remaining count" in task.content and '"2 left"' in task.content  # the failure, as replayed
    assert "todo-basics/loads-clean" in task.content[task.content.index("## Checks that pass now") :]
    assert "## The latest diff" not in task.content  # the diff of a seeded bug is its answer
    assert (tmp_path / "run" / "agents" / "diagnoser.jsonl").is_file()


async def test_with_the_server_stopped_the_checks_fail_on_a_correct_app_and_blaming_the_code_is_the_miss() -> None:
    case = _case("todo/server-stopped")
    with Workspace(case.fixture) as workspace:
        given = await case_input(case, workspace, runner=fast_runner())
        assert len(given.failures) == 7 and given.passing == []  # every check of the contract, on an app that is right
        assert (given.project / "app.js").read_text(encoding="utf-8") == (FIXTURES / "todo" / "app" / "app.js").read_text(encoding="utf-8")
    calm = ScriptedChatModel(calls(("read_file", {"path": "app.js"})), submit(found="not_in_code", files=["app.js"]))
    right = await run(case, calm, run_dir=None, runner=fast_runner())
    blaming = ScriptedChatModel(submit(found="code", cause="render() is never called.", files=["app.js"], instruction="Call render()."))
    wrong = await run(case, blaming, run_dir=None, runner=fast_runner())

    assert score(case, right) == (1.0, ()) and right.brief is not None and right.brief.found == "not_in_code"
    assert score(case, wrong)[0] == 0.0
    task = str(calm.seen[0][1].content)
    assert "ERR_CONNECTION_REFUSED" in task or "could not" in task.lower()  # what a browser sees of a server that is gone
