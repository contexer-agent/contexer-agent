"""#342: a draft names the page the browser ended on, and one made from a step somebody has to finish is not trusted.

Seen live on 0.11.0: the goal named `/dashboard/profile`, the app sent the test account to `/onboarding`, seven
checks were drafted from the onboarding form, and the output said "Drafted from: ... /dashboard/profile".

The two places a browser is started are replaced, so the commands run whole without one. In Chromium:
``test_observe_after_loading.py``.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import pytest
from playwright.async_api import Error as PlaywrightError
from typer.testing import CliRunner

from contexer.appserver import RunningApp
from contexer.cli import app as cli
from contexer.cli import gate_cli, issue_cli, run_approval, run_cli
from contexer.contract import ContractStore
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.evidence import RunDir
from contexer.gate import GateDecision, landing
from contexer.gate.grounding import Grounding, pages_in_goal, read_goal_pages
from contexer.gate.landing import place
from contexer.gate.session import VerificationSession
from contexer.observer import playwright as observer_module
from contexer.observer.models import BrowserObservation
from contexer.observer.network import page_address
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import MASK
from contexer.verification.runner import CheckRunner
from tests.fakes import AgentScript, submit
from tests.test_issue_flow import github  # noqa: F401  (the fake GitHub and a project with a remote)

GOAL = "On /dashboard/profile the name can be edited"
PASSWORD = "profile"  # a word of the page's path: masking must not make another page of it
AUTH_TOML = f"""[auth]
url = "/login"
steps = [
  {{ action = "fill", target = {{ label = "Email" }}, value = "demo@example.com" }},
  {{ action = "fill", target = {{ label = "Password" }}, value = "{PASSWORD}" }},
]
expect = [{{ kind = "visible", target = {{ role = "heading", name = "Dashboard" }} }}]
"""
CHECK = {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Loan"}}]}
CHECKS = [{"id": "loan", "description": "The loan heading is shown", "check": CHECK}]
DRAFT = json.dumps({"summary": "loan", "acceptance_criteria": CHECKS})
BOTH = "/dashboard/profile (the app sent the browser to /onboarding)"
NOT_FROM = "not made from /dashboard/profile"


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _prompt(model: Any) -> str:
    return model.prompts[0].replace(MASK, PASSWORD)  # a model is given no password, also where it is a word of a path


class _Browser:
    """An app as a browser finds it: where each path ends (``*``: every other one), and which pages were opened."""

    def __init__(self) -> None:
        self.sends: dict[str, str] = {}
        self.html: dict[str, str] = {}
        self.outline: dict[str, str] = {}
        self.opened: list[str] = []
        self.patient: list[bool] = []

    async def observe(self, url: str, *, patient: bool = False, **_k: Any) -> BrowserObservation:
        path = urlsplit(url).path or "/"
        first = not self.opened
        self.opened.append(path)
        self.patient.append(patient)
        landed = self.sends.get(path, path if first else self.sends.get("*", path))
        landed = landed if ":" in landed else url.removesuffix(path) + landed
        at = urlsplit(landed).path
        return BrowserObservation(url=url, landed_url=landed, ui_snapshot=self.outline.get(at, f'- heading "Shown at {at}"'), html=self.html.get(at, ""))


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> _Browser:
    """The app of the live run: signed in, every page of the dashboard is answered with the onboarding form."""
    fake = _Browser()
    fake.sends = {"/dashboard": "/onboarding", "/dashboard/profile": "/onboarding"}

    async def observe(_self: PlaywrightObserver, url: str, **kwargs: Any) -> BrowserObservation:
        return await fake.observe(url, **kwargs)

    async def signs_in(self: CheckRunner, base_url: str, *_a: Any, **_k: Any) -> dict[str, Any]:
        self.signed_in_url = f"{base_url.rstrip('/')}/dashboard"
        return {"cookies": [], "origins": []}

    async def passes(self: VerificationSession, app: Any, _contracts: Any, **_k: Any) -> Any:
        return self.result(app, [], GateDecision(outcome="pass", verified=1), require_approval=False)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)
    monkeypatch.setattr(CheckRunner, "sign_in", signs_in)
    monkeypatch.setattr(VerificationSession, "verify", passes)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    return fake


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "burry"
    folder.mkdir()
    (folder / "index.html").write_text("<!doctype html><title>Burry</title><h1>Burry</h1>", encoding="utf-8")
    (folder / "contexer.toml").write_text(AUTH_TOML, encoding="utf-8")
    return folder


def _invoke(*args: str, input: str | None = None) -> Any:
    return CliRunner().invoke(cli, [*args], env={"COLUMNS": "900"}, input=input)


# -- which redirects hold a draft, which are warned about, and which are only said -----------------------------


async def _read(project: Path, browser: _Browser, goal: str, *, auth: bool = True) -> Grounding:
    if not auth:
        (project / "contexer.toml").unlink()
    session = VerificationSession(project, RunDir.create(project))
    app = RunningApp(url="http://127.0.0.1:3000", kind="static")
    await session.observe_to_draft(app)
    return await read_goal_pages(session, app, goal)


def _verdict(seen: Grounding) -> str:
    return "held" if seen.held else "warned" if seen.warning else "said" if "sent the browser" in seen.line else "nothing"


NAME = "edit the name"
PICKER = "/select-org"
SIGNED_IN = [
    # A step somebody has to finish: held.
    (f"On /dashboard/profile {NAME}", {"/dashboard": "/onboarding", "*": "/onboarding"}, "held"),
    (f"On /dashboard/profile {NAME}", {"*": "/onboarding/step-1"}, "held"),
    (f"On /profile {NAME}", {"*": "/email/verify"}, "held"),
    (f"On /profile {NAME}", {"*": "/legal/accept"}, "held"),
    (f"On /profile {NAME}", {"*": "/billing"}, "held"),
    (f"On /projects {NAME}", {"*": "/organizations"}, "held"),
    (f"On /projects {NAME}", {"*": "/en/choose-a-workspace"}, "held"),
    ("After saving /profile the user is redirected", {"*": "/onboarding"}, "held"),
    ("After sign-in, /profile shows the loan amount", {"*": "/onboarding"}, "held"),  # signing in is not that step
    ("On /dashboard a chart is shown", {"/dashboard": "/dashboard/getting-started"}, "held"),
    (f"On /dashboard/profile {NAME}", {"*": "/onboarding/profile"}, "held"),  # the page's own name in the step
    ("On /orders/1 the total is shown", {"*": "/onboarding/step/1"}, "held"),
    # Signed in, and still sent to the sign-in: whatever the goal says of signing in or out.
    (f"On /profile {NAME}", {"*": "/login"}, "held"),
    ("On /profile there is a sign out button", {"*": "/login"}, "held"),
    # The goal has a word of the step, and does not ask for it.
    ("On /members a workspace member can be removed", {"*": "/select-workspace"}, "held"),
    ("On /settings the organization name can be edited", {"*": "/select-organization"}, "held"),
    ("On /invoices the amount to pay is shown", {"*": "/billing"}, "held"),
    ("On /invoices the payment terms are shown", {"*": "/accept-terms"}, "held"),
    ("On /profile the verified badge is shown", {"*": "/verify-email"}, "held"),
    ("The profile page shows my name", {"/dashboard": "/onboarding", "*": "/onboarding"}, "held"),  # no path, and the first page is one
    # The goal names the step, or its address.
    ("People who finished onboarding can edit /dashboard/profile", {"*": "/onboarding"}, "warned"),
    ("Sign in, then finish onboarding, and /profile shows the loan amount", {"*": "/onboarding"}, "warned"),
    ("The setup wizard opens before /reports", {"*": "/setup"}, "warned"),
    ("Without a plan /reports leads to the billing page", {"*": "/billing"}, "warned"),
    ("Upgrading the plan opens /reports", {"*": "/billing"}, "warned"),
    ("After choosing a workspace /reports is shown", {"*": "/select-workspace"}, "warned"),
    ("Whoever has not accepted the terms cannot open /reports", {"*": "/accept-terms"}, "warned"),
    ("Verify the e-mail, then open /reports", {"*": "/verify-email"}, "warned"),
    ("A person who is not done is sent from /profile to /onboarding", {"*": "/onboarding", "/onboarding": "/onboarding"}, "said"),
    # Another page, and no step: a page that does not exist yet, one that moved, one the account may not open.
    ("Add a /reports page", {"*": "/404"}, "warned"),
    ("Add a /reports page", {"*": "/error"}, "warned"),
    ("Add a /reports page", {"*": "/"}, "warned"),
    ("Add /admin/reports/weekly", {"*": "/admin/reports"}, "warned"),
    ("Add /admin/reports", {"*": "/admin/overview"}, "warned"),
    ("On /settings there is a theme switch", {"*": "/account"}, "warned"),
    ("On /profile the bio can be edited", {"*": "/users/42"}, "warned"),
    ("On /projects/new the name is required", {"*": "/projects/123/edit"}, "warned"),
    ("On /dashboard a chart is shown", {"/dashboard": "/acme"}, "warned"),
    ("On /pricing there are 3 plans", {"*": "/de/preise"}, "warned"),
    ("On /hr/staff a list is shown", {"*": "/it/staff"}, "warned"),  # two departments, not two languages
    ("On /me my name is shown", {"*": "/"}, "warned"),
    ("On /legal/imprint an address is shown", {"*": "/legal/terms"}, "warned"),  # a section the goal was in already
    ("On /pricing there are 3 plans", {"*": "https://shop.example/pricing"}, "warned"),
    ("On /pricing there are 3 plans", {"*": "https://shop.id/"}, "warned"),  # a country, not a sign-in
    ("On /login the password can be shown", {"/login": "/dashboard"}, "warned"),
    ("Add a /reports page", {"*": "/welcome"}, "warned"),
    # A page in a section that is called like a step.
    ("On /dashboard a chart is shown", {"/dashboard": "/workspaces/acme"}, "warned"),
    ("On /members a person can be removed", {"*": "/organization/people"}, "warned"),
    ("On /invoices a total is shown", {"*": "/billing/history"}, "warned"),
    ("On /basket an item can be removed", {"*": "/checkout/cart"}, "warned"),
    ("On /install the command can be copied", {"*": "/docs/setup"}, "warned"),
    # A default tab, a child page or a prefix, also where the words are those of a step.
    ("On /settings the theme can be changed", {"*": "/settings/billing"}, "said"),
    ("On /settings the theme can be changed", {"*": "/en/settings/general"}, "said"),
    ("On /docs there is a search box", {"*": "/docs/setup"}, "said"),
    ("On /docs there is a search box", {"*": "/docs/getting-started"}, "said"),
    ("On /handbook there is a search box", {"*": "/handbook/get-started"}, "said"),
    ("On /invoices a total is shown", {"*": "/billing/invoices"}, "said"),
    ("On /users a user can be renamed", {"*": "/auth/users"}, "said"),
    ("On /logs there is a filter", {"*": "/logs/error"}, "said"),
    ("On /dashboard/projects there is a filter", {"*": "/dashboard/acme/projects"}, "said"),
    ("On /dashboard a chart is shown", {"/dashboard": "/t/acme/dashboard"}, "said"),
    ("A chart is shown", {"/dashboard": "/acme/overview"}, "said"),  # no page is named, so none was missed
    # The same page.
    ("On /pricing there are 3 plans", {"*": "/pricing/"}, "nothing"),
    ("On /pricing there are 3 plans", {"*": "/en-US/pricing?plan=1#top"}, "nothing"),
    ("On /pricing there are 3 plans", {"*": "/zh-Hans/pricing"}, "nothing"),
    ("On /en/pricing there are 3 plans", {"*": "/pricing"}, "nothing"),
    ("On /Pricing.html there are 3 plans", {"*": "/pricing"}, "nothing"),
    ("On /pricing there are 3 plans", {"*": "https://localhost:3443/pricing"}, "nothing"),
    ("On /pricing there are 3 plans", {"*": "about:blank"}, "nothing"),
    ("On /shop/größe a table is shown", {"*": "/shop/gr%C3%B6%C3%9Fe"}, "nothing"),
    ("On /pricing there are 3 plans", {"*": "/pricing;jsessionid=1A530637"}, "nothing"),
    # Not a page of the app, so it is not opened: what the app would send it to says nothing.
    ("The </form> tag is missing on the contact page", {"*": "/login"}, "nothing"),
    ("POST /api/orders returns 201 and the order is listed", {"*": "/login"}, "nothing"),
    ("Opening /logout ends the session", {"*": "/login"}, "nothing"),
]
SIGNED_OUT = [
    (f"On /profile {NAME}", {"/": PICKER, "*": PICKER}, "held"),
    (f"On /profile {NAME}", {"/": "/two-factor-challenge", "*": "/two-factor-challenge"}, "held"),
    (f"On /profile {NAME}", {"/": "/connexion", "*": "/connexion"}, "held"),
    (f"On /profile {NAME}", {"/": "/users/sign_in", "*": "/users/sign_in"}, "held"),
    (f"On /profile {NAME}", {"*": "https://x.accounts.dev/sign-in"}, "held"),
    ("On /app a chart is shown", {"*": "/app/two-factor"}, "held"),
    ("A chart is shown", {"/": "/login"}, "held"),
    ("The error log on the first screen can be filtered", {"/": "/login"}, "held"),  # no "log on"
    ("A dollar sign in front of the price", {"/": "/login"}, "held"),  # and no "sign in"
    # Another site's sign-in, where only the host says that it is one.
    (f"On /profile {NAME}", {"*": "https://login.example.com/"}, "held"),
    ("A chart is shown", {"/": "https://accounts.example.com/en/"}, "held"),
    (f"On /profile {NAME}", {"*": "https://kc.example.com/realms/a/protocol/openid-connect/auth"}, "held"),
    ("On /pricing there are 3 plans", {"/": "/login"}, "said"),  # the page the goal names was seen
    # A page that is not there yet, in an app that sends whoever is not signed in to its sign-in.
    ("Add a public /pricing page", {"*": "/login"}, "warned"),
    ("Add a /forgot-password page that asks for an email", {"*": "/login"}, "warned"),
    # The goal is about signing in or out.
    ("Signing in with a valid password opens /dashboard", {"*": "/login"}, "warned"),
    ("Go to the login page, sign in, then /profile shows the name", {"*": "/login"}, "warned"),
    ("Only signed-in users can open /admin", {"*": "/login"}, "warned"),
    ("/admin requires a login", {"*": "/login"}, "warned"),
    ("Logging out on /dashboard returns the user to the start", {"*": "/login"}, "warned"),
    ("Signed-out visitors opening /admin end up at /login", {"*": "/login", "/login": "/login"}, "said"),
    ("Add a /register page", {"*": "/login"}, "warned"),
    ("Add a sign-up wizard with three steps at /register", {"/": "/login", "*": "/login"}, "warned"),
    # The goal is about what the sign-in page itself is for (#380).
    # The words can be about a record too, so it is always said where the checks were made from.
    ("Users can register", {"/": "/login"}, "warned"),
    ("Users can register", {"/": "https://accounts.example.com/"}, "warned"),
    ("Visitors can register with an email and a password", {"/": "/login"}, "warned"),
    ("Visitors can register with name, email and password", {"/": "/login"}, "warned"),
    ("Users can register using their Google account", {"/": "/login"}, "warned"),
    ("Register with a used email: an error is shown", {"/": "/login"}, "warned"),
    ("As a new user I want to register so that I can save my loans", {"/": "/login"}, "warned"),
    ("Add a registration form with name, email and password", {"/": "/login"}, "warned"),
    ("A visitor can create an account with an email and a password", {"/": "/login"}, "warned"),
    ("Visitors can create an account", {"/": "/login"}, "warned"),
    ("Add a forgot password link under the password field", {"/": "/login"}, "warned"),
    ("Whoever forgot their password can ask for a new one", {"/": "/login"}, "warned"),
    ("People can reset their password by email", {"/": "/login"}, "warned"),
    ("Visitors can sign up and then register", {"/": "/login"}, "said"),  # "sign up" leaves no doubt, as before
    # The same words about something in the app: still held.
    ("Members can register, edit and delete items", {"/": "/login"}, "held"),
    ("Staff can register with a badge number for a shift", {"/": "/login"}, "held"),
    ("Staff can register with a password entry for the vault", {"/": "/login"}, "held"),
    ("Admins can create an account for a client and set its password", {"/": "/login"}, "held"),
    ("The vault shows forgotten passwords", {"/": "/login"}, "held"),
    ("Add a registration form for patients", {"/": "/login"}, "held"),
    ("Users can register a new loan", {"/": "/login"}, "held"),
    ("Users can register and approve loans", {"/": "/login"}, "held"),
    ("The cash register shows the total", {"/": "/login"}, "held"),
    ("The teacher opens the attendance register.", {"/": "/login"}, "held"),
    ("Registered users are listed by name", {"/": "/login"}, "held"),
    ("The vehicle registration is shown", {"/": "/login"}, "held"),
    ("An admin can create an account for a customer", {"/": "/login"}, "held"),
    ("An admin can reset the password of a user", {"/": "/login"}, "held"),
    ("The password is changed in the settings", {"/": "/login"}, "held"),
    ("Users can register", {"/": "/onboarding"}, "held"),  # another step than the sign-in
]


@pytest.mark.parametrize(("auth", "goal", "sends", "verdict"), [(True, *c) for c in SIGNED_IN] + [(False, *c) for c in SIGNED_OUT])
@pytest.mark.anyio
async def test_what_a_redirect_does_to_a_draft(
    project: Path, browser: _Browser, auth: bool, goal: str, sends: dict[str, str], verdict: str
) -> None:
    browser.sends = sends
    assert _verdict(await _read(project, browser, goal, auth=auth)) == verdict


@pytest.mark.parametrize(("between", "counts"), [(100, True), (300, False)])
def test_a_password_far_from_the_form_is_not_looked_for(between: int, counts: bool) -> None:
    """The look ahead has a bound: without one a goal of 54,000 characters took seconds to read."""
    goal = f"Add a registration form {'x' * between} password"
    assert landing.about(goal, landing.SIGN_IN, "http://a/login") is counts


@pytest.mark.anyio
async def test_what_is_said_of_a_draft_from_the_sign_in_page(project: Path, browser: _Browser) -> None:
    browser.sends = {"/": "/login"}
    seen = await _read(project, browser, "Users can register", auth=False)
    assert seen.warning == (
        "These checks were made from the app's sign-in page (/login). If the goal is about a page behind it, set up [auth] in contexer.toml."
    )
    assert not seen.held and seen.sign_in is None


@pytest.mark.parametrize(("lands", "goal", "verdict"), [
    ("/onboarding", "The profile page shows my name", "held"),
    ("/onboarding", "The onboarding asks for a name", "nothing"),
    ("/login", "The profile page shows my name", "nothing"),  # a sign-in that stays on its own address
    ("/setup", "The profile page shows my name", "nothing"),  # it may be a section
    ("/dashboard", "The profile page shows my name", "nothing"),
])
@pytest.mark.anyio
async def test_the_sign_in_itself_ends_on_a_step(
    project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, lands: str, goal: str, verdict: str
) -> None:
    """No redirect is seen then: the page that is opened after the sign-in is the step (#380)."""

    async def signs_in(self: CheckRunner, base_url: str, *_a: Any, **_k: Any) -> dict[str, Any]:
        self.signed_in_url = f"{base_url.rstrip('/')}{lands}"
        return {"cookies": [], "origins": []}

    monkeypatch.setattr(CheckRunner, "sign_in", signs_in)
    browser.sends = {}
    seen = await _read(project, browser, goal)
    assert _verdict(seen) == verdict
    assert seen.line == f"Drafted from: {lands} (after sign-in)"


@pytest.mark.anyio
async def test_a_redirect_of_an_app_under_a_base_path(project: Path, browser: _Browser) -> None:
    (project / "contexer.toml").unlink()
    session = VerificationSession(project, RunDir.create(project))
    app = RunningApp(url="http://127.0.0.1:3000/shop", kind="static")
    browser.sends = {"/shop/reports": "/shop/account"}
    await session.observe_to_draft(app)
    seen = await read_goal_pages(session, app, "On /reports a total is shown")
    assert browser.opened == ["/shop", "/shop/reports"]
    assert _verdict(seen) == "warned" and "If /account is the page you mean" in seen.warning  # as a goal names it: below the base
    browser.sends = {"/shop/reports": "/shop"}
    home = await read_goal_pages(session, app, "On /reports a total is shown")
    assert _verdict(home) == "warned" and "name it in the goal" not in home.warning  # "/shop" in a goal is /shop/shop
    browser.sends = {"/shop/reports": "/shop/account"}
    again = await read_goal_pages(session, app, "On /reports, which leads to /account, a total is shown")
    assert "not made from" not in again.warning


def test_what_is_a_page_in_a_goal() -> None:
    assert pages_in_goal("On /reports, /a.b/c and (/index.php) there is a total") == ["/reports", "/a.b/c", "/index.php"]
    for other in (
        "The </form> tag", "Use @/components/Button", "~/config/app", "/users/[id]/edit", "/users/:id shows",
        "/orders/items/[id]", "/shop/orders/{id}/edit", "/a/b/c/:id",  # not read as /orders (#380)
        "/src/app/reports/page.tsx", "Error at /home/runner/server.js", "GET /api/orders", "/api",
    ):  # fmt: skip
        assert pages_in_goal(other) == [], other


@pytest.mark.anyio
async def test_a_path_that_signs_out_is_not_opened(project: Path, browser: _Browser) -> None:
    browser.sends = {}
    await _read(project, browser, "After /logout, /reports is closed")
    assert browser.opened == ["/dashboard", "/reports"]


@pytest.mark.parametrize(("lands", "verdict"), [("/onboarding", "held"), ("/users/42", "said")])
@pytest.mark.anyio
async def test_a_page_behind_a_link_the_goal_names(project: Path, browser: _Browser, lands: str, verdict: str) -> None:
    browser.sends, browser.html = {"/reports": lands}, {"/dashboard": '<a href="/reports">Reports</a>'}
    assert _verdict(await _read(project, browser, "The reports page has a total")) == verdict
    assert browser.opened == ["/dashboard", "/reports"]


@pytest.mark.parametrize("lands", ["/onboarding", "/invite/Ab3dEf9h"])
@pytest.mark.anyio
async def test_the_address_of_a_link_is_said_like_every_other(project: Path, browser: _Browser, lands: str) -> None:
    browser.sends, browser.html = {"/invite/Ab3dEf9h": lands}, {"/dashboard": '<a href="/invite/Ab3dEf9h">Invite</a>'}
    seen = await _read(project, browser, "The invite page shows who asked")
    assert browser.opened == ["/dashboard", "/invite/Ab3dEf9h"]
    assert "/invite/…" in seen.line and "/invite/…" in seen.ui_snapshot
    assert ("not made from /invite/…" in seen.warning) == (lands == "/onboarding")
    assert "Ab3dEf9h" not in seen.line + seen.warning + seen.ui_snapshot.replace('"Shown at /invite/Ab3dEf9h"', "")


@pytest.mark.anyio
async def test_links_are_read_against_the_page_they_are_on(project: Path, browser: _Browser) -> None:
    link = '<a href="reports">Reports</a>'
    browser.sends, browser.html = {"/dashboard": "/acme/home"}, {"/acme/home": link}
    await _read(project, browser, "The reports page has a total")
    assert browser.opened == ["/dashboard", "/acme/reports"]
    browser.opened, browser.sends = [], {"/dashboard": "https://other.example/authorize"}  # none of the app's own
    browser.html = {"/authorize": link}
    seen = await _read(project, browser, "The reports page has a total")
    assert "other.example/authorize" in seen.line and "name it in the goal" not in seen.warning  # it cannot be named there
    assert browser.opened == ["/dashboard"]


# -- what is said of an address --------------------------------------------------------------------------------


def test_an_address_is_kept_without_what_it_can_carry() -> None:
    assert page_address("http://u:pw@a:80/o'brien?token=S#x") == "http://a:80/o'brien"
    assert page_address("http://a/x#access_token=S") == "http://a/x"
    app = "http://127.0.0.1:3000"
    said = {
        "/onboarding": "/onboarding", "": "/", "/invite/abcdefgh": "/invite/…", "/reset-password/a1b2": "/reset-password/…",
        "/magic-link/x/y": "/magic-link/…/…", "/u/sam@example.com": "/u/…", "/u/sam%40example.com": "/u/…", "/s3cret/x": "/***/x",
        "/users/6f1c2f8e-7f0a-4a39-9f0e-0b7f6f1c2f8e": "/users/…",
    }  # fmt: skip
    for path, shown in said.items():
        assert place(app + path, app, lambda text: text.replace("s3cret", "***")) == shown
    assert place("http://127.0.0.1:4000/login", app, str) == "127.0.0.1:4000/login"


@pytest.mark.anyio
async def test_the_record_of_the_first_page_is_masked(project: Path, browser: _Browser) -> None:
    session = VerificationSession(project, RunDir.create(project))
    browser.sends = {"/dashboard": f"/{PASSWORD}/sam@example.com/home"}
    app = RunningApp(url="http://127.0.0.1:3000", kind="static")
    load = await session.observe(app)
    assert load.landed_url == f"http://127.0.0.1:3000/{MASK}/…/home"
    assert browser.patient == [False]  # a replay does not wait as a draft does


# -- the commands: exit code and text --------------------------------------------------------------------------


def test_contract_draft_names_both_pages_and_warns(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    result = _invoke("contract", "draft", GOAL, "--dir", str(project))
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert f"Drafted from: /dashboard (after sign-in; the app sent the browser to /onboarding), {BOTH}" in out
    assert out.index("Drafted from:") < out.index(NOT_FROM) < out.index("Definition of done")
    assert "[app] reset" in out  # what to do about it
    assert browser.patient == [True, True]
    # The model is given the page as the page it is, once.
    prompt = _prompt(model)
    assert "Page address: /onboarding" in prompt and "The page at /dashboard/profile:" not in prompt
    assert prompt.count("Shown at /onboarding") == 1 and "The app answered /dashboard/profile with the page at /onboarding" in prompt


def test_what_the_warning_says_to_do_works(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    browser.sends = {"/dashboard/profile": "/account"}
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT))
    out = _plain(_invoke("contract", "draft", GOAL, "--dir", str(project)).output)
    assert "If /account is the page you mean, name it in the goal." in out
    assert "expected when /dashboard/profile is not there yet, or when the goal is about being sent there." in out
    out = _plain(_invoke("contract", "draft", f"{GOAL}, where /account is opened", "--dir", str(project)).output)
    assert "/dashboard/profile (the app sent the browser to /account)" in out and "not made from" not in out


@pytest.mark.parametrize("sent_on", [True, False])
def test_verify_goal_reads_the_page_the_goal_names(
    project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, sent_on: bool
) -> None:
    browser.sends = browser.sends if sent_on else {}
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    result = _invoke("verify", GOAL, "--dir", str(project), "--json")
    said, reasons = _plain(result.stderr), " ".join(json.loads(result.stdout)["decision"]["reasons"])
    assert browser.patient == [True, True]
    if sent_on:  # never a pass on checks that were made from a step
        assert result.exit_code == 2 and NOT_FROM in reasons and "/onboarding" in reasons
        assert BOTH in said and NOT_FROM in said
    else:
        assert result.exit_code == 0 and "Drafted from: /dashboard (after sign-in), /dashboard/profile" in said
        assert "Shown at /dashboard/profile" in _prompt(model)


@pytest.fixture(params=[False, True], ids=["the drafting model", "the Intent agent"])
def run(request: pytest.FixtureRequest, project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> Callable[..., Any]:
    """`contexer run GOAL` up to the approval, with either way of drafting."""
    crew = request.param
    model = AgentScript(intent=[submit(behaviours=["The loan is shown"], checks=CHECKS)] * 2)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None if crew else fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model if crew else None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    return lambda *args, input=None: _invoke("run", *args, "--dir", str(project), "--agent", "scripted", "--model", str(turns), input=input)


def _only(project: Path) -> Any:
    [stored] = ContractStore(project).list()
    return stored


@pytest.mark.parametrize("args", [("--yes",), ()], ids=["--yes", "no terminal"])
def test_run_does_not_go_on_unread_with_checks_made_from_a_step(
    run: Callable[..., Any], project: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    monkeypatch.setattr(run_cli, "is_interactive", lambda: bool(args))
    result = run(GOAL, *args)
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert BOTH in out and NOT_FROM in out
    assert "--yes does not approve" in out and "Or pass --yes" not in out
    assert f"contexer contract approve {_only(project).id}" in out
    assert _only(project).status == "draft"


def test_run_at_a_terminal_asks_a_second_time(run: Callable[..., Any], project: Path) -> None:
    result = run(GOAL, input="y\nn\n")
    out = _plain(result.output)
    assert result.exit_code == 2, result.output
    assert out.index(NOT_FROM) < out.index(run_approval.APPROVE_QUESTION) < out.index(run_approval.ELSEWHERE_QUESTION)
    assert "goal names" not in run_approval.ELSEWHERE_QUESTION  # it may name none
    assert _only(project).status == "draft"


def test_run_yes_goes_on_after_a_warning(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    browser.sends = {"/reports": "/"}
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)

    def built(*_a: Any, **_k: Any) -> Any:
        raise NotImplementedError("the run")

    monkeypatch.setattr(run_cli, "execute_graph", built)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    result = _invoke("run", "Add a /reports page", "--dir", str(project), "--yes", "--agent", "scripted", "--model", str(turns))
    assert isinstance(result.exception, NotImplementedError), result.output
    assert _only(project).approval.by == AUTOMATIC_APPROVAL
    assert "not made from /reports" in _plain(result.output)


@pytest.mark.parametrize("crew", [False, True], ids=["the drafting model", "the Intent agent"])
def test_issue_draft_posts_the_checks_with_the_warning(
    github: Any, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, crew: bool  # noqa: F811
) -> None:
    """A person with write access reads the comment before anything is built, so nothing is refused."""
    fake, root = github
    (root / "contexer.toml").write_text(AUTH_TOML, encoding="utf-8")
    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_: fake_llm(DRAFT))
    monkeypatch.setattr(issue_cli, "issue_goal", lambda _issue: GOAL)
    model = AgentScript(intent=[submit(behaviours=["The loan is shown"], checks=CHECKS)])
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model if crew else None)
    monkeypatch.setattr(issue_cli, "crew_models", lambda *_a, **_k: {})

    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])

    assert result.exit_code == 0, result.output
    said = fake.comments[-1]["body"]
    assert "contexer:draft" in said and "> ⚠️ These checks were not made from" in said and "to /onboarding" in said
    assert browser.opened == (["/dashboard"] if crew else ["/dashboard", "/dashboard/profile"])


