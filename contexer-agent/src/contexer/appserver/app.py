"""Resolve and run the target application for the duration of a verification."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from contexer.addresses import without_credentials
from contexer.appserver.detect import StartPlan, StartPlanError, plan_start
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.appserver.installs import being_made, linked_to
from contexer.appserver.services import ServiceError, Services, StartedServices, services_of
from contexer.browser.tools import sign_in_secrets
from contexer.config.project import (
    AppSettings,
    ProjectConfigError,
    load_project_config,
    overruled,
    pass_env_hint,
    then_say,
    values_from_files,
)
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.inspector import RepositoryContext, RepositoryInspector

AppKind = Literal["external", "static", "dev"]
_FILES_SERVED = "static file server"

FIX_THE_SERVICE = (
    "What the service printed is in its service-<name>.log in the run folder. Fix its start command, or its port, ready_url or "
    "ready_timeout, in contexer.toml, then run again."
)
FIX_THE_INSTALL = (
    "What the install printed is in server.log in the run folder. Run the same command in the project until it works, then run again."
)


_ALL = 400  # lines of a log: all a process keeps (devserver.py, services.py)


class AppStartError(Exception):
    """The application could not be started or reached. ``quick``: as in ``DevServerError``. ``installed``: no install
    is due any more, so what failed came after it. ``printed``: what the program that failed printed itself, for a terminal
    (``cli/lastwords.py``). ``advice``: what to write into contexer.toml, where the message says that nothing can be started."""

    installed = False

    def __init__(self, message: str, log_tail: str = "", quick: bool = False, printed: str = "", advice: str = "") -> None:
        super().__init__(message)
        self.log_tail = log_tail
        self.quick = quick
        self.printed = printed
        self.advice = advice


class ServiceStartError(AppStartError):
    """A service the app needs (``[[app.services]]``) did not start or did not get ready; ``service`` is its name, and
    ``fix`` what the person can do about it."""

    def __init__(self, message: str, log_tail: str = "", service: str = "", quick: bool = False, fix: str = "", printed: str = "") -> None:
        super().__init__(message, log_tail, quick, printed)
        self.service = service
        self.fix = fix or FIX_THE_SERVICE


@dataclass(frozen=True)
class _Source:
    """What the start of a project's app is decided from. The files are read each time: a coding agent changes them."""

    project: Path
    settings: AppSettings
    log_path: Path | None = None
    on_status: Callable[[str], None] | None = None
    # What served in it before a turn of this run changed anything, when its files were served as they are all the same
    # (``static_site.servers_in``); None when they were not served.
    were_files: Collection[str] | None = None

    def inspect(self) -> tuple[RepositoryContext, bool]:
        """The project as it is now, and whether its files are served as they are."""
        context = RepositoryInspector().inspect(self.project, self.were_files or ())
        return context, self.serves_files(context)

    def serves_files(self, context: RepositoryContext) -> bool:
        return _is_files(context, self.settings) or self.doubt(context) != ""

    def doubt(self, context: RepositoryContext) -> str:
        """What a turn added to a page that is served as before: a test, a tool, a build, a package that is on no list.

        Before a first start that is a question to the person. In a run it would fail right work on a page that still is
        what it was, and one that does need a build fails its own checks. Only what starts, serves or is asked for ends the
        attempt, and a page or a package.json that cannot be used. "" where there is no doubt, or more than one.
        """
        more = context.more_than_files
        if self.were_files is None or self.settings.start or more is None or more.kind in ("server", "broken"):
            return ""
        return more.why

    def server(self, plan: StartPlan) -> DevServer:
        return DevServer(plan, log_path=self.log_path, on_status=self.on_status, secrets=_sign_in_secrets(self.project))

    def say(self, message: str) -> None:
        if self.on_status is not None:
            self.on_status(message)


