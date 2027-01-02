"""A service that goes on after its command was stopped, and a port nobody can free (a review of the fix of #341).

`[[app.services]] start = "docker compose up db"`: ending the command's process tree ends the client only, and the
container keeps the port. A run restarts what it started before each attempt on changed files, so every attempt ended
"App did not start: port already in use": three paid turns, and then the right change was put back.

A thread of the test stands in for Docker. `compose.py` asks it for a port and stays in the foreground as the client
does; the port is served outside of the client's process tree, by what was read when it was opened, until the test
ends. The rest is as in `tests/test_stale_server.py`: a real app and real restarts, asked over HTTP with no browser.
"""

from __future__ import annotations

import http.server
import socket
import socketserver
import subprocess
import sys
import threading
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from contexer.agents import ScriptedAgent
from contexer.appserver import ServiceStartError, devserver, open_app
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import DevServer, DevServerError, port_in_use
from contexer.appserver.services import Service, StartedServices
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.graph.facts import kept_services_line
from contexer.verification.checks import CheckResult
from tests.test_stale_server import NEW, _HttpRunner, _no_page, _project, _run  # noqa: F401  (a fixture and helpers)

pytestmark = pytest.mark.anyio

CLIENT = """
import sys, time, urllib.parse, urllib.request
control, port, folder = sys.argv[1:]
urllib.request.urlopen(f"http://127.0.0.1:{control}/{port}?{urllib.parse.quote(folder)}").read()
print("attached", flush=True)
time.sleep(3600)
"""


class _Quick(http.server.ThreadingHTTPServer):
    def server_bind(self) -> None:  # without looking the machine's own name up, which is slow on a macOS runner
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _Docker:
    """Opens a port when a client asks for it, and keeps it whatever becomes of the client."""

    def __init__(self) -> None:
        self.asked: list[int] = []
        self.health: list[int] = []  # the next answers of `/health`; 200 when none is left
        self._up: dict[int, _Quick] = {}
        self._control = self._listen(0, self._client_asks)

    def _listen(self, port: int, answer: Any) -> _Quick:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                status, body = answer(self.path)
                self.send_response(status)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                return

        server = _Quick(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def _client_asks(self, path: str) -> tuple[int, bytes]:
        port, _, folder = path.strip("/").partition("?")
        self.asked.append(int(port))
        if int(port) not in self._up:
            self.up(int(port), Path(urllib.parse.unquote(folder)))
        return 200, b""

    def up(self, port: int, folder: Path) -> None:
        texts = {f"/{file.stem}": file.read_bytes() for file in folder.glob("*.txt")}  # as an image holds them

        def answer(path: str) -> tuple[int, bytes]:
            status = self.health.pop(0) if path == "/health" and self.health else 200
            return status, texts.get(path, b"home")

        self._up[port] = self._listen(port, answer)

    def down(self, *ports: int) -> None:
        for port in ports or tuple(self._up):
            server = self._up.pop(port)
            server.shutdown()
            server.server_close()

    def close(self) -> None:
        self.down()
        self._control.shutdown()
        self._control.server_close()

    def command(self, project: Path) -> str:
        """The start command of a container that serves the texts of the project, as contexer.toml holds it."""
        (project / "compose.py").write_text(CLIENT, encoding="utf-8")
        return f"'\"{sys.executable}\" compose.py {self._control.server_address[1]} {{port}} \"{project.as_posix()}\"'"


@pytest.fixture
def docker() -> Iterator[_Docker]:
    daemon = _Docker()
    try:
        yield daemon
    finally:
        daemon.close()


def _with_db(root: Path, docker: _Docker, more: str = "") -> tuple[Path, int, tuple[Any, Any]]:
    """The app of ``tests/test_stale_server.py`` with a database in a container, and the port of that."""
    port = free_port()
    project, new, earlier = _project(root)
    with (project / "contexer.toml").open("a", encoding="utf-8") as config:
        config.write(f'\n[[app.services]]\nname = "db"\nstart = {docker.command(project)}\nport = {port}\n{more.replace("PORT", str(port))}')
    return project, port, (new, earlier)


def _and_a_worker(project: Path) -> int:
    """A second service, a process like any other: ending its tree ends it."""
    port = free_port()
    with (project / "contexer.toml").open("a", encoding="utf-8") as config:
        config.write(f"\n[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" server.py {{port}}'\nport = {port}\n")
    return port


def _in_a_container(root: Path, docker: _Docker, more: str = "") -> tuple[Path, tuple[Any, Any]]:
    """The same app, started by a command that leaves it running."""
    project, new, earlier = _project(root)
    (project / "contexer.toml").write_text(f"[app]\nstart = {docker.command(project)}\nready_timeout = 30\n{more}", encoding="utf-8")
    (root / "starts.log").touch()  # the container writes none
    return project, (new, earlier)


def _kept_said(said: list[str]) -> list[str]:
    return [m for m in said if '"db"' in m and "keeps using it" in m]


# -- a service that outlives its command ---------------------------------------------------------------------------------


async def test_a_right_change_passes_in_one_turn_beside_a_service_that_outlives_its_command(tmp_path: Path, docker: _Docker) -> None:
    project, port, contracts = _with_db(tmp_path, docker)
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "2"}, {"notes.txt": "3"}], rounds=2)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert len(ran.agent.prompts) == 1 and ran.starts == 2 and docker.asked == [port]
    [said] = _kept_said(ran.said)
    assert str(port) in said and "from before the change" in said
    # A worker kept this way may run the old code: the result says so, and run.json holds it.
    [caveat] = ran.outcome.caveats
    assert '"db"' in caveat and "from before the change" in caveat and caveat in ran.outcome.reason
    assert ran.outcome.attempts[0].kept_services == ["db"]
    # Nothing is ended by its port, and the end of the run says what is left.
    assert port_in_use(port) and f'"db" still runs on port {port}' in ran.said[-1]


