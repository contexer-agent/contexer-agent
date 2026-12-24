"""`[[app.services]]`: the other processes an app needs, started before it and stopped with it (#264).

Seen on a real Next.js app whose API routes proxy to a worker: `[app]` took one command, so the worker was
started by hand before every run, and a run without it failed with errors that looked like app bugs.

The services here are tiny Python scripts that listen on this machine only.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from contexer.agents import ScriptedAgent
from contexer.appserver import AppStartError, ServiceStartError, open_app
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import port_in_use
from contexer.cli.doctor_cli import project_findings, start_findings
from contexer.config.project import ProjectConfigError, load_project_config
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.controller import RunSettings
from contexer.graph import GraphController
from tests.loop_helpers import fast_runner

API_KEY = "sk-or-v1-" + "t3stK3y0" * 5

# The second process: answers one JSON document, and says so in its log (with a key, as real ones do).
SERVICE = f"""
import http.server, json, os, socketserver, sys
port = int(sys.argv[1])
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "service.pid"), "w") as f:
    f.write(str(os.getpid()))
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "service.cwd"), "w") as f:
    f.write(os.getcwd())
print("greeter listening with key {API_KEY} and " + os.environ.get("GREETER_MODE", "no mode"), flush=True)
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({{"greeting": "Hello from the greeter"}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner: the port
# would open after the service's ready_timeout (tests/test_devserver_address.py has the same class).
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", port), Handler).serve_forever()
"""

# The app: one page, and an API route that asks the service, as a proxy to a worker does.
APP = """
import http.server, os, socketserver, sys, urllib.request
port = int(sys.argv[1])
with open("app.pid", "w") as f:
    f.write(str(os.getpid()))
PAGE = b'''<!doctype html><title>Greeter</title><h1 id="g">loading</h1>
<script>
fetch("/api/greeting").then(r => r.json()).then(d => { document.getElementById("g").textContent = d.greeting; })
  .catch(() => { document.getElementById("g").textContent = "the greeter is not there"; });
</script>'''
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/greeting"):
            try:
                body = urllib.request.urlopen(os.environ["GREETER_URL"], timeout=5).read()
                status = 200
            except Exception:
                body, status = b'{"error": "no greeter"}', 502
            kind = "application/json"
        else:
            body, status, kind = PAGE, 200, "text/html"
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner: the port
# would open after the service's ready_timeout (tests/test_devserver_address.py has the same class).
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", port), Handler).serve_forever()
"""

CONTRACT = {
    "version": 1,
    "id": "greeter",
    "goal": "The page greets with what the greeter service says",
    "summary": "Greeting from the second service",
    "source": "user",
    "criteria": [
        {
            "id": "greets",
            "description": "The page shows the greeter's greeting",
            "verification_method": "interactive_test",
            "check": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Hello from the greeter"}]},
        }
    ],
}


def _project(root: Path, *, service: str = "", service_start: str | None = None, extra: str = "") -> tuple[Path, int]:
    """An app that needs a second service; returns the project and the service's port."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "worker").mkdir()
    (root / "server.py").write_text(APP, encoding="utf-8")
    (root / "worker" / "service.py").write_text(service or SERVICE, encoding="utf-8")
    port = free_port()
    start = service_start or f'"{sys.executable}" service.py {{port}}'
    (root / "contexer.toml").write_text(
        f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\nready_timeout = 30\n"
        f'env = {{ GREETER_URL = "http://127.0.0.1:{port}/" }}\n\n'
        f"[[app.services]]\nname = \"greeter\"\nstart = '{start}'\ncwd = \"worker\"\nport = {port}\n"
        f'ready_timeout = 20\nenv = {{ GREETER_MODE = "polite" }}\n{extra}',
        encoding="utf-8",
    )
    return root, port


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        import os

        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _gone(pid: int, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    return not _pid_alive(pid)


def _service_pid(project: Path) -> int:
    return int((project / "worker" / "service.pid").read_text())


# -- contexer.toml ------------------------------------------------------------------------


def _toml(tmp_path: Path, body: str) -> Path:
    (tmp_path / "contexer.toml").write_text(body, encoding="utf-8")
    return tmp_path


def test_services_are_read_from_contexer_toml(tmp_path: Path) -> None:
    project = _toml(
        tmp_path,
        '[[app.services]]\nname = "worker"\nstart = "wrangler dev --port {port}"\ncwd = "worker"\nport = 8787\n\n'
        '[[app.services]]\nname = "queue"\nstart = "node queue.js"\nready_url = "http://localhost:9911/health"\nready_timeout = 15\n'
        'env = { MODE = "test" }\n',
    )
    worker, queue = load_project_config(project).app.services
    assert (worker.name, worker.cwd, worker.port, worker.ready_timeout) == ("worker", "worker", 8787, 60.0)
    assert (queue.ready_url, queue.ready_timeout, queue.env) == ("http://localhost:9911/health", 15.0, {"MODE": "test"})


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\n', "ready_url"),  # nothing says when it is ready
        ('[[app.services]]\nname = "../w"\nstart = "node w.js"\nport = 9000\n', "name"),  # the name is a file name
        ('[[app.services]]\nname = "w"\nstart = " "\nport = 9000\n', "start"),
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\nport = 9000\ncwd = "../elsewhere"\n', "inside the project"),
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\nport = 9000\ncwd = "/etc"\n', "inside the project"),
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\nport = 9000\ncwd = "C:/Windows"\n', "inside the project"),
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\nready_url = "https://api.example.com/health"\n', "this machine"),
        ('[[app.services]]\nname = "w"\nstart = "node w.js"\nport = 9000\nreddy_timeout = 5\n', "ready_timeout"),
        (
            '[[app.services]]\nname = "w"\nstart = "node w.js"\nport = 9000\n\n[[app.services]]\nname = "w"\nstart = "node x.js"\nport = 9001\n',
            "two services",
        ),
    ],
)
def test_a_service_that_cannot_be_started_as_written_is_an_error_that_says_why(tmp_path: Path, body: str, says: str) -> None:
    with pytest.raises(ProjectConfigError, match=says):
        load_project_config(_toml(tmp_path, body))


# -- starting and stopping ----------------------------------------------------------------


def test_the_service_is_started_before_the_app_and_both_are_stopped(tmp_path: Path) -> None:
    project, port = _project(tmp_path / "app")
    said: list[str] = []
    with open_app(project, log_path=tmp_path / "run" / "server.log", on_status=said.append) as app:
        assert httpx.get(app.url + "api/greeting").json() == {"greeting": "Hello from the greeter"}
        service_pid, app_pid = _service_pid(project), int((project / "app.pid").read_text())
        assert _pid_alive(service_pid) and _pid_alive(app_pid)
        # In the folder it names, with its own environment.
        assert Path((project / "worker" / "service.cwd").read_text()).resolve() == (project / "worker").resolve()
    assert _gone(service_pid) and _gone(app_pid)
    assert not port_in_use(port)
    starting = [i for i, line in enumerate(said) if "greeter" in line]
    app_starting = [i for i, line in enumerate(said) if "server.py" in line]
    assert starting and app_starting and starting[0] < app_starting[0], said


def test_what_a_service_prints_goes_to_the_run_folder_masked(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app")
    with open_app(project, log_path=tmp_path / "run" / "server.log"):
        pass
    log = (tmp_path / "run" / "service-greeter.log").read_text(encoding="utf-8")
    assert "greeter listening with key" in log and "polite" in log
    assert API_KEY not in log and "MASKED" in log


def test_a_service_that_does_not_get_ready_is_named_and_the_app_is_never_started(tmp_path: Path) -> None:
    silent = "import time\nprint('warming up', flush=True)\ntime.sleep(600)\n"
    project, _ = _project(tmp_path / "app", service=silent, extra="")
    toml = project / "contexer.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("ready_timeout = 20", "ready_timeout = 2"), encoding="utf-8")
    began = time.monotonic()
    with pytest.raises(ServiceStartError) as info, open_app(project):
        pass
    assert isinstance(info.value, AppStartError)  # every caller that reports an app that did not start reports this
    assert info.value.service == "greeter"
    assert "greeter" in str(info.value) and "[[app.services]]" in str(info.value) and "2s" in str(info.value)
    assert "warming up" in info.value.log_tail
    assert not info.value.quick  # a wait that ran out: a run does not wait for it a second time (#341)
    assert time.monotonic() - began < 30
    assert not (project / "app.pid").exists()


def test_a_service_that_exits_is_named_with_its_log(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app", service="print('no such module: wrangler', flush=True)\nraise SystemExit(3)\n")
    with pytest.raises(ServiceStartError) as info, open_app(project):
        pass
    assert "greeter" in str(info.value) and "exited with code 3" in str(info.value) and info.value.quick
    assert "no such module: wrangler" in info.value.log_tail
    assert not (project / "app.pid").exists()


def test_a_port_that_is_already_taken_is_not_taken_for_the_service(tmp_path: Path) -> None:
    """A worker left running by hand would be used by one run and gone for the next."""
    import socket

    project, port = _project(tmp_path / "app")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(("127.0.0.1", port))
        other.listen(64)  # every look at the port is a connection nobody accepts
        with pytest.raises(ServiceStartError, match="already in use") as info, open_app(project):
            pass
    assert info.value.quick
    assert not (project / "worker" / "service.pid").exists()


def test_the_service_is_stopped_when_the_app_does_not_start(tmp_path: Path) -> None:
    project, port = _project(tmp_path / "app")
    (project / "server.py").write_text("raise SystemExit(4)\n", encoding="utf-8")
    with pytest.raises(AppStartError, match="exited with code 4"), open_app(project):
        pass
    assert _gone(_service_pid(project)) and not port_in_use(port)


@pytest.mark.parametrize("ending", [KeyboardInterrupt, RuntimeError])
def test_the_service_is_stopped_on_ctrl_c_and_on_an_error(tmp_path: Path, ending: type[BaseException]) -> None:
    project, port = _project(tmp_path / "app")
    with pytest.raises(ending), open_app(project):
        service_pid = _service_pid(project)
        raise ending
    assert _gone(service_pid) and not port_in_use(port)


def test_an_earlier_service_is_stopped_when_a_later_one_does_not_get_ready(tmp_path: Path) -> None:
    second = f"\n[[app.services]]\nname = \"never\"\nstart = '\"{sys.executable}\" -c \"import time; time.sleep(600)\"'\nport = {free_port()}\nready_timeout = 2\n"
    project, port = _project(tmp_path / "app", extra=second)
    with pytest.raises(ServiceStartError) as info, open_app(project):
        pass
    assert info.value.service == "never"
    assert _gone(_service_pid(project)) and not port_in_use(port)


def test_a_service_folder_that_is_a_link_out_of_the_project_is_refused(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "service.py").write_text(SERVICE, encoding="utf-8")
    (project / "worker" / "service.py").unlink()
    (project / "worker").rmdir()
    if sys.platform == "win32":  # a junction needs no privilege, and is followed as a link is
        made = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(project / "worker"), str(outside)], capture_output=True)
        assert made.returncode == 0, made.stderr
    else:
        (project / "worker").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ServiceStartError, match="outside the project"), open_app(project):
        pass
    assert not (outside / "service.pid").exists()