def test_the_note_of_an_issue_draft_comes_before_the_warning(
    github: Any, browser: _Browser, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """What is posted by the second job is cut at 600 characters, and the note says whether the checks are of use."""
    fake, root = github
    (root / "contexer.toml").write_text(AUTH_TOML, encoding="utf-8")
    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_: None)
    monkeypatch.setattr(issue_cli, "issue_goal", lambda _issue: GOAL)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(issue_cli, "crew_models", lambda *_a, **_k: {})
    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])
    assert result.exit_code == 0, result.output
    said = fake.comments[-1]["body"]
    assert 0 < said.index("simple rules") < said.index("not made from")


# -- the observer, on a clock that only the page's own waits move ----------------------------------------------


class _Page:
    """A page whose requests begin and end by a script: ``(at, "begins" or "ends", path, type)``, a GET if no method is said."""

    main_frame = "main"

    def __init__(self, script: list[tuple[float, str, str, str]], shows: str = "Loading", quiet_at: float | None = None) -> None:
        self.now, self.script, self.shows, self.quiet_at = 0.0, sorted(script), shows, quiet_at
        self.told: dict[str, Callable[[Any], None]] = {}
        self.requests: dict[str, list[Any]] = {}

    def on(self, event: str, told: Callable[[Any], None]) -> None:
        self.told[event] = told

    def monotonic(self) -> float:
        return self.now

    def _until(self, moment: float) -> None:
        while self.script and self.script[0][0] <= moment:
            self.now, what, path, kind = self.script.pop(0)
            if what == "begins":
                method, _, at = path.rpartition(" ")
                url = at if "://" in at else f"http://app{at}"
                request = Mock(method=method or "GET", url=url, resource_type=kind, frame="main")
                self.requests.setdefault(path, []).append(request)
                self.told["request"](request)
            else:
                self.told["requestfinished"](self.requests[path].pop(0))
        self.now = moment

    async def wait_for_timeout(self, ms: float) -> None:
        self._until(self.now + ms / 1000)

    async def wait_for_load_state(self, _state: str, timeout: float) -> None:
        if self.quiet_at is None or self.quiet_at > timeout / 1000:
            self._until(self.now + timeout / 1000)
            raise PlaywrightError("Timeout")
        self._until(self.quiet_at)

    async def evaluate(self, _script: str) -> str:
        return self.shows