async def test_a_service_that_was_kept_is_said_once_and_is_not_taken_for_one_that_crashed(tmp_path: Path, docker: _Docker) -> None:
    project, port, contracts = _with_db(tmp_path, docker)
    turns: list[dict[str, str | None]] = [{"greets.txt": "wrong"}, {}, {"greets.txt": "worse"}]
    ran = await _run(project, contracts, turns, rounds=2)

    assert len(ran.outcome.attempts) >= 2 and ran.outcome.attempts[1].changed_files == []  # no restart: a look at what runs
    assert len(_kept_said(ran.said)) == 1 and not [m for m in ran.said if "is not running" in m]
    assert [a.kept_services for a in ran.outcome.attempts] == [["db"]] * len(ran.outcome.attempts)
    assert docker.asked == [port]
    assert ran.outcome.terminal != "succeeded" and "from before the change" in ran.outcome.reason  # said of a failure too


async def test_a_service_is_kept_also_when_the_app_could_not_start_before_the_first_turn(tmp_path: Path, docker: _Docker) -> None:
    """Then the app and its services are opened a second time in the run, and it is still the run's own container."""
    project, port, contracts = _with_db(tmp_path, docker)
    (project / "wont-start.txt").write_text("x", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "new", "wont-start.txt": None}], rounds=0)

    assert ran.outcome.attempts and ran.outcome.attempts[0].outcome == "pass", ran.outcome.reason
    assert docker.asked == [port] and len(_kept_said(ran.said)) == 1


async def test_a_strangers_program_on_the_port_of_a_service_is_refused_at_the_first_start(tmp_path: Path, docker: _Docker) -> None:
    project, port, contracts = _with_db(tmp_path, docker)
    docker.up(port, project)
    (tmp_path / "starts.log").touch()
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and f"port {port} is already in use" in ran.outcome.reason
    assert ran.agent.prompts == [] and docker.asked == [] and ran.starts == 0


