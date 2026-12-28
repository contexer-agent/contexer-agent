"""How the app is started is decided from the project's files, and again when they changed (#541).

`contexer run` looked at the project once, before the first turn. A folder with a page and nothing that starts was served
as files; the coding agent added a server and `npm run dev`, right work, and every attempt was still proven on the old
page: "Failed checks", where `contexer verify` on the same files passed.

`npm` here is a small program of that name on the PATH: `run` runs the script, an install writes the folders of
`node_modules`. The apps are real processes that need the package they name.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from contexer.appserver import AppStartError, RunningApp, open_app
from contexer.appserver.devserver import port_in_use
from contexer.cli import app as cli
from contexer.config.project import AppSettings
from contexer.contract import ContractStore
from contexer.contract.models import Contract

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


def _npm(project: Path) -> list[str]:
    log = project.parent / "npm.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


# -- a whole run -------------------------------------------------------------------------------------------

BECOMES_SERVED = {
    "a page and tools to work on it": {"index.html": _page(SOON), "package.json": PRETTIER},
    "a page alone": {"index.html": _page(SOON)},
    "nothing yet": {},
}


def _run(project: Path, *turns: dict[str, str | None]) -> Any:
    check = {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"role": "heading", "name": OPEN}}]}
    criteria = [{"id": "open", "description": "The shop is open", "check": check}]
    store = ContractStore(project)
    store.save(Contract.model_validate({"id": "shop", "goal": "The shop is open", "criteria": criteria}))
    store.approve("shop", by="test")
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


# -- the app that runs ---------------------------------------------------------------------------------------


def _said(app: RunningApp) -> str:
    return re.sub(r"<[^>]+>", " ", httpx.get(app.url, timeout=10).text).split("  ", 1)[-1].strip()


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
    assert not port_in_use(httpx.URL(was).port or 0)


def test_the_files_take_the_place_of_the_server(project: Path) -> None:
    _write(project, _served(SOON))
    with open_app(project) as app:
        was = app.url
        assert app.kind == "dev" and SOON in _said(app)
        _changed(app, project, {"server.py": None, "package.json": None, "index.html": _page(OPEN)})
        app.restart()
        assert app.url == was and OPEN in _said(app) and app.kind == "static" and not app.needs_install and not app.restartable
    assert not port_in_use(httpx.URL(was).port or 0)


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


@pytest.mark.parametrize("fields", [{"devDependencies": {"typescript": "5"}}, {"dependencies": {"express": "5"}}], ids=["a build", "a server"])
def test_files_are_not_served_any_more_when_a_turn_adds_what_builds_or_serves_them(fields: dict[str, Any], project: Path) -> None:
    _write(project, BECOMES_SERVED["a page alone"])
    with open_app(project) as app:
        _changed(app, project, _package(**fields))
        with pytest.raises(AppStartError, match="package.json has no dev/start/serve/preview script"):
            app.restart()
        assert app.is_stale()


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
