"""Ending Contexer on macOS and Linux ends what it started (REL-25).

Every tree Contexer starts on POSIX is a session of its own, so nothing the terminal or a host does to
Contexer reaches it. SIGTERM and SIGHUP now stop Contexer as Ctrl+C does, so its own clean-up ends each
tree; SIGKILL cannot be caught, so a small watcher (procwatch.py) holds a pipe from Contexer and ends every
group still listed when that pipe closes. Windows has its kill-on-close job object instead.

The unit tests run everywhere; the ones that start processes and kill Contexer run on Linux and macOS.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

import contexer
from contexer import procutil, procwatch

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups and signals")
SRC = str(Path(contexer.__file__).resolve().parents[1])


# -- the watcher: what it does once Contexer is gone -----------------------------


class _Groups:
    """A fake ``os.killpg``: which groups have a process, and what each was sent."""

    def __init__(self, alive: set[int], ends_on_term: set[int] | None = None) -> None:
        self.alive = set(alive)
        self.ends_on_term = set(ends_on_term or ())
        self.sent: list[tuple[int, int]] = []
        self.asked: list[int] = []

    def __call__(self, group: int, sig: int) -> None:
        self.asked.append(group)
        if group not in self.alive:
            raise ProcessLookupError
        if sig == 0:
            return
        self.sent.append((group, sig))
        if sig == procwatch.KILL or group in self.ends_on_term:
            self.alive.discard(group)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _watch(lines: list[bytes], groups: _Groups, grace: float = 5.0) -> None:
    clock = _Clock()
    procwatch.watch(lines, killpg=groups, grace=grace, sleep=clock.sleep, clock=clock)


def test_when_contexer_is_gone_every_group_it_started_gets_sigterm_then_sigkill_after_the_grace() -> None:
    groups = _Groups(alive={101, 202}, ends_on_term={101})

    _watch([b"+101\n", b"+202\n"], groups)

    # 101 ended at SIGTERM; 202 did not, and is killed once the grace is over.
    assert groups.sent == [(101, procwatch.TERM), (202, procwatch.TERM), (202, procwatch.KILL)]


def test_a_group_contexer_ended_itself_is_forgotten_and_never_signalled() -> None:
    groups = _Groups(alive={101, 202})

    _watch([b"+101\n", b"+202\n", b"-101\n"], groups)

    assert [group for group, _sig in groups.sent] == [202, 202]


def test_a_group_that_emptied_on_its_own_is_not_signalled_when_contexer_goes() -> None:
    groups = _Groups(alive={202})  # 101 ended by itself; its id may later be another process's

    _watch([b"+101\n", b"+202\n"], groups)

    assert [group for group, _sig in groups.sent] == [202, 202]


def test_lines_that_do_not_name_a_group_are_ignored_and_never_reach_killpg() -> None:
    groups = _Groups(alive={0, 1})

    # killpg(0) would be the watcher's own group and killpg(1) init's: never.
    _watch([b"+0\n", b"+1\n", b"+-5\n", b"+abc\n", b"\n", b"?7\n", b"-\n"], groups)

    assert groups.sent == [] and 0 not in groups.asked and 1 not in groups.asked


# -- Contexer's side: telling the watcher ------------------------------------------


class _Pipe:
    def __init__(self, broken: bool = False) -> None:
        self.data = b""
        self.broken = broken

    def write(self, data: bytes) -> int:
        if self.broken:
            raise BrokenPipeError
        self.data += data
        return len(data)

    def flush(self) -> None:
        if self.broken:
            raise BrokenPipeError


class _Watcher:
    def __init__(self) -> None:
        self.stdin = _Pipe()


def test_each_tree_is_told_to_the_watcher_when_it_starts_and_forgotten_once_it_is_ended() -> None:
    started: list[_Watcher] = []

    def start() -> Any:
        started.append(_Watcher())
        return started[-1]

    dog = procutil._Watchdog(start)
    dog.forget(7)
    assert started == []  # nothing to forget, so no watcher is started for it

    dog.add(7)
    dog.add(8)
    dog.forget(7)

    assert len(started) == 1 and started[0].stdin.data == b"+7\n+8\n-7\n"
    assert dog.groups == {8}


def test_a_watcher_that_died_is_replaced_and_told_every_tree_still_running() -> None:
    started: list[_Watcher] = []

    def start() -> Any:
        started.append(_Watcher())
        return started[-1]

    dog = procutil._Watchdog(start)
    dog.add(7)
    started[0].stdin.broken = True

    dog.add(8)

    assert len(started) == 2 and started[1].stdin.data in (b"+7\n+8\n", b"+8\n+7\n")


def test_trees_still_start_where_no_watcher_can_be_started() -> None:
    dog = procutil._Watchdog(lambda: None)
    dog.add(7)
    dog.forget(7)
    assert dog.groups == set()


# -- SIGTERM and SIGHUP stop Contexer as Ctrl+C does --------------------------------


def test_sigterm_ends_a_command_as_ctrl_c_does_and_is_put_back_after() -> None:
    before = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        with procutil.ended_as_ctrl_c():
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            with pytest.raises(KeyboardInterrupt):
                handler(signal.SIGTERM, None)
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    finally:
        signal.signal(signal.SIGTERM, before)


def test_after_the_terminal_is_gone_what_contexer_prints_to_a_file_is_kept_and_to_a_pipe_goes_nowhere(tmp_path: Path) -> None:
    # `contexer run --json > out.json` in an ssh session that drops: the file is still there to write to.
    code = (
        "import sys\n"
        "from contexer import procutil\n"
        "procutil.leave_the_terminal()\n"
        "print('kept', flush=True)\n"
        "sys.stderr.write('lost')\n"
    )
    out = tmp_path / "out.json"
    with out.open("wb") as file:
        done = subprocess.run(
            [sys.executable, "-c", code], stdout=file, stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": SRC}, timeout=60
        )
    assert done.returncode == 0, done.stderr
    assert out.read_bytes().strip() == b"kept" and done.stderr == b""


def test_a_file_is_the_one_thing_not_pointed_at_the_null_device(monkeypatch: pytest.MonkeyPatch) -> None:
    import stat

    modes = {0: stat.S_IFCHR | 0o620, 1: stat.S_IFREG | 0o644, 2: stat.S_IFIFO | 0o600}  # a tty, a file, a pipe
    moved: list[int] = []
    null = -99  # what the fake open of the null device hands back
    # procutil.os is the os module itself: everything but the three streams and the fake null goes to the real one,
    # since pytest's own code calls these too while the test runs.
    real_fstat, real_open, real_dup2, real_close = os.fstat, os.open, os.dup2, os.close

    def fstat(fd: int) -> os.stat_result:
        return os.stat_result((modes[fd], 0, 0, 0, 0, 0, 0, 0, 0, 0)) if fd in modes else real_fstat(fd)

    def open_(path: Any, flags: int, *rest: Any, **kw: Any) -> int:
        return null if path == os.devnull else real_open(path, flags, *rest, **kw)

    def dup2(fd: int, to: int, *rest: Any) -> int:
        if fd != null:
            return real_dup2(fd, to, *rest)
        moved.append(to)
        return to

    def close(fd: int) -> None:
        if fd != null:
            real_close(fd)

    monkeypatch.setattr(procutil.os, "fstat", fstat)
    monkeypatch.setattr(procutil.os, "open", open_)
    monkeypatch.setattr(procutil.os, "dup2", dup2)
    monkeypatch.setattr(procutil.os, "close", close)

    procutil.leave_the_terminal()
    monkeypatch.undo()

    assert moved == [0, 2]  # the terminal and the pipe; the file stays


@POSIX
def test_sighup_leaves_the_terminal_first_then_ends_the_command_as_ctrl_c_does(monkeypatch: pytest.MonkeyPatch) -> None:
    left: list[bool] = []
    monkeypatch.setattr(procutil, "leave_the_terminal", lambda: left.append(True))
    hup: Any = signal.SIGHUP  # type: ignore[attr-defined,unused-ignore]
    before = signal.signal(hup, signal.SIG_DFL)
    try:
        with procutil.ended_as_ctrl_c():
            handler = signal.getsignal(hup)
            assert callable(handler)
            with pytest.raises(KeyboardInterrupt):
                handler(hup, None)
        assert left == [True]
        assert signal.getsignal(hup) == signal.SIG_DFL
    finally:
        signal.signal(hup, before)


@POSIX
def test_a_sighup_that_nohup_ignores_stays_ignored() -> None:
    hup: Any = signal.SIGHUP  # type: ignore[attr-defined,unused-ignore]
    before = signal.signal(hup, signal.SIG_IGN)
    try:
        with procutil.ended_as_ctrl_c():
            assert signal.getsignal(hup) == signal.SIG_IGN
    finally:
        signal.signal(hup, before)


# -- for real, on Linux and macOS ------------------------------------------------------

# Contexer as far as this is concerned: it starts a tree whose grandchild ignores SIGTERM (a dev server
# that does not stop when asked), says the pids, and waits; its own clean-up ends the tree.
CONTEXER_LIKE = """
import os, sys, time
from pathlib import Path
from contexer import procutil

