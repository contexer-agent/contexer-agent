"""The other processes an app needs while it runs: ``[[app.services]]`` in ``contexer.toml`` (#264).

An app whose API routes proxy to a worker took one start command, so the worker was started by hand before
every run; a run without it failed with errors that looked like bugs in the app. A service is started here,
before the app, and stopped after it, on every way out of ``app.py: open_app``: the end of the command, an app
that did not start, an error, Ctrl+C.

Each service is a process tree of its own, started and ended as the dev server's is (``procutil.spawn_tree``:
a kill-on-close job object on Windows, a session of its own and the watcher on POSIX). What it prints is
masked line by line as it is recorded, as ``devserver.py`` does, and kept in ``service-<name>.log`` beside
``server.log``.

Ready means the port takes a connection, or ``ready_url`` answers as the app's ready path must (a 2xx, 3xx or
400-403). A service that exits, or is not ready in time, is an error that names it: nothing is started after it.

A service can outlive its command: ending `docker compose up db` ends the client, and the container keeps the port.
When that is found at a restart, the run goes on with what is there and says so (:class:`StartedServices`). Nothing
is ever ended by its port. The same goes for one whose process does not end when it is stopped (#391).
"""

from __future__ import annotations

import collections
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

import httpx

from contexer.addresses import without_credentials
from contexer.appserver.detect import shell_argv
from contexer.appserver.devserver import port_in_use, port_taken, still_held
from contexer.config.project import ServiceSettings
from contexer.crew.transcript import Masker
from contexer.procutil import ProcessTree, child_env, leave_if_stopping, spawn_tree

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_READY_STATUSES = set(range(200, 400)) | {400, 401, 402, 403}
_LOG_LINES = 200
SECTION = "[[app.services]]"


def service_log_name(name: str) -> str:
    """The file in the run folder that holds what the service ``name`` printed."""
    return f"service-{name}.log"


class ServiceError(Exception):
    """A service did not start or did not get ready. ``service`` is its name; ``log_tail`` what it printed, masked;
    ``quick`` and ``printed`` as in ``DevServerError``: it ended, or its port was held, and no wait ran out."""

    def __init__(self, message: str, service: str, log_tail: str = "", quick: bool = False, printed: str = "") -> None:
        super().__init__(message)
        self.service = service
        self.log_tail = log_tail
        self.printed = printed
        self.quick = quick


@dataclass
class StartedServices:
    """What one run knows of the services it started, by name. The run holds it: it opens the app again when the first
    start failed, and what the first one left on a port is then still the run's own and no stranger's program."""

    ready: dict[str, int] = field(default_factory=dict)  # the port of each that got ready in this run
    kept: set[str] = field(default_factory=set)  # those that outlived a stop and are used as they are
    not_ended: set[str] = field(default_factory=set)  # those whose own process did not end at the last stop

    def left_running(self) -> list[str]:
        """What still answers once the run has stopped its services, a sentence each. Told once: the next run is refused the port."""
        ready, self.ready = self.ready, {}
        outlived = "its command was stopped, and what that started goes on without it, as a container does. Contexer ends no program by its port"
        return [
            f"The service \"{name}\" still runs on port {port}: {'it could not be stopped' if name in self.not_ended else outlived}. "
            "Stop it yourself, or the next run is refused the port."
            for name, port in ready.items()
            # Asked while the run ends: Ctrl+C must not cut it short, and what was kept has nothing left to wait for.
            if (port_taken(port) if name in self.kept else still_held(port, while_waiting=lambda: None))
        ]


def service_folder(project: Path, settings: ServiceSettings) -> Path:
    """The folder the service is started in, or :class:`ServiceError`: it is inside the project, links followed."""
    root = project.resolve()
    if settings.cwd is None:
        return root
    try:
        folder = (root / settings.cwd).resolve()
    except (OSError, ValueError) as exc:
        raise ServiceError(f"The service \"{settings.name}\" ({SECTION}) has a cwd that cannot be read: {settings.cwd}", settings.name) from exc
    if not folder.is_relative_to(root):
        raise ServiceError(
            f"The service \"{settings.name}\" ({SECTION}) has a cwd that resolves outside the project "
            f"({settings.cwd} is a link that points out of it), so it was not started.",
            settings.name,
        )
    if not folder.is_dir():
        raise ServiceError(
            f"The service \"{settings.name}\" ({SECTION}) has cwd = \"{settings.cwd}\", and the project has no such folder.",
            settings.name,
        )
    return folder


def service_command(settings: ServiceSettings) -> str:
    """The command as it is run: ``{port}`` is the service's ``port``."""
    return settings.start.replace("{port}", str(settings.port)) if settings.port is not None else settings.start


