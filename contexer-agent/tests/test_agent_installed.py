"""Issue 178: a coding agent that is not installed is said before anything is drafted or spent.

It used to be found when the first coding turn started: after the checks were drafted and approved with
model calls, `contexer run` stopped with "could not start codex: [WinError 2]".
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import installed
from contexer.cli import app as cli
from contexer.cli import issue_cli, run_cli
from contexer.cli.doctor_cli import Finding, project_findings
from contexer.contract import ContractStore
from tests.loop_helpers import copy_todo
from tests.opencode_models import AZURE_ROOT, nothing_chosen, saved_by_setup
from tests.test_issue_flow import _post_draft, github  # noqa: F401  (fixture and helper)

AGENT_COMMANDS = {"claude", "codex", "opencode"}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def machine_with(monkeypatch: pytest.MonkeyPatch, *commands: str) -> None:
    """Only these coding agents' commands are on the PATH; every other command is found as it really is."""
    real = shutil.which

    def which(name: str, *args: Any, **kwargs: Any) -> str | None:
        if name in AGENT_COMMANDS:
            return f"/usr/local/bin/{name}" if name in commands else None
        return real(name, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", which)
    # The suite treats every coding agent as installed (conftest); these tests ask the PATH again.
    monkeypatch.setattr(installed, "on_path", lambda command: shutil.which(command) is not None)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    nothing_chosen(monkeypatch, tmp_path)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    return copy_todo(tmp_path)


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every model a run asks for: none may be asked for before the coding agent is known to be there."""
    calls: list[str] = []
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: calls.append("the drafting model"))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: calls.append("the model of Contexer's agents"))
    return calls


def test_a_run_with_an_agent_that_is_not_installed_stops_before_any_model_is_called(
    project: Path, asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    machine_with(monkeypatch, "claude")
    before = [c.id for c in ContractStore(project).list()]

    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "codex", "Tasks can be archived"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert (
        "Not started: codex, the coding agent chosen with --agent, is not installed: there is no `codex` command "
        "on the PATH Next: install it (`npm i -g @openai/codex`), or choose one that is installed: --agent claude-code. "
        "Exit code 2."
    ) in out
    assert asked == []  # nothing drafted, nothing spent
    assert [c.id for c in ContractStore(project).list()] == before
    assert not (project / ".contexer" / "runs").exists()


def test_the_refusal_says_the_agent_was_saved_by_setup_and_how_to_save_another(
    project: Path, asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    machine_with(monkeypatch)  # no coding agent at all
    saved_by_setup(provider="azure", model="gpt-5.4", base_url=AZURE_ROOT, agent="codex")

    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "Tasks can be archived"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert (
        "Not started: codex, the coding agent saved by `contexer setup`, is not installed: there is no `codex` "
        "command on the PATH Next: install it (`npm i -g @openai/codex`), or install another and choose it with "
        "--agent; `contexer setup --agent NAME` changes the saved one. Exit code 2."
    ) in out
    assert asked == []


def test_a_run_with_an_installed_agent_goes_past_the_check(
    project: Path, asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    machine_with(monkeypatch, "codex")
    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "codex", "--contract", "no-such-contract"])
    out = _plain(result.output)
    assert "not installed" not in out, result.output
    assert "No contract 'no-such-contract'" in out


def test_opencode_on_a_server_of_its_own_needs_no_opencode_command_here(monkeypatch: pytest.MonkeyPatch) -> None:
    """OPENCODE_SERVER_URL names a running server (a container, another host): nothing starts `opencode` here."""
    machine_with(monkeypatch)
    monkeypatch.setenv("OPENCODE_SERVER_URL", "http://opencode.internal:4096")
    assert installed.missing_command("opencode") is None
    assert installed.missing_command("codex") == "codex"  # only OpenCode can be reached that way
    monkeypatch.setenv("OPENCODE_SERVER_URL", "  ")
    assert installed.missing_command("opencode") == "opencode"


def test_building_an_issue_with_an_agent_that_is_not_installed_says_so_on_the_issue(
    github: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    fake, root = github
    _post_draft(fake)
    machine_with(monkeypatch, "claude")
    monkeypatch.setattr(issue_cli.run_cli, "crew_model", lambda *_a, **_k: pytest.fail("a model was asked for"))
    result = CliRunner().invoke(cli, ["issue", "build", "7", "--by", "alice", "--dir", str(root), "--agent", "codex"])
    assert result.exit_code == 2, result.output  # as `contexer run` refuses it, and as build's other refusals do
    said = _plain(fake.comments[-1]["body"])
    assert (
        "Codex, the coding agent chosen with --agent, is not installed: there is no `codex` command on the PATH. "
        "Nothing was built: install it (`npm i -g @openai/codex`), or choose one that is installed: --agent claude-code."
    ) in said
    assert fake.pulls == [] and not ContractStore(root).exists("todo-basics")  # nothing approved, nothing built


def test_the_repair_bench_with_an_agent_that_is_not_installed_stops_before_the_first_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It failed case by case, each at its first coding turn."""
    import contexer.bench.repair as repair

    machine_with(monkeypatch, "claude")
    monkeypatch.setattr(repair, "run_repair_bench", lambda *_a, **_k: pytest.fail("a case was started"))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: pytest.fail("a model was asked for"))
    (tmp_path / "fixtures").mkdir()

    result = CliRunner().invoke(cli, ["bench", "--suite", "repair", "--fixtures", str(tmp_path / "fixtures"), "--agent", "codex"])
    out = _plain(result.output.replace("│", " "))  # typer's error box
    assert result.exit_code == 2, result.output
    assert "codex, the coding agent chosen with --agent, is not installed: there is no `codex` command on the PATH" in out
    assert "npm i -g @openai/codex" in out and "--agent claude-code" in out
    assert "Traceback" not in result.output


