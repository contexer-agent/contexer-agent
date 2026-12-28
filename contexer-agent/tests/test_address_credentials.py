"""The user name and password in an address (``--url https://name:password@host``) are used and never shown.

A staging site behind HTTP Basic sign-in is given to Contexer that way. The browser has to open the address
as it is; every place that prints, keeps or sends it gets it without them (``addresses.py``). No browser here:
the page, the checks' runner and the observer are stand-ins, and Playwright's messages are ones it wrote.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from typer.testing import CliRunner

from contexer.addresses import (
    credential_values,
    has_credentials,
    local_databases_in,
    without_credentials,
    without_credentials_in,
)
from contexer.appserver import AppStartError, open_app
from contexer.appserver.reset import reset_command, run_reset
from contexer.appserver.services import describe_service
from contexer.browser.tools import BrowserSession
from contexer.cli import app as cli
from contexer.cli.doctor_cli import _sign_in_finding
from contexer.cli.gate_cli import preview_draft
from contexer.cli.test_cli import is_local_target
from contexer.config.project import AuthSettings, ProjectConfigError, ServiceSettings, load_project_config
from contexer.contract import ContractStore
from contexer.controller.prompts import masked_for_agent
from contexer.crew.transcript import Masker
from contexer.evidence.rundir import RunDir
from contexer.evidence.test_report import ExplorationResult as Tested
from contexer.gate.grounding import read_goal_pages
from contexer.gate.landing import place
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.llm.chat import clean_error
from contexer.observer.models import BrowserObservation
from contexer.observer.network import page_address
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult, Expectation, Step
from contexer.verification.runner import CheckRunner, _plain_address, _redirect
from contexer.verification.verifier import Verifier
from tests.loop_helpers import copy_todo
from tests.test_checkpoint import _write

USER, WORD = "deploy-bot", "hunter2-7f3a"
ADDRESS = f"https://{USER}:{WORD}@staging.example.com:8443/app"
CLEAN = "https://staging.example.com:8443/app"


def _shows_nothing(text: str) -> None:
    assert WORD not in text and USER not in text, text


# -- the helper -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "clean"),
    [
        (ADDRESS, CLEAN),
        ("http://name@localhost:3000", "http://localhost:3000"),
        ("http://name:@localhost:3000/", "http://localhost:3000/"),
        ("http://:password@localhost/", "http://localhost/"),
        ("HTTPS://Name:Password@Host.example/", "HTTPS://Host.example/"),
        ("http://name:p%40ss%2Fword@host/?a=b#c", "http://host/?a=b#c"),
        ("http://na@me:pa@ss@host/", "http://host/"),  # the last @ is the one a browser goes by
        ("http://name:password@[::1]:3000/x", "http://[::1]:3000/x"),
        ("http://[::1]:3000/@name", "http://[::1]:3000/@name"),
        ("//name:password@host/x", "//host/x"),
        # A `/`, `?` or `#` typed as it is in a password ends the host for a parser, and the rest is a path.
        ("https://name:pa/ss@host/x", "https://host/x"),
        ("https://name:pa?ss@host", "https://host"),
        ("https://name:pa#ss@host", "https://host"),
        ("https://name:pa\\ss@host", "https://host"),
        ("https://name:pa ss@host", "https://host"),
        ("http://name:password@[::1", "http://[::1"),  # no parser reads it
        ("name:password@host", "host"),
        ("https:name:password@host", "https:host"),
        ("https:/name:password@host", "https:/host"),
        ("https:\\\\name:password@host", "https:\\\\host"),
        ("ftp://name:password@host", "ftp://host"),
        # Nothing to take out: the same text.
        ("http://localhost:3000/@vite/client?to=a@b.c#d@e", "http://localhost:3000/@vite/client?to=a@b.c#d@e"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("/login?next=a@b.c", "/login?next=a@b.c"),
        ("not an address", "not an address"),
        ("", ""),
    ],
)
def test_an_address_without_its_user_name_and_password(address: str, clean: str) -> None:
    assert without_credentials(address) == clean
    assert has_credentials(address) is (address != clean)
    assert without_credentials(clean) == clean


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        (f'Page.goto: net::ERR_FAILED at {ADDRESS}\nCall log:\n  - navigating to "{ADDRESS}", waiting', f'Page.goto: net::ERR_FAILED at {CLEAN}\nCall log:\n  - navigating to "{CLEAN}", waiting'),
        ("ws://name:password@host/hmr and wss://name@host", "ws://host/hmr and wss://host"),
        (r'{"to": "https:\/\/name:password@host\/x"}', r'{"to": "https:\/\/host\/x"}'),
        # Where a redirect to a sign-in page carries the address it came from.
        ("http://host/login?next=https%3A%2F%2Fname%3Apass%2540word%40host%2Fx&a=1", "http://host/login?next=https%3A%2F%2Fhost%2Fx&a=1"),
        ("/login?next=https%3a%2f%2fname:password@host%2fx", "/login?next=https%3a%2f%2fhost%2fx"),
        ("see https://unpkg.com/@scope/pkg, or write to me@example.com", "see https://unpkg.com/@scope/pkg, or write to me@example.com"),
        ("git@github.com:a/b.git ssh://git@github.com/a/b", "git@github.com:a/b.git ssh://git@github.com/a/b"),
        ("http://localhost:3000?mail=me@example.com", "http://localhost:3000?mail=me@example.com"),
        # A database's: who signs in stays, so that a reader of a diff still sees that a password is in it.
        ("cannot connect to postgresql://app:p@ss!w0rd@db.example:5432/app?a=1", "cannot connect to postgresql://app:[MASKED]@db.example:5432/app?a=1"),
        ('"mongodb+srv://app:pw@host/x", "redis://:pw@cache:6379"', '"mongodb+srv://app:[MASKED]@host/x", "redis://:[MASKED]@cache:6379"'),
        (r'{"db": "mysql:\/\/app:pw@host\/x"}', r'{"db": "mysql:\/\/app:[MASKED]@host\/x"}'),
        # A user name can be a mail address, or have the server's name after an "@".
        ("smtp://me@example.com:mailpw-8@smtp.example.com:587", "smtp://me@example.com:[MASKED]@smtp.example.com:587"),
        ("postgresql://app@srv1:azurepw-9@srv1.example/app", "postgresql://app@srv1:[MASKED]@srv1.example/app"),
        # Only a whole place counts as one: a default in it is a password.
        ("db://a:${DB_PW:-pw15real}@h db://a:{pw16@h db://a:%(pw18@h", "db://a:[MASKED]@h db://a:[MASKED]@h db://a:[MASKED]@h"),
        ("db://a:%(pw)s@h", "db://a:%(pw)s@h"),
        ("db://a:${DB_PW-pw23real}@h db://a:${env.PW||'pw24real'}@h", "db://a:[MASKED]@h db://a:[MASKED]@h"),
        ("db://a:${env.DB_PW}@h", "db://a:${env.DB_PW}@h"),
        ("db://app-of-the-shop-number-1:app-of-the-shop-number-1@h", "db://app-of-the-shop-number-1:[MASKED]@h"),
        # On this machine too: it may be the end of a tunnel, or name the real host further on.
        ("db://shop:shop123@localhost:5432/s db://a:p18@ss@127.0.0.1/s", "db://shop:[MASKED]@localhost:5432/s db://a:[MASKED]@127.0.0.1/s"),
        # No secret: a place for one, and what every example has.
        ("db://app:${DB_PASSWORD}@h db://a:$DB_PW@h db://a:%s@h db://a:{pw}@h", "db://app:${DB_PASSWORD}@h db://a:$DB_PW@h db://a:%s@h db://a:{pw}@h"),
        ("postgres://postgres:postgres@localhost db://user:password@host", "postgres://postgres:postgres@localhost db://user:password@host"),
        ("postgres://app@host/x postgres://host:5432/x@y vite://a:b", "postgres://app@host/x postgres://host:5432/x@y vite://a:b"),
        ("?next=https%3A%2F%2Fhost%2Fx%40y", "?next=https%3A%2F%2Fhost%2Fx%40y"),
        ("", ""),
    ],
)
def test_every_address_in_a_text(text: str, clean: str) -> None:
    assert without_credentials_in(text) == clean == without_credentials_in(clean)


LOCAL = "db://shop:shop123@localhost:5432/shop"


@pytest.mark.parametrize(
    ("goal", "kept"),
    [
        (f"Store the notes in {LOCAL}.", [LOCAL]),
        (f'Use "{LOCAL}?a=1", not db://a:pw1@127.0.0.1 or (redis://:pw@[::1]:6379)', [f"{LOCAL}?a=1", "db://a:pw1@127.0.0.1", "redis://:pw@[::1]:6379"]),
        ("db://a:p18@ss@localhost:5432/x", ["db://a:p18@ss@localhost:5432/x"]),
        # The host is another one, or the address names one further on.
        ("postgresql://a:pw14@localhost/x?host=/cloudsql/proj:region:inst", []),
        ("postgresql://a:pw15@localhost/x?host=prod.example", []),
        ("mongodb://a:pw12@localhost:27017,prod.example:27017/x mongodb://a:pw12@127.0.0.1,prod.example/x", []),
        ("db://a:pw@db.example/x db://a:pw@localhost.example.com/x db://a:pw@localhost@db.example/x", []),
        ("https://a:pw@localhost/x and db://localhost/x", []),
    ],
)
def test_the_local_databases_a_goal_names(goal: str, kept: list[str]) -> None:
    assert local_databases_in(goal) == kept


def test_only_the_coding_agent_is_sent_the_local_database_of_the_goal() -> None:
    """Masked there, the mask could be written into the app's configuration. A log's address is masked for it too."""
    prompt = f"Store the notes in {LOCAL}. The log: db://app:pw15real@localhost:5432/other {ADDRESS}"
    sent = masked_for_agent(prompt, [], keep=[LOCAL])
    assert LOCAL in sent and "pw15real" not in sent
    _shows_nothing(sent)
    assert "shop123" not in masked_for_agent(prompt, [])
    assert "shop123" not in masked_for_agent(prompt, ["shop123"], keep=[LOCAL])  # it is the password of `[auth]` too


# -- the app's address: refused, printed, kept ------------------------------------------------------------


@pytest.mark.parametrize("url", [f"htps://{USER}:{WORD}@host", f"{USER}:{WORD}@host", f"https:{USER}:{WORD}@host", f"https://{USER}:a/{WORD}@host", f"https://{USER}:{WORD} x@host", f"http://{USER}:{WORD}@[::1"])
def test_an_address_that_cannot_be_used_is_refused_without_its_password(tmp_path: Path, url: str) -> None:
    with pytest.raises(AppStartError) as refused, open_app(tmp_path, url):
        pass
    assert "--url must be the address of a running app" in str(refused.value)
    _shows_nothing(str(refused.value))


def test_the_app_is_opened_with_them_and_shown_without(tmp_path: Path) -> None:
    with open_app(tmp_path, ADDRESS) as running:
        assert running.url == ADDRESS and running.shown_url == CLEAN
        _shows_nothing(repr(running))


@pytest.mark.parametrize("url", [ADDRESS, f"http://{USER}:{WORD}@[::1"])
def test_the_refusal_to_test_a_remote_app_names_it_without_its_password(tmp_path: Path, url: str) -> None:
    out = CliRunner().invoke(cli, ["test", "it works", "--url", url, "--dir", str(tmp_path)])
    assert out.exit_code == 2 and "--allow-remote" in out.output and not isinstance(out.exception, ValueError)
    _shows_nothing(out.output)
    assert is_local_target(f"http://{USER}:{WORD}@127.0.0.1:3000")  # what is on this machine is still told by the host


# -- a replay ---------------------------------------------------------------------------------------------

UNREACHABLE = f'Page.goto: net::ERR_CONNECTION_REFUSED at {ADDRESS}\nCall log:\n  - navigating to "{ADDRESS}", waiting until "load"\n'


class _Observer:
    """Loads no page. Notes what it was told to open, and answers as Playwright's observer does."""

    def __init__(self, error: str | None = None) -> None:
        self.error, self.opened = error, []

    async def observe(self, url: str, **_kwargs: Any) -> BrowserObservation:
        self.opened.append(url)
        page = f'- link "Home":\n  - /url: {ADDRESS}'
        return BrowserObservation(
            url=url, success=self.error is None, error=self.error, ui_snapshot=page, html=f'<a href="{ADDRESS}/reports">Reports</a>',
            console_errors=[f"[error] Failed to parse URL from {ADDRESS}"],
        )


