"""What a person saves while the project holds the code as it was found is not lost (issue 418).

A run may replay an earlier check on that code (tests/test_false_regression.py). For some seconds to minutes the project holds the
files from before the run, and then the attempt's are put back. That took away a file somebody had made in between, and wrote over
one they had edited: it was in no snapshot, and nothing said so.

So what is there is looked at first. A new file stays, also when the run goes back to another attempt later, is stopped, or is
resumed. Any other is as the attempt has it, and the run names it with the command that brings it back: each test here that is told
one runs it. After a kill in that time `contexer restore` and a resume do the same.

The app is a real process and the snapshots are real git; the checks are asked over HTTP, with no browser.
"""

from __future__ import annotations

import asyncio
import re
import signal
import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.appserver.devserver import DevServer
from contexer.checkpoint.ignored import fold
from contexer.checkpoint.shadow import ShadowRepo, SnapshotError
from contexer.cli import app as cli
from contexer.cli.run_cli import _CtrlC
from contexer.contract import Contract
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.graph.saved_meanwhile import keep_saved, what_became
from tests.test_false_regression import (
    _app,
    _Asks,
    _no_page,  # noqa: F401 - a fixture every test here needs
    _packages,
    _run,
    _text,
)
from tests.test_left_to_a_person import ASKING, _restores_that_fail
from tests.test_local_databases import _create, _killed_after
from tests.test_stale_server import KEEPS, SERVER

SAID = "somebody or the app saved files in it"
MINE = b"mine\r\nand mine\r\n"
Turn = dict[str, str | None]


def _saves(project: Path, files: dict[str, bytes | None]) -> Callable[[], None]:
    """Somebody in an editor: each file written, or deleted for None."""

    def save() -> None:
        for name, holds in files.items():
            path = project / name
            if holds is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(holds)

    return save


def _meanwhile(project: Path, save: Callable[[], None]) -> Callable[[str], None]:
    """``save`` once, when the first check is asked on the code as it was found."""
    done: list[str] = []

    def before(ask: str) -> None:
        if not done and any(project.glob(f".contexer/runs/*/{ASKING}")):
            done.append(ask)
            save()

    return before


def _contexer(project: Path, *args: str) -> str:
    shown = CliRunner().invoke(cli, [*args, "--dir", str(project)], env={"COLUMNS": "2000"})
    assert shown.exit_code == 0, shown.output
    return shown.output


def _bring_back(project: Path, line: str) -> str:
    """Run the command that ``line`` names, as it stands there."""
    [command] = re.findall(r"`contexer (restore \S+ --during-asked)`", line)
    return _contexer(project, *command.split())


def _files(project: Path) -> dict[str, bytes]:
    paths = [path for path in project.rglob("*") if path.is_file() and ".contexer" not in path.relative_to(project).parts]
    return {path.relative_to(project).as_posix(): path.read_bytes() for path in paths}


def _refs(project: Path) -> list[str]:
    [run] = (project / ".contexer" / "runs").iterdir()
    return [ref.rpartition("/")[2] for ref in ShadowRepo(project).run_refs(run.name)]


# -- a file that is new stays ---------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_file_made_meanwhile_is_still_there_and_is_no_part_of_the_change(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    mine: dict[str, bytes | None] = {"docs/neue Notizen für mich.md": MINE, "todo.txt": b""}
    ran = await _run(project, contracts, [{"greets.txt": "new"}], before=_meanwhile(project, _saves(project, mine)))

    assert ran.outcome.terminal == "needs_human" and _text(project) == "new"
    assert {name: _files(project).get(name) for name in mine} == mine
    [said] = [line for line in ran.said if SAID in line]
    assert all(f'"{name}"' in said for name in mine) and "kept" in said
    assert "again" not in said and "contexer restore" not in said  # nothing was taken away, so nothing is to be brought back
    assert ran.outcome.changed_files == ["greets.txt"]  # a hand-over commits those


