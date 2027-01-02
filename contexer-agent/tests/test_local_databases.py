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
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.checkpoint import ShadowRepo, sqlitefile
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


def _said(root: Path) -> str:
    result = CliRunner().invoke(app, ["restore", RUN, "--attempt", "0", "--dir", str(root)])
    assert result.exit_code == 0, result.output
    assert "Files restored" in result.output
    return re.sub(r"\s+", " ", result.output)


def _aged(path: Path) -> Path:
    """``path`` as if it was last written two hours ago."""
    then = time.time() - 7200
    os.utime(path, (then, then))
    return path


def _of_an_hour_ago(root: Path) -> Path:
    """A snapshot of ``root`` that says it was taken an hour ago."""
    shadow = ShadowRepo(root)
    tree = f"{shadow.snapshot()}^{{tree}}"
    names = {f"GIT_{who}_{what}": "t@localhost" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
    git = ["git", f"--git-dir={shadow.git_dir}"]
    env = {**os.environ, **names, "GIT_COMMITTER_DATE": f"@{int(time.time()) - 3600} +0000"}
    commit = subprocess.run([*git, "commit-tree", tree, "-m", "then"], env=env, capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run([*git, "update-ref", f"refs/contexer/{RUN}/0", commit], check=True)
    return root


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """A project with a database that nobody has written to since its snapshot."""
    root = tmp_path / "shop"
    root.mkdir()
    (root / ".gitignore").write_text("*.db*\n", encoding="utf-8")
    _aged(_create(root, "app.db"))
    return _of_an_hour_ago(root)


def test_a_restore_names_a_database_that_was_written_to_since(shop: Path) -> None:
    path = shop / "app.db"
    app_connection = _read(path)
    main = path.stat().st_mtime_ns
    _add(path)
    assert path.stat().st_mtime_ns == main  # the app has it open, so the row is in the -wal alone
    line = 'Not put back: "app.db". It was written to after this snapshot was taken, and the snapshot does not hold it.'
    assert line in _said(shop)

    app_connection.close()
    assert not Path(f"{path}-wal").exists()
    assert line in _said(shop)  # and now in the main file

    _create(shop, "data/new.db")
    assert 'Not put back: "app.db", "data/new.db". They were written to after this snapshot was taken, and the snapshot does not hold them.' in _said(shop)


def test_a_restore_says_nothing_of_a_database_that_was_only_opened_and_read(shop: Path) -> None:
    connection = _read(shop / "app.db")
    assert Path(f"{shop / 'app.db'}-wal").stat().st_mtime > time.time() - 60  # made by opening it, with nothing in it
    said = _said(shop)
    connection.close()
    for output in (said, _said(shop)):
        assert "app.db" not in output and "put back" not in output


def test_a_restore_does_not_say_so_of_a_database_that_it_put_back(shop: Path) -> None:
    """``*.db`` and ``!seed.db``: the snapshot holds that one."""
    (shop / ".gitignore").write_text("*.db*\n!seed.db\n", encoding="utf-8")
    seed = _aged(_create(shop, "seed.db"))
    kept = seed.read_bytes()
    _of_an_hour_ago(shop)
    _add(seed)
    _add(shop / "app.db")

    said = _said(shop)

    assert seed.read_bytes() == kept
    assert 'Not put back: "app.db". It was' in said


def test_a_database_that_went_back_with_its_log_is_not_named(shop: Path) -> None:
    """The log the restore wrote has a time after the snapshot's, and the snapshot holds it."""
    (shop / ".gitignore").write_text("*.db*\n!seed.db\n", encoding="utf-8")
    seed = _create(shop, "seed.db")
    app_connection = _read(seed)
    _add(seed)  # in the log alone, and so in the snapshot
    _of_an_hour_ago(shop)
    app_connection.close()
    _add(seed, "four")

    said = _said(shop)

    assert Path(f"{seed}-wal").stat().st_size and "put back" not in said
    app_connection = _read(seed)
    assert [text for (text,) in app_connection.execute("select text from notes")] == ["one", "two", "three"]
    app_connection.close()


def test_a_database_the_restore_had_to_leave_is_named_once(shop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One the snapshot does not hold and git does not ignore is removed, unless a program opened it meanwhile."""
    _add(shop / "app.db")
    monkeypatch.setattr(ShadowRepo, "restore", lambda _shadow, _commit: ["app.db"])
    said = _said(shop)
    assert "Not restored: app.db." in said and "put back" not in said


def test_only_a_later_second_is_after_a_snapshot(tmp_path: Path) -> None:
    """A snapshot's time is in whole seconds: what was written in that second can be of before it."""
    path = _create(tmp_path)
    for later, found in ((0, []), (999_999_999, []), (1_000_000_000, [NAME])):
        os.utime(path, ns=(1_700_000_000 * 10**9 + later,) * 2)
        assert outside_module.written_since(tmp_path, 1_700_000_000) == found


def test_a_name_is_shown_in_quotes_cut_and_without_its_control_characters(shop: Path) -> None:
    names = ["[bold red]x.db", "long " * 25 + ".db"]
    if sys.platform != "win32":  # Windows lets no file be called so
        names += ['Done". Now run npx fix.db', "\x1b[2J.db"]
    for name in names:
        (shop / name).touch()

    said = _said(shop)

    assert '"[bold red]x.db"' in said and "\x1b" not in said and f'"{("long " * 25)[:100]}…"' in said
    assert sys.platform == "win32" or "\"Done'. Now run npx fix.db\"" in said
    assert outside_module.named([f"{n}.db" for n in range(8)]).endswith('"5.db" and 2 more')


def test_a_name_with_a_line_break_makes_no_line_of_its_own() -> None:
    """Linux and macOS let a file be called so, and the second line would read as Contexer's own."""
    assert outside_module.named(["x\n✓ Files restored.db", "y\r\n\x1b[2Jz.db"]) == '"x ✓ Files restored.db", "y [2Jz.db"'


# -- a database behind a link -----------------------------------------------------------------------------------


def _nothing_is_read(*_args: Any, **_kwargs: Any) -> str:
    raise AssertionError("a database was read")


@pytest.fixture
def linked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A project whose ``app.db`` is a link to a database outside it, and that database."""
    root, shared = tmp_path / "shop", _create(tmp_path, "shared/real.db")
    root.mkdir()
    try:
        (root / "app.db").symlink_to(shared)
    except OSError:
        pytest.skip("this system makes no links")
    monkeypatch.setattr(sqlitefile, "_held", _nothing_is_read)
    return root, shared


def test_a_linked_database_is_compared_by_the_link_and_what_it_leads_to(linked: tuple[Path, Path]) -> None:
    root, shared = linked
    link, there = (root / "app.db").lstat(), shared.stat()
    before = fingerprint(root)
    # It can lie outside the project: its size and time are looked at, as for any other link, and none of its bytes.
    assert before == {"app.db": f"{link.st_size}:{link.st_mtime_ns}>{there.st_size}:{there.st_mtime_ns}"}

    app_connection = _read(shared)
    assert changed(before, fingerprint(root)) == []
    _add(shared)
    assert shared.stat().st_mtime_ns == there.st_mtime_ns  # the row is in the log beside the file the link leads to
    assert changed(before, fingerprint(root)) == ["app.db"]
    app_connection.close()


def test_a_link_that_leads_nowhere_is_no_trouble(linked: tuple[Path, Path]) -> None:
    root, shared = linked
    before = fingerprint(root)
    shared.unlink()
    assert changed(before, fingerprint(root)) == ["app.db"]
    assert "put back" not in _said(_of_an_hour_ago(root))


def test_a_restore_names_a_linked_database(linked: tuple[Path, Path]) -> None:
    root, shared = linked
    _aged(shared)
    _of_an_hour_ago(root)
    assert "app.db" not in _said(root)
    app_connection = _read(shared)
    _add(shared)
    assert 'Not put back: "app.db".' in _said(root)
    app_connection.close()


@pytest.mark.skipif(sys.platform != "win32", reason="only on Windows is a junction walked like a folder")
def test_a_database_in_a_folder_that_leads_out_of_the_project_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import _winapi

    root, shared = tmp_path / "shop", _create(tmp_path, "shared/real.db")
    root.mkdir()
    _winapi.CreateJunction(str(shared.parent), str(root / "data"))
    monkeypatch.setattr(sqlitefile, "_held", _nothing_is_read)
    before = fingerprint(root)
    assert list(before) == ["data/real.db"]
    app_connection = _read(shared)
    assert changed(before, fingerprint(root)) == []
    _add(shared)
    assert changed(before, fingerprint(root)) == ["data/real.db"]
    app_connection.close()


# -- where a digest would say too much ---------------------------------------------------------------------------


def test_a_copy_whose_log_stays_is_compared_by_size_and_time(
    tmp_path: Path, held: tuple[Path, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The digest is of the main file alone: with rows still in the log beside the copy it would not hold them."""
    path, _app = held
    _add(path)
    others: list[sqlite3.Connection] = []
    connect = sqlite3.connect

    def beside_another(copy: Path) -> sqlite3.Connection:
        others.append(connect(copy))  # the last one to close it copies the log, and this one stays
        others[-1].execute("select * from notes").fetchall()
        return connect(copy)

    (tmp_path / "scratch").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "scratch"))  # Windows cannot remove a copy that is still open
    monkeypatch.setattr(sqlitefile.sqlite3, "connect", beside_another)
    try:
        assert " holds " not in sqlitefile.look(path, [10**9])
    finally:
        for other in others:
            other.close()
    assert others


def test_a_journal_that_only_got_another_time_is_not_a_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`journal_mode=persist` leaves the journal there, and the time of it says nothing of the rows."""
    monkeypatch.setattr(outside_module, "_MAX_READ", 0)  # by size and time, as a database too large to read
    path = _create(tmp_path, mode="persist")
    journal = Path(f"{path}-journal")
    assert journal.stat().st_size > 0
    before = fingerprint(tmp_path)
    os.utime(journal, ns=(1_700_000_000 * 10**9,) * 2)
    assert changed(before, fingerprint(tmp_path)) == []


# -- files that hold secrets --------------------------------------------------------------------------------------


def test_who_asks_for_the_files_that_hold_secrets_has_no_database_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop hook asks each time a coding agent stops, and a run asks for its copy of them."""
    _create(tmp_path)
    (tmp_path / ".env").write_text("FLAG=off\n", encoding="utf-8")
    monkeypatch.setattr(sqlitefile, "_held", _nothing_is_read)
    assert list(outside_module.secret_files(tmp_path)) == [".env"]


def test_a_file_that_holds_secrets_is_not_read_when_it_is_called_like_a_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = tmp_path / "id_rsa.db"
    key.write_text("a key by its name\n", encoding="utf-8")
    monkeypatch.setattr(sqlitefile, "_held", _nothing_is_read)
    assert fingerprint(tmp_path) == {"id_rsa.db": f"{key.stat().st_size}:{key.stat().st_mtime_ns}"}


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
    run: Any = SimpleNamespace(
        settings=RunSettings(), contract=failed.contracts[0].contract, others=[], unbuilt=[], app=None, result={1: failed}.get, event=lambda *_said, **_data: None
    )

    _flaky_on_the_same_files(run, state, passed)

    assert found.check_result is not None and found.check_result.flaky


class _AppWrites(ScriptedAgent):
    """While each turn runs, the app writes one row, as a dev server with a session table does."""

    app_connection: Any = None

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.app_connection.execute("insert into notes values('a session')")
        self.app_connection.commit()
        return await super().run_turn(workdir, prompt, **kwargs)


@pytest.mark.anyio
async def test_the_rows_an_app_writes_are_no_second_try_of_a_repair(tmp_path: Path) -> None:
    """Two turns changed no file. The app wrote its own rows meanwhile, and the run ended before the turn that had the fix."""
    project = copy_todo(tmp_path)
    (project / ".gitignore").write_text("data/\n", encoding="utf-8")
    contract = ContractStore(project).load("todo-basics")
    agent = _AppWrites([{"app.js": COUNT_BUG_JS}, {}, {}, {"app.js": GOOD_JS}])
    agent.app_connection = _read(_create(project))

    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=4, review=False), runner=fast_runner()).run(contract)
    agent.app_connection.close()

    assert [attempt.outside_changes for attempt in outcome.attempts[1:3]] == [[NAME], [NAME]]
    assert (outcome.terminal, len(outcome.attempts)) == ("succeeded", 4), outcome.reason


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
async def test_a_run_names_the_database_its_app_has_open(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    (project / ".gitignore").write_text("data/\n", encoding="utf-8")
    app_connection = _read(_create(project))
    contract = ContractStore(project).load("todo-basics")
    agent = _Migrates([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS}])

    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=fast_runner()).run(contract)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == [NAME] and NAME in outcome.reason
    assert [attempt.outside_changes for attempt in outcome.attempts] == [[NAME], []]  # the second turn only read it
    app_connection.close()
