"""Resolve and run the target application for the duration of a verification."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from contexer.appserver.detect import StartPlanError, plan_start
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.appserver.services import ServiceError, Services, services_of
from contexer.browser.tools import sign_in_secrets
from contexer.config.project import AppSettings, ProjectConfigError, load_project_config
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.inspector import RepositoryContext, RepositoryInspector

AppKind = Literal["external", "static", "dev"]


class AppStartError(Exception):
    """The application could not be started or reached. ``quick``: as in ``DevServerError``. ``installed``: no install
    is due any more, so what failed came after it."""

    installed = False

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
    url: str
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

    @property
    def restartable(self) -> bool:
        """Whether Contexer started a process for this app. An app at ``--url`` and a static site alone have none."""
        return self.server is not None or self.services is not None

    def restart(self) -> str:
        """Start all that Contexer starts, for the first time or again: the services before the app, after an install
        when one is due.

        A worker behind the app runs old code as the app's own server does, so one is not restarted without the
        other. It may run from the app's ``node_modules`` too, and a running process can hold the files an install
        replaces, so everything is stopped before the install and nothing starts until it is done. An install that
        ends with an error is made once more when the services run: its scripts may need one (a ``postinstall``
        that migrates the database). Raises what a start raises, and ``files_changed`` is then set: a service may
        be back and the app not.
        """
        self.files_changed = True
        if self.server is not None and (self.services is not None or self.needs_install):
            self.server.stop()
        if self.services is not None:
            self.services.stop()
        again = False
        if self.server is not None and (self.needs_install or (self.services is not None and self.server.install_due())):
            try:
                self.server.install()
                self.needs_install = False
            except DevServerError as exc:
                if self.services is None or not exc.quick:
                    raise
                again = True
                self.server.on_status(f"The install failed ({exc}); it is made again once the services run, in case it needs one of them")
        if self.services is not None:
            try:
                self.services.start()
            except ServiceError as exc:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick) from exc
        if self.server is not None:
            if again:
                try:
                    self.server.install()
                except DevServerError as exc:
                    exc.quick = False  # that was the second try
                    raise
                self.needs_install = False
            self.url = self.server.restart()
        self.files_changed = False
        return self.url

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
    needs_install: bool = False,
) -> Iterator[RunningApp]:
    """Yield a running app; anything Contexer started is stopped on exit. ``needs_install``: a dependency changed, so
    install though ``node_modules`` is there.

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
        address = urlsplit(url.strip())
        if address.scheme not in ("http", "https") or not address.netloc:
            raise AppStartError(f"--url must be the address of a running app, such as http://localhost:3000; it is {url!r}.")
        if app_settings.services and on_status is not None:
            names = ", ".join(service.name for service in app_settings.services)
            on_status(f"With --url the app is yours to run, and so is what it needs: [[app.services]] ({names}) is not started")
        yield RunningApp(url=url.strip(), kind="external", repo_context=context)
        return

    with ExitStack() as stack:
        static = context.is_static_site and not app_settings.start
        app = RunningApp(url="", kind="static" if static else "dev", repo_context=context, needs_install=needs_install)
        if app_settings.services:
            app.services = services_of(
                project,
                app_settings.services,
                log_dir=log_path.parent if log_path is not None else None,
                on_status=on_status,
                secrets=_sign_in_secrets(project),
            )
            stack.callback(app.services.stop)  # after the app, on every way out of this block
        no_plan: StartPlanError | None = None
        if static:
            app.command = "static file server"
        else:
            try:
                plan = plan_start(project, app_settings)
            except StartPlanError as exc:
                no_plan = exc  # raised when the services run: one that does not start is said first (#264)
            else:
                app.server = DevServer(plan, log_path=log_path, on_status=on_status, secrets=_sign_in_secrets(project))
                stack.callback(app.server.stop)
                app.log_tail, app.command = app.server.log_tail, plan.display
        try:
            app.restart()
        except DevServerError as exc:
            failed = AppStartError(str(exc), exc.log_tail, exc.quick)
            failed.installed = not app.needs_install
            raise failed from exc
        except ServiceStartError as exc:
            exc.installed = not app.needs_install
            raise
        if no_plan is not None:
            raise AppStartError(str(no_plan)) from no_plan
        if static:
            app.url = stack.enter_context(StaticAppServer(project)).url
        yield app


def _sign_in_secrets(project: Path) -> list[str]:
    """What the project's ``[auth]`` sign-in types as a password or a code: an app may print it when it starts."""
    try:
        return sign_in_secrets(load_project_config(project).auth)
    except ProjectConfigError:
        return []
