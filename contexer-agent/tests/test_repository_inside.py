"""A git repository inside the project that is no submodule: it stops no run, and what changes in it is named (#466).

Real git. Contexer's snapshots hold no file of such a folder, and a restore leaves it as it is. Nothing here may change it.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.checkpoint import ShadowRepo, SnapshotError
from contexer.controller import RunSettings
from contexer.graph import GraphController
from tests.fakes import AgentScript
from tests.loop_helpers import contract, copy_todo, wait_in_run
from tests.test_folder_links import few_folders  # noqa: F401  (a fixture)
from tests.test_going_back import (  # noqa: F401  (link and no_page are fixtures)
    Link,
    _any_length,
    _began,
    _first,
    _names,
    _restored,
    _run,
    _Says,
    _write,
    link,
    no_page,
    windows,
)
from tests.test_handoff_inert import git
from tests.test_resume_cut_off_turn import SECOND_HALF, SESSION, Killed, _Continues, _CutOff

WHO = ("-c", "user.name=t", "-c", "user.email=t@localhost")
NOT_BACK = "Not put back: "
NOT_READ = "Could not be read: "


def _repository(folder: Path, commit: bool) -> None:
    """A repository of its own in ``folder``, with a file and, with ``commit``, a commit that has it."""
    _write(folder, {"x.js": "one\n", ".gitignore": "out/\n"})
    git(folder, "init", "--quiet")
    if commit:
        git(folder, "add", "-A")
        git(folder, *WHO, "commit", "--quiet", "-m", "x")


def _submodule(root: Path) -> None:
    """``lib`` as the project's repository has a submodule: on its commit, and named in `.gitmodules`."""
    _repository(root / "lib", commit=True)
    _write(root, {".gitmodules": '[submodule "lib"]\n\tpath = lib\n\turl = https://example.com/lib.git\n'})
    git(root, "init", "--quiet")
    git(root, "add", "-A")
    git(root, *WHO, "commit", "--quiet", "-m", "app")


def _bytes(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.fixture(params=[True, False], ids=["with a commit", "without one"])
def commit(request: pytest.FixtureRequest) -> bool:
    return request.param


# -- a snapshot and a restore ------------------------------------------------------------------------------------------


def test_a_restore_names_the_folder_whose_files_changed_and_leaves_it(tmp_path: Path, commit: bool) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit)
    shadow, run = _began(tmp_path)
    _write(tmp_path, {"app.js": "two\n", "lib/x.js": "two\n"})
    after = shadow.snapshot(f"{run}/1")
    was = _bytes(tmp_path / "lib")

    said = _restored(tmp_path, run)

    assert not [name for name in _names(shadow, after) if name.startswith("lib/")]
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert NOT_BACK in said and '"lib/"' in said.partition(NOT_BACK)[2]
    assert _bytes(tmp_path / "lib") == was  # its `.git` too
    assert NOT_BACK not in _restored(tmp_path, run, "--undo")  # the folder is as it was when the undo was kept


def test_a_restore_says_nothing_of_a_folder_nobody_touched(tmp_path: Path, commit: bool) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit)
    _shadow, run = _began(tmp_path)
    _write(tmp_path, {"app.js": "two\n", "lib/out/built.js": "x\n", "lib/debug.log": "x\n"})  # what it ignores, and a log
    assert NOT_BACK not in _restored(tmp_path, run)


@pytest.mark.parametrize("how", ["a file deleted", "the folder deleted", "its .git moved away", "a file added"])
def test_every_way_such_a_folder_can_change_is_named(tmp_path: Path, commit: bool, how: str) -> None:
    root = tmp_path / "project"
    _write(root, {"app.js": "one\n"})
    _repository(root / "lib", commit)
    _shadow, run = _began(root)
    if how == "a file deleted":
        (root / "lib" / "x.js").unlink()
    elif how == "the folder deleted":
        (root / "lib").rename(tmp_path / "away")
    elif how == "a file added":
        _write(root, {"lib/new.js": "one\n"})
    else:
        (root / "lib" / ".git").rename(tmp_path / "away")
        _write(root, {"lib/x.js": "two\n"})
    assert '"lib/"' in _restored(root, run).partition(NOT_BACK)[2]


