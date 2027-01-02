"""Child processes that are always stopped together with everything they spawn.

Dev servers and coding agents both start process trees (npm → node → workers,
claude → shells → tools). Stopping only the top process leaves the rest
running, holding ports and files. On Windows each tree goes into a
kill-on-close Job Object; on POSIX it gets its own session and is signalled
as a process group. Being a session of its own, a POSIX tree is out of reach of
what happens to Contexer: SIGTERM and SIGHUP stop Contexer as Ctrl+C does
(``ended_as_ctrl_c``), so its clean-up ends each tree, and a watcher ends what
is left when Contexer is killed outright (``procwatch.py``).
"""

from __future__ import annotations

import asyncio
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from contexer.appserver.winjob import KillOnCloseJob


_CMD = ["cmd.exe", "/d", "/s", "/c"]
_Result = TypeVar("_Result")


def popen_args(argv: list[str]) -> list[str] | str:
    """What to hand ``Popen`` for ``argv``.

    ``cmd.exe /c`` parses its own command line, and ``subprocess`` would escape
    quotes inside a shell command as ``\\"``, which cmd does not understand, so
    a command such as ``"C:\\Program Files\\nodejs\\node.exe" server.js`` failed.
    With ``/s`` cmd strips one pair of outer quotes and runs the rest verbatim.
    """
    if sys.platform == "win32" and len(argv) == len(_CMD) + 1 and argv[: len(_CMD)] == _CMD:
        return f'{" ".join(_CMD)} "{argv[-1]}"'
    return argv


# Variables a hosting agent session sets for its own plumbing, or to tell tools an agent is driving.
# Contexer is often started from a coding agent's terminal; what it starts is not that session.
AGENT_SESSION_PREFIXES = ("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")
AGENT_SESSION_VARS = frozenset({"CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR", "AI_AGENT"})


# Contexer's own tracing (crew/transcript.py). The app under test has no use for where Contexer sends its traces.
TRACING_PREFIX = "LANGFUSE_"


# For a git whose answer decides what is published or put back: it shows the objects the repository has, not what a ref
# under refs/replace/ or a line in .git/info/grafts puts in their place. A push sends the first. (No file is at that path.)
AS_STORED = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.path.join(os.devnull, "none")}

# Contexer pushes and opens the pull request itself. Nothing it starts needs a way into the repository: not
# the coding agent, and not the code that agent wrote (install scripts, the dev server, the reset command).
# Text from an issue reaches the agent's prompt, and in Actions these tokens can push and comment.
REPOSITORY_TOKENS = frozenset(
    {
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "CONTEXER_GITHUB_TOKEN",
        "ACTIONS_RUNTIME_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_URL",
    }
)


# Where an Actions step writes what the runner gives the job's later steps (their environment and PATH, its own
# outputs). For the step itself, not for the app it starts. Withheld as tidiness, not as a wall: the app can find the files.
RUNNER_FILES = frozenset({"GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY"})


def child_env(extra: Mapping[str, str] | None = None, *, files: bool = False) -> dict[str, str]:
    """The environment for the app's own processes: the person's, without agent-session markers, repository tokens
    or the files an Actions step speaks to its runner through.

    The app runs code a coding agent just wrote (install scripts, the dev server, the reset command). It does not
    get what only Contexer was given: the keys and choices ``contexer setup`` saved, and the ``LANGFUSE_*`` tracing
    settings. Nor what a ``.env`` gave Contexer: the app reads that file itself, and beside ``.env.local`` or
    ``.env.test`` it decides which value counts; a variable that is set would win over all of them, so an app worked on
    the hosted server and a test suite emptied its database (#442). ``files`` counts those in: for what the person's
    own files may refer to. A variable the person exported still reaches it, model keys and ``[auth]`` credentials
    included. ``extra`` is what the project gives on purpose (``config/project.py: given_to_the_app``), applied last.
    """
    from contexer.config.project import FROM_A_FILE, from_a_file, with_app_values
    from contexer.config.user import from_user_settings

    env = {
        name: value
        for name, value in without_agent_session(with_app_values() if files else dict(os.environ)).items()
        if name not in REPOSITORY_TOKENS | RUNNER_FILES and not name.startswith(TRACING_PREFIX) and not from_user_settings(name)
        and (files or not from_a_file(name))
        and name != FROM_A_FILE
    }
    env.update(extra or {})
    return env


