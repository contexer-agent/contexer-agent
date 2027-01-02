"""Who is working, on what, for how long: the lanes, the named clocks, the replay and the mascot of the run view.

Three actors take part in a run and only one of them edits the project. The view used to say "Agent working"
and list `Edit app.js` under it, which read as Contexer editing (#233); its clocks had no names (#232); and a
replay was one line until the verdict (#234).
"""

from __future__ import annotations

import io
import re
from typing import Any

import pytest
from rich.console import Console

from contexer.cli import term
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent

CHECKS = [
    {"id": "add", "description": "Adding a task shows it in the list", "executable": True},
    {"id": "count", "description": "Completing a task lowers the remaining count", "executable": True},
    {"id": "delete", "description": "Deleting a task removes it and lowers the count", "executable": True},
]
AGENT = "opencode (azure/DeepSeek-V4.1)"


@pytest.fixture(autouse=True)
def _unicode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)


def _view(width: int = 100, **kwargs: Any) -> tuple[RunView, Console]:
    console = Console(record=True, width=width, force_terminal=False, color_system=None)
    return RunView(console, agent=AGENT, **kwargs), console


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _block(view: RunView, now: float, width: int = 100, height: int = 40) -> list[str]:
    shown = Console(record=True, width=width, height=height, force_terminal=False, color_system=None)
    shown.print(view.live_block(now=now))
    return [line.rstrip() for line in shown.export_text().splitlines() if line.strip()]


def _lane(lines: list[str], name: str) -> str:
    """The lane of ``name``: the line that begins with it, after its mark."""
    return next(line for line in lines if re.match(rf"^\W*{re.escape(name)}\b", line))


def _turn(view: RunView) -> None:
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent=AGENT, model="azure/DeepSeek-V4.1", actor="coder")
    _send(view, "agent", "Edit app.js", at=5, tool="Edit", target="app.js", files=1)


def _replay(view: RunView, at: float = 30.0) -> None:
    _send(view, "agent-done", "x", at=at - 2, n=1, status="completed", seconds=20.0, files=1, spent_usd=0.0)
    _send(view, "phase", "Attempt 1: proving 3 checks in Chromium", at=at, n=1, proving=3, actor="chromium")
    _send(view, "browser", at=at + 1, actor="chromium", contract="todo", browser="chromium", version="131.0.6778.33", headless=True, url="http://127.0.0.1:5173", checks=3)


# -- #233: one lane for each actor, always in the same place ---------------------------------------------


def test_a_tool_call_is_drawn_under_the_coding_agent_by_its_own_name() -> None:
    view, _ = _view()
    _turn(view)
    lines = _block(view, 25.0)

    names = [next((name for name in ("contexer", "opencode", "chromium") if re.match(rf"^\W*{name}\b", line)), "") for line in lines]
    assert [name for name in names if name] == ["contexer", "opencode", "chromium"]  # the same order, whoever works
    coder = _lane(lines, "opencode")
    assert "azure/DeepSeek-V4.1" in coder and "writing the code" in coder
    assert lines[lines.index(coder) + 1] == "      1 tool call · 1 file changed"  # its counts, on a line of their own
    assert "Agent working" not in "\n".join(lines)  # a fixed word for whoever it is said nothing
    call = next(i for i, line in enumerate(lines) if "Edit app.js" in line)
    assert lines.index(coder) < call < lines.index(_lane(lines, "chromium"))  # its call is under its lane, not Contexer's


def test_while_the_agent_works_contexer_says_it_only_guides_and_waits() -> None:
    view, _ = _view()
    _turn(view)
    contexer = _lane(_block(view, 25.0), "contexer")
    assert "never edits your code" in contexer and "waiting for opencode" in contexer


def test_a_step_of_contexers_own_agents_names_the_agent_its_model_and_that_it_only_reads() -> None:
    view, _ = _view()
    _send(view, "phase-quiet", "Reading the project to plan the work", at=2, actor="contexer", agent="planner", model="gpt-5.4")
    lines = _block(view, 16.0)
    contexer = _lane(lines, "contexer")
    assert "Reading the project to plan the work · this step 0:14" in contexer
    assert lines[lines.index(contexer) + 1] == "      Planner (gpt-5.4, reads only)"  # under its lane, as the agent's calls are
    assert "not started" in _lane(lines, "opencode")  # named before its first turn, from the run's settings