def describe_service(settings: ServiceSettings) -> str:
    """One service in a line, for ``contexer doctor``: its name, its command, where it runs and what says it is ready."""
    where = f" in {settings.cwd}/" if settings.cwd else ""
    ready = without_credentials(settings.ready_url or "") or f"port {settings.port}"
    return f"{settings.name}: `{service_command(settings)}`{where}, ready at {ready} within {settings.ready_timeout:.0f}s"


class Service:
    """One service: its process tree, its masked log, and the wait until it is ready."""

    def __init__(
        self,
        project: Path,
        settings: ServiceSettings,
        log_path: Path | None = None,
        on_status: Callable[[str], None] | None = None,
        secrets: Sequence[str] = (),
        started: StartedServices | None = None,
        given: Mapping[str, str] | None = None,
    ) -> None:
        self.project = project
        self.given = dict(given or {})
        self.settings = settings
        self.started = started if started is not None else StartedServices()
        self.name = settings.name
        self.display = service_command(settings)
        self.log_path = log_path
        self.on_status = on_status or (lambda _msg: None)
        self._masker = Masker(secrets)
        self._proc: ProcessTree | None = None
        self._lines: collections.deque[str] = collections.deque(maxlen=_LOG_LINES)
        self._printed: collections.deque[str] = collections.deque(maxlen=_LOG_LINES)  # since it was started last
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._log_file: IO[str] | None = None

    def start(self) -> None:
        """Start the service and wait until it is ready; :class:`ServiceError` names it when it is not."""
        folder = service_folder(self.project, self.settings)
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115 - closed in stop()
        port = self._port()
        if self.is_kept() or (port is not None and still_held(port)):
            # Something already there would be taken for the service: a worker started by hand, used by this run and
            # gone for the next. Not so when this run had the service ready before: it is what its command left.
            if self.name not in self.started.ready:
                raise ServiceError(
                    f"The service \"{self.name}\" ({SECTION}) cannot start: port {port} is already in use. Stop what is "
                    "running on it (the same service, started by hand or left by an earlier run?) and run again.",
                    self.name,
                    quick=True,
                )
            if self.name in self.started.not_ended:  # by an earlier opening of the app in this run
                self.go_on_as_it_is()
                return
            self._keep(f"goes on without its command: that has ended, and port {port} still answers, as with a container")
            self._wait_until_ready()
            return
        self.started.kept.discard(self.name)
        self.started.not_ended.discard(self.name)
        self.on_status(f"Starting the service \"{self.name}\" (`{self.display}`)")
        self._record(f"$ {self.display}")
        with self._lock:
            self._printed.clear()
        env = child_env({**self.given, **({"PORT": str(self.settings.port)} if self.settings.port is not None else {}), **self.settings.env})
        env.setdefault("FORCE_COLOR", "0")
        env.setdefault("CI", "1")  # no interactive prompts from dev tooling
        try:
            self._proc = spawn_tree(shell_argv(self.display), folder, env)
        except OSError as exc:
            raise ServiceError(f"The service \"{self.name}\" ({SECTION}) could not be run (`{self.display}`): {exc}", self.name) from exc
        self._reader = threading.Thread(target=self._pump, args=(self._proc,), name=f"contexer-service-{self.name}", daemon=True)
        self._reader.start()
        self._wait_until_ready()
        if port is not None:
            self.started.ready[self.name] = port

    def go_on_as_it_is(self) -> None:
        """Use the process that did not end when it was stopped, if it still answers, and say so: it has the old code (#391)."""
        self._keep("could not be stopped, so it was not started again")
        self._wait_until_ready()

    def _keep(self, why: str) -> None:
        if self.name not in self.started.kept:
            self.started.kept.add(self.name)
            self.on_status(f"The service \"{self.name}\" {why}. Contexer keeps using it as it is. It may run code from before the change.")

    def stop(self) -> None:
        """End the whole tree; safe to call more than once."""
        if self._proc is not None:
            self._proc.kill()
            if self.name in self.started.not_ended:  # it ended this time, so the next start is a new one
                self.started.not_ended.discard(self.name)
                self.started.kept.discard(self.name)
        if self._reader is not None:
            self._reader.join(timeout=5)
            self._reader = None
        self._proc = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None

    def is_alive(self) -> bool:
        """Whether its command runs: what ``stop`` ends."""
        return self._proc is not None and self._proc.poll() is None

    def is_kept(self) -> bool:
        """Whether it outlived a stop, is used as it is, and still answers."""
        port = self._port()
        return self.name in self.started.kept and port is not None and port_taken(port)

    def log_tail(self, lines: int = 40) -> str:
        with self._lock:
            return "\n".join(list(self._lines)[-lines:])

    def printed(self) -> str:
        """What it has printed since it was started last."""
        with self._lock:
            return "\n".join(self._printed)

    def _port(self) -> int | None:
        """The port that must be free before the service starts: its own, or the one ``ready_url`` names."""
        if self.settings.port is not None:
            return self.settings.port
        address = urlsplit(self.settings.ready_url or "")
        try:
            return address.port or (443 if address.scheme == "https" else 80)
        except ValueError:
            return None

    def _pump(self, tree: ProcessTree) -> None:
        assert tree.proc.stdout is not None
        for raw in iter(tree.proc.stdout.readline, b""):
            self._record(_ANSI.sub("", raw.decode("utf-8", errors="replace")).rstrip())

    def _record(self, line: str) -> None:
        line = self._masker.text(line)  # a service may print a key or a password when it starts
        with self._lock:
            self._lines.append(line)
            self._printed.append(line)
            if self._log_file is not None:
                self._log_file.write(line + "\n")
                self._log_file.flush()

    def _ready(self, client: httpx.Client) -> bool:
        if self.settings.ready_url is None:
            return self.settings.port is not None and port_in_use(self.settings.port)
        try:
            return client.get(self.settings.ready_url).status_code in _READY_STATUSES
        except httpx.HTTPError:
            return False

    def _wait_until_ready(self) -> None:
        deadline = time.monotonic() + self.settings.ready_timeout
        where = without_credentials(self.settings.ready_url or "") or f"port {self.settings.port}"
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            while True:
                leave_if_stopping()
                code = self._proc.poll() if self._proc is not None else None
                if code is not None:
                    if self._reader is not None:
                        self._reader.join(timeout=2)  # let the last log lines land
                    raise ServiceError(
                        f"The service \"{self.name}\" ({SECTION}) exited with code {code} before it was ready (`{self.display}`).",
                        self.name,
                        self.log_tail(),
                        quick=True,
                        printed=self.printed(),
                    )
                if self._ready(client):
                    return
                if time.monotonic() >= deadline:
                    what = f"`{self.display}`" if self._proc is not None else f"what `{self.display}` left running"
                    raise ServiceError(
                        f"The service \"{self.name}\" ({SECTION}) did not get ready: {what} did not answer at "
                        f"{where} within {self.settings.ready_timeout:.0f}s.",
                        self.name,
                        self.log_tail(),
                        printed=self.printed(),
                    )
                time.sleep(0.25)


