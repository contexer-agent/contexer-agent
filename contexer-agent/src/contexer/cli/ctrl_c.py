"""What Ctrl+C does in a command that opens the app and a browser, and changes no file of the project (#539).

``contexer run`` has more to put back and its own way to stop (``run_cli.py: _CtrlC``).
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import threading
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

import typer
from rich.console import Console

from contexer import procutil
from contexer.cli import term
from contexer.cli.term import escape
from contexer.contract.store import CONTEXER_DIR, CONTRACTS_DIR
from contexer.evidence.rundir import RUNS_DIR
from contexer.intent.store import INTENT_DIR
from contexer.oneline import shorten

T = TypeVar("T")
# Set while a person is asked something: the wait for the answer holds the loop, so a press has to leave it there.
_ASKING = threading.Event()


class Stop:
    """The first press cancels what runs, so that every ``finally`` closes what it opened. A second one is Python's own."""

    def __init__(self) -> None:
        self.pressed = False
        self._task: asyncio.Task[Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._before: Any = None

    def run(self, work: Coroutine[Any, Any, T]) -> T:
        """``asyncio.run``, for work that Ctrl+C is to end."""
        done = asyncio.run(self._watched(work))
        if self.pressed:  # it ended all the same: a press reaches the browser too, and what that made of a check is no result
            raise KeyboardInterrupt
        return done

    async def _watched(self, work: Coroutine[Any, Any, T]) -> T:
        self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
        try:
            return await work
        finally:
            self._task = None

    def _on_press(self, _signum: int, _frame: Any) -> None:
        if self.pressed or _ASKING.is_set() or self._task is None or self._loop is None:
            self.pressed = True
            raise KeyboardInterrupt
        self.pressed = True
        self._loop.call_soon_threadsafe(self._task.cancel)
        procutil.STOPPING.set()  # a wait for the app holds the loop: it looks here (procutil.leave_if_stopping)

    def install(self) -> None:
        if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
            return  # ignored (`nohup`, a job in the background), or a host's own
        try:
            self._before = signal.signal(signal.SIGINT, self._on_press)
        except ValueError:  # not the main thread: Ctrl+C does not arrive here
            pass

    def remove(self) -> None:
        if self._before is not None:
            signal.signal(signal.SIGINT, self._before)
        procutil.STOPPING.clear()  # after the handler: no press can set it again


@contextmanager
def at_a_question() -> Iterator[None]:
    """Around a question on the terminal, so that Ctrl+C leaves the question and not only what comes after it."""
    _ASKING.set()
    try:
        yield
    finally:
        _ASKING.clear()


@contextmanager
def ends_at_ctrl_c(console: Console, project: Path, url: str | None = None, also: str = "") -> Iterator[Stop]:
    """Ctrl+C in this block closes what it opened, says so with what is left on disk, and exits 130.

    An error that nobody's press made goes through as it is. ``url``: the person's own app, which goes on running.
    ``also``: what else the command leaves, in a sentence.
    """
    there = _kept(project)
    stop = Stop()
    stop.install()
    error: Exception | None = None
    try:
        yield stop
        return
    except KeyboardInterrupt:  # also what SIGTERM and SIGHUP raise (procutil.ended_as_ctrl_c)
        pass
    except asyncio.CancelledError:
        if not stop.pressed:
            raise
    except Exception as exc:
        if not stop.pressed:
            raise
        error = exc
    finally:
        stop.remove()
    _quiet_shutdown()
    console.print()
    term.note(console, "warn", f"Stopped. {'The browser was' if url else 'The browser and the app were'} closed.")
    if left := sorted(_kept(project) - there):
        console.print(f"  Left on disk: {', '.join(escape(term.path(path)) for path in left)}")
    if also:
        console.print(f"  {escape(also)}")
    if error is not None and not isinstance(error, (typer.Exit, typer.Abort)):
        # Most likely the press itself made it: it reaches the browser too. It is said, as it may be something else.
        said = shorten(f"{type(error).__name__}: {error}".splitlines()[0], 200)
        console.print(f"  [dim]While it stopped: {escape(said)}[/]")
    raise typer.Exit(code=130) from None


def _kept(project: Path) -> set[Path]:
    """The run folders, the contracts and the saved intents a project has."""
    kept: set[Path] = set()
    for folder in (RUNS_DIR, CONTRACTS_DIR, INTENT_DIR):
        try:
            kept.update((project / CONTEXER_DIR / folder).iterdir())
        except OSError:
            pass
    return kept


def _quiet_shutdown() -> None:
    """After Ctrl+C, Playwright's cancelled tasks and closed pipes complain as the interpreter exits.

    The browser is already gone by then; the complaints would only bury the one line that matters.
    """
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)
    sys.unraisablehook = lambda _unraisable: None
