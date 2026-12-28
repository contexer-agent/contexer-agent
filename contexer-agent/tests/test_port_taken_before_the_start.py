"""The port Contexer picked for the app can be taken before the app is started on it (#504).

It is picked when the start is planned, and the install and the services come first. The first start then failed, and in CI the
gate was red for a change that may be right. It is started once more on another port, and only when the port is what was wrong.
"""

import json
import re
import socket
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from contexer.appserver import AppStartError, open_app
from contexer.appserver import app as app_module
from contexer.appserver.detect import StartPlan, StartPlanError, plan_start
from contexer.appserver.devserver import DevServer
from contexer.config.project import AppSettings

# Listens on the port it is given, and says it once in `starts.txt`. As any server, it ends when the port is held.
SERVER = """
import http.server, os, sys
port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ["PORT"])
open("starts.txt", "a").write(f"{port}\\n")
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"the app")
    def log_message(self, *_): pass
class Server(http.server.HTTPServer):
    allow_reuse_address = False
Server(("127.0.0.1", port), Page).serve_forever()
"""


def _project(root: Path, server: str = SERVER) -> Path:
    root.mkdir()
    (root / "server.py").write_text(server, encoding="utf-8")
    return root


def _starts(project: Path) -> list[int]:
    said = project / "starts.txt"
    return [int(line) for line in said.read_text(encoding="utf-8").split()] if said.is_file() else []


def _command(rest: str = "") -> str:
    return f'"{sys.executable}" server.py{rest}'


@pytest.fixture
def holds():
    """Ports that another program has."""
    held: list[socket.socket] = []

    def hold(port: int, answers: bool = True) -> None:
        other = socket.socket()
        if sys.platform != "win32":  # there a port stays taken for a while by the connections that were closed on it
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        if answers:
            other.listen()
        held.append(other)

    yield hold
    for one in held:
        one.close()


def _taken_after_the_plan(monkeypatch: pytest.MonkeyPatch, hold, answers: bool = True, times: int = 1) -> list[int]:
    """Another program takes the planned port before the app is started, the first ``times`` times. The planned ports."""
    planned: list[int] = []

    def plan(project: Path, settings: AppSettings, **more: Any):
        made = plan_start(project, settings, **more)
        planned.append(made.port)
        if len(planned) <= times:
            hold(made.port, answers)
        return made

    monkeypatch.setattr(app_module, "plan_start", plan)
    monkeypatch.setattr("contexer.appserver.devserver._FREED_WITHIN", 0.3)
    return planned


@pytest.mark.parametrize("rest", ["", " {port}"])
def test_an_app_whose_picked_port_was_taken_comes_up_on_another(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds, rest: str) -> None:
    project, said = _project(tmp_path / "app"), list[str]()
    planned = _taken_after_the_plan(monkeypatch, holds)

    with open_app(project, settings=AppSettings(start=_command(rest)), on_status=said.append) as app:
        assert httpx.get(app.url).text == "the app"
        first, second = planned
        assert app.url == f"http://127.0.0.1:{second}/" and first != second
        assert not rest or app.command.endswith(f" {second}")

    (line,) = [one for one in said if str(first) in one]
    assert str(second) in line and "in use" in line
    assert _starts(project) == [second]


def test_a_port_that_is_only_held_and_does_not_answer_is_noticed_by_what_the_app_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds) -> None:
    """On Linux it can be the near end of a connection of another program: nobody listens there, and the app cannot either."""
    project = _project(tmp_path / "app")
    planned = _taken_after_the_plan(monkeypatch, holds, answers=False)

    with open_app(project, settings=AppSettings(start=_command())) as app:
        assert httpx.get(app.url).text == "the app"

    # macOS does not refuse a connection to such a port, it says nothing. That counts as held (#432), so there the app is not even
    # started on it.
    assert len(planned) == 2
    assert _starts(project) == (planned[1:] if sys.platform == "darwin" else planned)


@pytest.mark.parametrize("pinned", ["setting", "command", "script"])
def test_a_port_the_project_chose_is_not_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds, pinned: str) -> None:
    port = plan_start(_project(tmp_path / "other"), AppSettings(start="x")).port
    project = _project(tmp_path / "app")
    if pinned == "script":
        (project / "package.json").write_text(json.dumps({"scripts": {"dev": f"python server.py --port {port}"}}), encoding="utf-8")
        (project / "node_modules" / ".bin").mkdir(parents=True)
    settings = {
        "setting": AppSettings(start=_command(), port=port),
        "command": AppSettings(start=_command(f" {port}"), port=port),
        "script": AppSettings(),
    }[pinned]
    planned = _taken_after_the_plan(monkeypatch, holds)

    with pytest.raises(AppStartError, match=re.escape(f"port {port} is already in use")), open_app(project, settings=settings):
        pass

    assert planned == [port] and _starts(project) == []


def test_an_app_that_ends_for_a_reason_of_its_own_is_started_once(tmp_path: Path) -> None:
    project = _project(tmp_path / "app", 'open("starts.txt", "a").write("1\\n")\nraise SystemExit("DATABASE_URL is not set")\n')

    with pytest.raises(AppStartError, match="exited with code 1") as info, open_app(project, settings=AppSettings(start=_command())):
        pass

    assert "DATABASE_URL is not set" in info.value.log_tail and _starts(project) == [1]


