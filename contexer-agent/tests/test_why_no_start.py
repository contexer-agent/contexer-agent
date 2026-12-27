"""An app or a service that does not start: the terminal shows the end of what it printed, under the reason (#536).

`contexer verify` said "exited with code 1 before it was ready" and named the report. What the app had said, "'flask' is
not recognized", was in `server.log`. The programs here are real ones, started as a project's own start command is.
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli, term
from contexer.cli.runview import RunView
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.graph.context import RunEvent
from tests.fakes import AgentScript

NOT_THERE = "no-such-program-536"
PASSWORD = "correct-horse-536"
CAUSE = "RuntimeError: DATABASE_URL is not set"
# Prints the password of [auth], sets the terminal's title and erases a line, and ends with an exception.
RAISES = f"""\
import sys
print("signing in with {PASSWORD}", flush=True)
sys.stdout.buffer.write(b"\\x1b]0;owned\\x07\\x1b[31mred\\x1b[0m \\xc2\\x9b2K here\\n")
sys.stdout.flush()
raise {CAUSE.replace(': ', '("')}")
"""
AUTH = f"""
[auth]
url = "/login"
steps = [{{ action = "fill", target = {{ label = "Password" }}, value = "{PASSWORD}" }}]
expect = [{{ kind = "url", contains = "/home" }}]
"""
CONTRACT = {
    "id": "home",
    "goal": "The start page says hello",
    "criteria": [
        {
            "id": "hello",
            "description": "The page says hello",
            "check": {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"text": "hello"}}]},
        }
    ],
}
DRAFT = json.dumps({"summary": "home", "acceptance_criteria": CONTRACT["criteria"]})


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _project(folder: Path, start: str) -> Path:
    folder.mkdir()
    (folder / "server.py").write_text(RAISES, encoding="utf-8")
    (folder / "contexer.toml").write_text(f"[app]\nstart = '{start}'\n{AUTH}", encoding="utf-8")
    store = ContractStore(folder)
    store.save(Contract.model_validate(CONTRACT))
    store.approve("home", by="test")
    return folder


@pytest.fixture
def raises(tmp_path: Path) -> Path:
    return _project(tmp_path / "raises", f'"{sys.executable}" server.py {{port}}')


@pytest.fixture
def not_there(tmp_path: Path) -> Path:
    return _project(tmp_path / "not-there", f"{NOT_THERE} --port {{port}}")


@pytest.fixture(autouse=True)
def no_model_is_asked(monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    monkeypatch.setattr("contexer.cli.test_cli.build_model", lambda *_a, **_k: AgentScript())
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)


def _invoke(command: str, project: Path, *more: str) -> Any:
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    scripted = ["--agent", "scripted", "--model", str(turns)]
    words = {
        "verify": ["verify", "--all"],
        "replay": ["replay"],
        "test": ["test", "The page says hello"],
        "run": ["run", "--contract", "home", "--rounds", "0", "--no-review", *scripted],
        "run a goal": ["run", "The page says hello", *scripted],
        "contract draft": ["contract", "draft", "The page says hello"],
        "doctor --start": ["doctor", "--start"],
    }[command]
    return CliRunner().invoke(cli, [*words, *more, "--dir", str(project)], env={"COLUMNS": "200"})


COMMANDS = ["verify", "replay", "test", "run", "run a goal", "contract draft", "doctor --start"]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_start_command_that_does_not_exist_is_named_in_the_terminal(command: str, not_there: Path) -> None:
    out = _plain(_invoke(command, not_there).output)
    reason = out.index("before it was ready")
    # What the shell says of it, on Windows ("is not recognized") and elsewhere ("not found"), and under the reason.
    said = [line.strip() for line in out[reason:].splitlines() if NOT_THERE in line and re.search(r"not recognized|not found", line)]
    assert len(said) == 1, out


@pytest.mark.parametrize("command", COMMANDS)
def test_a_program_that_ends_with_an_exception_shows_it_and_neither_a_secret_nor_a_control_character(command: str, raises: Path) -> None:
    raw = _invoke(command, raises).output
    out = _plain(raw)
    assert [line.strip() for line in out[out.index("before it was ready") :].splitlines()].count(CAUSE) == 1, out
    assert "signing in with" in out and PASSWORD not in raw  # that line is among the ones shown, and masked
    assert "\x1b]0" not in raw and "\x9b" not in raw and "\x07" not in raw


@pytest.mark.parametrize("command", ["verify", "test"])
def test_the_log_is_named_where_a_run_folder_has_it(command: str, raises: Path) -> None:
    out = _plain(_invoke(command, raises).output)
    [named] = re.findall(r"The end of (.+server\.log):", out)
    text = Path(named).read_text(encoding="utf-8")
    assert CAUSE in text and PASSWORD not in text


def test_a_service_that_does_not_start_shows_its_own_log(tmp_path: Path) -> None:
    project = _project(tmp_path / "app", "echo never started {port}")
    with (project / "contexer.toml").open("a", encoding="utf-8") as config:
        config.write(f"\n[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" server.py'\nport = 1\n")
    for command in ("verify", "doctor --start"):
        out = _plain(_invoke(command, project).output)
        assert CAUSE in out and "worker" in out, out
    assert "service-worker.log" in _plain(_invoke("verify", project).output)


@pytest.mark.parametrize("command", ["verify", "test"])
def test_the_json_of_a_command_is_what_it_was(command: str, raises: Path) -> None:
    result = _invoke(command, raises, "--json")
    said = json.loads(result.stdout)
    assert ("server_log_tail" in said) == (command == "verify")  # `test` never had it, and still has not
    if command == "verify":
        assert CAUSE in said["server_log_tail"] and said["server_log_tail"].startswith("$ ")  # whole, as before
    assert CAUSE in _plain(result.stderr)  # a person who reads the terminal beside it


def test_the_events_of_run_are_what_they_were(raises: Path) -> None:
    lines = [json.loads(line) for line in _invoke("run", raises, "--json", "--yes").stdout.splitlines()]
    told = [event for event in lines if event["event"] == "app" and "did not start" in event["message"]]
    assert told and all(set(event) == {"event", "at", "message"} for event in told)
    assert not any("log" in event for event in lines)


# -- which lines are shown ----------------------------------------------------------------------------------


NODE = """\
$ npm run dev