@pytest.mark.anyio
async def test_a_link_made_meanwhile_is_kept_as_a_link(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    (tmp_path / "elsewhere.txt").write_bytes(MINE)
    try:
        (tmp_path / "try").symlink_to(tmp_path / "elsewhere.txt")
    except OSError:
        pytest.skip("this machine lets nobody make a link")
    link = project / "here.txt"
    ran = await _run(project, contracts, [{"greets.txt": "new"}], before=_meanwhile(project, lambda: link.symlink_to(tmp_path / "elsewhere.txt")))

    assert link.is_symlink() and link.read_bytes() == MINE and _text(project) == "new"
    assert any(SAID in line and '"here.txt"' in line for line in ran.said)


@pytest.mark.anyio
async def test_a_file_that_was_kept_stays_when_the_run_goes_back_to_an_earlier_attempt(tmp_path: Path) -> None:
    """The answer of that very question may be that the attempt is worse: it is undone a moment after the files are back."""
    project, contracts = _app(tmp_path, server=SERVER, goal=("greets", "adds"))
    turns: list[Turn] = [{"greets.txt": "new"}, {"adds.txt": "new", "keeps.txt": "broken", "more.txt": "x"}]
    ran = await _run(project, contracts, turns, before=_meanwhile(project, _saves(project, {"mine.txt": MINE})))

    assert ran.outcome.attempts[1].reverted_to == 1 and _text(project, "keeps.txt") == "new" and not (project / "more.txt").exists()
    assert (project / "mine.txt").read_bytes() == MINE
    # Nor does a restore of this run take it away later, as it is by then, and that is said. The rest goes back as ever.
    (project / "mine.txt").write_bytes(b"more of it")
    told = _contexer(project, "restore", ran.outcome.run_id, "--attempt", "0")
    assert (project / "mine.txt").read_bytes() == b"more of it" and _text(project) == "old" and '"mine.txt" is kept' in told
    _contexer(project, "restore", ran.outcome.run_id, "--attempt", "2")
    assert _text(project, "more.txt") == "x" and (project / "mine.txt").read_bytes() == b"more of it"
    assert "Nothing to bring back" in _contexer(project, "restore", ran.outcome.run_id, "--during-asked")
    assert (project / "mine.txt").read_bytes() == b"more of it"


# -- any other is as the attempt has it, and is named ----------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("turn", "saved", "left"),
    [
        pytest.param({}, {"greets.txt": MINE}, {"greets.txt": b"new"}, id="edited, and the attempt changed it"),
        pytest.param({}, {"words.txt": MINE}, {"words.txt": b"a\r\n"}, id="edited, and the attempt left it alone"),
        pytest.param({"words.txt": None}, {"words.txt": MINE}, {"words.txt": None}, id="edited, and the attempt deleted it"),
        pytest.param({}, {"words.txt": None}, {"words.txt": b"a\r\n"}, id="deleted"),
        pytest.param({"notes.txt": "x"}, {"notes.txt": MINE}, {"notes.txt": b"x"}, id="made, and the attempt has one there"),
        pytest.param({"notes": "x"}, {"notes/a.txt": MINE}, {"notes": b"x", "notes/a.txt": None}, id="made in a folder, and the attempt has a file there"),
        pytest.param({"notes/a.txt": "x"}, {"notes": MINE}, {"notes": None, "notes/a.txt": b"x"}, id="made, and the attempt has a folder there"),
    ],
)
async def test_a_file_that_the_attempt_has_otherwise_is_named_with_the_command_that_brings_it_back(
    tmp_path: Path, turn: Turn, saved: dict[str, bytes | None], left: dict[str, bytes | None]
) -> None:
    project, contracts = _app(tmp_path)
    (project / "words.txt").write_bytes(b"a\r\n")
    ran = await _run(project, contracts, [{"greets.txt": "new", "more.txt": "y", **turn}], before=_meanwhile(project, _saves(project, saved)))

    after = _files(project)
    assert {name: after.get(name) for name in left} == left and after["more.txt"] == b"y"
    [said] = [line for line in ran.said if SAID in line]
    [name] = saved
    assert f'"{name}" is as in attempt 1 again' in said and "kept" not in said and "\n" not in said

    # Only what was saved comes back: the rest of the attempt stays, and it can be undone.
    told = _bring_back(project, said)
    wanted = {path: holds for path, holds in {**after, **saved}.items() if holds is not None and (path in saved or path not in left)}
    assert _files(project) == wanted and name in told
    _contexer(project, "restore", ran.outcome.run_id, "--undo")
    assert _files(project) == after


