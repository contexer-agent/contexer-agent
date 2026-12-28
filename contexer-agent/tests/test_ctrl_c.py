"""Ctrl+C in a command that opens the app and a browser: "Stopped", exit code 130, and nothing of theirs goes on (#539).

`contexer verify` ended in a traceback, "ValueError: I/O operation on closed pipe". The presses here are real signals, in
this process and, at the end of the file, in a `contexer` of its own on a console of its own.
"""

from __future__ import annotations

import asyncio
import gc
import io
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

import contexer
from contexer import procutil
from contexer.cli import app as cli
from contexer.cli import gate_cli
from contexer.cli.ctrl_c import ends_at_ctrl_c
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.demo import create_demo_project
from tests.fakes import AgentScript

# Never answers. It has a child of its own, as `npm run dev` has, and says who both are.
NEVER_READY = """\
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
open("pids.new", "w").write(f"{os.getpid()} {child.pid}")
os.replace("pids.new", "pids")
time.sleep(600)
"""
# Its one check waits for a text that never comes, as long as a check may: the press falls into that.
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
COMMANDS = {
    "verify": ["verify", "--all"],
    "replay": ["replay"],
    "test": ["test", "The page says hello"],
    "look": ["look"],
    "deslop": ["deslop", "--dry-run"],
    "contract draft": ["contract", "draft", "The page says hello"],
    "doctor --start": ["doctor", "--start"],
}