def test_an_app_the_person_runs_themselves_gets_no_service(tmp_path: Path) -> None:
    """With --url the person runs the app, and what it needs: Contexer starts nothing."""
    project, port = _project(tmp_path / "app")
    said: list[str] = []
    with open_app(project, "http://127.0.0.1:9/", on_status=said.append) as app:
        assert app.kind == "external"
    assert not (project / "worker" / "service.pid").exists() and not port_in_use(port)
    assert any("greeter" in line and "--url" in line for line in said), said


# -- doctor ---------------------------------------------------------------------------------


def test_doctor_lists_the_services(tmp_path: Path) -> None:
    project, port = _project(tmp_path / "app")
    [finding] = [f for f in project_findings(project) if f.area == "Services"]
    assert finding.status == "ok"
    assert "greeter" in finding.detail and "service.py" in finding.detail and str(port) in finding.detail and "worker" in finding.detail


def test_doctor_says_when_a_service_folder_is_not_there(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app")
    (project / "worker" / "service.py").unlink()
    (project / "worker").rmdir()
    [finding] = [f for f in project_findings(project) if f.area == "Services"]
    assert finding.status == "fail" and "greeter" in finding.detail and "worker" in finding.detail


# -- a run ----------------------------------------------------------------------------------


def _with_contract(project: Path) -> Contract:
    store = ContractStore(project)
    store.save(Contract.model_validate(CONTRACT))
    return store.approve("greeter", by="test")


def _graph(project: Path, agent: Any, **kwargs: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=1), runner=fast_runner(), **kwargs)


