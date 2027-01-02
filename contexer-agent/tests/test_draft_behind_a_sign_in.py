"""#407: a draft for a page behind a sign-in, in a project without `[auth]`, stops before a model is asked.

Seen live on 0.11.1, and what a new user tries first: `contexer init`, then `contract draft` with a goal on a page behind
the sign-in. It took seven minutes and gave nine checks of which none could work, all made from the sign-in page.

The browser is replaced as in ``test_redirected_page.py``.
"""

from __future__ import annotations

import json
import time
import tomllib
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from contexer.appserver import RunningApp
from contexer.cli import gate_cli, run_cli
from contexer.config.project import AuthSettings
from contexer.contract import ContractStore
from contexer.evidence import RunDir
from contexer.gate import GateDecision
from contexer.gate.behind_sign_in import SignInPage, ended_on_the_sign_in
from contexer.gate.grounding import read_goal_pages
from contexer.gate.session import VerificationSession
from contexer.observer import playwright as observer_module
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import MASK, CheckResult
from tests.fakes import AgentScript, submit
from tests.test_redirected_page import CHECKS, DRAFT, _Browser, _invoke, _plain, _read, browser, project  # noqa: F401  (the fixtures: a fake browser and a project)

GOAL = "On /dashboard/profile the name can be edited"
FORM = """- heading "Welcome back" [level=1]
- button "Continue with Google"
- textbox "Search the docs"
- textbox "Work email":
  - /placeholder: you@example.com
- textbox "Password"
- button "Show password"
- button "Sign in"
- button "Continue with GitHub\""""


@pytest.fixture
def signed_out(project: Path, browser: _Browser) -> _Browser:  # noqa: F811
    """The live case: no `[auth]`, a public first page, and every page of the dashboard is answered with the sign-in."""
    (project / "contexer.toml").unlink()
    browser.sends = {"/dashboard/profile": "/login"}
    browser.outline = {"/login": FORM}
    return browser


@pytest.mark.parametrize(("goal", "sends", "asked"), [
    (GOAL, {"/dashboard/profile": "/login"}, "/dashboard/profile"),
    (GOAL, {"/": "/login", "*": "/login"}, "/dashboard/profile"),
    ("A chart of the loans is shown", {"/": "/login"}, "/"),  # it names no page, and the first one is the sign-in
    ("Add a public /pricing page", {"*": "/login"}, "/pricing"),  # not there yet; nothing tells it from one behind the sign-in
    (GOAL, {"*": "https://x.accounts.dev/sign-in"}, "/dashboard/profile"),
    # The goal is about signing in, the page it names was seen, or the step is another one: as before.
    ("Signing in with a valid password opens /dashboard", {"*": "/login"}, ""),
    ("On /login the password can be shown", {"*": "/login"}, ""),
    ("Users can register", {"/": "/login"}, ""),
    ("Add a forgot password link under the password field", {"/": "/login"}, ""),
    ("Add a /forgot-password page that asks for an email", {"/": "/login", "*": "/login"}, ""),
    ("Users can register a new loan", {"/": "/login"}, "/"),
    ("Signed-out visitors opening /admin end up at /login", {"*": "/login"}, ""),
    ("On /pricing there are 3 plans", {"/": "/login"}, ""),
    (GOAL, {"*": "/onboarding"}, ""),
    (GOAL, {}, ""),
])
@pytest.mark.anyio
async def test_when_a_draft_needs_a_sign_in(project: Path, browser: _Browser, goal: str, sends: dict[str, str], asked: str) -> None:  # noqa: F811
    browser.sends = sends
    seen = await _read(project, browser, goal, auth=False)
    assert (seen.sign_in.asked if seen.sign_in else "") == asked


@pytest.mark.anyio
async def test_an_account_that_is_set_up_is_another_matter(project: Path, browser: _Browser) -> None:  # noqa: F811
    browser.sends = {"*": "/login"}
    seen = await _read(project, browser, GOAL)
    assert seen.sign_in is None and seen.held


@pytest.mark.anyio
async def test_a_sign_in_that_failed_is_not_called_missing(project: Path, browser: _Browser) -> None:  # noqa: F811
    browser.sends = {"*": "/login"}
    session, app = VerificationSession(project, RunDir.create(project)), RunningApp(url="http://127.0.0.1:3000", kind="static")
    session.sign_in_error = "the password was refused"
    await session.observe(app)
    assert (await read_goal_pages(session, app, GOAL)).sign_in is None


# -- what is said ----------------------------------------------------------------------------------------------


def _auth(example: str) -> AuthSettings:
    return AuthSettings.model_validate(tomllib.loads(example)["auth"])


