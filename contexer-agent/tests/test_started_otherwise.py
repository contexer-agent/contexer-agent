"""How the app is started is decided from the project's files, and again when they changed (#541).

`contexer run` looked at the project once, before the first turn. A folder with a page and nothing that starts was served
as files; the coding agent added a server and `npm run dev`, right work, and every attempt was still proven on the old
page: "Failed checks", where `contexer verify` on the same files passed.

`npm` here is a small program of that name on the PATH: `run` runs the script, an install writes the folders of
`node_modules`. The apps are real processes that need the package they name.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import socket
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from contexer.agents.scripted import ScriptedAgent
from contexer.appserver import AppStartError, RunningApp, open_app
from contexer.appserver.devserver import port_in_use
from contexer.cli import app as cli
from contexer.config.project import AppSettings
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.controller import RunSettings
from contexer.graph import GraphController

NPM = """
import json, os, pathlib, subprocess, sys
root = pathlib.Path.cwd()
with open(root.parent / "npm.log", "a") as log:
    log.write(" ".join(sys.argv[1:3]) + "\\n")
package = json.loads((root / "package.json").read_text())
if sys.argv[1] == "run":
    sys.exit(subprocess.call(package["scripts"][sys.argv[2]], shell=True))
for name in {**package.get("dependencies", {}), **package.get("devDependencies", {})}:
    (root / "node_modules" / name).mkdir(parents=True, exist_ok=True)
    (root / "node_modules" / name / "index.js").write_text("1")
