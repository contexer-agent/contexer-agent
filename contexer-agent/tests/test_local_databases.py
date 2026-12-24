"""A change to a local SQLite database is named while the app has it open, and a restore says it was not put back (#373).

SQLite in WAL mode writes to `app.sqlite-wal` while a program has the database open; `app.sqlite` stays as it was
until a checkpoint copies the rows into it. The dev server holds the database open during a coding turn, so a
migration the coding agent ran was named nowhere, and `contexer restore` said "Files restored" over it.

The databases here are real, and what plays the app holds a second connection, in some tests from another process.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.checkpoint import ShadowRepo
from contexer.checkpoint import databases as records
from contexer.checkpoint import outside as outside_module
from contexer.checkpoint.outside import changed, fingerprint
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


def _killed_after(root: Path, name: str, rows: int) -> None:
    """Write ``rows`` rows in a program that is killed: they are committed, and in the -wal alone."""
    program = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1]); c.executemany('insert into notes values(?)', [('x' * 900,)] * int(sys.argv[2]))\n"
        "c.commit(); os._exit(1)\n"
    )
    subprocess.run([sys.executable, "-c", program, str(root / name), str(rows)], check=False)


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
    _killed_after(tmp_path, NAME, 1)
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


# -- what SQLite itself would read ------------------------------------------------------------------------------


def _frame(log: bytes, number: int, pages: int, page: bytes) -> bytes:
    """A frame that ends a commit, with the salts of ``log`` and without the checksum of its page."""
    return struct.pack(">2I", number, pages) + log[16:24] + b"\0" * 8 + page


def test_a_row_is_named_whatever_follows_it_in_the_log(tmp_path: Path, held: tuple[Path, sqlite3.Connection]) -> None:
    """SQLite reads a log up to the first frame whose checksum is not right."""
    path, _app = held
    before, main = fingerprint(tmp_path), path.read_bytes()
    _add(path)
    log = Path(f"{path}-wal").read_bytes()
    size = struct.unpack(">I", log[8:12])[0]
    pages = [main[at : at + size] for at in range(0, len(main), size)]
    with Path(f"{path}-wal").open("ab") as more:
        more.write(b"".join(_frame(log, number, len(pages), page) for number, page in enumerate(pages, 1)))
    assert changed(before, fingerprint(tmp_path)) == [NAME]


@pytest.mark.parametrize("page", [b"", b"\0" * 4096], ids=["no page", "a page of zeros"])
def test_a_commit_that_was_cut_short_is_not_named(tmp_path: Path, page: bytes) -> None:
    path = _create(tmp_path)
    _killed_after(tmp_path, NAME, 1)
    before, wal = fingerprint(tmp_path), Path(f"{path}-wal")
    log = wal.read_bytes()
    wal.write_bytes(log + _frame(log, 2, 2, page))
    assert changed(before, fingerprint(tmp_path)) == []


def _killed_while_writing(path: Path) -> None:
    """A writer with a rollback journal that is killed before it commits: half of its pages are in the main file."""
    program = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1], isolation_level=None); c.execute('pragma cache_size=1'); c.execute('begin immediate')\n"
        "c.execute(\"update notes set text = 'x' || text\"); os._exit(1)\n"
    )
    subprocess.run([sys.executable, "-c", program, str(path)], check=False)
    assert Path(f"{path}-journal").stat().st_size > 0


def _filled(root: Path) -> Path:
    path = _create(root, mode="delete")
    connection = sqlite3.connect(path)
    connection.executemany("insert into notes values(?)", [("a" * 900,)] * 300)
    connection.commit()
    connection.close()
    return path


def test_a_writer_that_was_killed_before_its_commit_changed_nothing(tmp_path: Path) -> None:
    path = _filled(tmp_path)
    before, main = fingerprint(tmp_path), path.read_bytes()

    _killed_while_writing(path)
    assert path.read_bytes() != main
    assert changed(before, fingerprint(tmp_path)) == []

    _read(path).close()  # whoever opens it next puts the pages of before back
    assert not Path(f"{path}-journal").exists()
    assert changed(before, fingerprint(tmp_path)) == []


def test_a_log_beside_an_empty_file_holds_nothing(tmp_path: Path) -> None:
    path = _create(tmp_path)
    _killed_after(tmp_path, NAME, 5)
    empty = tmp_path / "empty.db"
    empty.touch()
    before = fingerprint(tmp_path)
    shutil.copyfile(f"{path}-wal", f"{empty}-wal")
    assert changed(before, fingerprint(tmp_path)) == []


# -- a database that cannot be read -----------------------------------------------------------------------------


@contextlib.contextmanager
def _kept_to_itself(path: Path) -> Iterator[Any]:
    """``path`` as a program holds it that lets no other program read it, open for writing."""
    if sys.platform == "win32":
        import _winapi
        import msvcrt

        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
        with open(msvcrt.open_osfhandle(handle, os.O_RDWR), "r+b", buffering=0) as held:
            yield held
        return
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    with path.open("r+b", buffering=0) as held:
        path.chmod(0)
        try:
            yield held
        finally:
            path.chmod(0o600)


def test_a_database_no_other_program_may_read_is_compared_by_size_and_time(tmp_path: Path) -> None:
    """DuckDB holds its file so, and so does H2."""
    path = tmp_path / "app.db"
    path.write_bytes(b"DUCK" + b"\1" * 9000)
    free = fingerprint(tmp_path)
    with _kept_to_itself(path) as program:
        with pytest.raises(PermissionError):
            path.read_bytes()
        held = fingerprint(tmp_path)
        assert changed(free, held) == []  # it was opened, and nothing was written
        program.seek(0, os.SEEK_END)
        program.write(b"a row")
        assert changed(held, fingerprint(tmp_path)) == ["app.db"]
    assert changed(free, fingerprint(tmp_path)) == ["app.db"]


@pytest.mark.parametrize("writes", [1, 100], ids=["once", "all the time"])
def test_a_database_that_is_written_while_it_is_copied(
    tmp_path: Path, held: tuple[Path, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch, writes: int
) -> None:
    path, _app = held
    _add(path)
    before, copyfile, left = fingerprint(tmp_path), shutil.copyfile, [writes]

    def copied(source: Any, target: Any) -> Any:
        copyfile(source, target)
        if left[0]:  # between the copy of the database and the one of its log
            left[0] -= 1
            _add(path)

    monkeypatch.setattr(shutil, "copyfile", copied)
    after = fingerprint(tmp_path)
    monkeypatch.undo()
    assert changed(before, after) == [NAME]
    # Read again until nothing moved meanwhile, or else left at its size and time: never a digest of two halves.
    assert (after == fingerprint(tmp_path)) is (writes == 1) and ("holds" in after[NAME]) is (writes == 1)


def test_the_copy_of_a_database_is_gone_afterwards(tmp_path: Path, held: tuple[Path, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch) -> None:
    path, _app = held
    _add(path)
    here = tmp_path / "temporary"
    here.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(here))
    copied, copyfile = [], shutil.copyfile
    monkeypatch.setattr(shutil, "copyfile", lambda source, target: copied.append(Path(copyfile(source, target)).is_relative_to(here)))
    assert "holds" in fingerprint(tmp_path)[NAME]
    assert copied == [True, True] and list(here.iterdir()) == []


def test_a_journal_that_is_about_more_than_its_database_is_not_played_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The journal of a commit to several databases names a file they share, and SQLite removes that file."""
    path = _filled(tmp_path)
    _killed_while_writing(path)
    journal, shared = Path(f"{path}-journal"), tmp_path / "shared.txt"
    raw = journal.read_bytes()
    pages, _sector, size = struct.unpack(">3I", raw[16:28])
    assert "holds" in fingerprint(tmp_path)[NAME]

    name = str(shared).encode()
    shared.write_text("mine", encoding="utf-8")
    journal.write_bytes(raw + struct.pack(">I", 0x40000000 // size + 1) + name + struct.pack(">2I", len(name), sum(name)) + raw[:8])
    assert "holds" not in fingerprint(tmp_path)[NAME]
    assert shared.read_text(encoding="utf-8") == "mine"

    monkeypatch.setattr(outside_module, "_MAX_READ", 10_000_000)
    journal.write_bytes(raw[:16] + struct.pack(">I", 100 * pages) + raw[20:])  # SQLite makes the file that large again
    assert "holds" not in fingerprint(tmp_path)[NAME]


def test_one_look_reads_so_much_of_all_databases_together(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a/one.db", "b/two.db"):
        _create(tmp_path, name)
    monkeypatch.setattr(outside_module, "_MAX_READ", 10_000)  # each has 8,192 bytes
    assert ["holds" in found for found in fingerprint(tmp_path).values()] == [True, False]


# -- contexer restore --------------------------------------------------------------------------------------------


def _said(root: Path, *options: str, run: str = RUN) -> str:
    result = CliRunner().invoke(app, ["restore", run, *options, "--dir", str(root)])
    assert result.exit_code == 0, result.output
    assert "Files restored" in result.output
    return re.sub(r"\s+", " ", result.output)


def _turn(root: Path, n: int, work: Callable[[], object], run: str = RUN) -> None:
    """One coding turn as a run keeps it: the databases as it begins and as it has ended, and the snapshot after it."""
    records.keep(root, run, fingerprint(root), began=n)
    work()
    ShadowRepo(root).snapshot(f"{run}/{n}")
    records.keep(root, run, fingerprint(root))


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    (root / ".gitignore").write_text("*.db*\n", encoding="utf-8")
    _create(root, "app.db")
    ShadowRepo(root).snapshot(f"{RUN}/0")
    return root


def test_a_restore_names_a_database_a_coding_turn_changed(shop: Path) -> None:
    _turn(shop, 1, lambda: _add(shop / "app.db"))

    said = _said(shop, "--attempt", "0")

    # "During": the app was running too, and may have written it. In quotes: a file can be called anything.
    assert 'Not put back: "app.db". No snapshot holds a local database; what is in there changed during the coding agent\'s turns' in said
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
    records.keep(shop, RUN, fingerprint(shop), began=1)
    _add(shop / "app.db")  # and the process is gone: nothing says how the turn ended

    assert "app.db" in _said(shop, "--attempt", "0")

    records.keep(shop, RUN, fingerprint(shop), began=1)  # resumed: the turn goes on, and changes nothing more
    records.keep(shop, RUN, fingerprint(shop))
    assert "app.db" in _said(shop, "--attempt", "0")


def test_a_restore_counts_the_turns_of_a_later_run(shop: Path) -> None:
    _turn(shop, 1, lambda: None)
    _turn(shop, 1, lambda: _add(shop / "app.db"), run=LATER)

    assert "app.db" in _said(shop, "--attempt", "0")


def test_a_name_is_shown_in_quotes_cut_and_without_its_control_characters(shop: Path) -> None:
    names = ["[bold red]x[/].db", "\x1b[2J.db", 'Done". Now run npx fix.db', "long " * 1000 + ".db"]
    records.keep(shop, RUN, dict.fromkeys(names, "1"), began=1)
    records.keep(shop, RUN, {})  # the turn removed them
    with (records.folder(shop) / f"{RUN}.jsonl").open("a", encoding="utf-8") as record:
        record.write('[]\n{"at": 1, "began": 1}\n{"at": 1, "beg')  # a run that was killed while it wrote

    said = _said(shop, "--attempt", "0")

    assert '"[bold red]x[/].db"' in said and "\x1b" not in said
    assert "\"Done'. Now run npx fix.db\"" in said and "long long" in said and len(said) < 1000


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
    (project / ".gitignore").write_text("data/\n", encoding="utf-8")
    app_connection = _read(_create(project))
    contract = ContractStore(project).load("todo-basics")
    agent = _Migrates([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}])

    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=fast_runner()).run(contract)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == [NAME] and NAME in outcome.reason
    assert NAME in _said(project, "--attempt", "0", run=outcome.run_id)
    assert NAME not in _said(project, "--attempt", "1", run=outcome.run_id)  # the second turn only read it
    # The coding agent works in the project, so what the run wrote down of it is not there.
    assert [path.name for path in records.folder(project).iterdir()] == [f"{outcome.run_id}.jsonl"]
    assert not [path for path in (project / ".contexer").rglob("*.jsonl") if "began" in path.read_text(encoding="utf-8")]
    app_connection.close()


@pytest.mark.anyio
async def test_a_run_that_was_stopped_in_a_coding_turn_keeps_what_the_turn_changed(tmp_path: Path) -> None:
    import asyncio

    project = copy_todo(tmp_path)
    (project / ".gitignore").write_text("data/\n", encoding="utf-8")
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
    kept = (records.folder(project) / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(kept) == 2 and '"began": 1' in kept[0] and '"began": null' in kept[1]
    assert NAME in _said(project, "--attempt", "0", run=run_id)
    assert NAME not in _said(project, "--stopped", run=run_id)  # that work and the database go together
    app_connection.close()