def test_at_eighty_columns_the_agent_of_contexers_that_works_is_still_named() -> None:
    """A real run at 80 columns: the lane had room for the sentence and dropped who was reading, and its clock."""
    view, _ = _view(80)
    _send(view, "phase-quiet", "Reading the change before it is handed over", at=2, actor="contexer", agent="reviewer", model="gpt-5.4")
    lines = _block(view, 7.0, width=80)
    contexer = _lane(lines, "contexer")
    assert contexer.endswith("Reading the change before it is handed over · this step 0:05")
    assert lines[lines.index(contexer) + 1] == "      Reviewer (gpt-5.4, reads only)"


def test_the_attempt_line_says_what_the_attempt_is_at_not_how_it_began() -> None:
    """It said "implementing" while the checks were replayed and while the change was reviewed."""
    view, _ = _view(max_attempts=3)
    _turn(view)
    assert "Attempt 1 of at most 3 · implementing" in _block(view, 20.0)[1]
    _replay(view)
    assert "Attempt 1 of at most 3 · proving" in _block(view, 32.0)[1]
    _send(view, "verdict", "x", at=40, n=1, outcome="pass", verified=3, total=3, checks=[], others_failing=0)
    _send(view, "phase-quiet", "Reading the change before it is handed over", at=41, actor="contexer", agent="reviewer", model="gpt-5.4")
    assert "Attempt 1 of at most 3 · reviewing" in _block(view, 42.0)[1]


def test_a_project_command_is_contexers_work_not_the_agents() -> None:
    view, _ = _view()
    _turn(view)
    _replay(view)
    _send(view, "verdict", "x", at=40, n=1, outcome="pass", checks=[{"id": c["id"], "verdict": "verified", "evidence": ""} for c in CHECKS], others_failing=0)
    _send(view, "command-start", "Running npm run test", at=41, name="test", command="npm run test")
    lines = _block(view, 60.0)
    assert "Running npm run test" in _lane(lines, "contexer") and "idle" in _lane(lines, "opencode")


# -- #232: every clock has a name ------------------------------------------------------------------------


def test_every_clock_in_the_block_says_what_it_counts() -> None:
    view, _ = _view(max_attempts=3, budget_usd=5.0)
    _turn(view)
    _send(view, "agent", "Bash npm test", at=10, tool="Bash", target="npm test", running=True)
    lines = _block(view, 65.0)
    text = "\n".join(lines)

    assert "this turn 1:05" in _lane(lines, "opencode")
    assert "Run npm test · this call 55s" in text
    assert "run 1m 05s" in text
    for clock in re.finditer(r"\d+:\d\d|\d+m \d\ds|\b\d+s\b", text):
        before = text[: clock.start()].rstrip()
        assert before.endswith(("this turn", "this call", "this step", "this replay", "run", "for")), text[max(0, clock.start() - 40) : clock.end()]


def test_at_eighty_columns_a_lane_drops_a_whole_part_and_cuts_none() -> None:
    """The first build of the lanes cut "3 tool calls · 1 …" and "waiting for claude-…" in a terminal of 80."""

    def block(width: int) -> list[str]:
        view = RunView(Console(record=True, width=width, force_terminal=False, color_system=None), agent="claude-code (claude-sonnet-4-5-20250929)")
        _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
        _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="claude-code", model="claude-sonnet-4-5-20250929", actor="coder")
        _send(view, "agent", "Edit app.js", at=5, tool="Edit", target="app.js", files=1)
        _send(view, "agent-usage", at=6, tokens=12_431, cost_usd=0.31)
        return _block(view, 65.0, width=width)

    lines = block(80)

    coder = _lane(lines, "claude-code")
    assert "writing the code · this turn 1:05" in coder  # what it does and for how long are never the part that goes
    assert lines[lines.index(coder) + 1] == "      1 tool call · 1 file changed · 12.4k tokens · $0.31"
    contexer = _lane(lines, "contexer")
    assert contexer.endswith("guides and checks, never edits your code")  # "waiting for claude-code" had no room
    assert not any("…" in line for line in (coder, contexer, _lane(lines, "chromium")))
    assert all(len(line) <= 80 for line in lines)

    wide = block(120)
    assert "claude-sonnet-4-5-20250929 · writing the code · this turn 1:05" in _lane(wide, "claude-code")
    assert "waiting for claude-code" in _lane(wide, "contexer")


# -- #234: a replay is shown check by check, with the browser that runs it ---------------------------------


