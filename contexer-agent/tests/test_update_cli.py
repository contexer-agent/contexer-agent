"""``contexer update``: update this copy of Contexer to the newest release on PyPI (issue 218).

It asks pypi.org only when it is run, works out how this copy was installed, and runs the command that
updates that kind of install. It never touches a copy that came from a checkout, a git URL or a file.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer import __version__
from contexer.cli import app as cli
from contexer.cli import update_cli
from contexer.cli.update_cli import Install, detect


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


# --- how this copy was installed -------------------------------------------------------------------------


def test_a_uv_tool_install_is_told_by_its_receipt(tmp_path: Path) -> None:
    (tmp_path / "uv-receipt.toml").write_text(
        '[tool]\nrequirements = [{ name = "contexer-agent" }]\n', encoding="utf-8"
    )
    found = detect(tmp_path, direct_url=None, installer="uv", has_pip=False)
    assert found.kind == "uv tool"
    assert found.command == ["uv", "tool", "upgrade", "contexer-agent"]


def test_a_pipx_install_is_told_by_its_metadata(tmp_path: Path) -> None:
    (tmp_path / "pipx_metadata.json").write_text("{}", encoding="utf-8")
    found = detect(tmp_path, direct_url=None, installer="pip", has_pip=True)
    assert found.kind == "pipx"
    assert found.command == ["pipx", "upgrade", "contexer-agent"]


def test_a_pip_install_is_updated_with_the_python_contexer_runs_on_not_a_launcher(tmp_path: Path) -> None:
    found = detect(tmp_path, direct_url=None, installer="pip", has_pip=True)
    assert found.kind == "pip"
    assert found.command == [sys.executable, "-m", "pip", "install", "--upgrade", "contexer-agent"]


def test_an_environment_made_by_uv_pip_with_no_pip_in_it_is_updated_with_uv_pip(tmp_path: Path) -> None:
    found = detect(tmp_path, direct_url=None, installer="uv", has_pip=False)
    assert found.kind == "uv pip"
    assert found.command == ["uv", "pip", "install", "--upgrade", "--python", sys.executable, "contexer-agent"]


@pytest.mark.parametrize(
    "direct_url",
    [
        {"url": "file:///C:/src/contexer-agent", "dir_info": {"editable": True}},
        {"url": "https://github.com/contexer-agent/contexer-agent.git", "vcs_info": {"vcs": "git", "commit_id": "abc"}},
        {"url": "file:///C:/dist/contexer_agent-0.9.2-py3-none-any.whl", "archive_info": {}},
    ],
)
def test_a_copy_from_a_checkout_a_git_url_or_a_file_is_a_source_install(
    tmp_path: Path, direct_url: dict[str, Any]
) -> None:
    (tmp_path / "uv-receipt.toml").write_text("[tool]\n", encoding="utf-8")  # even when uv put it there
    found = detect(tmp_path, direct_url=json.dumps(direct_url), installer="uv", has_pip=False)
    assert found.kind == "source"
    assert found.command == []
    assert found.source == direct_url["url"]


# --- the command ------------------------------------------------------------------------------------------


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The update commands that would have run. Each succeeds unless a test says otherwise."""
    commands: list[list[str]] = []

    def run(command: list[str]) -> int:
        commands.append(command)
        return 0

    monkeypatch.setattr(update_cli, "_run", run)
    monkeypatch.setattr(update_cli, "_tool_missing", lambda _command: "")
    monkeypatch.setattr(update_cli, "_running_launcher", lambda: None)  # not started from contexer.exe
    return commands


def _install(monkeypatch: pytest.MonkeyPatch, install: Install) -> None:
    monkeypatch.setattr(update_cli, "how_installed", lambda: install)


UV = Install("uv tool", ["uv", "tool", "upgrade", "contexer-agent"])


