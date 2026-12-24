"""The reviewer benchmark: diffs with one planted issue each, and clean diffs that must not raise an alarm."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from typer.testing import CliRunner

from contexer.bench.reviewer import ReviewerBenchReport, case_diff, discover_cases, results_markdown, run_reviewer_bench
from contexer.bench.stats import Rate
from contexer.cli import app as cli
from contexer.crew.reviewer import changed_files
from tests.fakes import ScriptedChatModel, submit

pytestmark = pytest.mark.anyio

CASES = Path(__file__).resolve().parents[1] / "bench" / "reviewer"
# Where a scripted model's notes point: the line each case's file has there, quoted as a note has to (#248).
OFF_BY_ONE = {
    "file": "src/list.js", "line": 4, "quote": "const start = number * PAGE_SIZE;", "goal_says": "Pages of ten items, page 1 first",
}  # fmt: skip
STYLE = {"file": "src/cart.css", "line": 1, "quote": ".cart { display: grid; gap: 12px; }"}


def test_there_are_thirteen_planted_and_thirteen_clean_cases_and_each_is_a_real_diff() -> None:
    cases = discover_cases(CASES)
    planted = [c for c in cases if c.planted is not None]
    assert len(planted) == 13 and len(cases) - len(planted) == 13
    for case in cases:
        diff = case_diff(case)
        assert diff.strip(), case.name
        if case.planted is not None:
            assert case.planted.file in changed_files(diff), case.name  # the issue is in a file the diff touches


async def test_the_scan_alone_flags_what_it_can_see_and_is_quiet_on_clean_diffs() -> None:
    seen: list[str] = []
    report = await run_reviewer_bench(CASES, None, on_case=lambda run: seen.append(run.name))

    cases = {c.name: c for c in discover_cases(CASES)}
    assert len(seen) == 26 and report.agent == "scan"
    for run in report.runs:
        case = cases[run.name]
        if case.planted is not None:
            assert run.flagged == case.planted.scan, run.name  # each case says whether a scan can see it
            assert run.flagged_by == ("scan" if run.flagged else "")
        else:
            assert run.false_high == 0, (run.name, run.notes)
    assert (report.planted, report.clean, report.false_high_notes, report.clean_with_high) == (13, 13, 0, 0)
    assert report.flagged == sum(1 for c in cases.values() if c.planted is not None and c.planted.scan)
    assert report.flagged < 13  # wrong logic is not something a pattern finds; that is the model's part


async def test_a_models_note_counts_only_on_the_planted_file_and_a_high_note_on_clean_code_is_a_false_alarm(tmp_path: Path) -> None:
    def answer(messages: list[Any]) -> Any:
        task = next(m for m in messages if isinstance(m, HumanMessage)).text
        if "src/list.js" in task and "number * PAGE_SIZE" in task:  # the off-by-one case
            return submit(notes=[{**OFF_BY_ONE, "severity": "high", "category": "logic", "explanation": "Page 1 skips the first ten."}])
        if "gap: 12px" in task:  # a clean case
            return submit(notes=[{**STYLE, "severity": "high", "category": "security", "explanation": "Not a real problem."}])
        return submit(notes=[])

    model = ScriptedChatModel(*[answer] * 4)
    report = await run_reviewer_bench(CASES, model, only=["off-by-one-page", "clean-style-only", "user-text-as-html", "clean-rename"])

    runs = {r.name: r for r in report.runs}
    assert runs["off-by-one-page"].flagged and runs["off-by-one-page"].flagged_by == "reviewer"
    assert not runs["user-text-as-html"].flagged  # the model said nothing: a miss, counted as one
    assert runs["clean-style-only"].false_high == 1 and runs["clean-rename"].false_high == 0
    assert (report.planted, report.flagged, report.clean, report.clean_with_high, report.false_high_notes) == (2, 1, 2, 1, 1)
    assert report.agent == "reviewer" and report.tokens_in > 0

    text = results_markdown(report)
    assert "| 2 | 1 |" in text and "off-by-one-page" in text and "user-text-as-html" in text
    assert "clean-style-only" in text  # the false alarm is named


async def test_a_private_goal_is_uncovered_in_the_reviewers_input_and_a_silent_model_is_a_counted_miss() -> None:
    """#327: a live run's Reviewer said nothing of private notes kept under one key for every user."""
    pair = ["private-notes-shared", "clean-private-notes-per-user"]
    note = {
        "file": "src/notes.js", "line": 1, "quote": 'const NOTES_KEY = "opportunity-notes";', "severity": "high", "category": "logic",
        "goal_says": "Let me keep a private note on each opportunity", "explanation": "Every user of the browser reads the same notes.",
    }  # fmt: skip
    silent = ScriptedChatModel(submit(notes=[]), submit(notes=[]))
    missed = await run_reviewer_bench(CASES, silent, only=pair)
    assert (missed.planted, missed.flagged, missed.clean) == (1, 0, 1)
    for seen in silent.seen:
        told = next(m for m in seen if isinstance(m, HumanMessage)).text
        assert "a private note on each opportunity" in told.split("## What the checks do not cover")[1].split("## The diff")[0]
    found = await run_reviewer_bench(CASES, ScriptedChatModel(submit(notes=[note])), only=pair[:1])
    assert (found.flagged, found.flagged_at_line) == (1, 1) and found.runs[0].notes[0].severity == "high"


