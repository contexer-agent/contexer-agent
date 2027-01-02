"""Run a project's dev server for the duration of a verification.

Readiness follows Playwright's ``webServer`` rule: a 2xx, 3xx or 400-403
response means the server is up. Both ``127.0.0.1`` and ``localhost`` are
probed on the port the server was given. A server that moved to another port
is found through the address its log names, but only when that address can be
the app's (``_wait_until_ready``). If the process exits first, the error
carries the last log lines, because build errors are the most common reason a
dev server never becomes ready.

What the app prints is masked as each line is recorded (``_record``), before
it is kept in memory or written to ``server.log``. Every reader of the log
(the result, the report, a repair prompt, an agent, the error of a server
that did not start) is given the masked text, and none has to remember to.
"""

from __future__ import annotations

import collections
import os
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import IO

import httpx

from contexer.appserver.detect import LOCKFILES, WRITTEN_AT_THE_TOP, StartPlan, free_of_the_lockfile
from contexer.appserver.installs import (
    at_the_top,
    being_made,
    has_packages,
    installed,
    linked_to,
    made,
    put_back,
    unfinished,
)
from contexer.appserver.listener import listener_in_tree, listens_here, ports_of
from contexer.crew.transcript import Masker
from contexer.procutil import ProcessTree, child_env, leave_if_stopping, run_tree, spawn_tree, to_the_end

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANNOUNCED_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1?\]|0\.0\.0\.0):(\d{2,5})")
# What the words in front of an address say when the address is not the app's: it is where something points
# (`/api -> http://...`, an arrow with text before it; Vite's own `➜  Local:` is another character), or it is
# the address of a tool started beside the app. Cheap and not complete: a line this does not know is still
# held back by the three other conditions in `_wait_until_ready`.
_NOT_THE_APP = re.compile(
    r"\S\s*(?:->|=>|→)"
    r"|\b(?:prox(?:y|ying|ied)|upstream|target|forward(?:ing|ed|s)?|studio|emulators?|inspector|devtools)\b",
    re.IGNORECASE,
)
# Words a server uses for itself that usually mean "the API beside the app". An app that is only an API, or that
# calls itself a backend, says the same, so such an address is set aside and not dropped: it is the last resort
# of a server that opened no other port (`DevServer._moved`).
_AN_API = re.compile(r"\b(?:api|backend|graphql)\b", re.IGNORECASE)
# How long the port the dev server was given is tried alone, before an address its log names may stand in
# for it. Dev servers listen within a few seconds, and one that builds first (Angular, a large webpack app)
# within half a minute; until then an address in the log is more likely another program's than the app's.
# A dev server that really moved to another port costs this wait once per start, so it is not longer.
_OWN_PORT_ALONE = 30.0
# What a port says when it does not answer as ready (`DevServer._answering`).
_CLOSED, _BUILDING, _ERROR, _NO_PAGE = "closed", "building", "server error", "no page"
# Server errors that say "not yet": Nuxt's dev server answers 503 with a loading page until it has built, and a proxy
# answers 502 or 504 until the app behind it is up.
_NOT_YET_STATUSES = {502, 503, 504}
# How long an app that was ready before may answer only other server errors after a restart until it counts as running.
# A change can break the page that says the app is ready: the checks say what is wrong with it, and a longer wait does
# not (#341).
_ERROR_IS_AN_ANSWER = 15.0
# How long after a restart the app's other ports are waited for once its page answers, if its first start took no longer
# (#382). A change can take such a server away or break it: the checks say what is wrong, and a longer wait does not.
_OTHERS_WITHIN = 30.0
_READY_STATUSES = set(range(200, 400)) | {400, 401, 402, 403}
_LOG_LINES = 400
_INSTALL_TIMEOUT = 900.0
# How long a port may stay taken once the process that had it was stopped.
_FREED_WITHIN = 5.0
# How servers say that they cannot have their port: node and most others, Vite, Next, Spring and Django, Docker, Create React
# App, Python on Linux, macOS and Windows.
_IN_USE = re.compile(
    r"EADDRINUSE|address (?:is )?already in use|\bport(?: \d+)? (?:is|was) (?:already )?(?:in use|allocated)|already running on port|\[Errno (?:98|48)\]|WinError 10048|only one usage of each socket address",
    re.IGNORECASE,
)
# The port such a line names: "127.0.0.1:4000", "port 4000", "('127.0.0.1', 4000)". Four digits at least: a time of day has fewer.
_NAMED_PORT = re.compile(r"(?:[:,]|\bport)\s*(\d{4,5})\b", re.IGNORECASE)
# The codes by which npm, pnpm and Yarn name why an install failed. Only known ones, and one word of npm's own at most:
# a script of a package can print any line, and the coding agent reads this one outside of what is quoted.
_NPM_CODE = r"E\d{3}|E[A-Z]{2,14}|EAI_AGAIN|ERR_SOCKET_TIMEOUT|UNABLE_TO_VERIFY_LEAF_SIGNATURE|UNABLE_TO_GET_ISSUER_CERT_LOCALLY|SELF_SIGNED_CERT_IN_CHAIN|CERT_HAS_EXPIRED"
_PNPM_CODE = (
    r"ERR_PNPM_(?:(?:META_)?FETCH_(?:\d{3}|FAIL)|OUTDATED_LOCKFILE|FROZEN_LOCKFILE_WITH_OUTDATED_LOCKFILE|LOCKFILE_CONFIG_MISMATCH"
    r"|LOCKFILE_BREAKING_CHANGE|NO_LOCKFILE|NO_MATCHING_VERSION(?:_INSIDE_WORKSPACE)?|WORKSPACE_PKG_NOT_FOUND|PEER_DEP_ISSUES"
    r"|UNSUPPORTED_ENGINE|TARBALL_INTEGRITY|UNEXPECTED_STORE|IGNORED_BUILDS|CONFIG_UNRESOLVED_ENV_VAR|NO_OFFLINE_META)"
)
# Yarn's errors (MessageName.ts); it prints a code on every line, also for a step and a warning.
_YARN_CODE = r"YN00(?:01|09|1[0-2568]|20|28|30|33|35|41|5[5-8]|6[46]|71|78|8[0-2])"
_INSTALL_CODE = re.compile(rf"npm (?:ERR!|error) code ({_NPM_CODE})\s*|\W*({_PNPM_CODE})(?:\s.*)?|\W*({_YARN_CODE}):.*")


