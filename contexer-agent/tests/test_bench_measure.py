"""Issue 241, step 2: a fixed sample to measure with.

One row per run (model calls, fresh and cached input, output, the largest call, attempts, checks proven),
from the benchmark or from any run folder, and a comparison of two files of rows that never calls a change
a saving when fewer checks were proven.

The run folders are written here as a run writes them; the benchmark's own runs use the scripted coding
agent and the scripted model, with the real loop, the real app and the real browser checks.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import contexer
from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn, TokenCounts
from contexer.agents.lean import Lean
from contexer.bench.measure import Counts, Row, append_row, compare, read_rows, row_of
from contexer.bench.repair import RepairReport, results_markdown, run_repair_bench
from contexer.cli import app as cli
from tests.fakes import AgentScript
from tests.loop_helpers import FIXTURE, GOOD_JS, fast_runner

REPO = Path(__file__).resolve().parents[1]
BUG = "todo/count-ignores-done"


def test_the_tests_import_this_checkout() -> None:
    assert Path(contexer.__file__).resolve().is_relative_to(REPO / "src")


# --- a row from a run folder ------------------------------------------------------------------------------------


def _turn(usage: dict[str, Any] | None, largest: int | None = None) -> dict[str, Any]:
    turn: dict[str, Any] = {"status": "completed", "tokens": None}
    if usage is not None:
        turn["usage"] = usage
        turn["tokens"] = sum(usage[key] for key in ("input", "cache_read", "cache_write", "output"))
        turn["largest_call"] = largest
    return turn


def _model_call(agent: str, tokens_in: int, out: int, read: int | None) -> dict[str, Any]:
    return {
        "event": "model",
        "gen_ai.agent.name": agent,
        "gen_ai.usage.input_tokens": tokens_in,
        "gen_ai.usage.output_tokens": out,
        "gen_ai.usage.cache_read.input_tokens": read,
    }


def _folder(
    project: Path,
    run_id: str,
    turns: list[dict[str, Any]],
    *,
    decision: dict[str, Any] | None = None,
    trace: list[dict[str, Any]] | None = None,
    agents: list[dict[str, Any]] | None = None,
    **run: Any,
) -> Path:
    """A run folder as `contexer run` leaves it: run.json, result.json and, when given, trace.jsonl."""
    path = project / ".contexer" / "runs" / run_id
    path.mkdir(parents=True)
    data = {
        "run_id": run_id,
        "contract_id": "todo-basics",
        "agent": "opencode (azure/small)",
        "agent_model": "azure/small",
        "terminal": "succeeded",
        "attempts": [{"n": n, "kind": "implement" if n == 1 else "repair", "agent": turn} for n, turn in enumerate(turns, 1)],
        "agents": agents or [],
        **run,
    }
    (path / "run.json").write_text(json.dumps(data), encoding="utf-8")
    if decision is not None:
        (path / "result.json").write_text(json.dumps({"decision": decision}), encoding="utf-8")
    if trace is not None:
        (path / "trace.jsonl").write_text("".join(json.dumps(line) + "\n" for line in trace), encoding="utf-8")
    return path


ALL_SEVEN = {"outcome": "pass", "verified": 7, "refuted": 0, "unverified": 0, "advisory": 0}
FIRST = {"input": 9_000, "cache_read": 40_000, "cache_write": 0, "output": 600, "calls": 4}
SECOND = {"input": 1_400, "cache_read": 12_200, "cache_write": 500, "output": 400, "calls": 2}


def test_a_run_folder_gives_the_row_of_the_run(tmp_path: Path) -> None:
    trace = [
        {"event": "attempt", "n": 1},
        _model_call("planner", 3_000, 100, None),
        _model_call("planner", 8_000, 300, 2_500),
        _model_call("reviewer", 5_000, 200, 0),
        {"event": "tool", "gen_ai.agent.name": "planner", "gen_ai.tool.name": "read_file"},
    ]
    folder = _folder(tmp_path / "shop", "20261209-100000-ab12", [_turn(FIRST, 14_000), _turn(SECOND, 13_100)], decision=ALL_SEVEN, trace=trace)

    row = row_of(folder)

    assert (row.app, row.bug, row.run_id) == ("shop", "todo-basics", "20261209-100000-ab12")  # the project, and what was built
    assert (row.agent, row.model, row.terminal) == ("opencode (azure/small)", "azure/small", "succeeded")
    assert (row.attempts, row.proven, row.checks) == (2, 7, 7)
    # The coding agent, over both turns. Fresh input is everything sent that was not read from a cache:
    # a cache write is paid as input or more. The largest call is the largest of any turn, never a sum.
    assert row.coder == Counts(calls=6, input=10_900, cached=52_200, output=1_000, largest_call=14_000)
    # Contexer's own agents, from the model calls of the trace. A provider that did not say what it read
    # from its cache has an empty cell; one that said 0 has 0.
    assert row.crew == {
        "planner": Counts(calls=2, input=11_000, cached=2_500, output=400, largest_call=8_000),
        "reviewer": Counts(calls=1, input=5_000, cached=0, output=200, largest_call=5_000),
    }


def test_a_run_from_before_the_counts_were_kept_has_empty_cells_and_never_zeros(tmp_path: Path) -> None:
    old = {"status": "completed", "tokens": 165_551}  # one figure, as every run.json before issue 241 has it
    agents = [{"agent": "planner", "steps": 12, "tokens_in": 140_000, "tokens_out": 2_000}]
    # An earlier check that was failing before the run is replayed and not proven: it is in the total.
    decision = {**ALL_SEVEN, "verified": 6, "refuted": 1, "stale": ["signup/email-is-kept"]}
    folder = _folder(tmp_path / "shop", "20261202-090000-cd34", [old], decision=decision, agents=agents)

    row = row_of(folder)

    assert (row.attempts, row.proven, row.checks) == (1, 6, 8)
    assert row.coder == Counts() and row.coder.input is None and row.coder.calls is None
    # No trace: what run.json kept of the agent, and nothing made up for the rest.
    assert row.crew == {"planner": Counts(calls=None, input=140_000, cached=None, output=2_000, largest_call=None)}
    assert '"input":null' in row.model_dump_json().replace(" ", "")


def test_a_turn_that_did_not_say_its_counts_empties_the_sum_it_would_be_missing_from(tmp_path: Path) -> None:
    """Two turns of which one reported nothing are not the cost of one turn."""
    folder = _folder(tmp_path / "shop", "20261209-100500-ef56", [_turn(FIRST, 14_000), _turn(None)], decision=ALL_SEVEN)
    assert row_of(folder).coder == Counts()
    # An agent that counts tokens and not model calls (Codex) keeps its tokens.
    codex = {**FIRST, "calls": None}
    folder = _folder(tmp_path / "shop", "20261209-100600-ef57", [_turn(codex)], decision=ALL_SEVEN)
    assert row_of(folder).coder == Counts(calls=None, input=9_000, cached=40_000, output=600, largest_call=None)


def test_a_run_that_proved_nothing_has_no_checks_to_count_and_a_folder_with_no_run_is_refused(tmp_path: Path) -> None:
    errored = {"outcome": "error", "verified": 0, "refuted": 0, "unverified": 0, "advisory": 0}
    folder = _folder(tmp_path / "shop", "20261209-101000-aa11", [], decision=errored, terminal="agent_error")
    row = row_of(folder)
    assert (row.terminal, row.attempts, row.proven, row.checks) == ("agent_error", 0, None, None)

    verify = tmp_path / "shop" / ".contexer" / "runs" / "20261209-101500-bb22"
    verify.mkdir(parents=True)
    (verify / "result.json").write_text(json.dumps({"decision": ALL_SEVEN}), encoding="utf-8")
    with pytest.raises(ValueError, match="no agent run"):
        row_of(verify)


def test_rows_are_kept_one_to_a_line_and_a_line_that_is_not_a_row_is_named(tmp_path: Path) -> None:
    rows = tmp_path / "deep" / "before.jsonl"
    first = Row(configuration="before", app="todo", bug="count-ignores-done", proven=7, checks=7, coder=Counts(calls=6, input=56_531))
    append_row(rows, first)
    append_row(rows, first.model_copy(update={"bug": "complete-throws"}))
    assert len(rows.read_text(encoding="utf-8").splitlines()) == 2
    assert [row.bug for row in read_rows(rows)] == ["count-ignores-done", "complete-throws"] and read_rows(rows)[0] == first

    with rows.open("a", encoding="utf-8") as handle:
        handle.write("{not json\n")
    with pytest.raises(ValueError, match=r"before\.jsonl.*line 3"):
        read_rows(rows)
    with pytest.raises(ValueError, match="cannot be read"):
        read_rows(tmp_path / "missing.jsonl")


# --- before and after -------------------------------------------------------------------------------------------


def _row(bug: str, proven: int | None, fresh: int | None, *, checks: int | None = 7, crew_in: int = 50_000, **more: Any) -> Row:
    coder = Counts() if fresh is None else Counts(calls=6, input=fresh, cached=100_000, output=1_000, largest_call=26_000)
    crew = {"planner": Counts(calls=12, input=crew_in, cached=0, output=900, largest_call=29_000)}
    return Row(app="todo", bug=bug, attempts=1, proven=proven, checks=checks, coder=coder, crew=crew, **more)


def test_two_files_are_set_side_by_side_with_the_difference(tmp_path: Path) -> None:
    before = [_row("a", 7, 56_000), _row("b", 7, 44_000)]
    after = [_row("a", 7, 10_000, crew_in=30_000), _row("b", 7, 15_000, crew_in=30_000)]

    found = compare(before, after)

    assert found.cases == ["todo/a", "todo/b"] and found.saving
    lines = {(line.who, line.name): line for line in found.lines}
    fresh = lines["coding agent", "fresh input"]
    assert (fresh.before, fresh.after, fresh.difference) == (100_000, 25_000, -75_000)
    assert fresh.words() == "-75,000 (-75%)"
    assert (lines["all", "checks proven"].before, lines["all", "checks proven"].after) == (14, 14)
    # The largest call of a file is its largest call, not the sum of each run's.
    assert lines["coding agent", "largest call"].before == 26_000
    assert (lines["planner", "input"].before, lines["planner", "input"].after) == (100_000, 60_000)
    assert "same checks were proven" in found.verdict() and "2 cases" in found.verdict()
    page = found.markdown()
    assert "| coding agent | fresh input | 100,000 | 25,000 | -75,000 (-75%) |" in page
    assert "| todo/a | 7 of 7 | 7 of 7 |" in page


def test_fewer_checks_proven_is_never_a_saving_whatever_the_tokens_say() -> None:
    before = [_row("a", 7, 56_000), _row("b", 7, 44_000)]
    after = [_row("a", 7, 10_000), _row("b", 6, 5_000)]

    found = compare(before, after)

    assert not found.saving
    assert found.lines  # the numbers are still shown: what is refused is the word
    said = found.verdict()
    assert said.startswith("Not a saving") and "todo/b" in said and "7 of 7" in said and "6 of 7" in said
    assert "todo/a" not in said
    assert "Not a saving" in found.markdown()


def test_checks_that_were_not_recorded_or_not_the_same_checks_are_not_a_saving_either() -> None:
    unknown = compare([_row("a", 7, 56_000)], [_row("a", None, 10_000, checks=None)])
    assert not unknown.saving and "not recorded" in unknown.verdict() and "todo/a" in unknown.verdict()

    other_checks = compare([_row("a", 7, 56_000)], [_row("a", 8, 10_000, checks=8)])
    assert not other_checks.saving and "not the same checks" in other_checks.verdict()


def test_an_empty_cell_stays_empty_in_the_table_and_gives_no_difference() -> None:
    found = compare([_row("a", 7, None)], [_row("a", 7, 10_000)])
    fresh = next(line for line in found.lines if (line.who, line.name) == ("coding agent", "fresh input"))
    assert (fresh.before, fresh.after, fresh.difference, fresh.words()) == (None, 10_000, None, "")
    assert "| coding agent | fresh input |  | 10,000 |  |" in found.markdown()


def test_only_the_cases_in_both_files_are_compared_and_the_others_are_named() -> None:
    found = compare([_row("a", 7, 56_000), _row("b", 7, 44_000)], [_row("a", 7, 10_000), _row("c", 7, 1)])
    assert found.cases == ["todo/a"] and (found.only_before, found.only_after) == (["todo/b"], ["todo/c"])
    fresh = next(line for line in found.lines if (line.who, line.name) == ("coding agent", "fresh input"))
    assert (fresh.before, fresh.after) == (56_000, 10_000)
    assert "todo/b" in found.markdown() and "todo/c" in found.markdown()

    nothing = compare([_row("a", 7, 56_000)], [_row("z", 7, 10_000)])
    assert not nothing.saving and "no case" in nothing.verdict()
    with pytest.raises(ValueError, match="two rows for todo/a"):
        compare([_row("a", 7, 1), _row("a", 7, 2)], [_row("a", 7, 1)])


def test_a_repeat_is_its_own_case() -> None:
    found = compare([_row("a", 7, 50_000), _row("a", 7, 60_000, repeat=1)], [_row("a", 7, 10_000), _row("a", 7, 20_000, repeat=1)])
    assert found.cases == ["todo/a", "todo/a #2"]


# --- the benchmark writes the rows ------------------------------------------------------------------------------


@pytest.fixture
def fixtures(tmp_path: Path) -> Path:
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURE / "app", root / "todo" / "app", ignore=shutil.ignore_patterns("runs"))
    for bug in ("count-ignores-done", "complete-throws"):
        shutil.copytree(FIXTURE / "bugs" / bug, root / "todo" / "bugs" / bug)
    return root


class Counted(ScriptedAgent):
    """A scripted coding agent that says what its turn used, as OpenCode and Claude Code do."""

    model = "small-model"

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
        turn = await super().run_turn(workdir, prompt, **kwargs)
        used = TokenCounts(input=9_000, cache_read=40_000, output=600, calls=4)
        return turn.model_copy(update={"usage": used, "tokens": used.total, "largest_call": 14_000})


def _counted() -> Counted:
    return Counted([{}, {"app.js": GOOD_JS}])  # nothing on the first turn: the fix is a repair


@pytest.mark.anyio
async def test_the_benchmark_gives_a_row_for_each_run_read_from_the_run_it_made(fixtures: Path) -> None:
    rows: list[Row] = []
    crew = AgentScript()
    report = await run_repair_bench(fixtures, _counted, runner=fast_runner(), bugs=[BUG], arm="agents", model=crew, on_row=rows.append)

    assert [(r.fixed, r.attempts) for r in report.runs] == [(True, 2)]
    (row,) = rows
    assert (row.app, row.bug, row.repeat, row.terminal, row.attempts) == ("todo", "count-ignores-done", 0, "succeeded", 2)
    assert row.model == "small-model" and row.lean is False
    assert row.proven == row.checks and row.proven is not None and row.proven > 0
    assert row.coder == Counts(calls=8, input=18_000, cached=80_000, output=1_200, largest_call=14_000)
    # Contexer's own agents: a row for each one the scripted model was asked as, with the calls it answered.
    assert {"planner", "triage", "diagnoser", "reviewer"} <= set(row.crew)
    assert {name: counts.calls for name, counts in row.crew.items()} == {name: len(asked) for name, asked in crew.seen.items()}
    assert all(counts.input and counts.largest_call for counts in row.crew.values())


@pytest.mark.anyio
async def test_a_run_that_could_not_be_made_still_has_a_row_with_nothing_in_it(fixtures: Path) -> None:
    def broken() -> ScriptedAgent:
        raise RuntimeError("no such agent")

    rows: list[Row] = []
    await run_repair_bench(fixtures, broken, runner=fast_runner(), bugs=[BUG], on_row=rows.append)
    (row,) = rows
    assert (row.app, row.bug, row.terminal, row.proven, row.coder) == ("todo", "count-ignores-done", "error", None, Counts())


class _GoesLean(ScriptedAgent):
    def go_lean(self, workdir: Path, keep_mcp: Any = (), *, same_as: Lean | None = None) -> Lean:
        self.lean = Lean(tools=("skill", "task"), mcp_servers=("playwright",))
        return self.lean


@pytest.mark.anyio
async def test_the_agent_is_made_ready_once_before_its_first_turn_and_the_row_says_the_run_was_lean(fixtures: Path) -> None:
    readied: list[tuple[int, bool]] = []
    agents: list[_GoesLean] = []

    def make() -> _GoesLean:
        agents.append(_GoesLean([{"app.js": GOOD_JS}]))
        return agents[-1]

    projects: list[Path] = []

    def prepare(agent: Any, second: Any, project: Path) -> None:
        readied.append((len(agent.prompts), (project / "app.js").is_file()))  # before any turn, in the project it will work in
        projects.append(project)
        agent.go_lean(project)

    rows: list[Row] = []
    from_folder: list[Row] = []

    def on_row(row: Row) -> None:
        rows.append(row)
        # The same from the folder alone, with no agent to ask: a run on a real repository is read like this.
        from_folder.append(row_of(projects[0] / ".contexer" / "runs" / row.run_id))

    report = await run_repair_bench(fixtures, make, runner=fast_runner(), bugs=[BUG], prepare=prepare, on_row=on_row)

    assert readied == [(0, True)] and report.runs[0].fixed
    assert rows[0].lean is True and rows[0].off == "MCP server playwright · tools skill, task"
    assert (from_folder[0].lean, from_folder[0].off, from_folder[0].proven) == (True, rows[0].off, rows[0].proven)


def test_a_lean_report_says_so_and_a_report_that_is_not_lean_is_written_as_it_always_was() -> None:
    plain, lean = RepairReport(), RepairReport(lean=True)
    assert "lean" not in json.loads(plain.to_json()) and json.loads(lean.to_json())["lean"] is True
    assert "lean" in lean.label() and "lean" not in plain.label()
    assert "lean coding turn" in results_markdown(lean) and "lean" not in results_markdown(plain)


# --- the commands -----------------------------------------------------------------------------------------------


def _turns(tmp_path: Path) -> Path:
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
    return turns


def _repair(fixtures: Path, tmp_path: Path, *more: str) -> Any:
    args = ["bench", "--suite", "repair", "--fixtures", str(fixtures), "--agent", "scripted", "--model", str(_turns(tmp_path))]
    return CliRunner().invoke(cli, [*args, *more])


def _words(text: str) -> str:
    """The output on one line, without colours and without the box an error is drawn in."""
    return " ".join(re.sub(r"\x1b\[[0-9;]*m|[─-╿]", "", text).split())


def test_the_command_writes_a_row_for_each_run_of_the_sample(fixtures: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    rows = tmp_path / "before.jsonl"
    rows.write_text("left over from an earlier run\n", encoding="utf-8")

    result = _repair(fixtures, tmp_path, "--sample", "2", "--rows", str(rows), "--label", "before")

    assert result.exit_code == 0, result.output
    found = read_rows(rows)  # the file is this run's: what was there is gone
    assert [(row.configuration, row.app, row.bug, row.lean) for row in found] == [
        ("before", "todo", "complete-throws", False),
        ("before", "todo", "count-ignores-done", False),
    ]
    assert all(row.proven == row.checks and row.attempts == 1 and row.coder == Counts() for row in found)
    assert "before.jsonl" in "".join(result.output.split())  # a narrow terminal wraps the path inside a name


def test_lean_is_turned_on_the_way_a_run_turns_it_on(fixtures: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.cli import run_resources

    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    asked: list[tuple[Any, bool]] = []
    real = run_resources.lean_turn

    def lean_turn(agent: Any, escalation: Any, project_dir: Path, project: Any, flag: bool | None, **kwargs: Any) -> Any:
        asked.append((flag, (Path(project_dir) / "app.js").is_file()))
        return real(agent, escalation, project_dir, project, flag, **kwargs)

    monkeypatch.setattr(run_resources, "lean_turn", lean_turn)
    rows, out = tmp_path / "lean.jsonl", tmp_path / "lean.json"

    result = _repair(fixtures, tmp_path, "--sample", "1", "--lean", "--rows", str(rows), "--out", str(out))

    assert result.exit_code == 0, result.output
    assert asked == [(True, True)]  # once for the run, before it began, in the project of that run
    (row,) = read_rows(rows)
    # The scripted agent has nothing to turn off, and the row says that rather than nothing.
    assert row.lean is True and "no checked way" in row.off and row.configuration == "lean"
    assert json.loads(out.read_text(encoding="utf-8"))["lean"] is True
    assert "lean" in _words(result.output)

    plain = _repair(fixtures, tmp_path, "--sample", "1", "--rows", str(rows))
    assert plain.exit_code == 0 and len(asked) == 1
    assert [(row.lean, row.configuration) for row in read_rows(rows)] == [(False, "not lean")]


def test_rows_and_lean_belong_to_the_repair_suite(fixtures: Path, tmp_path: Path) -> None:
    for flag in (["--rows", str(tmp_path / "rows.jsonl")], ["--lean"], ["--label", "before"]):
        result = CliRunner().invoke(cli, ["bench", "--fixtures", str(fixtures), *flag])
        assert result.exit_code == 2 and "repair suite" in _words(result.output), result.output
    result = _repair(fixtures, tmp_path, "--label", "before")
    assert result.exit_code == 2 and "--rows" in _words(result.output)


def test_a_run_on_any_project_is_put_in_the_same_file(tmp_path: Path) -> None:
    project = tmp_path / "HealthCare.Ai"
    run = "20261209-100000-ab12"
    _folder(project, run, [_turn(FIRST, 14_000)], decision=ALL_SEVEN, trace=[_model_call("planner", 3_000, 100, 0)])
    rows = tmp_path / "before.jsonl"
    append_row(rows, _row("a", 7, 56_000))

    shown = CliRunner().invoke(cli, ["runs", "row", run, "--dir", str(project)])
    assert shown.exit_code == 0, shown.output
    printed = Row.model_validate_json(shown.output)
    assert (printed.app, printed.bug, printed.coder.input, printed.lean) == ("HealthCare.Ai", "todo-basics", 9_000, None)
    assert read_rows(rows) == [_row("a", 7, 56_000)]  # nothing is written unless a file is named

    added = CliRunner().invoke(
        cli, ["runs", "row", run, "--dir", str(project), "--rows", str(rows), "--label", "before", "--as", "healthcare/login", "--no-lean"]
    )
    assert added.exit_code == 0, added.output
    first, second = read_rows(rows)
    assert first == _row("a", 7, 56_000)
    assert (second.configuration, second.app, second.bug, second.lean) == ("before", "healthcare", "login", False)
    assert second.coder == Counts(calls=4, input=9_000, cached=40_000, output=600, largest_call=14_000)

    for bad in ("../../outside", "20261209-999999-zzzz"):
        missing = CliRunner().invoke(cli, ["runs", "row", bad, "--dir", str(project)])
        assert missing.exit_code == 1 and "No agent run" in _words(missing.output)


def test_the_command_prints_before_and_after_and_fails_when_fewer_checks_were_proven(tmp_path: Path) -> None:
    before, after, worse = (tmp_path / name for name in ("before.jsonl", "after.jsonl", "worse.jsonl"))
    for path, rows in (
        (before, [_row("a", 7, 56_000, configuration="before"), _row("b", 7, 44_000, configuration="before")]),
        (after, [_row("a", 7, 10_000, configuration="lean"), _row("b", 7, 15_000, configuration="lean")]),
        (worse, [_row("a", 7, 10_000, configuration="lean"), _row("b", 5, 15_000, configuration="lean")]),
    ):
        for row in rows:
            append_row(path, row)
    page = tmp_path / "table.md"

    good = CliRunner().invoke(cli, ["runs", "compare", str(before), str(after), "--out", str(page)], env={"COLUMNS": "200"})
    assert good.exit_code == 0, good.output
    said = _words(good.output)
    assert "fresh input" in said and "100,000" in said and "25,000" in said and "-75,000 (-75%)" in said
    assert "same checks were proven" in said and "before" in said and "lean" in said
    assert "| coding agent | fresh input | 100,000 | 25,000 | -75,000 (-75%) |" in page.read_text(encoding="utf-8")

    bad = CliRunner().invoke(cli, ["runs", "compare", str(before), str(worse)], env={"COLUMNS": "200"})
    assert bad.exit_code == 1, bad.output
    assert "Not a saving" in _words(bad.output) and "todo/b" in _words(bad.output)

    unreadable = CliRunner().invoke(cli, ["runs", "compare", str(before), str(tmp_path / "nothing.jsonl")])
    assert unreadable.exit_code == 2 and "cannot be read" in _words(unreadable.output)
