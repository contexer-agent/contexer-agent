"""Going back deletes or writes over only what a snapshot holds. What it does not hold stays as it is and is named.

What git ignored when a run began is in none of its snapshots, whatever an ignore file says later; nor is what lies
behind a junction the run made. A project's runs, snapshots, git, databases and junctions are real here; no test needs a
browser. Every folder "outside" is under pytest's `tmp_path`, and every junction is removed with `os.rmdir`, which
never touches what is behind it.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.checkpoint import ShadowRepo, SnapshotError
from contexer.checkpoint.there import is_junction
from contexer.cli import app as cli
from contexer.contract.runrecord import read_record
from contexer.controller import RunOutcome, RunSettings
from contexer.evidence.rundir import RunDir
from contexer.graph import GraphController
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.runner import CheckRunner
from tests.fakes import AgentScript
from tests.loop_helpers import GOOD_JS, contract, copy_todo
from tests.test_issue_flow import git

PRIVATE = "what the person keeps\n"
Link = Callable[[Path, Path], None]


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")


def _any_length(path: Path) -> str:
    return f"\\\\?\\{path}" if os.name == "nt" else str(path)


def _is_link(path: Path) -> bool:
    try:
        found = os.lstat(_any_length(path))
    except OSError:
        return False
    return path.is_symlink() or getattr(found, "st_reparse_tag", 0) == 0xA0000003


def _files(root: Path) -> dict[str, str]:
    """Every file under ``root`` with its text; no link is entered."""
    found: dict[str, str] = {}
    for folder, folders, names in os.walk(root):
        folders[:] = [name for name in folders if name not in (".git", ".contexer") and not _is_link(Path(folder) / name)]
        for name in names:
            path = Path(folder) / name
            found[path.relative_to(root).as_posix()] = path.read_bytes().decode("latin-1")
    return found


def _began(root: Path) -> tuple[ShadowRepo, str]:
    """A run that began in ``root`` as every run does: its first snapshot and its record are there. (Its snapshots, its id.)"""
    controller = GraphController(root, ScriptedAgent([]), RunSettings(review=False))
    ctx = controller._context(RunDir.create(root))
    controller.initial_state(ctx, goal="g", contract_id="")
    return ctx.shadow, ctx.run.run_id


def _names(shadow: ShadowRepo, commit: str) -> list[str]:
    return sorted(shadow.paths(commit))


def _first(shadow: ShadowRepo, run: str) -> str:
    commit = shadow.resolve(f"{run}/0")
    assert commit is not None
    return commit


def _restored(root: Path, run: str, *which: str) -> str:
    """What `contexer restore` says; it is another process than the run's."""
    done = CliRunner().invoke(cli, ["restore", run, *(which or ("--attempt", "0")), "--dir", str(root)])
    assert done.exit_code == 0, done.output
    assert "Files restored" in done.output
    return re.sub(r"\s+", " ", done.output)