def install_error_code(lines: Iterable[str]) -> str:
    """The package manager's own code for what failed, the first in ``lines``; '' when it gave none.

    It is all that a result says of the output. A script of a package prints what it likes, such as the address of the
    database with its password, npm repeats that in "npm error" lines, and no mask knows every secret of a project.
    """
    for line in lines:
        found = _INSTALL_CODE.fullmatch(_ANSI.sub("", line).strip())
        if found:
            return next(code for code in found.groups() if code)
    return ""


# How pnpm, Yarn and Bun say that the lockfile does not match `package.json`. A script of a package may say the word too: that
# costs one more install.
_LOCKFILE_REFUSED = re.compile(r"lock-?file|YN0028", re.IGNORECASE)

# How long a silent port is asked once more where the system cannot say who listens there (macOS).
_LONGER = 3.0


def _accepts(port: int, seconds: float = 0.5) -> bool | None:
    """Whether something accepts a connection on ``port`` of this machine; ``None`` when that was not told in time."""
    late = False
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=seconds):
                return True
        except TimeoutError:
            # A firewall that drops IPv6 is silent at ::1 for every port. After the longer time that alone is nobody (#430).
            late = late or host == "127.0.0.1" or seconds < _LONGER
        except OSError:
            continue
    return None if late else False