LEADER = (
    "import subprocess, sys, time\\n"
    "child = subprocess.Popen([sys.executable, '-c', "
    "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)'])\\n"
    "print(child.pid, flush=True)\\n"
    "time.sleep(120)\\n"
)
marker = Path(sys.argv[1])
with procutil.ended_as_ctrl_c():
    tree = procutil.spawn_tree([sys.executable, "-c", LEADER], os.getcwd())
    grandchild = tree.proc.stdout.readline().decode().strip()
    print(tree.pid, grandchild, flush=True)
    try:
        time.sleep(120)
    finally:
        tree.kill(grace=2)
        marker.write_text("stopped in order")
"""


def _running(pid: int) -> bool:
    """Whether ``pid`` is a process that runs: a zombie waiting to be reaped is not."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def _gone(pids: list[int], within: float) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if not any(_running(pid) for pid in pids):
            return True
        time.sleep(0.1)
    return not any(_running(pid) for pid in pids)


def _start_contexer_like(tmp_path: Path) -> tuple[subprocess.Popen[bytes], list[int], Path]:
    script = tmp_path / "contexer_like.py"
    script.write_text(CONTEXER_LIKE, encoding="utf-8")
    marker = tmp_path / "stopped.txt"
    proc = subprocess.Popen(
        [sys.executable, str(script), str(marker)],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": SRC},
    )
    assert proc.stdout is not None
    line = proc.stdout.readline().decode().split()
    if len(line) != 2:
        proc.kill()
        _out, err = proc.communicate(timeout=30)
        pytest.fail(f"the Contexer-like script did not start its tree: {err.decode(errors='replace')}")
    pids = [int(pid) for pid in line]
    assert all(_running(pid) for pid in pids)
    return proc, pids, marker


