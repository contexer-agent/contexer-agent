"""One verification pass: observe the running app, run each contract, decide."""

from __future__ import annotations

import asyncio
import re
import subprocess
import time
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

from contexer import __version__
from contexer.addresses import credential_values, without_credentials
from contexer.appserver import RunningApp
from contexer.appserver.reset import reset_command, run_reset, starting_data, unknown_data
from contexer.browser.launch import BrowserStartError
from contexer.browser.tools import sign_in_secrets
from contexer.config.project import (
    AuthSettings,
    ProjectConfig,
    ProjectConfigError,
    for_a_sign_in,
    given_to_the_app,
    load_project_config,
    load_project_env,
    where_values_differ,
)
from contexer.contract.drafted import as_drafted
from contexer.contract.models import Contract, utc_now
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import decide
from contexer.gate.landing import place, same_page
from contexer.gate.models import BrowserUsed, ContractOutcome, FlakyPolicy, GateDecision, JudgedPolicy, RunResult
from contexer.llm.chat import clean_error
from contexer.observer.browser import browser_problem, did_not_start
from contexer.observer.models import BrowserObservation
from contexer.observer.network import DEFAULT_NETWORK_ERRORS, NetworkErrors
from contexer.observer.playwright import PlaywrightObserver
from contexer.procutil import ProcessTree
from contexer.verification.checks import (
    DEV_SERVER_TIMEOUT_SCALE,
    RATE_LIMIT_WAIT,
    Check,
    allow_secret_names,
    mask_here,
    masking,
)
from contexer.verification.ownnames import typed_tags
from contexer.verification.routes import Route, RouteRefused, load_routes
from contexer.verification.runner import ReplayProgress, SignInError
from contexer.verification.verifier import Verifier
from contexer.workflow.criteria import GoalAnalyzer
from contexer.workflow.inspector import RepositoryContext

# How often the [auth] sign-in is tried, at most, where the same steps are known to have worked on this app:
# a run's replay after a coding turn (#286) and its replay of the earlier contracts before the first one,
# which follows a sign-in that just worked (#304). Every other sign-in is tried once: a wrong password typed three
# times can lock the test account. A later try waits for the page to go quiet first and gives every step
# SIGN_IN_RETRY_SCALE times as long: a dev server that just restarted is still compiling the page.
SIGN_IN_TRIES = 3
SIGN_IN_RETRY_SCALE = DEV_SERVER_TIMEOUT_SCALE
# Seconds between two tries.
SIGN_IN_RETRY_PAUSE = 2.0
# How often one replay (one session) signs in again after the app ended its session in the middle of the
# checks (#290). The first sign-in of the session worked with these steps, so a new one is not a guess at a
# password; still, one that fails is the last, and a check asks for one once.
SIGN_IN_AGAIN_MAX = 2
DEV_SERVER_LOAD_TIMEOUT = 60.0
# What to do about a sign-in that fails before anything is drafted, in every command that drafts. A goal that
# builds the sign-in has steps that cannot work yet, and is drafted and built without them.
FIX_THE_SIGN_IN = "Fix the [auth] steps or the test account, then run this again."
# The same for a sign-in page that gave no sign of life when it was opened: no step was done, so nothing in [auth] is why.
WAIT_FOR_THE_PAGE = "Close other programs or wait until the computer is less busy, then run this again. If the page is silent again, look for a script on it that does not end."
BUILDS_THE_SIGN_IN = "If the goal is to build or repair the sign-in itself, take [auth] out of contexer.toml until it works."

# Who watches a replay: told the contract's id with each thing the runner reports.
CheckWatcher = Callable[[str, ReplayProgress], None]


def unset_sign_in_values(auth: AuthSettings | None) -> list[str]:
    """The variables ``auth`` names that neither the environment nor one of the project's environment files sets."""
    known = for_a_sign_in()
    return [name for name in auth.as_check().secrets() if name not in known] if auth is not None else []