def test_the_repair_bench_with_an_installed_agent_goes_past_the_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import contexer.bench.repair as repair

    machine_with(monkeypatch, "codex")

    def started(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("the first case started")

    monkeypatch.setattr(repair, "run_repair_bench", started)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    (tmp_path / "fixtures").mkdir()

    result = CliRunner().invoke(cli, ["bench", "--suite", "repair", "--fixtures", str(tmp_path / "fixtures"), "--agent", "codex"])
    assert "not installed" not in _plain(result.output)
    assert isinstance(result.exception, RuntimeError) and "first case started" in str(result.exception)


def _agent_finding(project: Path) -> Finding | None:
    return next((f for f in project_findings(project) if f.area == "Coding agent"), None)


def test_doctor_fails_on_a_saved_agent_that_is_not_installed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine_with(monkeypatch, "claude")
    saved_by_setup(provider="azure", model="gpt-5.4", base_url=AZURE_ROOT, agent="codex")
    finding = _agent_finding(project)
    assert finding is not None and finding.status == "fail"
    assert finding.detail == "codex, the coding agent saved by `contexer setup`, is not installed: there is no `codex` command on the PATH"
    assert finding.fix.startswith("Install it (`npm i -g @openai/codex`), or choose one that is installed: --agent claude-code")


def test_doctor_fails_on_an_agent_contexer_toml_names_that_is_not_installed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine_with(monkeypatch, "claude")
    (project / "contexer.toml").write_text('[agent]\nname = "opencode"\n', encoding="utf-8")
    finding = _agent_finding(project)
    assert finding is not None and finding.status == "fail"
    assert "opencode, the coding agent named in contexer.toml ([agent] name), is not installed" in finding.detail
    assert "npm i -g opencode-ai" in finding.fix


def test_doctor_warns_when_the_default_agent_is_not_installed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine_with(monkeypatch, "opencode")
    finding = _agent_finding(project)
    assert finding is not None and finding.status == "warn"  # nobody chose it: a run with --agent opencode works
    assert "claude-code, the coding agent a run uses when none is chosen, is not installed" in finding.detail
    assert "--agent opencode" in finding.fix


def test_doctor_says_nothing_more_when_the_chosen_agent_is_installed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine_with(monkeypatch, "codex")
    saved_by_setup(provider="azure", model="gpt-5.4", base_url=AZURE_ROOT, agent="codex")
    assert _agent_finding(project) is None