@POSIX
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_contexer_ended_with_sigterm_or_sighup_stops_in_order_and_leaves_nothing_running(
    tmp_path: Path, name: str
) -> None:
    proc, pids, marker = _start_contexer_like(tmp_path)

    os.kill(proc.pid, getattr(signal, name))
    proc.communicate(timeout=30)

    assert _gone(pids, within=15), "a process Contexer started outlived it"
    assert marker.read_text() == "stopped in order"  # its own clean-up ran, not only the watcher


@POSIX
def test_contexer_killed_with_sigkill_leaves_nothing_running(tmp_path: Path) -> None:
    proc, pids, marker = _start_contexer_like(tmp_path)

    os.kill(proc.pid, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]
    proc.communicate(timeout=30)

    # The watcher sends SIGTERM, which the grandchild ignores, then SIGKILL after its grace.
    assert _gone(pids, within=procwatch.GRACE + 15), "a process Contexer started outlived it"
    assert not marker.exists()


@POSIX
def test_a_tree_ended_in_order_is_no_longer_the_watchers(tmp_path: Path) -> None:
    tree = procutil.spawn_tree([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path)
    try:
        assert tree.pid in procutil._WATCHDOG.groups
    finally:
        tree.kill(grace=2)
    assert tree.pid not in procutil._WATCHDOG.groups


# -- a command its parent put in a group of its own (#324) ---------------------------------


def test_the_groups_below_a_process_are_those_its_descendants_lead() -> None:
    # pid, parent, group: 10 is the tree; 11 its child in the same group; 20 a detached command, 21 its child.
    rows = "10 1 10\n11 10 10\n20 11 20\n21 20 20\n30 1 30\n31 30 30\n40 11 30\nnot a row\n"
    # 40 is below the tree but sits in a stranger's group: that group is never signalled.
    assert procutil._groups_below(10, rows) == [20]
    assert procutil._groups_below(99, rows) == []
    assert procutil._groups_below(10, "10 11 10\n11 10 11\n") == [11]  # a loop in what was read does not hang it


@POSIX
@pytest.mark.parametrize("detached_too", [True, False])
def test_a_tree_ends_a_detached_command_only_when_it_is_told_to(tmp_path: Path, detached_too: bool) -> None:
    child = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"
    leader = (
        f"import subprocess, sys, time\nc = subprocess.Popen([sys.executable, '-c', {child!r}], start_new_session=True)\n"
        "print(c.pid, flush=True)\ntime.sleep(120)\n"
    )
    tree = procutil.spawn_tree([sys.executable, "-c", leader], tmp_path)
    tree.ends_detached = detached_too
    assert tree.proc.stdout is not None
    pid = int(tree.proc.stdout.readline())
    try:
        time.sleep(0.5)  # the child has set its handler
        tree.kill(grace=1)
        assert _gone([pid], within=5 if detached_too else 1) is detached_too
    finally:
        if _running(pid):
            os.kill(pid, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]
