"""A SQLite database with any name goes back with its log (#390).

SQLite does not care what a database is called. One named `store.db3`, or `data/store`, was an ordinary file to a
snapshot, so where an ignore file names its log, a restore put the older database beside the newer log.
Real databases, real git; what plays the app is another process that is killed, so that its rows are in the log alone.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from contexer.checkpoint import ShadowRepo, databases
from contexer.checkpoint.sqlitefile import STARTS_WITH
from tests.loop_helpers import copy_todo
from tests.test_going_back import _began, _first, _restored, _run, no_page  # noqa: F401  (no_page is a fixture)

NAMES = ["store.db3", "data/store"]
LOGS = "*-wal\n*-shm\n*-journal\n"
PROGRAM = (
    "import os, sqlite3, sys\n"
    "c = sqlite3.connect(sys.argv[1], isolation_level=None); c.execute('pragma journal_mode=' + sys.argv[3]).fetchall()\n"
    "c.executescript(sys.argv[2])\n"
    "if sys.argv[4] == 'kill': os._exit(1)\n"
    "c.close()\n"
)
EDITS = "update notes set text = 'new ' || text where rowid % 5 = 0"
ENDS = ("-wal", "-journal", "-shm")
MIGRATION = "create table later(x); create index by_text on notes(text)"


def _rows(count: int, text: str) -> str:
    return f"with recursive n(i) as (select 1 union all select i + 1 from n where i < {count}) insert into notes select '{text}' from n"


def _sql(path: Path, sql: str, end: str = "close", mode: str = "wal") -> None:
    subprocess.run([sys.executable, "-c", PROGRAM, str(path), sql, mode, end], check=False)


def _project(root: Path, name: str, ignored: str = LOGS, mode: str = "wal") -> Path:
    (root / ".gitignore").write_text(ignored, encoding="utf-8")
    (root / "app.js").write_text("1\n", encoding="utf-8")
    path = root / name
    path.parent.mkdir(exist_ok=True)
    _sql(path, f"create table notes(text); {_rows(300, 'old' * 30)}", mode=mode)
    return path


def _read(path: Path) -> tuple[int, int]:
    """How many rows there are and how many are new; the database must be whole."""
    reader = sqlite3.connect(path)
    try:
        assert reader.execute("pragma integrity_check").fetchall() == [("ok",)]
        return reader.execute("select count(*), coalesce(sum(text like 'new%'), 0) from notes").fetchone()
    finally:
        reader.close()


@pytest.mark.parametrize("ignored", [LOGS, ""], ids=["logs ignored", "nothing ignored"])
@pytest.mark.parametrize("name", NAMES)
def test_a_database_goes_back_with_the_rows_that_were_in_its_log(tmp_path: Path, name: str, ignored: str) -> None:
    path = _project(tmp_path, name, ignored)
    _sql(path, _rows(40, "before"), end="kill")
    shadow, run = _began(tmp_path)
    _sql(path, MIGRATION)
    _sql(path, EDITS, end="kill")
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == [name]
    assert "-wal" not in shadow.diff(_first(shadow, run), after) and shadow.created_paths(_first(shadow, run), after) == []

    _restored(tmp_path, run)  # another process, which learns of the database by itself
    assert _read(path) == (340, 0)

    _restored(tmp_path, run, "--undo")
    assert _read(path) == (340, 68)


@pytest.mark.parametrize("gone", [False, True], ids=["changed", "deleted"])
@pytest.mark.parametrize("name", NAMES)
def test_a_log_made_after_the_snapshot_does_not_stay_beside_the_older_database(tmp_path: Path, name: str, gone: bool) -> None:
    """The snapshot holds the database alone: then nothing but its bytes says what it is."""
    path = _project(tmp_path, name)
    _shadow, run = _began(tmp_path)
    _sql(path, MIGRATION)
    _sql(path, EDITS, end="kill")
    if gone:
        path.unlink()

    _restored(tmp_path, run)

    assert _read(path) == (300, 0)


@pytest.mark.parametrize("name", NAMES)
def test_a_journal_goes_back_with_the_database_it_repairs(tmp_path: Path, name: str) -> None:
    path = _project(tmp_path, name, mode="delete")
    _sql(path, f"pragma cache_size=5; begin; {_rows(3000, 'new' * 30)}; {EDITS}", end="kill", mode="delete")
    assert path.with_name(f"{path.name}-journal").stat().st_size > 0
    _shadow, run = _began(tmp_path)
    _sql(path, "select count(*) from notes", mode="delete")
    _restored(tmp_path, run)
    assert _read(path) == (300, 0)


def test_one_made_after_the_snapshot_goes_with_its_log_and_comes_back(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text(LOGS, encoding="utf-8")
    _shadow, run = _began(tmp_path)
    path = tmp_path / "store.db3"
    _sql(path, f"create table notes(text); {_rows(300, 'new')}", end="kill")
    _restored(tmp_path, run)
    assert not list(tmp_path.glob("store.db3*"))
    _restored(tmp_path, run, "--undo")
    assert _read(path) == (300, 300)


def test_a_file_that_is_no_database_goes_back_like_any_other(tmp_path: Path) -> None:
    for name in ("notes", "notes-journal"):
        (tmp_path / name).write_text("mine\n", encoding="utf-8", newline="\n")
    shadow, run = _began(tmp_path)
    (tmp_path / "notes").write_text("changed\n", encoding="utf-8", newline="\n")
    (tmp_path / "notes-wal").write_text("made\n", encoding="utf-8", newline="\n")
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == ["notes", "notes-wal"]
    _restored(tmp_path, run)
    assert {path.name: path.read_text(encoding="utf-8") for path in tmp_path.glob("notes*")} == {"notes": "mine\n", "notes-journal": "mine\n"}


def test_a_database_that_was_ignored_when_the_run_began_stays_out_with_its_log(tmp_path: Path) -> None:
    path = _project(tmp_path, "store.db3", "store.db3*\n")
    shadow, run = _began(tmp_path)
    _sql(path, _rows(5, "new"), end="kill")
    (tmp_path / ".gitignore").write_text("", encoding="utf-8")
    assert sorted(shadow.paths(shadow.snapshot(f"{run}/1"))) == [".gitignore", "app.js"]
    _restored(tmp_path, run)
    assert _read(path) == (305, 5)


def test_only_a_file_with_a_log_beside_it_is_looked_into(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _project(tmp_path, "store.db3")
    for number in range(30):
        (tmp_path / f"page{number}.js").write_text("1\n", encoding="utf-8")
    _sql(path, _rows(5, "new"), end="kill")
    looked: list[str] = []
    asked = databases.is_sqlite

    def counted(path: Path) -> bool:
        looked.append(path.name)
        return asked(path)

    monkeypatch.setattr(databases, "is_sqlite", counted)
    ShadowRepo(tmp_path).snapshot()
    assert set(looked) == {"store.db3"}


# -- a neighbour is a log by its own bytes --------------------------------------------------------------------------------


@pytest.mark.parametrize("end", ENDS)
def test_a_file_that_is_only_called_like_a_log_is_a_file_like_any_other(tmp_path: Path, end: str) -> None:
    """`fix` begins as a database does, and what is beside it is a person's text."""
    (tmp_path / "fix").write_bytes(STARTS_WITH)
    beside = tmp_path / f"fix{end}"
    beside.write_bytes(b"mine\n")
    shadow, run = _began(tmp_path)
    assert sorted(shadow.paths(_first(shadow, run))) == ["fix", f"fix{end}"]
    (tmp_path / "fix").write_bytes(STARTS_WITH + b"more")
    beside.write_bytes(b"changed\n")
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == ["fix", f"fix{end}"]
    assert "+changed" in shadow.diff(_first(shadow, run), after)

    _restored(tmp_path, run)
    assert (tmp_path / "fix").read_bytes() == STARTS_WITH and beside.read_bytes() == b"mine\n"