def port_in_use(port: int) -> bool:
    """Whether something accepts connections on ``port`` of this machine right now."""
    return _accepts(port) is True


def port_taken(port: int) -> bool:
    """Whether a program has ``port``, also one too busy to answer: that is no sign that it was stopped (#432).

    A free port is refused at once, but on Windows only after two seconds. So when no answer came in time the system is
    asked who listens there. Where it cannot say (macOS), a port that stays silent for longer at 127.0.0.1 has somebody too.
    """
    accepts = _accepts(port)
    if accepts is None:
        listens = listens_here(port)
        return listens if listens is not None else _accepts(port, _LONGER) is not False
    return accepts


def still_held(port: int, while_waiting: Callable[[], None] = leave_if_stopping) -> bool:
    """Whether something answers on ``port`` for longer than a process that was just stopped may hold it."""
    deadline = time.monotonic() + _FREED_WITHIN
    while port_taken(port):
        while_waiting()
        if time.monotonic() > deadline:
            return True
        time.sleep(0.25)
    return False


class DevServerError(Exception):
    """The dev server did not start. ``quick``: a process ended or the port was held, which a second try may
    find otherwise. A wait that ran out is not that: it would run out again. ``stops``: an install that must not be
    gone on without. ``taken``: another program has the port the app was given, so it may start on another one.
    ``printed``: what the command that failed printed itself, out of the ``log_tail`` that may hold others."""

    def __init__(
        self, message: str, log_tail: str = "", quick: bool = False, stops: bool = False, taken: bool = False, printed: str = ""
    ) -> None:
        super().__init__(message)
        self.log_tail = log_tail
        self.printed = printed
        self.quick = quick
        self.stops = stops
        self.taken = taken


