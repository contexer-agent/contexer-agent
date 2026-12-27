"""Chromium for a check, a probe or the tester, started and closed with a time limit (REL-18).

Playwright waits without a limit in three places, and each one has held a stopped run forever:

- Starting waits for its driver, which on a machine short of memory may never answer.
- Closing waits for the driver too.
- A call that is cancelled (``locator.count()`` in the middle of a check, say) tells the driver to abort and
  then waits again for its answer. When the event loop is ending, asyncio has cancelled Playwright's own
  reader in the same sweep, so the answer never comes and ``asyncio.run`` never returns.

Here the start and the close are bounded, a :class:`Guard` wakes the calls that wait when everything is
cancelled at once, and the driver's process tree is ended when a limit passes, so no browser is left behind.
Playwright's connection is reached through private names (``_connection``, ``cleanup``, ``_transport``); if a
later Playwright moves them, the guard does nothing and `tests/test_browser_stop.py` fails with a real browser.

The driver is started with :func:`driver_env`, not with all of Contexer's environment. Playwright reads that
through a private name too (``_transport.get_driver_env``); if it moves, `tests/test_env_hygiene.py` fails.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.async_api import Browser

logger = logging.getLogger(__name__)

# Playwright gives a launch 30 s of its own; this also covers its driver, which has no limit.
START_TIMEOUT_SECONDS = 90.0
CLOSE_TIMEOUT_SECONDS = 5.0
# After a cancel the close usually cannot finish (see the module docstring), so it is not waited for long.
INTERRUPTED_CLOSE_TIMEOUT_SECONDS = 1.0


class BrowserStartError(RuntimeError):
    """The browser did not start: not within :data:`START_TIMEOUT_SECONDS`, or as Playwright said, whose error is then the cause."""


def driver_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for Playwright's driver and the Chromium it starts: ``env`` (``os.environ``) without Contexer's own.

    The driver is a program Contexer starts for itself, in every command that opens a browser, `contexer doctor`
    and `replay --url` among them. It needs nothing Contexer was given: no repository token, no model key, no
    other name a .env may set for Contexer (``config/project.py: file_may_set``), nothing `contexer setup`
    saved, no ``LANGFUSE_*``, and no marker of a hosting agent session. The rest of the person's environment
    (``PATH``, a proxy, ``DISPLAY``, an exported ``PLAYWRIGHT_BROWSERS_PATH``) is passed on.
    """
    from contexer.config.project import file_may_set
    from contexer.config.user import from_user_settings
    from contexer.procutil import REPOSITORY_TOKENS, TRACING_PREFIX, without_agent_session

    source = dict(os.environ if env is None else env)
    return {
        name: value
        for name, value in without_agent_session(source).items()
        if name not in REPOSITORY_TOKENS
        and not name.startswith(TRACING_PREFIX)
        and not file_may_set(name)
        and not from_user_settings(name)
    }


# Playwright's own ``get_driver_env``, kept while :func:`_reduced_driver_env` stands in for it.
_playwright_driver_env: Callable[[], dict[str, str]] | None = None


def _reduced_driver_env() -> dict[str, str]:
    given = _playwright_driver_env
    return driver_env(given() if given is not None else None)  # Playwright's own adds names of its own (PW_LANG_NAME)


def _reduce_driver_env() -> None:
    """Have Playwright start its driver with :func:`driver_env`. Left as it is, it copies ``os.environ`` whole."""
    global _playwright_driver_env
    # The module that starts the driver was renamed (``_transport`` up to 1.62, ``transport`` after), and it
    # holds its own name for the function, so each module that has one is given the reduced one. A name that
    # is found nowhere raises: starting the driver with everything Contexer holds is not a fallback.
    replaced = False
    for name in ("_driver", "_transport", "transport"):
        try:
            module: Any = importlib.import_module(f"playwright._impl.{name}")
        except ImportError:
            continue
        current = getattr(module, "get_driver_env", None)
        if current is None:
            continue
        replaced = True
        if current is _reduced_driver_env:
            continue
        if _playwright_driver_env is None:
            _playwright_driver_env = current
        module.get_driver_env = _reduced_driver_env
    if not replaced:
        raise BrowserStartError(
            "this version of Playwright starts its driver in a way Contexer does not know, so the browser was "
            "not started with Contexer's keys in its environment; install a Playwright that Contexer supports "
            "(`pip install -U contexer-agent`)"
        )