class _Checks(CheckRunner):
    """Runs no check. Notes the address the checks were to be run on."""

    def __init__(self) -> None:
        super().__init__()
        self.ran_on: list[str] = []

    async def run(self, url: str, checks: Any, *_args: Any, **_kwargs: Any) -> list[CheckResult]:
        self.ran_on.append(url)
        return [CheckResult(criterion_id=cid, passed=True) for cid, _check in checks]


def _session(tmp_path: Path, observer: _Observer) -> tuple[VerificationSession, _Checks]:
    project = copy_todo(tmp_path)
    checks = _Checks()
    session = VerificationSession(project, RunDir.create(project), verifier=Verifier(llm_provider=None, runner=checks))
    session.observer = observer  # type: ignore[assignment]
    return session, checks


@pytest.mark.anyio
async def test_the_checks_run_on_the_address_as_given_and_the_result_holds_none_of_it(tmp_path: Path) -> None:
    from contexer.contract import ContractStore
    from contexer.evidence.report import write_evidence

    observer = _Observer()
    session, checks = _session(tmp_path, observer)
    contract = ContractStore(session.project_dir).load("todo-basics")
    with open_app(session.project_dir, ADDRESS) as running:
        await session.observe(running)
        result = await session.verify(running, [contract])
    write_evidence(result, session.run)

    assert observer.opened == [ADDRESS] and checks.ran_on == [ADDRESS]  # so the sign-in works
    assert result.app_url == CLEAN and result.load is not None and result.load.url == CLEAN
    for name in ("result.json", "report.html"):
        kept = (session.run.path / name).read_text(encoding="utf-8")
        assert "staging.example.com" in kept
        _shows_nothing(kept)