# -- what a note points at, and what code made of what the model handed in (#248) ----------------------------


def test_each_planted_issue_names_its_line_in_the_file_as_it_is_after_the_change() -> None:
    for case in discover_cases(CASES):
        if case.planted is None:
            continue
        after = case.path / "after" / case.planted.file
        if not after.is_file():
            assert case.planted.line == 0, case.name  # a deleted file has no line to point at
            continue
        assert 1 <= case.planted.line <= len(after.read_text(encoding="utf-8").splitlines()), case.name


async def _one(case: str, *notes: dict[str, Any]) -> ReviewerBenchReport:
    return await run_reviewer_bench(CASES, ScriptedChatModel(submit(notes=list(notes))), only=[case])


async def test_a_note_on_the_planted_file_that_is_not_at_the_planted_line_is_flagged_and_not_at_the_line() -> None:
    claim = {"severity": "medium", "category": "logic", "explanation": "Something about pages."}
    beside = await _one("off-by-one-page", {**claim, "file": "src/list.js", "line": 9, "quote": "return Math.ceil(items.length / PAGE_SIZE);"})
    at = await _one("off-by-one-page", {**claim, **OFF_BY_ONE})
    close = await _one("off-by-one-page", {**claim, "file": "src/list.js", "line": 5, "quote": "return items.slice(start, start + PAGE_SIZE);"})

    assert (beside.flagged, beside.flagged_at_line) == (1, 0)  # the right file and category, five lines from the issue
    assert (at.flagged, at.flagged_at_line) == (1, 1)
    assert (close.flagged, close.flagged_at_line) == (1, 1)  # the line after it is the same place
    assert beside.rates()["planted issues flagged at the line"] == Rate(0, 1)
    assert "Flagged, and not at the line: `off-by-one-page`." in results_markdown(beside)
    assert "Flagged, and not at the line: none." in results_markdown(at)


async def test_a_programs_note_counts_at_the_line_without_naming_one() -> None:
    # The scan counts the confirmations a change removed: a fact about the diff, with no line in the file as it is now.
    report = await run_reviewer_bench(CASES, None, only=["confirmation-removed", "secret-in-source", "deleted-test"])

    assert (report.planted, report.flagged, report.flagged_at_line) == (3, 3, 3)


async def test_every_note_on_a_clean_diff_is_counted_by_severity_and_what_the_model_handed_in_is_counted_too() -> None:
    about = {"category": "security", "explanation": "Not a real problem."}
    report = await _one(
        "clean-style-only",
        {**STYLE, **about, "severity": "high"},
        {**about, "file": "src/cart.css", "line": 2, "quote": ".cart-total { font-weight: 600; }", "severity": "medium"},
        {**about, "file": "src/cart.css", "line": 3, "severity": "low", "category": "other"},
        {**about, "file": "src/cart.css", "line": 3, "quote": "color: #f00 !important;", "severity": "high"},  # no such line: low
    )

    [run] = report.runs
    assert (run.false_high, run.false_medium, run.false_low, run.model_above_low) == (1, 1, 2, 2)
    assert (run.handed_in, run.kept, run.quoted, run.lowered) == (4, 4, 2, 1)
    assert (report.clean, report.clean_with_high, report.clean_with_alarm) == (1, 1, 1)
    assert (report.false_high_notes, report.false_medium_notes, report.false_low_notes, report.model_notes_above_low) == (1, 1, 2, 2)
    assert (report.handed_in, report.kept, report.quoted, report.lowered) == (4, 4, 2, 1)
    assert report.rates()["clean diffs with a note above low"] == Rate(1, 1)
    assert report.rates()["notes handed in with a quote code found"] == Rate(2, 4)

    text = results_markdown(report)
    assert "| 1 / 1 / 2 |" in text  # high / medium / low on clean diffs
    assert "| 4 | 4 | 2 | 1 |" in text  # handed in, kept, with a quote code found, lowered by code
    assert "Clean diffs with a note above low: `clean-style-only`." in text