def test_a_snapshot_of_an_earlier_version_says_nothing_it_does_not_know(tmp_path: Path) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit=True)
    shadow, run = _began(tmp_path)
    tree = shadow._git("rev-parse", f"{_first(shadow, run)}^{{tree}}").strip()
    shadow.keep(f"{run}/0", shadow._git("commit-tree", tree, "-m", "baseline").strip())
    _write(tmp_path, {"app.js": "two\n", "lib/x.js": "two\n"})
    assert NOT_BACK not in _restored(tmp_path, run)


def test_a_repository_that_loses_its_commits_does_not_stop_the_next_snapshot(tmp_path: Path) -> None:
    import shutil
    import stat

    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit=True)
    shadow, run = _began(tmp_path)

    def writable(act: Callable[[str], object], path: str, _why: object) -> None:
        Path(path).chmod(stat.S_IWRITE)
        act(path)

    shutil.rmtree(tmp_path / "lib" / ".git", onerror=writable)
    git(tmp_path / "lib", "init", "--quiet")
    _write(tmp_path, {"app.js": "two\n"})
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == ["app.js"]


def test_any_other_failure_of_git_still_stops_the_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit=True)
    asked = ShadowRepo._git

    def full(self: ShadowRepo, *args: str, **kwargs: object) -> str:
        if args[:2] == ("add", "--all"):
            raise SnapshotError("git add --all failed: No space left on device")
        return asked(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ShadowRepo, "_git", full)
    with pytest.raises(SnapshotError, match="No space left"):
        ShadowRepo(tmp_path).snapshot()


# -- in a run ----------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_says_before_it_codes_what_it_leaves_out_and_names_it_when_it_changed(tmp_path: Path, commit: bool, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _repository(project / "lib", commit)
    said: list[str] = []

    def act(root: Path) -> None:
        said.append("the coding turn")
        _write(root, {"lib/x.js": "two\n"})

    outcome, _model, events = await _run(project, act)

    assert outcome.terminal == "succeeded", outcome.reason
    first = [line for line in events if '"lib/"' in line][0]
    assert "a git repository of its own" in first
    assert events.index(first) < next(at for at, line in enumerate(events) if "coding agent" in line.lower() or "attempt 1" in line.lower())
    assert outcome.changed_files == ["app.js"] and outcome.outside_changes == ["lib/"]  # which makes a pull request a draft
    assert "lib/" in outcome.reason
    assert NOT_BACK in _restored(project, outcome.run_id)