def _add(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("pragma journal_mode=wal")
    connection.execute("create table if not exists notes(text)")
    connection.execute("insert into notes values(?)", (text,))
    connection.commit()
    connection.close()


def _rows(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [text for (text,) in connection.execute("select text from notes")]
    finally:
        connection.close()


# -- what git ignored when the run began, and an ignore file lets in later ---------------------------------------------

LET_IN = [
    pytest.param("*.csv\n", "seed.csv", {".gitignore": "*.csv\n!*.csv\n"}, id="a kind of file"),
    pytest.param("*.csv\n", "seed.csv", {".gitignore": ""}, id="the rule deleted"),
    pytest.param("uploads/\n", "uploads/a.txt", {".gitignore": "uploads/\n!uploads/\n"}, id="a folder"),
    pytest.param("uploads/*\n", "uploads/a.txt", {".gitignore": "!uploads/\n!uploads/*\n!uploads/**\n"}, id="all in a folder"),
    pytest.param("*.csv\n", "data/in/a.csv", {"data/.gitignore": "!*.csv\n"}, id="in an ignore file of a folder"),
    pytest.param("", "dist/notes.txt", {".gitignore": "!dist/\n"}, id="what no snapshot holds by itself"),
    pytest.param("notes *.txt\n", "notes [1] ü.txt", {".gitignore": "!notes*\n"}, id="odd name"),
]


@pytest.mark.parametrize("repository", [False, True], ids=["no git", "git"])
@pytest.mark.parametrize(("rule", "path", "agent"), LET_IN)
def test_what_was_ignored_at_the_start_stays_out_and_stays(tmp_path: Path, rule: str, path: str, agent: dict[str, str], repository: bool) -> None:
    if repository:
        git(tmp_path, "init", "--quiet")
    _write(tmp_path, {".gitignore": rule, path: PRIVATE, "app.js": "one\n"})
    shadow, run = _began(tmp_path)
    before = _first(shadow, run)
    _write(tmp_path, {**agent, "app.js": "two\n", "new.js": "made\n"})

    after = shadow.snapshot(f"{run}/1")

    assert path not in _names(shadow, after) and shadow.changed_paths(before, after) == sorted({*agent, "app.js", "new.js"})
    assert PRIVATE.strip() not in shadow.diff(before, after)
    shadow.restore(before)
    assert _files(tmp_path) == {".gitignore": rule, path: PRIVATE, "app.js": "one\n"}
    shadow.restore(after)
    assert _files(tmp_path)[path] == PRIVATE and _files(tmp_path)["new.js"] == "made\n"


def test_the_command_goes_by_what_was_ignored_when_the_run_began(tmp_path: Path) -> None:
    """Another process, later: the lines that let the files in are still there when it looks at the project."""
    _write(tmp_path, {".gitignore": "*.db\nuploads/\n", "app.js": "one\n", "uploads/a.txt": PRIVATE})
    _add(tmp_path / "seed.db", "one")
    shadow, run = _began(tmp_path)
    _write(tmp_path, {".gitignore": "*.db\n!seed.db\n!uploads/\n", "app.js": "two\n", "uploads/later.txt": "uploaded while the run went on\n"})
    shadow.snapshot(f"{run}/1")

    said = _restored(tmp_path, run)

    now = _files(tmp_path)
    assert now["app.js"] == "one\n" and now["uploads/a.txt"] == PRIVATE and _rows(tmp_path / "seed.db") == ["one"]
    assert "uploads/later.txt" in now
    assert '"seed.db"' in said and '"uploads/"' in said and "ignored" in said
    _restored(tmp_path, run, "--undo")
    assert _files(tmp_path)["app.js"] == "two\n" and _files(tmp_path)["uploads/a.txt"] == PRIVATE


def test_the_log_of_a_database_that_is_left_out_is_left_out(tmp_path: Path) -> None:
    """The newest rows are in the `-wal`, which is not there before a program opens the database."""
    _write(tmp_path, {".gitignore": "*.db*\n", "app.js": "one\n"})
    _add(tmp_path / "seed.db", "one")
    shadow, run = _began(tmp_path)
    program = "import os, sqlite3, sys\nc = sqlite3.connect(sys.argv[1]); c.execute(\"insert into notes values('two')\"); c.commit(); os._exit(1)\n"
    subprocess.run([sys.executable, "-c", program, str(tmp_path / "seed.db")], check=False)  # killed, so the log stays
    assert (tmp_path / "seed.db-wal").stat().st_size
    _write(tmp_path, {".gitignore": "!*.db*\n"})

    assert _names(shadow, shadow.snapshot()) == [".gitignore", "app.js"]

    shadow.restore(_first(shadow, run))
    assert _rows(tmp_path / "seed.db") == ["one", "two"]


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="here `Seed.csv` and `seed.csv` are two files")
def test_the_same_file_in_other_letters_stays_out(tmp_path: Path) -> None:
    _write(tmp_path, {".gitignore": "*.csv\nuploads/\n", "seed.csv": PRIVATE, "uploads/a.txt": PRIVATE, "app.js": "one\n"})
    shadow, run = _began(tmp_path)
    os.rename(tmp_path / "seed.csv", tmp_path / "SEED.csv")
    os.rename(tmp_path / "uploads", tmp_path / "Uploads")
    _write(tmp_path, {".gitignore": "!*.csv\n!*.CSV\n!Uploads/\n"})
    assert _names(shadow, shadow.snapshot()) == [".gitignore", "app.js"]
    shadow.restore(_first(shadow, run))
    assert _files(tmp_path)["SEED.csv"] == PRIVATE and _files(tmp_path)["Uploads/a.txt"] == PRIVATE


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a second, short name for a file")
def test_the_short_name_of_what_was_ignored_is_the_same_folder(tmp_path: Path) -> None:
    import ctypes

    _write(tmp_path, {"app.js": "one\n", ".gitignore": "uploadsfolder/\n", "uploadsfolder/a.txt": PRIVATE, "a~1.txt": "one\n"})
    shadow, run = _began(tmp_path)
    name = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(tmp_path / "uploadsfolder"), name, 600)
    short = Path(name.value).name
    if short.casefold() in ("", "uploadsfolder"):
        pytest.skip("this drive keeps no short names")
    entry = f"100644,{shadow._entries()['app.js'][1]},{short}/a.txt"
    subprocess.run(["git", f"--git-dir={shadow.git_dir}", f"--work-tree={tmp_path}", "update-index", "--add", "--cacheinfo", entry], check=True)
    _write(tmp_path, {"app.js": "two\n", "a~1.txt": "two\n"})
    commit = shadow.snapshot(f"{run}/1")
    assert _names(shadow, commit) == [".gitignore", "app.js", "a~1.txt"] and PRIVATE.strip() not in shadow.diff(_first(shadow, run), commit)
    shadow.restore(_first(shadow, run))
    assert _files(tmp_path) == {"app.js": "one\n", ".gitignore": "uploadsfolder/\n", "uploadsfolder/a.txt": PRIVATE, "a~1.txt": "one\n"}


def test_what_a_repository_inside_the_project_holds_stays_out_when_it_is_none_any_more(tmp_path: Path) -> None:
    """git records which commit such a repository is on, and its files only once its `.git` is gone."""
    _write(tmp_path, {"app.js": "one\n", "lib/x.js": PRIVATE})
    for args in (["init", "--quiet"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "--quiet", "-m", "x"]):
        git(tmp_path / "lib", *args)
    shadow, run = _began(tmp_path)
    os.rename(tmp_path / "lib" / ".git", tmp_path.parent / f"{tmp_path.name}.git")
    after = shadow.snapshot(f"{run}/1")
    assert "lib/x.js" not in _names(shadow, after)
    shadow.restore(_first(shadow, run))
    assert _files(tmp_path)["lib/x.js"] == PRIVATE