def test_an_app_whose_own_second_port_is_taken_is_started_twice_at_most(tmp_path: Path) -> None:
    """The log says that an address is in use, and it is one Contexer does not choose: another port for the app changes nothing."""
    project = _project(tmp_path / "app", 'open("starts.txt", "a").write("1\\n")\nraise SystemExit("Error: listen EADDRINUSE: address already in use")\n')

    with pytest.raises(AppStartError, match="exited with code 1") as info, open_app(project, settings=AppSettings(start=_command())):
        pass

    assert "EADDRINUSE" in info.value.log_tail and "tried twice" in str(info.value) and _starts(project) == [1, 1]


@pytest.mark.parametrize(
    "said",
    [
        "listen EADDRINUSE: address already in use 127.0.0.1:4000",
        # What node prints of an error nobody caught: only its first line names the port.
        "Error: listen EADDRINUSE: address already in use :::4000\\n  code: 'EADDRINUSE',\\n  errno: -98,\\n  port: 4000",
    ],
)
def test_a_log_that_names_another_port_as_taken_starts_nothing_again(tmp_path: Path, said: str) -> None:
    project = _project(tmp_path / "app", f'open("starts.txt", "a").write("1\\n")\nraise SystemExit("{said}")\n')

    with pytest.raises(AppStartError, match="exited with code 1"), open_app(project, settings=AppSettings(start=_command())):
        pass

    assert _starts(project) == [1]


@pytest.mark.parametrize(
    "line",
    [
        "Error: listen EADDRINUSE: address already in use 127.0.0.1:{port}",
        "Error: listen EADDRINUSE: address already in use :::{port}",
        "12:30:45,123 error: Error: Port {port} is already in use",
        " ⨯ Failed to start server: Port {port} is in use by another program",
        "OSError: [Errno 98] Address already in use",
        "ERROR:    [Errno 98] error while attempting to bind on address ('127.0.0.1', {port}): address already in use",
        "OSError: [WinError 10048] Only one usage of each socket address (protocol/network address/port) is normally permitted",
        "listen tcp 127.0.0.1:{port}: bind: address already in use",
        "Error: That port is already in use.",
        "Something is already running on port {port}.",
        "Bind for 127.0.0.1:{port} failed: port is already allocated",
        "[0] Error: listen EADDRINUSE: address already in use :::{port}\n[0]   code: 'EADDRINUSE',",
    ],
)
def test_how_servers_say_that_their_port_is_taken(tmp_path: Path, line: str) -> None:
    server = DevServer(StartPlan(argv=[], display="start", port=51234, cwd=tmp_path))
    server._record_command("install")
    server._record("port 51234 is in use")
    server._record_command("start")
    server._record("ready soon")
    assert not server._says_its_port_is_taken()  # what the install printed is not the app's

    for text in [*line.format(port=51234).splitlines(), "$ start"]:  # a line of the app that looks like a command begins no new start
        server._record(text)
    assert server._says_its_port_is_taken()


def test_the_log_of_this_start_is_found_also_when_the_command_holds_a_secret(tmp_path: Path) -> None:
    server = DevServer(StartPlan(argv=[], display="start --token zebra-quartz-81", port=51234, cwd=tmp_path), secrets=["zebra-quartz-81"])
    server._record_command("install")
    server._record("port 51234 is in use")
    server._record_command("start --token zebra-quartz-81")
    server._record("DATABASE_URL is not set")
    assert "zebra" not in server.log_tail() and not server._says_its_port_is_taken()


def test_an_address_an_earlier_start_printed_is_not_the_apps(tmp_path: Path) -> None:
    """After the second try the first one's port has another program, and where the system cannot say whose a port is, it was followed."""
    server = DevServer(StartPlan(argv=[], display="start", port=51234, cwd=tmp_path))
    for port in (50001, 50002):
        server._record_command("start")
        server._record(f"ready on http://127.0.0.1:{port}")
    assert server._announced_ports() == [50002]


def test_a_second_plan_that_cannot_be_made_leaves_the_error_of_the_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds) -> None:
    project = _project(tmp_path / "app")
    planned = _taken_after_the_plan(monkeypatch, holds)
    first = app_module.plan_start

    def plan(project: Path, settings: AppSettings, **more: Any) -> StartPlan:
        if planned:
            raise StartPlanError("Unreadable package.json")
        return first(project, settings, **more)

    monkeypatch.setattr(app_module, "plan_start", plan)
    with pytest.raises(AppStartError, match="port .* is already in use"), open_app(project, settings=AppSettings(start=_command())):
        pass


def test_a_second_port_that_is_taken_too_ends_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds) -> None:
    project = _project(tmp_path / "app")
    planned = _taken_after_the_plan(monkeypatch, holds, times=9)

    with pytest.raises(AppStartError) as info, open_app(project, settings=AppSettings(start=_command())):
        pass

    assert len(planned) == 2 and str(planned[1]) in str(info.value)


def test_a_restart_keeps_the_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holds) -> None:
    """The checks of a run are about one address, and the agent was told it: only the first start may choose."""
    # Not on Windows, where two programs can then have one port. Elsewhere the connections that this server closed keep the port
    # for a minute after it has stopped, unless it allows that.
    project = _project(tmp_path / "app", SERVER.replace("allow_reuse_address = False", "allow_reuse_address = os.name != 'nt'"))
    monkeypatch.setattr("contexer.appserver.devserver._FREED_WITHIN", 0.3)

    with open_app(project, settings=AppSettings(start=_command())) as app:
        port = int(app.url.rsplit(":", 1)[1].strip("/"))
        app.stop()
        holds(port)
        with pytest.raises(Exception, match=f"port {port} is already in use"):
            app.restart()

    assert _starts(project) == [port]