@pytest.mark.anyio
@pytest.mark.skipif(fold("A") != "a", reason="two names, and two files, where the case of a letter counts")
async def test_a_file_made_in_other_letters_is_the_attempts_file(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "Notes.txt": "x"}], before=_meanwhile(project, _saves(project, {"notes.txt": MINE})))

    assert _text(project, "Notes.txt") == "x"
    [said] = [line for line in ran.said if SAID in line]
    _bring_back(project, said)
    assert (project / "notes.txt").read_bytes() == MINE and [path.name.lower() for path in project.iterdir()].count("notes.txt") == 1


@pytest.mark.anyio
async def test_what_was_saved_in_two_such_times_of_a_run_is_all_brought_back(tmp_path: Path) -> None:
    """Each earlier check is asked about once, so a run can put that code into the project more than once."""
    project, _contracts = _app(tmp_path)
    shadow, run = ShadowRepo(project), "20261224-100000-aaaa"
    (project / "words.txt").write_bytes(b"a")
    shadow.snapshot(f"{run}/0")
    held = ""
    for name in ("greets.txt", "words.txt"):
        held = shadow.snapshot(f"{run}/asked")
        (project / name).write_bytes(MINE)
        (project / f"new {name}").write_bytes(MINE)
        assert keep_saved(shadow, run)
        assert shadow.restore(held) == []
    said = what_became(shadow, run, held, "in attempt 1")

    assert _text(project) == "old" and _text(project, "words.txt") == "a"
    assert '"greets.txt", "words.txt" are as in attempt 1 again' in said and '"new greets.txt", "new words.txt" are kept' in said
    _bring_back(project, said)
    assert [(project / name).read_bytes() for name in ("greets.txt", "words.txt")] == [MINE, MINE]


# -- nothing of a person's -------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_what_the_app_writes_where_git_ignores_it_is_not_named(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    (project / ".gitignore").write_text("cache/\n", encoding="utf-8")
    writes: dict[str, bytes | None] = {"dev.log": b"x", "dist/page.js": b"x", "cache/a/b": b"x", "dev.db": b"x", ".env": b"A=1"}
    ran = await _run(project, contracts, [{"greets.txt": "new"}], before=_meanwhile(project, _saves(project, writes)))

    assert ran.outcome.not_judged == [KEEPS] and not [line for line in ran.said if SAID in line or "during-asked" in line]
    assert _refs(project) == ["0", "1", "asked"]
    assert {name: _files(project).get(name) for name in writes} == writes  # and no restore touches those


def _installs(monkeypatch: pytest.MonkeyPatch) -> None:
    def install(server: DevServer) -> None:
        wanted = _text(server.plan.cwd, "package.json")
        (server.plan.cwd / "package-lock.json").write_text(wanted, encoding="utf-8")

    monkeypatch.setattr(DevServer, "_install", install)


@pytest.mark.anyio
@pytest.mark.parametrize("by_hand", [False, True], ids=["by the install for the question", "by somebody who added a package"])
async def test_a_lock_file_is_a_persons_only_beside_a_package_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by_hand: bool) -> None:
    """The code as it was found has other packages, so an install runs for the question and writes a lock file nobody asked for."""
    _installs(monkeypatch)
    project, contracts = _app(tmp_path)
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    mine: dict[str, bytes | None] = {name: _packages("a", "c").encode() for name in ("package.json", "package-lock.json")} if by_hand else {}
    turn: Turn = {"greets.txt": "new", "package.json": _packages("a", "b")}
    ran = await _run(project, contracts, [turn], before=_meanwhile(project, _saves(project, mine)))

    assert _text(project, "package-lock.json") == _text(project, "package.json") == _packages("a", "b")
    said = [line for line in ran.said if SAID in line]
    assert len(said) == by_hand and all(f'"{name}"' in said[0] for name in mine)
    if by_hand:
        _bring_back(project, said[0])
        assert {name: _files(project)[name] for name in mine} == mine


# -- the run is ended in that time ------------------------------------------------------------------------------------------------------


async def _resumed(project: Path, run: str) -> list[str]:
    heard: list[str] = []
    runner = type("_Again", (_Asks,), {"asked": [], "on_disk": [], "project": project, "limited": set(), "failing": set()})
    settings = RunSettings(max_repair_rounds=1, review=False)
    controller = GraphController(project, ScriptedAgent([]), settings, runner=runner(), on_event=lambda _kind, message: heard.append(message))
    outcome = await controller.resume(run)
    assert outcome.terminal == "needs_human" and outcome.not_judged == [KEEPS], outcome.reason
    return heard


