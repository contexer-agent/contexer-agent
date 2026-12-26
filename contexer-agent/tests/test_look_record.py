"""What a run measured is taken from its folder only while it is what was measured: the coding agent can write there.

A "before" that is not the project's own would excuse what a change broke, or blame it for what was there.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.graph.look_record as look_record
from contexer.evidence.rundir import write_whole
from contexer.look.models import Look, Looks, PageFacts

EARLIER = "20270101-000000-aaaa"
LOOKS = Looks(looks=[Look(path="/", after="old/check", pages=[PageFacts(width=375, height=812, elements=3)])], why="one page had no time")


def _ctx(project: Path, run: str = "20270101-010000-bbbb") -> Any:
    folder = project / ".contexer" / "runs" / run
    (folder / "baseline").mkdir(parents=True)
    return SimpleNamespace(project=project, run=SimpleNamespace(path=folder, run_id=run))


def test_the_look_that_another_run_began_with_is_the_one_it_measured_or_none(tmp_path: Path) -> None:
    earlier, now = _ctx(tmp_path, EARLIER), _ctx(tmp_path)
    file = earlier.run.path / "baseline" / "look.json"
    write_whole(file, look_record.text_of(LOOKS))
    assert look_record.measured_in(now, EARLIER, "look.json") is None  # nobody noted that it is that run's
    look_record.note_measured(earlier, LOOKS)
    assert look_record.measured_in(now, EARLIER, "look.json") == LOOKS
    forged = LOOKS.model_copy(deep=True)
    forged.looks[0].pages[0].elements += 1
    write_whole(file, look_record.text_of(forged))
    assert look_record.measured_in(now, EARLIER, "look.json") is None
    assert look_record.measured_in(now, f"../{EARLIER}", "look.json") is None


def test_only_so_many_notes_are_kept_and_the_newest_of_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(look_record, "MAX_RUNS", 2)
    for run in ("20270103-000000-aaaa", "20270101-000000-aaaa", "20270102-000000-aaaa"):
        look_record.note_measured(_ctx(tmp_path, run), Looks())
    assert sorted(file.stem for file in look_record._notes(tmp_path).iterdir()) == ["20270102-000000-aaaa", "20270103-000000-aaaa"]


def test_no_note_is_in_the_project(tmp_path: Path) -> None:
    look_record.note_measured(_ctx(tmp_path, EARLIER), LOOKS)
    assert not look_record._notes(tmp_path).is_relative_to(tmp_path) and list(look_record._notes(tmp_path).iterdir())
