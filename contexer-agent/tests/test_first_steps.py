"""The first steps Contexer prints can be followed as they stand, by somebody who has never used it (#541)."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import typer.main
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import demo_cli, init_cli
from contexer.contract.models import Contract
from contexer.demo import DEMO_ROOT, create_demo_project
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult
from tests.fakes import AgentScript, calls, submit
from tests.test_flaky_in_gate import _rendered
from tests.test_flaky_in_gate import _run as _result_of
from tests.test_test_cli import EXPLORE


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _said(text: str) -> str:
    return " ".join(_plain(text).split())


def _run(*args: str, columns: int = 160) -> Any:
    return CliRunner().invoke(cli, list(args), env={"COLUMNS": str(columns)})


# -- the help -------------------------------------------------------------------------------------------------


def test_the_help_names_the_demo_first_and_then_setup() -> None:
    said = _said(_run("--help").output)
    new_here = said[said.index("New here?") :]
    assert new_here.index("contexer demo") < new_here.index("contexer setup")
    listed = said[said.index("Get started") :]
    assert listed.index(" demo ") < listed.index(" setup ")  # and so does the list of commands under it


@pytest.mark.parametrize("command", ["run", "verify", "test"])
def test_the_help_of_a_command_has_an_example_that_can_be_typed(command: str) -> None:
    said = _plain(_run(command, "--help").output)
    examples = re.findall(r"^\W*(contexer .+?)(?:\s{2,}.*)?$", said[: said.index("Arguments")], re.MULTILINE)
    assert examples, said
    group: Any = typer.main.get_command(cli)
    for example in examples:
        _program, name, *args = shlex.split(example)
        assert name == command
        group.commands[name].make_context(name, args)  # reads them as the command would; an option it does not have is an error


def test_no_help_screen_cuts_an_option_in_a_terminal_of_80_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("typer.rich_utils.MAX_WIDTH", None)  # read once, from the environment typer was first used in
    group: Any = typer.main.get_command(cli)
    cut = {}
    for name, command in group.commands.items():
        said = _plain(_run(name, "--help", columns=79).output)
        assert "Usage" in said and max(map(len, said.splitlines())) <= 79, name  # Windows' older console gives Rich one column less
        if lines := [line for line in said.splitlines() if re.search(r"--[\w-]+(?:…|\.\.\.)", line)]:
            cut[name] = lines
        options = {opt for param in command.params for opt in param.opts if opt.startswith("--") and not getattr(param, "hidden", False)}
        assert not (missing := {opt for opt in options if opt not in said}), (name, missing)
    assert not cut


# What a model says of the steps above: the bug the demo comes with.
FOUND = calls(
    ("record_finding", {"kind": "bug", "title": "Completing a task does not lower the count", "observation": "e2", "severity": "high",
                        "description": "The count stays at 1 left.", "violates": "Users can add, complete and delete tasks"}),
)  # fmt: skip


# -- the demo -------------------------------------------------------------------------------------------------


def _next_steps(output: str) -> list[str]:
    lines = _plain(output).splitlines()
    at = next(n for n, line in enumerate(lines) if line.startswith("Next"))
    return [re.split(r" · |\s{2,}", line.removeprefix("Next").strip())[0] for line in lines[at:] if line.strip()]


def test_the_next_steps_of_the_demo_work_in_the_order_they_are_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("contexer.cli.test_cli.build_model", lambda *_a, **_k: AgentScript(tester=[EXPLORE, FOUND, submit(summary="x")]))
    monkeypatch.setattr(demo_cli, "compiler_llm", lambda *_a, **_k: None)
    first = _run("demo", "--dir", "my demo")
    assert first.exit_code == 1, first.output  # the bug is found
    steps = _next_steps(first.output)
    folder, setup, test, fix, own = steps
    assert folder == 'cd "my demo"' and setup == "contexer setup"
    assert test.startswith('contexer test "') and fix == "contexer demo --fix --dir ." and own.startswith('contexer run "')

    monkeypatch.chdir(tmp_path / shlex.split(folder)[1])
    tested = _run(*shlex.split(test)[1:])
    assert tested.exit_code == 1 and "1 confirmed bug" in _said(tested.output), tested.output  # it is still there to be found
    fixed = _run(*shlex.split(fix)[1:])
    assert fixed.exit_code == 0, fixed.output
    assert not (tmp_path / "my demo" / "contexer-demo").exists()  # and not a second demo inside the first
    assert _run("verify", "--all").exit_code == 0


def test_the_demo_says_no_step_that_was_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In the demo's own folder there is nowhere to go, and with a model there is nothing to set up."""
    project = create_demo_project(tmp_path / "demo")
    monkeypatch.chdir(project)
    monkeypatch.setattr(demo_cli, "compiler_llm", lambda *_a, **_k: object())
    steps = _next_steps(_run("demo", "--dir", ".").output)
    assert steps[0].startswith("contexer test ") and not any(step.startswith(("cd", "contexer setup")) for step in steps)


