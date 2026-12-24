"""The other processes an app needs while it runs: ``[[app.services]]`` in ``contexer.toml`` (#264).

An app whose API routes proxy to a worker took one start command, so the worker was started by hand before
every run; a run without it failed with errors that looked like bugs in the app. A service is started here,
before the app, and stopped after it, on every way out of :func:`running_services`: the end of the command,
an app that did not start, an error, Ctrl+C.

Each service is a process tree of its own, started and ended as the dev server's is (``procutil.spawn_tree``:
a kill-on-close job object on Windows, a session of its own and the watcher on POSIX). What it prints is
masked line by line as it is recorded, as ``devserver.py`` does, and kept in ``service-<name>.log`` beside
``server.log``.

Ready means the port takes a connection, or ``ready_url`` answers as the app's ready path must (a 2xx, 3xx or
400-403). A service that exits, or is not ready in time, is an error that names it: nothing is started after it.
"""

from __future__ import annotations

import collections
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

import httpx

from contexer.addresses import without_credentials
from contexer.appserver.detect import shell_argv
from contexer.appserver.devserver import port_in_use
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
    ``quick`` as in ``DevServerError``: it ended, or its port was held, and no wait ran out."""

    def __init__(self, message: str, service: str, log_tail: str = "", quick: bool = False) -> None:
        super().__init__(message)
        self.service = service
        self.log_tail = log_tail
        self.quick = quick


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
    ) -> None:
        self.project = project
        self.settings = settings
        self.name = settings.name
        self.display = service_command(settings)
        self.log_path = log_path
        self.on_status = on_status or (lambda _msg: None)
        self._masker = Masker(secrets)
        self._proc: ProcessTree | None = None
        self._lines: collections.deque[str] = collections.deque(maxlen=_LOG_LINES)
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
        # Something already there would be taken for the service: a worker started by hand, used by this run
        # and gone for the next.
        deadline = time.monotonic() + 5  # a service just stopped may hold the port for a moment
        while port is not None and port_in_use(port):
            leave_if_stopping()
            if time.monotonic() > deadline:
                raise ServiceError(
                    f"The service \"{self.name}\" ({SECTION}) cannot start: port {port} is already in use. "
                    "Stop what is running on it (the same service, started by hand?) and run again.",
                    self.name,
                    quick=True,
                )
            time.sleep(0.25)
        self.on_status(f"Starting the service \"{self.name}\" (`{self.display}`)")
        self._record(f"$ {self.display}")
        env = child_env({**({"PORT": str(self.settings.port)} if self.settings.port is not None else {}), **self.settings.env})
        env.setdefault("FORCE_COLOR", "0")
        env.setdefault("CI", "1")  # no interactive prompts from dev tooling
        try:
            self._proc = spawn_tree(shell_argv(self.display), folder, env)
        except OSError as exc:
            raise ServiceError(f"The service \"{self.name}\" ({SECTION}) could not be run (`{self.display}`): {exc}", self.name) from exc
        self._reader = threading.Thread(target=self._pump, args=(self._proc,), name=f"contexer-service-{self.name}", daemon=True)
        self._reader.start()
        self._wait_until_ready()

    def stop(self) -> None:
        """End the whole tree; safe to call more than once."""
        if self._proc is not None:
            self._proc.kill()
        if self._reader is not None:
            self._reader.join(timeout=5)
            self._reader = None
        self._proc = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def log_tail(self, lines: int = 40) -> str:
        with self._lock:
            return "\n".join(list(self._lines)[-lines:])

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
                    )
                if self._ready(client):
                    return
                if time.monotonic() >= deadline:
                    raise ServiceError(
                        f"The service \"{self.name}\" ({SECTION}) did not get ready: `{self.display}` did not answer at "
                        f"{where} within {self.settings.ready_timeout:.0f}s.",
                        self.name,
                        self.log_tail(),
                    )
                time.sleep(0.25)


class Services:
    """The services of one project, in the order written. Stopped in reverse, the last started first."""

    def __init__(self, services: list[Service]) -> None:
        self.services = services

    def start(self) -> None:
        """Start each and wait for it; when one fails, the ones before it are stopped and the error names it."""
        try:
            for service in self.services:
                service.start()
        except BaseException:  # Ctrl+C during a wait included
            self.stop()
            raise

    def stop(self) -> None:
        for service in reversed(self.services):
            try:
                service.stop()
            except Exception:  # one that cannot be ended must not leave the others running
                continue

    def is_alive(self) -> bool:
        """Whether one of them runs."""
        return any(service.is_alive() for service in self.services)

    def ensure_running(self) -> None:
        """Start again a service that ended since (its own crash, or a coding turn that ended it)."""
        for service in self.services:
            if not service.is_alive():
                service.on_status(f"The service \"{service.name}\" is not running; restarting it")
                service.stop()
                service.start()


@contextmanager
def running_services(
    project: Path,
    settings: Sequence[ServiceSettings],
    *,
    log_dir: Path | None = None,
    on_status: Callable[[str], None] | None = None,
    secrets: Sequence[str] = (),
) -> Iterator[Services]:
    """Start ``settings`` in order and yield them running; all are stopped on every way out."""
    services = Services(
        [
            Service(project, each, log_dir / service_log_name(each.name) if log_dir is not None else None, on_status, secrets)
            for each in settings
        ]
    )
    try:
        services.start()
        yield services
    finally:
        services.stop()
