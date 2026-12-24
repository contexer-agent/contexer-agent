"""#339: `verify ID` and `run ID` with the id of a saved contract stop and name the command that was meant.

Seen live with 0.11.0: the id was read as a goal. A model drafted six checks about something else, they were
saved under the id with a 2 after it, and the contract that was to be checked was not run.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import ContractStore

TODO = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo" / "app"
ID = "todo-basics"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    target = tmp_path / "todo"
    shutil.copytree(TODO, target, ignore=shutil.ignore_patterns("runs"))
    return target


@pytest.fixture
def no_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """A model that is asked for, or an app that is started, fails the test."""

    def called(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("work was started for an id")

    for module in (gate_cli, run_cli):
        monkeypatch.setattr(module, "compiler_llm", called)
        monkeypatch.setattr(module, "open_app", called)
    monkeypatch.setattr(run_cli, "crew_model", called)


def _files(project: Path) -> dict[str, bytes]:
    return {str(p.relative_to(project)): p.read_bytes() for p in project.rglob("*") if p.is_file()}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.mark.parametrize("command", ["verify", "run"])
@pytest.mark.parametrize("typed", [ID, f"  {ID} ", "Todo-Basics"], ids=["exact", "spaces around it", "another case"])
def test_an_id_stops_and_names_the_command(project: Path, no_work: None, command: str, typed: str) -> None:
    before = _files(project)
    result = CliRunner().invoke(cli, [command, typed, "--dir", str(project)], env={"COLUMNS": "400"})

    assert result.exit_code == 2, result.output
    # the id as the project has it, and the project where it was given
    assert f'`contexer {command} --contract {ID} --dir {project}`' in _plain(result.output)
    assert _files(project) == before


@pytest.mark.parametrize("args", [["verify", ID, "--json"], ["run", ID, "--json", "--yes"]], ids=["verify", "run"])
def test_with_json_stdout_stays_empty_and_stderr_says_it(project: Path, no_work: None, args: list[str]) -> None:
    result = CliRunner().invoke(cli, [*args, "--dir", str(project)], env={"COLUMNS": "400"})
    assert result.exit_code == 2
    assert result.stdout == "" and f"--contract {ID}" in _plain(result.stderr)


def test_the_id_of_a_contract_that_cannot_be_read_is_still_an_id(project: Path, no_work: None) -> None:
    (ContractStore(project).root / "cut-off.json").write_text('{"id": "cut-', encoding="utf-8")
    result = CliRunner().invoke(cli, ["verify", "cut-off", "--dir", str(project)], env={"COLUMNS": "400"})
    assert result.exit_code == 2 and "contexer verify --contract cut-off" in _plain(result.output)


@pytest.mark.parametrize("goal", [f"{ID} still pass after the header changed", f"Fix {ID}", "todo basics", "todo-basic", "../contracts/todo-basics"])
def test_a_goal_that_is_not_exactly_an_id_is_a_goal(project: Path, monkeypatch: pytest.MonkeyPatch, goal: str) -> None:
    assert ContractStore(project).id_of(goal) is None
    asked: list[str] = []

    async def verification(*_a: Any, goal: str, **_k: Any) -> Any:
        asked.append(goal)
        raise RuntimeError("far enough")

    monkeypatch.setattr(gate_cli, "run_verification", verification)
    CliRunner().invoke(cli, ["verify", goal, "--dir", str(project)])
    assert asked == [goal]


def test_a_project_with_no_contracts_has_no_ids(tmp_path: Path) -> None:
    assert ContractStore(tmp_path).id_of(ID) is None
    assert not (tmp_path / ".contexer").exists()


def test_the_project_folder_is_kept_in_the_command_only_when_it_was_given(tmp_path: Path) -> None:
    assert "`contexer run --contract a`" in gate_cli.id_for_a_goal("run", "a", Path("."))[1]
    assert '`contexer run --contract a --dir "my app"`' in gate_cli.id_for_a_goal("run", "a", Path("my app"))[1]