def test_a_later_process_takes_no_word_from_a_file_in_the_project(tmp_path: Path) -> None:
    """The coding agent can write there: what it puts on a list would keep its own change out of every diff."""
    _write(tmp_path, {".gitignore": "*.csv\n", "app.js": "one\n", "seed.csv": PRIVATE})
    shadow, run = _began(tmp_path)
    for name in (shadow.git_dir / "info").iterdir():
        if name.is_file() and name.name != "exclude":
            name.write_text("/app.js\n", encoding="utf-8")
    was = ShadowRepo(tmp_path).tree()
    _write(tmp_path, {"app.js": "two\n"})
    assert ShadowRepo(tmp_path).tree() != was
    assert shadow.changed_paths(_first(shadow, run), shadow.snapshot(f"{run}/1")) == ["app.js"]


# -- what the run made, or the project keeps in git, goes back as before ------------------------------------------------


@pytest.mark.parametrize("repository", [False, True], ids=["no git", "git"])
@pytest.mark.parametrize(("made", "rule"), [("gen.txt", "gen.txt\n"), ("gen/a.txt", "gen/\n"), ("gen/a.txt", "gen/\n!gen/\n")])
def test_a_file_the_run_made_and_ignored_later_is_removed(tmp_path: Path, made: str, rule: str, repository: bool) -> None:
    if repository:
        git(tmp_path, "init", "--quiet")
    _write(tmp_path, {"app.js": "one\n"})
    shadow, run = _began(tmp_path)
    _write(tmp_path, {made: "made\n"})
    first = shadow.snapshot(f"{run}/1")
    _write(tmp_path, {".gitignore": rule, made: "made again\n"})
    second = shadow.snapshot(f"{run}/2")
    assert made in _names(shadow, first) and shadow.changed_paths(first, second) == sorted([".gitignore", made])

    _restored(tmp_path, run)
    assert _files(tmp_path) == {"app.js": "one\n"}
    shadow.restore(second)
    assert _files(tmp_path)[made] == "made again\n" and shadow.changed_paths(second, shadow.snapshot()) == []


def test_a_folder_that_holds_only_ignored_files_takes_what_the_run_makes(tmp_path: Path) -> None:
    _write(tmp_path, {".gitignore": "*.csv\n", "data/in/a.csv": PRIVATE, "app.js": "one\n"})
    shadow, run = _began(tmp_path)
    _write(tmp_path, {"data/in/schema.json": "{}"})
    assert shadow.changed_paths(_first(shadow, run), shadow.snapshot(f"{run}/1")) == ["data/in/schema.json"]
    shadow.restore(_first(shadow, run))
    assert _files(tmp_path).keys() == {".gitignore", "data/in/a.csv", "app.js"}


def test_what_a_person_stopped_ignoring_before_a_run_goes_back_with_it(tmp_path: Path) -> None:
    """The project keeps `seed.db` from the start of this run on. That an earlier run left it out is no matter."""
    _write(tmp_path, {".gitignore": "*.db\ndata/\n", "app.js": "one\n", "data/a.txt": "one\n"})
    _add(tmp_path / "seed.db", "one")
    _began(tmp_path)
    _write(tmp_path, {".gitignore": "*.db\n!seed.db\ndata/\n!data/\n"})  # the person

    shadow, run = _began(tmp_path)
    before = _first(shadow, run)
    assert _names(shadow, before) == [".gitignore", "app.js", "data/a.txt", "seed.db"]
    _write(tmp_path, {"data/a.txt": "two\n", "data/b.txt": "made\n"})
    _add(tmp_path / "seed.db", "two")
    assert shadow.changed_paths(before, shadow.snapshot(f"{run}/1")) == ["data/a.txt", "data/b.txt", "seed.db"]
    said = _restored(tmp_path, run)
    assert _rows(tmp_path / "seed.db") == ["one"] and _files(tmp_path)["data/a.txt"] == "one\n" and "data/b.txt" not in _files(tmp_path)
    assert "Left as" not in said


# -- what stands where the snapshot has something else -----------------------------------------------------------------


def _replaced(root: Path, held: dict[str, str], goes: str, there: dict[str, str]) -> str:
    """A run began with ``held``, and a later one without ``goes``. Then the person puts ``there`` in its place. The first run's id."""
    _write(root, {"app.js": "one\n", **held})
    _shadow, run = _began(root)
    os.rename(root / goes, root.parent / f"{root.name}-away")
    _began(root)
    _write(root, {**there, "app.js": "two\n"})
    return run


@pytest.mark.parametrize(
    ("held", "goes", "there", "named"),
    [
        pytest.param({"data": "a file\n"}, "data", {"data/a.txt": PRIVATE, ".gitignore": "data/\n"}, "data", id="a folder for a file"),
        pytest.param({"data": "a file\n"}, "data", {"data/in/a.csv": PRIVATE, "data/b.txt": "b\n", ".gitignore": "*.csv\n"}, "data", id="one file in a folder"),
        pytest.param({"data": "a file\n"}, "data", {"data/.env": PRIVATE}, "data", id="a secret file in a folder"),
        pytest.param({"a.db": "a file\n", ".gitignore": "!a.db\n"}, "a.db", {"a.db/a.txt": PRIVATE, ".gitignore": "a.db/\n"}, "a.db", id="a folder for a database"),
        pytest.param({"data/x.txt": "x\n", "data/y.txt": "y\n"}, "data", {"data": PRIVATE, ".gitignore": "data\n"}, "data", id="a file for a folder"),
        pytest.param({"notes.txt": "n\n"}, "notes.txt", {"notes.txt": PRIVATE, ".gitignore": "notes.txt\n"}, "notes.txt", id="another file"),
    ],
)
def test_what_no_snapshot_holds_is_not_replaced(tmp_path: Path, held: dict[str, str], goes: str, there: dict[str, str], named: str) -> None:
    root = tmp_path / "app"
    run = _replaced(root, held, goes, there)
    before = _files(root)

    said = _restored(root, run)

    now = _files(root)
    private = {path: text for path, text in before.items() if text == PRIVATE}
    assert private and {path: now.get(path) for path in private} == private
    assert now["app.js"] == "one\n" and now.get(".gitignore") == held.get(".gitignore")  # the rest goes back
    assert f'"{named}"' in said and "not put back" in said.lower()
    _restored(root, run, "--undo")
    assert _files(root) == before


