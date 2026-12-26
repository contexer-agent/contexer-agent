"""What a command says about who does the work and which browser proves it (issues 233 and 234).

Before a run starts, the header says the split in one line: the coding agent writes the code, Contexer
guides and checks and never edits, Chromium replays the checks. The browser that replayed is named with its
version where the verdict is read (the terminal, ``result.json``, the report), and ``--headed`` opens its
window so a person can watch the replay.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.cli.gate_cli import headed_refusal
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import CONTRACT_ID, GOOD_JS, copy_todo

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo"


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr("contexer.cli.run_cli.compiler_llm", lambda *_a, **_k: None)
    return copy_todo(tmp_path)


@pytest.fixture
def todo_app(tmp_path: Path) -> Path:
    target = tmp_path / "todo"
    shutil.copytree(FIXTURE / "app", target, ignore=shutil.ignore_patterns("runs"))
    return target


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Whether each runner a command made was asked for a window; the replay itself stays headless here."""
    asked: list[bool] = []

    class Recording(CheckRunner):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            asked.append(not kwargs.get("headless", True))
            kwargs["headless"] = True
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("contexer.cli.run_cli.CheckRunner", Recording)
    monkeypatch.setattr("contexer.cli.gate_cli.CheckRunner", Recording)
    monkeypatch.setattr("contexer.cli.run_cli.headed_refusal", lambda headed: None)  # a CI machine has no display
    monkeypatch.setattr("contexer.cli.gate_cli.headed_refusal", lambda headed: None)
    return asked


def _run(project: Path, tmp_path: Path, *flags: str) -> Any:
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS + "// x\n"}]), encoding="utf-8")
    return CliRunner().invoke(
        app, ["run", "--contract", CONTRACT_ID, "--dir", str(project), "--agent", "scripted", "--model", str(turns), "--yes", "--no-review", *flags]
    )


# -- #233: the split, before anything starts -----------------------------------------------------------------


def test_the_header_of_a_run_says_who_writes_the_code_and_who_only_checks(project: Path, tmp_path: Path) -> None:
    result = _run(project, tmp_path)
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    said = "scripted writes the code · Contexer guides it and checks the result, and never edits your code · Chromium replays the checks"
    assert said in out
    assert out.index(said) < out.index("Attempt 1")  # in the header, before the first turn


def test_a_plain_run_names_the_browser_that_replayed_the_checks(project: Path, tmp_path: Path) -> None:
    out = _plain(_run(project, tmp_path, "--plain").output)
    assert re.search(r"Chromium \d+\.\d[\d.]* \(headless\) replays 7 checks at http://127\.0\.0\.1:\d+", out), out


# -- #234: the browser, where the verdict is read ------------------------------------------------------------


def test_verify_says_which_browser_replayed_and_the_evidence_records_it(todo_app: Path) -> None:
    result = CliRunner().invoke(app, ["replay", "--dir", str(todo_app), "--trace", "off"])
    assert result.exit_code == 0, result.output
    shown = re.search(r"Browser Chromium (\d+\.\d[\d.]*) \(headless\)", _plain(result.output))
    assert shown, result.output

    run = sorted((todo_app / ".contexer" / "runs").iterdir())[-1]
    recorded = json.loads((run / "result.json").read_text(encoding="utf-8"))["browser"]
    assert recorded == {"name": "chromium", "version": shown.group(1), "headless": True}
    report = (run / "report.html").read_text(encoding="utf-8")
    assert f"executing the check in Chromium {shown.group(1)} (headless)" in report


def test_a_result_written_before_the_browser_was_recorded_still_renders() -> None:
    from contexer.evidence.report import render_report
    from contexer.gate.models import GateDecision, RunResult

    old = RunResult(run_id="r", project_dir=".", started_at="2026-12-01T00:00:00Z", decision=GateDecision(outcome="pass"))
    assert old.browser is None and "executing the check in Chromium." in render_report(old)


# -- #234: --headed ------------------------------------------------------------------------------------------


def test_a_run_replays_without_a_window_unless_asked(project: Path, tmp_path: Path, launched: list[bool]) -> None:
    assert _run(project, tmp_path).exit_code == 0
    assert launched == [False]


def test_headed_reaches_the_runner_of_a_run(project: Path, tmp_path: Path, launched: list[bool]) -> None:
    result = _run(project, tmp_path, "--headed")
    assert result.exit_code == 0, result.output
    assert launched == [True]


def test_headed_reaches_the_runner_of_verify(todo_app: Path, launched: list[bool]) -> None:
    result = CliRunner().invoke(app, ["replay", "--dir", str(todo_app), "--trace", "off", "--headed"])
    assert result.exit_code == 0, result.output
    assert launched == [True]


def test_a_machine_with_no_display_is_told_so_before_anything_starts() -> None:
    assert headed_refusal(False, platform="linux", env={}) is None  # not asked for: nothing to refuse
    assert headed_refusal(True, platform="win32", env={}) is None  # Windows and macOS always have a desktop
    assert headed_refusal(True, platform="linux", env={"DISPLAY": ":0"}) is None
    assert headed_refusal(True, platform="linux", env={"WAYLAND_DISPLAY": "wayland-0"}) is None
    why, remedy = headed_refusal(True, platform="linux", env={}) or ("", "")
    assert "--headed" in why and "no display" in why and "without --headed" in remedy


def test_a_headed_run_on_a_machine_with_no_display_is_not_started(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.run_cli.headed_refusal", lambda headed: ("--headed opens a browser window, and this machine has no display", "run without --headed."))
    result = _run(project, tmp_path, "--headed")
    assert result.exit_code == 2 and "no display" in _plain(result.output)
    assert not (project / ".contexer" / "runs").exists()