@pytest.mark.parametrize("end", ENDS)
def test_such_a_file_made_during_a_run_is_in_its_diff(tmp_path: Path, end: str) -> None:
    (tmp_path / "app.js").write_text("1\n", encoding="utf-8")
    shadow, run = _began(tmp_path)
    (tmp_path / "fix").write_bytes(STARTS_WITH)
    (tmp_path / f"fix{end}").write_bytes(b"made\n")
    after = shadow.snapshot(f"{run}/1")
    assert shadow.created_paths(_first(shadow, run), after) == ["fix", f"fix{end}"]


def test_a_text_beside_a_database_with_a_real_log_stays_where_it_is(tmp_path: Path) -> None:
    path = _project(tmp_path, "store.db3")
    (tmp_path / ".gitignore").write_text("", encoding="utf-8")
    text = tmp_path / "store.db3-journal"
    _shadow, run = _began(tmp_path)
    _sql(path, _rows(5, "new"), end="kill")
    text.write_bytes(b"mine\n")
    shadow = ShadowRepo(tmp_path, run)
    after = shadow.snapshot(f"{run}/1")
    assert shadow.changed_paths(_first(shadow, run), after) == ["store.db3", "store.db3-journal"]
    _restored(tmp_path, run)  # made since the snapshot, so it goes as every file does, and comes back
    assert not text.exists()
    _restored(tmp_path, run, "--undo")
    assert text.read_bytes() == b"mine\n"
    text.unlink()
    assert _read(path) == (305, 5)


def test_an_ignored_text_beside_a_database_is_not_deleted_with_its_log(tmp_path: Path) -> None:
    path = _project(tmp_path, "store.db3")
    text = tmp_path / "store.db3-journal"
    _shadow, run = _began(tmp_path)
    _sql(path, _rows(5, "new"), end="kill")
    text.write_bytes(b"mine\n")  # only now: SQLite deletes such a file when it opens the database
    _restored(tmp_path, run)
    assert text.read_bytes() == b"mine\n"
    text.unlink()
    assert _read(path) == (300, 0)


