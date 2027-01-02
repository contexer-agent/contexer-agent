"""The install of an app in a workspace (#336): the packages are there, the lockfile at the top stays as it is, and a second start
makes none.

`yarn`, `bun` and `npm` are small programs of that name on the PATH, with no network. As the real ones do, they find the top
of the workspace from the folder they run in, put the packages there, and write into the lockfile what the app asks for. Told to
keep a lockfile that says something else, they refuse.
"""

from __future__ import annotations

import _thread
import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest

from contexer.appserver import devserver as devserver_module
from contexer.appserver import installs, open_app
from contexer.appserver.app import installs_first
from contexer.config.project import load_project_config
from contexer.config.user import contexer_home
from contexer.contract.runrecord import project_key

MANAGER = """
import json, pathlib, sys
name, *args = sys.argv[1:]
app = pathlib.Path.cwd()
locks = {"yarn": "yarn.lock", "bun": "bun.lock", "npm": "package-lock.json"}
top = app if (app / locks[name]).exists() else app.parents[1]
with open(app.parents[2] / "installs.log", "a") as f:
    f.write(" ".join([name, *args]) + "\\n")
if (top / "refused.txt").exists():
    sys.exit("error the registry does not answer")
lockfile, asked = top / locks[name], json.dumps(json.loads((app / "package.json").read_text())["dependencies"])
frozen = "--frozen-lockfile" in args or "--immutable" in args
if frozen and lockfile.exists() and lockfile.read_text() != asked:
    sys.exit("error: lockfile had changes, but lockfile is frozen")
if not frozen:
    lockfile.write_text(asked)
if (top / "writes-anyway.txt").exists():
    lockfile.write_text("written by the install")
    (top / "package.json").write_text("{}")
if (top / "fails-late.txt").exists():
    sys.exit("error the registry does not answer")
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
LOCKS = {"yarn": "yarn.lock", "bun": "bun.lock", "npm": "package-lock.json"}
ASKED = {"a": "1", "@b/c": "1"}
every_manager = pytest.mark.parametrize("web", ["yarn", "bun", "npm"], indirect=True)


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
    (top / LOCKS[manager]).write_text(json.dumps(ASKED), encoding="utf-8")
    _asks_for(web, ASKED)
    start = f"[app]\nstart = '\"{sys.executable}\" -m http.server {{port}} --bind 127.0.0.1'\nready_timeout = 60\n"
    (web / "contexer.toml").write_text(start, encoding="utf-8")
    return web


def _asks_for(web: Path, packages: dict[str, str]) -> None:
    (web / "package.json").write_text(json.dumps({"dependencies": packages}), encoding="utf-8")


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


def _at_the_top(web: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in web.parents[1].iterdir() if "lock" in path.name or path.name == "package.json"}


def _lockfile(web: Path) -> Path:
    [path] = [path for path in web.parents[1].iterdir() if "lock" in path.name]  # a temporary file left behind is a second one
    return path


def _kept(web: Path) -> list[bytes]:
    return [path.read_bytes() for path in sorted((contexer_home() / "installs").glob(f"{project_key(web.parents[1])}.kept/*"))]


def _there(web: Path, package: str) -> bool:
    return (web.parents[1] / "node_modules" / package).is_dir()


def test_the_lockfile_at_the_top_stays_as_it_is_and_the_second_start_installs_nothing(web: Path) -> None:
    before = _at_the_top(web)
    assert _is_due(web)
    said = _opened(web)
    assert len(_installs(web)) == 1 and _at_the_top(web) == before and not [m for m in said if "changed" in m]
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


@every_manager
def test_a_turn_that_adds_a_package_gets_it_and_the_files_at_the_top_stay_as_they_were(web: Path) -> None:
    before, said = _at_the_top(web), []
    with open_app(web, on_status=said.append) as app:
        _asks_for(web, {**ASKED, "new": "1"})
        app.files_changed = app.needs_install = True
        app.restart()
        assert httpx.get(app.url).status_code == 200 and app.install_problem == ""
    assert _there(web, "new") and _at_the_top(web) == before
    [back] = [m for m in said if "put back" in m]
    assert "../../" in back and "lock" in back and str(web.parents[1]) not in back
    frozen = any("--frozen-lockfile" in line for line in _installs(web))
    assert frozen == any("does not match `package.json`" in m for m in said)
    assert not _is_due(web)  # the put back lockfile is no newer than the packages


@every_manager
def test_going_back_after_such_a_turn_installs_what_was_asked_for_before(web: Path) -> None:
    before = _at_the_top(web)
    with open_app(web) as app:
        for packages in ({**ASKED, "new": "1"}, ASKED):
            _asks_for(web, packages)
            app.files_changed = app.needs_install = True
            app.restart()
            assert app.install_problem == "" and _at_the_top(web) == before
    with open_app(web, needs_install=True) as app:
        assert app.install_problem == ""


@pytest.mark.parametrize("web", ["yarn", "bun"], indirect=True)
def test_a_project_of_its_own_gets_the_new_package_and_its_lockfile_says_so(web: Path) -> None:
    """Its lockfile is in the project, where a snapshot of the run holds it: nothing is put back, and nothing refused."""
    [lockfile] = [path for path in web.parents[1].iterdir() if "lock" in path.name]
    own = lockfile.replace(web / lockfile.name)
    with open_app(web) as app:
        for packages in ({**ASKED, "new": "1"}, ASKED):
            _asks_for(web, packages)
            app.files_changed = app.needs_install = True
            app.restart()
            assert app.install_problem == "" and json.loads(own.read_bytes()) == packages
        assert (web / "node_modules" / "new").is_dir()
    assert not any("frozen" in line for line in _installs(web))


@every_manager
def test_the_lockfile_at_the_top_is_put_back_after_an_install_that_fails(web: Path) -> None:
    before = _at_the_top(web)
    (web.parents[1] / "fails-late.txt").touch()
    _asks_for(web, {**ASKED, "new": "1"})
    with open_app(web) as app:
        assert "install failed" in app.install_problem
    assert _at_the_top(web) == before


def test_the_lockfile_at_the_top_is_put_back_after_an_install_that_is_stopped(web: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _at_the_top(web)

    def stopped(*_args: object, **_more: object) -> None:
        _lockfile(web).write_text("half", encoding="utf-8")
        raise KeyboardInterrupt

    monkeypatch.setattr(devserver_module, "run_tree", stopped)
    with pytest.raises(KeyboardInterrupt):
        open_app(web).__enter__()
    assert _at_the_top(web) == before


def test_what_a_person_saves_at_the_top_during_the_install_stays_and_is_named(web: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing says who wrote it. A `package.json` is a person's file: a save during the second install was lost without a copy."""
    top, before = web.parents[1], _lockfile(web).read_bytes()
    (top / "pnpm-workspace.yaml").write_text("packages: []\n", encoding="utf-8")
    run_tree = devserver_module.run_tree

    def and_a_person_saves(*args: object, **more: object) -> object:
        for name in ("package.json", "pnpm-workspace.yaml"):
            (top / name).write_text("saved by a person", encoding="utf-8")
        return run_tree(*args, **more)  # type: ignore[arg-type]

    _asks_for(web, {**ASKED, "new": "1"})
    monkeypatch.setattr(devserver_module, "run_tree", and_a_person_saves)
    said = _opened(web)
    for name in ("package.json", "pnpm-workspace.yaml"):
        assert (top / name).read_text(encoding="utf-8") == "saved by a person"
        [line] = [m for m in said if f"../../{name}" in m]
        assert "changed during the install" in line and "put back" not in line and "git" in line
    assert _lockfile(web).read_bytes() == before