@pytest.mark.anyio
async def test_ctrl_c_in_that_time_keeps_what_was_saved_and_so_does_the_resume(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    (project / "words.txt").write_bytes(b"a")
    stop = _CtrlC(Console(quiet=True), SimpleNamespace(stop=lambda: None))
    heard: list[str] = []

    def save() -> None:
        _saves(project, {"mine.txt": MINE, "words.txt": MINE})()
        stop._pressed(signal.SIGINT, None)

    try:
        with pytest.raises(asyncio.CancelledError):
            going = _run(project, contracts, [{"greets.txt": "new"}], before=_meanwhile(project, save), stop=stop, heard=heard.append)
            await asyncio.create_task(going)
    finally:
        stop.remove()

    [run] = (project / ".contexer" / "runs").iterdir()
    [said] = [line for line in heard if SAID in line]
    assert '"mine.txt" is kept' in said and '"words.txt" is as in attempt 1 again' in said
    assert _text(project) == "old" and (project / "mine.txt").read_bytes() == MINE  # as after any stop before a score
    resumed = await _resumed(project, run.name)
    assert _text(project) == "new" and (project / "mine.txt").read_bytes() == MINE and _text(project, "words.txt") == "a"
    # It is not said to be put back where the run left off, and the question that is put again names nothing.
    assert not [line for line in resumed if "mine.txt" in line or SAID in line]
    _bring_back(project, said)
    assert (project / "words.txt").read_bytes() == MINE and _text(project) == "new"


async def _killed(
    project: Path, contracts: tuple[Contract, ...], monkeypatch: pytest.MonkeyPatch, before: Callable[[str], None] = lambda _ask: None
) -> str:
    """A run whose files could not be put back, which leaves what a kill in that moment leaves."""
    with monkeypatch.context() as patched:
        _restores_that_fail(patched, lambda call: call >= 2)
        with pytest.raises(SnapshotError):
            await _run(project, contracts, [{"greets.txt": "new", "words.txt": "b"}], before=before)
    [run] = (project / ".contexer" / "runs").iterdir()
    assert _text(project) == "old" and (run / ASKING).is_file()
    return run.name


@pytest.mark.parametrize("when", ["before the kill", "after the kill"])
@pytest.mark.parametrize(
    ("way", "greets", "again"),
    [("--attempt 1", "new", "in this snapshot"), ("--attempt 0", "old", "in this snapshot"), ("a resume", "new", "in attempt 1")],
)
def test_what_puts_the_files_back_after_a_kill_keeps_what_was_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str, way: str, greets: str, again: str
) -> None:
    """Before the kill: it came while the files were put back, once what was saved had been kept. After it: at any time until then."""
    project, contracts = _app(tmp_path)
    (project / "words.txt").write_bytes(b"a")
    (project / "README.md").write_bytes(b"r")
    save = _saves(project, {"docs/mine.txt": MINE, "README.md": MINE})
    run = asyncio.run(_killed(project, contracts, monkeypatch, _meanwhile(project, save if when == "before the kill" else lambda: None)))
    if when == "after the kill":
        save()

    lines = asyncio.run(_resumed(project, run)) if way == "a resume" else _contexer(project, "restore", run, *way.split()).splitlines()
    [said] = [line for line in lines if SAID in line]
    assert '"docs/mine.txt" is kept' in said and f'"README.md" is as {again} again' in said
    assert _text(project) == greets and _text(project, "README.md") == "r" and (project / "docs/mine.txt").read_bytes() == MINE
    assert not (project / ".contexer" / "runs" / run / ASKING).exists()
    assert not [line for line in lines if "back to where the run left off" in line and "mine.txt" in line]
    _bring_back(project, said)
    assert (project / "README.md").read_bytes() == MINE and _text(project) == greets