def test_a_replay_names_the_browser_and_marks_each_check_as_it_is_replayed() -> None:
    view, console = _view()
    _turn(view)
    _replay(view)
    _send(view, "check-start", at=31, actor="chromium", contract="todo", id="add", index=1, of=3)
    _send(view, "check-done", at=32, actor="chromium", contract="todo", id="add", index=1, of=3, passed=True, seconds=0.8, flaky=False)
    _send(view, "check-start", at=32, actor="chromium", contract="todo", id="count", index=2, of=3)
    lines = _block(view, 34.0)

    chromium = _lane(lines, "chromium")
    assert "Chromium 131.0.6778.33 (headless)" in chromium and "replaying check 2 of 3" in chromium
    assert any("1 of 3 replayed · this replay 0:04" in line for line in lines)  # the bar, and its clock
    assert "waiting for chromium" in _lane(lines, "contexer")
    marks = {c["id"]: next(line for line in lines if c["description"] in line).split()[0] for c in CHECKS}
    assert marks == {"add": "✓", "count": "›", "delete": "·"}

    stays = console.export_text()
    assert stays.count("Chromium 131.0.6778.33 (headless) replays 3 checks at http://127.0.0.1:5173") == 1


def test_the_browser_is_said_once_for_a_replay_of_several_contracts() -> None:
    view, console = _view()
    _turn(view)
    _replay(view)
    _send(view, "browser", at=36, actor="chromium", contract="earlier", browser="chromium", version="131.0.6778.33", headless=True, url="http://127.0.0.1:5173", checks=4)
    assert console.export_text().count("replays 3 checks") == 1


def test_a_check_that_failed_in_this_replay_is_marked_before_the_verdict() -> None:
    view, _ = _view()
    _turn(view)
    _replay(view)
    _send(view, "check-start", at=31, actor="chromium", contract="todo", id="add", index=1, of=3)
    _send(view, "check-done", at=32, actor="chromium", contract="todo", id="add", index=1, of=3, passed=False, seconds=2.4, flaky=False)
    line = next(line for line in _block(view, 33.0) if "Adding a task" in line)
    assert line.split()[0] == "✗"


def test_a_check_that_could_not_be_tried_is_not_counted_or_marked_as_failed() -> None:
    view, _ = _view()
    _turn(view)
    _replay(view)
    _send(view, "check-done", at=32, actor="chromium", contract="todo", id="add", index=1, of=3, passed=False, verdict="unverified", seconds=0.8, flaky=False)
    lines = _block(view, 33.0)
    assert any("1 of 3 replayed" in line for line in lines) and "failed" not in "\n".join(lines)
    assert next(line for line in lines if "Adding a task" in line).split()[0] == "?"
    _send(view, "check-done", at=34, actor="chromium", contract="todo", id="count", index=2, of=3, passed=False, verdict="refuted", seconds=0.8, flaky=False)
    _send(view, "check-done", at=35, actor="chromium", contract="todo", id="delete", index=3, of=3, passed=False, seconds=0.8, flaky=False)  # an older run's event
    lines = _block(view, 36.0)
    assert any("3 of 3 replayed · 2 failed" in line for line in lines)
    assert next(line for line in lines if "Completing a task" in line).split()[0] == "✗"


def test_after_the_verdict_the_browser_lane_says_what_the_last_replay_proved() -> None:
    view, _ = _view()
    _turn(view)
    _replay(view)
    rows = [{"id": "add", "verdict": "verified", "evidence": ""}, {"id": "count", "verdict": "refuted", "evidence": "got 1"}, {"id": "delete", "verdict": "verified", "evidence": ""}]
    _send(view, "verdict", "x", at=40, n=1, outcome="fail", verified=2, total=3, checks=rows, others_failing=0)
    chromium = _lane(_block(view, 41.0), "chromium")
    assert "last replay: 2 of 3 proven" in chromium


def test_verbose_keeps_each_replayed_check_as_a_line() -> None:
    view, console = _view(verbose=True)
    _turn(view)
    _replay(view)
    _send(view, "check-start", at=31, actor="chromium", contract="todo", id="add", index=1, of=3)
    _send(view, "check-done", at=32, actor="chromium", contract="todo", id="add", index=1, of=3, passed=True, seconds=0.8, flaky=False)
    assert "✓ Adding a task shows it in the list · 0.8s" in console.export_text()


# -- #233, in a log: `--plain` and `--verbose` name the agent on every call --------------------------------


def test_plain_output_names_the_agent_on_every_tool_call_and_on_what_it_says() -> None:
    out = io.StringIO()
    view = RunView(term.plain_console(out), agent=AGENT)
    _turn(view)
    _send(view, "agent-says", "I'll add a delete button to every row", at=6)
    text = out.getvalue()
    assert "opencode > Edit app.js" in text
    assert 'opencode: "I\'ll add a delete button to every row"' in text
    assert "o o" not in text and "╭" not in text  # no mascot in a log


