"""The first start of a fresh clone installs before anything that needs `node_modules` starts (issue 360).

Contexer started `[[app.services]]` first and installed after them, so a worker that runs from the app's own
`node_modules` found no modules, exited, and the first run a person tried ended with "did not start". And an install
that was cut off left half a `node_modules`, which the next run took for a complete one.

`npm` here is a small program of that name on the PATH: a real process behind a launcher, with no network. It writes one
folder for each dependency and can be slow, need a port, or fail after it wrote everything.
"""

from __future__ import annotations

import _thread
import asyncio
import json
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from contexer import procutil
from contexer.appserver import AppStartError, ServiceStartError, installs, open_app
from contexer.appserver.detect import free_port
from tests.test_devserver import _pid_alive

NPM = """
import json, os, pathlib, socket, sys, time
root = pathlib.Path.cwd()
with open(root.parent / "installs.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
(root.parent / "npm.pid").write_text(str(os.getpid()))
for name in json.loads((root / "package.json").read_text())["dependencies"]:
    (root / "node_modules" / name).mkdir(parents=True, exist_ok=True)
    if (root / "slow.txt").exists():
        time.sleep(60)
    (root / "node_modules" / name / "index.js").write_text("1")
if (root / "needs-port.txt").exists():
    try:
        socket.create_connection(("127.0.0.1", int((root / "needs-port.txt").read_text())), timeout=2).close()
    except OSError:
        sys.exit("postinstall: the database is not there")
if (root / "fails.txt").exists():
    sys.exit("prepare: husky was not found")
"""

# Serves its folder. With a `need.txt` it first loads the packages named there, as a worker loads its imports.
SERVER = """
import http.server, pathlib, socketserver, sys
root = pathlib.Path(__file__).parent
if sys.argv[2:] == ["worker"]:
    for name in (root / "need.txt").read_text().split():
        if not (root / "node_modules" / name / "index.js").exists():
            sys.exit("Cannot find module " + name)
class Quick(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind  # without looking the machine's own name up
Quick(("127.0.0.1", int(sys.argv[1])), http.server.SimpleHTTPRequestHandler).serve_forever()
"""


