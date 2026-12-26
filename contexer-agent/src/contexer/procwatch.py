"""Ends the process groups Contexer started once Contexer is gone, however it ended: SIGKILL included.

On POSIX every tree Contexer starts is a session of its own (procutil.spawn_tree), so nothing that happens
to Contexer reaches it. SIGTERM, SIGHUP and Ctrl+C are caught and Contexer ends its trees itself; SIGKILL
cannot be caught, and an out-of-memory kill or a host's hard limit ends Contexer without its clean-up. This
watcher is the last resort: procutil starts it once, in a session of its own, and writes to its stdin

    +PGID    a tree was started (its group id is the leader's pid)
    -PGID    Contexer ended that tree itself

When Contexer's end of the pipe closes, as it does whenever Contexer's process ends, every group still listed
is sent SIGTERM and, after the grace, SIGKILL. ``PR_SET_PDEATHSIG`` was not used: it exists only on Linux,
reaches only the direct child (not the dev server a shell or npm started), and fires when the *thread* that
started the child ends, which in Contexer is often a worker thread.

Run by path with ``python -I``, not imported as part of the package: standard library only.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Callable, Iterable

TERM = int(signal.SIGTERM)
KILL = int(getattr(signal, "SIGKILL", 9))
GRACE = 5.0  # what a dev server gets to stop on its own once Contexer is gone


def watch(
    lines: Iterable[bytes],
    *,
    killpg: Callable[[int, int], None] | None = None,
    grace: float = GRACE,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Follow ``lines`` to their end, then end every group still listed."""
    send: Callable[[int, int], None] = killpg if killpg is not None else os.killpg  # type: ignore[attr-defined,unused-ignore]
    groups: set[int] = set()
    for raw in lines:
        line = raw.strip()
        if len(line) < 2 or line[:1] not in (b"+", b"-"):
            continue
        try:
            group = int(line[1:])
        except ValueError:
            continue
        if group <= 1:  # killpg(0) is the caller's own group, and 1 is init's: never
            continue
        if line[:1] == b"+":
            _prune(groups, send)  # a group that emptied by itself goes before its id can be another's
            groups.add(group)
        else:
            groups.discard(group)
    end_groups(groups, send, grace, sleep, clock)


def end_groups(
    groups: set[int],
    send: Callable[[int, int], None],
    grace: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> None:
    """SIGTERM to every group, then SIGKILL to those that still have a process when the grace is over."""
    for group in sorted(groups):
        _signal(groups, send, group, TERM)
    over = clock() + grace
    while groups and clock() < over:
        _prune(groups, send)
        if groups:
            sleep(0.05)
    for group in sorted(groups):
        _signal(groups, send, group, KILL)


def _prune(groups: set[int], send: Callable[[int, int], None]) -> None:
    for group in sorted(groups):
        _signal(groups, send, group, 0)  # signal 0 only asks whether the group still has a process


def _signal(groups: set[int], send: Callable[[int, int], None], group: int, sig: int) -> None:
    try:
        send(group, sig)
    except ProcessLookupError:
        groups.discard(group)
    except PermissionError:
        pass


def main() -> None:
    # The terminal's Ctrl+C and hang-up are for Contexer; the watcher outlives them on purpose.
    for name in ("SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, signal.SIG_IGN)
    watch(iter(sys.stdin.buffer.readline, b""))


if __name__ == "__main__":
    main()