# -- init ----------------------------------------------------------------------------------------------------


@pytest.fixture
def page(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    return tmp_path


def _init(project: Path, monkeypatch: pytest.MonkeyPatch, *, agent: bool, model: bool) -> str:
    monkeypatch.setattr("contexer.agents.installed.on_path", lambda _command: agent)
    monkeypatch.setattr(init_cli, "compiler_llm", lambda *_a, **_k: object() if model else None)
    said = _said(_run("init", "--dir", str(project)).output)
    return said[: said.index('contexer run "')]


def test_init_names_what_is_missing_before_it_names_run(page: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _init(page, monkeypatch, agent=False, model=False)
    assert "claude-code" in said and "is not installed" in said and "Install it (`npm" in said
    assert "`contexer setup`" in said and "No model is configured" in said


def test_init_names_only_what_is_missing(page: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _init(page, monkeypatch, agent=True, model=False)
    assert "`contexer setup`" in said and "not installed" not in said
    said = _init(page, monkeypatch, agent=False, model=True)
    assert "`contexer setup`" not in said.replace("`contexer setup --agent", "") and "not installed" in said
    said = _init(page, monkeypatch, agent=True, model=True)
    assert "Needs" not in said and "setup" not in said and "not installed" not in said


# -- what other commands say ---------------------------------------------------------------------------------


def test_a_failed_check_is_seen_to_fail_and_not_proven(tmp_path: Path) -> None:
    project = create_demo_project(tmp_path / "demo")
    said = _plain(_run("verify", "--all", "--dir", str(project)).output)
    rows = [line for line in said.splitlines() if re.match(r"\s*[✓✗]", line) and " · " in line]
    contract = Contract.model_validate_json((DEMO_ROOT / "contract.json").read_text(encoding="utf-8"))
    assert len(rows) == len(contract.criteria)
    failed, passed = [row for row in rows if "✗" in row], [row for row in rows if "✓" in row]
    assert failed and all(row.rstrip().endswith("· seen to fail") for row in failed)
    assert passed and all(row.rstrip().endswith("· proven") for row in passed)


@pytest.mark.parametrize(
    "result, said",
    [
        (CheckResult(criterion_id="add", passed=False, failed_step="click button 'Add'", blocked=True), "not decided"),
        (CheckResult(criterion_id="add", passed=False, outcomes=[ExpectationOutcome(description="it is there", passed=False, actual="not found")]), "seen to fail"),
        (CheckResult(criterion_id="add", passed=True, outcomes=[ExpectationOutcome(description="it is there", passed=True, actual="not found")]), "proven"),
    ],
    ids=["a step could not act", "failed", "passed"],
)
def test_a_check_that_could_not_be_tried_is_not_said_to_have_failed(result: CheckResult, said: str, monkeypatch: pytest.MonkeyPatch) -> None:
    row = CriterionResult(criterion_id="add", description="Adds a task", passed=result.passed, method="assertion", check_result=result)
    [line] = [line for line in _rendered(_result_of([row]), monkeypatch).splitlines() if "Adds a task" in line and " · add · " in line]
    assert _plain(line).rstrip().endswith(f"· {said}")


@pytest.mark.parametrize("command", [["look"], ["deslop", "--yes"]])
def test_look_and_deslop_name_the_command_that_starts_the_app(command: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`contexer doctor` alone starts nothing."""
    (tmp_path / "server.py").write_text("print('no page here')", encoding="utf-8")
    said = _said(_run(*command, "--dir", str(tmp_path)).output)
    assert "contexer doctor" in said, said
    assert "`contexer doctor --start` starts the app" in said


def test_no_text_of_a_command_says_that_doctor_alone_starts_the_app() -> None:
    for file in (Path(init_cli.__file__).parent).glob("*.py"):
        assert not re.search(r"`contexer doctor` (?:starts|opens)", file.read_text(encoding="utf-8")), os.fspath(file)
