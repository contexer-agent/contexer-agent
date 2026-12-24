"""A change to a local SQLite database is named while the app has it open, and a restore says it was not put back (#373).

SQLite in WAL mode writes to `app.sqlite-wal` while a program has the database open; `app.sqlite` stays as it was
until a checkpoint copies the rows into it. The dev server holds the database open during a coding turn, so a
migration the coding agent ran was named nowhere, and `contexer restore` said "Files restored" over it.

The databases here are real, and what plays the app holds a second connection, in some tests from another process.
"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.checkpoint import ShadowRepo
from contexer.checkpoint import outside as outside_module
from contexer.checkpoint.outside import changed, databases, fingerprint, keep_databases
from contexer.cli import app
from contexer.contract import ContractStore
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.graph.nodes import _flaky_on_the_same_files
from contexer.verification.checks import CheckResult, ExpectationOutcome
from tests.loop_helpers import COUNT_BUG_JS, GOOD_JS, copy_todo, fast_runner
from tests.test_repair_prompt import run_result

NAME = "data/app.sqlite"
RUN = "20261224-101010-aaaa"
LATER = "20261224-121212-bbbb"


def _create(root: Path, name: str = NAME, mode: str = "wal") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    made = sqlite3.connect(path)
    made.execute(f"pragma journal_mode={mode}")
    made.execute("create table notes(text)")
    made.executemany("insert into notes values(?)", [("one",), ("two",)])
    made.commit()
    made.close()
    return path


def _read(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("select * from notes").fetchall()
    return connection


def _add(path: Path, text: str = "three") -> None:
    connection = sqlite3.connect(path)
    connection.execute("insert into notes values(?)", (text,))
    connection.commit()
    connection.close()


@pytest.fixture
def held(tmp_path: Path) -> Iterator[tuple[Path, sqlite3.Connection]]:
    """A database in WAL mode that the app has open, as a dev server does during a coding turn."""
    path = _create(tmp_path)
    connection = _read(path)
    yield path, connection
    connection.close()


# -- what the fingerprint sees --------------------------------------------------------------------------------


def test_a_row_written_while_the_app_has_the_database_open_is_named(tmp_path: Path, held: tuple[Path, sqlite3.Connection]) -> None:
    path, _app = held
    before, main = fingerprint(tmp_path), path.read_bytes()

    _add(path)

    assert path.read_bytes() == main  # the row is in the -wal alone: what the fingerprint used to miss
    assert changed(before, fingerprint(tmp_path)) == [NAME]  # by the database's name, not the -wal's


def test_a_row_the_app_itself_writes_from_another_process_is_named(tmp_path: Path) -> None:
    """The dev server is another process and never closes its file: a folder's listing can lag behind such a file."""
    path = _create(tmp_path)
    program = (
        "import sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1]); c.execute('pragma synchronous=off'); c.execute('select * from notes').fetchall()\n"
        "print('open', flush=True); sys.stdin.readline()\n"
        "c.execute(\"insert into notes values('three')\"); c.commit(); print('wrote', flush=True); sys.stdin.readline()\n"
    )
    server = subprocess.Popen([sys.executable, "-c", program, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert server.stdin is not None and server.stdout is not None
    try:
        assert server.stdout.readline().strip() == "open"
        before = fingerprint(tmp_path)
        server.stdin.write("\n")
        server.stdin.flush()
        assert server.stdout.readline().strip() == "wrote"
        assert changed(before, fingerprint(tmp_path)) == [NAME]
    finally:
        server.communicate("\n", timeout=30)


def test_a_database_that_is_only_opened_and_read_is_not_named(tmp_path: Path) -> None:
    path = _create(tmp_path)
    before = fingerprint(tmp_path)

    _read(path).close()
    assert changed(before, fingerprint(tmp_path)) == []

    first = _read(path)
    assert Path(f"{path}-wal").is_file() and Path(f"{path}-shm").is_file()  # made by reading, the -wal empty
    second = _read(path)
    assert changed(before, fingerprint(tmp_path)) == []
    second.close()
    first.close()
    assert changed(before, fingerprint(tmp_path)) == []  # and both are gone again


def test_reading_a_database_that_was_left_in_the_middle_is_not_named(tmp_path: Path) -> None:
    """Contexer's checks wrote through the app, and the app was ended. The rows are in the -wal, and whoever opens the
    database next copies them into the main file as it closes: both files change and not a row does."""
    path = _create(tmp_path)
    program = "import os, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute(\"insert into notes values('three')\"); c.commit(); os._exit(1)"
    subprocess.run([sys.executable, "-c", program, str(path)], check=False)
    assert Path(f"{path}-wal").stat().st_size > 0
    before, main = fingerprint(tmp_path), path.read_bytes()

    reader = _read(path)
    assert reader.execute("select count(*) from notes").fetchone() == (3,)
    reader.close()

    assert path.read_bytes() != main and not Path(f"{path}-wal").exists()
    assert changed(before, fingerprint(tmp_path)) == []


@pytest.mark.parametrize("how", ["passive", "restart", "truncate"])
def test_a_checkpoint_alone_is_not_named_and_a_row_after_it_is(
    tmp_path: Path, held: tuple[Path, sqlite3.Connection], how: str
) -> None:
    path, app_connection = held
    _add(path)
    before = fingerprint(tmp_path)

    app_connection.execute(f"pragma wal_checkpoint({how})").fetchall()
    assert changed(before, fingerprint(tmp_path)) == []

    size = Path(f"{path}-wal").stat().st_size
    _add(path, "four!")  # the -wal starts again from its top: after a passive one its size stays what it was
    assert how == "truncate" or Path(f"{path}-wal").stat().st_size == size
    assert changed(before, fingerprint(tmp_path)) == [NAME]


def test_a_row_is_named_too_when_the_last_program_has_closed_the_database(tmp_path: Path) -> None:
    path = _create(tmp_path)
    before = fingerprint(tmp_path)
    _add(path)
    assert not Path(f"{path}-wal").exists()
    assert changed(before, fingerprint(tmp_path)) == [NAME]


def test_a_write_that_was_rolled_back_is_not_named(tmp_path: Path, held: tuple[Path, sqlite3.Connection]) -> None:
    path, app_connection = held
    before = fingerprint(tmp_path)
    app_connection.execute("insert into notes values('never')")
    app_connection.rollback()
    assert changed(before, fingerprint(tmp_path)) == []


def test_turning_wal_on_when_opening_is_not_a_change_to_the_data(tmp_path: Path) -> None:
    """Many apps do it each time they open their database. The first time it rewrites four fields of the header."""
    path = _create(tmp_path, mode="delete")
    before, main = fingerprint(tmp_path), path.read_bytes()
    connection = sqlite3.connect(path)
    assert connection.execute("pragma journal_mode=wal").fetchone() == ("wal",)
    assert path.read_bytes() != main
    assert changed(before, fingerprint(tmp_path)) == []
    connection.close()


@pytest.mark.parametrize("mode", ["delete", "truncate", "persist"])
def test_a_database_with_a_rollback_journal(tmp_path: Path, mode: str) -> None:
    path = _create(tmp_path, "prisma/dev.db", mode)  # `truncate` and `persist` leave the -journal there, with nothing in it
    before = fingerprint(tmp_path)
    assert list(before) == ["prisma/dev.db"]
    _read(path).close()
    assert changed(before, fingerprint(tmp_path)) == []

    writer = sqlite3.connect(path)
    writer.execute(f"pragma journal_mode={mode}")
    writer.execute("insert into notes values('three')")  # begun and not committed: nobody else can read it yet
    assert Path(f"{path}-journal").stat().st_size > 0 and changed(before, fingerprint(tmp_path)) == []
    writer.commit()
    writer.close()
    assert changed(before, fingerprint(tmp_path)) == ["prisma/dev.db"]


def test_a_database_that_appears_or_goes_is_named(tmp_path: Path) -> None:
    _create(tmp_path)
    before = fingerprint(tmp_path)
    _create(tmp_path, "new.sqlite3")
    (tmp_path / NAME).unlink()
    assert changed(before, fingerprint(tmp_path)) == [NAME, "new.sqlite3"]


def test_a_database_too_large_to_read_is_compared_by_size_and_time(
    tmp_path: Path, held: tuple[Path, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outside_module, "_MAX_READ", 1000)
    path, _app = held
    before = fingerprint(tmp_path)
    _read(path).close()
    assert changed(before, fingerprint(tmp_path)) == []
    _add(path)
    assert changed(before, fingerprint(tmp_path)) == [NAME]


def test_what_is_beside_a_database_is_read_only_when_it_is_a_file(tmp_path: Path) -> None:
    """A coding agent can put anything there. A pipe that nobody writes to would hold the run for ever."""
    path = _create(tmp_path)
    before = fingerprint(tmp_path)
    if hasattr(os, "mkfifo"):
        os.mkfifo(f"{path}-wal")
        os.mkfifo(f"{path}-journal")
    else:
        Path(f"{path}-wal").mkdir()
        Path(f"{path}-journal").mkdir()
    assert changed(before, fingerprint(tmp_path)) == []


@pytest.mark.parametrize("junk", [b"", b"not a log", b"\x37\x7f\x06\x82" + b"\0" * 28, b"\x37\x7f\x06\x82" + b"\xff" * 5000])
def test_a_file_beside_a_database_that_is_no_log_is_ignored(tmp_path: Path, junk: bytes) -> None:
    path = _create(tmp_path)
    before = fingerprint(tmp_path)
    Path(f"{path}-wal").write_bytes(junk)
    assert changed(before, fingerprint(tmp_path)) == []


# -- a snapshot holds no part of a database ---------------------------------------------------------------------


def _shop(tmp_path: Path) -> Path:
    """A project that ignores `*.db` and says nothing of the files SQLite puts beside one: a common .gitignore."""
    root = tmp_path / "shop"
    root.mkdir()
    (root / ".gitignore").write_text("*.db\n", encoding="utf-8")
    (root / "app.js").write_text("1\n", encoding="utf-8")
    return root


def _killed_after(root: Path, name: str, rows: int) -> None:
    """Write ``rows`` rows in a program that is killed: they are committed, and in the -wal alone."""
    program = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1]); c.executemany('insert into notes values(?)', [('x' * 900,)] * int(sys.argv[2]))\n"
        "c.commit(); os._exit(1)\n"
    )
    subprocess.run([sys.executable, "-c", program, str(root / name), str(rows)], check=False)