class DevServer:
    """Starts, watches and stops one dev-server process tree."""

    def __init__(
        self,
        plan: StartPlan,
        log_path: Path | None = None,
        on_status: Callable[[str], None] | None = None,
        secrets: Sequence[str] = (),
    ) -> None:
        self.plan = plan
        # ``secrets``: values the caller knows must not be kept (the [auth] password). The masker adds
        # the keys in the environment and anything shaped like one.
        self._masker = Masker(secrets)
        self.log_path = log_path
        self.on_status = on_status or (lambda _msg: None)
        self.url: str | None = None
        # When the app was found on another port than the given one: that port, and what the given one said then.
        self._found: tuple[int, str] | None = None
        # The ports the command had open when it was stopped, such as its API's, and how long its first start took.
        self._had_open: set[int] = set()
        self._took = 0.0
        self.same_files = False  # whether the restart that is made is on the files the last start was on; its caller says so
        self._proc: ProcessTree | None = None
        self._lines: collections.deque[str] = collections.deque(maxlen=_LOG_LINES)
        self._printed: collections.deque[str] = collections.deque(maxlen=_LOG_LINES)  # by the command that was started last
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._log_file: IO[str] | None = None
        # Whether `node_modules` says if an install is due. Not after one that left no packages there (no dependencies,
        # Yarn's PnP), and not after one that failed: the app is then started without it.
        self._go_by_folder = True

    # -- lifecycle -------------------------------------------------------------

    def install(self) -> None:
        """Install the dependencies. The server is stopped before, and started by the caller."""
        if self.plan.install_argv:
            self._open_log()
            self._install()

    def install_due(self) -> bool:
        """Whether a start installs first: the packages are not there, or are what an install that did not finish left."""
        where = self.plan.cwd, self.plan.top
        return bool(self.plan.install_argv) and self._go_by_folder and (not installed(*where) or unfinished(*where))

    def skip_install(self, why: str) -> None:
        """Start without the install that is due, and say why."""
        self.on_status(why)
        self._go_by_folder = False

    def wait_for_another_install(self) -> None:
        """Wait while another Contexer installs in this project or its workspace: what is there so far is not whole, and a
        second package manager in the same folder breaks both."""
        where = self.plan.cwd, self.plan.top
        if self.plan.install_argv and being_made(*where):
            self.on_status("Another Contexer is installing the dependencies here; waiting until it is done")
            while being_made(*where):
                leave_if_stopping()
                time.sleep(0.5)

    def start(self, install: bool = True) -> str:
        """Install dependencies if missing (unless the caller has seen to that), start the server, and wait until it answers."""
        self._open_log()
        if install and self.install_due() and linked_to(self.plan.cwd, self.plan.top) is None:  # through a link it could empty another folder
            self._install()
        # Something already answering on the port would be taken for the app, and every check would run against it. At a
        # restart too: what an earlier start left there (a container goes on without its client) has the old code.
        for port in [self.plan.port, *([self._found[0]] if self._found else [])]:
            if not still_held(port):
                continue
            held = f"port {port} is already in use, so `{self.plan.display}` cannot start there"
            raise DevServerError(
                f"{held}. Stop what is running on it (your own dev server?), or pass --url to check an app you already run."
                if self.url is None
                else f"{held} again: it was stopped, and something still answers, which may run code from before the change. "
                "Stop what is running on it, and start the app with a command that ends what it started.",
                quick=True,
                taken=True,
            )
        self.on_status(f"Starting `{self.plan.display}` on port {self.plan.port}")
        began, again = time.monotonic(), self.url is not None
        self._spawn()
        self.url = self._wait_until_ready()
        if again:
            self._wait_for_the_others(httpx.URL(self.url).port)
        else:
            self._took = time.monotonic() - began
        return self.url

    def stop(self) -> None:
        if self._proc is not None:
            try:
                if self.url is not None:  # now and not at the start: a second server can be up later than the page
                    self._had_open |= ports_of(self._proc)
            finally:  # Ctrl+C while the system is asked
                self._proc.kill()
        if self._reader is not None:
            self._reader.join(timeout=5)
            self._reader = None
        self._proc = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None

    def restart(self, install: bool = True) -> str:
        """Stop and start again."""
        self.stop()
        return self.start(install)

    def ensure_running(self) -> str:
        """Restart the server if it died (an agent edit can crash it)."""
        if self.is_alive() and self.url:
            return self.url
        self.on_status("Dev server is not running; restarting it")
        return self.restart()

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def log_tail(self, lines: int = 80) -> str:
        with self._lock:
            return "\n".join(list(self._lines)[-lines:])

    def __enter__(self) -> DevServer:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- internals ---------------------------------------------------------------

    def _open_log(self) -> None:
        if self.log_path is not None and self._log_file is None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115 - closed in stop()

    def _install(self) -> None:
        """Install, and leave a lockfile above the project folder as it was: no snapshot of a run reaches there (#336)."""
        assert self.plan.install_argv is not None
        self.wait_for_another_install()  # one can have begun while the services started
        with at_the_top(self.plan.top, self.wait_for_another_install):
            before = self._files_at_the_top()
            try:
                try:
                    self._make_the_install(self.plan.install_argv)
                except DevServerError as exc:
                    free = free_of_the_lockfile(self.plan.install_argv) if before else None
                    if free is None or not exc.quick or not _LOCKFILE_REFUSED.search(exc.printed):
                        raise
                    self.on_status(
                        "The lockfile of the workspace does not match `package.json`. It is left as it is, and the packages are "
                        "installed without being held to it"
                    )
                    self._make_the_install(free)
            finally:
                said: list[str] = []
                try:
                    to_the_end(lambda: self._put_back(before, said))
                finally:
                    for line in said:
                        self.on_status(line)

    def _files_at_the_top(self) -> dict[Path, tuple[bytes, int]]:
        """What an install may change above the project folder, each with its bytes and when it was written."""
        found: dict[Path, tuple[bytes, int]] = {}
        for path in [self.plan.top / name for name in WRITTEN_AT_THE_TOP] if self.plan.top is not None else []:
            try:
                found[path] = path.read_bytes(), path.stat().st_mtime_ns
            except OSError:
                continue
        return found

    def _put_back(self, before: dict[Path, tuple[bytes, int]], said: list[str]) -> None:
        """Put back each lockfile that changed, and name every other file that did: nothing tells a save of the person's from
        what the install wrote, and only a lockfile is the package manager's own."""
        now = self._files_at_the_top()
        for path in [path for path in {**before, **now} if before.get(path, (None,))[0] != now.get(path, (None,))[0]]:
            named = f"{Path(os.path.relpath(path, self.plan.cwd)).as_posix()}, above the project folder,"
            if path not in before:  # a script may not start without a first lockfile
                said.append(f"{named} was written during the install, where there was none. It stays")
            elif path.name not in LOCKFILES:
                said.append(f"{named} changed during the install. A run does not put that file back: look at it with git")
            else:
                try:
                    kept = put_back(path, *before[path])
                except OSError as exc:
                    said.append(f"{named} changed during the install and could not be put back ({type(exc).__name__}): look at it with git")
                else:
                    said.append(f"{named} changed during the install: put back as it was" + (f". What it held is kept in {kept}" if kept else ""))

    def _make_the_install(self, install_argv: list[str]) -> None:
        leave_if_stopping()
        display = " ".join([Path(install_argv[0]).stem, *install_argv[1:]])
        again = ": the last install here did not finish" if unfinished(self.plan.cwd, self.plan.top) else ""
        self.on_status(f"Installing dependencies (`{display}`){again}")
        self._record_command(display)
        nothing = not self._has_any_package()
        try:
            # npm is a launcher that starts node: the limit has to end the whole tree (procutil.run_tree).
            env = self._env()
            proc = made(self.plan.cwd, lambda: run_tree(install_argv, self.plan.cwd, env, timeout=_INSTALL_TIMEOUT, look=leave_if_stopping), self.plan.top)
        except subprocess.TimeoutExpired as exc:
            for line in (exc.output or b"").decode("utf-8", errors="replace").splitlines():
                self._record(line)  # where the install stood when it was ended
            # Half of a first install can start an app that is not the project's.
            raise DevServerError(
                f"Dependency install failed: {exc}",
                self.log_tail(),
                stops=nothing and self._has_any_package() and self.install_due(),
                printed=self.printed(),
            ) from exc
        except OSError as exc:
            raise DevServerError(f"Dependency install failed: {exc}", self.log_tail()) from exc
        lines = [line for line in proc.stdout.decode("utf-8", errors="replace").splitlines() if line.strip()]
        for line in lines:
            self._record(line)
        leave_if_stopping()  # an install that failed is tried again, and not when the run is being stopped
        self._go_by_folder = proc.returncode == 0 and installed(self.plan.cwd, self.plan.top)
        if proc.returncode != 0:
            why = install_error_code(lines)
            said = f"`{display}` exited with code {proc.returncode}" + (f": {why}" if why else "")
            said += f"; {self.log_path.name} says why" if self.log_path is not None else ""
            raise DevServerError(said, self.log_tail(), quick=True, printed=self.printed())

    def _has_any_package(self) -> bool:
        return has_packages(self.plan.cwd) or (self.plan.top is not None and has_packages(self.plan.top))

    def _spawn(self) -> None:
        self._record_command(self.plan.display)
        try:
            self._proc = spawn_tree(self.plan.argv, self.plan.cwd, self._env())
        except OSError as exc:
            raise DevServerError(f"Could not run `{self.plan.display}`: {exc}") from exc
        self._reader = threading.Thread(target=self._pump, args=(self._proc.proc,), name="contexer-devserver-log", daemon=True)
        self._reader.start()

    def _pump(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            self._record(_ANSI.sub("", raw.decode("utf-8", errors="replace")).rstrip())

    def printed(self) -> str:
        """What the command that was started last has printed. A line of its own that begins like ``$ npm run dev`` is no command."""
        with self._lock:
            return "\n".join(self._printed)

    def _record_command(self, command: str) -> None:
        self._record(f"$ {command}")
        with self._lock:
            self._printed.clear()

    def _record(self, line: str) -> None:
        line = self._masker.text(line)  # an app may print a key or a password when it starts
        with self._lock:
            self._lines.append(line)
            self._printed.append(line)
            if self._log_file is not None:
                self._log_file.write(line + "\n")
                self._log_file.flush()

    def _wait_until_ready(self) -> str:
        """The address the app answers at: the port it was given, or one its log names when it moved.

        An address in the log is not proof that it is the app's. A dev server prints where its proxy
        points, and where the API or the database tool it starts beside the app listens; such an address
        answered first and was taken for the app, and the checks ran against another program. So an
        address the log names is tried only when all of this holds: the port the server was given has been
        tried alone for a while (``_OWN_PORT_ALONE``); the app is not building on that port; its line does
        not give it to something else (``_announced_ports``); and where the system can say, a process of
        the started tree is the one that listens there (``appserver/listener.py``). The run is told when
        it is used.

        What the given port says decides "building". It took the connection and has not answered, or it
        answers 5xx: the app is there and not ready, and it is waited for however long it takes. It
        answers the ready path with a 4xx outside the ready set (404, 405): whatever listens there has
        answered, and it has no page. That is the API of a command that starts an API and a front end
        together, where the API takes ``PORT`` and the front end says in the log where it is. It can
        also be an app whose files are not in place yet, which is why it still gets the wait and is still
        asked first on every round. An app on the given port whose only page is somewhere else has to say
        so with ``[app] ready_path``: without that its 404 cannot be told from an API's.

        An app that was ready before (``self.url``) and is started again on changed files is not waited for
        that long when the given port answers a server error and nothing else for ``_ERROR_IS_AN_ANSWER``: it
        runs, and the change broke the page that is asked for. 502, 503 and 504 are not such an error: they
        say that the app is not there yet, and it is waited for. A first start keeps the rule above.
        """
        started = time.monotonic()
        deadline = started + self.plan.ready_timeout
        alone_until = started + min(_OWN_PORT_ALONE, self.plan.ready_timeout / 2)
        path = self.plan.ready_path if self.plan.ready_path.startswith("/") else f"/{self.plan.ready_path}"
        was_here = self.url if self.url is not None and httpx.URL(self.url).port == self.plan.port else None
        error_is_an_answer = min(_ERROR_IS_AN_ANSWER, self.plan.ready_timeout / 2)
        errors_since: float | None = None
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            while time.monotonic() < deadline:
                leave_if_stopping()
                proc = self._proc
                code = proc.poll() if proc is not None else "?"
                if code is not None:
                    if self._reader is not None:
                        self._reader.join(timeout=2)  # let the last log lines land
                    raise DevServerError(
                        f"`{self.plan.display}` exited with code {code} before it was ready",
                        self.log_tail(),
                        quick=True,
                        taken=self._says_its_port_is_taken(),
                        printed=self.printed(),
                    )
                base, port_says = self._answering(client, self.plan.port, path)
                if base is not None:
                    return self._settled(client, base, path)
                # Started again: it is looked for where it was found, which `start` saw free, once the given port says
                # what it said then (an API that takes that port is up again too).
                if self._found is not None and port_says == self._found[1] and self._ours(self._found[0]) is not False:
                    base, _ = self._answering(client, self._found[0], path)
                    if base is not None:
                        return self._settled(client, base, path)
                now = time.monotonic()
                errors_since = (errors_since or now) if port_says == _ERROR else None
                if was_here is not None and errors_since is not None and now - errors_since >= error_is_an_answer and self._ours(self.plan.port) is not False:
                    self.on_status(
                        f"`{self.plan.display}` answers {path} with a server error since it was restarted, and it was ready before: "
                        "it counts as running, and the checks say what is wrong"
                    )
                    return was_here
                # Another program can take the port in the moment after it was seen free: then it is not the app's.
                if now >= alone_until and (port_says not in (_BUILDING, _ERROR) or self._ours(self.plan.port) is False):
                    moved = self._moved(client, path, last_resort=port_says == _CLOSED)
                    if moved is not None:
                        self._found = (httpx.URL(moved).port or self.plan.port, port_says)
                        return moved
                time.sleep(0.5)
        raise DevServerError(
            f"`{self.plan.display}` did not answer on port {self.plan.port} within {self.plan.ready_timeout:.0f}s"
            + (f" ({self.plan.port_hint})" if self.plan.port_hint else ""),
            self.log_tail(),
            printed=self.printed(),
        )

    def _wait_for_the_others(self, app: int | None) -> None:
        """Wait until the ports the command had open before this restart, beside the ``app``'s, are open again (#382).

        One command can start a front end and an API. The page answers first, and a check that began then failed on a right
        app. Where the system does not say which ports are the command's (macOS), there are none to wait for.
        """
        until = time.monotonic() + min(max(_OTHERS_WITHIN, self._took), self.plan.ready_timeout)
        closed = sorted(self._had_open - {app, self.plan.port})
        while closed := [port for port in closed if not port_in_use(port) or self._ours(port) is False]:
            leave_if_stopping()
            if not self.is_alive():
                return  # the next use of the app says so
            if time.monotonic() >= until:
                if self.same_files:  # not a change that a repair may undo: it is gone, or comes too late each time
                    self._had_open -= set(closed)
                named = f"port{'s' if len(closed) > 1 else ''} {', '.join(map(str, closed))}"
                self.on_status(f"`{self.plan.display}` had {named} open before the restart and has not now: the checks start without it")
                return
            time.sleep(0.25)

    def _says_its_port_is_taken(self) -> bool:
        """Whether the log of this start says that the port it was given is in use. Not when it names another port: the app
        opened that one by itself, and it would be in use again."""
        lines = [line for line in self.printed().splitlines() if _IN_USE.search(line)]
        # All lines together: node says `code: 'EADDRINUSE'` on a line of its own, after the one that names the port.
        named = {port for line in lines for port in _NAMED_PORT.findall(line)}
        return bool(lines) and (not named or str(self.plan.port) in named)

    def _answering(self, client: httpx.Client, port: int, path: str) -> tuple[str | None, str]:
        """The address on ``port`` that answers as ready, if one does, and else what the port says.

        ``_CLOSED``: nothing takes a connection. ``_BUILDING``: it took one and has not answered, or it
        answers 502, 503 or 504. ``_ERROR``: it answers another 5xx, as an app that is still building may.
        ``_NO_PAGE``: it answers, and not with a page (a 4xx outside the ready set). When the names of this
        machine differ, building wins, then the error: those are the answers that wait.
        """
        says = _CLOSED
        for base in self._bases(port):
            try:
                response = client.get(base.rstrip("/") + path)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
            except httpx.HTTPError:
                says = _BUILDING  # it took the connection and has no answer yet
                continue
            if response.status_code in _READY_STATUSES:
                return base, _BUILDING
            if response.status_code in _NOT_YET_STATUSES:
                says = _BUILDING
            elif response.status_code >= 500:
                says = _ERROR if says != _BUILDING else says
            elif says == _CLOSED:
                says = _NO_PAGE
        return None, says

    def _moved(self, client: httpx.Client, path: str, last_resort: bool = False) -> str | None:
        """The address of an app that is not on the port its command was given, when the log names one that answers.

        ``last_resort``: nothing listens on the given port. If the log then names no address that may be the
        app's, the ones a server gave itself as an API or a backend are tried: a server that ignores ``PORT``
        and says only "Backend running on ..." is the app, and was not found at all. Such an address is
        used when a process of the started tree listens there, or when the system cannot say who does, and
        the run is told which of the two it was.
        """
        ports, set_aside = self._announced()
        not_here = f"`{self.plan.display}` does not serve the app on port {self.plan.port}, the port it was given. "
        for port in ports:
            if self._ours(port) is False:
                continue  # another program listens there
            base, _ = self._answering(client, port, path)
            if base is not None:
                url = self._settled(client, base, path)
                self.on_status(not_here + f"Its log names {url} and the app answers there, so the run uses that address")
                return url
        for port in set_aside if last_resort and not ports else []:
            ours = self._ours(port)
            if ours is False:
                continue
            base, _ = self._answering(client, port, path)
            if base is not None:
                url = self._settled(client, base, path)
                whose = (
                    "a process it started listens there"
                    if ours
                    else "this system cannot say which program listens there (pass --url if it is not the app)"
                )
                self.on_status(
                    not_here + f"The only address its log names is {url}, on a line that calls it an API or a backend: "
                    f"it answers and {whose}, so the run uses that address"
                )
                return url
        return None

    def _announced_ports(self) -> list[int]:
        """The ports of this machine the log names, other than the given one, that may be the app's."""
        return self._announced()[0]

    def _announced(self) -> tuple[list[int], list[int]]:
        """The ports the log names that may be the app's, and the ones set aside as a last resort.

        Read from the words between the address before it on the line (or the start of the line) and the
        address itself. Left out of both: an address those words give to something else (``_NOT_THE_APP``).
        Set aside: one a server gives itself under a name an app rarely has (``_AN_API``), unless
        another line names it plainly.
        """
        ports: list[int] = []
        set_aside: list[int] = []
        for line in self.printed().splitlines()[-200:]:
            label_from = 0
            for match in _ANNOUNCED_URL.finditer(line):
                label, label_from = line[label_from : match.start()], match.end()
                port = int(match.group(1))
                if port == self.plan.port or _NOT_THE_APP.search(label):
                    continue
                into = set_aside if _AN_API.search(label) else ports
                if port not in into:
                    into.append(port)
        return ports, [port for port in set_aside if port not in ports]

    def _ours(self, port: int) -> bool | None:
        """Whether a process this server started listens on ``port``; ``None`` when that cannot be told."""
        return listener_in_tree(port, self._proc) if self._proc is not None else None

    def _settled(self, client: httpx.Client, base: str, path: str) -> str:
        """The address a run uses: the project's own name for the app whenever the app answers there.

        The first request can time out while the app compiles and the other name answer next. Taking
        whichever answered first gave one project two addresses on two runs, and an app that lets
        people sign in from one address only then signed in on one run and not on the next.
        """
        port = httpx.URL(base).port
        wanted = f"http://{self.plan.host}:{port}/"
        if base != wanted:
            try:
                if client.get(wanted.rstrip("/") + path).status_code in _READY_STATUSES:
                    return wanted
            except httpx.HTTPError:
                pass
        return base

    def _bases(self, port: int) -> list[str]:
        """``port`` under each name of this machine, the project's own name for the app first."""
        names = [self.plan.host, *(name for name in ("127.0.0.1", "localhost") if name != self.plan.host)]
        return [f"http://{name}:{port}/" for name in names]

    def _env(self) -> dict[str, str]:
        # Dev tooling behaves differently when it thinks an agent is driving it (Next.js stops to show
        # an upgrade notice); the app is started the way the person's own terminal would start it.
        # No repository token either: this runs code the coding agent may have just written.
        env = child_env(self.plan.env)
        env.setdefault("FORCE_COLOR", "0")
        env.setdefault("CI", "1")  # no interactive prompts from dev tooling
        env.setdefault("PYTHONUNBUFFERED", "1")  # what Python prints into a pipe waits else, its address too
        return env