def test_nor_is_it_when_nobody_noted_what_was_there_when_the_run_began(tmp_path: Path) -> None:
    """A run of 0.11.1 has no such record, and one of any version may have lost it."""
    root = tmp_path / "app"
    run = _replaced(root, {"data": "a file\n"}, "data", {"data/a.txt": PRIVATE, ".gitignore": "data/\n"})
    [record] = [path for path in Path(os.environ["CONTEXER_HOME"]).glob("runs/*/*.json") if path.stem == run]
    record.unlink()
    assert '"data"' in _restored(root, run)
    record.write_text("{", encoding="utf-8")
    assert "cannot be read" in _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "data/a.txt": PRIVATE}


def test_what_is_the_same_as_in_the_snapshot_is_not_named(tmp_path: Path) -> None:
    root = tmp_path / "app"
    run = _replaced(root, {"notes.txt": PRIVATE}, "notes.txt", {"notes.txt": PRIVATE, ".gitignore": "notes.txt\n"})
    said = _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "notes.txt": PRIVATE} and "notes.txt" not in said


def test_a_file_that_the_snapshot_before_the_restore_holds_comes_back_with_undo(tmp_path: Path) -> None:
    """git goes on recording a file it knows, though a rule names it now: it is written over, and can be had again."""
    _write(tmp_path, {"app.js": "one\n", "notes.txt": "n\n"})
    _shadow, run = _began(tmp_path)
    _write(tmp_path, {"notes.txt": PRIVATE, ".gitignore": "notes.txt\n"})
    _restored(tmp_path, run)
    assert _files(tmp_path) == {"app.js": "one\n", "notes.txt": "n\n"}
    _restored(tmp_path, run, "--undo")
    assert _files(tmp_path)["notes.txt"] == PRIVATE


def test_a_folder_of_files_that_a_snapshot_holds_makes_room(tmp_path: Path) -> None:
    root = tmp_path / "app"
    run = _replaced(root, {"data": "a file\n"}, "data", {"data/a.txt": "a\n", "data/in/b.txt": "b\n"})
    (root / "data" / "empty").mkdir()
    said = _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "data": "a file\n"} and "not put back" not in said.lower()


def test_a_folder_that_cannot_be_read_stays_and_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "app"
    run = _replaced(root, {"data": "a file\n", "src/a.ts": "a\n"}, "data", {"data/a.txt": "a\n"})
    (root / "src" / "a.ts").unlink()
    scandir, lstat = os.scandir, os.lstat

    def refuses(real: Callable[..., Any], *names: str) -> Callable[..., Any]:
        def look(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            if str(path).replace("\\", "/").endswith(names):
                raise PermissionError(13, "refused", str(path))
            return real(path, *args, **kwargs)

        return look

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", refuses(scandir, "app/data"))
        patch.setattr(os, "lstat", refuses(lstat, "app/src/a.ts"))
        said = _restored(root, run)
    assert _files(root) == {"app.js": "one\n"}  # neither is written, and what the snapshot before the restore holds is gone
    assert 'Not put back: "data", "src/a.ts"' in said
    _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "data": "a file\n", "src/a.ts": "a\n"}


def test_nothing_is_deleted_when_git_cannot_say_what_is_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    shadow, run = _began(tmp_path)
    _write(tmp_path, {"app.js": "two\n", "new.js": "made\n"})
    shadow.snapshot(f"{run}/1")
    real = ShadowRepo._git

    def fails(self: ShadowRepo, *args: str, **kwargs: Any) -> str:
        if args[0] == "ls-files" and "--others" in args:
            raise SnapshotError("git ls-files failed: it was refused")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ShadowRepo, "_git", fails)
        done = CliRunner().invoke(cli, ["restore", run, "--attempt", "0", "--dir", str(tmp_path)])
    assert done.exit_code == 1 and "Not restored: git ls-files failed: it was refused" in re.sub(r"\s+", " ", done.output)
    assert _files(tmp_path) == {"app.js": "two\n", "new.js": "made\n"}


def test_a_folder_that_holds_a_database_with_its_logs_makes_room(tmp_path: Path) -> None:
    """The snapshot before the restore has the database and no `-shm`: SQLite makes that one anew."""
    root = tmp_path / "app"
    run = _replaced(root, {"data": "a file\n"}, "data", {"data/a.txt": "a\n", ".gitignore": "!*.db\n"})
    _add(root / "data" / "app.db", "a row")
    _write(root, {"data/app.db-shm": "left by a program that was ended"})
    _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "data": "a file\n"}


# -- what a program has open -------------------------------------------------------------------------------------------


@contextlib.contextmanager
def _held(path: Path) -> Iterator[None]:
    """A program has ``path`` open, so nothing can replace or delete it. Only Windows does that: elsewhere its folder says no."""
    if os.name == "nt":
        with open(path, "rb"):
            yield
        return
    if os.geteuid() == 0:  # type: ignore[attr-defined]
        pytest.skip("nothing is refused to this user")
    os.chmod(path.parent, 0o555)
    try:
        yield
    finally:
        os.chmod(path.parent, 0o755)


