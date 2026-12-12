"""Where a run's time went: the baseline, the coding turns, the replays and the review (#261).

Seen on a real project: a run of 34 minutes in which the replays took 9 and 10 minutes and the baseline 95
seconds, and nothing said so. The times are measured around the graph's nodes, kept in the state (so a
resumed run keeps counting), written to ``run.json`` and said at the end of the run and by ``runs show``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app
from contexer.cli.run_cli import _render
from contexer.cli.usage import phase_words
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController, facts
from contexer.graph.context import RunEvent
from tests.loop_helpers import GOOD_JS, RecordingAgent, copy_todo, fast_runner
from tests.test_graph_regressions import _split

PHASES = {"baseline": 95.2, "turns": 240.4, "replays": 1150.0, "review": 31.0}
WORDS = "baseline 1m 35s · coding turns 4m 00s · replays 19m 10s · review 31s · the rest 8m 43s"


def test_a_node_adds_its_seconds_to_its_phase() -> None:
    assert facts.with_phase({}, "coder_turn", 2.5) == {"turns": 2.5}
    assert facts.with_phase({"turns": 2.5, "baseline": 1.0}, "coder_turn", 1.5) == {"turns": 4.0, "baseline": 1.0}
    assert facts.with_phase({"turns": 2.5}, "test", 3.0) == {"turns": 2.5, "replays": 3.0}
    assert facts.with_phase({"turns": 2.5}, "approve", 60.0) is None  # waiting for a person is no phase of the work


def test_the_phases_are_said_in_one_line_with_what_is_left_over() -> None:
    assert phase_words(PHASES, 2040.0) == WORDS
    assert phase_words({"turns": 12.0, "replays": 30.0}, 42.0) == "coding turns 12s · replays 30s"  # nothing left over, no baseline
    assert phase_words({}, 42.0) == ""  # a run.json written before the times were kept


@pytest.mark.anyio
async def test_a_run_keeps_the_time_of_each_phase(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    new, earlier = _split(project)
    details: list[RunEvent] = []
    controller = GraphController(
        project, RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}]), RunSettings(max_repair_rounds=1), runner=fast_runner(), on_detail=details.append
    )
    outcome = await controller.run(new, [earlier])
    assert outcome.terminal == "succeeded", outcome.reason
    assert set(outcome.phases) >= {"baseline", "turns", "replays"}
    assert all(seconds > 0 for seconds in outcome.phases.values())
    assert sum(outcome.phases.values()) <= outcome.duration_seconds + 0.5
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["phases"] == outcome.phases
    [end] = [event.data for event in details if event.kind == "end"]
    assert end["phases"] == {name: round(seconds, 1) for name, seconds in outcome.phases.items()}


def test_the_end_of_a_run_says_where_the_time_went() -> None:
    outcome = RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="succeeded", duration_seconds=2040.0, phases=PHASES)
    out = io.StringIO()
    _render(Console(file=out, width=300, force_terminal=False), outcome)
    assert WORDS in " ".join(out.getvalue().split())


def test_runs_show_says_where_the_time_went(tmp_path: Path) -> None:
    run = "20261211-100000-aaaa"
    folder = tmp_path / ".contexer" / "runs" / run
    folder.mkdir(parents=True)
    attempt = {"n": 1, "kind": "implement", "changed_files": [], "outcome": "pass", "verified": 1, "refuted": 0, "unverified": 0}
    saved = {"terminal": "succeeded", "attempts": [attempt], "duration_seconds": 2040.0, "phases": PHASES}
    (folder / "run.json").write_text(json.dumps(saved), encoding="utf-8")
    shown = CliRunner().invoke(app, ["runs", "show", run, "--dir", str(tmp_path)], env={"COLUMNS": "300"})
    assert shown.exit_code == 0, shown.output
    assert WORDS in " ".join(shown.output.split())