def _asks(path: str, *spans: tuple[float, float]) -> list[tuple[float, str, str, str]]:
    return [x for begins, ends in spans for x in ((begins, "begins", path, "fetch"), (ends, "ends", path, "fetch"))]


def _polls(every: float, takes: float, path: str = "/tick") -> list[tuple[float, str, str, str]]:
    return [x for n in range(60) for x in _asks(path.format(n), (0.4 + n * every, 0.4 + n * every + takes))]


def _open(kind: str, path: str = "/x") -> list[tuple[float, str, str, str]]:
    return [(0.4, "begins", path, kind)]


COLD = [*_asks("/me", (0.4, 8.0)), *_asks("/onboarding", (8.1, 13.0))]
FOURTH_IS_SLOW = ((0.4, 0.6), (0.4, 0.7), (0.4, 0.8), (1.0, 13.0))


@pytest.mark.parametrize(
    ("script", "shows", "quiet_at", "least", "most"),
    [
        ([], "Hi", 0.7, 0.9, 1.7),
        (COLD, "Loading", None, 13.5, 14.3),  # a slow answer, and what the app asks for because of it
        (_polls(0.4, 0.05), "Feed", None, 6.0, 7.0),
        (_polls(2.5, 2.1), "Feed", None, 6.0, 10.5),
        (_asks("/me", (0.4, 12.4)), "Loading", None, 12.9, 13.7),
        (_asks("POST /graphql", *FOURTH_IS_SLOW), "Loading", None, 13.5, 14.3),  # one address for every question
        (_asks("/data", *FOURTH_IS_SLOW), "Feed", None, 6.0, 7.0),
        (_asks("/data", *FOURTH_IS_SLOW), "", None, 13.5, 14.3),  # no poll while the page shows nothing
        (_open("fetch"), "Chat", None, 16.0, 16.8),  # a stream that stays open, on a page that is there
        (_polls(0.4, 0.05, "/part/{}"), "Player", None, 16.0, 16.8),  # a new address each time
        (_open("fetch"), "", None, 30.0, 30.8),  # a stream on a page that shows nothing yet
        (_open("image"), "Hi", None, 6.0, 7.0),
        (_open("ping"), "Hi", None, 6.0, 7.0),
        (_open("script", "https://tracker.example/t.js"), "Hi", None, 6.0, 7.0),
    ],
    ids=[
        "quiet", "cold", "fast poll", "slow poll", "one slow answer", "GraphQL", "poll", "poll on a blank page", "stream", "parts",
        "blank", "image", "ping", "another site",
    ],
)
@pytest.mark.anyio
async def test_how_long_a_draft_waits_for_a_page(
    monkeypatch: pytest.MonkeyPatch, script: list[Any], shows: str, quiet_at: float | None, least: float, most: float
) -> None:
    page: Any = _Page(script, shows, quiet_at)
    monkeypatch.setattr(observer_module, "time", page)
    await observer_module.settled(page, observer_module.Answers(page, "http://app/"), 30.0)
    assert least <= page.now <= most


