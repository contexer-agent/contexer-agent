"""Windows Job Objects: stop a dev server *and everything it spawned*.

``npm run dev`` on Windows is cmd.exe → node → (esbuild, workers, ...).
Terminating the first process leaves the rest holding the port, and
``taskkill /T`` misses descendants whose parent already exited. A job object
with ``KILL_ON_JOB_CLOSE`` takes the whole tree down together.
"""

# This module is used on Windows only (procutil imports it behind a platform check). On other
# platforms the type checker does not know ctypes' Windows API, which is all this file uses.
# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

_JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _BasicProcessIdList(ctypes.Structure):
    _fields_ = [
        ("NumberOfAssignedProcesses", wintypes.DWORD),
        ("NumberOfProcessIdsInList", wintypes.DWORD),
        ("ProcessIdList", ctypes.c_size_t * 1024),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class KillOnCloseJob:
    """A job object that terminates every process assigned to it when closed."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Job objects are Windows-only")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.QueryInformationJobObject.restype = wintypes.BOOL
        kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        self._kernel32 = kernel32

        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._handle: int | None = handle
        info = _ExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            handle, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        )
        if not ok:
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def assign(self, process_handle: int) -> None:
        if self._handle is None:
            raise OSError("job is closed")
        if not self._kernel32.AssignProcessToJobObject(self._handle, process_handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def contains(self, pid: int) -> bool | None:
        """Whether the process ``pid`` runs in this job; ``None`` when the job is closed or cannot be asked."""
        handle = self._handle
        if handle is None:
            return None
        process = self._kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return False  # it ended, or it is a process this user may not ask about: not one started here
        try:
            member = wintypes.BOOL()
            if not self._kernel32.IsProcessInJob(process, handle, ctypes.byref(member)):
                return None
            return bool(member.value)
        finally:
            self._kernel32.CloseHandle(process)

    def _processes(self) -> list[int]:
        """A handle to wait on for each process in this job; the caller closes them."""
        found = _BasicProcessIdList()
        # With more than fit it fails and gives the ones that do.
        self._kernel32.QueryInformationJobObject(self._handle, _JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(found), ctypes.sizeof(found), None)
        pids = found.ProcessIdList[: found.NumberOfProcessIdsInList]
        return [handle for pid in pids if (handle := self._kernel32.OpenProcess(_SYNCHRONIZE, False, pid))]

    def terminate(self, within: float) -> bool:
        """End every process of this job and wait until none is left; False when one still is after ``within`` seconds.

        Windows only begins to end them here. Until one is gone it has its ports and can still write a file (#583). The count
        of active processes that a job keeps is 0 before that, so each process is waited for.
        """
        if self._handle is None:
            return True
        processes = self._processes()
        try:
            self._kernel32.TerminateJobObject(self._handle, 1)
            until = time.monotonic() + within
            return all(self._kernel32.WaitForSingleObject(one, max(0, int((until - time.monotonic()) * 1000))) == 0 for one in processes)
        finally:
            for one in processes:
                self._kernel32.CloseHandle(one)

    def close(self) -> None:
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
