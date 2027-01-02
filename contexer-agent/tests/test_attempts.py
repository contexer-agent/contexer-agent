"""How many attempts a run may take, said as attempts (issue 235).

The limit was only settable as repair rounds: ``--rounds 2`` means three attempts, and the header said
"up to 2 repair round(s)" for a run the view then counted as "attempt 3 of 3". An attempt is one turn of
the coding agent followed by a replay of the checks: the first builds, each later one repairs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.cli import app
from contexer.cli.run_resources import AttemptsRefused, _limits_line, repair_rounds
from contexer.config.project import AgentSettings, ProjectConfigError, load_project_config
from contexer.controller import RunSettings
from contexer.crew.budget import Budget
from tests.loop_helpers import COUNT_BUG_JS, copy_todo


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr("contexer.cli.run_cli.compiler_llm", lambda *_a, **_k: None)
    return copy_todo(tmp_path)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


# -- the one place that turns either form into the run's limit -------------------------------------------


def test_three_attempts_is_the_default_and_it_is_the_two_repair_rounds_it_always_was() -> None:
    assert repair_rounds(AgentSettings(), rounds=None, attempts=None) == 2
    assert RunSettings().max_repair_rounds == 2


@pytest.mark.parametrize(("attempts", "rounds"), [(1, 0), (3, 2), (6, 5)])
def test_attempts_count_the_first_build_too(attempts: int, rounds: int) -> None:
    assert repair_rounds(AgentSettings(), rounds=None, attempts=attempts) == rounds


def test_a_flag_wins_over_the_project_file_whichever_form_each_is_in() -> None:
    assert repair_rounds(AgentSettings(max_attempts=5), rounds=None, attempts=None) == 4
    assert repair_rounds(AgentSettings(max_attempts=5), rounds=1, attempts=None) == 1
    assert repair_rounds(AgentSettings(max_repair_rounds=4), rounds=None, attempts=2) == 1


def test_both_flags_at_once_are_refused_with_what_each_means() -> None:
    with pytest.raises(AttemptsRefused) as refused:
        repair_rounds(AgentSettings(), rounds=2, attempts=3)
    assert "--attempts" in refused.value.why and "--rounds" in refused.value.why
    assert "--attempts 3 is --rounds 2" in refused.value.remedy


# -- contexer.toml ---------------------------------------------------------------------------------------


def _toml(project: Path, text: str) -> None:
    (project / "contexer.toml").write_text(text, encoding="utf-8")


def test_the_project_file_takes_max_attempts(project: Path) -> None:
    _toml(project, "[agent]\nmax_attempts = 5\n")
    agent = load_project_config(project).agent
    assert agent.max_attempts == 5 and agent.repair_rounds == 4


def test_the_project_file_with_both_keys_is_refused_and_says_they_are_one_limit(project: Path) -> None:
    _toml(project, "[agent]\nmax_attempts = 5\nmax_repair_rounds = 2\n")
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(project)
    said = str(refused.value)
    assert "max_attempts" in said and "max_repair_rounds" in said and "keep one" in said


def test_a_run_of_no_attempts_is_refused(project: Path) -> None:
    _toml(project, "[agent]\nmax_attempts = 0\n")
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(project)
    assert "max_attempts" in str(refused.value)


# -- what the run says before it starts ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rounds", "said"),
    [
        (2, "up to 3 attempts (1 build, then up to 2 repairs)"),
        (1, "up to 2 attempts (1 build, then up to 1 repair)"),
        (0, "1 attempt (the build, no repair)"),
    ],
)
def test_the_limits_line_counts_attempts_and_says_what_they_are(rounds: int, said: str) -> None:
    agent: Any = ScriptedAgent([])
    assert _limits_line(agent, RunSettings(max_repair_rounds=rounds), None, False).startswith(said)


NO_COST = "no spending limit: scripted does not report what it costs (attempts and time still limit the run)"
OPEN = "no spending limit (set one with --max-usd)"


@pytest.mark.parametrize(
    ("reports_cost", "budget", "limits", "has_model", "said"),
    [
        (True, None, {}, True, OPEN),
        (True, None, {}, False, OPEN),
        (True, None, {"max_cost_usd": 2.5}, True, "no spending limit for the coding agent (set one with --max-usd); Contexer's own agents stop at $2.50"),
        (True, None, {"max_cost_usd": 2.5}, False, OPEN),  # no model: the limit bounds nobody
        (True, 3.0, {}, True, "the coding agent stops at $3.00; Contexer's own agents have no dollar limit"),
        (True, 3.0, {}, False, "the coding agent stops at $3.00"),
        (True, 3.0, {"max_cost_usd": 2.5}, True, "the coding agent stops at $3.00; Contexer's own agents stop at $2.50"),
        (True, None, {"max_total_usd": 5.0}, True, "one budget of $5.00 for the coding agent and Contexer's agents"),
        (True, 3.0, {"max_total_usd": 5.0}, True, "one budget of $5.00 for the coding agent and Contexer's agents, of which the coding agent stops at $3.00"),
        (False, None, {}, True, NO_COST),
        (False, 3.0, {}, True, NO_COST),
        (False, None, {"max_cost_usd": 2.5}, True, f"{NO_COST}; Contexer's own agents stop at $2.50"),
    ],
)
def test_the_header_says_when_spending_has_no_limit(
    monkeypatch: pytest.MonkeyPatch, reports_cost: bool, budget: float | None, limits: dict[str, float], has_model: bool, said: str
) -> None:
    """#263: with no budget, which is the default, the header said nothing of money."""
    monkeypatch.setattr(ScriptedAgent, "reports_cost", reports_cost)
    agent: Any = ScriptedAgent([])
    line = _limits_line(agent, RunSettings(max_repair_rounds=0, budget_usd=budget), Budget(**limits), has_model)
    assert line == f"1 attempt (the build, no repair) · {said}"