def _in_part(root: Path, run: str, *which: str) -> str:
    done = CliRunner().invoke(cli, ["restore", run, *which, "--dir", str(root)])
    said = re.sub(r"\s+", " ", done.output)
    assert done.exit_code == 1 and "Partly restored" in said and "in/open.js" in said and "Files restored" not in said
    assert "Close the program" in said and f"`contexer restore {run} --undo`" in said
    return said


def test_a_restore_that_git_could_not_finish_says_so_and_can_be_undone(tmp_path: Path) -> None:
    """git goes on with the other files, so it is not true that nothing was restored."""
    before = {"a.js": "one\n", "in/open.js": "one\n", "z.js": "one\n"}
    work = {"a.js": "two\n", "in/open.js": "two\n", "z.js": "two\n", "new.js": "made\n"}
    _write(tmp_path, before)
    _shadow, run = _began(tmp_path)
    _write(tmp_path, work)
    with _held(tmp_path / "in" / "open.js"):
        _in_part(tmp_path, run, "--attempt", "0")
    assert _files(tmp_path)["a.js"] == "one\n" and _files(tmp_path)["in/open.js"] == "two\n"
    _restored(tmp_path, run, "--undo")
    assert _files(tmp_path) == work
    _restored(tmp_path, run)
    assert _files(tmp_path) == before

    with _held(tmp_path / "in" / "open.js"):  # and the way back is not lost when it is the undo that stops
        _in_part(tmp_path, run, "--undo")
    _restored(tmp_path, run, "--undo")
    assert _files(tmp_path) == work


def test_a_file_the_run_made_that_cannot_be_deleted_is_named(tmp_path: Path) -> None:
    _write(tmp_path, {"app.js": "one\n"})
    _shadow, run = _began(tmp_path)
    _write(tmp_path, {"app.js": "two\n", "in/new.js": "made\n"})
    with _held(tmp_path / "in" / "new.js"):
        said = _restored(tmp_path, run)
    assert _files(tmp_path) == {"app.js": "one\n", "in/new.js": "made\n"}
    assert f"Files restored to {run} 0, except in/new.js." in said and "Not restored: in/new.js. A program has it open" in said
    _restored(tmp_path, run)
    assert _files(tmp_path) == {"app.js": "one\n"}


# -- junctions ---------------------------------------------------------------------------------------------------------

windows = pytest.mark.skipif(sys.platform != "win32", reason="only Windows has junctions")


@pytest.fixture
def link() -> Iterator[Link]:
    """Makes a junction at the first path to the second; each is removed again without a look at what is behind it."""
    made: list[Path] = []

    def make(at: Path, to: Path) -> None:
        import _winapi

        os.makedirs(_any_length(at.parent), exist_ok=True)
        _winapi.CreateJunction(str(to), _any_length(at))
        made.append(at)

    yield make
    for at in reversed(made):
        if _is_link(at):
            os.rmdir(_any_length(at))


@pytest.fixture
def shop(tmp_path: Path) -> tuple[Path, Path]:
    """A project, and a folder outside it."""
    root, outside = tmp_path / "shop", tmp_path / "elsewhere"
    _write(root, {".gitignore": "*.log\n", "app.js": "one\n", "src/a.ts": "a\n", "src/in/b.ts": "b\n", "readme": "read\n"})
    _write(outside, {"a.ts": PRIVATE, "in/b.ts": PRIVATE, "deep/er/c.txt": PRIVATE})
    return root, outside


@windows
@pytest.mark.parametrize("at", ["shared", "made/by/the/run", "/".join(["d" * 60] * 5)], ids=["short", "nested", "long"])
def test_a_folder_that_leads_out_of_the_project_is_in_no_snapshot_and_is_not_touched(shop: tuple[Path, Path], link: Link, at: str) -> None:
    root, outside = shop
    (shadow, run), there = _began(root), _files(outside)
    before = _first(shadow, run)
    link(root / at, outside)
    _write(root, {"app.js": "two\n"})

    after = shadow.snapshot(f"{run}/1")

    assert shadow.changed_paths(before, after) == ["app.js"] and PRIVATE.strip() not in shadow.diff(before, after)
    for commit, text in ((before, "one\n"), (after, "two\n"), (before, "one\n")):
        shadow.restore(commit)
        assert _files(outside) == there and _is_link(root / at) and _files(root)["app.js"] == text
    said = _restored(root, run, "--attempt", "1")
    assert _files(outside) == there and "a link to another folder" in said and at[:60] in said


def test_a_folder_the_disk_says_nothing_of_is_taken_for_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, {"src/a.ts": "a\n"})
    assert not is_junction(tmp_path / "src") and not is_junction(tmp_path / "src" / "a.ts") and not is_junction(tmp_path / "gone")

    def refuses(path: object, **_kwargs: object) -> os.stat_result:
        raise PermissionError(13, "refused", str(path))

    monkeypatch.setattr(os, "lstat", refuses)
    assert is_junction(tmp_path / "src")


@windows
def test_a_run_of_an_earlier_version_does_not_go_back_through_a_junction(shop: tuple[Path, Path], link: Link) -> None:
    """0.11.1 noted no links. Nothing behind this one was there when the snapshot was taken, so it is not of then."""
    root, outside = shop
    shadow = ShadowRepo(root)
    run = "20261225-101010-aaaa"
    shadow.snapshot(f"{run}/0")
    there = _files(outside)
    link(root / "shared", outside)
    _write(root, {"app.js": "two\n"})
    shadow.snapshot(f"{run}/1")

    said = _restored(root, run)
    assert _files(outside) == there and _files(root)["app.js"] == "one\n" and '"shared"' in said