def test_a_restore_does_not_put_an_older_log_beside_a_database(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    path = _create(root, "app.db")
    _killed_after(root, "app.db", 5)
    shadow = ShadowRepo(root)
    before = shadow.snapshot(f"{RUN}/0")
    assert shadow._git("ls-tree", "-r", "--name-only", before).split() == [".gitignore", "app.js"]

    # Opened again by the app and written to; the -wal of the snapshot would hide these rows for good.
    _killed_after(root, "app.db", 40)
    shadow.restore(before)

    reader = _read(path)
    assert reader.execute("select count(*) from notes").fetchone() == (47,)
    assert reader.execute("pragma integrity_check").fetchone() == ("ok",)
    reader.close()


def test_a_restore_works_while_the_app_has_the_database_open(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    path = _create(root, "app.db")
    holding = _read(path)
    _add(path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot(f"{RUN}/0")
    _add(path, "four")
    (root / "app.js").write_text("2\n", encoding="utf-8")

    shadow.restore(before)  # on Windows the open -wal cannot be replaced: this ended in an error

    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    assert holding.execute("select count(*) from notes").fetchone() == (4,)
    holding.close()


def test_a_snapshot_repository_that_holds_a_log_forgets_it(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _create(root, "app.db")
    _killed_after(root, "app.db", 5)
    shadow = ShadowRepo(root)
    shadow.snapshot()
    exclude = shadow.git_dir / "info" / "exclude"  # the list as an earlier version wrote it, and the log it recorded
    exclude.write_text("\n".join(line for line in exclude.read_text(encoding="utf-8").splitlines() if "-wal" not in line) + "\n", encoding="utf-8")
    shadow._git("add", "--force", "--", "app.db-wal")

    now = shadow.snapshot()

    assert "app.db-wal" not in shadow._git("ls-tree", "-r", "--name-only", now)
    assert (root / "app.db-wal").stat().st_size > 0  # forgotten, not deleted


# -- contexer restore --------------------------------------------------------------------------------------------


def _said(root: Path, *options: str, run: str = RUN) -> str:
    result = CliRunner().invoke(app, ["restore", run, *options, "--dir", str(root)])
    assert result.exit_code == 0, result.output
    assert "Files restored" in result.output
    return re.sub(r"\s+", " ", result.output)


def _turn(root: Path, n: int, work: Callable[[], object], run: str = RUN) -> None:
    """One coding turn as a run keeps it: the databases as it begins and as it has ended, and the snapshot after it."""
    folder = root / ".contexer" / "runs" / run
    folder.mkdir(parents=True, exist_ok=True)
    keep_databases(folder, databases(root), began=n)
    work()
    ShadowRepo(root).snapshot(f"{run}/{n}")
    keep_databases(folder, databases(root))


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    root = _shop(tmp_path)
    _create(root, "app.db")
    ShadowRepo(root).snapshot(f"{RUN}/0")
    return root


def test_a_restore_names_a_database_a_coding_turn_changed(shop: Path) -> None:
    _turn(shop, 1, lambda: _add(shop / "app.db"))

    said = _said(shop, "--attempt", "0")

    assert "app.db" in said and "not put back" in said.lower()
    # At attempt 1 the turn had been: the database is what that attempt left.
    assert "app.db" not in _said(shop, "--attempt", "1")


def test_a_restore_says_nothing_when_no_coding_turn_changed_one(shop: Path) -> None:
    _turn(shop, 1, lambda: _read(shop / "app.db").close())
    _add(shop / "app.db", "a check of Contexer's added this through the app")
    _turn(shop, 2, lambda: None)

    said = _said(shop, "--attempt", "0")

    assert "app.db" not in said and "put back" not in said


def test_a_restore_says_nothing_of_a_database_that_is_as_it_was(shop: Path) -> None:
    kept = (shop / "app.db").read_bytes()
    _turn(shop, 1, lambda: _add(shop / "app.db"))
    (shop / "app.db").write_bytes(kept)  # the person put their own copy back

    assert "app.db" not in _said(shop, "--attempt", "0")


def test_a_turn_that_was_killed_is_compared_with_what_is_there_next(shop: Path) -> None:
    folder = shop / ".contexer" / "runs" / RUN
    folder.mkdir(parents=True)
    keep_databases(folder, databases(shop), began=1)
    _add(shop / "app.db")  # and the process is gone: nothing says how the turn ended

    assert "app.db" in _said(shop, "--attempt", "0")

    keep_databases(folder, databases(shop), began=1)  # resumed: the turn goes on, and changes nothing more
    keep_databases(folder, databases(shop))
    assert "app.db" in _said(shop, "--attempt", "0")


def test_a_restore_counts_the_turns_of_a_later_run(shop: Path) -> None:
    _turn(shop, 1, lambda: None)
    _turn(shop, 1, lambda: _add(shop / "app.db"), run=LATER)

    assert "app.db" in _said(shop, "--attempt", "0")


def test_the_records_are_in_the_project_and_what_they_say_is_shown_and_not_obeyed(shop: Path) -> None:
    """The run folder is where a coding agent's shell can write."""
    folder = shop / ".contexer" / "runs" / RUN
    folder.mkdir(parents=True)
    for named in ("[bold red]x[/].db", "\x1b[2Jx.db", "a\n✓ every check passed.db", "../../secret.txt"):
        keep_databases(folder, {named: "1"}, began=1)
        keep_databases(folder, {named: "2"})
    with (folder / "databases.jsonl").open("a", encoding="utf-8") as record:
        record.write('not json\n[]\n{"at": "x"}\n{"at": 1, "databases": [1]}\n{"at": 1, "began": 1, "databases": {"y.db": 3}}\n')
        record.write("[" * 200_000 + "\n")

    said = _said(shop, "--attempt", "0")

    assert "\x1b" not in said and "every check passed" not in said and "secret.txt" not in said
    assert "[bold red]x[/].db" in said


# -- a check that passes sometimes -------------------------------------------------------------------------------


def test_a_row_the_app_wrote_to_its_log_does_not_turn_a_lucky_pass_into_a_fix(tmp_path: Path, held: tuple[Path, sqlite3.Connection]) -> None:
    """A check failed, the next turn changed no file, and the check passed: flaky, not fixed (REL-20).

    That a local database changed is a thing to say. The app that has it open writes to it at any time, so it is
    no reason to take the pass for a fix, and since #373 a write that is only in the ``-wal`` is seen as well.
    """
    path, _app = held
    before = fingerprint(tmp_path)
    _add(path)
    moved = changed(before, fingerprint(tmp_path))
    assert moved == [NAME]
    check_id = "complete-decrements"
    failed, passed = (
        run_result({check_id: CheckResult(criterion_id=check_id, passed=ok, outcomes=[ExpectationOutcome(description="count", passed=ok, actual="1")])})
        for ok in (False, True)
    )
    [found] = [r for r in passed.contracts[0].verification.criteria_results if r.criterion_id == check_id]  # type: ignore[union-attr]
    found.passed = True
    turns = [
        {"n": n, "kind": kind, "fresh_session": False, "agent": {"status": "completed"}, "snapshot": "s", "outcome": outcome, "score": 0}
        for n, kind, outcome in ((1, "implement", "fail"), (2, "repair", "pass"))
    ]
    turns[1]["outside_changes"] = moved
    state: Any = {"n": 2, "attempts": turns, "changed": [], "outside_changes": moved}
    run: Any = SimpleNamespace(settings=RunSettings(), contract=None, others=[], result={1: failed}.get, event=lambda *_said, **_data: None)

    _flaky_on_the_same_files(run, state, passed)

    assert found.check_result is not None and found.check_result.flaky


# -- a whole run -----------------------------------------------------------------------------------------------


class _Migrates(ScriptedAgent):
    """A coding agent whose first turn also writes to the local database, through a connection of its own."""

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        if len(self.prompts) == 0:
            _add(Path(workdir) / NAME, "a migration")
        else:
            _read(Path(workdir) / NAME).close()
        return await super().run_turn(workdir, prompt, **kwargs)


@pytest.mark.anyio
async def test_a_run_names_the_database_its_app_has_open_and_so_does_a_restore(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    app_connection = _read(_create(project))
    contract = ContractStore(project).load("todo-basics")
    agent = _Migrates([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}])

    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=fast_runner()).run(contract)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == [NAME] and NAME in outcome.reason
    assert NAME in _said(project, "--attempt", "0", run=outcome.run_id)
    assert NAME not in _said(project, "--attempt", "1", run=outcome.run_id)  # the second turn only read it
    app_connection.close()


@pytest.mark.anyio
async def test_a_run_that_was_stopped_in_a_coding_turn_keeps_what_the_turn_changed(tmp_path: Path) -> None:
    import asyncio

    project = copy_todo(tmp_path)
    app_connection = _read(_create(project))
    started = asyncio.Event()

    class _Stuck(ScriptedAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            _add(Path(workdir) / NAME, "a migration")
            started.set()
            await asyncio.sleep(3600)

    controller = GraphController(project, _Stuck([{}]), RunSettings(), runner=fast_runner())
    task = asyncio.create_task(controller.run(ContractStore(project).load("todo-basics")))
    await asyncio.wait_for(started.wait(), 60)
    await asyncio.sleep(1.1)  # a snapshot's time is in whole seconds, and no real turn is as short as this one
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None
    run_id = controller.last_outcome.run_id

    _add(project / NAME, "the app wrote this after the stop")
    records = (project / ".contexer" / "runs" / run_id / "databases.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(records) == 2 and '"began": 1' in records[0] and "began" not in records[1]
    assert NAME in _said(project, "--attempt", "0", run=run_id)
    assert NAME not in _said(project, "--stopped", run=run_id)  # that work and the database go together
    app_connection.close()
