"""The folder of one run belongs to that run alone, also when two of them start in the same second (#524)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from contexer.evidence import rundir
from contexer.evidence.rundir import RunDir


def _draws(monkeypatch: pytest.MonkeyPatch, *names: str) -> Iterator[str]:
    """The same second for every run, and ``names`` for the random part of its name."""
    drawn = iter(names)
    monkeypatch.setattr(rundir.time, "strftime", lambda form: "20261227-101934")
    monkeypatch.setattr(rundir.secrets, "token_hex", lambda size: next(drawn))
    return drawn


def test_a_name_that_is_taken_is_drawn_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _draws(monkeypatch, "0f82", "0f82", "0f82", "a1c4")
    first = RunDir.create(tmp_path)
    (first.path / "result.json").write_text("the first run's", encoding="utf-8")
    second = RunDir.create(tmp_path)
    assert (first.run_id, second.run_id) == ("20261227-101934-0f82", "20261227-101934-a1c4")
    assert list(second.path.iterdir()) == [] and (first.path / "result.json").read_text(encoding="utf-8") == "the first run's"


def test_it_does_not_draw_for_ever(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    left = _draws(monkeypatch, *["0f82"] * 1000)
    RunDir.create(tmp_path)
    with pytest.raises(FileExistsError):
        RunDir.create(tmp_path)
    assert next(left) == "0f82"


def test_a_folder_that_cannot_be_made_says_why_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    left = _draws(monkeypatch, "0f82", "a1c4")

    def refused(self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        raise PermissionError(13, "Permission denied", str(self))

    (tmp_path / ".contexer" / "runs").mkdir(parents=True)
    monkeypatch.setattr(rundir, "ensure_contexer_dir", lambda project: tmp_path / ".contexer")
    monkeypatch.setattr(Path, "mkdir", refused)
    with pytest.raises(PermissionError):
        RunDir.create(tmp_path)
    assert next(left) == "a1c4"
