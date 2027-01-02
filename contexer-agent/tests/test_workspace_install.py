"""The install of an app in a yarn or bun workspace (#336): the lockfile at the top stays as it is, and a second start makes none.

`yarn` and `bun` are small programs of that name on the PATH, with no network. As the real ones do, they find the top of
the workspace from the folder they run in, put the packages there, and write the lockfile unless they are told not to.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from contexer.appserver import open_app
from contexer.appserver.app import installs_first
from contexer.config.project import load_project_config
from contexer.config.user import contexer_home
from contexer.contract.runrecord import project_key

MANAGER = """
import json, pathlib, sys
name, *args = sys.argv[1:]
app = pathlib.Path.cwd()
top = app.parents[1]
with open(top.parent / "installs.log", "a") as f:
    f.write(" ".join([name, *args]) + "\\n")
if (top / "refused.txt").exists():
    sys.exit("error Your lockfile needs to be updated")
if "--frozen-lockfile" not in args and "--immutable" not in args or (top / "writes-anyway.txt").exists():
    (top / {"yarn": "yarn.lock", "bun": "bun.lock"}[name]).write_text("written by the install")
if (top / "pnp.txt").exists():
    (top / ".pnp.cjs").write_text("")
    (top / ".yarn").mkdir(exist_ok=True)
    (top / ".yarn" / "install-state.gz").write_text("")
else:
    for package in json.loads((app / "package.json").read_text())["dependencies"]:
        (top / "node_modules" / package).mkdir(parents=True, exist_ok=True)
    if name == "yarn":
        (top / "node_modules" / ".yarn-integrity").write_text("{}")
"""
LOCKS = {"yarn": ("yarn.lock", "# yarn lockfile v1\n"), "bun": ("bun.lock", "{}\n")}


@pytest.fixture(params=["yarn", "bun"])
def web(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh clone of a workspace with an app in `apps/web`."""
    manager: str = request.param
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "manager.py").write_text(MANAGER, encoding="utf-8")
    if sys.platform == "win32":
        (tools / f"{manager}.cmd").write_text(f'@"{sys.executable}" "%~dp0manager.py" {manager} %*\n', encoding="utf-8")
    else:
        (tools / manager).write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tools / "manager.py"}" {manager} "$@"\n', encoding="utf-8")
        (tools / manager).chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=";" if sys.platform == "win32" else ":")
    top = tmp_path / "repo"
    web = top / "apps" / "web"
    web.mkdir(parents=True)
    (top / ".git").mkdir()
    (top / "package.json").write_text(json.dumps({"workspaces": ["apps/*"]}), encoding="utf-8")
    lockfile, holds = LOCKS[manager]
    (top / lockfile).write_text(holds, encoding="utf-8")
    (web / "package.json").write_text(json.dumps({"dependencies": {"a": "1", "@b/c": "1"}}), encoding="utf-8")
    start = f"[app]\nstart = '\"{sys.executable}\" -m http.server {{port}} --bind 127.0.0.1'\nready_timeout = 60\n"
    (web / "contexer.toml").write_text(start, encoding="utf-8")
    return web


def _installs(web: Path) -> list[str]:
    log = web.parents[2] / "installs.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _is_due(web: Path) -> bool:
    return installs_first(web, load_project_config(web).app)


def _opened(web: Path) -> list[str]:
    said: list[str] = []
    with open_app(web, on_status=said.append) as app:
        assert httpx.get(app.url).status_code == 200
    return said


def _lockfiles(web: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in web.parents[1].iterdir() if ".lock" in path.name}


def test_the_lockfile_at_the_top_stays_as_it_is_and_the_second_start_installs_nothing(web: Path) -> None:
    before = _lockfiles(web)
    assert _is_due(web)
    said = _opened(web)
    assert len(_installs(web)) == 1 and _lockfiles(web) == before and not [m for m in said if "changed" in m]
    assert not _is_due(web)
    assert not [m for m in _opened(web) if "nstall" in m] and len(_installs(web)) == 1


@pytest.mark.parametrize("web", ["yarn"], indirect=True)
def test_a_workspace_of_yarn_without_node_modules_is_installed_once_too(web: Path) -> None:
    """Yarn's Plug'n'Play. A `.pnp.cjs` that came with the clone says nothing yet: Yarn notes here what it installed."""
    (web.parents[1] / "pnp.txt").touch()
    (web.parents[1] / ".pnp.cjs").touch()
    _opened(web)
    _opened(web)
    assert len(_installs(web)) == 1


def test_a_package_that_is_not_at_the_top_is_installed(web: Path) -> None:
    """What is at the top may be the tools of the repository alone, or older than the app's list."""
    (web.parents[1] / "node_modules" / "a").mkdir(parents=True)
    _opened(web)
    assert len(_installs(web)) == 1
    (web / "package.json").write_text(json.dumps({"dependencies": {"a": "1", "@b/c": "1"}, "devDependencies": {"d": "1"}}), encoding="utf-8")
    assert _is_due(web)


def test_an_install_that_changes_a_file_at_the_top_all_the_same_names_it(web: Path) -> None:
    (web.parents[1] / "writes-anyway.txt").touch()
    [said] = [m for m in _opened(web) if "changed" in m]
    [lockfile] = _lockfiles(web)
    assert f"../../{lockfile}" in said and "package.json" not in said and str(web.parents[1]) not in said


def test_an_install_that_is_refused_over_whole_packages_at_the_top_is_not_made_at_every_start(web: Path) -> None:
    _opened(web)
    (web.parents[1] / "refused.txt").touch()
    with open_app(web, needs_install=True) as app:
        assert "install failed" in app.install_problem
    made = len(_installs(web))
    assert made > 1
    _opened(web)
    assert len(_installs(web)) == made


@pytest.mark.parametrize("web", ["yarn"], indirect=True)
def test_what_a_person_installed_at_the_top_after_a_cut_off_install_is_used(web: Path) -> None:
    _opened(web)
    note = contexer_home() / "installs" / project_key(web)
    note.parent.mkdir(parents=True, exist_ok=True)
    wrote = (web.parents[1] / "node_modules" / ".yarn-integrity").stat().st_mtime_ns
    note.write_text(json.dumps({"at": wrote + 10**9}), encoding="utf-8")
    assert _is_due(web)  # cut off after that file was written
    note.write_text(json.dumps({"at": wrote - 10**9}), encoding="utf-8")
    assert not _is_due(web)


def test_nothing_is_installed_through_a_link_at_the_top(web: Path, tmp_path: Path) -> None:
    """A second checkout that borrows the packages of the first one."""
    shared = tmp_path / "other-checkout" / "node_modules"
    (shared / "a").mkdir(parents=True)
    link = web.parents[1] / "node_modules"
    try:
        link.symlink_to(shared, target_is_directory=True)
    except OSError:
        import _winapi  # Windows without the symlink privilege

        _winapi.CreateJunction(str(shared), str(link))  # type: ignore[attr-defined]
    with open_app(web, needs_install=True) as app:
        assert "is a link" in app.install_problem
    assert _installs(web) == []
