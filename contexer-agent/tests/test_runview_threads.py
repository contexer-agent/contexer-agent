"""The run view is told of events from more than one thread, beside the thread that redraws its block.

Who calls ``RunView.handle``: the event loop's thread (every node of the graph, ``RunContext.event``), the
reader thread of a coding agent's stream (``agents/claude_code.py`` and ``agents/codex_agent.py``, through
``graph/turn_events.py: TurnEvents.tell``), and the main thread once more when Ctrl+C takes the block away
(``RunView.stop``). Rich's own refresh thread asks the view for its block eight times a second.

Without a lock of its own, two threads that each found no block started one each: Rich refuses the second
("Only one live display may be active at once"), which reached the caller as an error in the middle of a
turn, and a block that was started and then lost is redrawn for ever. The block was also drawn from a state
another thread was halfway through changing (issue 239).
"""

from __future__ import annotations

import io
import sys
import threading
from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

import pytest
from rich.console import Console

from contexer.cli.runblock import MAX_CALL_LINES
from contexer.cli.runview import RunView
from contexer.graph.context import RunEvent

THREADS = 8
CALLS = 60
CHECKS = [{"id": f"check-{n}", "description": f"Check number {n}", "executable": True} for n in range(THREADS * 5)]


@pytest.fixture
def eager_threads() -> Iterator[None]:
    """Threads are switched every few bytecodes, so that what can interleave does in a short test."""
    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        yield
    finally:
        sys.setswitchinterval(before)


def _terminal_view() -> tuple[RunView, io.StringIO]:
    """A view that draws its live block: a terminal as wide as a real one, written to memory."""
    out = io.StringIO()
    console = Console(file=out, width=100, height=40, force_terminal=True, color_system=None, legacy_windows=False)
    return RunView(console, verbose=True), out


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _together(work: list[Callable[[], None]], beside: Callable[[threading.Event], None] | None = None) -> list[BaseException]:
    """Run every function of ``work`` at the same moment, each in a thread; return what any of them raised.

    ``beside`` runs in one more thread until the others are done. A thread that does not end is a deadlock.
    """
    raised: list[BaseException] = []
    gate = threading.Barrier(len(work))
    over = threading.Event()

    def guarded(job: Callable[[], None]) -> None:
        try:
            gate.wait(timeout=30)
            job()
        except BaseException as exc:  # noqa: BLE001 - the test says what a thread raised
            raised.append(exc)

    def alongside() -> None:
        assert beside is not None
        try:
            beside(over)
        except BaseException as exc:  # noqa: BLE001
            raised.append(exc)

    threads = [threading.Thread(target=guarded, args=(job,), daemon=True) for job in work]
    extra = threading.Thread(target=alongside, daemon=True) if beside is not None else None
    for thread in [*threads, *([extra] if extra else [])]:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    over.set()
    if extra is not None:
        extra.join(timeout=30)
    assert not [t for t in [*threads, *([extra] if extra else [])] if t.is_alive()], "a thread never ended: the view's lock and Rich's are held in two orders"
    return raised


def _redrawing() -> list[threading.Thread]:
    """Rich's threads that redraw a live block and are still alive."""
    return [t for t in threading.enumerate() if type(t).__name__ == "_RefreshThread" and t.is_alive()]


def _draw_until(view: RunView) -> Callable[[threading.Event], None]:
    """Draw the block again and again, as Rich's refresh thread does, to a screen of its own."""

    def draw(over: threading.Event) -> None:
        screen = Console(file=io.StringIO(), width=100, height=40, force_terminal=True, color_system=None, legacy_windows=False)
        while not over.is_set():
            screen.print(view.live_block())

    return draw


def test_events_from_many_threads_start_one_block_and_it_is_taken_away(eager_threads: None) -> None:
    """The first event of each thread finds no block yet: one is started, not one for each thread."""
    before = len(_redrawing())
    for _ in range(20):
        view, _out = _terminal_view()
        try:
            first = [partial(_send, view, "phase-quiet", f"Reading the project {n}", actor="contexer") for n in range(THREADS)]
            raised = _together(first)
            assert raised == []
            assert len(_redrawing()) == before + 1
        finally:
            view.stop()
        assert len(_redrawing()) == before, "a block that was started is still redrawn after the view was stopped"


def test_tool_calls_from_many_threads_are_all_counted_and_every_line_stays_once(eager_threads: None) -> None:
    before = len(_redrawing())
    view, out = _terminal_view()
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="opencode (azure/some-model)")

    def calls(thread: int) -> Callable[[], None]:
        def send() -> None:
            for n in range(CALLS):
                _send(view, "agent", f"call-{thread}-{n}.", at=1.0, tool="read", target="app.js", running=n % 2 == 0)
                _send(view, "agent-says", f"said by {thread}", at=1.0)
                _send(view, "agent-idle", at=1.0)

        return send

    try:
        raised = _together([calls(thread) for thread in range(THREADS)], beside=_draw_until(view))
        assert raised == []
        assert view.tool_calls == THREADS * CALLS
        assert len(view.calls) <= MAX_CALL_LINES and all(call == "Read app.js" for call in view.calls)
    finally:
        view.stop()
    written = out.getvalue()
    # With --verbose a call is a line that stays, by its message. The block words the same call as `Read app.js`.
    for thread in range(THREADS):
        for n in range(CALLS):
            assert written.count(f"call-{thread}-{n}.") == 1
    assert len(_redrawing()) == before


def test_checks_that_end_on_many_threads_are_all_counted_while_the_block_is_drawn(eager_threads: None) -> None:
    view, _out = _terminal_view()
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="opencode")
    _send(view, "phase", "Attempt 1: proving checks in Chromium", n=1, proving=len(CHECKS))

    def ends(thread: int) -> Callable[[], None]:
        def send() -> None:
            for check in CHECKS[thread::THREADS]:
                _send(view, "check-start", contract="todo", id=check["id"])
                _send(view, "check-done", contract="todo", id=check["id"], passed=thread % 2 == 0, seconds=0.1)

        return send

    try:
        raised = _together([ends(thread) for thread in range(THREADS)], beside=_draw_until(view))
        assert raised == []
        assert view.replay is not None
        assert view.replay["done"] == len(CHECKS)
        assert view.replay["failed"] == len(CHECKS) // 2
        assert len(view.replayed) == len(CHECKS)
    finally:
        view.stop()


def test_stopping_the_block_while_events_arrive_leaves_no_block_behind(eager_threads: None) -> None:
    """Ctrl+C and a question take the block away while the agent's reader thread still sends events."""
    before = len(_redrawing())
    view, _out = _terminal_view()
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent="opencode")

    def events() -> None:
        for n in range(200):
            _send(view, "agent", f"call {n}", at=1.0, tool="read", target="app.js")

    def stops() -> None:
        for _ in range(200):
            view.stop()

    raised = _together([events, stops, events, stops])
    assert raised == []
    view.stop()
    assert len(_redrawing()) == before
