"""On Windows a stopped command is gone with everything it started once ``ProcessTree.kill`` returns (#583).

It came back when the first process had ended. The others ran on for a moment: a port was not free yet, and a command
could still write into the project after its files had been put back. ``test_posix_orphans.py`` has the other systems.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

import pytest

from contexer.appserver.winjob import KillOnCloseJob
from contexer.procutil import spawn_tree

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows-only")

STARTED = """import os, sys, time
keep = bytearray(30_000_000)  # what makes its end take a moment
open(os.path.join(sys.argv[1], str(os.getpid())), "w").close()
time.sleep(60)
"""
FIRST = """import os, subprocess, sys, time
for _ in range(6):
    subprocess.Popen([sys.executable, "started.py", sys.argv[1]])
while sys.argv[2] == "stays" or len(os.listdir(sys.argv[1])) < 6:
    time.sleep(0.05)
"""


def _still_run(pids: list[int]) -> Callable[[], int]:
    """How many of ``pids`` run, asked by handles that are opened now: a number can be given to another process later."""
    kernel32 = ctypes.WinDLL("kernel32")  # pyright: ignore[reportAttributeAccessIssue]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    synchronize, timed_out = 0x00100000, 0x102
    handles = [kernel32.OpenProcess(synchronize, False, pid) for pid in pids]
    assert all(handles)
    return lambda: sum(kernel32.WaitForSingleObject(handle, 0) == timed_out for handle in handles)


@pytest.mark.parametrize("first", ["stays", "ends"])
def test_nothing_a_command_started_runs_once_it_is_stopped(tmp_path: Path, first: str) -> None:
    (tmp_path / "pids").mkdir()
    (tmp_path / "started.py").write_text(STARTED, encoding="utf-8")
    (tmp_path / "first.py").write_text(FIRST, encoding="utf-8")
    tree = spawn_tree([sys.executable, "first.py", "pids", first], tmp_path)
    try:
        until = time.monotonic() + 60
        while len(pids := list((tmp_path / "pids").iterdir())) < 6 and time.monotonic() < until:
            time.sleep(0.05)
        still_run = _still_run([int(pid.name) for pid in pids])
        if first == "ends":
            tree.proc.wait(30)
        assert still_run() == 6
        tree.kill()
        assert still_run() == 0
    finally:
        tree.kill()


def test_what_does_not_end_is_not_waited_for_without_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A process can hang in a driver, and then no program can end it."""
    job = KillOnCloseJob()
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        job.assign(int(process._handle))  # type: ignore[attr-defined]
        with monkeypatch.context() as patched:
            patched.setattr(job._kernel32, "TerminateJobObject", lambda *_a: 1)
            began = time.monotonic()
            assert job.terminate(within=0.3) is False
            assert 0.2 < time.monotonic() - began < 5
        assert job.terminate(within=30) is True and process.poll() is not None
    finally:
        job.close()  # it ends what is still in it
    assert job.terminate(within=0) is True
