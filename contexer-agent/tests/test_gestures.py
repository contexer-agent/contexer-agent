"""Which gesture the mascot of a run makes, and at which check it is (``cli/gestures.py``, issue 625).

Driven by the run's real events through ``RunView.handle``, and asked at a given second of the run.
"""

from __future__ import annotations

import copy
import io
from typing import Any

import pytest
from rich.console import Console

from contexer.cli import gestures
from contexer.cli.gestures import FLIGHT, HOLD, MOMENT, Gesture, gesture, replay_place
from contexer.cli.runblock import QUIET_AFTER, QUIET_WARN_AFTER
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent

CHECKS = [{"id": name, "description": name, "executable": True} for name in ("add", "count", "delete", "keep")]


@pytest.fixture
def view() -> RunView:
    made = RunView(Console(file=io.StringIO(), width=100, force_terminal=False, color_system=None), agent="opencode")
    _send(made, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    return made


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _mood(view: RunView, now: float) -> str:
    return gesture(view, now).mood


def _turn(view: RunView, at: float = 0.0) -> None:
    _send(view, "attempt-start", at=at, n=1, doing="implementing", fresh=False, agent="opencode", model="m", actor="coder")


def _call(view: RunView, tool: str, at: float, running: bool = True) -> None:
    _send(view, "agent", f"{tool} x", at=at, tool=tool, target="x", **({"running": True} if running else {}))


def _crew(view: RunView, agent: str, at: float) -> None:
    _send(view, "phase-quiet", "Reading", at=at, actor="contexer", agent=agent, model="m")


def _replay(view: RunView, at: float) -> None:
    _send(view, "phase", "Attempt 1: proving", at=at, n=1, proving=len(CHECKS), actor="chromium")


def _start(view: RunView, check: str, at: float, contract: str = "todo") -> None:
    _send(view, "check-start", at=at, actor="chromium", contract=contract, id=check, index=1, of=4)


def _done(view: RunView, check: str, at: float, passed: bool = True, contract: str = "todo", **data: Any) -> None:
    _send(view, "check-done", at=at, actor="chromium", contract=contract, id=check, index=1, of=4, passed=passed, seconds=0.1, **{"flaky": False, **data})


def _verdict(view: RunView, outcome: str, at: float) -> None:
    _send(view, "verdict", at=at, n=1, outcome=outcome, checks=[], others_failing=0)


# -- each event gives its gesture --------------------------------------------------------------------------


def test_before_anything_happens_it_is_the_plain_owl_at_the_first_check(view: RunView) -> None:
    assert _mood(view, 3.0) == "idle"
    assert replay_place(view, 3.0) == (0, 0, 1.0)


@pytest.mark.parametrize(
    ("agent", "mood"),
    [("intent", "draft"), ("planner", "read"), ("triage", "puzzle"), ("diagnoser", "puzzle"), ("reviewer", "review"), ("somebody", "idle")],
)
def test_each_of_contexers_own_agents_has_its_gesture(view: RunView, agent: str, mood: str) -> None:
    _crew(view, agent, at=2)
    assert _mood(view, 2.0) == _mood(view, 60.0) == mood  # at once, and for as long as it works


@pytest.mark.parametrize("during", ["after the verdict", "in a replay"])
def test_it_looks_closely_while_the_browser_works_beside_the_replay_of_the_checks(view: RunView, during: str) -> None:
    """A double click on a button that saves, a look at the pages: no check of the run is replayed, and the browser works."""
    _replay(view, at=1)
    _start(view, "add", at=2)
    _done(view, "add", at=3)
    if during == "after the verdict":
        _verdict(view, "pass", at=4)
    at, here = 10.0, replay_place(view, 10.0)
    _send(view, "phase-quiet", "Replaying a check with a double click on its last button", at=at, actor="chromium")
    assert _mood(view, at) == _mood(view, 60.0) == "test"  # at once, and for as long as it works
    assert replay_place(view, 60.0) == here  # and it flies nowhere: the wire is of the checks
    _crew(view, "reviewer", at=61)
    assert _mood(view, 62.0) == "review"


@pytest.mark.parametrize(
    ("tool", "mood"),
    [
        # Claude Code
        ("Read", "read"), ("Edit", "write"), ("MultiEdit", "write"), ("Write", "write"), ("NotebookEdit", "write"),
        ("Grep", "search"), ("Glob", "search"), ("codesearch", "search"), ("LS", "search"), ("WebSearch", "search"), ("WebFetch", "read"), ("Bash", "run"),
        # Codex
        ("shell", "run"), ("edit", "write"), ("delete", "write"), ("websearch", "search"),
        # OpenCode
        ("read", "read"), ("list", "search"), ("bash", "run"), ("patch", "write"), ("apply_patch", "write"),
        # no gesture says what these do
        ("TodoWrite", "idle"), ("Task", "idle"), ("docs.read", "idle"), ("frobnicate", "idle"), ("", "idle"),
    ],
)  # fmt: skip
def test_a_tool_has_its_gesture_and_an_unknown_one_is_never_guessed(view: RunView, tool: str, mood: str) -> None:
    _turn(view)
    _call(view, tool, at=5)
    assert _mood(view, 5.0) == _mood(view, 9.0) == mood


def test_a_call_that_is_running_keeps_its_gesture_and_is_no_silence(view: RunView) -> None:
    _turn(view)
    _call(view, "Bash", at=5)
    assert gesture(view, 400.0) == Gesture("run", 5.0)
    _call(view, "frobnicate", at=401)
    assert _mood(view, 800.0) == "idle"


def test_a_call_reported_when_it_is_over_is_shown_for_a_moment(view: RunView) -> None:
    _turn(view)
    _call(view, "edit", at=5, running=False)
    assert gesture(view, 5.0) == Gesture("write", 5.0)
    assert _mood(view, 5 + MOMENT - 0.01) == "write"
    assert gesture(view, 5 + MOMENT) == Gesture("idle", 5 + MOMENT)


def test_a_call_that_is_over_is_shown_beside_one_that_still_runs_and_then_that_one_again(view: RunView) -> None:
    _turn(view)
    _call(view, "shell", at=5)
    _call(view, "edit", at=10, running=False)
    assert _mood(view, 10.1) == "write"
    assert gesture(view, 12.0) == Gesture("run", 10 + MOMENT)


def test_the_model_thinks_then_is_silent_then_asleep(view: RunView) -> None:
    _turn(view)
    _send(view, "agent-busy", "Thinking", at=1)
    assert _mood(view, 500.0) == "think"
    _send(view, "agent-idle", at=500)
    assert _mood(view, 500 + QUIET_AFTER - 0.1) == "idle"
    assert gesture(view, 500 + QUIET_AFTER) == Gesture("quiet", 500 + QUIET_AFTER)
    assert gesture(view, 500 + QUIET_WARN_AFTER) == Gesture("asleep", 500 + QUIET_WARN_AFTER)
    _call(view, "read", at=700)
    assert _mood(view, 700.0) == "read"  # it wakes at once


def test_a_silence_ends_with_anything_the_agent_sends(view: RunView) -> None:
    _turn(view)
    assert _mood(view, 40.0) == "quiet"
    _send(view, "agent-says", "Now the button", at=41)
    assert _mood(view, 41.0) == "idle"


def test_a_project_command_is_run_and_then_what_was_before_goes_on(view: RunView) -> None:
    _crew(view, "reviewer", at=1)
    _send(view, "command-start", "Running npm test", at=5, name="test", command="npm test")
    assert gesture(view, 60.0) == Gesture("run", 5.0)
    _send(view, "command", at=65, command="npm test", status="passed", seconds=60.0)
    assert gesture(view, 66.0) == Gesture("review", 65.0)


def test_files_are_put_back_for_a_short_while(view: RunView) -> None:
    _send(view, "revert", "Restored attempt 1, the best one reached.", at=5)
    assert gesture(view, 5.0) == Gesture("back", 5.0)
    assert _mood(view, 5 + MOMENT) == "idle"


@pytest.mark.parametrize(("outcome", "mood"), [("pass", "pass"), ("fail", "fail"), ("error", "fail"), ("needs_action", "warn")])
def test_a_verdict_stays_until_something_else_begins(view: RunView, outcome: str, mood: str) -> None:
    _replay(view, at=1)
    _verdict(view, outcome, at=5)
    assert _mood(view, 5.0) == _mood(view, 60.0) == mood
    _turn(view, at=61)
    assert _mood(view, 62.0) == "idle"


@pytest.mark.parametrize(
    ("passed", "verdict", "flaky", "mood"),
    [
        (True, "verified", False, "pass"), (False, "refuted", False, "fail"),
        (False, "unverified", False, "puzzle"),  # it could not be tried: nothing was seen to fail
        (True, "verified", True, "puzzle"),  # it failed, then passed on the same files: that is not green
        (True, None, True, "pass"), (False, None, False, "fail"),  # an event of an older run says only whether it passed
    ],
)  # fmt: skip
def test_a_check_ends_with_the_gesture_of_what_is_known_of_it(view: RunView, passed: bool, verdict: str | None, flaky: bool, mood: str) -> None:
    _replay(view, at=1)
    _start(view, "add", at=5)
    _done(view, "add", at=5.2, passed=passed, flaky=flaky, **({"verdict": verdict} if verdict else {}))
    assert gesture(view, 5.2) == Gesture(mood, 5.2)  # at once, as every result
    _start(view, "count", at=5.21)
    assert _mood(view, 5.5) == mood and replay_place(view, 5.5) == (0, 1, 0.0)  # and seen at its own check
    assert _mood(view, 5.9) == "fly"


def test_the_view_keeps_how_each_check_of_the_replay_ended(view: RunView) -> None:
    _replay(view, at=1)
    _done(view, "add", at=5, verdict="verified")
    _done(view, "count", at=6, passed=False, verdict="unverified")
    _done(view, "delete", at=7, passed=False)
    _done(view, "keep", at=8, contract="older", verdict="verified")
    assert view.replay_verdicts == {"add": "verified", "count": "unverified", "delete": "refuted"}
    assert view.replayed == {"add": True, "count": False, "delete": False}
    for clears in (lambda: _replay(view, at=9), lambda: _verdict(view, "fail", at=9), lambda: _turn(view, at=9)):
        view.replay_verdicts = {"add": "verified"}
        clears()
        assert view.replay_verdicts == {}


def test_after_files_were_put_back_the_verdict_before_it_is_not_shown_again(view: RunView) -> None:
    _replay(view, at=1)
    _verdict(view, "fail", at=5)
    _send(view, "revert", "Went back to attempt 1, which passed.", at=10)
    assert _mood(view, 10.0) == "back" and _mood(view, 60.0) == "idle"
    _send(view, "command-start", "Running npm test", at=61, name="test", command="npm test")
    _send(view, "command", at=70, command="npm test", status="passed", seconds=9.0)
    assert _mood(view, 80.0) == "idle"
    _verdict(view, "pass", at=90)
    assert _mood(view, 95.0) == "pass"


def test_a_revert_that_put_nothing_back_is_no_gesture_and_changes_nothing(view: RunView) -> None:
    _replay(view, at=1)
    _verdict(view, "fail", at=5)
    _send(view, "revert", "Not put back", at=10, put_back=False)
    assert _mood(view, 10.0) == _mood(view, 60.0) == "fail"


def test_it_does_not_draft_once_the_checks_are_approved(view: RunView) -> None:
    _crew(view, "intent", at=1)
    _send(view, "approved", "Approved todo", at=30)
    assert _mood(view, 30.0) == _mood(view, 50.0) == "idle"
    _crew(view, "intent", at=60)
    assert _mood(view, 60.0) == "draft"


# -- a gesture is held, and nothing important waits behind it ------------------------------------------------


def test_what_begins_after_a_rest_is_shown_at_once(view: RunView) -> None:
    _turn(view)
    _call(view, "read", at=5)
    _send(view, "agent-idle", at=10)
    _call(view, "bash", at=10.2)
    assert gesture(view, 10.2) == Gesture("run", 10.2)


def test_a_call_of_fifty_milliseconds_is_not_a_flicker(view: RunView) -> None:
    _turn(view)
    _call(view, "read", at=5)
    _send(view, "agent-idle", at=5.05)
    assert gesture(view, 5 + HOLD - 0.01) == Gesture("read", 5.0)
    assert gesture(view, 5 + HOLD) == Gesture("idle", 5 + HOLD)


def test_of_several_quick_calls_the_newest_follows_the_one_that_is_held(view: RunView) -> None:
    _turn(view)
    for at, tool in ((5.0, "read"), (5.1, "grep"), (5.2, "bash")):
        _call(view, tool, at=at)
    assert _mood(view, 5.5) == "read"
    assert gesture(view, 5 + HOLD) == Gesture("run", 5 + HOLD)


def test_a_call_over_behind_a_held_one_is_still_shown(view: RunView) -> None:
    _turn(view)
    _call(view, "read", at=5, running=False)
    _call(view, "edit", at=5.2, running=False)
    _send(view, "agent-busy", "Thinking", at=5.25)
    assert [_mood(view, at) for at in (5.3, 5.7, 6.1, 6.3)] == ["read", "write", "write", "think"]


def test_files_put_back_after_a_failure_are_seen_before_the_cause_is_looked_for(view: RunView) -> None:
    _replay(view, at=1)
    _verdict(view, "fail", at=5)
    _send(view, "revert", "Went back", at=5.1)
    _crew(view, "diagnoser", at=5.2)
    assert [_mood(view, at) for at in (5.3, 5.7, 6.1, 6.3)] == ["fail", "back", "back", "puzzle"]


def test_a_new_check_does_not_wait_behind_an_older_gesture(view: RunView) -> None:
    _turn(view)
    _call(view, "edit", at=5, running=False)
    _replay(view, at=5.1)
    _start(view, "count", at=5.2)
    assert _mood(view, 5.2) == "fly"


def test_a_failure_is_shown_at_once_and_not_hidden_by_the_check_that_passes_after_it(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "add", at=5)
    _done(view, "add", at=5.05)
    _start(view, "count", at=5.06)
    _done(view, "count", at=5.1, passed=False)
    assert gesture(view, 5.1) == Gesture("fail", 5.1) and replay_place(view, 5.1) == (1, 1, 1.0)
    _start(view, "delete", at=5.11)
    _done(view, "delete", at=5.15)
    assert _mood(view, 5.5) == "fail" and replay_place(view, 5.5)[2] == 0.0 and replay_place(view, 5.5)[0] == 1
    assert _mood(view, 5.1 + HOLD + 0.01) == "pass" and replay_place(view, 5.1 + HOLD + 0.01)[1:] == (2, 1.0)


def test_a_failed_verdict_is_shown_over_the_last_check_that_passed(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "add", at=5)
    _done(view, "add", at=9)
    _verdict(view, "fail", at=9.01)
    assert _mood(view, 9.01) == _mood(view, 9 + HOLD) == "fail"


# -- the wire of checks ------------------------------------------------------------------------------------


def test_it_flies_to_a_check_looks_at_it_and_says_how_it_went(view: RunView) -> None:
    _replay(view, at=1)
    assert _mood(view, 2.0) == "idle"  # the browser starts: no check is under replay yet
    _start(view, "add", at=5)
    assert gesture(view, 5.0) == Gesture("test", 5.0)  # it stands at the first one: no flight to where it is
    _done(view, "add", at=8)
    assert gesture(view, 8.0) == Gesture("pass", 8.0)
    _start(view, "count", at=10)
    assert gesture(view, 10.0) == Gesture("fly", 10.0)
    frm, to, part = replay_place(view, 10 + FLIGHT / 2)
    assert (frm, to) == (0, 1) and part == pytest.approx(0.5)
    assert gesture(view, 10 + FLIGHT) == Gesture("test", 10 + FLIGHT) and replay_place(view, 10 + FLIGHT) == (0, 1, 1.0)


def test_it_turns_left_when_the_next_replay_begins_at_the_first_check(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "delete", at=5)
    _done(view, "delete", at=8)
    _replay(view, at=20)
    assert replay_place(view, 21.0)[1] == 2  # it stays where it was until a check begins
    _start(view, "add", at=22)
    assert gesture(view, 22.1) == Gesture("fly", 22.0, left=True) and replay_place(view, 22.1)[:2] == (2, 0)


def test_a_result_is_seen_before_it_leaves_and_it_still_arrives_within_one_flight(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "add", at=5)
    _done(view, "add", at=8)
    _start(view, "count", at=8.01)  # as the browser does: the next check begins as the last one ends
    assert _mood(view, 8.3) == "pass" and replay_place(view, 8.3) == (0, 1, 0.0)
    assert _mood(view, 8.7) == "fly" and 0 < replay_place(view, 8.7)[2] < 1
    assert _mood(view, 8.01 + FLIGHT) == "test" and replay_place(view, 8.01 + FLIGHT)[2] == 1.0


def test_a_replay_faster_than_its_flight_has_it_at_the_newest_check(view: RunView) -> None:
    _replay(view, at=1)
    for index, check in enumerate(CHECKS):
        _start(view, check["id"], at=5 + index * 0.1)
        _done(view, check["id"], at=5.05 + index * 0.1)
        assert replay_place(view, 5.05 + index * 0.1)[1:] == (index, 1.0)


def test_a_check_that_begins_while_it_is_in_the_air_has_it_at_once(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "count", at=5)
    _start(view, "delete", at=5.3)  # "count" was held for the app's rate limit: it began and did not end
    assert replay_place(view, 5.3) == (2, 2, 1.0) and _mood(view, 5.3) == "test"


def test_checks_of_an_earlier_contract_have_no_place_and_it_stays(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "count", at=5)
    _done(view, "count", at=8)
    _start(view, "delete", at=10, contract="older")  # the same id in another contract is another check
    assert gesture(view, 10.0) == Gesture("test", 10.0) and replay_place(view, 10.1)[1:] == (1, 1.0)
    for at, passed in ((12, False), (14, True)):
        _done(view, "delete", at=at, passed=passed, contract="older")
        # No result over the mark of a check of this run, which ended another way: the words say what failed.
        assert _mood(view, at) == _mood(view, at + 1.0) == "idle" and replay_place(view, at)[1:] == (1, 1.0)


def test_a_new_attempt_has_it_at_the_first_again(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "keep", at=5)
    _done(view, "keep", at=8)
    _turn(view, at=20)
    assert replay_place(view, 20.0) == (0, 0, 1.0)


def test_new_checks_have_it_at_the_first_again(view: RunView) -> None:
    _replay(view, at=1)
    _start(view, "keep", at=5)
    _done(view, "keep", at=8)
    _send(view, "checks", at=9, contract_id="todo", goal="g", checks=CHECKS[:2], earlier_checks=0)
    assert replay_place(view, 9.0) == (0, 0, 1.0)


def test_without_checks_it_is_at_the_first_place(view: RunView) -> None:
    _send(view, "checks", at=1, contract_id="todo", goal="g", checks=[], earlier_checks=0)
    _replay(view, at=2)
    _start(view, "add", at=3)
    assert replay_place(view, 3.1) == (0, 0, 1.0) and _mood(view, 3.1) == "test"


# -- it only reads, and never harms the run ------------------------------------------------------------------


def test_a_gesture_never_began_after_now(view: RunView) -> None:
    """A refresh reads its clock a little before the event it is drawn after."""
    _turn(view)
    _call(view, "read", at=5, running=False)
    _replay(view, at=6)
    _start(view, "count", at=7)
    _done(view, "count", at=9)
    assert all(gesture(view, now / 10).since <= now / 10 for now in range(0, 120))


@pytest.mark.parametrize("broken", ["gesture", "follow"])
def test_a_fault_in_the_gestures_loses_no_event_and_stops_no_run(view: RunView, broken: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def raises(*_: Any) -> None:
        raise RuntimeError("a fault")

    monkeypatch.setattr(gestures, broken, raises)
    with caplog.at_level("DEBUG", logger="contexer.cli.runview"):
        _turn(view)
        _call(view, "read", at=5)
    assert view.attempt == 1 and view.calls == ["Read x"]
    assert "a fault" in caplog.text and {record.levelname for record in caplog.records} == {"DEBUG"}
    monkeypatch.undo()
    assert _mood(view, 5.1) == ("read" if broken == "gesture" else "idle")


def test_asking_changes_nothing_and_takes_no_lock(view: RunView) -> None:
    _turn(view)
    _call(view, "read", at=5, running=False)
    _replay(view, at=6)
    _start(view, "count", at=6.1)

    class _Taken:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError("a refresh must not touch the view's lock here")

    view._lock = _Taken()  # type: ignore[assignment]
    before = copy.deepcopy(view.cues)
    first = [(gesture(view, now / 10), replay_place(view, now / 10)) for now in range(50, 120)]
    again = [(gesture(view, now / 10), replay_place(view, now / 10)) for now in reversed(range(50, 120))]
    assert first == again[::-1] and view.cues == before


def test_every_mood_it_gives_is_one_the_interface_names() -> None:
    given = {*gestures._TOOLS.values(), *gestures._CREW.values(), *gestures._VERDICTS.values(), *gestures._ENDED.values(), "idle", "think", "run", "quiet", "asleep", "fly", "test", "back"}
    assert given <= set(gestures.MOODS)