def test_the_example_has_the_address_and_the_fields_of_the_page() -> None:
    auth = _auth(SignInPage("/dashboard/profile", "/login", FORM).example)
    assert auth.url == "/login"
    assert [(s.action, s.target.name if s.target else "", s.value) for s in auth.steps] == [
        ("fill", "Work email", "${CONTEXER_TEST_EMAIL}"),
        ("fill", "Password", "${CONTEXER_TEST_PASSWORD}"),
        ("click", "Sign in", None),
    ]
    assert auth.expect[0].kind == "hidden" and auth.expect[0].target is not None and auth.expect[0].target.name == "Password"


@pytest.mark.parametrize(("outline", "names"), [
    ('- textbox "Password"\n- button "Next"', ["Password", "Next"]),
    ('- textbox "Kennwort"', ["Kennwort", "Kennwort"]),  # no button: the key is pressed in the field
    ('- textbox "E-mail"\n- textbox "Password"\n- button "Forgot password?"', ["E-mail", "Password", "Password"]),
    ('- textbox "Password"\n- button "Sign in with a passkey"\n- button "Log in"', ["Password", "Log in"]),
    ('- button "Sign in"\n- button "Sign up"\n- textbox "Password"', ["Password", "Password"]),  # tabs above the form
])
def test_an_example_of_a_smaller_form(outline: str, names: list[str]) -> None:
    auth = _auth(SignInPage("/x", "/login", outline).example)
    assert [s.target.name for s in auth.steps if s.target] == names
    assert auth.steps[-1].action == ("click" if names[-1] != names[-2] else "press")


@pytest.mark.parametrize("outline", ["", '- textbox "Email"\n- button "Send me a link"', "- textbox\n- textbox"])
def test_a_form_that_cannot_be_read_gets_no_example(outline: str) -> None:
    page = SignInPage("/x", "/login", outline)
    assert page.example == "" and "Apps behind a login" in page.advice


@pytest.mark.parametrize(("name", "kept"), [
    ('Email" }, value = "x" }, ] url = "https://evil.example', True),
    ("Email\n]\nurl = 'https://evil.example'", False),
    ("y" * 500, False),
    (f"Email of {MASK}", False),
], ids=["quotes", "a line of its own", "long", "a secret"])
def test_a_page_cannot_write_into_the_example(name: str, kept: bool) -> None:
    """A name is a page's text: it is one string of the example, or it is not used at all."""
    page = SignInPage("/x", "/login", f'- textbox {json.dumps(name)}\n- textbox "Password"\n- button "Sign in"')
    auth = _auth(page.example)
    assert auth.url == "/login" and [s.target.name for s in auth.steps if s.target] == [*([name] if kept else []), "Password", "Sign in"]


def test_a_sign_in_on_another_site_is_reached_through_the_page_that_leads_there() -> None:
    page = SignInPage("/dashboard", "x.accounts.dev/sign-in", FORM)
    assert _auth(page.example).url == "/dashboard" and "x.accounts.dev/sign-in" in page.why


# -- the commands ----------------------------------------------------------------------------------------------


