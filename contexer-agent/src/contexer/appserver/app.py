"""Resolve and run the target application for the duration of a verification."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from contexer.addresses import without_credentials
from contexer.appserver.detect import StartPlanError, plan_start
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.appserver.services import ServiceError, Services, running_services
from contexer.browser.tools import sign_in_secrets
from contexer.config.project import AppSettings, ProjectConfigError, load_project_config
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.inspector import RepositoryContext, RepositoryInspector

AppKind = Literal["external", "static", "dev"]


class AppStartError(Exception):
    """The application could not be started or reached."""

    def __init__(self, message: str, log_tail: str = "") -> None:
        super().__init__(message)
        self.log_tail = log_tail


class ServiceStartError(AppStartError):
    """A service the app needs (``[[app.services]]``) did not start or did not get ready; ``service`` is its name."""

    def __init__(self, message: str, log_tail: str = "", service: str = "") -> None:
        super().__init__(message, log_tail)
        self.service = service


@dataclass
class RunningApp:
    url: str = field(repr=False)  # what a page is opened at, with the user name and password a person gave in it
    kind: AppKind
    repo_context: RepositoryContext | None = None
    log_tail: Callable[[], str] = field(default=lambda: "")
    command: str = ""
    server: DevServer | None = None
    # The `[[app.services]]` Contexer started for this app; None when it started none.
    services: Services | None = None

    @property
    def shown_url(self) -> str:
        """The address for a screen, a file or a prompt: without a user name and password."""
        return without_credentials(self.url)

    def ensure_running(self) -> str:
        """Bring a crashed dev server back, and a service that ended; other kinds are left to their owner."""
        if self.services is not None:
            try:
                self.services.ensure_running()
            except ServiceError as exc:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service) from exc
        if self.server is not None:
            self.url = self.server.ensure_running()
        return self.url


@contextmanager
def open_app(
    project_dir: str | Path,
    url: str | None = None,
    *,
    repo_context: RepositoryContext | None = None,
    settings: AppSettings | None = None,
    log_path: Path | None = None,
    on_status: Callable[[str], None] | None = None,
) -> Iterator[RunningApp]:
    """Yield a running app; anything Contexer started is stopped on exit.

    Resolution order: an explicit ``url`` (the caller runs the app), a static
    site (served by Contexer), then the project's dev server.
    """
    project = Path(project_dir).resolve()
    context = repo_context or RepositoryInspector().inspect(project)

    # Read before --url is looked at: with a running app, a contexer.toml that could not be used was passed
    # over without a word, and the checks ran with no sign-in and no reset.
    try:
        app_settings = settings or load_project_config(project).app
    except ProjectConfigError as exc:
        raise AppStartError(str(exc)) from exc

    if url:
        if not _is_web_address(url.strip()):
            shown = without_credentials(url)
            hint = "" if shown == url else " A character such as / ? # @ or a space in its user name or password is written encoded (%2F, %3F, %23, %40, %20)."
            raise AppStartError(f"--url must be the address of a running app, such as http://localhost:3000; it is {shown!r}.{hint}")
        if app_settings.services and on_status is not None:
            names = ", ".join(service.name for service in app_settings.services)
            on_status(f"With --url the app is yours to run, and so is what it needs: [[app.services]] ({names}) is not started")
        yield RunningApp(url=url.strip(), kind="external", repo_context=context)
        return

    with ExitStack() as stack:
        services: Services | None = None
        if app_settings.services:
            # Before the app, and stopped after it on every way out of this block (appserver/services.py).
            try:
                services = stack.enter_context(
                    running_services(
                        project,
                        app_settings.services,
                        log_dir=log_path.parent if log_path is not None else None,
                        on_status=on_status,
                        secrets=_sign_in_secrets(project),
                    )
                )
            except ServiceError as exc:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service) from exc

        if context.is_static_site and not app_settings.start:
            with StaticAppServer(project) as static:
                yield RunningApp(
                    url=static.url, kind="static", repo_context=context, command="static file server", services=services
                )
            return

        try:
            plan = plan_start(project, app_settings)
        except StartPlanError as exc:
            raise AppStartError(str(exc)) from exc

        server = DevServer(plan, log_path=log_path, on_status=on_status, secrets=_sign_in_secrets(project))
        try:
            try:
                ready_url = server.start()
            except DevServerError as exc:
                raise AppStartError(str(exc), exc.log_tail) from exc
            yield RunningApp(
                url=ready_url,
                kind="dev",
                repo_context=context,
                log_tail=server.log_tail,
                command=plan.display,
                server=server,
                services=services,
            )
        finally:
            server.stop()


def _is_web_address(url: str) -> bool:
    """Whether ``url`` is an http address that this code and a browser read alike. A password with a ``/`` typed as
    it is ends the host for both: the page would not load, and what is left of it would be shown as a path."""
    try:
        address = urlsplit(url)
        _ = address.port  # raises for one that is no number
    except ValueError:
        return False
    return address.scheme in ("http", "https") and bool(address.hostname) and not re.search(r"[\s\\\"<>`]", address.netloc)


def _sign_in_secrets(project: Path) -> list[str]:
    """What the project's ``[auth]`` sign-in types as a password or a code: an app may print it when it starts."""
    try:
        return sign_in_secrets(load_project_config(project).auth)
    except ProjectConfigError:
        return []