@windows
def test_a_junction_behind_a_junction_and_one_into_the_project(shop: tuple[Path, Path], link: Link, tmp_path: Path) -> None:
    root, outside = shop
    further = tmp_path / "further"
    _write(further, {"d.txt": PRIVATE})
    shadow, run = _began(root)
    link(outside / "on", further)
    link(outside / "back", root / "src")
    link(root / "shared", outside)
    link(root / "also", root / "src")
    before, files = _first(shadow, run), _files(root)
    assert _names(shadow, shadow.snapshot()) == _names(shadow, before)
    shadow.restore(before)
    assert _files(further) == {"d.txt": PRIVATE} and _files(root) == files and _is_link(outside / "on")


@windows
@pytest.mark.parametrize("at", ["src", "SRC", "src/in"])
def test_a_junction_in_the_place_of_a_folder_of_the_project(shop: tuple[Path, Path], link: Link, at: str) -> None:
    """Nothing is written through it. The person hears what to do: it is their folder that is elsewhere now."""
    root, outside = shop
    (shadow, run), there = _began(root), _files(outside)
    away = root.parent / "moved"
    os.rename(root / at, away)
    link(root / at, outside)
    _write(root, {"app.js": "two\n"})
    after = shadow.snapshot(f"{run}/1")
    assert not [name for name in _names(shadow, after) if name.lower().startswith(f"{at.lower()}/")]

    said = _restored(root, run)
    assert _files(outside) == there and _is_link(root / at) and _files(root)["app.js"] == "one\n"
    assert "a link to another folder" in said and 'Not put back: "src' in said and "Move it away" in said

    os.rmdir(root / at)  # as it was told
    _restored(root, run)
    assert _files(root / "src") == {"a.ts": "a\n", "in/b.ts": "b\n"} and _files(outside) == there


@windows
def test_a_junction_in_the_place_of_a_file_of_the_project(shop: tuple[Path, Path], link: Link) -> None:
    """git makes room for the file by deleting the folder that has its name."""
    root, outside = shop
    (shadow, run), there = _began(root), _files(outside)
    (root / "readme").unlink()
    link(root / "readme", outside)
    (root / "app.js").unlink()
    link(root / "app.js" / "in" / "shared", outside)
    _write(root, {"app.js/x.txt": "x\n"})
    assert _names(shadow, shadow.snapshot()) == [".gitignore", "app.js/x.txt", "src/a.ts", "src/in/b.ts"]
    shadow.restore(_first(shadow, run))
    assert _files(outside) == there and _is_link(root / "readme") and _is_link(root / "app.js" / "in" / "shared")


@windows
def test_a_junction_that_was_there_goes_on_as_a_folder_of_the_project(shop: tuple[Path, Path], link: Link) -> None:
    root, outside = shop
    link(root / "lib", outside)
    link(root / "more", outside / "deep")
    shadow, run = _began(root)
    before = _first(shadow, run)
    assert {"lib/a.ts", "more/er/c.txt"} <= set(_names(shadow, before))
    _write(root, {"lib/a.ts": "the run's\n", "lib/new.ts": "the run's\n"})
    assert shadow.changed_paths(before, shadow.snapshot(f"{run}/1")) == ["lib/a.ts", "lib/new.ts"]
    said = _restored(root, run)
    assert (root / "lib" / "a.ts").read_text() == PRIVATE and not (root / "lib" / "new.ts").exists()
    assert _is_link(root / "more") and _files(outside)["deep/er/c.txt"] == PRIVATE and "a link to another folder" not in said


@windows
def test_a_junction_that_leads_elsewhere_since_the_start_is_the_runs(shop: tuple[Path, Path], link: Link, tmp_path: Path) -> None:
    root, outside = shop
    other = tmp_path / "other"
    _write(other, {"a.ts": PRIVATE, "own.txt": PRIVATE})
    link(root / "lib", outside)
    shadow, run = _began(root)
    os.rmdir(root / "lib")
    link(root / "lib", other)
    after = shadow.snapshot(f"{run}/1")
    assert not [name for name in _names(shadow, after) if name.startswith("lib/")]
    said = _restored(root, run)
    assert _files(other) == {"a.ts": PRIVATE, "own.txt": PRIVATE} and '"lib"' in said


@windows
def test_a_folder_that_was_a_junction_for_a_while_is_a_folder_again(shop: tuple[Path, Path], link: Link) -> None:
    root, outside = shop
    (shadow, run), there = _began(root), _files(outside)
    link(root / "shared", outside)
    shadow.snapshot(f"{run}/1")
    os.rmdir(root / "shared")
    _write(root, {"shared/mine.txt": "a folder of the project now\n"})
    assert shadow.changed_paths(_first(shadow, run), shadow.snapshot(f"{run}/2")) == ["shared/mine.txt"]
    shadow.restore(_first(shadow, run))
    assert not (root / "shared").exists() and _files(outside) == there


@windows
def test_no_number_of_junctions_stops_a_snapshot(shop: tuple[Path, Path], link: Link) -> None:
    root, outside = shop
    (shadow, run), there = _began(root), _files(outside)
    folder = "a folder with a name of some length, as they are in a real project/and/another/one"
    for number in range(700):
        link(root / folder / f"linked-{number}", outside)
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == []
    shadow.restore(_first(shadow, run))
    assert _files(outside) == there


