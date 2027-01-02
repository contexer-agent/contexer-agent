"""`contexer demo`: the zero-setup first run."""

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.contract import ContractStore
from contexer.demo import DEMO_ROOT, create_demo_project, fixed_app_js, holds_demo

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo"


def test_bundled_demo_matches_the_benchmark_fixture() -> None:
    """The demo is the benchmark's todo app; keep them from drifting apart."""
    for name in ("index.html", "style.css"):
        assert (DEMO_ROOT / name).read_bytes() == (FIXTURE / "app" / name).read_bytes()
    assert (DEMO_ROOT / "app.fixed.js").read_bytes() == (FIXTURE / "app" / "app.js").read_bytes()
    assert (DEMO_ROOT / "app.js").read_bytes() == (FIXTURE / "bugs" / "complete-throws" / "app.js").read_bytes()
    assert (DEMO_ROOT / "contract.json").read_bytes() == (
        FIXTURE / "app" / ".contexer" / "contracts" / "todo-basics.json"
    ).read_bytes()


def test_create_demo_project_installs_an_approved_contract(tmp_path: Path) -> None:
    project = create_demo_project(tmp_path / "demo")
    assert ContractStore(project).load("todo-basics").status == "approved"


def test_a_folder_holding_the_demo_is_reset_to_the_seeded_bug(tmp_path: Path) -> None:
    """`contexer demo` then `contexer demo --fix` reuse one folder (issue #177)."""
    project = create_demo_project(tmp_path / "demo")
    (project / "app.js").write_text(fixed_app_js(), encoding="utf-8")  # what --fix leaves behind
    (project / ".contexer" / "runs" / "20261207-000000-abcd").mkdir(parents=True)
    (project / ".contexer" / "shadow.git").mkdir()

    assert holds_demo(project)
    assert create_demo_project(project) == project
    assert (project / "app.js").read_bytes() == (DEMO_ROOT / "app.js").read_bytes()
    assert ContractStore(project).load("todo-basics").status == "approved"
    assert (project / ".contexer" / "runs" / "20261207-000000-abcd").is_dir()  # earlier reports are kept


def test_a_folder_with_other_files_is_still_refused(tmp_path: Path) -> None:
    other = tmp_path / "mine"
    other.mkdir()
    (other / "notes.txt").write_text("keep me", encoding="utf-8")
    assert not holds_demo(other)
    with pytest.raises(FileExistsError):
        create_demo_project(other)

    # The demo's files plus one of the user's: not ours to overwrite.
    project = create_demo_project(tmp_path / "demo")
    (project / "server.py").write_text("print('mine')", encoding="utf-8")
    assert not holds_demo(project)
    with pytest.raises(FileExistsError):
        create_demo_project(project)

    # The same three file names without the demo's contract: someone else's app.
    lookalike = tmp_path / "lookalike"
    lookalike.mkdir()
    for name in ("index.html", "style.css", "app.js"):
        (lookalike / name).write_text("mine", encoding="utf-8")
    assert not holds_demo(lookalike)
    with pytest.raises(FileExistsError):
        create_demo_project(lookalike)
    assert (lookalike / "app.js").read_text(encoding="utf-8") == "mine"


def test_demo_refuses_a_folder_with_other_files(tmp_path: Path) -> None:
    other = tmp_path / "mine"
    other.mkdir()
    (other / "notes.txt").write_text("keep me", encoding="utf-8")
    result = CliRunner().invoke(app, ["demo", "--dir", str(other)])
    assert result.exit_code == 2, result.output
    assert "not empty" in result.output
    assert (other / "notes.txt").read_text(encoding="utf-8") == "keep me"


def test_demo_then_demo_fix_then_demo_again_in_one_folder(tmp_path: Path) -> None:
    """The demo's own next step works, and so does running the demo twice (issue #177)."""
    runner = CliRunner()
    folder = str(tmp_path / "demo")
    first = runner.invoke(app, ["demo", "--dir", folder])
    assert first.exit_code == 1, first.output

    fixed = runner.invoke(app, ["demo", "--dir", folder, "--fix"])
    assert fixed.exit_code == 0, fixed.output
    assert "SIMULATED" in fixed.output
    assert "Reused" in fixed.output

    again = runner.invoke(app, ["demo", "--dir", folder])
    assert again.exit_code == 1, again.output
    assert "refesh is not defined" in again.output  # the seeded bug is back


def test_demo_catches_the_bug_then_fix_passes(tmp_path: Path) -> None:
    runner = CliRunner()
    caught = runner.invoke(app, ["demo", "--dir", str(tmp_path / "a")])
    assert caught.exit_code == 1, caught.output
    assert "refesh is not defined" in caught.output

    fixed = runner.invoke(app, ["demo", "--dir", str(tmp_path / "b"), "--fix"])
    assert fixed.exit_code == 0, fixed.output
    assert "SIMULATED" in fixed.output
    # The demo shows the loop people will run: the same one as `contexer run`.
    import json

    runs = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "b" / ".contexer" / "runs").glob("*/run.json")]
    assert [r["engine"] for r in runs] == ["graph"] and runs[0]["terminal"] == "succeeded"

def test_the_repair_loop_of_the_demo_is_shown_as_a_run_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is where a new user first sees a run, so it has the view of `contexer run`, and takes it away at the end."""
    from contexer.cli import demo_cli, runview

    seen: list[str] = []

    class Watched(runview.RunView):
        def handle(self, event: Any) -> None:
            seen.append(event.kind)
            super().handle(event)

        def stop(self) -> None:
            seen.append("stopped")
            super().stop()

    monkeypatch.setattr(demo_cli, "RunView", Watched)
    fixed = CliRunner().invoke(app, ["demo", "--dir", str(tmp_path / "demo"), "--fix"])
    assert fixed.exit_code == 0, fixed.output
    assert {"check-start", "check-done", "verdict"} <= set(seen) and seen[-1] == "stopped"
    assert "Attempt 1" in fixed.output and "7 of 7 checks proven" in fixed.output
