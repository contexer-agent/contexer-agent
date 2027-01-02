"""A run that starts where another was killed says so, with the two ways on: `--resume` and `contexer restore` (#269)."""

from __future__ import annotations

from pathlib import Path

import pytest

from contexer.checkpoint import ShadowRepo
from contexer.graph import GraphController, resume_point
from contexer.graph.context import ASKING_FILE
from tests.loop_helpers import GOOD_JS, RecordingAgent, Replays, contract, copy_todo
from tests.test_runs_cli import KILLED, killed_run


def _killed(project: Path) -> Path:
    """Killed in its first turn: the project was "old", and the turn had written two files."""
    (project / "app.js").write_text("old", encoding="utf-8")
    ShadowRepo(project).snapshot(f"{KILLED}/0")
    folder = killed_run(project, after="plan")
    (project / "app.js").write_text("half-made", encoding="utf-8")
    (project / "new.js").write_text("half-made too", encoding="utf-8")
    return folder


def test_it_names_the_run_its_files_and_both_ways_on(tmp_path: Path) -> None:
    _killed(tmp_path)
    said = resume_point.left_by_a_kill(tmp_path)
    assert f"Run {KILLED} was ended before it finished" in said
    assert '2 files are not as it found them' in said and 'among them: "app.js", "new.js".' in said
    assert said.index(f"`contexer run --resume {KILLED}`") < said.index(f"`contexer restore {KILLED} --attempt 0`") < said.index("--undo`")
    assert "any change of your own since then among them" in said and "undoes your own changes too" in said
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "half-made"  # it only says so


def test_it_names_no_file_that_is_as_it_was_found(tmp_path: Path) -> None:
    _killed(tmp_path)
    (tmp_path / "app.js").write_text("old", encoding="utf-8")
    (tmp_path / "new.js").unlink()
    said = resume_point.left_by_a_kill(tmp_path)
    assert f"`contexer run --resume {KILLED}`" in said and "restore" not in said and "as it found" not in said


def test_a_damaged_snapshot_refuses_no_run(tmp_path: Path) -> None:
    _killed(tmp_path)
    shadow = ShadowRepo(tmp_path)
    tree = shadow._git("rev-parse", f"refs/contexer/{KILLED}/0^{{tree}}").strip()
    lost = shadow.git_dir / "objects" / tree[:2] / tree[2:]
    lost.chmod(0o600)
    lost.unlink()
    said = resume_point.left_by_a_kill(tmp_path)
    assert f"`contexer run --resume {KILLED}`" in said and "restore" not in said


@pytest.mark.parametrize("how", ["it finished", "a later run took the files", "it is the one resumed", "no run"])
def test_it_says_nothing_otherwise(tmp_path: Path, how: str) -> None:
    resumed = ""
    if how != "no run":
        folder = _killed(tmp_path)
    if how == "it finished":
        (folder / "run.json").write_text('{"terminal": "failed_checks"}', encoding="utf-8")
    elif how == "a later run took the files":
        later = killed_run(tmp_path, "20261017-100000-dddd")
        (later / "run.json").write_text('{"terminal": "succeeded"}', encoding="utf-8")
    elif how == "it is the one resumed":
        resumed = KILLED
    assert resume_point.left_by_a_kill(tmp_path, resumed) == ""


def test_what_is_said_of_the_code_as_it_was_found_is_not_said_twice(tmp_path: Path) -> None:
    """Killed while the project held the code as it was found: that line has its own commands (#370)."""
    folder = _killed(tmp_path)
    (folder / ASKING_FILE).write_text('{"attempt": 1}', encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    for name in ("1", "asked"):
        shadow.snapshot(f"{KILLED}/{name}")
    (tmp_path / "app.js").write_text("edited since", encoding="utf-8")
    said = resume_point.left_by_a_kill(tmp_path)
    assert "held the code as it was found" in said and "ended before it finished" not in said


@pytest.mark.anyio
async def test_a_new_run_says_it_before_its_first_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    Replays(monkeypatch)
    project = copy_todo(tmp_path)
    _killed(project)
    said: list[str] = []

    (project / "app.js").write_text(GOOD_JS, encoding="utf-8")
    await GraphController(project, RecordingAgent([{}]), on_event=lambda _kind, message: said.append(message)).run(contract(project))
    told = [line for line in said if f"Run {KILLED} was ended before it finished" in line]
    assert len(told) == 1 and "new.js" in told[0], said


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