@pytest.fixture(autouse=True)
def nothing_of_a_stop_is_left_behind(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A command that is stopped quiets asyncio, as the process ends then; and a press that comes too late must not end pytest."""
    monkeypatch.setattr(sys, "unraisablehook", sys.unraisablehook)
    monkeypatch.setattr(logging.getLogger("asyncio"), "level", logging.getLogger("asyncio").level)
    before = signal.getsignal(signal.SIGINT)
    yield
    assert signal.getsignal(signal.SIGINT) is before and not procutil.STOPPING.is_set()


@pytest.fixture(autouse=True)
def no_model_is_asked(monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    monkeypatch.setattr("contexer.cli.test_cli.build_model", lambda *_a, **_k: AgentScript())
    drafted = json.dumps({"summary": "hello", "acceptance_criteria": CONTRACT["criteria"]})
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: fake_llm(drafted))


def _approve(folder: Path) -> Path:
    store = ContractStore(folder)
    store.save(Contract.model_validate(CONTRACT))
    store.approve("home", by="test")
    return folder


@pytest.fixture
def never_ready(tmp_path: Path) -> Path:
    project = tmp_path / "app"
    project.mkdir()
    (project / "server.py").write_text(NEVER_READY, encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\n", encoding="utf-8")
    return _approve(project)


@pytest.fixture
def page(tmp_path: Path) -> Path:
    project = tmp_path / "page"
    project.mkdir()
    (project / "index.html").write_text("<!doctype html><title>t</title><h1>a page</h1>", encoding="utf-8")
    return _approve(project)


def _is_running(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=60).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open(f"/proc/{pid}/stat", encoding="utf-8") if sys.platform == "linux" else io.StringIO("x) S") as stat:
        return stat.read().rsplit(")", 1)[1].split()[0] != "Z"


def _wait(what: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.1)
    return what()


def _press_when(ready: Callable[[], bool]) -> threading.Thread:
    def press() -> None:
        if _wait(ready, 90):
            signal.raise_signal(signal.SIGINT)

    thread = threading.Thread(target=press, daemon=True)
    thread.start()
    return thread


def _stopped(result: Any, project: Path) -> str:
    assert result.exit_code == 130, result.output
    said = " ".join(result.output.split())
    assert said.count("Stopped.") == 1 and "Traceback" not in said, result.output
    assert isinstance(result.exception, SystemExit)
    runs = project / ".contexer" / "runs"
    for run in runs.iterdir() if runs.is_dir() else ():
        assert run.name in said and not (run / "result.json").exists()  # what is left is named, and it holds no verdict
    return said


@pytest.mark.parametrize("command", COMMANDS)
def test_a_press_while_the_app_starts_ends_the_command_and_the_app(command: str, never_ready: Path) -> None:
    pids = never_ready / "pids"
    press = _press_when(pids.is_file)
    began = time.monotonic()

    result = CliRunner().invoke(cli, [*COMMANDS[command], "--dir", str(never_ready)], env={"COLUMNS": "300"})

    press.join(1)
    _stopped(result, never_ready)
    assert time.monotonic() - began < 100  # it did not wait until [app] ready_timeout, 120 seconds
    for pid in map(int, pids.read_text().split()):
        assert _wait(lambda pid=pid: not _is_running(pid), 10), f"process {pid} of the app still runs"


@pytest.fixture
def browsers(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every Chromium that is opened."""
    from playwright.async_api import BrowserType

    opened: list[Any] = []
    launch = BrowserType.launch

    async def spy(self: Any, **options: Any) -> Any:
        opened.append(await launch(self, **options))
        return opened[-1]

    monkeypatch.setattr(BrowserType, "launch", spy)
    return opened


@pytest.fixture
def pressed_at_the_first_check(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Ctrl+C a moment after the first check has begun."""
    from contexer.verification.runner import CheckRunner

    pressed: list[float] = []
    run = CheckRunner.run

    async def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        if not pressed:
            pressed.append(time.monotonic())
            asyncio.get_running_loop().call_later(0.2, signal.raise_signal, signal.SIGINT)
        return await run(self, *args, **kwargs)

    monkeypatch.setattr(CheckRunner, "run", spy)
    return pressed


@pytest.mark.parametrize("command", ["verify", "replay", "contract draft"])
def test_a_press_while_a_check_is_replayed_closes_the_browser(
    command: str, page: Path, browsers: list[Any], pressed_at_the_first_check: list[float]
) -> None:
    result = CliRunner().invoke(cli, [*COMMANDS[command], "--dir", str(page)], env={"COLUMNS": "300"})
    said = _stopped(result, page)
    assert pressed_at_the_first_check and browsers and not any(browser.is_connected() for browser in browsers)
    assert "PASS" not in said and "FAIL" not in said
    assert [contract.id for contract in ContractStore(page).list()] == ["home"]  # no draft that nobody saw to its end


@pytest.mark.parametrize("fix", [False, True])
def test_a_press_in_the_demo_says_where_the_demo_is(tmp_path: Path, browsers: list[Any], pressed_at_the_first_check: list[float], fix: bool) -> None:
    project = tmp_path / "demo"
    result = CliRunner().invoke(cli, ["demo", *(["--fix"] if fix else []), "--dir", str(project)], env={"COLUMNS": "300"})
    said = _stopped(result, project)
    assert f"The demo is in {project}" in said and not any(browser.is_connected() for browser in browsers)


def test_a_press_in_the_repair_loop_of_the_demo_stops_it_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browsers: list[Any]) -> None:
    from contexer.agents import ScriptedAgent

    async def pressed(self: Any, *args: Any, **kwargs: Any) -> Any:
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(60)

    turn = "run_turn"
    monkeypatch.setattr(ScriptedAgent, turn, pressed)
    result = CliRunner().invoke(cli, ["demo", "--fix", "--dir", str(tmp_path / "demo")], env={"COLUMNS": "300"})
    assert result.exit_code == 130 and result.output.count("Stopped.") == 1, result.output
    assert not any(browser.is_connected() for browser in browsers)


def test_json_has_nothing_of_it_on_stdout(page: Path, pressed_at_the_first_check: list[float]) -> None:
    result = CliRunner().invoke(cli, ["verify", "--all", "--json", "--dir", str(page)])
    assert result.exit_code == 130 and result.stdout == "" and "Stopped." in result.stderr


# -- what the guard lets through ------------------------------------------------------------------------------


def _guarded(tmp_path: Path, work: Callable[[Any], Any]) -> str:
    out = io.StringIO()
    with ends_at_ctrl_c(Console(file=out, width=200), tmp_path) as stop:
        work(stop)
    return out.getvalue()


@pytest.mark.parametrize("error", [ValueError("a real one"), asyncio.CancelledError(), typer.Exit(3), SystemExit(1)])
def test_an_error_nobody_pressed_for_goes_through(tmp_path: Path, error: BaseException) -> None:
    async def fails() -> None:
        raise error

    for work in (lambda stop: stop.run(fails()), lambda _stop: (_ for _ in ()).throw(error)):
        with pytest.raises(type(error)) as raised:
            _guarded(tmp_path, work)
        assert raised.value is error


def test_an_error_after_the_press_is_said_beside_it(tmp_path: Path) -> None:
    async def fails() -> None:
        signal.raise_signal(signal.SIGINT)
        try:
            await asyncio.sleep(60)
        finally:
            raise ValueError("the disk is full\nand more")

    out = io.StringIO()
    with pytest.raises(typer.Exit) as ended, ends_at_ctrl_c(Console(file=out, width=200), tmp_path) as stop:
        stop.run(fails())
    assert ended.value.exit_code == 130 and "Stopped." in out.getvalue()
    assert "ValueError: the disk is full" in out.getvalue() and "and more" not in out.getvalue()


def test_what_ended_all_the_same_is_no_result(tmp_path: Path) -> None:
    """The press reaches the browser too: a check can fail of it before the command is cancelled."""

    async def swallows() -> str:
        signal.raise_signal(signal.SIGINT)
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            pass
        return "a verdict"

    with pytest.raises(typer.Exit) as ended, ends_at_ctrl_c(Console(file=io.StringIO()), tmp_path) as stop:
        pytest.fail(stop.run(swallows()))
    assert ended.value.exit_code == 130


def test_a_second_press_does_not_wait_for_what_does_not_end(tmp_path: Path) -> None:
    async def hangs() -> None:
        signal.raise_signal(signal.SIGINT)
        try:
            await asyncio.sleep(60)
        finally:
            signal.raise_signal(signal.SIGINT)
            time.sleep(60)

    began = time.monotonic()
    with pytest.raises(typer.Exit) as ended, ends_at_ctrl_c(Console(file=io.StringIO()), tmp_path) as stop:
        stop.run(hangs())
    assert ended.value.exit_code == 130 and time.monotonic() - began < 30


def test_what_complains_after_the_press_is_not_heard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Playwright's futures and pipes are thrown away as the program ends, and each says so in a traceback of its own."""
    heard: list[Any] = []
    monkeypatch.setattr(sys, "unraisablehook", heard.append)
    left: list[Any] = []

    class Pipe:
        def __del__(self) -> None:
            raise ValueError("I/O operation on closed pipe")

    async def is_stopped() -> None:
        failed = asyncio.get_running_loop().create_future()
        failed.set_exception(ValueError("Target closed"))
        left.extend([failed, Pipe()])
        raise KeyboardInterrupt

    with pytest.raises(typer.Exit), ends_at_ctrl_c(Console(file=io.StringIO()), tmp_path) as stop:
        stop.run(is_stopped())
    left.clear()
    gc.collect()
    assert not heard and not [record for record in caplog.records if record.name == "asyncio"]


@pytest.mark.parametrize("command", ["look", "deslop"])
def test_a_press_while_pages_are_measured_ends_it_where_it_waits(command: str, page: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not in the middle of a line: what runs is cancelled at its next wait, and closes what it opened."""
    seen: list[str] = []

    async def measures(*_a: Any, **_k: Any) -> None:
        signal.raise_signal(signal.SIGINT)
        seen.append("goes on")
        try:
            await asyncio.sleep(60)
        finally:
            seen.append("closes")

    monkeypatch.setattr(f"contexer.cli.{command}_cli._measure", measures)
    result = CliRunner().invoke(cli, [*COMMANDS[command], "--dir", str(page)], env={"COLUMNS": "300"})
    _stopped(result, page)
    assert seen == ["goes on", "closes"]


def test_a_press_at_a_question_leaves_the_question(tmp_path: Path) -> None:
    """`contexer test` asks what a goal means while its loop waits: a cancelled task alone would leave the question there."""
    from contexer.cli.test_cli import ask_user

    def presses(*_a: Any, **_k: Any) -> str:
        signal.raise_signal(signal.SIGINT)
        time.sleep(0.1)
        pytest.fail("the question goes on")

    async def asks() -> None:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("typer.prompt", presses)
            ask_user("Which one?")

    out = io.StringIO()
    with pytest.raises(typer.Exit) as ended, ends_at_ctrl_c(Console(file=out), tmp_path) as stop:
        stop.run(asks())
    assert ended.value.exit_code == 130 and "Stopped." in out.getvalue()


def test_a_saved_intent_is_named_as_left_on_disk(tmp_path: Path) -> None:
    """`contexer test` writes the goal it understood before it opens the app."""

    async def writes_and_is_stopped() -> None:
        folder = tmp_path / ".contexer" / "intent"
        folder.mkdir(parents=True)
        (folder / "add-tasks.md").write_text("# Add tasks", encoding="utf-8")
        raise KeyboardInterrupt

    out = io.StringIO()
    with pytest.raises(typer.Exit), ends_at_ctrl_c(Console(file=out, width=300), tmp_path) as stop:
        stop.run(writes_and_is_stopped())
    assert "Left on disk:" in out.getvalue() and "add-tasks.md" in out.getvalue()


def test_an_ignored_ctrl_c_stays_ignored(tmp_path: Path) -> None:
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with ends_at_ctrl_c(Console(file=io.StringIO()), tmp_path) as stop:

            async def works() -> int:
                signal.raise_signal(signal.SIGINT)
                await asyncio.sleep(0)
                return 1

            assert stop.run(works()) == 1
    finally:
        signal.signal(signal.SIGINT, before)


def test_the_persons_own_app_is_not_said_to_be_closed(tmp_path: Path) -> None:
    out = io.StringIO()
    with pytest.raises(typer.Exit), ends_at_ctrl_c(Console(file=out), tmp_path, "http://127.0.0.1:9") as stop:
        raise KeyboardInterrupt
    assert stop.pressed is False and "The browser was closed." in out.getvalue() and "app" not in out.getvalue()


# -- a real press, in a `contexer` of its own -------------------------------------------------------------------

# On Windows a press goes to every process of a console, so the command gets a console that is its own.
_ON_A_CONSOLE = r"""
import ctypes, json, subprocess, sys, time
from pathlib import Path

project, report, ready = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
kernel32 = ctypes.windll.kernel32
kernel32.SetConsoleCtrlHandler(None, 0)  # a terminal starts a program with Ctrl+C on
command = subprocess.Popen([sys.executable, "-m", "contexer", *sys.argv[4:]], cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
end = time.monotonic() + 90
while not ready.exists() and command.poll() is None and time.monotonic() < end:
    time.sleep(0.1)
time.sleep(1)
kernel32.SetConsoleCtrlHandler(None, 1)  # this script goes on; what it started has Ctrl+C on already
pressed = kernel32.GenerateConsoleCtrlEvent(0, 0)
try:
    said = command.communicate(timeout=90)[0]
except subprocess.TimeoutExpired:
    command.kill()
    said = b"it did not end: " + command.communicate()[0]
report.write_text(json.dumps({"exit": command.returncode, "said": said.decode("utf-8", "replace"), "pressed": pressed}), encoding="utf-8")
"""


def _press_for_real(tmp_path: Path, project: Path, ready: Path, *args: str) -> tuple[int, str]:
    env = {**os.environ, "PYTHONPATH": str(Path(contexer.__file__).resolve().parents[1]), "PYTHONIOENCODING": "utf-8", "COLUMNS": "300"}
    if sys.platform != "win32":
        command = subprocess.Popen(
            [sys.executable, "-m", "contexer", *args], cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
        )
        assert _wait(lambda: ready.exists() or command.poll() is not None, 90)
        time.sleep(1)
        os.killpg(command.pid, signal.SIGINT)  # as a terminal does it: to all of the foreground group
        return command.wait(90), (command.stdout.read() if command.stdout else b"").decode("utf-8", "replace")
    script, report, errors = tmp_path / "console.py", tmp_path / "report.json", tmp_path / "console.err"
    script.write_text(_ON_A_CONSOLE, encoding="utf-8")
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # hidden
    with errors.open("w", encoding="utf-8") as out:
        subprocess.run(
            [sys.executable, str(script), str(project), str(report), str(ready), *args],
            creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, timeout=240,
        )  # fmt: skip
    assert report.is_file(), errors.read_text(encoding="utf-8")[-1500:]
    seen = json.loads(report.read_text(encoding="utf-8"))
    if not seen["pressed"]:
        pytest.skip("this machine gave the child no console to press Ctrl+C on")
    return seen["exit"], seen["said"]


def test_a_real_press_while_the_app_starts(tmp_path: Path, never_ready: Path) -> None:
    code, said = _press_for_real(tmp_path, never_ready, never_ready / "pids", "verify", "--all")
    assert code == 130 and said.count("Stopped.") == 1, said
    assert "Traceback" not in said and "Error" not in said and "Exception ignored" not in said, said
    for pid in map(int, (never_ready / "pids").read_text().split()):
        assert _wait(lambda pid=pid: not _is_running(pid), 10), f"process {pid} of the app still runs"


def test_a_real_press_while_a_check_is_replayed(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    """The app says when the browser has asked for its page: the check waits for its text from then on."""
    if request.config.getoption("--no-browser"):
        pytest.skip("needs a browser, which a child process starts, out of the option's reach")
    project = tmp_path / "app"
    project.mkdir()
    (project / "server.py").write_text(
        "import http.server, sys\n"
        "class Page(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        if 'Chrome' in self.headers.get('User-Agent', ''): open('asked', 'w').close()\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'<h1>a page</h1>')\n"
        "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), Page).serve_forever()\n",
        encoding="utf-8",
    )
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\n", encoding="utf-8")
    code, said = _press_for_real(tmp_path, _approve(project), project / "asked", "verify", "--all")
    assert code == 130 and said.count("Stopped.") == 1, said
    assert "Traceback" not in said and "Error" not in said and "Exception ignored" not in said, said


def test_the_demo_project_is_whole_after_a_press(tmp_path: Path, pressed_at_the_first_check: list[float]) -> None:
    project = create_demo_project(tmp_path / "demo")
    before = {path.name: path.read_bytes() for path in project.iterdir() if path.is_file()}
    CliRunner().invoke(cli, ["verify", "--all", "--dir", str(project)])
    assert {path.name: path.read_bytes() for path in project.iterdir() if path.is_file()} == before