@pytest.mark.anyio
async def test_a_run_starts_both_replays_and_stops_both(tmp_path: Path) -> None:
    project, port = _project(tmp_path / "app")
    contract = _with_contract(project)
    agent = ScriptedAgent([{"notes.md": "greets\n"}])
    outcome = await _graph(project, agent).run(contract)

    assert outcome.terminal == "succeeded", outcome.reason
    assert len(agent.prompts) == 1
    assert _gone(_service_pid(project)) and _gone(int((project / "app.pid").read_text()))
    assert not port_in_use(port)
    assert "greeter listening" in (Path(outcome.run_dir) / "service-greeter.log").read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_a_service_that_does_not_get_ready_ends_the_run_before_a_coding_turn(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app", service="import time\nprint('warming up', flush=True)\ntime.sleep(600)\n")
    toml = project / "contexer.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("ready_timeout = 20", "ready_timeout = 2"), encoding="utf-8")
    contract = _with_contract(project)
    agent = ScriptedAgent([{"notes.md": "greets\n"}])
    began = time.monotonic()
    outcome = await _graph(project, agent).run(contract)

    assert outcome.terminal == "needs_human", outcome.reason
    assert "greeter" in outcome.reason and "[[app.services]]" in outcome.reason
    assert "nothing was" in outcome.reason.lower()
    assert agent.prompts == [] and outcome.attempts == [] and outcome.cost_usd == 0.0
    assert not (project / "notes.md").exists() and not (project / "app.pid").exists()
    assert time.monotonic() - began < 60  # asked once, not before every step of the run


# -- doctor --start ---------------------------------------------------------------------------


def test_doctor_start_starts_the_services_and_the_app_once_and_loads_the_first_page(tmp_path: Path) -> None:
    project, port = _project(tmp_path / "app")
    [finding] = [f for f in start_findings(project)]
    assert finding.area == "Starts" and finding.status == "ok", finding.detail
    assert "greeter" in finding.detail and "Greeter" in finding.detail  # the service it started, and the page's title
    assert _gone(_service_pid(project)) and _gone(int((project / "app.pid").read_text())) and not port_in_use(port)


def test_doctor_start_names_the_service_that_did_not_get_ready(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app", service="print('no such module: wrangler', flush=True)\nraise SystemExit(3)\n")
    [finding] = start_findings(project)
    assert finding.status == "fail" and "greeter" in finding.detail and "exited with code 3" in finding.detail
    assert not (project / "app.pid").exists()


def test_doctor_starts_nothing_unless_asked(tmp_path: Path) -> None:
    project, _ = _project(tmp_path / "app")
    assert not [f for f in project_findings(project) if f.area == "Starts"]
    assert not (project / "worker" / "service.pid").exists() and not (project / "app.pid").exists()
