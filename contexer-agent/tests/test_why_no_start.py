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

from contexer.appserver.detect import StartPlan
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.cli.lastwords import say_why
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
    assert not [name for name in said if name.startswith("start_")]  # what the terminal shows is for the terminal: it is masked there
    assert ("server_log_tail" in said) == (command == "verify")  # `test` never had it, and still has not
    if command == "verify":
        assert CAUSE in said["server_log_tail"] and said["server_log_tail"].startswith("$ ")  # whole, as before
    assert CAUSE in _plain(result.stderr)  # a person who reads the terminal beside it


def test_the_events_of_run_are_what_they_were(raises: Path) -> None:
    lines = [json.loads(line) for line in _invoke("run", raises, "--json", "--yes").stdout.splitlines()]
    told = [event for event in lines if event["event"] == "app" and "did not start" in event["message"]]
    assert told and all(set(event) == {"event", "at", "message"} for event in told)
    assert not any("log" in event for event in lines)


def test_without_a_way_to_start_an_event_has_the_reason_in_a_line_and_the_advice_beside_it(raises: Path) -> None:
    (raises / "contexer.toml").unlink()
    lines = [json.loads(line) for line in _invoke("run", raises, "--json", "--yes").stdout.splitlines()]
    told = [event for event in lines if event["event"] == "app" and "did not start" in event["message"]]
    assert told and all("\n" not in event["message"] and "start =" in event["advice"] for event in told)
    prompts = list((raises / ".contexer").rglob("prompt.md"))  # contexer.toml is closed to the coding agent
    assert prompts and not any("start =" in prompt.read_text(encoding="utf-8") for prompt in prompts)
    assert _plain(_invoke("run", raises).output).count('server.py {port}"') == 1  # once, however often the start is tried


# -- which lines are shown (what they hide, and which of them name the cause: test_last_words.py) --------------


def test_only_what_the_program_itself_printed_is_shown(tmp_path: Path) -> None:
    """A log also holds the commands Contexer started, and an install that ran before. A line of the app may begin like one."""
    python = [sys.executable, "-c"]
    says = "import sys; print('$ hint: export DB=1'); print('no such table'); sys.exit(1)"
    for code, printed in ((says, "$ hint: export DB=1\nno such table"), ("import sys; sys.exit(1)", "")):
        plan = StartPlan([*python, code], "npm run dev", 5199, tmp_path, install_argv=[*python, "print('added 3 packages')"])
        with pytest.raises(DevServerError) as failed:
            DevServer(plan).start()
        assert failed.value.printed == printed and "added 3 packages" in failed.value.log_tail


def test_an_install_that_failed_shows_what_it_said(tmp_path: Path) -> None:
    plan = StartPlan([sys.executable, "-c", "print('never')"], "x", 5199, tmp_path, install_argv=[sys.executable, "-c", "print('no disk space'); exit(1)"])
    with pytest.raises(DevServerError) as failed:
        DevServer(plan)._install()
    assert failed.value.printed == "no disk space"


def test_a_progress_bar_is_its_lines_and_no_carriage_return() -> None:
    out = io.StringIO()
    say_why(Console(file=out, width=80), None, "10%\r100%\rno space left\x1b[2K\u202e")
    assert "\r" not in out.getvalue() and "\x1b" not in out.getvalue() and "\u202e" not in out.getvalue()
    assert "no space left" in out.getvalue()


def test_a_log_that_was_shown_is_not_shown_again_at_the_next_attempt() -> None:
    """The app of a run is started again at every attempt, and before the first one more than once."""
    out = io.StringIO()
    view = RunView(Console(file=out, width=120))
    for _ in range(2):
        view.handle(RunEvent("app", "The app did not start: `x` exited with code 1", log="no such table: users"))
    view.handle(RunEvent("app", "The app did not start: `x` exited with code 1", log="no such table: orders"))
    said = out.getvalue()
    assert said.count("no such table: users") == 1 and said.count("no such table: orders") == 1
    assert said.count("did not start") == 3