@pytest.mark.anyio
async def test_a_run_that_puts_the_project_back_names_what_it_could_not(tmp_path: Path, commit: bool, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _repository(project / "lib", commit)
    outcome, _model, events = await _run(project, lambda root: _write(root, {"lib/x.js": "two\n"}), passed=False)
    assert outcome.terminal != "succeeded" and outcome.outside_changes == ["lib/"]
    assert [line for line in events if "left as it is" in line and "lib/" in line]


@pytest.mark.anyio
async def test_only_the_turn_that_changed_it_is_said_to_have(tmp_path: Path, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _repository(project / "lib", commit=True)
    outcome, _model, _events = await _run(project, lambda root: _write(root, {"lib/x.js": "two\n"}), passed=False, repairs=1)
    assert [attempt.outside_changes for attempt in outcome.attempts] == [["lib/"], []]


@pytest.mark.anyio
async def test_a_repository_the_agent_makes_stops_nothing_and_is_named(tmp_path: Path, commit: bool, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    outcome, _model, _events = await _run(project, lambda root: _repository(root / "made", commit))
    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == ["made/"]
    assert '"made/"' in _restored(project, outcome.run_id).partition(NOT_BACK)[2]


@pytest.mark.anyio
async def test_a_submodule_nobody_touched_is_not_spoken_of(tmp_path: Path, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _submodule(project)
    outcome, _model, events = await _run(project, lambda _root: None)
    assert outcome.terminal == "succeeded" and outcome.outside_changes == [] and outcome.caveats == []
    assert not [line for line in events if "lib" in line]
    assert NOT_BACK not in _restored(project, outcome.run_id)


@pytest.mark.anyio
async def test_a_submodule_whose_files_changed_is_named(tmp_path: Path, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _submodule(project)
    outcome, _model, _events = await _run(project, lambda root: _write(root, {"lib/x.js": "two\n"}))
    assert outcome.outside_changes == ["lib/"] and '"lib/"' in _restored(project, outcome.run_id).partition(NOT_BACK)[2]


# -- a folder that cannot be read --------------------------------------------------------------------------------------


@windows
@pytest.mark.parametrize("to", ["lib", "lib/src"])
def test_a_junction_in_a_circle_stops_neither_a_snapshot_nor_a_restore(tmp_path: Path, link: Link, to: str, few_folders: None) -> None:  # noqa: F811
    """A coding agent can make one in its turn, and the undo must not be gone for it."""
    _write(tmp_path, {"app.js": "one\n", "lib/src/a.js": "a\n"})
    _repository(tmp_path / "lib", commit=True)
    shadow, run = _began(tmp_path)
    _write(tmp_path, {"app.js": "two\n"})
    link(tmp_path / to / "loop", tmp_path / to)
    link(tmp_path / to / "loop2", tmp_path / to)
    shadow.snapshot(f"{run}/1")

    said = _restored(tmp_path, run)

    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert '"lib/"' in said.partition(NOT_BACK)[2] and NOT_READ not in said  # the link is new, and is not entered


@windows
def test_what_is_behind_a_junction_in_such_a_folder_is_not_looked_at(tmp_path: Path, link: Link) -> None:  # noqa: F811
    root = tmp_path / "project"
    _write(tmp_path, {"elsewhere/a.js": "a\n"})
    _write(root, {"app.js": "one\n", "lib/.gitignore": ""})
    _repository(root / "lib", commit=True)
    _write(root, {"lib/.gitignore": "!linked/\n"})
    link(root / "lib" / "linked", tmp_path / "elsewhere")
    _shadow, run = _began(root)
    _write(tmp_path, {"elsewhere/a.js": "changed\n"})
    assert NOT_BACK not in _restored(root, run)


@windows
def test_a_repository_too_deep_for_git_stops_neither_a_snapshot_nor_a_restore(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _write(root, {"app.js": "one\n"})
    shadow, run = _began(root)
    _write(root, {"app.js": "two\n"})
    _repository(tmp_path / "made", commit=True)
    deep = root / "deep"
    while len(str(deep)) < 235:
        deep /= "d" * 30
    deep /= "e" * (275 - len(str(deep)) - 1)
    os.makedirs(_any_length(deep.parent))
    os.rename(tmp_path / "made", _any_length(deep))
    try:
        shadow.snapshot(f"{run}/1")
        said = _restored(root, run)
        assert (root / "app.js").read_text(encoding="utf-8") == "one\n"
        assert '"deep/' in said.partition(NOT_READ)[2]
    finally:
        os.rename(_any_length(deep), tmp_path / "made")  # or pytest cannot clear it away


def _unreadable(monkeypatch: pytest.MonkeyPatch, folder: str, meanwhile: Callable[[Path], object] = lambda _path: None) -> None:
    """git fails in ``folder``."""
    asked = ShadowRepo._git

    def refused(self: ShadowRepo, *args: str, **kwargs: Any) -> str:
        tree = kwargs.get("tree")
        if tree is not None and Path(tree).name == folder:
            meanwhile(Path(tree))
            raise SnapshotError("git ls-files failed: [WinError 267] The directory name is invalid")
        return asked(self, *args, **kwargs)

    monkeypatch.setattr(ShadowRepo, "_git", refused)


@pytest.mark.parametrize("when", ["before and after", "before", "after"])
def test_a_folder_that_could_not_be_read_is_not_said_to_be_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit=True)
    if when != "after":
        _unreadable(monkeypatch, "lib")
    _shadow, run = _began(tmp_path)
    if when == "before":
        monkeypatch.undo()
    elif when == "after":
        _unreadable(monkeypatch, "lib")
    _write(tmp_path, {"app.js": "two\n"})
    said = _restored(tmp_path, run)
    assert '"lib/"' in said.partition(NOT_READ)[2] and NOT_BACK not in said
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"


def test_one_folder_that_cannot_be_read_does_not_hide_a_change_beside_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _repository(tmp_path / "lib", commit=True)
    _repository(tmp_path / "lib" / "inner", commit=True)
    _unreadable(monkeypatch, "inner")
    shadow, run = _began(tmp_path)
    _write(tmp_path, {"lib/x.js": "two\n"})
    shadow.snapshot()
    assert shadow.changed_inside(_first(shadow, run)) == ["lib/"] and shadow.unread_inside() == ["lib/"]


def test_a_folder_that_goes_while_it_is_listed_is_a_folder_that_is_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "project"
    _write(root, {"app.js": "one\n"})
    _repository(root / "lib", commit=True)
    shadow, run = _began(root)
    _unreadable(monkeypatch, "lib", lambda path: path.rename(tmp_path / "away"))
    shadow.snapshot(f"{run}/1")
    assert shadow.repositories() == {}
    monkeypatch.undo()
    assert '"lib/"' in _restored(root, run).partition(NOT_BACK)[2]


@pytest.mark.anyio
async def test_a_run_says_of_a_folder_it_could_not_read_that_it_does_not_know(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    _repository(project / "lib", commit=True)
    _unreadable(monkeypatch, "lib")
    outcome, _model, events = await _run(project, lambda _root: None)
    assert outcome.terminal == "succeeded", outcome.reason
    assert [line for line in events if "could not be read" in line.lower() and "lib/" in line]
    assert "Could not be read" in " ".join(outcome.caveats) and "lib/" in " ".join(outcome.caveats)  # which a pull request says too


# -- a repository made in a folder the snapshots hold ------------------------------------------------------------------


def test_a_restore_says_that_the_git_folder_the_agent_made_stays(tmp_path: Path, commit: bool) -> None:
    _write(tmp_path, {"app.js": "one\n", "src/x.js": "one\n"})
    shadow, run = _began(tmp_path)
    _repository(tmp_path / "src", commit)
    _write(tmp_path, {"src/x.js": "two\n"})
    shadow.snapshot(f"{run}/1")
    said = _restored(tmp_path, run)
    assert (tmp_path / "src" / ".git").is_dir()
    assert '"src/.git"' in said


# -- a run that was stopped and goes on --------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("killed", [False, True], ids=["stopped", "killed"])
async def test_what_the_first_half_of_a_turn_changed_in_it_is_named_when_the_run_goes_on(tmp_path: Path, no_page: None, killed: bool) -> None:  # noqa: F811
    import asyncio

    project = copy_todo(tmp_path)
    _repository(project / "lib", commit=True)
    first = _CutOff([], writes={"lib/x.js": "two\n", "helper.js": "// half\n"}, killed=killed)
    running = asyncio.create_task(_controller(project, first).run(contract(project)))
    if not killed:
        await wait_in_run(first.started, running, project)
        running.cancel()
    with pytest.raises(Killed if killed else asyncio.CancelledError):
        await running

    outcome = await _controller(project, _Continues([SECOND_HALF], known={SESSION})).resume(_run_id(project))

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == ["lib/"] and outcome.attempts[0].outside_changes == ["lib/"]


@pytest.mark.anyio
async def test_a_run_killed_right_after_the_turn_names_it_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_page: None) -> None:  # noqa: F811
    """What was there before the turn was in the memory of the process that is gone."""
    project = copy_todo(tmp_path)
    _repository(project / "lib", commit=True)
    taken = ShadowRepo.snapshot

    def dies(self: ShadowRepo, ref: str | None = None, *args: Any, **kwargs: Any) -> str:
        if ref is not None and ref.endswith("/1"):
            raise Killed
        return taken(self, ref, *args, **kwargs)

    with monkeypatch.context() as patched, pytest.raises(Killed):
        patched.setattr(ShadowRepo, "snapshot", dies)
        await _controller(project, _CutOff([{**SECOND_HALF, "lib/x.js": "two\n"}], at=9)).run(contract(project))

    agent = _Continues([], known={SESSION})
    outcome = await _controller(project, agent).resume(_run_id(project))

    assert outcome.terminal == "succeeded", outcome.reason
    assert agent.prompts == []  # the turn was over
    assert outcome.outside_changes == ["lib/"] and outcome.attempts[0].outside_changes == ["lib/"]


def _controller(project: Path, agent: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=0, plan=False), runner=_Says(True), model=AgentScript())


def _run_id(project: Path) -> str:
    [run] = [path for path in (project / ".contexer" / "runs").iterdir() if (path / "checkpoint.sqlite").is_file()]
    return run.name
