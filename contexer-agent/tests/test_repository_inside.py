"""A git repository inside the project that is no submodule: it stops no run, and what changes in it is named (#466).

Real git. Contexer's snapshots hold no file of such a folder, and a restore leaves it as it is. Nothing here may change it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from contexer.checkpoint import ShadowRepo
from tests.loop_helpers import copy_todo
from tests.test_going_back import _began, _first, _names, _restored, _run, _write, no_page  # noqa: F401  (no_page is a fixture)
from tests.test_handoff_inert import git

WHO = ("-c", "user.name=t", "-c", "user.email=t@localhost")
NOT_BACK = "Not put back: "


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
    from contexer.checkpoint import SnapshotError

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