def test_what_was_in_the_lockfile_is_kept_before_it_is_put_back_and_the_last_few_stay(web: Path) -> None:
    """A person may have run the package manager at the top in the same minute."""
    for n in range(7):
        _asks_for(web, {**ASKED, f"new{n}": "1"})
        [line] = [m for m in _opened(web) if "put back" in m]
        assert "changed during the install" in line and f"{project_key(web.parents[1])}.kept" in line
    assert [json.loads(kept) for kept in _kept(web)] == [{**ASKED, f"new{n}": "1"} for n in range(2, 7)]


def test_a_lockfile_that_is_kept_already_is_not_kept_again(web: Path) -> None:
    """Five later installs of the same change pushed out what a person had written."""
    for packages in ({**ASKED, "persons": "1"}, *({**ASKED, "new": "1"} for _ in range(6))):
        _asks_for(web, packages)
        with open_app(web, needs_install=True) as app:
            assert app.install_problem == ""
    assert [json.loads(kept) for kept in _kept(web)] == [{**ASKED, "persons": "1"}, {**ASKED, "new": "1"}]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such modes")
def test_a_kept_lockfile_is_for_its_owner_only(web: Path) -> None:
    """A registry's address in it can hold a password. The lockfile itself keeps the mode it had."""
    _lockfile(web).chmod(0o640)
    _asks_for(web, {**ASKED, "new": "1"})
    _opened(web)
    [kept] = (contexer_home() / "installs").glob("*.kept/*")
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(_lockfile(web).stat().st_mode) == 0o640