def without_agent_session(env: dict[str, str]) -> dict[str, str]:
    """``env`` as a person's own terminal would have it: no markers of a hosting agent session."""
    return {
        name: value
        for name, value in env.items()
        if name not in AGENT_SESSION_VARS and not name.startswith(AGENT_SESSION_PREFIXES)
    }


# How long a stop waits on Windows until no process of a tree runs any more. Most are gone in a few milliseconds.
_GONE_WITHIN = 5.0


class ProcessTree:
    """A ``Popen`` plus whatever is needed to stop its descendants."""

    def __init__(self, proc: subprocess.Popen[bytes], job: KillOnCloseJob | None) -> None:
        self.proc = proc
        self._job = job
        self._lock = threading.Lock()  # Ctrl+C may stop a tree while its worker thread is stopping it
        # POSIX: also end what the tree started in a process group of its own. Set for a program known to do that
        # with work that must end with it (`opencode serve` and its commands); on Windows the job holds them anyway.
        self.ends_detached = False
        self._detached: set[int] = set()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def poll(self) -> int | None:
        return self.proc.poll()

    def contains(self, pid: int) -> bool | None:
        """Whether ``pid`` is a process this tree started; ``None`` where that cannot be asked."""
        if sys.platform == "win32":
            job = self._job
            return job.contains(pid) if job is not None else None
        try:
            return os.getsid(pid) == self.proc.pid  # every tree is started as a session of its own
        except ProcessLookupError:
            return False
        except OSError:
            return None

    def note_detached(self) -> None:
        """Remember the process groups below the tree as they are now, so that ``kill`` ends them (``ends_detached``).

        ``kill`` looks itself. This is for a caller that first tells the program to stop its work: a command whose
        shell ends at that, and that goes on itself, is nobody's child by the time the tree is ended.
        """
        if self.ends_detached and self.proc.poll() is None:
            self._detached.update(_detached_groups(self.proc.pid))

    def kill(self, grace: float = 10.0) -> None:
        """Stop the whole tree; safe to call more than once, and from more than one thread."""
        with self._lock:
            self._kill(grace)

    def _kill(self, grace: float) -> None:
        proc = self.proc
        # Asked before anything is signalled: once its parent has ended, nothing says whose a process was.
        self.note_detached()
        detached, self._detached = sorted(self._detached), set()
        until = time.monotonic() + grace
        if self._job is not None:  # also when the first process ended on its own: what it started may still run
            self._job.terminate(_GONE_WITHIN)
        if proc.poll() is None:
            if sys.platform == "win32":
                if self._job is None:
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            else:
                _signal_group(proc.pid, signal.SIGTERM)
                for group in detached:
                    _signal_group(group, signal.SIGTERM)
            over = time.monotonic() + grace
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                if sys.platform != "win32":
                    _signal_group(proc.pid, signal.SIGKILL)
                proc.kill()
                proc.wait(timeout=5)
            else:
                # A shell or npm ends at the first signal; what it started may handle that signal and go on.
                _end_group(proc.pid, over)
        elif sys.platform != "win32":
            # The top process ended on its own; what it started may still run in its group (a coding agent's
            # leftover server holding its output open). The group outlives its leader, and its id is not reused.
            _signal_group(proc.pid, signal.SIGTERM)
            _end_group(proc.pid, time.monotonic() + grace)
        for group in detached:
            _end_group(group, until)
        if sys.platform != "win32":
            _WATCHDOG.forget(proc.pid)  # ended here: the watcher must not signal this group id later
        if self._job is not None:
            self._job.close()
            self._job = None