class SignInFailed(Exception):
    """The ``[auth]`` sign-in failed before a draft, so nothing is drafted: its text says why (#337).

    ``advice`` is what to do about it, ``unset`` the variables ``[auth]`` names that are not set.
    """

    def __init__(self, why: str, advice: str = "", screenshot: Path | None = None, unset: Sequence[str] = ()) -> None:
        super().__init__(why)
        self.advice = advice
        self.screenshot = screenshot
        self.unset = tuple(unset)


class ResetBeforeEach(Protocol):
    """Puts the app's data back: the default with no name, the named ``[app.data]`` with one. Answers why it failed."""

    def __call__(self, data: str | None = None) -> Awaitable[str | None]: ...


class _FromProject:
    """Sentinel: read [auth], or the whole of contexer.toml, from the project's file."""


FROM_PROJECT = _FromProject()


def app_stores(app: RunningApp | None) -> bool:
    """Whether the app has a server that may store what a check sends: a static site alone stores nothing on one."""
    return not (app is not None and app.kind == "static" and not app.restartable)


def tags_in_project(project: Path, checks: Sequence[Check]) -> set[str]:
    """Which tags that ``checks`` type are in a file of the project: a row with that name may be there from the start, put there by a
    seed, and is looked for by its own name (``verification/ownnames.py``, #614). All of them when the files cannot be searched.

    What git ignores is not searched, and the contracts themselves are not. Only whether a file has it is asked, nothing is read out.
    """
    found: set[str] = set()
    for tag in sorted({tag for check in checks for tag in typed_tags(check)}):
        for where in (["--untracked"], ["--no-index", "--exclude-standard"]):  # the second where the project is in no repository
            asked = ["git", "grep", "-q", "-i", "-F", *where, "-e", tag, "--", ".", ":(exclude).contexer"]
            try:
                code = subprocess.run(asked, cwd=project, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False).returncode
            except (OSError, subprocess.SubprocessError):
                code = 128
            if code in (0, 1):
                break
        if code != 1:
            found.add(tag)
    return found


def data_stays(app: RunningApp | None, reset: str | None) -> bool:
    """Whether what one check stores is there for the next one: no ``[app] reset``, and an app with a server.

    The one rule for whether a pass after a failure can be the work of other data (#364, #366): the runner asks it for a
    second replay (``verification/runner.py: _replay``), a run for the replays of an attempt (``graph/replays.py``). A check
    that names its own ``data`` begins from that either way.
    """
    return app_stores(app) and not reset


# What a check is told when the [app] reset failed before it for the reason it failed with before an earlier check.
RESET_FAILED_EARLIER = "it failed the same way before an earlier check"