@pytest.mark.parametrize("fails", ["replace", "keep"])
def test_a_lockfile_that_cannot_be_put_back_is_named_and_whole(web: Path, monkeypatch: pytest.MonkeyPatch, fails: str) -> None:
    def held(*_args: object) -> None:
        raise PermissionError("another program holds it")

    if fails == "replace":
        monkeypatch.setattr(installs.os, "replace", held)
    else:
        monkeypatch.setattr(installs, "_keep", held)
    _asks_for(web, {**ASKED, "new": "1"})
    [said] = [m for m in _opened(web) if "could not be put back" in m]
    assert f"../../{_lockfile(web).name}" in said and "git" in said
    assert json.loads(_lockfile(web).read_bytes()) == {**ASKED, "new": "1"}


def test_ctrl_c_while_the_lockfile_is_put_back_leaves_a_whole_one(web: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen: 20 of 328 bytes."""
    before, replace = _lockfile(web).read_bytes(), os.replace

    def pressed(temporary: str, path: str) -> None:
        _thread.interrupt_main()
        time.sleep(0.3)
        replace(temporary, path)

    monkeypatch.setattr(installs.os, "replace", pressed)
    _asks_for(web, {**ASKED, "new": "1"})
    with pytest.raises(KeyboardInterrupt):
        open_app(web).__enter__()
    assert _lockfile(web).read_bytes() == before


def test_a_lockfile_that_is_a_link_stays_one(web: Path, tmp_path: Path) -> None:
    lockfile, real = _lockfile(web), tmp_path / "elsewhere"
    before = lockfile.read_bytes()
    lockfile.replace(real)
    try:
        lockfile.symlink_to(real)
    except OSError:
        pytest.skip("this user may not make a symlink")
    _asks_for(web, {**ASKED, "new": "1"})
    _opened(web)
    assert lockfile.is_symlink() and real.read_bytes() == before


# Another Contexer, which installs for another app of the workspace: the lockfile is not the person's until it is done.
NEIGHBOUR = """
import pathlib, sys
from contexer.appserver import installs
lockfile = pathlib.Path(sys.argv[1])
with installs.at_the_top(lockfile.parent, lambda: sys.exit("nobody else installs")):
    before = lockfile.read_bytes()
    lockfile.write_text("of the other app")
    print("installs", flush=True)
    sys.stdin.readline()
    lockfile.write_bytes(before)
"""


@pytest.fixture
def neighbour(web: Path) -> Iterator[Callable[[], None]]:
    """It installs now; the call lets it go on."""
    env = {**os.environ, "PYTHONPATH": str(Path(installs.__file__).parents[2])}  # this package, and not one installed beside it
    command = [sys.executable, "-c", NEIGHBOUR, str(_lockfile(web))]
    other = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert other.stdin is not None and other.stdout is not None
    told = other.stdin

    def go_on() -> None:
        told.write(b"\n")
        told.flush()

    try:
        assert other.stdout.readline().strip() == b"installs"
        yield go_on
        assert other.wait(30) == 0
    finally:
        other.kill()
        other.communicate()


def _notes() -> list[Path]:
    return list((contexer_home() / "installs").glob("*.top"))


def test_an_install_waits_for_the_one_of_another_app_of_the_workspace(web: Path, neighbour: Callable[[], None]) -> None:
    said: list[str] = []

    def hears(message: str) -> None:
        said.append(message)
        if "Another Contexer" in message:
            assert _installs(web) == []
            neighbour()

    with open_app(web, on_status=hears) as app:
        assert app.install_problem == ""
    assert any("Another Contexer" in m for m in said) and not any("does not match" in m for m in said)
    assert json.loads(_lockfile(web).read_bytes()) == ASKED and _notes() == []


def test_an_install_that_began_in_the_same_moment_is_seen_when_the_note_is_made(web: Path, neighbour: Callable[[], None]) -> None:
    """Both had looked before either wrote: the second note took the place of the first."""
    asked: list[bytes] = []

    def wait() -> None:
        asked.append(_notes()[0].read_bytes())
        if len(asked) == 1:
            neighbour()
        time.sleep(0.05)

    with installs.at_the_top(web.parents[1], wait):
        assert asked and _notes()[0].read_bytes() not in asked
        assert json.loads(_lockfile(web).read_bytes()) == ASKED
    assert _notes() == []


def test_an_install_deletes_no_note_but_its_own(web: Path) -> None:
    with installs.at_the_top(web.parents[1], lambda: pytest.fail("nobody else installs")):
        [note] = _notes()
        note.write_text('{"at": 1, "of": "another"}', encoding="utf-8")
    assert note.read_text(encoding="utf-8") == '{"at": 1, "of": "another"}'


def test_the_note_of_a_contexer_that_is_gone_gives_way_at_once(web: Path) -> None:
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    with installs.at_the_top(web.parents[1], lambda: None):
        [note] = _notes()
        theirs = {**json.loads(note.read_bytes()), "pid": gone.pid}
        note.write_text(json.dumps(theirs), encoding="utf-8")
    with installs.at_the_top(web.parents[1], lambda: pytest.fail("nobody else installs")):
        assert json.loads(note.read_bytes())["pid"] == os.getpid()
    assert _notes() == []


@pytest.mark.parametrize("web", ["yarn"], indirect=True)
def test_a_first_lockfile_at_the_top_stays_and_is_named(web: Path) -> None:
    """Nothing of a person's is lost by it, and a package manager may start no script without one."""
    top = web.parents[1]
    (top / "yarn.lock").unlink()
    (top / "package.json").write_text(json.dumps({"workspaces": ["apps/*"], "packageManager": "yarn@4.5.0"}), encoding="utf-8")
    [said] = [m for m in _opened(web) if "yarn.lock" in m]
    assert "../../yarn.lock" in said and "where there was none" in said and (top / "yarn.lock").exists()


@pytest.mark.parametrize("newer", ["the app's package.json", "the lockfile at the top"])
def test_packages_at_the_top_that_are_older_than_what_is_asked_for_are_installed_once(web: Path, newer: str) -> None:
    """React 18 at the top with ^19 asked for: each name is there, and the app would run on the old one."""
    top = web.parents[1]
    for package in ASKED:
        (top / "node_modules" / package).mkdir(parents=True)
    if (top / "yarn.lock").exists():
        (top / "node_modules" / ".yarn-integrity").write_text("{}", encoding="utf-8")
    asks = [web / "package.json", *(path for path in top.iterdir() if "lock" in path.name)]
    for path in asks:
        os.utime(path, (1_000_000_000, 1_000_000_000))
    assert not _is_due(web)
    written_last = [top / "node_modules", *(top / "node_modules").glob(".yarn*")]
    for path in written_last:
        os.utime(path, (1_200_000_000, 1_200_000_000))
    os.utime(asks[newer != "the app's package.json"], (1_300_000_000, 1_300_000_000))
    assert _is_due(web)
    _opened(web)
    assert len(_installs(web)) == 1 and not _is_due(web)


@pytest.mark.parametrize("web", ["yarn"], indirect=True)
def test_packages_of_plug_n_play_that_are_older_than_the_lockfile_are_installed_once(web: Path) -> None:
    top = web.parents[1]
    (top / "pnp.txt").touch()
    _opened(web)
    assert not _is_due(web)
    later = (top / ".yarn" / "install-state.gz").stat().st_mtime + 60
    os.utime(top / "yarn.lock", (later, later))
    assert _is_due(web)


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