def test_a_step_of_contexers_own_is_named_in_a_log_too() -> None:
    out = io.StringIO()
    view = RunView(term.plain_console(out), agent=AGENT)
    _send(view, "phase-quiet", "Reading the project to plan the work", actor="contexer", agent="planner", model="gpt-5.4")
    assert "Contexer's Planner (gpt-5.4, reads only): Reading the project to plan the work" in out.getvalue()


# -- #232: the mascot ------------------------------------------------------------------------------------


def _face(lines: list[str]) -> str:
    """What is between the mascot's cheeks, on the second line of the block."""
    return re.match(r"^\s*[│|](...)[│|]", lines[1]).group(1)  # type: ignore[union-attr]


def test_the_block_begins_with_the_mascot_beside_the_plan_the_attempt_and_the_run_clock() -> None:
    view, _ = _view(max_attempts=3)
    _turn(view)
    lines = _block(view, 25.0)
    assert lines[0].lstrip().startswith("╭───╮") and "build" in lines[0]
    assert "Attempt 1 of at most 3 · implementing" in lines[1]
    assert lines[2].lstrip().startswith("╰─┬─╯") and "run 25s" in lines[2]


def test_the_mascots_face_follows_the_run() -> None:
    view, _ = _view()
    _send(view, "phase-quiet", "Reading the project to plan the work", actor="contexer", agent="planner")
    assert _face(_block(view, 1.0)) == "• •"  # reading
    _turn(view)
    assert _face(_block(view, 6.0)) in ("o o", "oo ", " oo")  # the agent works: it watches
    _replay(view)
    assert _face(_block(view, 31.0)) in ("◉ ◉", "● ●")  # the browser replays: eyes wide
    passed = [{"id": c["id"], "verdict": "verified", "evidence": ""} for c in CHECKS]
    _send(view, "verdict", "x", at=40, n=1, outcome="pass", checks=passed, others_failing=0)
    assert _face(_block(view, 41.0)) == "^ ^"


def test_a_failed_verdict_and_a_silent_model_have_faces_of_their_own() -> None:
    view, _ = _view()
    _turn(view)
    _send(view, "agent-idle", at=6)
    assert _face(_block(view, 200.0)) == "z z"  # nothing from the model for three minutes
    _replay(view, at=210.0)
    failed = [{"id": c["id"], "verdict": "refuted", "evidence": ""} for c in CHECKS]
    _send(view, "verdict", "x", at=220, n=1, outcome="fail", checks=failed, others_failing=0)
    assert _face(_block(view, 221.0)) == "> <"


def test_the_mascot_moves_while_the_agent_works() -> None:
    view, _ = _view()
    _turn(view)
    faces = {_face(_block(view, 5.0 + tick / 4)) for tick in range(48)}  # twelve seconds, four frames a second
    assert len(faces) >= 2 and "- -" in faces  # it glances, and it blinks


def test_without_the_box_characters_the_mascot_is_ascii(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: False)
    view, _ = _view()
    _turn(view)
    lines = _block(view, 6.0)
    assert lines[0].lstrip().startswith(".---.") and lines[2].lstrip().startswith("'-+-'")
    assert all(ord(char) < 128 for char in "".join(line[:8] for line in lines[:3]))


def test_a_narrow_terminal_has_no_mascot_and_still_names_the_lanes() -> None:
    view, _ = _view(width=50)
    _turn(view)
    lines = _block(view, 6.0, width=50)
    assert "╭" not in "\n".join(lines) and all(len(line) <= 50 for line in lines)
    assert _lane(lines, "opencode") and _lane(lines, "contexer")


def test_the_block_never_grows_past_the_screen() -> None:
    view, _ = _view()
    many = [{"id": f"c{n}", "description": f"Behaviour number {n}", "executable": True} for n in range(40)]
    _send(view, "checks", contract_id="todo", goal="g", checks=many, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent=AGENT, actor="coder")
    for n in range(5):
        _send(view, "agent", f"Edit file{n}.js", at=n)
    _send(view, "agent-says", "Working through the list", at=6)
    shown = Console(record=True, width=100, height=24, force_terminal=False, color_system=None)
    view.console = shown
    shown.print(view.live_block(now=7.0))
    text = shown.export_text()
    assert len(text.splitlines()) <= 23 and "more" in text  # one row is left for the cursor
