"""Who listens on a port of this machine: a process the dev server's tree started, or another program.

A dev server's log can name an address that is not the app's (a proxy target, a backend another project
runs). Before such an address stands in for the port the dev server was given, the operating system is
asked whose it is. Windows answers through ``GetExtendedTcpTable`` and the tree's job object, Linux through
``/proc``. macOS has no cheap way without a tool that may not be there, so there the answer is "cannot say".

The same tables say whether anybody listens on a port that did not answer in time (``listens_here``, #432).
"""

from __future__ import annotations

import os
import socket
import struct
import sys
from pathlib import Path

from contexer.procutil import ProcessTree

_TCP_TABLE_OWNER_PID_LISTENER = 3
# Address family, bytes in a row, where the address begins and ends, where the port is and where the process id is, in a
# row of MIB_TCPROW_OWNER_PID and of MIB_TCP6ROW_OWNER_PID. A table is a count (4 bytes) and then its rows.
_ROWS = ((socket.AF_INET, 24, 4, 8, 8, 20), (socket.AF_INET6, 56, 0, 16, 20, 52))

# What an app is asked at: 127.0.0.1 and ::1, and "every address". An IPv6 socket has the first of them as ::ffff:127.0.0.1
# (a JVM does that). Not the rest of 127.0.0.0/8: a tunnel on 127.0.0.2 leaves the port free for the app.
_V4 = (bytes([127, 0, 0, 1]), bytes(4))
_OURS = {*_V4, *(bytes(10) + b"\xff\xff" + address for address in _V4), bytes(15) + b"\x01", bytes(16)}


def listens_here(port: int) -> bool | None:
    """Whether something listens on ``port`` at 127.0.0.1 or ::1; ``None`` when this system cannot say.

    For a port that did not answer in time: a busy program has it, or nobody (#432).
    """
    try:
        if sys.platform == "win32":
            return any(address in _OURS for address, _pid in _listeners(port))
        if sys.platform.startswith("linux"):
            tables = [Path(name).read_text(encoding="ascii", errors="replace") for name in ("/proc/net/tcp", "/proc/net/tcp6") if Path(name).exists()]
            return any(address in _OURS for table in tables for address, _inode in _listening(table, port)) if tables else None
    except (OSError, ValueError, struct.error):
        return None
    return None


def listener_in_tree(port: int, tree: ProcessTree) -> bool | None:
    """Whether a process ``tree`` started listens on ``port``.

    ``True``: one does. ``False``: something listens there and it is another program. ``None``: nothing
    listens there, or this system cannot say; the caller then decides without this answer.
    """
    try:
        if sys.platform == "win32":
            answers = [tree.contains(pid) for pid in _listening_pids(port)]
            if True in answers:
                return True
            return False if answers and None not in answers else None
        if sys.platform.startswith("linux"):
            inodes: set[str] = set()
            for table in ("/proc/net/tcp", "/proc/net/tcp6"):
                try:
                    inodes |= listening_inodes(Path(table).read_text(encoding="ascii", errors="replace"), port)
                except OSError:
                    continue
            return _held_in_tree(inodes, tree) if inodes else None
    except (OSError, ValueError, struct.error):
        return None
    return None


def listening_inodes(table: str, port: int) -> set[str]:
    """The sockets (by inode) that listen on ``port``, from the text of ``/proc/net/tcp`` or ``/proc/net/tcp6``."""
    return {inode for _address, inode in _listening(table, port)}


def _listening(table: str, port: int) -> set[tuple[bytes, str]]:
    """The address and the inode of each socket of ``table`` that listens on ``port``."""
    found: set[tuple[bytes, str]] = set()
    for line in table.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[3] != "0A":  # 0A is TCP_LISTEN
            continue
        try:
            address, _, listens_on = fields[1].rpartition(":")
            words = bytes.fromhex(address)  # each four bytes as one number of this machine
            words = b"".join(int.from_bytes(words[at : at + 4], "big").to_bytes(4, sys.byteorder) for at in range(0, len(words), 4))
            if int(listens_on, 16) == port and fields[9] != "0":
                found.add((words, fields[9]))
        except ValueError:
            continue
    return found


def _held_in_tree(inodes: set[str], tree: ProcessTree) -> bool | None:
    """Whether a process of ``tree`` holds one of the sockets ``inodes`` (Linux: ``/proc/<pid>/fd``)."""
    wanted = {f"socket:[{inode}]" for inode in inodes}
    unread = False
    for name in os.listdir("/proc"):
        if not name.isdigit() or tree.contains(int(name)) is not True:
            continue
        try:
            links = os.listdir(f"/proc/{name}/fd")
        except OSError:  # it ended, or it is a process this user may not look into
            unread = True
            continue
        for link in links:
            try:
                if os.readlink(f"/proc/{name}/fd/{link}") in wanted:
                    return True
            except OSError:
                continue
    return None if unread else False


def _listening_pids(port: int) -> set[int]:
    """The processes that listen on TCP ``port``, over IPv4 and IPv6 (Windows)."""
    return {pid for _address, pid in _listeners(port)}


def _listeners(port: int) -> set[tuple[bytes, int]]:
    """The address and the process of each that listens on TCP ``port`` (Windows)."""
    if sys.platform != "win32":
        return set()
    import ctypes
    from ctypes import wintypes

    table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    table.restype = wintypes.DWORD
    table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL, wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    found: set[tuple[bytes, int]] = set()
    for family, row, begins, ends, port_at, pid_at in _ROWS:
        size = wintypes.ULONG(0)
        table(None, ctypes.byref(size), False, family, _TCP_TABLE_OWNER_PID_LISTENER, 0)
        size = wintypes.ULONG(size.value + 4096)  # room for listeners that appear between the two calls
        buffer = ctypes.create_string_buffer(size.value)
        if table(buffer, ctypes.byref(size), False, family, _TCP_TABLE_OWNER_PID_LISTENER, 0) != 0:
            raise OSError("the table of listening ports could not be read")
        (count,) = struct.unpack_from("<I", buffer, 0)
        for index in range(count):
            at = 4 + index * row
            (listens_on,) = struct.unpack_from(">H", buffer, at + port_at)  # the port is in network byte order
            if listens_on == port:
                found.add((buffer.raw[at + begins : at + ends], struct.unpack_from("<I", buffer, at + pid_at)[0]))
    return found