def test_of_several_services_the_ones_that_ended_run_the_new_code(tmp_path: Path, docker: _Docker) -> None:
    project, db, _ = _with_db(tmp_path, docker)
    worker = _and_a_worker(project)
    with open_app(project) as app:
        (project / "greets.txt").write_text("new", encoding="utf-8")
        app.restart()
        assert httpx.get(f"http://127.0.0.1:{worker}/greets").text == "new" == httpx.get(f"{app.url}greets").text
        assert httpx.get(f"http://127.0.0.1:{db}/greets").text == "old" and app.kept_services == ["db"]

        # The person stops the container: the service is started as any that ended.
        docker.down(db)
        app.ensure_running()
        assert httpx.get(f"http://127.0.0.1:{db}/greets").text == "new" and app.kept_services == [] and docker.asked == [db, db]
    assert not port_in_use(worker) and port_in_use(db)


def test_a_kept_service_does_not_hide_that_the_others_were_stopped_for_an_install(
    tmp_path: Path, docker: _Docker, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _db, _ = _with_db(tmp_path, docker)
    worker = _and_a_worker(project)

    beside: list[bool] = []

    def broken(_self: DevServer) -> None:
        beside.append(port_in_use(worker))
        raise DevServerError("npm exited with code 1", quick=True)

    monkeypatch.setattr(DevServer, "install", broken)
    with open_app(project) as app:
        app.restart()
        assert app.kept_services == ["db"]
        app.needs_install = True
        app.restart()
        assert httpx.get(app.url).status_code == 200 and port_in_use(worker)  # the app runs without what failed
    assert beside == [True, False]  # beside the services, and once more without them


def test_a_kept_service_with_a_ready_url_has_to_answer_there(tmp_path: Path, docker: _Docker) -> None:
    project, port, _ = _with_db(tmp_path, docker, more='ready_url = "http://127.0.0.1:PORT/health"\nready_timeout = 60\n')
    with open_app(project) as app:
        docker.health = [503, 503]
        app.restart()
        assert docker.health == [] and app.kept_services == ["db"]

        docker.health = [503] * 100
        assert app.services is not None
        [db] = app.services.services
        db.settings = db.settings.model_copy(update={"ready_timeout": 1.0})  # only now: a busy computer needs seconds for one answer (#424)
        with pytest.raises(ServiceStartError, match="did not get ready") as info:
            app.restart()
        # A wait that ran out, and not a port nobody can free: it is not tried twice, and a repair may help.
        assert not info.value.quick and "already in use" not in str(info.value) and "left running" in str(info.value)
    assert port_in_use(port)


# -- a service that cannot be stopped (#391) ------------------------------------------------------------------------------


@pytest.fixture
def stuck(monkeypatch: pytest.MonkeyPatch) -> Iterator[set[str]]:
    """The names of services whose process does not end when it is stopped, as one that hangs in a driver does."""
    names: set[str] = set()
    asked: list[Service] = []
    stop = Service.stop

    def does_not_end(self: Service) -> None:
        if self.name in names and self.is_alive():
            asked.append(self)
            raise subprocess.TimeoutExpired(self.display, 5)
        stop(self)

    monkeypatch.setattr(Service, "stop", does_not_end)
    yield names
    for service in asked:
        stop(service)


def _not_stopped_said(said: list[str]) -> list[str]:
    return [m for m in said if '"worker"' in m and "could not be stopped" in m]


async def test_a_service_that_cannot_be_stopped_is_not_said_to_run_the_new_code(tmp_path: Path, stuck: set[str]) -> None:
    project, *contracts = _project(tmp_path)
    port = _and_a_worker(project)
    stuck.add("worker")
    ran = await _run(project, (contracts[0], contracts[1]), [{"greets.txt": "new"}], rounds=0)

    assert httpx.get(f"http://127.0.0.1:{port}/greets").text == "old"
    assert ran.outcome.attempts[0].kept_services == ["worker"]
    assert "could not be stopped" in kept_services_line(ran.outcome.attempts, None)  # it is no container
    [caveat] = ran.outcome.caveats
    assert '"worker" could not be started again' in caveat and "from before the change" in caveat and caveat in ran.outcome.reason
    [said, left] = _not_stopped_said(ran.said)
    assert "was not started again" in said and "from before the change" in said
    assert left == ran.said[-1] and f"port {port}" in left and "container" not in left


def test_a_service_that_ends_at_a_later_restart_is_started_again_and_not_named(tmp_path: Path, stuck: set[str]) -> None:
    project, *_ = _project(tmp_path)
    port = _and_a_worker(project)
    said: list[str] = []
    with open_app(project, on_status=said.append) as app:
        stuck.add("worker")
        (project / "greets.txt").write_text("new", encoding="utf-8")
        for _time in range(2):
            app.restart()
            assert app.kept_services == ["worker"] and httpx.get(f"http://127.0.0.1:{port}/greets").text == "old"
        assert len(_not_stopped_said(said)) == 1

        stuck.clear()
        said.clear()
        app.restart()
        assert app.kept_services == [] and httpx.get(f"http://127.0.0.1:{port}/greets").text == "new"
        assert [m for m in said if "worker" in m] == [f'Starting the service "worker" (`"{sys.executable}" server.py {port}`)']
    assert not port_in_use(port)


def test_a_service_that_was_not_stopped_has_to_answer(tmp_path: Path, stuck: set[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop that did not end it may have ended what it does: a check beside it would fail for that."""
    project, *_ = _project(tmp_path)
    _and_a_worker(project)
    with open_app(project) as app:
        stuck.add("worker")
        assert app.services is not None
        [worker] = app.services.services
        worker.settings = worker.settings.model_copy(update={"ready_timeout": 0.5})
        monkeypatch.setattr(Service, "_ready", lambda *_a: False)
        with pytest.raises(ServiceStartError, match='"worker".* did not get ready'):
            app.restart()


# -- a port that is slow to answer is not free (#432) -----------------------------------------------------------------------


@pytest.fixture
def slow(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """The ports of a program too busy to take a connection within a short look. Seen on a macOS runner."""
    ports: set[int] = set()

    def connect(address: tuple[str, int], timeout: float) -> socket.socket:
        if address[1] in ports and timeout < 1:
            raise TimeoutError("timed out")
        return socket.create_connection(address, timeout=timeout)

    monkeypatch.setattr(devserver, "socket", SimpleNamespace(create_connection=connect))
    return ports


def test_a_kept_service_that_is_slow_to_answer_is_not_started_beside_itself(tmp_path: Path, docker: _Docker, slow: set[int]) -> None:
    project, port, _ = _with_db(tmp_path, docker, more='ready_url = "http://127.0.0.1:PORT/health"\nready_timeout = 30\n')
    with open_app(project) as app:
        slow.add(port)
        app.restart()
        assert app.kept_services == ["db"] and docker.asked == [port]
        app.restart()
        assert app.kept_services == ["db"] and docker.asked == [port]


async def test_an_app_that_outlives_its_command_and_is_slow_to_answer_is_not_judged_by_its_old_code(tmp_path: Path, docker: _Docker, slow: set[int]) -> None:
    port = free_port()
    project, contracts = _in_a_container(tmp_path, docker, more=f"port = {port}\n")
    slow.add(port)
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "2"}, {"notes.txt": "3"}], rounds=2)

    assert "is already in use" in ran.outcome.reason and "from before the change" in ran.outcome.reason, ran.outcome.reason
    assert ran.outcome.terminal == "needs_human" and len(ran.agent.prompts) == 1 and docker.asked == [port]
    assert (project / "greets.txt").read_text(encoding="utf-8") == "new"


def test_a_free_port_is_free_at_the_first_look(slow: set[int]) -> None:
    port = free_port()
    assert not devserver.still_held(port)
    slow.add(port)  # as Windows has it: nobody is there, and nobody says so in time
    assert not devserver.still_held(port)


def test_a_system_that_cannot_say_who_listens_gives_a_slow_port_longer(docker: _Docker, slow: set[int], monkeypatch: pytest.MonkeyPatch) -> None:
    """macOS: a free port is refused at once there, so only a program that is busy is late."""
    monkeypatch.setattr(devserver, "listens_here", lambda _port: None)
    taken, free = free_port(), free_port()
    docker.up(taken, Path("."))
    slow |= {taken, free}
    assert devserver.port_taken(taken) and not devserver.port_in_use(taken)
    assert not devserver.port_taken(free)
    monkeypatch.setattr(devserver, "_accepts", lambda _port, _seconds=0.5: None)
    assert devserver.port_taken(free)  # silent for longer too: nobody refused it


def test_a_firewall_that_drops_ipv6_does_not_take_every_port(monkeypatch: pytest.MonkeyPatch) -> None:
    """127.0.0.1 refuses a free port, and ::1 says nothing however long it is asked, where the system cannot say (#430)."""

    def connect(address: tuple[str, int], timeout: float) -> socket.socket:
        if address[0] == "::1":
            raise TimeoutError("timed out")
        return socket.create_connection(address, timeout=timeout)

    monkeypatch.setattr(devserver, "socket", SimpleNamespace(create_connection=connect))
    monkeypatch.setattr(devserver, "listens_here", lambda _port: None)
    assert not devserver.port_taken(free_port())


def test_a_kept_service_that_is_slow_at_the_end_of_the_run_is_named(tmp_path: Path, docker: _Docker, slow: set[int]) -> None:
    port = free_port()
    docker.up(port, tmp_path)
    slow.add(port)
    started = StartedServices(ready={"db": port}, kept={"db"})
    [left] = started.left_running()
    assert f'"db" still runs on port {port}' in left


# -- the app's own port is not kept: it would answer with the old code ------------------------------------------------------


async def test_an_app_that_outlives_its_command_ends_the_run_after_one_turn_with_the_change_in_place(tmp_path: Path, docker: _Docker) -> None:
    project, contracts = _in_a_container(tmp_path, docker)
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "2"}, {"notes.txt": "3"}], rounds=2)

    assert ran.outcome.terminal == "needs_human", ran.outcome.reason
    assert len(ran.agent.prompts) == 1 and len(ran.outcome.attempts) == 1
    assert "is already in use" in ran.outcome.reason and "from before the change" in ran.outcome.reason
    assert "No repair turn was sent" in ran.outcome.reason and f"contexer verify --contract {NEW}" in ran.outcome.reason
    # Not proven, and not held against the change either: what was paid for is not put back.
    assert (project / "greets.txt").read_text(encoding="utf-8") == "new" and ran.outcome.best_attempt == 1
    assert ran.outcome.final is not None and ran.outcome.final.decision.outcome == "needs_action"


async def test_a_port_found_taken_when_the_app_is_restarted_for_a_replay_costs_no_further_turn(tmp_path: Path, docker: _Docker) -> None:
    """The app is new for this attempt, and started again all the same: its server answered 500 to the failing check (#353)."""

    class ServerFails(_HttpRunner):
        asked: list[str] = []

        def _ask(self, url: str, cid: str) -> CheckResult:
            result = super()._ask(url, cid)
            return result if result.passed else result.model_copy(update={"server_trouble": [f"GET /{cid} 500"]})

    project, (new, _earlier) = _in_a_container(tmp_path, docker)
    agent = ScriptedAgent([{"greets.txt": "wrong"}, {"greets.txt": "new"}])
    said: list[str] = []
    outcome = await GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=2, review=False),
        runner=ServerFails(),
        on_event=lambda _kind, message: said.append(message),
    ).run(new, [])  # with nothing to replay before the first turn, the app starts after it

    assert [m for m in said if "did not restart" in m and "already in use" in m], said
    assert len(agent.prompts) == 1 and outcome.terminal == "needs_human", outcome.reason
    assert "is already in use" in outcome.reason and (project / "greets.txt").read_text(encoding="utf-8") == "wrong"


async def test_a_port_taken_before_the_first_turn_ends_the_run_before_it_is_paid_for(tmp_path: Path, docker: _Docker) -> None:
    port = free_port()
    project, contracts = _in_a_container(tmp_path, docker, more=f"port = {port}\n")
    docker.up(port, project)  # the person's own dev server
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and f"port {port} is already in use" in ran.outcome.reason
    assert "nothing was spent" in ran.outcome.reason.lower() and ran.agent.prompts == []