def test_a_file_the_kill_left_half_put_back_is_nobodys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    (project / "words.txt").write_bytes(b"a")
    run = asyncio.run(_killed(project, contracts, monkeypatch))
    (project / "greets.txt").write_bytes(b"new")

    told = _contexer(project, "restore", run, "--attempt", "1")
    assert SAID not in told and _text(project) == "new" and _text(project, "words.txt") == "b" and "during-asked" not in _refs(project)


def test_what_was_saved_can_be_asked_for_while_the_files_are_still_not_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It puts none of the attempt's files back, so the run is still one that was killed in that time."""
    project, contracts = _app(tmp_path)
    run = asyncio.run(_killed(project, contracts, monkeypatch, _meanwhile(project, _saves(project, {"words.txt": MINE}))))
    (project / "words.txt").write_bytes(b"typed over")

    _contexer(project, "restore", run, "--during-asked")
    assert (project / "words.txt").read_bytes() == MINE and _text(project) == "old"
    assert (project / ".contexer" / "runs" / run / ASKING).is_file()


def test_a_run_in_which_nothing_was_saved_then_has_no_such_snapshot(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = asyncio.run(_run(project, contracts, [{"greets.txt": "new"}]))
    shown = CliRunner().invoke(cli, ["restore", ran.outcome.run_id, "--during-asked", "--dir", str(project)], env={"COLUMNS": "400"})
    assert shown.exit_code == 1 and "No snapshot 'during-asked'" in shown.output and _text(project) == "new"


def test_a_folder_of_many_files_made_then_is_kept_and_the_files_still_go_back(tmp_path: Path) -> None:
    """Somebody unpacked an archive there. Their names together are longer than a command line may be."""
    run, shadow, held = "20261224-100000-aaaa", ShadowRepo(tmp_path), ""
    for name in ("0", "asked"):
        (tmp_path / "app.js").write_text(name, encoding="utf-8")
        held = shadow.snapshot(f"{run}/{name}")
    names = {f"unpacked/{'a long name ' * 5}{number}.txt" for number in range(600)}
    _saves(tmp_path, dict.fromkeys(names, MINE))()

    assert keep_saved(shadow, run) and shadow.restore(held) == []
    assert _text(tmp_path, "app.js") == "asked" and {path for path in _files(tmp_path) if path != "app.js"} == names
    assert ShadowRepo(tmp_path, run).made_meanwhile == names


@pytest.mark.parametrize("note", ["no list", "7", '["made.txt"]', '[["app.js"], {"app.js": 1}, null]'])
def test_a_snapshot_somebody_else_wrote_there_keeps_no_file_unnamed(tmp_path: Path, note: str) -> None:
    """The snapshots are in the project, where the coding agent's shell can write. A file that only the note names is removed as any other."""
    run, shadow = "20261224-100000-aaaa", ShadowRepo(tmp_path)
    (tmp_path / "app.js").write_bytes(b"1")
    found = shadow.snapshot(f"{run}/0")
    shadow.snapshot(f"{run}/during-asked", note)
    (tmp_path / "made.txt").write_bytes(b"x")
    again = ShadowRepo(tmp_path, run)

    assert again.made_meanwhile == set() and again.restore(found) == [] and not (tmp_path / "made.txt").exists()


# -- a database the project keeps in git ------------------------------------------------------------------------------------------------


def test_a_database_is_kept_and_brought_back_with_its_log(tmp_path: Path) -> None:
    """The newest rows are in the log alone: the one without the other is another database, or a damaged one."""
    (tmp_path / ".gitignore").write_text("!seed.db\n", encoding="utf-8")
    seed, run = _create(tmp_path, "seed.db"), "20261224-100000-aaaa"
    shadow, held = ShadowRepo(tmp_path), ""
    for name in ("0", "asked"):
        (tmp_path / "app.js").write_text(name, encoding="utf-8")
        held = shadow.snapshot(f"{run}/{name}")
    _killed_after(tmp_path, "seed.db", 3)
    assert Path(f"{seed}-wal").stat().st_size

    assert keep_saved(shadow, run) and shadow.restore(held) == []
    assert not Path(f"{seed}-wal").exists()
    said = what_became(shadow, run, held, "in attempt 1")
    assert '"seed.db" is as in attempt 1 again' in said and "-wal" not in said
    _bring_back(tmp_path, said)
    with sqlite3.connect(seed) as rows:
        assert rows.execute("select count(*) from notes").fetchone() == (5,)
    rows.close()