class Guard:
    """Wakes the Playwright calls of one browser when the event loop cancels every task at once.

    It is a task that only waits. Nothing cancels it but :meth:`release` (the browser is being closed in the
    ordinary way) and the event loop's last sweep, and in the sweep it fails the connection, so each call
    that would have waited for the driver ends with an error and its task can finish.
    """

    def __init__(self, owner: Any) -> None:
        self._owner = owner
        self._released = False
        self._task = asyncio.ensure_future(self._watch())
        self._task.add_done_callback(lambda task: task.cancelled() or task.exception())

    async def _watch(self) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if not self._released:
                _wake_waiting_calls(self._owner, cause="the event loop ended with the browser still open")
            raise

    def release(self) -> None:
        self._released = True
        self._task.cancel()


async def start_chromium(manager: Any, headless: bool = True) -> tuple[Any, Any]:
    """Start Playwright (``manager`` is ``async_playwright()``) and Chromium: ``(playwright, browser)``.

    Raises :class:`BrowserStartError` when it fails or takes longer than :data:`START_TIMEOUT_SECONDS`. The start
    runs beside the wait for it, because cancelling a Playwright call makes it wait for the driver once more.
    """
    from contexer.verification import rows, says  # not above: `verification/` starts its browsers through this module

    started: dict[str, Any] = {}
    _reduce_driver_env()

    async def start() -> Any:
        started["playwright"] = await manager.start()
        for engine in (rows, says):  # before a page is open: each page is given the engines it finds then
            await engine.register(started["playwright"])
        return await started["playwright"].chromium.launch(headless=headless)

    starting = asyncio.ensure_future(start())
    starting.add_done_callback(lambda task: task.cancelled() or task.exception())
    try:
        done, _ = await asyncio.wait({starting}, timeout=START_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        _abandon(starting, manager)
        raise
    if not done:
        _abandon(starting, manager)
        raise BrowserStartError(
            f"the browser did not start within {START_TIMEOUT_SECONDS:.0f} s; "
            "the machine may be short of memory, or `contexer setup --browser` may be needed"
        )
    try:
        # The result first: when the driver itself did not start there is no ``started["playwright"]``, and
        # looking that up first raised a KeyError in place of what Playwright said.
        browser = starting.result()
        return started["playwright"], browser
    except BaseException as exc:
        # Playwright started and Chromium did not (not installed, say): the driver is not left running.
        if "playwright" in started:
            await close_browser(playwright=started["playwright"], manager=manager)
        if isinstance(exc, Exception):
            raise BrowserStartError(str(exc)) from exc
        raise


@asynccontextmanager
async def chromium(headless: bool = True) -> AsyncIterator[Browser]:
    """A started Chromium, closed on the way out. Neither the start nor the close can wait forever.

    A start that fails is made once more: a machine that was short of memory for a moment has it the next (#429).
    :class:`BrowserStartError` says that the second failed too, and nothing else: it is never about the app.
    """
    try:
        manager, guard, playwright, browser = await _started(headless)
    except BrowserStartError as exc:
        logger.debug("The browser did not start, and is started once more: %s", exc)
        manager, guard, playwright, browser = await _started(headless)
    try:
        yield browser
    finally:
        guard.release()
        await close_browser(browser, playwright=playwright, manager=manager)


async def _started(headless: bool) -> tuple[Any, Guard, Any, Any]:
    from playwright.async_api import async_playwright

    manager: Any = async_playwright()
    guard = Guard(manager)
    try:
        return manager, guard, *await start_chromium(manager, headless)
    except BaseException:
        guard.release()
        raise


async def close_browser(*closers: Any, playwright: Any = None, manager: Any = None) -> None:
    """Close ``closers`` in order (a page or a context, then its browser), then Playwright. It never hangs.

    The close runs beside the wait for it, because a wait that is cancelled must not cancel the close:
    Playwright answers a cancel by waiting again. With ``playwright`` or ``manager`` the whole browser is
    being closed: when the time is up, or the wait is cancelled, its waiting calls are woken and the driver's
    process tree is ended. Without them only a page or a context is closed, and one that gives no answer is
    left to the close of the browser it belongs to.
    """
    wanted = [closer for closer in closers if closer is not None]
    whole = playwright is not None or manager is not None
    if not wanted and playwright is None:
        _end_driver(manager)
        return

    async def close_all() -> None:
        for closer in wanted:
            try:
                await closer.close()
            except Exception:
                pass
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception:
                pass

    closing = asyncio.ensure_future(close_all())
    closing.add_done_callback(lambda task: task.cancelled() or task.exception())
    current = asyncio.current_task()
    interrupted = current is not None and current.cancelling() > 0
    limit = INTERRUPTED_CLOSE_TIMEOUT_SECONDS if interrupted else CLOSE_TIMEOUT_SECONDS
    try:
        _, pending = await asyncio.wait({closing}, timeout=limit)
    except asyncio.CancelledError:
        if whole:
            _wake_waiting_calls(manager, playwright, cause="the browser was closed while it was being stopped")
            _end_driver(manager, playwright)
        raise
    if pending and whole:
        logger.debug("The browser did not close within %.0f s; ending its driver.", limit)
        _wake_waiting_calls(manager, playwright, cause="the browser did not close in time")
        _end_driver(manager, playwright)
        await asyncio.wait({closing}, timeout=1.0)  # woken, it ends by itself: no task is left when the loop ends


def _abandon(starting: asyncio.Future[Any], manager: Any) -> None:
    """Give up on a start: wake what it waits on, end the driver, and let the task end."""
    _wake_waiting_calls(manager, cause="the browser did not start")
    _end_driver(manager)
    starting.cancel()


def _connection(*owners: Any) -> Any:
    """Playwright's connection to its driver, from ``async_playwright()`` or from any object it gave out."""
    for owner in owners:
        found = getattr(owner, "_connection", None) or getattr(getattr(owner, "_impl_obj", None), "_connection", None)
        if found is not None:
            return found
    return None


def _wake_waiting_calls(*owners: Any, cause: str) -> None:
    """Fail every call still waiting for the driver's answer, so the tasks making them can end."""
    connection = _connection(*owners)
    if connection is None or getattr(connection, "_closed_error", None) is not None:
        return
    for callback in list(getattr(connection, "_callbacks", {}).values()):
        # Whoever waits may be cancelled before it takes the error, and Python prints an error nobody took.
        if (future := getattr(callback, "future", None)) is not None:
            future.add_done_callback(lambda done: done.cancelled() or done.exception())
    try:
        connection.cleanup(cause)
    except Exception as exc:
        logger.debug("Playwright's own cleanup failed (%s); failing its waiting calls one by one.", exc)
        for callback in list(getattr(connection, "_callbacks", {}).values()):
            future = getattr(callback, "future", None)
            if future is not None and not future.done():
                future.set_exception(RuntimeError(cause))


def _end_driver(*owners: Any) -> None:
    """End the process tree of Playwright's driver, which holds Chromium."""
    proc: Any = getattr(getattr(_connection(*owners), "_transport", None), "_proc", None)
    pid = getattr(proc, "pid", None)
    if proc is None or pid is None or getattr(proc, "returncode", None) is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            )  # fmt: skip
        else:
            proc.kill()  # the driver's pipes close with it, and Chromium exits when they do
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Could not end the browser driver (pid %s): %s", pid, exc)