# -- the commands ----------------------------------------------------------------------------------------


def _run(project: Path, tmp_path: Path, *flags: str) -> Any:
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": COUNT_BUG_JS + f"// {n}\n"} for n in range(4)]), encoding="utf-8")
    return CliRunner().invoke(
        app,
        ["run", "--contract", "todo-basics", "--dir", str(project), "--agent", "scripted", "--model", str(turns), "--yes", "--json", "--no-review", *flags],
    )


def test_a_run_of_one_attempt_builds_once_and_repairs_nothing(project: Path, tmp_path: Path) -> None:
    result = _run(project, tmp_path, "--attempts", "1")
    events = [json.loads(line) for line in result.output.splitlines() if line.strip()]
    assert events[0]["event"] == "run-start" and events[0]["attempts"] == 1 and events[0]["repair_rounds"] == 0
    assert [e["event"] for e in events].count("attempt-start") == 1
    assert events[-1]["terminal"] == "failed_checks" and result.exit_code == 1


def test_a_run_of_two_attempts_repairs_once(project: Path, tmp_path: Path) -> None:
    result = _run(project, tmp_path, "--attempts", "2")
    events = [json.loads(line) for line in result.output.splitlines() if line.strip()]
    assert [e["event"] for e in events].count("attempt-start") == 2, result.output[-2000:]


def test_the_run_command_refuses_both_flags_before_anything_starts(project: Path, tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["run", "--contract", "todo-basics", "--dir", str(project), "--attempts", "3", "--rounds", "2"])
    assert result.exit_code == 2
    said = _plain(result.output)
    assert "--attempts and --rounds" in said and "Not started" in said
    assert not (project / ".contexer" / "runs").exists()


def test_no_attempts_at_all_is_not_a_run(project: Path) -> None:
    result = CliRunner().invoke(app, ["run", "--contract", "todo-basics", "--dir", str(project), "--attempts", "0"])
    assert result.exit_code == 2 and not (project / ".contexer" / "runs").exists()


@pytest.mark.parametrize("command", [["run"], ["issue", "build"]])
def test_both_commands_that_build_take_the_flag(command: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    shown = _plain(CliRunner().invoke(app, [*command, "--help"]).output)
    assert "--attempts" in shown and "first build" in shown