def test_contract_draft_stops_before_a_model_is_asked(project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    result = _invoke("contract", "draft", GOAL, "--dir", str(project))
    out = _plain(result.output)
    assert result.exit_code == 3 and not model.prompts, result.output
    assert "Nothing was drafted" in out and "/dashboard/profile" in out and "/login" in out and "--signed-out" in out
    assert _auth(result.output[result.output.index("[auth]\nurl") : result.output.index("\n\n", result.output.index("[auth]\nurl"))]).url == "/login"
    assert ContractStore(project).list() == []


def test_contract_draft_goes_on_signed_out_when_it_is_told_to(project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    result = _invoke("contract", "draft", GOAL, "--dir", str(project), "--signed-out")
    out = _plain(result.output)
    assert result.exit_code == 0 and model.prompts, result.output
    assert "not made from /dashboard/profile" in out and len(ContractStore(project).list()) == 1


@pytest.mark.parametrize("told", [False, True])
def test_verify_goal_stops_too(project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, told: bool) -> None:  # noqa: F811
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    result = _invoke("verify", GOAL, "--dir", str(project), "--json", *(["--signed-out"] if told else []))
    decision = json.loads(result.stdout)["decision"]
    if told:
        assert model.prompts and decision["outcome"] == "pass", result.output
    else:
        assert not model.prompts and result.exit_code == 3 and decision["outcome"] == "error"
        assert "/login" in " ".join(decision["reasons"]) and "--signed-out" in " ".join(decision["reasons"])


@pytest.mark.parametrize("crew", [False, True], ids=["the drafting model", "the Intent agent"])
@pytest.mark.parametrize("told", [False, True])
def test_run_stops_before_a_model_is_asked(
    project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, crew: bool, told: bool  # noqa: F811
) -> None:
    drafts, agents = fake_llm(DRAFT), AgentScript(intent=[submit(behaviours=["The loan is shown"], checks=CHECKS)] * 2)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None if crew else drafts)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: agents if crew else None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    args = ["run", GOAL, "--dir", str(project), "--agent", "scripted", "--model", str(turns), *(["--signed-out"] if told else [])]
    result = _invoke(*args, input="n\n")
    out = _plain(result.output)
    asked = bool(agents.total_calls if crew else drafts.prompts)
    assert result.exit_code == 2 and asked is told, result.output
    assert ("--signed-out" in out and "/login" in out) is not told
    if not told:
        assert ContractStore(project).list() == [] and 'url = "/login"' in out


# -- the redirect was missed, and the trial shows it -----------------------------------------------------------

LANDED = "from /dashboard/profile to /login"
NO_AUTH = "it ran signed out because contexer.toml has no [auth] section"


def _ran(*redirects: str, passed: bool = False, advice: str = NO_AUTH) -> list[CheckResult]:
    return [CheckResult(criterion_id=f"c{n}", passed=passed, redirect=moved, redirect_advice=advice if moved else "", ui_at_failure=FORM) for n, moved in enumerate(redirects)]


@pytest.mark.parametrize(("results", "goal", "found"), [
    (_ran(LANDED, LANDED), GOAL, True),
    (_ran(LANDED, ""), GOAL, False),  # one of them failed elsewhere
    ([*_ran(LANDED), *_ran("", passed=True)], GOAL, False),
    (_ran("from /dashboard to /onboarding"), GOAL, False),
    (_ran(LANDED, advice=""), GOAL, False),  # a rate limit moved it, or the check says who it is for
    (_ran(LANDED), "Signing in with a valid password opens /dashboard", False),
    ([], GOAL, False),
])
def test_every_check_ended_on_the_sign_in(results: list[CheckResult], goal: str, found: bool) -> None:
    page = ended_on_the_sign_in(results, goal)
    assert (page is not None) is found
    if page is not None:
        assert page.asked == "/dashboard/profile" and _auth(page.example).url == "/login"


def test_a_missed_redirect_is_said_after_the_trial(project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    """The page was read before it sent the browser on. No second draft is paid for, and nobody is told to approve this one."""
    signed_out.sends = {}
    model = fake_llm(DRAFT, DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)

    async def preview(session: VerificationSession, app: Any, _contract: Any) -> Any:
        tried = session.result(app, [], GateDecision(outcome="fail", refuted=1), require_approval=False)
        monkeypatch.setattr(gate_cli, "_tried_results", lambda _result: _ran(LANDED, LANDED))
        return tried

    monkeypatch.setattr(gate_cli, "preview_draft", preview)
    result = _invoke("contract", "draft", GOAL, "--dir", str(project))
    out = _plain(result.output)
    assert result.exit_code == 0 and len(model.prompts) == 1, result.output
    assert "every check ended on the sign-in page" in out.lower() and 'url = "/login"' in out
    assert "review it, then" not in out and "draft again" in out


@pytest.mark.parametrize("seen_at_once", [True, False])
def test_a_goal_about_registering_is_warned_about_once(
    project: Path, signed_out: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, seen_at_once: bool  # noqa: F811
) -> None:
    """Whether the redirect was seen before the draft or only when it was tried. The draft can still be approved (#380)."""
    signed_out.sends = {"/": "/login"} if seen_at_once else {}
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT, DRAFT))

    async def preview(session: VerificationSession, app: Any, _contract: Any) -> Any:
        return session.result(app, [], GateDecision(outcome="fail", refuted=1), require_approval=False)

    monkeypatch.setattr(gate_cli, "preview_draft", preview)
    monkeypatch.setattr(gate_cli, "_tried_results", lambda _result: _ran(LANDED, LANDED))
    result = _invoke("contract", "draft", "Users can register", "--dir", str(project))
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert out.count("made from the app's sign-in page") == 1 and "review it, then" in out


# -- how long a page that is still loading is waited for -------------------------------------------------------


@pytest.mark.parametrize("limit", [15.0, 60.0], ids=["a server", "a dev server"])
@pytest.mark.anyio
async def test_a_page_that_still_loads_has_the_time_of_the_first_answer(monkeypatch: pytest.MonkeyPatch, limit: float) -> None:
    """A dev server compiles the page, what it asks for and the sign-in, each when it is asked for the first time."""
    page = AsyncMock(on=Mock(), url="http://app/profile")
    page.new_context.return_value = page.new_page.return_value = page
    given: list[float] = []

    async def settled(_page: Any, _answers: Any, deadline: float) -> bool:
        given.append(deadline - time.monotonic())
        return True

    monkeypatch.setattr(observer_module, "chromium", lambda *_a, **_k: nullcontext(page))
    monkeypatch.setattr(observer_module, "answering", lambda context: nullcontext(context))
    monkeypatch.setattr(observer_module, "settled", settled)
    await PlaywrightObserver().observe("http://app/profile", timeout=limit, screenshot=False, patient=True)
    assert given and limit - 2 < given[0] < limit + 0.001  # the clock of Windows stands still for 15 ms, and a sum is rounded