def _newest(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    monkeypatch.setattr(update_cli, "newest_version", lambda: version)


def test_the_newest_version_already_changes_nothing(monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]) -> None:
    _install(monkeypatch, UV)
    _newest(monkeypatch, __version__)
    result = CliRunner().invoke(cli, ["update"])
    assert result.exit_code == 0, result.output
    assert f"Contexer {__version__} is the newest release" in _plain(result.output)
    assert ran == []


def test_a_newer_release_is_installed_with_the_command_for_this_install(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, UV)
    _newest(monkeypatch, "99.0.0")
    monkeypatch.setattr(update_cli, "_version_after", lambda: "99.0.0")
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert ran == [["uv", "tool", "upgrade", "contexer-agent"]]
    assert f"Updating {__version__} to 99.0.0" in out
    assert "uv tool upgrade contexer-agent" in out  # the command is said before it runs
    assert "Contexer is now 99.0.0" in out
    assert "CHANGELOG.md" in out.replace(" ", "")  # a long link is folded by the terminal


def test_check_says_a_newer_release_is_out_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, UV)
    _newest(monkeypatch, "99.0.0")
    result = CliRunner().invoke(cli, ["update", "--check"])
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert "Contexer 99.0.0 is out" in out and f"this is {__version__}" in out
    assert "`contexer update`" in out
    assert ran == []


def test_check_with_the_newest_says_so(monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]) -> None:
    _install(monkeypatch, UV)
    _newest(monkeypatch, __version__)
    result = CliRunner().invoke(cli, ["update", "--check"])
    assert result.exit_code == 0 and "is the newest release" in _plain(result.output)
    assert ran == []


def test_a_source_install_is_not_touched_and_is_told_how_to_update(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, Install("source", [], source="file:///C:/src/contexer-agent"))
    _newest(monkeypatch, "99.0.0")
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert "Not updated:" in out and "file:///C:/src/contexer-agent" in out
    assert "git pull" in out and "uv tool install --force contexer-agent" in out
    assert re.search(r"Exit code 2\.$", out)
    assert ran == []


def test_pypi_that_cannot_be_reached_is_said_in_the_error_form(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, UV)

    def offline() -> str:
        raise update_cli.UpdateError("could not reach pypi.org: [Errno 11001] getaddrinfo failed")

    monkeypatch.setattr(update_cli, "newest_version", offline)
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert "Cannot check for updates: could not reach pypi.org" in out
    assert "uv tool upgrade contexer-agent" in out.split("Next:")[1]  # the command to run yourself
    assert ran == []


def test_an_update_command_that_fails_is_said_with_the_command_to_run_yourself(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, UV)
    _newest(monkeypatch, "99.0.0")
    monkeypatch.setattr(update_cli, "_run", lambda command: ran.append(command) or 2)
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 3, result.output
    assert "Not updated: `uv tool upgrade contexer-agent` exited with 2" in out
    assert "Next:" in out and re.search(r"Exit code 3\.$", out)


def test_a_tool_that_is_not_on_the_path_is_said_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    _install(monkeypatch, Install("pipx", ["pipx", "upgrade", "contexer-agent"]))
    _newest(monkeypatch, "99.0.0")
    monkeypatch.setattr(update_cli, "_tool_missing", lambda command: command[0])
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert "Not updated: this copy was installed with pipx, and `pipx` is not on the PATH" in out
    assert ran == []


def test_an_update_that_leaves_the_old_version_says_so(monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]) -> None:
    """A uv tool install pinned to a version, or an index that has not caught up yet, leaves the old one."""
    _install(monkeypatch, UV)
    _newest(monkeypatch, "99.0.0")
    monkeypatch.setattr(update_cli, "_version_after", lambda: __version__)
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert f"Not updated: Contexer is still {__version__} after `uv tool upgrade contexer-agent`" in out
    assert "uv tool install --force contexer-agent" in out


def test_update_is_a_command_in_the_help() -> None:
    result = CliRunner().invoke(cli, ["--help"])
    assert "update" in result.output


