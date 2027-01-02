"""One command that starts two servers, a front end and an API on a port of its own (#382).

Contexer waits for the address the browser opens. After a restart the checks began while the API was still starting, and
a right app failed its first replay. So a restart also waits for the ports the command had open before it was stopped.
Only Windows and Linux say which those are; on macOS a restart is as it was.
"""

from __future__ import annotations

import random
import socket
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from contexer.appserver import devserver as devserver_module
from contexer.appserver import open_app
from contexer.appserver.detect import StartPlan, free_port
from contexer.appserver.devserver import DevServer
from contexer.procutil import spawn_tree
from tests.test_devserver_address import CAN_ASK
from tests.test_stale_server import GREETS, _check, _no_page, _project, _result, _run  # noqa: F401  (a fixture and helpers)

pytestmark = pytest.mark.anyio
can_ask = pytest.mark.skipif(not CAN_ASK, reason="this system is not asked which process listens on a port")

# The front end takes `/greets` from the API, a process of its own. At the first start it waits for that. At every other
# the front end answers at once, and the API needs 5 s; with an `alone.txt` it is not started at all.
FRONT = """
import http.server, pathlib, socket, socketserver, subprocess, sys, time, urllib.request
root = pathlib.Path(__file__).parent
port, api = int(sys.argv[1]), sys.argv[2]
first = not (root.parent / "started.txt").exists()
if not (root / "alone.txt").exists():
    subprocess.Popen([sys.executable, str(root / "api.py"), api])
while first and socket.socket().connect_ex(("127.0.0.1", int(api))):
    time.sleep(0.1)
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = 200, b"home"
        if self.path != "/":
            try:
                body = urllib.request.urlopen(f"http://127.0.0.1:{api}{self.path}", timeout=10).read()
            except OSError:
                body = b"the API is not there"
        self.send_response(status)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
class Quick(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind  # without looking the machine's own name up
Quick(("127.0.0.1", port), Handler).serve_forever()
"""
API = """
import http.server, pathlib, socketserver, sys, time
root = pathlib.Path(__file__).parent
again = root.parent / "started.txt"
if again.exists():
    time.sleep(5)
again.touch()
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = (root / (self.path[1:] + ".txt")).read_bytes()
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
class Quick(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind
Quick(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""


def _own_port() -> int:
    """A free port as a project writes one down: not one the system hands out to whoever asks for any."""
    while True:
        port = random.randrange(20000, 32000)
        with socket.socket() as tried:
            try:
                tried.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port


def _two_servers(root: Path) -> tuple[Path, int, Any]:
    project, new, earlier = _project(root)
    api = _own_port()
    (project / "front.py").write_text(FRONT, encoding="utf-8")
    (project / "api.py").write_text(API, encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" front.py {{port}} {api}'\nready_timeout = 60\n", encoding="utf-8")
    return project, api, (new, earlier)


@can_ask
async def test_a_check_that_needs_the_api_passes_its_first_replay_after_a_restart(tmp_path: Path) -> None:
    project, _api, contracts = _two_servers(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0, flaky_policy="fail")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    first = _check(_result(ran.outcome, 1), GREETS)
    assert first.passed and not first.flaky


@can_ask
def test_a_restart_waits_for_the_api_each_time(tmp_path: Path) -> None:
    project, _api, _ = _two_servers(tmp_path)
    with open_app(project) as app:
        for _time in range(2):
            app.restart()
            assert httpx.get(f"{app.url}greets").text == "old"


@can_ask
def test_a_second_server_that_does_not_come_back_is_said_and_the_checks_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The change may have broken it, or taken it away: a check says what is wrong, and a longer wait does not."""
    monkeypatch.setattr(devserver_module, "_OTHERS_WITHIN", 1.0)
    project, api, _ = _two_servers(tmp_path)
    said: list[str] = []
    with open_app(project, on_status=said.append) as app:
        assert app.server is not None
        app.server._took = 0.0  # a slow computer gives it as long as its first start took
        (project / "alone.txt").touch()
        app.restart()
        assert httpx.get(app.url).text == "home"
    [line] = [m for m in said if str(api) in m and "before the restart" in m]
    assert "the checks start without it" in line