@dataclass
class RunningApp:
    url: str = field(repr=False)  # what a page is opened at, with the user name and password a person gave in it
    kind: AppKind
    repo_context: RepositoryContext | None = None
    log_tail: Callable[[], str] = field(default=lambda: "")
    command: str = ""
    server: DevServer | None = None
    # Serves the project's files, when nothing has to be started for them. Never beside a ``server``.
    site: StaticAppServer | None = None
    # How the app is started is decided from this, and again when files changed. None: a person runs the app.
    source: _Source | None = field(default=None, repr=False)
    _doubt: str = field(default="", repr=False)  # as the last look at the project found it
    _told_doubt: bool = field(default=False, repr=False)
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
    # For whoever reads what was seen on this app: it runs though its last install failed, or could not be made. ''
    # when that is not so. A result, a draft and `doctor` say it: `on_status` is heard only where a person watches.
    install_problem: str = ""
    # What the logs of this app and its services say about a variable of `.env` it was not given (`[app] pass_env`), as a
    # sentence for the person; '' when they name none. An app can start without it and show nothing.
    lacks_of_env: Callable[[], str] = field(default=lambda: "", repr=False)
    # Plans the start on another port; None when the project chose the port, and after the first start: the checks of a run and
    # what its agent was told are about one address.
    plan_again: Callable[[], StartPlan] | None = field(default=None, repr=False)
    # The error of an install that also failed the second time. The next one that ends with it is not made twice.
    _fails_anyway: str = field(default="", repr=False)

    @property
    def kept_services(self) -> list[str]:
        """The services that outlived their command and run as they were before the last restart, by name."""
        return self.services.kept() if self.services is not None else []

    def printed(self) -> str:
        """All that is kept of what the app and its services printed."""
        services = self.services.services if self.services is not None else []
        return "\n".join(process.log_tail(_ALL) for process in (self.server, *services) if process is not None)

    @property
    def restartable(self) -> bool:
        """Whether Contexer started a process for this app. An app at ``--url`` and a static site alone have none."""
        return self.server is not None or self.services is not None

    def is_stale(self) -> bool:
        """Whether what answers may be another app than the files are now, until ``restart``: a process from before a change,
        or files that are served as they are where the project has a server now."""
        return self.files_changed and (self.restartable or self._is_another_kind())

    def tell_doubt(self) -> None:
        """Say once what the files that are served as before have beside them now (``_Source.doubt``)."""
        if self.site is None or self.source is None or self._told_doubt or not self._doubt:
            return
        self._told_doubt = True
        self.source.say(f"The project's files are served as before, though {self._doubt}. The next command will ask for `[app] start`")

    def _is_another_kind(self) -> bool:
        if self.source is None:
            return False
        context, files = self.source.inspect()
        self._doubt = self.source.doubt(context)
        return files != (self.kind == "static")

    def stop(self) -> None:
        """End all that Contexer started, the app before its services; the next use starts it again (``files_changed``).

        For files that are about to be replaced: on Windows one that a running process holds open cannot be. Raises when
        the app's process does not end (``subprocess.TimeoutExpired``); its services are stopped even then.
        """
        self.files_changed = True
        try:
            if self.server is not None:
                self.server.stop()
        finally:
            if self.services is not None:
                self.services.stop()

    def start(self) -> str:
        """Start all that Contexer starts, for the first time: the services, an install when one is due, then the app.

        The services come first because the scripts of an install may wait for one (a ``postinstall`` that migrates the
        database). One that does not start while an install is due may itself run from the packages, as the worker of a
        fresh clone does: the others stay up for the install, and it is started again after that.
        """
        due = self._install_is_due()
        failed, missing = self._install_beside_the_services() if due else (None, False)
        self._start_services(failed)
        try:
            return self._start_server(self._install_with_all(failed) if missing else failed)
        finally:
            self.plan_again = None

    def _install_is_due(self) -> bool:
        """Whether an install has to be made now. Never through a link: it could empty the folder of another project."""
        if self.server is None:
            return False
        self.server.wait_for_another_install()
        if not (self.needs_install or self.server.install_due()):
            return False
        target = linked_to(self.server.plan.cwd, self.server.plan.top)
        if target is None:
            return True
        why = (
            "`node_modules` is a link to {}, and an install could empty that folder, so none is made here. "
            "When a package is missing, install it in the project that folder belongs to"
        )
        self.server.skip_install(why.format(target))
        self.install_problem = f"{why.format('another folder')}."  # it goes into a pull request: no folder of a person's
        self.needs_install = False
        return False

    def restart(self) -> str:
        """Start all that Contexer starts again, on the files as they are now, after an install when one is due.

        A worker behind the app runs old code as the app's own server does, so one is not restarted without the
        other, and it may need the new package too: it starts again after the install. Until then the services run,
        because a script of the install may need one (a ``postinstall`` that migrates the database). A running
        process can also hold a file the install replaces. So an install that ends with an error is made once more
        the other way round: with the services stopped if any ran, and then, if one did not, once all run. Raises
        what a start raises, and ``files_changed`` is then set: a service may be back and the app not.
        """
        if self.server is not None:
            self.server.same_files = not self.files_changed
        self.files_changed = True
        try:
            self._decide_again()
            self._start_again()
        except (AppStartError, DevServerError) as exc:
            self.problem = str(exc)
            raise
        finally:
            self.plan_again = None
        self.files_changed, self.problem = False, ""
        return self.url

    def _decide_again(self) -> None:
        """Take how the app is started from the files as they are now: a turn may have given a page its server, taken it away,
        or changed the script that starts it. Seen before this: right work failed on the old page, and the same files passed
        in ``contexer verify``.

        The port stays, unless the project names another: the addresses noted on the app, and what its agent was told, are about it.
        """
        if self.source is None:
            return
        self.repo_context, files = self.source.inspect()
        self._doubt = self.source.doubt(self.repo_context)
        if files:
            if self.site is None:
                self._serve_the_files()
            return
        was = self.server.plan if self.server is not None else None
        port = was.port if was is not None else urlsplit(self.url).port
        try:
            plan = plan_start(self.source.project, self.source.settings, port, self.repo_context.more_than_files)
        except StartPlanError as exc:
            raise AppStartError(exc.why, advice=exc.advice) from exc
        if self.server is None or was is None:
            self.source.say(f"The project is more than files now: `{plan.display}` starts it, and its files alone are not served any more")
            if self.site is not None:
                self.site.stop()
            self.server, self.site, self.kind = self.source.server(plan), None, "dev"
            self.log_tail = self.server.log_tail
            self.needs_install = plan.install_argv is not None  # nothing was installed for files that were only served
            if plan.picked:
                self.plan_again = partial(plan_start, self.source.project, self.source.settings)
        else:
            if was.install_argv and plan.install_argv and was.install_argv[0] == plan.install_argv[0]:
                plan.install_argv = was.install_argv  # an install may have written the lockfile, and the next turn new packages
            if plan.display != was.display:
                self.source.say(f"`{plan.display}` starts the project now, and not `{was.display}`")
            self.server.plan = plan
        self.command = plan.display

    def _serve_the_files(self) -> None:
        assert self.source is not None
        port = 0
        if self.server is not None:
            port = self.server.plan.port
            self.source.say(f"The project is only files now, so they are served as they are, and `{self.server.plan.display}` is not started any more")
            self.server.stop()
        self.server, self.site, self.kind = None, StaticAppServer(self.source.project, port=port), "static"
        self.log_tail, self.command = lambda: "", _FILES_SERVED
        self.needs_install, self.install_problem = False, ""

    def _start_again(self) -> None:
        due = self._install_is_due()
        if self.server is not None and (self.services is not None or due):
            self.server.stop()
        failed, missing = self._install_beside_the_services() if due else (None, False)
        if self.services is not None:
            if self.server is not None and failed is not None and failed.quick and self.services.is_alive():
                self.server.on_status(f"The install failed ({failed}); it is made once more with the services stopped, in case one holds a file")
                self.services.stop()
                failed = self._install(last=not missing)
            self.services.stop()
            self._start_services(failed)
        self._start_server(self._install_with_all(failed) if missing else failed)

    def _install_beside_the_services(self) -> tuple[DevServerError | None, bool]:
        """Make the install that is due beside every service that can run. Its error, and whether a service did not start."""
        assert self.server is not None
        missing = self.services.start(go_on=True) if self.services is not None else None
        if missing is not None:
            self.server.on_status(f"{missing} It may need the packages, so they are installed first and it is started again")
        return self._install(), missing is not None

    def _install_with_all(self, failed: DevServerError | None) -> DevServerError | None:
        """The install that ``failed`` while a service was missing, once more now that all run. What its last try ended with."""
        if self.server is None or failed is None or not failed.quick:
            return failed
        self.server.on_status(f"The install failed ({failed}); it is made once more when the services run, in case it needs one of them")
        return self._install(last=True)

    def _start_services(self, failed: DevServerError | None) -> None:
        """Start the services that do not run. An install that ``failed`` before is then the error of one that does not start."""
        if self.services is None:
            return
        try:
            self.services.start()
        except ServiceError as exc:
            if failed is None:
                raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick, printed=exc.printed) from exc
            why = f"{failed}. A service does not start without it: {exc}"
            raise ServiceStartError(
                why, f"{failed.log_tail}\n{exc.log_tail}", exc.service, failed.quick and exc.quick, FIX_THE_INSTALL, exc.printed or failed.printed
            ) from exc

    def _install(self, last: bool = False) -> DevServerError | None:
        """Make the install that is due. The error of one that failed is given back, for a start that goes on without it:
        an app may run without what failed (a ``prepare`` script that never works, a package only a build needs)."""
        assert self.server is not None
        try:
            self.server.install()
        except DevServerError as exc:
            if exc.stops:
                raise
            if last:
                self._fails_anyway = str(exc)
            exc.quick = exc.quick and str(exc) != self._fails_anyway  # nobody tries a third time, or twice at each attempt
            return exc
        self.needs_install, self.install_problem, self._fails_anyway = False, "", ""
        return None

    def _start_server(self, failed: DevServerError | None) -> str:
        """Start the app, also when its install ``failed``: that is then the error of an app that does not start."""
        if self.server is not None:
            if failed is not None:
                self.server.on_status(f"The install failed ({failed}). The app may run without it, so it is started all the same")
            try:
                self.url = self._start_on_a_free_port(self.server)
            except DevServerError as exc:
                if failed is None:
                    raise
                why = f"{failed}. The app does not start without it: {exc}"
                raise DevServerError(why, self.server.log_tail(160), failed.quick and exc.quick, printed=exc.printed or failed.printed) from exc
            if failed is not None:
                self.install_problem = (
                    f"The install failed ({failed}). The app was started without it, so what was seen of it may rest on "
                    "packages that are missing or old."
                )
        elif self.site is not None:
            try:
                self.url = self.site.start()
            except OSError:  # another program has taken the port of the server that ran before
                self.site.port = 0
                self.url = self.site.start()
        self.files_changed = False
        return self.url

    def _start_on_a_free_port(self, server: DevServer) -> str:
        """Start ``server``. The port Contexer picked for it can be taken since, in the minutes an install takes: it is then
        started once more on another (#504). An app that ends for a reason of its own would only end again."""
        try:
            return server.restart(install=False)
        except DevServerError as exc:
            if self.plan_again is None or not exc.taken:
                raise
            try:
                was, plan = server.plan.port, self.plan_again()
            except StartPlanError:  # an install can change `package.json`
                raise exc from None
        server.on_status(f"The app cannot start on port {was}, which Contexer had picked for it: an address is in use. It is started once more, on port {plan.port}")
        server.plan, self.command = plan, plan.display
        try:
            return server.restart(install=False)
        except DevServerError as exc:
            exc.args = (f"{exc} (tried twice: on port {was}, where an address was in use, and on port {plan.port})",)
            raise

    @property
    def shown_url(self) -> str:
        """The address for a screen, a file or a prompt: without a user name and password."""
        return without_credentials(self.url)

    def end(self) -> None:
        """End the app itself, for good: its process, or the server of its files. Its services are another matter."""
        try:
            if self.server is not None:
                self.server.stop()
        finally:
            if self.site is not None:
                self.site.stop()

    def ensure_running(self) -> str:
        """Bring a crashed dev server back, and a service that ended; other kinds are left to their owner."""
        try:
            if self.services is not None:
                self.services.ensure_running()
            if self.server is not None:
                self.url = self.server.ensure_running()
        except ServiceError as exc:
            self.files_changed = True
            raise ServiceStartError(str(exc), exc.log_tail, exc.service, exc.quick, printed=exc.printed) from exc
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
    needs_install: bool = False,
    strict: bool = False,
    were_files: Collection[str] | None = None,
) -> Iterator[RunningApp]:
    """Yield a running app; anything Contexer started is stopped on exit. ``needs_install``: a dependency changed, so
    install though ``node_modules`` is there. ``strict``: an install that fails is an error though the app runs without
    it, for a caller that measures (``contexer bench``). Any other reads ``RunningApp.install_problem``. ``were_files``:
    the project was only files before a turn changed it, and what served in it then (``_Source.were_files``).

    Resolution order: an explicit ``url`` (the caller runs the app), a static
    site (served by Contexer), then the project's dev server. ``started``: for
    a caller that may open the app again (``services.py: StartedServices``).
    """
    project = Path(project_dir).resolve()
    context = repo_context or RepositoryInspector().inspect(project, were_files or ())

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
        if were_files is None and _is_files(context, app_settings):
            were_files = ()
        source = _Source(project, app_settings, log_path, on_status, were_files)
        static = source.serves_files(context)
        app = RunningApp(url="", kind="static" if static else "dev", repo_context=context, needs_install=needs_install and not static, source=source)
        app._doubt = source.doubt(context)
        if app_settings.services:
            app.services = services_of(
                project,
                app_settings.services,
                log_dir=log_path.parent if log_path is not None else None,
                on_status=on_status,
                secrets=_sign_in_secrets(project),
                started=started,
                given=values_from_files() if app_settings.pass_env else None,
            )
            stack.callback(app.services.stop)  # after the app, on every way out of this block
        stack.callback(app.end)
        no_plan: StartPlanError | None = None
        if static:
            app.site, app.command = StaticAppServer(project), _FILES_SERVED
        else:
            try:
                plan = plan_start(project, app_settings, more=context.more_than_files)
            except StartPlanError as exc:
                no_plan = exc  # raised when the services run: one that does not start is said first (#264)
            else:
                app.server = source.server(plan)
                app.log_tail, app.command = app.server.log_tail, plan.display
                if plan.picked:
                    app.plan_again = lambda: plan_start(project, app_settings)
        if not app_settings.pass_env:
            app.lacks_of_env = lambda: pass_env_hint(app.printed(), project)
        elif on_status is not None and (said := overruled(app_settings, project)):
            on_status(said)
        try:
            app.start()
        except DevServerError as exc:
            failed = AppStartError(then_say(str(exc), app.lacks_of_env()), exc.log_tail, exc.quick, exc.printed)
            failed.installed = not app.needs_install
            raise failed from exc
        except ServiceStartError as exc:
            exc.args = (then_say(str(exc), app.lacks_of_env()),)
            exc.installed = not app.needs_install
            raise
        if no_plan is not None:
            raise AppStartError(no_plan.why, advice=no_plan.advice) from no_plan
        if strict and app.install_problem:
            raise AppStartError(app.install_problem, app.log_tail())
        app.tell_doubt()
        yield app


def _is_files(context: RepositoryContext, settings: AppSettings) -> bool:
    return context.is_static_site and not settings.start


def is_files(project_dir: str | Path, settings: AppSettings) -> bool:
    """Whether the project, as its files are now, is served as they are: nothing of it is started."""
    return _Source(Path(project_dir).resolve(), settings).inspect()[1]


def installs_first(project_dir: str | Path, settings: AppSettings) -> bool:
    """Whether a start of this project's app would install its dependencies, or wait for an install that runs. Starts nothing."""
    project = Path(project_dir).resolve()
    if is_files(project, settings):
        return False
    try:
        plan = plan_start(project, settings)
    except StartPlanError:
        return False
    if plan.install_argv is None or linked_to(plan.cwd, plan.top) is not None:
        return False
    return being_made(plan.cwd, plan.top) or DevServer(plan).install_due()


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