@pytest.mark.parametrize(
    ("end", "begins", "is_one"),
    [
        ("-wal", "377f0682", True),
        ("-wal", "377f0683", True),
        ("-wal", "d9d505f920a163d7", False),
        ("-journal", "d9d505f920a163d7", True),
        ("-journal", "0000000000000000", True),
        ("-journal", "00000000", False),
        ("-journal", "377f0682", False),
        ("-wal", "", True),
        ("-journal", "", True),
    ],
)
def test_what_a_log_begins_with(tmp_path: Path, end: str, begins: str, is_one: bool) -> None:
    (tmp_path / "log").write_bytes(bytes.fromhex(begins))
    assert databases.is_log(tmp_path / "log", end) is is_one


@pytest.mark.anyio
async def test_a_log_that_no_commit_will_hold_is_named(tmp_path: Path, no_page: None) -> None:  # noqa: F811
    """The rows are in the log alone. The commit has the database without them, so the pull request is a draft."""
    project = copy_todo(tmp_path)
    path = project / "store.db3"
    _sql(path, f"create table notes(text); {_rows(300, 'old')}")
    outcome, _model, _events = await _run(project, lambda _root: _sql(path, _rows(5, "new"), end="kill"))
    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == ["store.db3-wal"]


@pytest.mark.anyio
async def test_a_log_that_is_as_it_was_is_not_named(tmp_path: Path, no_page: None) -> None:  # noqa: F811
    project = copy_todo(tmp_path)
    path = project / "store.db3"
    _sql(path, f"create table notes(text); {_rows(300, 'old')}", end="kill")
    outcome, _model, _events = await _run(project, lambda _root: None)
    assert outcome.terminal == "succeeded" and outcome.outside_changes == []


# -- what is there now decides ---------------------------------------------------------------------------------------------

_LOG_BYTES = {"-wal": bytes.fromhex("377f0682") + bytes(28), "-journal": bytes.fromhex("d9d505f920a163d7") + bytes(20), "-shm": (3007000).to_bytes(4, "little") + bytes(28)}


@pytest.mark.parametrize("empty", [True, False], ids=["empty", "a real log"])
@pytest.mark.parametrize("end", ENDS)
def test_a_text_that_takes_the_place_of_a_log_is_a_file_like_any_other(tmp_path: Path, end: str, empty: bool) -> None:
    """One turn makes the log, and the next one of the same run writes a text under its name."""
    (tmp_path / "app.js").write_text("1\n", encoding="utf-8")
    shadow, run = _began(tmp_path)
    (tmp_path / "d").write_bytes(STARTS_WITH)
    for log in {"-wal", end}:
        (tmp_path / f"d{log}").write_bytes(b"" if empty else _LOG_BYTES[log])
    one = shadow.snapshot(f"{run}/1")
    (tmp_path / f"d{end}").write_bytes(b"mine\n")
    two = shadow.snapshot(f"{run}/2")

    for asked in (shadow, ShadowRepo(tmp_path, run)):  # the run itself, and one that goes on in another process
        assert asked.changed_logs(one, two) == []  # the commit gets it, so nothing is missing there
        assert asked.changed_paths(one, two) == [f"d{end}"]
        assert asked.changed_paths(_first(shadow, run), two) == ["d", f"d{end}"]
        assert asked.created_paths(_first(shadow, run), two) == ["d", f"d{end}"]
        assert "+mine" in asked.diff(_first(shadow, run), two)
        assert f"d{end}" in asked.paths(asked.with_files(_first(shadow, run), two, [f"d{end}"]))

    _restored(tmp_path, run, "--attempt", "1")
    there = tmp_path / f"d{end}"
    assert not there.exists() or there.read_bytes() != b"mine\n"
    _restored(tmp_path, run, "--undo")
    assert there.read_bytes() == b"mine\n"


@pytest.mark.parametrize("pairs", [False, True], ids=["alone", "each beside a file"])
def test_many_files_that_are_called_like_a_log_cost_no_git_call_each(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pairs: bool) -> None:
    for number in range(30):
        (tmp_path / f"{number}-journal").write_text(f"entry {number}\n", encoding="utf-8")
        if pairs:
            (tmp_path / f"{number}").write_text(f"file {number}\n", encoding="utf-8")
    _shadow, run = _began(tmp_path)
    (tmp_path / "0-journal").write_text("changed\n", encoding="utf-8")
    asked, calls = ShadowRepo._git, list[str]()

    def counted(self: ShadowRepo, *args: str, **kwargs: Any) -> str:
        calls.append(args[0])
        return asked(self, *args, **kwargs)

    monkeypatch.setattr(ShadowRepo, "_git", counted)
    shadow = ShadowRepo(tmp_path, run)
    shadow.restore(_first(shadow, run))
    assert (tmp_path / "0-journal").read_text(encoding="utf-8") == "entry 0\n"
    assert calls.count("checkout-index") <= 1 and len(calls) < 40