@pytest.mark.anyio
async def test_an_app_that_cannot_be_reached_is_named_without_them(tmp_path: Path) -> None:
    session, _checks = _session(tmp_path, _Observer(error=f"Playwright navigation failed: {UNREACHABLE}"))
    with open_app(session.project_dir, ADDRESS) as running:
        result = await session.verify(running, [])
    assert any(f"Application unreachable at {CLEAN}" in reason for reason in result.decision.reasons)
    _shows_nothing(result.model_dump_json())


@pytest.mark.anyio
async def test_a_page_the_goal_names_is_opened_with_them_too(tmp_path: Path) -> None:
    observer = _Observer()
    session, _checks = _session(tmp_path, observer)
    with open_app(session.project_dir, ADDRESS) as running:
        await session.observe(running)
        found = await read_goal_pages(session, running, "The Reports page lists every report")
    assert len(observer.opened) == 2 and all(WORD in url for url in observer.opened)
    _shows_nothing(found.ui_snapshot)


class _LandedObserver(_Observer):
    """Says where the browser ended too, as a browser does: without the user name and password."""

    async def observe(self, url: str, **kwargs: Any) -> BrowserObservation:
        seen = await super().observe(url, **kwargs)
        return seen.model_copy(update={"landed_url": page_address(url)})


