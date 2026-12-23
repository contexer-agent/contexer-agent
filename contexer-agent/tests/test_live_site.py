"""Steps nobody has approved are not run on a live site without `--allow-remote` (#330)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.appserver import AppStartError
from contexer.cli import app, gate_cli, run_cli
from contexer.contract import ContractStore

LIVE = "https://me:hunter2-word@shop.example.com/app"
GOAL = "Users can add a task"
CONTRACT = {
    "id": "heading",
    "goal": "The heading is there",
    "criteria": [{"id": "h", "description": "heading", "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "hi"}}]}}],
}


class Reached:
    """What a command got to: the addresses it opened, and the models it called."""

    def __init__(self) -> None:
        self.opened: list[str | None] = []
        self.models = 0


class Model:
    model = "scripted"

    def __init__(self, reached: Reached) -> None:
        self.reached = reached

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        self.reached.models += 1
        raise RuntimeError("no model answers in this test")


@pytest.fixture
def reached(monkeypatch: pytest.MonkeyPatch) -> Reached:
    seen = Reached()

    @contextmanager
    def opened(_project: Any, url: str | None = None, **_kwargs: Any) -> Iterator[Any]:
        seen.opened.append(url)
        raise AppStartError("the app was asked for")
        yield

    for module in (gate_cli, run_cli):
        monkeypatch.setattr(module, "open_app", opened)
        monkeypatch.setattr(module, "compiler_llm", lambda *_a, **_k: Model(seen))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "check_free_quota", lambda *_a, **_k: None)
    return seen


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    return root


def _call(project: Path, *args: str) -> tuple[int, str]:
    if args[0] == "run":
        turns = project.parent / "turns.json"
        turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
        args = (*args, "--agent", "scripted", "--model", str(turns))
    result = CliRunner().invoke(app, [*args, "--dir", str(project)], env={"COLUMNS": "300"})
    return result.exit_code, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _approved(project: Path) -> None:
    folder = project / ".contexer" / "contracts"
    folder.mkdir(parents=True)
    (folder / "heading.json").write_text(json.dumps(CONTRACT), encoding="utf-8")
    ContractStore(project).approve("heading", "tester")


BEFORE_APPROVAL = pytest.mark.parametrize("command", [("verify", GOAL), ("contract", "draft", GOAL), ("run", GOAL)], ids=lambda c: c[0])


@BEFORE_APPROVAL
def test_a_public_address_is_refused_before_a_model_or_a_page(project: Path, reached: Reached, command: tuple[str, ...]) -> None:
    code, out = _call(project, *command, "--url", LIVE)
    assert code == 2, out
    assert "shop.example.com" in out and "--allow-remote" in out and "for real" in out
    assert "hunter2" not in out  # an address can carry a password
    assert reached.opened == [] and reached.models == 0
    assert not (project / ".contexer" / "runs").exists()


@BEFORE_APPROVAL
def test_with_the_flag_it_goes_on(project: Path, reached: Reached, command: tuple[str, ...]) -> None:
    _call(project, *command, "--url", LIVE, "--allow-remote")
    assert reached.opened == [LIVE]


@BEFORE_APPROVAL
@pytest.mark.parametrize("url", ["http://localhost:3000", "http://192.168.1.20:8080"])
def test_this_machine_and_a_private_network_are_not_asked_about(project: Path, reached: Reached, command: tuple[str, ...], url: str) -> None:
    _, out = _call(project, *command, "--url", url)
    assert reached.opened == [url] and "for real" not in out


@pytest.mark.parametrize("command", [("verify", "--contract", "heading"), ("verify", "--all"), ("replay",)], ids=" ".join)
def test_a_replay_on_a_public_address_goes_on_and_says_once_that_it_is_real(
    project: Path, reached: Reached, command: tuple[str, ...]
) -> None:
    _approved(project)
    _, out = _call(project, *command, "--url", LIVE)
    assert reached.opened == [LIVE]
    assert out.count("for real") == 1 and "shop.example.com" in out and "hunter2" not in out
    _, local = _call(project, *command, "--url", "http://127.0.0.1:9")
    assert "for real" not in local


def test_the_note_stays_out_of_the_json_on_stdout(project: Path, reached: Reached) -> None:
    result = CliRunner().invoke(app, ["replay", "--dir", str(project), "--url", LIVE, "--json"])
    assert "for real" in result.stderr
    json.loads(result.stdout)


@pytest.mark.parametrize("args", [(GOAL,), ("--contract", "heading")], ids=["crew", "contract"])
def test_a_run_whose_checks_are_approved_first_is_told_and_not_refused(
    project: Path, reached: Reached, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    """With a crew model the checks are shown for approval before one is replayed; a contract was approved already."""
    _approved(project)

    class Started(Exception):
        pass

    def started(*_a: Any, **_k: Any) -> Any:
        raise Started

    monkeypatch.setattr(run_cli, "execute_graph", started)
    if args == (GOAL,):
        monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: Model(reached))
        monkeypatch.setattr(run_cli, "unenforceable", lambda *_a, **_k: "")
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    result = CliRunner().invoke(app, ["run", *args, "--dir", str(project), "--url", LIVE, "--agent", "scripted", "--model", str(turns)])
    assert isinstance(result.exception, Started), result.output
    assert " ".join(result.output.split()).count("for real") == 1