# --- Windows: the contexer.exe that is running cannot be replaced, or even renamed --------------------------


def test_from_a_running_contexer_exe_the_update_is_handed_to_a_process_that_waits_for_it(
    monkeypatch: pytest.MonkeyPatch, ran: list[list[str]]
) -> None:
    """Live on 2026-12-08: uv failed to copy the new contexer.exe, and pip failed halfway through removing
    0.9.1 and left that copy unable to start, both with WinError 32 "being used by another process". The
    launcher keeps its own file open, so it cannot be renamed out of the way either."""
    handed: list[tuple[list[str], str]] = []
    _install(monkeypatch, UV)
    _newest(monkeypatch, "99.0.0")
    monkeypatch.setattr(update_cli, "_running_launcher", lambda: Path("C:/tools/contexer.exe"))
    monkeypatch.setattr(update_cli, "_hand_off", lambda command, newest: handed.append((command, newest)))
    result = CliRunner().invoke(cli, ["update"])
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert ran == []  # not run while contexer.exe is open
    assert handed == [(["uv", "tool", "upgrade", "contexer-agent"], "99.0.0")]
    assert "Updating" in out and "as soon as this command ends" in out and "this window" in out


def _finish(tmp_path: Path, command: list[str], newest: str) -> Any:
    import subprocess

    return subprocess.run(
        [sys.executable, "-c", update_cli.FINISH, json.dumps(update_cli.finish_args(command, newest, wait_for=0))],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=tmp_path,
    )


def test_the_waiting_process_runs_the_update_and_says_the_version_it_left(tmp_path: Path) -> None:
    from importlib.metadata import PackageNotFoundError, version

    try:
        installed = version("contexer-agent")
    except PackageNotFoundError:  # run from the source tree with nothing installed; CI installs it
        pytest.skip("contexer-agent is not installed in this environment")
    done = _finish(tmp_path, [sys.executable, "-c", "print('installer ran')"], installed)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "installer ran" in done.stdout
    assert f"Contexer is now {installed}" in done.stdout


def test_the_waiting_process_says_a_failed_update_with_the_command_to_run_yourself(tmp_path: Path) -> None:
    done = _finish(tmp_path, [sys.executable, "-c", "raise SystemExit(4)"], "99.0.0")
    assert done.returncode == 3
    out = " ".join(done.stdout.split())
    assert "Not updated:" in out and "exited with 4" in out and "Next: run" in out


def test_the_waiting_process_says_an_update_that_left_the_old_version(tmp_path: Path) -> None:
    done = _finish(tmp_path, [sys.executable, "-c", "pass"], "99.0.0")
    assert done.returncode == 2
    assert "Not updated: Contexer is still" in " ".join(done.stdout.split())


def test_only_a_running_contexer_exe_on_windows_is_a_launcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "contexer.exe"
    exe.write_text("", encoding="utf-8")
    other = tmp_path / "pytest.exe"
    other.write_text("", encoding="utf-8")
    monkeypatch.setattr(update_cli.sys, "platform", "win32")
    monkeypatch.setattr(update_cli.sys, "argv", [str(exe)])
    assert update_cli._running_launcher() == exe
    # pip's launcher takes ".exe" off sys.argv[0] (seen live on 2026-12-08): the file is still contexer.exe
    monkeypatch.setattr(update_cli.sys, "argv", [str(tmp_path / "contexer")])
    assert update_cli._running_launcher() == exe
    monkeypatch.setattr(update_cli.sys, "argv", [str(other)])
    assert update_cli._running_launcher() is None
    monkeypatch.setattr(update_cli.sys, "argv", [str(tmp_path / "contexer" / "__main__.py")])  # python -m contexer
    assert update_cli._running_launcher() is None
    monkeypatch.setattr(update_cli.sys, "platform", "linux")
    monkeypatch.setattr(update_cli.sys, "argv", [str(exe)])
    assert update_cli._running_launcher() is None