@can_ask
def test_a_second_server_that_is_gone_on_the_same_files_too_is_not_waited_for_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(devserver_module, "_OTHERS_WITHIN", 1.0)
    project, api, _ = _two_servers(tmp_path)
    said: list[str] = []
    with open_app(project, on_status=said.append) as app:
        assert app.server is not None
        app.server._took = 0.0
        (project / "alone.txt").touch()
        waited = []
        for changed in (True, True, False, False, True):  # a repair may bring it back: waited for until the same files say no
            said.clear()
            app.files_changed = changed
            app.restart()
            waited.append(any(str(api) in m and "before the restart" in m for m in said))
    assert waited == [True, True, True, False, False]


def test_a_stop_ends_the_app_also_when_it_is_interrupted_while_its_ports_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(_tree: object) -> set[int]:
        raise KeyboardInterrupt

    server = DevServer(StartPlan([sys.executable, "-c", "import time; time.sleep(60)"], "one", free_port(), tmp_path))
    server._spawn()
    tree, server.url = server._proc, "http://127.0.0.1:1"
    assert tree is not None
    monkeypatch.setattr(devserver_module, "ports_of", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            server.stop()
        assert tree.poll() is not None
    finally:
        tree.kill()


@can_ask
def test_an_app_with_one_server_waits_for_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also not for a port the system gave it, as a test runner or a file watcher asks for: the next start gets another."""
    (tmp_path / "one.py").write_text(
        "import http.server, socket, sys\nany_port = socket.socket(); any_port.bind(('127.0.0.1', 0)); any_port.listen()\n"
        "print('another', any_port.getsockname()[1], flush=True)\n"
        "http.server.test(http.server.SimpleHTTPRequestHandler, port=int(sys.argv[1]), bind='127.0.0.1')\n",
        encoding="utf-8",
    )
    port = free_port()
    server = DevServer(StartPlan([sys.executable, "one.py", str(port)], "one", port, tmp_path, ready_timeout=60))
    try:
        server.start()
        ready: list[bool] = []
        wait = server._wait_until_ready
        monkeypatch.setattr(server, "_wait_until_ready", lambda: (wait(), ready.append(True))[0])
        monkeypatch.setattr(devserver_module, "port_in_use", lambda _port: pytest.fail("nobody is waited for"))
        server.restart()
        assert ready == [True] and "another" in server.log_tail()
    finally:
        server.stop()


@can_ask
def test_the_ports_of_a_command_are_its_own_and_not_those_of_others(tmp_path: Path) -> None:
    """A process below the command counts. A program beside it does not, nor a port the system hands out."""
    from contexer.appserver.listener import ports_of

    fixed, mine = _own_port(), _own_port()
    child = f"import socket, time; s = socket.socket(); s.bind(('127.0.0.1', {fixed})); s.listen(); print('up', flush=True); time.sleep(60)"
    code = (
        "import socket, subprocess, sys\nany_port = socket.socket(); any_port.bind(('127.0.0.1', 0)); any_port.listen()\n"
        f"subprocess.run([sys.executable, '-c', {child!r}])\n"
    )
    other = socket.socket()
    other.bind(("127.0.0.1", mine))
    other.listen()
    tree = spawn_tree([sys.executable, "-c", code], tmp_path)
    try:
        assert tree.proc.stdout is not None and tree.proc.stdout.readline().strip() == b"up"
        assert ports_of(tree) == {fixed}
    finally:
        tree.kill()
        other.close()


@can_ask
def test_a_port_the_system_hands_out_is_known_as_one() -> None:
    from contexer.appserver.listener import given_out

    assert free_port() in given_out()


@pytest.mark.skipif(CAN_ASK, reason="this system is asked")
def test_a_system_that_cannot_say_names_no_port(tmp_path: Path) -> None:
    from contexer.appserver.listener import ports_of

    tree = spawn_tree([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path)
    try:
        assert ports_of(tree) == set()
    finally:
        tree.kill()