@windows
def test_a_junction_beside_what_was_ignored_stays_with_it(shop: tuple[Path, Path], link: Link) -> None:
    root, outside = shop
    _write(root, {".gitignore": "uploads/\n", "uploads/a.txt": PRIVATE})
    link(root / "uploads" / "in", outside)
    link(root / "node_modules" / "ui", outside)
    (shadow, run), there = _began(root), _files(outside)
    _write(root, {".gitignore": "!uploads/\n!node_modules/\n!*\n"})
    link(root / "dist" / "ui", outside)
    before = _first(shadow, run)
    assert _names(shadow, shadow.snapshot()) == _names(shadow, before)
    shadow.restore(before)
    assert _files(outside) == there and all(_is_link(root / at) for at in ("uploads/in", "node_modules/ui", "dist/ui"))


@pytest.mark.parametrize("linked", [False, pytest.param(True, marks=windows)])
def test_an_undo_gives_back_what_was_there_with_the_rules_and_links_of_then(shop: tuple[Path, Path], link: Link, linked: bool) -> None:
    """The restore put the ignore file back, so what the undo finds is not ignored any more."""
    root, outside = shop
    (_shadow, run), there = _began(root), _files(outside)
    _write(root, {".gitignore": "*.log\nmade/\n", "made/a.txt": "the run's\n", "app.js": "two\n"})
    if linked:
        link(root / "made" / "in", outside)
        link(root / "shared", outside)
    work = _files(root)
    _restored(root, run)
    restored = _files(root)
    assert restored["app.js"] == "one\n"
    for then in (work, restored, work):
        _restored(root, run, "--undo")
        assert _files(root) == then and _files(outside) == there
    assert _is_link(root / "shared") is linked and _is_link(root / "made" / "in") is linked


@pytest.mark.parametrize(
    ("then", "now"),
    [("!mine/\n", "mine/\n"), ("mine/\n", "!mine/\n!mine/**\n")],
    ids=["ignored only at the undo", "ignored only when the run began"],
)
def test_no_undo_deletes_what_was_ignored_on_one_side_of_it(tmp_path: Path, then: str, now: str) -> None:
    """The restore and its undo turn the rule round, and a rule that lets a file in is stronger than what a snapshot left out."""
    _write(tmp_path, {".gitignore": then, "app.js": "one\n"} | ({} if then.startswith("!") else {"mine/a.txt": PRIVATE}))
    _shadow, run = _began(tmp_path)
    _write(tmp_path, {".gitignore": now, "app.js": "two\n", "mine/a.txt": PRIVATE})
    work = _files(tmp_path)
    _restored(tmp_path, run)
    restored = _files(tmp_path)
    assert restored == {".gitignore": then, "app.js": "one\n", "mine/a.txt": PRIVATE}
    for files in (work, restored, work):
        _restored(tmp_path, run, "--undo")
        assert _files(tmp_path) == files


def test_nor_what_was_ignored_on_neither_side_but_when_the_run_began(tmp_path: Path) -> None:
    _write(tmp_path, {".gitignore": "mine/\n", "app.js": "one\n", "mine/a.txt": PRIVATE})
    shadow, run = _began(tmp_path)
    _write(tmp_path, {".gitignore": "!mine/\n!mine/**\n", "app.js": "two\n"})
    shadow.snapshot(f"{run}/1")
    _write(tmp_path, {"app.js": "three\n"})
    work = _files(tmp_path)
    _restored(tmp_path, run, "--attempt", "1")
    _restored(tmp_path, run, "--undo")
    assert _files(tmp_path) == work


def test_a_symlink_the_run_made_goes_back_and_nothing_behind_it(tmp_path: Path) -> None:
    """git records where such a link points and never what is behind it, so a snapshot holds all that going back removes."""
    root, outside = tmp_path / "shop", tmp_path / "elsewhere"
    _write(root, {"app.js": "one\n", "src/a.ts": "a\n"})
    _write(outside, {"a.ts": PRIVATE, "b.ts": PRIVATE})
    shadow, run = _began(root)
    os.rename(root / "src", tmp_path / "moved")
    try:
        os.symlink(outside, root / "shared", target_is_directory=True)
        os.symlink(outside, root / "src", target_is_directory=True)
    except OSError:
        pytest.skip("this user cannot make a symlink")
    after = shadow.snapshot(f"{run}/1")
    assert _names(shadow, after) == ["app.js", "shared", "src"] and PRIVATE.strip() not in shadow.diff(_first(shadow, run), after)
    _restored(root, run)
    assert _files(root) == {"app.js": "one\n", "src/a.ts": "a\n"} and not (root / "shared").is_symlink()
    assert _files(outside) == {"a.ts": PRIVATE, "b.ts": PRIVATE}


# -- in a run ----------------------------------------------------------------------------------------------------------


class _Does(ScriptedAgent):
    """A coding agent that also does ``act`` in its first turn."""

    def __init__(self, act: Callable[[Path], None]) -> None:
        super().__init__([{"app.js": GOOD_JS + "// one\n"}, {"app.js": GOOD_JS + "// two\n"}])
        self.act = act

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        if not self.prompts:
            self.act(Path(workdir))
        return await super().run_turn(workdir, prompt, **kwargs)


class _Says(CheckRunner):
    """Every check passes, or none does, and no browser is started."""

    def __init__(self, passed: bool) -> None:
        super().__init__()
        self.passed = passed

    async def run(self, url: str, checks: Any, *_args: Any, **_kwargs: Any) -> list[CheckResult]:
        outcome = ExpectationOutcome(description="seen", passed=self.passed, reason="" if self.passed else "not there")
        return [CheckResult(criterion_id=cid, passed=self.passed, outcomes=[outcome]) for cid, _check in checks]