@pytest.mark.anyio
async def test_a_page_behind_a_link_is_opened_with_them_though_the_browser_says_where_it_is_without(tmp_path: Path) -> None:
    observer = _LandedObserver()
    session, _checks = _session(tmp_path, observer)
    with open_app(session.project_dir, ADDRESS) as running:
        await session.observe(running)
        found = await read_goal_pages(session, running, "The Reports page lists every report")
    assert observer.opened == [ADDRESS, f"{ADDRESS}/reports"]
    assert found.pages == ("/app", "/app/reports")  # a page of the app, not of another site
    _shows_nothing(found.ui_snapshot + found.line + found.warning)


def test_a_page_is_named_by_its_site_only_when_that_is_another_one() -> None:
    assert place(f"{CLEAN}/reports", ADDRESS, str) == place(f"{ADDRESS}/reports", CLEAN, str) == "/app/reports"
    assert place(f"https://{USER}:{WORD}@other.example/x", ADDRESS, str) == "other.example/x"


@pytest.mark.parametrize(
    ("ends", "read"),
    [
        ("https://staging.example.com:8443/onboarding?step=1", f"https://{USER}:{WORD}@staging.example.com:8443/onboarding?step=1"),
        ("https://other.example/onboarding", "https://other.example/onboarding"),  # they are for the app, and go to no other site
    ],
)
@pytest.mark.anyio
async def test_a_page_the_app_went_on_to_is_read_with_them_on_its_own_site_only(monkeypatch: pytest.MonkeyPatch, ends: str, read: str) -> None:
    from playwright.async_api import Error

    from contexer.observer import playwright as module

    opened: list[str] = []
    page = AsyncMock(on=Mock())
    page.new_context.return_value = page.new_page.return_value = page
    page.inner_text.return_value = page.content.return_value = ""

    def goes(url: str, **_kwargs: Any) -> None:
        opened.append(url)
        page.url = without_credentials(url)

    def title() -> str:
        if len(opened) == 1:
            page.url = ends  # a script sent the browser on while the page was read
            raise Error("Execution context was destroyed")
        return "App"

    async def at_once(*_args: Any) -> None:
        pass

    page.goto.side_effect, page.title.side_effect = goes, title
    monkeypatch.setattr(module, "chromium", lambda _headless: nullcontext(page))
    monkeypatch.setattr(module, "settled", at_once)
    monkeypatch.setattr(module, "capture_ui_snapshot", AsyncMock(return_value="- heading"))
    seen = await module.PlaywrightObserver().observe(ADDRESS, screenshot=False, patient=True)
    assert opened == [ADDRESS, read]
    assert (seen.url, seen.address, seen.landed_url) == (CLEAN, ADDRESS, page_address(ends))
    _shows_nothing(seen.model_dump_json())