class Services:
    """The services of one project, in the order written. Stopped in reverse, the last started first."""

    def __init__(self, services: list[Service]) -> None:
        self.services = services

    def start(self, go_on: bool = False) -> ServiceError | None:
        """Start each that does not run, and wait for it. When one fails, all are stopped and the error names it.

        ``go_on``: then the others are started all the same, and the first error is given back. An install may need a
        service that runs (a migration and its database) beside one that needs the install (a worker), in any order (#360).
        """
        first: ServiceError | None = None
        try:
            for service in self.services:
                if not service.is_alive():
                    service.stop()  # what is left of one that ended
                    begin = service.start
                elif service.name in service.started.not_ended and not go_on:
                    begin = service.go_on_as_it_is
                else:
                    continue
                try:
                    begin()
                except ServiceError as exc:
                    if not go_on:
                        raise
                    service.stop()
                    first = first or exc
        except BaseException:  # Ctrl+C during a wait included
            self.stop()
            raise
        return first

    def stop(self) -> None:
        """End them all. One that cannot be ended must not leave the others running; it is noted, as it is not started again."""
        for service in reversed(self.services):
            try:
                service.stop()
            except Exception:
                if service.is_alive():
                    service.started.not_ended.add(service.name)

    def kept(self) -> list[str]:
        """Those that outlived a stop and are used as they are, by name."""
        return [service.name for service in self.services if service.name in service.started.kept]

    def is_alive(self) -> bool:
        """Whether the command of one of them runs."""
        return any(service.is_alive() for service in self.services)

    def ensure_running(self) -> None:
        """Start again a service that ended since (its own crash, or a coding turn that ended it)."""
        for service in self.services:
            if not service.is_alive() and not service.is_kept():
                service.on_status(f"The service \"{service.name}\" is not running; restarting it")
                service.stop()
                service.start()


def services_of(
    project: Path,
    settings: Sequence[ServiceSettings],
    *,
    log_dir: Path | None = None,
    on_status: Callable[[str], None] | None = None,
    secrets: Sequence[str] = (),
    started: StartedServices | None = None,
    given: Mapping[str, str] | None = None,
) -> Services:
    """The services ``settings`` name, not started yet.

    ``started`` is what the caller's run knows of services it started before, and is told of these. ``given``: what the
    project gives each of them, under its own ``env`` (``[app] pass_env``).
    """
    return Services(
        [
            Service(project, each, log_dir / service_log_name(each.name) if log_dir is not None else None, on_status, secrets, started, given)
            for each in settings
        ]
    )