@pytest.fixture
def no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def loads(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True, status_code=200, page_title="Todo", visible_text="Todo")

    monkeypatch.setattr(PlaywrightObserver, "observe", loads)


async def _run(project: Path, act: Callable[[Path], None], passed: bool = True, repairs: int = 0) -> tuple[RunOutcome, AgentScript, list[str]]:
    model, said = AgentScript(), list[str]()
    settings = RunSettings(max_repair_rounds=repairs, plan=False)
    controller = GraphController(project, _Does(act), settings, runner=_Says(passed), model=model, on_detail=lambda event: said.append(event.message))
    return await controller.run(contract(project)), model, said


def _lets_in(root: Path) -> None:
    _write(root, {".gitignore": "!uploads/\n!*.csv\n"})


@pytest.mark.anyio
async def test_no_model_reads_what_was_ignored_when_the_run_began(tmp_path: Path, no_page: None) -> None:
    project = copy_todo(tmp_path)
    _write(project, {".gitignore": "uploads/\n*.csv\n", "uploads/a.txt": PRIVATE, "seed.csv": PRIVATE})

    outcome, model, said = await _run(project, _lets_in)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.changed_files == [".gitignore", "app.js"] and PRIVATE.strip() not in outcome.diff
    sent = [str(message.content) for calls in model.seen.values() for messages in calls for message in messages]
    assert model.seen["reviewer"] and not [text for text in sent if PRIVATE.strip() in text]
    [line] = [line for line in said if '"seed.csv"' in line]
    assert '"uploads/"' in line and "ignored" in line
    # A run that ended is still gone back from, by a command that has only its record.
    _write(project, {"seed.csv": PRIVATE + "more\n"})
    _restored(project, outcome.run_id)
    assert _files(project)["seed.csv"] == PRIVATE + "more\n" and _files(project)["uploads/a.txt"] == PRIVATE
    record = read_record(project, outcome.run_id)
    assert record is not None and not record.approved and not record.guard  # nothing a resume would take for an approval


@pytest.mark.anyio
async def test_a_run_that_goes_back_deletes_none_of_it(tmp_path: Path, no_page: None) -> None:
    project = copy_todo(tmp_path)
    _write(project, {".gitignore": "uploads/\n*.csv\n", "uploads/a.txt": PRIVATE, "seed.csv": PRIVATE})
    before = _files(project)

    outcome, _model, _said = await _run(project, _lets_in, passed=False)

    assert outcome.terminal != "succeeded"
    _restored(project, outcome.run_id)
    assert _files(project) == before


@windows
@pytest.mark.anyio
async def test_a_run_names_the_junction_its_agent_made(tmp_path: Path, link: Link, no_page: None) -> None:
    project, outside = copy_todo(tmp_path), tmp_path / "elsewhere"
    _write(outside, {"a.txt": PRIVATE})

    outcome, model, said = await _run(project, lambda root: link(root / "shared", outside))

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.changed_files == ["app.js"] and PRIVATE.strip() not in outcome.diff
    assert outcome.outside_changes == ["shared"] and "shared" in outcome.reason  # which makes a pull request a draft
    assert [line for line in said if '"shared"' in line and "a link to another folder" in line]
    assert not [1 for calls in model.seen.values() for messages in calls for m in messages if PRIVATE.strip() in str(m.content)]
    _restored(project, outcome.run_id)
    assert _files(outside) == {"a.txt": PRIVATE}


@windows
@pytest.mark.anyio
async def test_a_junction_is_a_change_of_the_turn_that_made_it_and_of_no_other(tmp_path: Path, link: Link, no_page: None) -> None:
    project, outside = copy_todo(tmp_path), tmp_path / "elsewhere"
    _write(outside, {"a.txt": PRIVATE})
    outcome, _model, _said = await _run(project, lambda root: link(root / "shared", outside), passed=False, repairs=1)
    assert [attempt.outside_changes for attempt in outcome.attempts] == [["shared"], []] and outcome.outside_changes == ["shared"]


@pytest.mark.anyio
async def test_a_run_that_goes_on_knows_what_was_ignored_when_it_began(tmp_path: Path, no_page: None) -> None:
    """The files that were let in before the stop are neither in the snapshot of the resume nor deleted by it."""
    import asyncio

    project = copy_todo(tmp_path)
    _write(project, {".gitignore": "uploads/\n*.csv\n", "uploads/a.txt": PRIVATE, "seed.csv": PRIVATE})
    started = asyncio.Event()

    class Stuck(_Does):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            self.act(Path(workdir))
            started.set()
            await asyncio.sleep(3600)

    settings = RunSettings(max_repair_rounds=0, plan=False, review=False)
    controller = GraphController(project, Stuck(_lets_in), settings, runner=_Says(True))
    task = asyncio.create_task(controller.run(contract(project)))
    await asyncio.wait_for(started.wait(), 60)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None
    run = controller.last_outcome.run_id
    _lets_in(project)  # still so when the run goes on

    outcome = await GraphController(project, _Does(_lets_in), settings, runner=_Says(True)).resume(run)

    assert outcome.terminal == "succeeded", outcome.reason
    assert PRIVATE.strip() not in outcome.diff and "seed.csv" not in outcome.changed_files
    shadow = ShadowRepo(project)
    held = {ref: shadow.paths(shadow.resolve(ref) or "") for ref in shadow.run_refs(run)}
    assert f"{run}/before-resume" in held and not [ref for ref, paths in held.items() if paths & {"seed.csv", "uploads/a.txt"}]
    assert _files(project)["seed.csv"] == PRIVATE and _files(project)["uploads/a.txt"] == PRIVATE