@pytest.mark.parametrize("where", ["the address", "the project's secrets"])
@pytest.mark.anyio
async def test_the_error_of_a_preview_is_masked_before_it_is_cut(where: str) -> None:
    async def breaks(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("x" * 490 + f" {WORD} was refused")  # clean_error cuts at 500 characters

    runner = CheckRunner()
    runner.secrets = [WORD] if where == "the project's secrets" else []
    session: Any = SimpleNamespace(verify=breaks, verifier=SimpleNamespace(runner=runner), result=lambda _app, _done, decision, **_kwargs: decision)
    running: Any = SimpleNamespace(url=ADDRESS if where == "the address" else CLEAN)
    contract = ContractStore(Path(__file__).parents[1] / "bench" / "fixtures" / "todo" / "app").load("todo-basics")
    decision: Any = await preview_draft(session, running, contract)
    assert decision.outcome == "error" and WORD[:4] not in decision.reasons[0]


def test_a_result_read_back_from_before_this_is_shown_without_them() -> None:
    old = json.loads(RunResult(run_id="r", project_dir="p", started_at="now", decision={"outcome": "pass"}).model_dump_json())  # type: ignore[arg-type]
    old["app_url"] = ADDRESS
    assert RunResult.model_validate(old).app_url == CLEAN
    assert Tested(intent="g", outcome="no_bugs", app_url=ADDRESS).app_url == CLEAN


# -- one check --------------------------------------------------------------------------------------------


class _Page:
    """What ``_exercise`` needs of a page that does not load, or that is where ``url`` says."""

    def __init__(self, url: str = "about:blank", fails: str = "") -> None:
        self.url, self.fails, self.opened = url, fails, []

    def on(self, *_args: Any) -> None:
        pass

    async def goto(self, url: str, **_kwargs: Any) -> None:
        self.opened.append(url)
        if self.fails:
            raise RuntimeError(self.fails)


class _Context:
    def __init__(self, page: _Page) -> None:
        self.page = page
        self.pages: list[_Page] = []

    def on(self, *_a: Any) -> None:
        """Nothing happens here that is listened for."""

    async def new_page(self) -> _Page:
        return self.page


@pytest.mark.anyio
async def test_a_check_whose_page_does_not_load_names_it_without_them() -> None:
    page = _Page(fails=UNREACHABLE)
    check = Check(steps=[], expect=[Expectation(kind="title", contains="x")])
    result, _ = await CheckRunner()._exercise(_Context(page), ADDRESS, "c1", check)  # type: ignore[arg-type]
    assert page.opened == [ADDRESS]
    assert result.failed_step is not None and CLEAN in result.failed_step
    _shows_nothing(result.model_dump_json())


@pytest.mark.anyio
async def test_the_page_url_a_check_reads_and_reports_has_none() -> None:
    runner = CheckRunner()
    read = await runner._read(_Page(ADDRESS), Expectation(kind="url", equals=CLEAN))  # type: ignore[arg-type]
    assert read == CLEAN  # so `equals` is met by the address a person would write


def test_a_goto_keeps_the_sign_in_of_the_app_and_takes_no_other() -> None:
    assert _plain_address(ADDRESS, "/reports") == f"https://{USER}:{WORD}@staging.example.com:8443/reports"
    assert _plain_address(CLEAN, "/reports") == "https://staging.example.com:8443/reports"
    for value in ("https://other:one@staging.example.com:8443/x", "//other@staging.example.com:8443/x"):
        with pytest.raises(ValueError, match="user name"):
            _plain_address(ADDRESS, value)
        with pytest.raises(ValueError, match="user name"):
            _plain_address(CLEAN, value)
    with pytest.raises(ValueError, match="user name"):  # not even the app's own: a check is read by people and models
        _plain_address(ADDRESS, f"{ADDRESS}/x")


def test_a_redirect_is_seen_when_the_browser_drops_them_from_its_address() -> None:
    check = Check(steps=[], expect=[Expectation(kind="title", contains="x")])
    assert _redirect("/reports", "https://staging.example.com:8443/login", ADDRESS, check, False)[0] == "from /reports to /login"


@pytest.mark.anyio
async def test_the_replay_event_and_the_trace_leave_them_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []

    class Tracing:
        async def start(self, **_kwargs: Any) -> None:
            started.append("trace")

        async def stop(self, **_kwargs: Any) -> None:
            pass

    class Context(_Context):
        tracing = Tracing()

        async def add_init_script(self, *_args: Any) -> None:
            pass

    class Browser:
        version = "1"
        browser_type = type("Kind", (), {"name": "chromium"})()

        async def new_context(self, **_kwargs: Any) -> Context:
            return Context(_Page(fails=UNREACHABLE))

    class Launched:
        async def __aenter__(self) -> Browser:
            return Browser()

        async def __aexit__(self, *_exc: object) -> None:
            pass

    async def closed(*_args: Any, **_kwargs: Any) -> None:
        pass

    monkeypatch.setattr(runner_module, "chromium", lambda *_args: Launched())
    monkeypatch.setattr(runner_module, "close_browser", closed)
    check = Check(steps=[], expect=[Expectation(kind="title", contains="x")])
    told: list[Any] = []
    # A trace holds each request with its headers: kept by default for a check that fails, and an artifact in CI.
    await CheckRunner(trace="on-failure").run(ADDRESS, [("c1", check)], artifacts_dir=tmp_path, on_progress=told.append)
    assert started == [] and told[0].url == CLEAN
    await CheckRunner(trace="on-failure").run(CLEAN, [("c1", check)], artifacts_dir=tmp_path, on_progress=told.append)
    assert set(started) == {"trace"}


# -- what else is printed, kept or sent -------------------------------------------------------------------


def test_the_agents_prompts_and_transcripts_and_the_logs_have_none() -> None:
    masker = Masker()
    assert masker.text(f"Page: {ADDRESS}") == f"Page: {CLEAN}"
    assert masker.data({"error": [UNREACHABLE]})["error"][0].count(CLEAN) == 2
    assert clean_error(RuntimeError(UNREACHABLE)) == f"Page.goto: net::ERR_CONNECTION_REFUSED at {CLEAN}"


@pytest.mark.anyio
async def test_the_testers_browser_opens_with_them_and_says_where_it_is_without() -> None:
    session = BrowserSession(ADDRESS)
    assert session.url == ADDRESS and session._on_app(CLEAN)
    session._note_request(f"{ADDRESS}/api", 500)
    _shows_nothing(session._mask(f"it went to {ADDRESS}") + " ".join(session._failed_requests) + session._origin_text())


def test_a_reset_command_is_run_with_them_and_reported_without(tmp_path: Path) -> None:
    command = reset_command("echo {url} && exit 3", ADDRESS)
    assert ADDRESS in command
    problem = run_reset(command, tmp_path)
    assert problem is not None and CLEAN in problem
    _shows_nothing(problem)


def test_a_service_and_a_sign_in_page_are_described_without_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ready = f"http://{USER}:{WORD}@127.0.0.1:8787/health"
    said = describe_service(ServiceSettings(name="api", start="run-api", ready_url=ready))
    assert "http://127.0.0.1:8787/health" in said
    _shows_nothing(said)
    step = Step(action="goto", value="/")
    auth = AuthSettings(url=ADDRESS, steps=[step], expect=[Expectation(kind="title", contains="x")])
    _write(tmp_path, "contexer.toml", "")
    finding = _sign_in_finding(tmp_path, auth)
    assert finding is not None and CLEAN in finding.detail
    _shows_nothing(finding.detail)


@pytest.mark.anyio
async def test_a_browser_that_does_not_open_the_app_names_it_without_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.browser import tools

    async def started(*_args: Any) -> tuple[None, None]:
        return None, None

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(UNREACHABLE)

    session = BrowserSession(ADDRESS)
    monkeypatch.setattr(tools, "start_chromium", started)
    monkeypatch.setattr(session, "_open_page", refused)
    with pytest.raises(RuntimeError) as failed:  # `contexer test` puts its first line in result.json
        await session.start()
    assert CLEAN in str(failed.value)
    _shows_nothing(str(failed.value))


@pytest.mark.parametrize("ready", [f"http://{USER}:{WORD}@api.example.com/health", f"htp://{USER}:{WORD}@127.0.0.1/"])
def test_a_refused_ready_url_in_contexer_toml_is_quoted_without_them(tmp_path: Path, ready: str) -> None:
    _write(tmp_path, "contexer.toml", f'[[app.services]]\nname = "api"\nstart = "run-api"\nready_url = "{ready}"\n')
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(tmp_path)
    assert "ready_url must be an http address" in str(refused.value)
    _shows_nothing(str(refused.value))


@pytest.mark.parametrize("answer", ["refused", "500", "no json"])
def test_a_provider_that_does_not_answer_is_named_without_them(answer: str) -> None:
    import httpx

    from contexer.llm import discovery
    from contexer.llm.catalog import provider_spec

    def respond(request: httpx.Request) -> httpx.Response:
        if answer == "refused":
            raise httpx.ConnectError(f"cannot connect to {request.url}")
        return httpx.Response(500 if answer == "500" else 200, text="oops")

    with pytest.raises(discovery.DiscoveryError) as failed:
        discovery._get(f"{ADDRESS}/models", provider_spec("custom"), "k", httpx.MockTransport(respond))
    assert "staging.example.com" in str(failed.value)
    _shows_nothing(str(failed.value))


def test_an_opencode_server_that_does_not_answer_is_named_without_them() -> None:
    from contexer.opencode.exceptions import OpenCodeConnectionError

    failed = OpenCodeConnectionError(f"OpenCode server is not reachable at {ADDRESS}: refused", server_url=ADDRESS)
    _shows_nothing(f"{failed} {failed.server_url}")


def test_a_route_with_an_address_answers_a_request_that_carries_them() -> None:
    from contexer.verification.routes import Fixture, Route, _glob

    fixture = Fixture(path="a.json", status=200, headers={}, body=b"{}")
    pattern = "https://staging.example.com:8443/api/**"
    route = Route(pattern=pattern, kind="url", fixture=fixture, _glob=_glob(pattern))
    assert route.matches(f"https://{USER}:{WORD}@staging.example.com:8443/api/x", ADDRESS)


# -- the password without its address ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "values"),
    [
        ("https://name:pass%40word@host/x", ["pass%40word", "pass@word", "bmFtZTpwYXNzQHdvcmQ="]),
        ("https://name:password@host", ["password", "bmFtZTpwYXNzd29yZA=="]),
        ("https://admin:admin@host", ["YWRtaW46YWRtaW4="]),  # masking `admin` would spoil every text about an admin page
        ("https://name:pw@host", ["bmFtZTpwdw=="]),
        ("https://name:12345@host", ["bmFtZToxMjM0NQ=="]),
        # A token with no password is what a browser sends as the user name, with nothing after the colon.
        ("https://tok%2Den-4f1c@host/x", ["tok%2Den-4f1c", "tok-en-4f1c", "dG9rLWVuLTRmMWM6"]),
        ("https://token-4f1c:@host", ["token-4f1c", "dG9rZW4tNGYxYzo="]),
        ("https://admin@host", ["YWRtaW46"]),
        ("https://token-4f1c:x-oauth@host", ["x-oauth", "dG9rZW4tNGYxYzp4LW9hdXRo"]),  # with a password, the user name is no secret
        (CLEAN, []),
        ("", []),
    ],
)
def test_what_a_mask_has_to_know_of_an_address(address: str, values: list[str]) -> None:
    assert credential_values(address) == values