def spawn_tree(
    argv: list[str],
    cwd: str | Path,
    env: dict[str, str] | None = None,
    *,
    stdin: Any = subprocess.DEVNULL,
) -> ProcessTree:
    """Start ``argv`` with merged stdout/stderr piped, in its own killable tree."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        # Start suspended: a process created before the job is attached stays outside it
        # forever, and cmd.exe can start its child (node → opencode serve) in that instant.
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED
        )
    else:
        kwargs["start_new_session"] = True
    proc: subprocess.Popen[bytes] = subprocess.Popen(  # pyright: ignore[reportAssignmentType]
        popen_args(argv),
        cwd=str(cwd),
        env=env,
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **kwargs,
    )
    job = None
    if sys.platform == "win32":
        try:
            job = _assign_to_job(proc)
        finally:
            _resume(proc)
    else:
        _WATCHDOG.add(proc.pid)  # ended by the watcher if Contexer is killed before it ends the tree
    return ProcessTree(proc, job)


def run_tree(
    argv: list[str],
    cwd: str | Path,
    env: dict[str, str] | None = None,
    *,
    timeout: float,
    started: list[ProcessTree] | None = None,
    look: Callable[[], None] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """``subprocess.run`` for a command that starts others: at the limit the whole tree is ended.

    ``subprocess.run(timeout=)`` kills the one process it started. Through a shell or npm's launcher the
    real command is a grandchild: on Windows it holds the pipe and ``run`` then reads to the command's end
    with no limit, and on POSIX it goes on running behind the caller. Here the limit ends everything the
    command started, and ``subprocess.TimeoutExpired`` carries what was printed until then.

    ``started`` is given the tree as soon as it runs, so a caller that stops waiting can end it. ``look`` is called
    twice a second while the command runs, and what it raises ends the command: ``leave_if_stopping``, for a wait
    that holds the loop. The wait is in short pieces without it too: on Windows Python answers Ctrl+C only between them.
    """
    over = time.monotonic() + timeout
    tree = spawn_tree(argv, cwd, env)
    if started is not None:
        started.append(tree)
    try:
        while True:
            try:
                output, _ = tree.proc.communicate(timeout=max(0.0, min(0.5, over - time.monotonic())))
                break
            except subprocess.TimeoutExpired:  # asked again, it goes on reading where it was
                if look is not None:
                    look()
                if time.monotonic() >= over:
                    raise
    except subprocess.TimeoutExpired:
        tree.kill(grace=3)
        try:
            output, _ = tree.proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, ValueError, OSError):
            output = b""
        raise subprocess.TimeoutExpired(argv, timeout, output=output) from None
    finally:
        tree.kill(grace=1)
    return subprocess.CompletedProcess(argv, tree.proc.returncode, output or b"")


_CREATE_SUSPENDED = 0x00000004


def outside_ctrl_c() -> dict[str, Any]:
    """The keyword arguments that start a child where the terminal's Ctrl+C does not reach it.

    A terminal sends Ctrl+C to every process in its foreground group, not only to Contexer. On Windows a
    process group of its own has Ctrl+C turned off; on POSIX a session of its own has no terminal at all,
    so such a child can never ask a question there either.
    """
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


# A handler of these may raise, and does so wherever the program is: Ctrl+C, a terminal that closes, a stop from outside.
_PRESSES = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)]


def to_the_end(work: Callable[[], _Result]) -> _Result:
    """``work()``, which Ctrl+C must not cut short: files on their way to another name, a git that writes.

    A press is taken as ever, so what it says to the person and to the run is not late. Only what its handler raises waits until
    the work has ended. Python runs such handlers in the main thread alone. To work in another thread and wait for it was not
    enough: a press while that one started, or while Python 3.11 or 3.12 waited for it on macOS and Linux, was raised at once (#658).
    """
    if threading.current_thread() is not threading.main_thread():
        return work()
    raised: list[BaseException] = []
    result: list[_Result] = []
    failure: BaseException | None = None
    working, before = [True], dict[signal.Signals, Callable[[int, FrameType | None], Any]]()

    def held(handler: Callable[[int, FrameType | None], Any]) -> Callable[[int, FrameType | None], None]:
        def taken(number: int, frame: FrameType | None) -> None:
            try:
                handler(number, frame)
            except BaseException as exc:
                if not working[0]:  # a press while the handlers are put back: the work is over
                    raise
                raised.append(exc)

        return taken

    try:
        for press in _PRESSES:
            if callable(handler := signal.getsignal(press)):
                before[press] = handler
                signal.signal(press, held(handler))
        result.append(work())
    except BaseException as exc:
        failure = exc
    finally:
        working[0] = False
        for press, handler in before.items():
            signal.signal(press, handler)
    if raised:  # looked at once no handler can add to it
        raise raised[-1] from failure
    if failure is not None:
        raise failure
    return result[0]


def run_to_the_end(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    """``subprocess.run`` for a command that Ctrl+C must not cut short: a git that is writing files or an index.

    Seen with a real press during a restore of 3,000 files: git died with it, 729 files were put back and
    2,271 were not. The command is started outside the terminal's Ctrl+C (``outside_ctrl_c``). Where the
    press raises KeyboardInterrupt in Python, that is raised once the command has ended: ``subprocess.run``
    would kill the child first, and a git that is killed leaves its ``index.lock`` behind. The command's own
    ``timeout`` still bounds it.
    """
    return to_the_end(lambda: subprocess.run(argv, **outside_ctrl_c(), **kwargs))


# Set by the first Ctrl+C of a run and cleared when the run is over (cli/run_cli.py: _CtrlC). The wait for an app
# holds the event loop, so the cancel of the run's task arrives only when that wait has ended by itself.
STOPPING = threading.Event()


def leave_if_stopping() -> None:
    """In a wait for an app or a service: end it when the run is being stopped, as the cancel would."""
    if STOPPING.is_set():
        raise asyncio.CancelledError


def termination_signals() -> list[int]:
    """The signals other than Ctrl+C that end Contexer from outside: SIGTERM, and on POSIX SIGHUP.

    SIGTERM is what ``kill``, a service manager, CI cancelling a job, or a hook host at its time limit sends;
    SIGHUP is what a closing terminal sends. Their default ends Contexer on the spot, without its clean-up,
    and every tree it started on POSIX is a session of its own that nothing else ends.
    """
    found = [int(signal.SIGTERM)]
    hup = getattr(signal, "SIGHUP", None)
    if hup is not None:
        found.append(int(hup))
    return found


def leave_the_terminal() -> None:
    """Point stdin, stdout and stderr at the null device: the terminal hung up and is gone.

    After SIGHUP every write to the old terminal fails (EIO), and a line said during the orderly stop would
    raise in the middle of it. Read from now on, stdin is at its end, so a question is left as Ctrl+C leaves it.
    One sent to a file (``contexer run --json > out.json``) is kept: the file is still there to write to. A
    pipe is not: what read it was most likely in the same terminal, and a write to it would fail as well.
    """
    try:
        null = os.open(os.devnull, os.O_RDWR)
    except OSError:
        return
    try:
        for fd in (0, 1, 2):
            try:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
            except OSError:
                pass  # closed already: the null device is a better place for it than nothing
            try:
                os.dup2(null, fd)
            except OSError:
                pass
    finally:
        if null > 2:
            os.close(null)


def _as_ctrl_c(signum: int, _frame: Any) -> None:
    if signum == getattr(signal, "SIGHUP", None):
        leave_the_terminal()
    raise KeyboardInterrupt


@contextmanager
def ended_as_ctrl_c() -> Iterator[None]:
    """While a command runs, SIGTERM and SIGHUP end it as Ctrl+C does: KeyboardInterrupt, so clean-up runs.

    Each ``finally`` that stops a dev server, a coding agent or ``opencode serve`` then runs, as it does at
    Ctrl+C. A signal something else set up is kept: SIGHUP that ``nohup`` ignores stays ignored, and a
    handler of the host's stays. ``contexer run`` turns the same signals into its orderly stop
    (cli/run_cli.py ``_CtrlC``). The handlers before are put back when the command ends.
    """
    before: dict[int, Any] = {}
    try:
        for sig in termination_signals():
            if signal.getsignal(sig) == signal.SIG_DFL:
                before[sig] = signal.signal(sig, _as_ctrl_c)
    except ValueError:  # not the main thread: signals are not delivered here
        pass
    try:
        yield
    finally:
        for sig, handler in before.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, TypeError):
                pass


def _start_watcher() -> subprocess.Popen[bytes] | None:
    """Start procwatch.py, in a session of its own so the terminal's Ctrl+C and hang-up do not reach it."""
    script = Path(__file__).with_name("procwatch.py")
    if not sys.executable or not script.is_file():
        return None
    try:
        return subprocess.Popen(
            [sys.executable, "-I", str(script)],
            stdin=subprocess.PIPE,
            # Nothing of Contexer's: a caller reading Contexer's output to its end must not wait for the watcher.
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=os.path.abspath(os.sep),
            start_new_session=True,
        )
    except OSError:
        return None


class _Watchdog:
    """Contexer's side of procwatch.py: the groups of the trees that run, told to one watcher process.

    Started with the first tree. Its stdin is a pipe only Contexer holds (``close_fds`` keeps it from every
    other child), so the pipe closes when Contexer's process ends, SIGKILL included, and the watcher then ends
    the groups still listed. A watcher that is gone is replaced at the next tree and told every group again.
    """

    def __init__(self, start: Callable[[], Any] = _start_watcher) -> None:
        self._start = start
        self._lock = threading.Lock()
        self._watcher: Any = None
        self._owner = 0
        self.groups: set[int] = set()

    def add(self, group: int) -> None:
        with self._lock:
            self.groups.add(group)
            if not self._tell(f"+{group}\n"):
                self._restart()

    def forget(self, group: int) -> None:
        with self._lock:
            if group not in self.groups:
                return
            self.groups.discard(group)
            self._tell(f"-{group}\n")  # a watcher that is gone has nothing to forget

    def _tell(self, lines: str) -> bool:
        watcher = self._watcher if self._owner == os.getpid() else None  # a forked child is not the owner
        if watcher is None:
            return False
        try:
            watcher.stdin.write(lines.encode("ascii"))
            watcher.stdin.flush()
        except Exception:  # the last resort must never stop a tree from starting or ending
            self._watcher = None
            return False
        return True

    def _restart(self) -> None:
        try:
            watcher = self._start()
        except Exception:
            watcher = None
        self._watcher, self._owner = watcher, os.getpid()
        if self._watcher is not None:
            self._tell("".join(f"+{group}\n" for group in sorted(self.groups)))


_WATCHDOG = _Watchdog()


def _resume(proc: subprocess.Popen[bytes]) -> None:
    """Resume a process created suspended (subprocess keeps only its process handle, not the thread's)."""
    if sys.platform != "win32":  # only Windows starts the process suspended
        return
    import ctypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
    status = ntdll.NtResumeProcess(ctypes.c_void_p(int(proc._handle)))  # type: ignore[attr-defined]
    if status != 0:
        proc.kill()
        raise OSError(f"could not resume the child process (NTSTATUS {status:#x})")


def _assign_to_job(proc: subprocess.Popen[bytes]) -> KillOnCloseJob | None:
    try:
        from contexer.appserver.winjob import KillOnCloseJob

        job = KillOnCloseJob()
        job.assign(int(proc._handle))  # type: ignore[attr-defined]
        return job
    except OSError:
        return None  # ProcessTree.kill falls back to taskkill /T


def _detached_groups(pid: int) -> list[int]:
    """The process groups below ``pid`` that a signal to its own group does not reach; [] when they cannot be listed."""
    if sys.platform == "win32":
        return []
    try:
        listed = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return _groups_below(pid, listed.stdout)


def _groups_below(pid: int, rows: str) -> list[int]:
    """The groups led by a descendant of ``pid``, from ``ps`` rows of pid, parent and group.

    Only a group whose leader is itself a descendant: a process that joined a stranger's group does not get
    that group signalled. One whose parent has ended already is the system's child, and is not found.
    """
    children: dict[int, list[int]] = {}
    groups: dict[int, int] = {}
    for row in rows.splitlines():
        numbers = row.split()
        if len(numbers) == 3 and all(number.isdecimal() for number in numbers):
            child, parent, group = map(int, numbers)
            children.setdefault(parent, []).append(child)
            groups[child] = group
    below: set[int] = set()
    waiting = [pid]
    while waiting:
        for child in children.get(waiting.pop(), []):
            if child != pid and child not in below:
                below.add(child)
                waiting.append(child)
    return sorted(child for child in below if groups[child] == child)


def _end_group(pid: int, over: float) -> None:
    """Give what is left of the process group until ``over`` (the end of the grace) to end, then SIGKILL it.

    Returns as soon as the group is empty, so stopping a tree that ends by itself takes no longer than
    before. Without this the grace ended when the top process did, and the rest was never killed.
    """
    if sys.platform == "win32":  # the job object ends every process of the tree at once
        return
    while time.monotonic() < over:
        try:
            os.killpg(pid, 0)  # signal 0 only asks whether the group still has a process
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(0.05)
    _signal_group(pid, signal.SIGKILL)


def _signal_group(pid: int, sig: int) -> None:
    if sys.platform == "win32":  # process groups are signalled on POSIX; Windows uses the job object
        return
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