> dev
> node server.js

node:internal/modules/cjs/loader:1424
  throw err;
  ^

Error: Cannot find module 'express'
Require stack:
- /app/server.js
    at Module._resolveFilename (node:internal/modules/cjs/loader:1421:15)
    at Module._load (node:internal/modules/cjs/loader:1227:37)
    at Module.require (node:internal/modules/cjs/loader:1504:12)
    at require (node:internal/modules/helpers:152:16)
    at Object.<anonymous> (/app/server.js:1:11)
    at Module._compile (node:internal/modules/cjs/loader:1761:14) {
  code: 'MODULE_NOT_FOUND',
  requireStack: [
    '/app/server.js'
  ]
}

Node.js v24.12.0
"""


def test_the_frames_of_a_stack_do_not_push_the_cause_out_of_the_last_lines() -> None:
    lines = term.log_end(NODE)
    assert "Error: Cannot find module 'express'" in lines and len(lines) <= 12
    assert not any(line.lstrip().startswith("at ") or not line.strip() for line in lines)


def test_only_what_the_program_itself_printed_is_shown() -> None:
    """A log also holds the commands Contexer started, and an install that ran before."""
    assert term.log_end("$ npm ci\nadded 3 packages\n$ npm run dev\n'vite' is not recognized") == ["'vite' is not recognized"]
    assert term.log_end("$ npm run dev") == [] and term.log_end("") == []
    assert term.log_end("$ npm ci\nadded 3 packages\n$ node server.js") == []  # it printed nothing, and the install is not it


def test_a_few_lines_are_shown_and_a_long_one_is_cut() -> None:
    lines = term.log_end("$ x\n" + "\n".join(f"line {n}" for n in range(40)) + "\n" + "word " * 2000)
    assert len(lines) == 12 and lines[0] == "line 29" and len(lines[-1]) <= 200 and lines[-1].endswith("…")


def test_a_progress_bar_is_its_lines_and_no_carriage_return() -> None:
    out = io.StringIO()
    term.print_log(Console(file=out, width=80), "$ x\n10%\r100%\rno space left\x1b[2K\u202e", None)
    assert "\r" not in out.getvalue() and "\x1b" not in out.getvalue() and "\u202e" not in out.getvalue()
    assert "no space left" in out.getvalue()


def test_a_log_that_was_shown_is_not_shown_again_at_the_next_attempt() -> None:
    """The app of a run is started again at every attempt, and before the first one more than once."""
    out = io.StringIO()
    view = RunView(Console(file=out, width=120))
    for port in (5001, 5002):
        view.handle(RunEvent("app", "The app did not start: `x` exited with code 1", log=f"$ x {port}\nno such table: users"))
    view.handle(RunEvent("app", "The app did not start: `x` exited with code 1", log="$ x 5003\nno such table: orders"))
    said = out.getvalue()
    assert said.count("no such table: users") == 1 and said.count("no such table: orders") == 1
    assert said.count("did not start") == 3