def _whole(address: str) -> list[str]:
    return [WORD, *credential_values(address)]


@pytest.fixture
def no_browser(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stand-ins for the page and the checks, for whole commands. The page shows the password without the address."""
    from contexer.observer.playwright import PlaywrightObserver

    page: dict[str, Any] = {"error": None, "opened": []}

    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        page["opened"].append(url)
        told = f"signed in with {' '.join(_whole(ADDRESS))} at {ADDRESS}"
        return BrowserObservation(
            url=url, success=page["error"] is None, error=page["error"], ui_snapshot=f'- heading "{told}"', html=f"<h1>{told}</h1>",
            visible_text=told, console_errors=[told],
        )  # fmt: skip

    async def run(_self: Any, url: str, checks: Any, *_args: Any, **_kwargs: Any) -> list[CheckResult]:
        page["opened"].append(url)
        return [CheckResult(criterion_id=cid, passed=True) for cid, _check in checks]

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)
    monkeypatch.setattr(CheckRunner, "run", run)
    return page


def _no_file_shows_it(project: Path) -> int:
    seen = 0
    for file in project.rglob("*"):
        if file.is_file():
            seen += 1
            held = file.read_bytes()
            assert not [word for word in _whole(ADDRESS) if word.encode() in held], file
    return seen


@pytest.mark.parametrize("error", [None, UNREACHABLE])
def test_a_whole_gate_prints_and_keeps_none_of_it(tmp_path: Path, no_browser: dict[str, Any], error: str | None) -> None:
    no_browser["error"] = error
    project = copy_todo(tmp_path)
    out = CliRunner().invoke(cli, ["verify", "--all", "--url", ADDRESS, "--dir", str(project)])
    assert ADDRESS in no_browser["opened"][0] and CLEAN in " ".join(out.output.split())
    assert out.exit_code == (0 if error is None else out.exit_code) and not isinstance(out.exception, (ValueError, TypeError))
    assert list((project / ".contexer" / "runs").glob("*/result.json")) and _no_file_shows_it(project) > 5
    assert not [word for word in _whole(ADDRESS) if word in out.output]


def test_a_whole_test_prints_and_keeps_none_of_it(tmp_path: Path, no_browser: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.browser import tools

    async def started(*_args: Any) -> tuple[None, None]:
        return None, None

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(UNREACHABLE)

    monkeypatch.setattr("contexer.cli.test_cli.build_model", lambda *_a, **_k: object())
    monkeypatch.setattr(tools, "start_chromium", started)
    monkeypatch.setattr(BrowserSession, "_open_page", refused)
    project = copy_todo(tmp_path)
    out = CliRunner().invoke(cli, ["test", "it counts", "--url", ADDRESS, "--allow-remote", "--dir", str(project), "--yes"])
    assert CLEAN in " ".join(out.output.split()), out.output
    assert _no_file_shows_it(project) > 5
    assert not [word for word in _whole(ADDRESS) if word in out.output]


@pytest.mark.anyio
async def test_a_run_masks_the_password_in_what_its_agents_are_sent(tmp_path: Path) -> None:
    from contexer.graph.context import RunContext

    context = RunContext.__new__(RunContext)
    context.project, context.url, context.guard = copy_todo(tmp_path), ADDRESS, None
    text = Masker(context.secrets()).text(f"the log says {' '.join(_whole(ADDRESS))}")
    assert not [word for word in _whole(ADDRESS) if word in text]


@pytest.mark.parametrize("address", ["https://token-4f1c@host", "https://token-4f1c:@host"])
def test_a_token_that_stands_alone_as_the_user_is_masked_in_a_result(address: str) -> None:
    said = CheckRunner().masker(address)(f"token-4f1c, Basic dG9rZW4tNGYxYzo= and {address}/x")
    assert "token-4f1c" not in said and "dG9rZW4tNGYxYzo" not in said and "https://host/x" in said


# -- the other places that show an address ----------------------------------------------------------------


@pytest.mark.anyio
async def test_a_goto_to_another_site_is_refused_with_the_sign_in_unsent() -> None:
    page = _Page()
    with pytest.raises(ValueError, match="another site"):
        await CheckRunner()._perform(page, Step(action="goto", value="https://elsewhere.example/x"), ADDRESS)  # type: ignore[arg-type]
    assert page.opened == []


def test_the_origin_of_two_spellings_of_the_address_is_the_same() -> None:
    from contexer.verification.access import _origin

    assert _origin(ADDRESS) == _origin(CLEAN) == ("https", "staging.example.com:8443")


def test_the_page_a_sign_in_ends_on_is_found_when_the_browser_drops_them(tmp_path: Path) -> None:
    session, checks = _session(tmp_path, _Observer())
    checks.signed_in_url = "https://staging.example.com:8443/home"
    with open_app(session.project_dir, ADDRESS) as running:
        assert session._signed_in_home(running) == "/home"


@pytest.mark.anyio
async def test_a_failed_sign_in_on_a_dev_server_names_the_address_without_them(tmp_path: Path) -> None:
    session, _checks = _session(tmp_path, _Observer())
    with open_app(session.project_dir, ADDRESS) as running:
        await session.observe(running)
        session.sign_in_error, running.kind = "wrong password", "dev"
        result = await session.verify(running, [])
    assert any(f"Contexer opened the app at {CLEAN};" in reason for reason in result.decision.reasons)
    _shows_nothing(result.model_dump_json())


@pytest.mark.anyio
async def test_a_failed_sign_in_says_where_the_browser_ended_without_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.verification.runner import SignInError

    class Browser:
        async def new_context(self, **_kwargs: Any) -> _Context:
            return _Context(_Page())

    class Launched:
        async def __aenter__(self) -> Browser:
            return Browser()

        async def __aexit__(self, *_exc: object) -> None:
            pass

    async def failed(*_args: Any, **_kwargs: Any) -> tuple[CheckResult, _Page]:
        return CheckResult(criterion_id="sign-in", passed=False, failed_step="expected more"), _Page(ADDRESS)

    async def nothing(*_args: Any, **_kwargs: Any) -> str:
        return ""

    monkeypatch.setattr(runner_module, "chromium", lambda *_args: Launched())
    monkeypatch.setattr(runner_module, "close_browser", nothing)
    monkeypatch.setattr(runner_module, "_alert_text", nothing)
    monkeypatch.setattr(CheckRunner, "_exercise", failed)
    with pytest.raises(SignInError) as refused:
        await CheckRunner().sign_in(ADDRESS, "/login", Check(steps=[], expect=[Expectation(kind="title", contains="x")]))
    assert f"the browser ended on {CLEAN}" in str(refused.value)
    _shows_nothing(str(refused.value))


@pytest.mark.anyio
async def test_the_observers_own_error_is_kept_without_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from playwright.async_api import Error

    from contexer.observer import playwright as module

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise Error(UNREACHABLE)

    monkeypatch.setattr(module, "chromium", broken)
    seen = await module.PlaywrightObserver().observe(ADDRESS)
    assert not seen.success and CLEAN in (seen.error or "")
    _shows_nothing(seen.error or "")


@pytest.mark.anyio
async def test_a_stubbed_route_allows_the_page_by_an_origin_without_them() -> None:
    from types import SimpleNamespace

    from contexer.verification.routes import _answer

    sent: dict[str, Any] = {}

    async def fulfill(**kwargs: Any) -> None:
        sent.update(kwargs)

    route = SimpleNamespace(describe=lambda: "a stub", kind="address", key="https://api.example.com/x", fixture=SimpleNamespace(headers={}, status=200, body=b""))
    asked = SimpleNamespace(request=SimpleNamespace(headers={}, method="GET", url="https://api.example.com/x"), fulfill=fulfill)
    await _answer(route, ADDRESS, [], asked)  # type: ignore[arg-type]
    assert sent["headers"]["access-control-allow-origin"] == "https://staging.example.com:8443"


@pytest.mark.anyio
async def test_a_replay_for_a_coding_agent_says_the_address_without_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_browser: dict[str, Any]) -> None:
    from contexer.contract import ContractStore
    from contexer.integrations import replay as module

    monkeypatch.setattr(module, "open_app", lambda project, _url, **_kwargs: open_app(project, ADDRESS))
    project = copy_todo(tmp_path)
    heard: list[Any] = []
    await module.replay(project, [ContractStore(project).load("todo-basics")], CheckRunner(), heard.append)
    assert CLEAN in " ".join(map(str, heard))
    _shows_nothing(" ".join(map(str, heard)))


def test_a_service_that_does_not_get_ready_is_named_without_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.appserver.services import Service, ServiceError

    service = Service.__new__(Service)
    service.settings = ServiceSettings(name="api", start="run-api", ready_url=f"http://{USER}:{WORD}@127.0.0.1:8787/health", ready_timeout=1)
    service.settings.ready_timeout = 0
    service.name, service.display, service._proc = "api", "run-api", None
    monkeypatch.setattr(Service, "_ready", lambda *_args: False)
    monkeypatch.setattr(Service, "log_tail", lambda *_args: "")
    monkeypatch.setattr(Service, "printed", lambda *_args: "")
    with pytest.raises(ServiceError) as late:
        service._wait_until_ready()
    assert "http://127.0.0.1:8787/health" in str(late.value)
    _shows_nothing(str(late.value))


def test_saved_endpoints_and_where_a_copy_came_from_are_shown_without_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    from rich.console import Console

    from contexer.agents.opencode_agent import OpenCodeAgent
    from contexer.cli import doctor_cli, setup_cli
    from contexer.cli.update_cli import detect
    from contexer.config.user import UserSettings

    assert detect(tmp_path, json.dumps({"url": f"{ADDRESS}.git"}), None, True).source == f"{CLEAN}.git"

    monkeypatch.setattr(setup_cli, "load_user_settings", lambda: UserSettings(provider="custom", model="m", base_url=ADDRESS))
    console = Console(file=io.StringIO(), width=300)
    setup_cli._show(console)
    said = console.file.getvalue()  # type: ignore[attr-defined]
    assert CLEAN in said
    _shows_nothing(said)

    monkeypatch.setenv("CUSTOM_API_KEY", "k-123456")
    monkeypatch.setattr("contexer.llm.chat.resolve_model", lambda *_a, **_k: type("Choice", (), {"spec": type("S", (), {"label": "Custom", "id": "custom"})(), "base_url": ADDRESS, "model": "m", "api_key": "k"})())
    monkeypatch.setattr(doctor_cli, "ask_provider", lambda _choice: [])
    monkeypatch.setattr(doctor_cli, "model_capabilities", lambda *_a, **_k: doctor_cli.ModelCapabilities(provider="custom", model="m"))
    found = " ".join(f"{f.detail}" for f in doctor_cli._model_findings("custom", "m"))
    assert f"answers at {CLEAN}" in found
    _shows_nothing(found)

    agent = OpenCodeAgent.__new__(OpenCodeAgent)
    agent._adapter, agent._server, agent._own_server, agent.start_server, agent.base_url = None, None, False, False, ADDRESS
    monkeypatch.setattr("contexer.agents.opencode_agent._healthy", lambda _url: False)
    with pytest.raises(RuntimeError) as none:
        agent._ensure_server(tmp_path)
    assert CLEAN in str(none.value)
    _shows_nothing(str(none.value))