@pytest.fixture
def clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh clone: an app that depends on `a`, with nothing installed."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "npm.py").write_text(NPM, encoding="utf-8")
    if sys.platform == "win32":
        (tools / "npm.cmd").write_text(f'@"{sys.executable}" "%~dp0npm.py" %*\n', encoding="utf-8")
    else:
        (tools / "npm").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tools / "npm.py"}" "$@"\n', encoding="utf-8")
        (tools / "npm").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=";" if sys.platform == "win32" else ":")
    project = tmp_path / "app"
    project.mkdir()
    (project / "server.py").write_text(SERVER, encoding="utf-8")
    (project / "need.txt").write_text("a", encoding="utf-8")
    (project / "package.json").write_text(json.dumps({"dependencies": {"a": "1"}}), encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\nready_timeout = 30\n", encoding="utf-8")
    return project


def _with_a_service(project: Path, role: str = "worker") -> int:
    port = free_port()
    with (project / "contexer.toml").open("a", encoding="utf-8") as config:
        config.write(
            f"[[app.services]]\nname = \"{role}\"\nstart = '\"{sys.executable}\" server.py {{port}} {role}'\nport = {port}\nready_timeout = 15\n"
        )
    return port


def _installs(project: Path) -> int:
    log = project.parent / "installs.log"
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


def _opened(project: Path) -> list[str]:
    """Open the app, see that it answers, and give back what was said."""
    said: list[str] = []
    with open_app(project, on_status=said.append) as app:
        assert httpx.get(app.url).status_code == 200
    return said


# -- the first start ---------------------------------------------------------------------------------------------------


def test_a_service_that_needs_a_package_starts_on_the_first_run_of_a_fresh_clone(clone: Path) -> None:
    port = _with_a_service(clone)
    said: list[str] = []
    with open_app(clone, on_status=said.append) as app:
        assert httpx.get(app.url).status_code == 200 and httpx.get(f"http://127.0.0.1:{port}/").status_code == 200

    assert _installs(clone) == 1
    assert said[0] == "Installing dependencies (`npm install`)" and 'Starting the service "worker"' in said[1]


def test_a_project_without_services_says_and_does_what_it_did(clone: Path) -> None:
    said = _opened(clone)
    assert said[0] == "Installing dependencies (`npm install`)" and said[1].startswith("Starting `") and len(said) == 2
    assert not [m for m in _opened(clone) if "nstall" in m] and _installs(clone) == 1


def test_an_install_script_that_needs_a_service_finds_it_running(clone: Path) -> None:
    """A `postinstall` that migrates a database worked while the services started first, and has to work still."""
    (clone / "needs-port.txt").write_text(str(_with_a_service(clone, "database")), encoding="utf-8")
    said = _opened(clone)
    assert _installs(clone) == 2 and [m for m in said if "once the services run" in m]
    assert not [m for m in _opened(clone) if "nstall" in m]


def test_the_same_holds_for_an_install_during_a_run(clone: Path) -> None:
    (clone / "node_modules" / "a").mkdir(parents=True)
    (clone / "needs-port.txt").write_text(str(_with_a_service(clone, "database")), encoding="utf-8")
    with open_app(clone) as app:
        assert _installs(clone) == 0
        app.needs_install = True
        app.restart()
        assert httpx.get(app.url).status_code == 200 and not app.needs_install and _installs(clone) == 2


def test_an_install_that_fails_with_and_without_the_services_is_the_error_and_is_not_tried_a_third_time(clone: Path) -> None:
    _with_a_service(clone, "database")
    (clone / "fails.txt").write_text("x", encoding="utf-8")
    with pytest.raises(AppStartError) as info, open_app(clone):
        pass
    assert "`npm install` exited with code 1" in str(info.value) and "husky was not found" in info.value.log_tail
    assert not isinstance(info.value, ServiceStartError) and not info.value.quick and _installs(clone) == 2


def test_a_service_that_does_not_start_is_still_named_when_there_is_no_app_yet(clone: Path) -> None:
    """The first coding turn may be to make the app. A broken service ends a run before that turn is paid for (#264)."""
    (clone / "package.json").unlink()
    (clone / "contexer.toml").write_text("", encoding="utf-8")
    _with_a_service(clone)
    with pytest.raises(ServiceStartError, match="worker"), open_app(clone):
        pass


def test_a_package_json_that_installs_nothing_is_installed_once_and_not_at_every_start(clone: Path) -> None:
    (clone / "package.json").write_text('{"dependencies": {}}', encoding="utf-8")  # npm then makes no node_modules
    (clone / "need.txt").write_text("", encoding="utf-8")
    _with_a_service(clone)
    with open_app(clone) as app:
        app.restart()
    assert _installs(clone) == 1


# -- an install that was cut off ---------------------------------------------------------------------------------------


def _cut_off(clone: Path, monkeypatch: pytest.MonkeyPatch, *, in_a_run: bool = True) -> float:
    """Press Ctrl+C while npm writes its first package. The seconds until the start gave up."""
    monkeypatch.setattr(procutil, "STOPPING", threading.Event())
    (clone / "slow.txt").write_text("x", encoding="utf-8")
    pressed: list[float] = []

    def press() -> None:
        while not (clone / "node_modules" / "a").is_dir():
            time.sleep(0.05)
        pressed.append(time.monotonic())
        # In a run the first press is noted and the wait has to look; in another command Python raises it.
        procutil.STOPPING.set() if in_a_run else _thread.interrupt_main()

    hand = threading.Thread(target=press, daemon=True)
    hand.start()
    with pytest.raises(asyncio.CancelledError if in_a_run else KeyboardInterrupt), open_app(clone):
        pass
    took = time.monotonic() - pressed[0]
    hand.join(5)
    procutil.STOPPING.clear()
    (clone / "slow.txt").unlink()
    return took


@pytest.mark.parametrize("in_a_run", [True, False], ids=["contexer run", "another command"])
def test_ctrl_c_ends_an_install_and_the_next_start_makes_it_again(clone: Path, monkeypatch: pytest.MonkeyPatch, in_a_run: bool) -> None:
    port = _with_a_service(clone)
    assert _cut_off(clone, monkeypatch, in_a_run=in_a_run) < 15  # npm would have gone on for a minute
    assert not _pid_alive(int((clone.parent / "npm.pid").read_text(encoding="utf-8")))
    assert (clone / "node_modules" / "a").is_dir() and not (clone / "node_modules" / "a" / "index.js").exists()
    assert sorted(p.name for p in clone.iterdir()) == ["contexer.toml", "need.txt", "node_modules", "package.json", "server.py"]

    said: list[str] = []
    with open_app(clone, on_status=said.append):
        assert httpx.get(f"http://127.0.0.1:{port}/").status_code == 200
    assert said[0] == "Installing dependencies (`npm install`): the last install here was cut off"
    assert _installs(clone) == 2
    _opened(clone)
    assert _installs(clone) == 2  # that one ended, so it is not made a third time


def test_an_install_that_ran_into_its_limit_is_made_again(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.appserver import devserver

    (clone / "slow.txt").write_text("x", encoding="utf-8")
    with monkeypatch.context() as short:
        short.setattr(devserver, "_INSTALL_TIMEOUT", 2.0)
        with pytest.raises(AppStartError, match="timed out"), open_app(clone):
            pass
    (clone / "slow.txt").unlink()
    _opened(clone)
    assert _installs(clone) == 2 and (clone / "node_modules" / "a" / "index.js").exists()


def test_an_install_nothing_could_note_the_end_of_is_made_again(clone: Path) -> None:
    """Contexer was killed, or the power went, in the middle of it."""
    (clone / "node_modules" / "a").mkdir(parents=True)
    installs.noted(clone).__enter__()
    _opened(clone)
    assert _installs(clone) == 1


def test_a_person_who_installed_since_is_not_made_to_wait_for_it_again(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Contexer's own command may be the one that hangs here: what the person did about it has to count."""
    _cut_off(clone, monkeypatch)
    time.sleep(0.05)
    (clone / "node_modules" / "a" / "index.js").write_text("1", encoding="utf-8")
    (clone / "node_modules" / ".package-lock.json").write_text("{}", encoding="utf-8")
    assert not [m for m in _opened(clone) if "nstall" in m] and _installs(clone) == 1


def test_an_install_that_ended_with_an_error_does_not_hold_the_next_start_back(clone: Path) -> None:
    """npm ended by itself, with everything in place and a `prepare` script that never works: the app started on the second try before."""
    (clone / "fails.txt").write_text("x", encoding="utf-8")
    with pytest.raises(AppStartError, match="exited with code 1"), open_app(clone):
        pass
    _opened(clone)
    assert _installs(clone) == 1