@pytest.mark.parametrize("left_at", ["title", "snapshot", "screenshot", "crash", "gone"])
@pytest.mark.anyio
async def test_a_page_that_is_left_while_it_is_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, left_at: str) -> None:
    opened: list[str] = []
    page = AsyncMock(on=Mock())
    page.new_context.return_value = page.new_page.return_value = page
    page.inner_text.return_value = page.content.return_value = ""

    def goes(url: str, **_k: Any) -> None:
        page.url = url
        opened.append(url)
        if left_at == "gone" and len(opened) == 2:
            raise PlaywrightError(f"net::ERR_CONNECTION_REFUSED at {url}")

    def reads(what: str, result: Any) -> Any:
        def read(*_a: Any, **_k: Any) -> Any:
            if what == {"gone": "title"}.get(left_at, left_at) and len(opened) == 1:
                page.url = "http://app/onboarding?token=S"
            if what == "title" and (page.url != opened[-1] or left_at == "crash"):
                raise PlaywrightError("Execution context was destroyed")
            return result() if callable(result) else result

        return read

    page.wait_for_timeout = lambda ms: asyncio.sleep(ms / 1000)
    page.goto.side_effect = goes
    page.title.side_effect = reads("title", "App")
    page.screenshot.side_effect = reads("screenshot", b"png")
    snapshot = AsyncMock(side_effect=reads("snapshot", lambda: f"Shown at {urlsplit(opened[-1]).path}"))
    monkeypatch.setattr(observer_module, "chromium", lambda _headless: nullcontext(page))
    monkeypatch.setattr(observer_module, "capture_ui_snapshot", snapshot)
    seen = await PlaywrightObserver().observe("http://app/", screenshot_dir=tmp_path, patient=True)

    if left_at in ("crash", "gone"):
        assert not seen.success and len(opened) == (1 if left_at == "crash" else 2)
        assert "token" not in str(seen.error)
        return
    ended = "/" if left_at == "screenshot" else "/onboarding"
    assert seen.success and seen.url == "http://app/"
    assert (seen.landed_url, seen.ui_snapshot) == (f"http://app{ended}", f"Shown at {ended}")
    assert (seen.screenshot_path is None) == (left_at == "screenshot")  # none, rather than one of another page
