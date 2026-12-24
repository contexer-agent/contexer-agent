"""Resolve and run the target application for the duration of a verification."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from contexer.addresses import without_credentials
from contexer.appserver.detect import StartPlanError, plan_start
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.appserver.services import ServiceError, Services, StartedServices, running_services
from contexer.browser.tools import sign_in_secrets
from contexer.config.project import AppSettings, ProjectConfigError, load_project_config
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.inspector import RepositoryContext, RepositoryInspector

AppKind = Literal["external", "static", "dev"]


class AppStartError(Exception):
    """The application could not be started or reached. ``quick``: as in ``DevServerError``."""

    def __init__(self, message: str, log_tail: str = "", quick: bool = False) -> None:
        super().__init__(message)
        self.log_tail = log_tail
        self.quick = quick


class ServiceStartError(AppStartError):
    """A service the app needs (``[[app.services]]``) did not start or did not get ready; ``service`` is its name."""

    def __init__(self, message: str, log_tail: str = "", service: str = "", quick: bool = False) -> None:
        super().__init__(message, log_tail, quick)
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
    # Files of the project changed while what Contexer started was running, and it was not started again since: what
    # the app answers may be the state of an old process and not the code (#341). The run sets it. A start that did
    # not work sets it too: a process that runs and answers nothing looks alive, and has to be started again.
    files_changed: bool = False
    # A dependency file changed and what it asks for is not installed yet. The run sets it; only an install that
    # worked clears it, so one that failed is made again by the next attempt, whatever its turn changed.
    needs_install: bool = False
    # Why the last restart did not work; '' when it did, or when there was none.
    problem: str = ""

    @property
    def kept_services(self) -> list[str]:
        """The services that outlived their command and run as they were before the last restart, by name."""
        return self.services.kept() if self.services is not None else []

    @property
    def restartable(self) -> bool:
        """Whether Contexer started a process for this app. An app at ``--url`` and a static site alone have none."""
        return self.server is not None or self.services is not None

    def restart(self) -> str:
        """Start again all that Contexer started, the services before the app, after an install when one is due.

        A worker behind the app runs old code as the app's own server does, so one is not restarted without the
        other, and it may need the new package too: it starts again after the install. Until then the services run,
        because a script of the install may need one (a ``postinstall`` that migrates the database). A running
        process can also hold a file the install replaces, so after an install that ended with an error the next one
        is made the other way round: without the services, then beside them again. Raises what a start raises, and
        ``files_changed`` is then set: a service may be back and the app not.
        """
        self.files_changed = True
        try:
            self._start_again()
        except (AppStartError, DevServerError) as exc:
            self.problem = str(exc)
            raise
        self.files_changed, self.problem = False, ""
        return self.url

    def _start_again(self) -> None:
        if self.server is not None and (self.services is not None or self.needs_install):
            self.server.stop()
        if self.server is not None and self.needs_install:
            try:
                self.server.install()
            except DevServerError as exc:
                if self.services is not None and exc.quick:
                    if self.services.is_alive():
                        self.services.stop()
                    else:
                        with suppress(ServiceError):  # it may need the packages
                            self.services.start()
                raise
            self.needs_install = False
        if self.services is not None:
            self.services.stop()
            try:
                self.services.start()
            except ServiceError as exc:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick) from exc
        if self.server is not None:
            self.url = self.server.restart()

    @property
    def shown_url(self) -> str:
        """The address for a screen, a file or a prompt: without a user name and password."""
        return without_credentials(self.url)

    def ensure_running(self) -> str:
        """Bring a crashed dev server back, and a service that ended; other kinds are left to their owner."""
        try:
            if self.services is not None:
                self.services.ensure_running()
            if self.server is not None:
                self.url = self.server.ensure_running()
        except ServiceError as exc:
            self.files_changed = True
            raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick) from exc
        except DevServerError:
            self.files_changed = True
            raise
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
    started: StartedServices | None = None,
) -> Iterator[RunningApp]:
    """Yield a running app; anything Contexer started is stopped on exit.

    Resolution order: an explicit ``url`` (the caller runs the app), a static
    site (served by Contexer), then the project's dev server. ``started``: for
    a caller that may open the app again (``services.py: StartedServices``).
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
                        started=started,
                    )
                )
            except ServiceError as exc:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick) from exc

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
                raise AppStartError(str(exc), exc.log_tail, exc.quick) from exc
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