(root / "node_modules" / ".package-lock.json").write_text("{}")
"""
# Says `text` at every address, and only when the package `greet` is there.
SERVER = """
import http.server, os, pathlib, socketserver, sys
if not (pathlib.Path(__file__).parent / "node_modules" / "greet" / "index.js").exists():
    sys.exit("Error: Cannot find module 'greet'")
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<!doctype html><title>Shop</title><h1>%s</h1>"
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
class Quick(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind  # without looking the machine's own name up
Quick(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
"""
OPEN, SOON = "Shop is open", "Coming soon"
PRETTIER = json.dumps({"private": True, "devDependencies": {"prettier": "3"}, "scripts": {"format": "prettier --write ."}})


def _page(text: str) -> str:
    return f"<!doctype html><title>Shop</title><h1>{text}</h1>"


def _served(text: str, script: str = "dev") -> dict[str, str | None]:
    """The files of an app that is started with `npm run dev` and says `text`."""
    package = {"private": True, "dependencies": {"greet": "1"}, "scripts": {script: f'"{sys.executable}" server.py'}}
    return {"server.py": SERVER % text, "package.json": json.dumps(package)}


def _write(project: Path, files: dict[str, str | None]) -> None:
    for name, text in files.items():
        if text is None:
            (project / name).unlink()
        else:
            (project / name).parent.mkdir(exist_ok=True)
            (project / name).write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "npm.py").write_text(NPM, encoding="utf-8")
    if sys.platform == "win32":
        (tools / "npm.cmd").write_text(f'@"{sys.executable}" "%~dp0npm.py" %*\n', encoding="utf-8")
    else:
        (tools / "npm").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tools / "npm.py"}" "$@"\n', encoding="utf-8")
        (tools / "npm").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=";" if sys.platform == "win32" else ":")
    folder = tmp_path / "shop"
    folder.mkdir()
    return folder


def _npm_install(project: Path, package: str) -> None:
    (project / "node_modules" / package).mkdir(parents=True)
    (project / "node_modules" / package / "index.js").write_text("1", encoding="utf-8")
    (project / "node_modules" / ".package-lock.json").write_text("{}", encoding="utf-8")


def _npm(project: Path) -> list[str]:
    log = project.parent / "npm.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


# -- a whole run -------------------------------------------------------------------------------------------

BECOMES_SERVED = {
    "a page and tools to work on it": {"index.html": _page(SOON), "package.json": PRETTIER},
    "a page alone": {"index.html": _page(SOON)},
    "nothing yet": {},
}


def _approved(project: Path) -> ContractStore:
    check = {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"role": "heading", "name": OPEN}}]}
    criteria = [{"id": "open", "description": "The shop is open", "check": check}]
    store = ContractStore(project)
    store.save(Contract.model_validate({"id": "shop", "goal": "The shop is open", "criteria": criteria}))
    store.approve("shop", by="test")
    return store


def _run(project: Path, *turns: dict[str, str | None]) -> Any:
    _approved(project)
    script = project.parent / "turns.json"
    script.write_text(json.dumps(list(turns)), encoding="utf-8")
    words = ["run", "--contract", "shop", "--rounds", str(len(turns) - 1), "--no-review", "--agent", "scripted", "--model", str(script)]
    return CliRunner().invoke(cli, [*words, "--dir", str(project)], env={"COLUMNS": "200"})


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


@pytest.mark.parametrize("before", BECOMES_SERVED)
def test_a_page_that_is_given_a_server_is_proven_on_the_server(before: str, project: Path) -> None:
    _write(project, BECOMES_SERVED[before])
    result = _run(project, _served(OPEN))
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out, out
    assert _npm(project) == ["install", "run dev"]  # what it needs is installed before it starts


def test_what_the_server_needs_is_installed_though_other_packages_are_there(project: Path) -> None:
    """`node_modules` is there from the tools of the page. Nothing says that an install is due but that a server has come."""
    _write(project, BECOMES_SERVED["a page and tools to work on it"])
    _npm_install(project, "prettier")
    with open_app(project) as app:
        assert app.kind == "static" and _npm(project) == []
        _changed(app, project, _served(OPEN))
        app.restart()
        assert _npm(project) == ["install", "run dev"] and OPEN in _said(app)


def test_an_app_that_becomes_plain_files_is_proven_on_the_files(project: Path) -> None:
    _write(project, _served(SOON))
    result = _run(project, {"server.py": None, "package.json": None, "index.html": _page(OPEN)})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out, out


def test_a_page_written_into_an_empty_folder_is_proven(project: Path) -> None:
    result = _run(project, {"index.html": _page(OPEN)})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and _npm(project) == [], out


def test_a_repair_that_adds_the_server_is_proven_on_it_too(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    result = _run(project, {"index.html": _page("Shop is closed")}, _served(OPEN))
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and "0 of 1 checks proven" in out, out


def test_a_resumed_run_knows_that_the_page_was_served(project: Path) -> None:
    """It inspects the project after the turn, when the files are no longer what they were."""
    _write(project, BECOMES_SERVED["a page alone"])
    store = _approved(project)

    class Stopped(ScriptedAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            if self.prompts:
                raise KeyboardInterrupt
            return await super().run_turn(workdir, prompt, **kwargs)

    first = GraphController(project, Stopped([{"index.html": _page("Shop is closed"), **TESTED, "tests/page.test.mjs": OWN_SERVER}]), RunSettings())
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(first.run(store.load("shop")))
    assert first.last_outcome is not None
    script = project.parent / "turns.json"
    script.write_text(json.dumps([{"index.html": _page(OPEN)}]), encoding="utf-8")
    words = ["run", "--resume", first.last_outcome.run_id, "--no-review", "--agent", "scripted", "--model", str(script)]
    result = CliRunner().invoke(cli, [*words, "--dir", str(project)], env={"COLUMNS": "200"})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and "tests/page.test.mjs starts a server" in out, out


# -- the app that runs ---------------------------------------------------------------------------------------


def _said(app: RunningApp) -> str:
    return re.sub(r"<[^>]+>", " ", httpx.get(app.url, timeout=10).text).split("  ", 1)[-1].strip()


def _freed(port: int) -> bool:
    """Whether nobody has ``port`` any more. Windows can take a moment to end the server that the script started."""
    until = time.monotonic() + 20
    while port_in_use(port) and time.monotonic() < until:
        time.sleep(0.1)
    return not port_in_use(port)


def _changed(app: RunningApp, project: Path, files: dict[str, str | None]) -> None:
    _write(project, files)
    app.files_changed = True


def test_the_server_takes_the_place_of_the_files_on_the_same_address(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    told: list[str] = []
    with open_app(project, on_status=told.append) as app:
        was = app.url
        assert app.kind == "static" and SOON in _said(app) and not app.is_stale()
        _changed(app, project, _served(OPEN))
        assert app.is_stale()
        app.restart()
        # An address that was noted on the app before stays right, and nothing is left on it that serves the old page.
        assert app.url == was and OPEN in _said(app) and not app.is_stale()
        assert app.kind == "dev" and "npm run dev" in app.command and "$ npm run dev" in app.log_tail()
        assert any("npm run dev" in line and "files" in line for line in told)
    assert _freed(httpx.URL(was).port or 0)


def test_the_files_take_the_place_of_the_server(project: Path) -> None:
    _write(project, _served(SOON))
    with open_app(project) as app:
        was = app.url
        assert app.kind == "dev" and SOON in _said(app)
        _changed(app, project, {"server.py": None, "package.json": None, "index.html": _page(OPEN)})
        app.restart()
        assert app.url == was and OPEN in _said(app) and app.kind == "static" and not app.needs_install and not app.restartable
    assert _freed(httpx.URL(was).port or 0)


def test_the_files_are_served_on_another_port_when_somebody_took_the_one_of_the_server(project: Path) -> None:
    _write(project, _served(SOON))
    with open_app(project) as app, socket.socket() as other:
        port, server = httpx.URL(app.url).port or 0, app.server
        assert server is not None
        stop = server.stop

        def stop_and_lose_the_port() -> None:
            stop()
            if sys.platform != "win32":  # what the server's own connections left would hold it there
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            for _ in range(100):  # Windows can hold a port for a moment after the process that had it has ended
                with contextlib.suppress(OSError):
                    other.bind(("127.0.0.1", port))
                    break
                time.sleep(0.1)
            other.listen()

        server.stop = stop_and_lose_the_port  # type: ignore[method-assign]
        _changed(app, project, {"server.py": None, "package.json": None, "index.html": _page(OPEN)})
        app.restart()
        assert httpx.URL(app.url).port != port and OPEN in _said(app) and app.kind == "static"


def test_an_app_that_changes_there_and_back_runs_the_files_there_are(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project) as app:
        for _ in range(2):
            _changed(app, project, _served(OPEN))
            app.restart()
            assert OPEN in _said(app)
            _changed(app, project, {"server.py": None, "package.json": None})
            app.restart()
            assert SOON in _said(app)


def test_another_start_script_is_the_one_that_runs(project: Path) -> None:
    _write(project, _served(SOON, "start"))
    with open_app(project) as app:
        was = app.url
        _changed(app, project, _served(OPEN, "dev"))
        app.restart()
        assert app.url == was and OPEN in _said(app) and _npm(project)[-1] == "run dev"


def test_a_change_that_leaves_no_way_to_start_the_app_says_so_and_the_next_one_starts_it(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project) as app:
        _changed(app, project, {**_served(OPEN, "serve-it")})  # no script Contexer starts
        with pytest.raises(AppStartError, match="package.json has no dev/start/serve/preview script"):
            app.restart()
        assert app.is_stale() and "package.json has no" in app.problem  # the old page is not what the files are
        _changed(app, project, _served(OPEN))
        app.restart()
        assert OPEN in _said(app)


def _package(**fields: Any) -> dict[str, str | None]:
    return {"package.json": json.dumps({"private": True, **fields})}


def test_files_go_on_being_served_when_a_turn_adds_a_package_that_says_nothing_of_a_server(project: Path) -> None:
    """A package nobody listed is a question before a first start. In a run the page was served all along: its right work failed."""
    _write(project, BECOMES_SERVED["a page alone"])
    told: list[str] = []
    with open_app(project, on_status=told.append) as app:
        was = app.url
        _changed(app, project, {"index.html": _page(OPEN), **_package(dependencies={"left-pad": "1"})})
        assert not app.is_stale() and OPEN in _said(app)
        app.restart()
        assert app.kind == "static" and app.url == was and OPEN in _said(app) and not app.problem
        # `contexer verify` asks how it is started, so the person hears of it here, and once.
        for _ in range(2):
            app.tell_doubt()
        assert len([line for line in told if "left-pad" in line and "[app]" in line]) == 1, told
        _changed(app, project, _served(SOON))
        app.restart()
        assert app.kind == "dev" and SOON in _said(app)


def test_a_run_whose_first_start_is_after_the_turn_serves_the_page_it_found(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    result = _run(project, {"index.html": _page(OPEN), **_package(dependencies={"left-pad": "1"})})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and "left-pad" in out, out
    # Outside a run the same files are a question, as before.
    with pytest.raises(AppStartError, match="left-pad"), open_app(project):
        pass


@pytest.mark.parametrize("files", [{"package.json": "{"}, {"index.html": None, **_package(dependencies={"left-pad": "1"})}], ids=["unreadable", "no page"])
def test_what_is_broken_beside_the_files_is_no_doubt_but_the_reason(files: dict[str, str | None], project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project) as app:
        _changed(app, project, files)
        with pytest.raises(AppStartError, match="package.json"):
            app.restart()


def test_files_are_not_served_any_more_when_a_turn_adds_what_serves_them(project: Path) -> None:
    """What only builds them is a doubt; `test_served_after_a_turn.py` has the two lists."""
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project) as app:
        _changed(app, project, _package(devDependencies={"typescript": "5"}))
        assert not app.is_stale()
        _changed(app, project, _package(dependencies={"express": "5"}))
        with pytest.raises(AppStartError, match="package.json has no dev/start/serve/preview script.*`express`"):
            app.restart()
        assert app.is_stale()


OWN_SERVER = "import { createServer } from 'node:http'\ncreateServer((q, r) => r.end('x')).listen(0)\n"
TESTED = _package(scripts={"test": "node --test"})


def test_work_that_comes_with_a_test_which_starts_a_server_of_its_own_is_kept(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    result = _run(project, {"index.html": _page(OPEN), **TESTED, "tests/page.test.mjs": OWN_SERVER})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and "tests/page.test.mjs starts a server" in out, out


def test_the_same_server_beside_the_page_ends_the_attempt_with_the_reason(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    result = _run(project, {"index.html": _page(OPEN), **TESTED, "server.mjs": OWN_SERVER})
    out = _plain(result.output)
    assert result.exit_code != 0 and "Succeeded" not in out and "server.mjs starts a server" in out, out


def test_a_start_script_that_runs_a_file_of_the_tests_is_started(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    script = {"dev": f'"{sys.executable}" tests/server.py'}
    server = SERVER.replace(".parent /", ".parents[1] /") % OPEN
    result = _run(project, {**_package(dependencies={"greet": "1"}, scripts=script), "tests/server.py": server})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out and _npm(project) == ["install", "run dev"], out


def test_what_served_beside_the_page_before_the_run_is_no_reason_against_its_work(project: Path) -> None:
    """With no package.json less is looked at, and the turn that adds one for its tests has not added what serves the folder."""
    asks = "fetch('/api/visits').catch(() => {})"
    serves = "import http.server\nhttp.server.test(http.server.SimpleHTTPRequestHandler)"
    _write(project, {"index.html": _page(SOON), "serve.py": serves, "count.js": asks})
    result = _run(project, {"index.html": _page(OPEN), **TESTED, "count.js": asks + "  // as it was"})
    out = _plain(result.output)
    assert result.exit_code == 0 and "Succeeded" in out, out
    # What the turn adds beside it is one all the same.
    _write(project, {"index.html": _page(SOON), "package.json": None})
    result = _run(project, {"index.html": _page(OPEN), **TESTED, "server.mjs": OWN_SERVER})
    out = _plain(result.output)
    assert result.exit_code != 0 and "server.mjs starts a server" in out, out


def test_a_server_that_was_taken_away_does_not_become_files_nobody_knows(project: Path) -> None:
    _write(project, {**_served(SOON), "index.html": _page(OPEN)})
    with open_app(project) as app:
        _changed(app, project, {"server.py": None, **_package(dependencies={"left-pad": "1"})})
        with pytest.raises(AppStartError, match="left-pad"):
            app.restart()


def test_files_that_stay_files_are_not_started_again(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page and tools to work on it"])
    with open_app(project) as app:
        _changed(app, project, {"index.html": _page(OPEN)})
        assert not app.is_stale() and OPEN in _said(app)


def test_an_app_a_person_runs_is_never_started_otherwise(project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project, "http://127.0.0.1:9/") as app:
        _changed(app, project, _served(OPEN))
        assert not app.is_stale() and app.restart() == "http://127.0.0.1:9/" and app.kind == "external"


def test_a_start_command_of_the_project_is_kept_and_its_new_packages_are_installed(project: Path) -> None:
    # No package.json at the start, so no install was planned.
    (project / "node_modules" / "greet").mkdir(parents=True)
    (project / "node_modules" / "greet" / "index.js").write_text("1", encoding="utf-8")
    _write(project, {"server.py": SERVER % SOON})
    settings = AppSettings(start=f'"{sys.executable}" server.py')
    with open_app(project, settings=settings) as app:
        assert SOON in _said(app) and _npm(project) == []
        _changed(app, project, {"server.py": SERVER % OPEN, "package.json": json.dumps({"dependencies": {"greet": "1", "other": "1"}})})
        app.needs_install = True
        app.restart()
        assert OPEN in _said(app) and _npm(project) == ["install"] and (project / "node_modules" / "other").is_dir()