class VerificationSession:
    """Verifies a running app against contracts and records the evidence.

    If the project configures ``[auth]``, the session signs in once (lazily)
    and every observation and check runs with that signed-in browser state,
    unless a check says ``"login": false``. Secrets referenced as ``${NAME}``
    come from the environment or the project's ``.env``.
    """

    def __init__(
        self,
        project_dir: str | Path,
        run: RunDir,
        verifier: Verifier | None = None,
        observer: PlaywrightObserver | None = None,
        auth: AuthSettings | None | _FromProject = FROM_PROJECT,
        config: ProjectConfig | None | _FromProject = FROM_PROJECT,
    ) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.run = run
        # No LLM by default: approved contracts replay without a model.
        self.verifier = verifier or Verifier(llm_provider=None)
        self.verifier.runner.project_root = self.project_dir  # where an `upload` step may take a file from
        self.observer = observer or PlaywrightObserver()
        # A run passes contexer.toml as its guard keeps it (graph/context.py: RunContext.config); None when it
        # is not valid. Anything else reads the file as it is now.
        if isinstance(config, _FromProject):
            config = _project_config(self.project_dir)
        # [checks] network_errors: which requests to the app `no_errors` counts, in every replay and on load.
        self.network_errors: NetworkErrors = config.checks.network_errors if config else DEFAULT_NETWORK_ERRORS
        self.verifier.runner.network_errors = self.network_errors
        # [checks] pause: seconds between checks, for an app that limits requests per user (#283).
        self.verifier.runner.pause = config.checks.pause if config else 0.0
        # [checks] rate_limit_wait: what one check waits on the app's Retry-After before its second replay (#293).
        self.verifier.runner.rate_limit_wait = config.checks.rate_limit_wait if config else RATE_LIMIT_WAIT
        self.observer.network_errors = self.network_errors
        # [checks.routes]: requests answered from fixture files, in every check context and for the first load.
        # A route that cannot be used stops the replay (`routes_error`): without it the request would go out.
        self.routes: list[Route] = []
        self.routes_error: str | None = None
        try:
            self.routes = load_routes(self.project_dir, config.checks.routes) if config else []
        except RouteRefused as exc:
            self.routes_error = str(exc)
        self.verifier.runner.routes = self.routes
        self.observer.routes = self.routes
        self.auth: AuthSettings | None = (config.auth if config else None) if isinstance(auth, _FromProject) else auth
        # [app] reset: run before every check so checks don't see each other's server-side data.
        self.reset: str | None = config.app.reset if config else None
        # [app.data]: the starting data a check can name instead, each a command like the reset.
        self.data: dict[str, str] = dict(config.app.data) if config else {}
        load_project_env(self.project_dir)  # [auth] secrets can live in the project's .env
        self.app_env: dict[str, str] = given_to_the_app(config.app) if config else {}
        if self.auth is not None:
            allow_secret_names(self.auth.as_check().secrets())  # what the person's own sign-in steps name
        # What [auth] types is masked in every check result, where the result is made (verification/runner.py).
        self.verifier.runner.secrets = sign_in_secrets(self.auth)
        self._started = time.monotonic()
        self._started_at = utc_now()
        self.load: BrowserObservation | None = None
        # The address `load` was asked for and the one it ended on, as they are: compared, and never said or stored.
        self.opened: tuple[str, str] = ("", "")
        # The line that comes before what `load` read when that is not the page a check starts at; '' when it is.
        self.page_said = ""
        self.sign_in_error: str | None = None
        self.sign_in_page_silent = False  # the last try ended before its first step, as the page did not answer (#629)
        # Why the data was not put back before the page of a draft was read; '' when it was, and without a reset.
        self.data_left = ""
        # How often the sign-in may be tried (1, or SIGN_IN_TRIES where the caller knows the steps worked
        # before), and how often it was.
        self.sign_in_tries = 1
        self.sign_in_tried = 0
        # What the first try's waits are multiplied by. A caller that knows the steps work gives a dev server
        # the scale its checks get (DEV_SERVER_TIMEOUT_SCALE): one 3 s click decided a whole baseline (#304).
        self.sign_in_scale = 1.0
        self._signed_in_state: dict[str, Any] | None = None
        # How often this replay signed in again because the app had ended the session, and whether one of
        # those failed (then none is made after it). The runner is told how once the first sign-in worked.
        self.signed_in_again = 0
        self._sign_in_again_failed = False
        self.verifier.runner.sign_in_page = ""
        self.verifier.runner.sign_in_again = None
        # Where the replay's time went besides the checks, kept with its result (DX-11).
        self.reset_seconds = 0.0
        self.sign_in_seconds = 0.0
        # Why no browser could be started, by whichever step needed one first; '' while none failed to (#429).
        self.no_browser = ""
        # The browser that replayed the checks, as it said of itself; None until one was launched (issue 234).
        self.browser: BrowserUsed | None = None

    async def signed_in_state(self, app: RunningApp) -> dict[str, Any] | None:
        """Sign in once per session; None when there is no [auth] or it failed.

        A sign-in that fails is tried again while ``sign_in_tries`` allows (``SIGN_IN_TRIES``): after a pause,
        with the page gone quiet and longer limits. ``sign_in_error`` is what the last try said.
        """
        if self.auth is None or self.sign_in_error is not None:
            return None
        if self._signed_in_state is None:
            started = time.monotonic()
            problem = ""
            try:
                for attempt in range(1, max(1, self.sign_in_tries) + 1):
                    again = attempt > 1
                    if again:
                        await asyncio.sleep(SIGN_IN_RETRY_PAUSE)
                    self.sign_in_tried, self.sign_in_page_silent = attempt, False
                    try:
                        self._signed_in_state = await self.verifier.runner.sign_in(
                            app.url,
                            self.auth.url,
                            self.auth.as_check(),
                            screenshot=self.run.path / "sign-in.jpg",
                            timeout_scale=max(SIGN_IN_RETRY_SCALE, self.sign_in_scale) if again else self.sign_in_scale,
                            quiet_first=again,
                            # A dev server compiles the sign-in page when it is first asked for (#337).
                            first_load=DEV_SERVER_LOAD_TIMEOUT if app.kind == "dev" and not again else 0.0,
                        )
                        # From here a check that ends on this address was signed out, and may be replayed after
                        # a new sign-in (verification/runner.py: on_sign_in_page, _replay_signed_out).
                        self.verifier.runner.sign_in_page = self.auth.url
                        self.verifier.runner.sign_in_again = partial(self.sign_in_again, app)
                        return self._signed_in_state
                    except SignInError as exc:
                        problem, self.sign_in_page_silent = str(exc), bool(exc.page_silent)
                    except BrowserStartError as exc:
                        self.no_browser = problem = did_not_start(exc)
                        break  # it was started twice, and no patience with the page helps
                    except Exception as exc:
                        # The browser closing, a timeout outside a step, a page that will not load: to the run they
                        # are all "could not sign in", and it goes on to say so instead of ending in a traceback.
                        problem = f"{type(exc).__name__}: {clean_error(exc, self.verifier.runner.masker(app.url))}"
                self.sign_in_error = problem
                return None
            finally:
                self.sign_in_seconds += time.monotonic() - started
        return self._signed_in_state

    @property
    def last_sign_in(self) -> dict[str, Any] | None:
        """The browser state the last sign-in got, None when none was made or it failed. Asking for it signs nobody in."""
        return self._signed_in_state

    def forget_sign_in(self) -> None:
        """The state this session holds lets nobody in any more, because a page that was opened with it ended the session.

        Whoever asks ``signed_in_state`` next signs in again. Nothing is typed for it now: maybe nobody asks.
        """
        self._signed_in_state = None

    async def sign_in_again(self, app: RunningApp, used: dict[str, Any]) -> dict[str, Any] | None:
        """A new signed-in state for a check that ended on the sign-in page with ``used``; None when none is made (#290).

        A caller still holding an older state than this session's is given the newer one, with no sign-in.
        Otherwise the ``[auth]`` steps are run once more, at most ``SIGN_IN_AGAIN_MAX`` times in this session
        and never after one of those failed: a sign-in that stopped working is not typed again. What a failed
        one said is not kept, here or in a log. The session's first sign-in stands either way
        (``sign_in_error`` stays unset), and the checks go on with what they have.
        """
        if self.auth is None or self._signed_in_state is None:
            return None
        if used is not self._signed_in_state:
            return self._signed_in_state
        if self._sign_in_again_failed or self.signed_in_again >= SIGN_IN_AGAIN_MAX:
            return None
        self.signed_in_again += 1
        started = time.monotonic()
        try:
            self._signed_in_state = await self.verifier.runner.sign_in(app.url, self.auth.url, self.auth.as_check())
        except Exception:  # noqa: BLE001 - a SignInError, a browser that closed: either way no new sign-in
            self._sign_in_again_failed = True
            return None
        finally:
            self.sign_in_seconds += time.monotonic() - started
        return self._signed_in_state

    @property
    def sign_in_screenshot(self) -> Path | None:
        """What the browser showed when the sign-in failed; None when there is no picture of it."""
        shot = self.run.path / "sign-in.jpg"
        return shot if shot.is_file() else None

    @property
    def unset_sign_in_values(self) -> list[str]:
        """The variables ``[auth]`` names that neither the environment nor the project's .env sets."""
        return unset_sign_in_values(self.auth)

    @property
    def sign_in_advice(self) -> str:
        """What a person does about a sign-in that failed before a draft or a run."""
        unset = self.unset_sign_in_values
        if self.sign_in_page_silent:
            return f"{WAIT_FOR_THE_PAGE} {BUILDS_THE_SIGN_IN}"
        fix = f"Set {' and '.join(unset)} in the environment or in the project's .env, then run this again." if unset else FIX_THE_SIGN_IN
        return f"{fix} {BUILDS_THE_SIGN_IN}"

    def sign_in_failure(self, app: RunningApp) -> str:
        """The failed sign-in as a person is told of it: what was tried, why it failed, and where the app was opened."""
        tried = f" ({self.sign_in_tried} tries)" if self.sign_in_tried > 1 else ""
        said = f"Could not sign in with the [auth] flow in contexer.toml{tried}: {self.sign_in_error}. "
        # Nothing was opened or typed, so nothing else can be what is wrong; or no step was done on a page that did not answer.
        if self.unset_sign_in_values or self.sign_in_page_silent:
            return said.rstrip()
        said += "Check the test credentials and the [auth] steps"
        if self.auth is not None and (differ := where_values_differ(self.auth.as_check().secrets())):
            said += f". {differ}"
        if app.kind == "dev":
            # Seen on a real app: it refused the sign-in because of the address, not the password.
            said += (
                f". Contexer opened the app at {app.shown_url}; if the app only lets people sign in from one "
                "address, set that address's `host` and `port` under [app] in contexer.toml"
            )
        if self.sign_in_screenshot is not None:
            said += " (screenshot: sign-in.jpg in the run folder)"
        return said + "."

    async def observe_to_draft(self, app: RunningApp, *, origin: str = "", data_is_back: bool = False) -> BrowserObservation:
        """``observe`` for a draft: raises ``SignInFailed`` where the signed-out site would be read instead (#337).

        Checks drafted from the signed-out site name what its pages do not have, and look like any others.

        The data is put back first, unless ``data_is_back`` (the caller just did): seen live, a draft expected the value a
        check of an earlier run had saved (#351). ``origin`` is where a goal nobody typed came from (an issue). The checks of
        such a draft are not tried before a person approved them, so nothing is run on the data of an app a person runs either.
        """
        is_a_persons_app = bool(origin.strip()) and app.kind == "external"
        if self.routes_error is None and not (data_is_back or is_a_persons_app or self.unset_sign_in_values):
            await self.put_data_back(app)  # before the sign-in, which it may end
        if self.routes_error is None and await self.signed_in_state(app) is None and self.sign_in_error is not None:
            raise SignInFailed(self.sign_in_failure(app), self.sign_in_advice, self.sign_in_screenshot, self.unset_sign_in_values)
        return await self.observe(app, patient=True)

    async def observe(self, app: RunningApp, *, patient: bool = False) -> BrowserObservation:
        """Load the app once (signed in, if configured): reachability, page errors, UI vocabulary.

        ``patient``: checks are drafted from the page, so a slow answer is waited for longer (``observer/playwright.py``).
        """
        if self.routes_error is not None:
            return BrowserObservation(url=app.url, success=False, error=self.routes_error)  # no page is opened
        state = await self.signed_in_state(app)
        if self.no_browser:
            return BrowserObservation(url=app.url, success=False, error=self.no_browser, no_browser=True)
        kwargs: dict[str, Any] = {"screenshot": True, "screenshot_dir": self.run.path}
        if state is not None:
            kwargs["storage_state"] = state
        if app.kind == "dev":
            kwargs["timeout"] = DEV_SERVER_LOAD_TIMEOUT
        if patient:
            kwargs["patient"] = True
        home = self._signed_in_home(app) if state is not None else ""
        asked = urljoin(app.url, home) if home else app.url
        with masking(self.verifier.runner.secrets), masking(credential_values(app.url)):  # the observer cuts what it reads
            mask = mask_here()
            loaded = await self.observer.observe(asked, **kwargs)
        if loaded.no_browser:
            self.no_browser = loaded.error or ""
        self.opened = asked, loaded.landed_url or without_credentials(asked)  # as a browser says where it is
        self.load = loaded.masked(mask)  # it is kept in result.json, as a check's result is
        self.page_said = ""
        if self.load.ui_snapshot and not same_page(*self.opened):
            self.page_said = (
                f"Page address: {place(self.opened[1], app.url, mask)} (where the app sent the browser when it opened "
                f"{place(asked, app.url, mask)}; a check starts at /)\n"
            )
        elif home and self.load.ui_snapshot:
            # Seen on a real app: "/" was a public landing page even signed in, checks were drafted from
            # it, and the model never saw the app's own menu. The page shown is where sign-in lands, and
            # the drafting model is told its address, because a check still starts at "/".
            self.page_said = (
                f"Page address: {home} (where the app puts a person who has signed in; a check starts at /, so a "
                f"check about this page begins with a goto to {home})\n"
            )
        if self.load.ui_snapshot and self.load.loading:
            self.page_said += "This page was still loading when it was read: what it shows once it has loaded is not known.\n"
        self.load.ui_snapshot = self.page_said + self.load.ui_snapshot
        return self.load

    def _signed_in_home(self, app: RunningApp) -> str:
        """The path sign-in ended on, when it is on the app and is not the page the app opens anyway."""
        landed = urlsplit(getattr(self.verifier.runner, "signed_in_url", "") or "")
        base = urlsplit(app.url)
        if not landed.path or landed.netloc.rpartition("@")[2] != base.netloc.rpartition("@")[2] or landed.path.rstrip("/") == base.path.rstrip("/"):
            return ""
        return landed.path

    async def put_data_back(self, app: RunningApp) -> str | None:
        """Run ``[app] reset`` once, so a page read now shows the data every check starts from. Answers why it failed."""
        reset = self.reset_before_each(app) if self.reset else None
        problem = await reset() if reset is not None else None
        self.data_left = problem or ""
        return problem

    def reset_before_each(self, app: RunningApp) -> ResetBeforeEach | None:
        """What puts the app's data back before each check, or None when the project has no such command.

        Called with nothing it runs ``[app] reset``; called with a name it runs that ``[app.data]`` command
        instead. Every replay gets its data from here (``verify`` below, and the replays of ``contexer test``),
        and the runner calls it with the name a check gives (``verification/runner.py: _put_data_back``).
        """
        if not self.reset and not self.data:
            return None
        failures: list[str] = []  # why the [app] reset failed, each time in a row

        async def reset(data: str | None = None) -> str | None:
            if data is None:
                template = self.reset  # none: a project with only named data leaves the other checks as they were
            elif data in self.data:
                template = self.data[data]
            else:
                return unknown_data(data, self.data)
            if not template:
                return None
            # The [app] reset failed twice in a row with the same reason: it is broken, not busy, and it is not run
            # again for the checks after it. Its reason was said for the first check (REL-26: 21 runs, said each time).
            broken = data is None and len(failures) >= 2 and failures[-1] == failures[-2]
            if broken:
                return RESET_FAILED_EARLIER
            started: list[ProcessTree] = []
            began = time.monotonic()
            try:
                with masking(self.verifier.runner.secrets), masking(credential_values(app.url)):  # what the command printed is cut to a few lines
                    problem = await asyncio.to_thread(
                        run_reset, reset_command(template, app.url), self.project_dir, self.app_env, started=started
                    )
            except asyncio.CancelledError:
                for tree in started:  # Ctrl+C: otherwise the worker thread, and the process, wait for the command
                    tree.kill(grace=0)
                raise
            finally:
                self.reset_seconds += time.monotonic() - began
            if data is None:
                if problem is None:
                    failures.clear()
                else:
                    # Numbers differ between two runs of one broken command: npm names a log file by the time.
                    same = re.sub(r"\d+", "#", problem)
                    said_before = bool(failures) and failures[-1] == same
                    failures.append(same)
                    if said_before:
                        return RESET_FAILED_EARLIER  # the same reason again: said once, for the check before
            return problem

        return reset

    def undefined_data(self, contracts: list[Contract]) -> str | None:
        """Why ``contracts`` cannot be replayed here: a check starts from data this project does not define."""
        missing = [
            f'"{c.check.data}" (check {c.id} of {contract.id})'
            for contract in contracts
            for c in contract.criteria
            if c.check is not None and c.check.data is not None and c.check.data not in self.data
        ]
        if not missing:
            return None
        defined = f"It defines: {', '.join(sorted(self.data))}" if self.data else "It defines no starting data"
        return (
            f"A check starts from data this project does not define: {', '.join(missing)}. {defined}. "
            'Add the name with its command under [app.data] in contexer.toml, or change the check\'s "data".'
        )

    async def compile(
        self,
        goal: str,
        analyzer: GoalAnalyzer,
        contract_id: str,
        repo_context: RepositoryContext | None = None,
        origin: str = "",
        ui_snapshot: str | None = None,
    ) -> Contract:
        """Compile a goal into a draft contract grounded in the app's current UI.

        ``origin`` is where a goal nobody typed came from (a GitHub issue); the drafting prompt quotes it as data.
        ``ui_snapshot`` is what was read of the app when more than the first page was (``gate/grounding.py``).
        The model is also given what the project's reset command puts in the app's data (#351). What code
        makes of its answer is in ``contract/drafted.py``.
        """
        ui = ui_snapshot if ui_snapshot is not None else (self.load.ui_snapshot if self.load and self.load.success else "")
        rows = starting_data(self.project_dir, self.reset, self.data)
        analysis = await analyzer.analyze(goal, repo_context, ui, secrets=sign_in_secrets(self.auth), origin=origin, start_data=rows)
        return as_drafted(Contract.from_analysis(analysis, contract_id), ui)

    async def verify(
        self,
        app: RunningApp,
        contracts: list[Contract],
        *,
        require_approval: bool = True,
        judged_policy: JudgedPolicy = "advisory",
        on_check: CheckWatcher | None = None,
        flaky_policy: FlakyPolicy = "pass",
    ) -> RunResult:
        """Replay ``contracts`` on ``app`` and decide.

        ``on_check`` is told, with the contract's id, the browser that was launched and each check as it
        starts and ends (``verification/runner.py: ReplayProgress``). It watches; the decision is made here.
        """
        # Decided from the two files alone, before the app is opened: no check of a run is replayed when one
        # of them could only start from the wrong data.
        undefined = self.undefined_data(contracts)
        if undefined is not None:
            return self.result(app, [], decide([], app_error=undefined), require_approval=require_approval)
        if self.routes_error is not None:
            return self.result(app, [], decide([], app_error=self.routes_error), require_approval=require_approval)
        load = self.load or await self.observe(app)
        outcomes: list[ContractOutcome] = []
        app_error: str | None = None
        sign_in_failed = ""
        if self.no_browser:
            app_error = self.no_browser
        elif not load.success:
            # The browser's own call log ("navigating to ..., waiting until ...") says nothing a person can act on.
            why = " ".join(str(load.error or "").split("Call log")[0].split())
            app_error = browser_problem(load.error) or f"Application unreachable at {app.shown_url}: {why}"
        elif self.sign_in_error is not None:
            app_error = self.sign_in_failure(app)
            sign_in_failed = self.sign_in_error
        else:
            state = await self.signed_in_state(app)
            before_each = self.reset_before_each(app)
            self.verifier.runner.data_stays = data_stays(app, self.reset)
            self.verifier.runner.app_stores = app_stores(app)
            typing = [criterion.check for contract in contracts for criterion in contract.criteria if criterion.check is not None]
            self.verifier.runner.seeded_tags = await asyncio.to_thread(tags_in_project, self.project_dir, typing)
            for contract in contracts:
                self.verifier.runner.contract_id = contract.id
                extra: dict[str, Any] = {"artifacts_dir": self.run.checks_dir(contract.id)}
                if state is not None:
                    # The newest sign-in: a check of an earlier contract may have had to sign in again (#290).
                    extra["storage_state"] = self._signed_in_state or state
                if before_each is not None:
                    extra["before_each"] = before_each
                if app.kind == "dev":
                    extra["timeout_scale"] = DEV_SERVER_TIMEOUT_SCALE
                extra["on_progress"] = partial(self._replayed, contract.id, on_check)
                verification = await self.verifier.verify(
                    contract.goal,
                    load,
                    contract.to_analysis(),
                    app.repo_context,
                    **extra,
                )
                ran = [r.check_result for r in verification.criteria_results if r.check_result is not None]
                self.no_browser = next((check.no_browser for check in ran if check.no_browser), "")
                if self.no_browser:  # some of the checks are not all of them: none of their verdicts is kept
                    outcomes, app_error = [], self.no_browser
                    break
                outcomes.append(ContractOutcome(contract=contract, verification=verification))

        decision = decide(
            outcomes,
            require_approval=require_approval,
            judged_policy=judged_policy,
            app_error=app_error,
            flaky=flaky_policy,
        )
        result = self.result(app, outcomes, decision, require_approval=require_approval)
        result.sign_in_failed = sign_in_failed
        return result

    def _replayed(self, contract_id: str, on_check: CheckWatcher | None, progress: ReplayProgress) -> None:
        """Keep which browser replayed the checks, for the result, and pass ``progress`` on with its contract."""
        if progress.kind == "browser":
            self.browser = BrowserUsed(name=progress.browser, version=progress.version, headless=progress.headless)
        if on_check is not None:
            on_check(contract_id, progress)

    def result(
        self,
        app: RunningApp | None,
        outcomes: list[ContractOutcome],
        decision: GateDecision,
        *,
        require_approval: bool = True,
        error: str | None = None,
    ) -> RunResult:
        doubt = self.verifier.runner.sign_in_doubt if self._signed_in_state is not None else ""
        made = RunResult(
            run_id=self.run.run_id,
            project_dir=str(self.project_dir),
            app_url=app.url if app else "",
            started_at=self._started_at,
            duration_seconds=time.monotonic() - self._started,
            require_approval=require_approval,
            contracts=outcomes,
            decision=decision,
            load=self.load,
            server_log_tail=app.log_tail() if app else "",
            contexer_version=__version__,
            run_dir=str(self.run.path),
            error=error,
            reset_seconds=round(self.reset_seconds, 2),
            sign_in_seconds=round(self.sign_in_seconds, 2),
            sign_in_tries=self.sign_in_tried,
            browser=self.browser,
            no_browser=self.no_browser,
            install_problem=app.install_problem if app else "",
            sign_in_doubt=f"The sign-in may not have worked: {doubt}." if doubt else "",
            may_have_saved=sorted(self.verifier.runner.left_in_app.checks),
        )
        made.decision = made.told(decision)
        lacks = app.lacks_of_env() if app is not None and decision.outcome != "pass" else ""
        if lacks and lacks not in made.decision.caveats:
            made.decision.caveats.append(lacks)
        return made


def _project_config(project_dir: Path) -> ProjectConfig | None:
    try:
        return load_project_config(project_dir)
    except ProjectConfigError:
        return None  # the app runner reports an invalid contexer.toml