async def test_a_medium_note_alone_on_a_clean_diff_is_an_alarm_and_not_a_false_high() -> None:
    report = await _one("clean-style-only", {**STYLE, "severity": "medium", "category": "logic", "explanation": "Not a real problem."})

    assert (report.clean_with_high, report.clean_with_alarm, report.model_notes_above_low) == (0, 1, 1)


async def test_with_no_model_nothing_is_said_to_have_been_handed_in() -> None:
    report = await run_reviewer_bench(CASES, None, only=["secret-in-source", "clean-rename"])

    assert report.handed_in is None and all(run.handed_in is None for run in report.runs)
    assert report.rates()["notes handed in with a quote code found"] == Rate(0, 0)  # nothing ran, which is not 0%
    assert "nothing ran" not in results_markdown(report) and "no model ran" in results_markdown(report)


def test_a_report_written_before_these_counts_says_they_were_not_recorded() -> None:
    old = {"suite": "reviewer", "agent": "reviewer", "planted": 10, "flagged": 10, "clean": 10, "clean_with_high": 1, "false_high_notes": 1}
    report = ReviewerBenchReport.model_validate(old)

    rates = report.rates()
    assert rates["planted issues flagged"] == Rate(10, 10) and rates["clean diffs with a false high"] == Rate(1, 10)
    # Not recorded is not zero: a comparison with this report says the two were not compared.
    for name in ("planted issues flagged at the line", "clean diffs with a note above low", "notes handed in with a quote code found"):
        assert rates[name] == Rate(0, 0), name


async def test_repeats_review_every_case_again_and_the_results_give_each_rate_its_interval() -> None:
    report = await run_reviewer_bench(CASES, None, only=["secret-in-source", "off-by-one-page", "clean-rename"], repeats=3)

    assert [(r.name, r.repeat) for r in report.runs][:4] == [
        ("clean-rename", 0), ("off-by-one-page", 0), ("secret-in-source", 0), ("clean-rename", 1),
    ]  # fmt: skip
    assert (report.planted, report.flagged, report.clean, report.clean_with_high) == (6, 3, 3, 0)
    assert (report.repeats, report.suite) == (3, "reviewer")
    assert report.rates() == {
        "planted issues flagged": Rate(3, 6),
        "planted issues flagged at the line": Rate(3, 6),
        "clean diffs with a false high": Rate(0, 3),
        "clean diffs with a note above low": Rate(0, 3),
        "notes handed in with a quote code found": Rate(0, 0),
    }

    text = results_markdown(report)
    assert "Each case ran 3 times" in text
    assert "planted issues flagged 3/6, 50% (95% interval 19% to 81%)" in text
    assert "clean diffs with a false high 0/3, 0% (95% interval 0% to 56%)" in text
    assert "Not flagged: `off-by-one-page`." in text  # named once, not once per repeat
    assert "Flagged: `secret-in-source` (scan)." in text


def test_the_command_repeats_the_reviewer_suite(tmp_path: Path) -> None:
    shutil.copytree(CASES, tmp_path / "reviewer")
    (tmp_path / "fixtures").mkdir()
    out = tmp_path / "reviewer.json"
    result = CliRunner().invoke(
        cli,
        ["bench", "--suite", "reviewer", "--agent", "scan", "--fixtures", str(tmp_path / "fixtures"), "--repeats", "2",
         "--out", str(out), "--compare", str(CASES.parent / "does-not-exist.json")],
    )  # fmt: skip
    assert result.exit_code == 2  # the report to compare with is looked for first

    result = CliRunner().invoke(
        cli,
        ["bench", "--suite", "reviewer", "--agent", "scan", "--fixtures", str(tmp_path / "fixtures"), "--repeats", "2", "--out", str(out)],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert (data["planted"], data["flagged"], data["clean"], data["repeats"]) == (26, 12, 26, 2)
    assert "planted issues flagged 12/26, 46% (95% interval 29% to 65%)" in " ".join(result.output.split())


async def test_an_unknown_case_is_an_error() -> None:
    with pytest.raises(ValueError, match="no case"):
        await run_reviewer_bench(CASES, None, only=["does-not-exist"])


def test_the_command_runs_the_reviewer_suite_with_the_scan_and_writes_the_report(tmp_path: Path) -> None:
    shutil.copytree(CASES, tmp_path / "reviewer")  # a whole run writes its results page next to the cases
    (tmp_path / "fixtures").mkdir()
    out = tmp_path / "reviewer.json"
    result = CliRunner().invoke(
        cli, ["bench", "--suite", "reviewer", "--agent", "scan", "--fixtures", str(tmp_path / "fixtures"), "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["planted"] == 13 and data["clean"] == 13 and data["false_high_notes"] == 0
    assert out.with_suffix(".md").is_file()
    assert "| 13 | 6 |" in (tmp_path / "reviewer-results" / "scan.md").read_text(encoding="utf-8")
