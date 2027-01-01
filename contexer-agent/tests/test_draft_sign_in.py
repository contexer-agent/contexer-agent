"""#337: a sign-in that fails while checks are drafted is said, and nothing is drafted from the signed-out site.

Seen live with 0.11.0: the first `contexer contract draft` after a cold start signed in while Vite was still
compiling, met a blank page and gave up after a step's 3 s. Seven checks were drafted from the signed-out site,
they were not tried, the exit code was 0, and none of that was said.

Most tests here replace the two places a browser is started (the sign-in and the observer), so the commands
run whole without one. The ones at the end need Chromium.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeout
from rich.console import Console
from typer.testing import CliRunner

from contexer.appserver import open_app
from contexer.cli import app as cli
from contexer.cli import gate_cli, issue_cli, run_cli
from contexer.config.project import load_project_config
from contexer.contract import Contract, ContractStore
from contexer.evidence import RunDir
from contexer.gate import GateDecision
from contexer.gate import session as session_module
from contexer.gate.session import DEV_SERVER_LOAD_TIMEOUT, SignInFailed, VerificationSession
from contexer.graph import nodes
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, Locator, redact
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import CheckRunner, SignInError
from tests.test_issue_flow import _post_draft, github  # noqa: F401  (the fake GitHub and a project with a remote)

GOAL = "Medicines can be searched by name"
PASSWORD = "correct-horse-battery-staple"
WHY = "step 1 'fill label \"Email\"' (Timeout 3000ms exceeded)"
AUTH_TOML = f"""[auth]
url = "/login"
steps = [
  {{ action = "fill", target = {{ label = "Email" }}, value = "demo@example.com" }},
  {{ action = "fill", target = {{ label = "Password" }}, value = "{PASSWORD}" }},
  {{ action = "click", target = {{ role = "button", name = "Sign in" }} }},
]
expect = [{{ kind = "visible", target = {{ role = "heading", name = "Dashboard" }} }}]
"""
CHECK = {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Medicines"}}]}
DRAFT = json.dumps({"summary": "search", "acceptance_criteria": [{"id": "search", "description": "The heading is shown", "check": CHECK}]})


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _add_auth(project: Path) -> Path:
    (project / "contexer.toml").write_text(AUTH_TOML, encoding="utf-8")
    return project


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "medicines"
    folder.mkdir()
    (folder / "index.html").write_text("<!doctype html><title>Medicines</title><h1>Medicines</h1>", encoding="utf-8")
    return _add_auth(folder)


@pytest.fixture
def signed_out(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The sign-in fails as it did live, and the signed-out page can be read. The list has each page that was."""
    read: list[str] = []

    async def fails(self: CheckRunner, *_a: Any, screenshot: Path | None = None, **_k: Any) -> dict[str, Any]:
        assert screenshot is not None
        screenshot.write_bytes(b"jpeg")
        raise SignInError(WHY)

    async def observe(self: PlaywrightObserver, url: str, **_k: Any) -> BrowserObservation:
        read.append(url)
        return BrowserObservation(url=url, success=True, ui_snapshot='heading "Medicines"', html="<h1>Medicines</h1>")

    monkeypatch.setattr(CheckRunner, "sign_in", fails)
    monkeypatch.setattr(PlaywrightObserver, "observe", observe)
    return read


def _no_contract(project: Path) -> bool:
    return ContractStore(project).list() == []


# -- the commands stop, and say why ----------------------------------------------------------------------


def test_contract_draft_stops_on_a_failed_sign_in(project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)

    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project)], env={"COLUMNS": "600"})
    out = _plain(result.output)

    assert result.exit_code == 3, result.output
    assert "Could not sign in with the [auth] flow in contexer.toml" in out and "Timeout 3000ms exceeded" in out
    [shot] = (project / ".contexer" / "runs").glob("*/sign-in.jpg")
    assert f"{shot.parent.name}" in out and "sign-in.jpg" in out  # where the screenshot is, not only its name
    assert "take [auth] out" in out  # the way on when the goal is the sign-in itself
    assert model.prompts == [] and _no_contract(project)
    assert "Drafted from" not in out and PASSWORD not in out


def test_verify_goal_stops_on_a_failed_sign_in(project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)

    result = CliRunner().invoke(cli, ["verify", GOAL, "--dir", str(project), "--json"], env={"COLUMNS": "600"})

    assert result.exit_code == 3, result.output
    said = json.loads(result.stdout)
    assert said["decision"]["outcome"] == "error" and said["contracts"] == []
    reasons = " ".join(said["decision"]["reasons"])
    [shot] = (project / ".contexer" / "runs").glob("*/sign-in.jpg")
    assert "Could not sign in" in reasons and "Timeout 3000ms exceeded" in reasons and shot.parent.name in reasons
    assert "no model was called" in reasons and "take [auth] out" in reasons
    assert "Could not sign in" in _plain(result.stderr)
    assert model.prompts == [] and _no_contract(project)
    assert PASSWORD not in result.output


def test_run_with_no_crew_model_stops_before_the_draft_is_paid_for(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    """`run` stops on it too, exit 2, but this path drafted first and asked about the sign-in afterwards."""
    model = fake_llm(DRAFT)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_: model)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")

    result = CliRunner().invoke(
        cli, ["run", GOAL, "--dir", str(project), "--yes", "--agent", "scripted", "--model", str(turns)], env={"COLUMNS": "600"}
    )

    assert result.exit_code == 2, result.output
    assert "Could not sign in" in _plain(result.output) and "take [auth] out" in _plain(result.output)
    assert model.prompts == [] and _no_contract(project)


@pytest.mark.parametrize("crew", [False, True], ids=["the drafting model", "the Intent agent"])
def test_issue_draft_says_on_the_issue_that_it_could_not_sign_in(
    github: Any, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any, crew: bool  # noqa: F811
) -> None:
    fake, root = github
    _add_auth(root)
    before = {c.id for c in ContractStore(root).list()}
    model = fake_llm(DRAFT)
    asked: list[str] = []

    async def intent(goal: str, *_a: Any, **_k: Any) -> Any:
        asked.append(goal)
        raise AssertionError("the Intent agent was asked")

    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_: model)
    monkeypatch.setattr(issue_cli, "run_intent", intent)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: object() if crew else None)
    monkeypatch.setattr(issue_cli, "crew_models", lambda *_a, **_k: {})

    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])

    assert result.exit_code == 3, result.output
    [comment] = fake.comments
    said = comment["body"]
    assert "Could not sign in" in said and "Timeout 3000ms exceeded" in said
    assert "contexer:draft" not in said and PASSWORD not in said
    assert str(root) not in said  # a path of the machine that ran it is not posted
    assert model.prompts == [] and asked == []
    assert {c.id for c in ContractStore(root).list()} == before


def test_without_auth_a_goal_about_the_sign_in_is_still_drafted(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    """What the message says to do for a goal that builds the sign-in works."""
    (project / "contexer.toml").unlink()
    model = fake_llm(DRAFT)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)

    async def cannot(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("no browser here")

    monkeypatch.setattr(VerificationSession, "verify", cannot)
    result = CliRunner().invoke(cli, ["contract", "draft", "People can sign in", "--dir", str(project), "--id", "sign-in"])

    assert result.exit_code == 0, result.output
    assert ContractStore(project).load("sign-in").status == "draft" and len(model.prompts) >= 1


def test_a_failure_outside_the_steps_shows_nothing_the_sign_in_types(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broke(self: CheckRunner, *_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError(f"browser closed while typing {PASSWORD}")

    monkeypatch.setattr(CheckRunner, "sign_in", broke)
    monkeypatch.setenv("CONTEXER_TEST_PASSWORD", PASSWORD)
    (project / "contexer.toml").write_text(AUTH_TOML.replace(PASSWORD, "${CONTEXER_TEST_PASSWORD}"), encoding="utf-8")
    session = VerificationSession(project, RunDir.create(project))

    async def draft() -> None:
        with open_app(project, None) as app:
            await session.observe_to_draft(app)

    with pytest.raises(SignInFailed) as failed:
        asyncio.run(draft())
    assert "browser closed" in str(failed.value) and PASSWORD not in str(failed.value)


@pytest.mark.anyio
async def test_a_run_that_can_no_longer_sign_in_drafts_from_no_page_and_says_so(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sign-in is asked once before anything is spent, and made again to read the app: that one can fail alone."""
    said: list[str] = []
    monkeypatch.setattr(nodes, "_start_app", lambda *_a: None)
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)
    context: Any = SimpleNamespace(
        project=project, run=RunDir.create(project), app=SimpleNamespace(url="http://127.0.0.1:9", kind="static"),
        signed_in_before=True, config=lambda: load_project_config(project), event=lambda _kind, text, **_k: said.append(text),
    )  # fmt: skip
    grounding = await nodes._grounding(context, GOAL)
    assert grounding.pages == () and signed_out == []  # the signed-out site was not read
    assert "Could not sign in" in said[0] and "3 tries" in said[0]


# -- a trial that was not made ---------------------------------------------------------------------------


def _printed(*args: Any, **kwargs: Any) -> str:
    console = Console(width=600, record=True, force_terminal=False)
    with console.capture() as said:
        gate_cli.print_draft_preview(console, *args, **kwargs)
    return _plain(said.get())


def test_a_trial_that_ended_in_an_error_says_the_checks_were_not_tried(project: Path) -> None:
    session = VerificationSession(project, RunDir.create(project))
    result = session.result(None, [], GateDecision(outcome="error", reasons=["Application unreachable at http://x: refused"]))
    out = _printed(result)
    assert "not tried" in out and "Application unreachable at http://x: refused" in out


def test_a_trial_that_broke_is_said_with_the_reason_and_the_draft_is_kept(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    (project / "contexer.toml").unlink()

    async def broke(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("the browser closed")

    monkeypatch.setattr(VerificationSession, "verify", broke)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT, "{}"))
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project), "--id", "search"], env={"COLUMNS": "600"})
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert "not tried" in out and "the browser closed" in out
    assert ContractStore(project).load("search").status == "draft"


def test_a_draft_with_no_app_says_it_was_not_tried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT, "{}"))
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(empty), "--id", "search"], env={"COLUMNS": "600"})
    assert result.exit_code == 0, result.output
    assert "not tried" in _plain(result.output) and "the app did not start" in _plain(result.output)


def test_a_draft_that_is_never_tried_says_which_rule_it_is() -> None:
    criterion = AcceptanceCriterion(id="a", description="A", check=Check.model_validate(CHECK))
    from_issue = Contract(id="x", goal="g", criteria=[criterion], origin="GitHub issue #7")
    judged = Contract(id="y", goal="g", criteria=[AcceptanceCriterion(id="a", description="A")])
    assert "GitHub issue #7" in gate_cli.why_not_tried(from_issue) and "approved" in gate_cli.why_not_tried(from_issue)
    assert "none of them runs in a browser" in gate_cli.why_not_tried(judged)
    assert "not tried" in _printed(None, not_tried=gate_cli.why_not_tried(from_issue))
    assert _printed(None) == ""  # a contract that was not drafted just now: nothing to say


# -- the time the first page gets ------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "given"), [("dev", DEV_SERVER_LOAD_TIMEOUT), ("static", 0.0), ("external", 0.0)])
@pytest.mark.anyio
async def test_the_first_sign_in_on_a_dev_server_gets_the_time_of_a_first_page_load(project: Path, kind: str, given: float) -> None:
    session = VerificationSession(project, RunDir.create(project))
    got: list[float] = []

    async def sign_in(*_a: Any, first_load: float = 0.0, **_k: Any) -> dict[str, Any]:
        got.append(first_load)
        return {}

    session.verifier.runner.sign_in = sign_in  # type: ignore[method-assign]
    await session.signed_in_state(SimpleNamespace(url="http://127.0.0.1:9", kind=kind))  # type: ignore[arg-type]
    assert got == [given]


@pytest.mark.anyio
async def test_only_the_first_try_gets_the_time_of_a_first_load(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)
    session = VerificationSession(project, RunDir.create(project))
    session.sign_in_tries = 3
    got: list[float] = []

    async def sign_in(*_a: Any, first_load: float = 0.0, **_k: Any) -> dict[str, Any]:
        got.append(first_load)
        raise SignInError(WHY)

    session.verifier.runner.sign_in = sign_in  # type: ignore[method-assign]
    assert await session.signed_in_state(SimpleNamespace(url="http://127.0.0.1:9", kind="dev")) is None  # type: ignore[arg-type]
    assert got == [DEV_SERVER_LOAD_TIMEOUT, 0.0, 0.0]


NEVER = 1000.0


class _Request:
    method, url = "GET", "http://127.0.0.1:9/login"

    def __init__(self, resource_type: str, frame: Any = None) -> None:
        self.resource_type = resource_type
        self.frame = frame


class _Clock:
    """Time that passes only while the runner sleeps, so that these tests say the same on a busy machine."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        monkeypatch.setattr(runner_module, "time", SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(runner_module, "asyncio", SimpleNamespace(sleep=self.sleep, wait_for=lambda asked, _seconds: asked))

        self.passes: Any = lambda: None  # what a page does as time goes by

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.passes()


class _Page:
    """A page as the wait for it sees one: when its field and its first content come, and its requests, in seconds."""

    url = "http://127.0.0.1:9/login"

    def __init__(
        self, field: float = NEVER, shows: float = NEVER, requests: list[tuple[str, float, float]] | None = None, clock: _Clock | None = None
    ) -> None:  # fmt: skip
        self.clock, self.field, self.shows = clock, field, shows
        self.told: dict[str, list[Any]] = {}  # who listens: several may, as on a real page
        self.events: list[tuple[float, str, Any]] = []
        for kind, begins, ends in requests or []:
            request = _Request(kind)
            self.events += [(begins, "request", request), (ends, "requestfinished", request)]
        self.events.sort(key=lambda event: event[0])

    def on(self, name: str, told: Any) -> None:
        self.told.setdefault(name, []).append(told)

    def tell(self, name: str, request: Any) -> None:
        for told in self.told.get(name, []):
            told(request)

    def _past(self, moment: float) -> bool:
        return self.clock is not None and self.clock.now >= moment

    async def evaluate(self, _script: str, _given: Any = None) -> bool:
        while self.events and self._past(self.events[0][0]):
            _at, name, request = self.events.pop(0)
            self.tell(name, request)
        return self._past(self.shows)

    def is_closed(self) -> bool:
        return False


def _polls(kind: str) -> list[tuple[str, float, float]]:
    return [(kind, n * 0.6, n * 0.6 + 0.4) for n in range(100)]


@pytest.mark.parametrize(
    ("field", "shows", "requests", "at_least", "at_most"),
    [
        (20, 20, [("script", 0, 20)], 20, 21),
        (20, 0, [("script", 0, 20)], 20, 21),
        (20, 0, _polls("script"), 20, 21),
        (20, 0, [("fetch", 0.2, 20)], 20, 21),
        (NEVER, 0, [], 0, 1),
        (NEVER, 0, [("eventsource", 0, NEVER)], 0, 1),
        (NEVER, 0, _polls("fetch"), 10, 11),
        (NEVER, NEVER, [], 10, 11),
        (NEVER, NEVER, [("script", 0, NEVER)], 60, 61),
    ],
    ids=[
        "blank while it compiles", "a splash while it compiles", "a splash, one module after another", "a splash while the app asks its API",
        "a wrong step", "a wrong step beside an event stream", "a page that polls", "blank with nothing under way", "never ends",
    ],
)  # fmt: skip
@pytest.mark.anyio
async def test_how_long_the_first_page_is_waited_for(
    monkeypatch: pytest.MonkeyPatch, field: float, shows: float, requests: list[tuple[str, float, float]], at_least: float, at_most: float
) -> None:
    async def visible(found: _Page, _target: Any) -> bool:
        return found._past(found.field)

    monkeypatch.setattr(runner_module, "_target_shows", visible)
    clock = _Clock(monkeypatch)
    page: Any = _Page(field, shows, requests, clock)
    await runner_module._first_page(page, Locator(label="Email"), 60, runner_module._UnderWay(page))
    assert at_least <= clock.now <= at_most


@pytest.mark.parametrize("first_load", [60.0, 0.0])
@pytest.mark.anyio
async def test_every_step_on_an_element_waits_with_what_is_left_of_one_deadline(monkeypatch: pytest.MonkeyPatch, first_load: float) -> None:
    """"Sign in" opens a form whose route is compiled then: its field needs the patience the first step had."""
    waits: list[tuple[str, float]] = []

    async def wait(_page: Any, target: Locator, seconds: float, _under_way: Any) -> None:
        waits.append((target.name or target.label or "", seconds))
        await asyncio.sleep(0.05)

    async def perform(_self: Any, _page: Any, step: Any, _url: str) -> None:
        if step.action == "goto" and step.value == "/end":
            raise RuntimeError("far enough")

    class Page(_Page):
        async def goto(self, *_a: Any, **_k: Any) -> None:
            return None

    async def new_page() -> Page:
        return Page()

    monkeypatch.setattr(runner_module, "_first_page", wait)
    monkeypatch.setattr(CheckRunner, "_perform", perform)
    flow = Check.model_validate(
        {
            "steps": [
                {"action": "goto", "value": "/start"},
                {"action": "click", "target": {"role": "button", "name": "Sign in"}},
                {"action": "fill", "target": {"label": "Email"}, "value": "a"},
                {"action": "goto", "value": "/end"},
            ],
            "expect": CHECK["expect"],
        }
    )
    context: Any = SimpleNamespace(new_page=new_page)
    await CheckRunner()._exercise(context, _Page.url, "sign-in", flow, first_load=first_load)
    if not first_load:
        assert waits == []
        return
    assert [name for name, _ in waits] == ["Sign in", "Email"]
    assert 50 < waits[1][1] <= waits[0][1] - 0.04 <= 60  # one deadline: the second wait has what the first left


class _Site(_Page):
    """A page a sign-in acts on: ``opens`` are the requests its click or key press makes, in seconds after it."""

    main_frame = "main"

    def __init__(self, clock: _Clock, opens: list[tuple[str, float, float]], frame: str = "main") -> None:
        super().__init__(clock=clock)
        self.opens, self.frame = opens, frame
        clock.passes = self.deliver

    async def goto(self, *_a: Any, **_k: Any) -> None:
        return None

    wait_for_timeout = goto

    def acted(self) -> None:
        now = self.clock.now if self.clock else 0.0
        for kind, begins, ends in self.opens:
            request = _Request(kind, self.frame)
            self.events += [(now + begins, "request", request), (now + ends, "requestfinished", request)]
            if kind == "document":  # the browser opens what has come, and says so
                self.events += [(now + ends, "framenavigated", self.frame), (now + ends, "domcontentloaded", self)]
        self.opens = []
        self.events.sort(key=lambda event: event[0])
        self.deliver()

    def deliver(self) -> None:
        while self.events and self._past(self.events[0][0]):
            _at, name, request = self.events.pop(0)
            self.tell(name, request)


CLICK = {"action": "click", "target": {"role": "button", "name": "Sign in"}}
SENT = [("document", 0.1, 8)]  # a form sent as POST, whose answer is compiled for 8 s


async def _cold_sign_in(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock, page: _Site, steps: list[dict[str, Any]], held: Any = lambda _exp, _now: True,
    expect: list[dict[str, Any]] | None = None, slow_step: float = 0.0,
) -> tuple[Any, list[tuple[str, float, bool]]]:  # fmt: skip
    """The sign-in with ``steps`` on ``page``: its result, and each step with when it was taken and whether it was cold.

    ``held`` says whether an expectation holds at a moment. ``slow_step``: how long each step takes.
    """
    taken: list[tuple[str, float, bool]] = []

    async def perform(self: CheckRunner, on: _Site, step: Any, _url: str) -> None:
        taken.append((step.action, clock.now, self.cold))
        if step.action in ("click", "press"):
            on.acted()
        await clock.sleep(slow_step)

    async def probe(_self: Any, _page: Any, exp: Any, _before: Any, _waits: float = 0) -> tuple[bool, str]:
        return held(exp, clock.now), "seen"

    async def shows(*_a: Any) -> bool:
        return True

    async def nothing(*_a: Any) -> tuple[str, str]:
        return "", ""

    async def new_page() -> _Site:
        return page

    for owner, name, replaced in (
        (CheckRunner, "_perform", perform), (CheckRunner, "_probe", probe), (runner_module, "_target_shows", shows),
        (runner_module, "_first_missing", nothing),
    ):  # fmt: skip
        monkeypatch.setattr(owner, name, replaced)
    runner = CheckRunner(expect_timeout=20.0)
    runner.cold = True
    context: Any = SimpleNamespace(new_page=new_page)
    flow = Check.model_validate({"steps": steps, "expect": expect or CHECK["expect"]})
    result, _page = await runner._exercise(context, _Page.url, "sign-in", flow, stay_on_app=False, first_load=60.0)
    return result, taken


@pytest.mark.parametrize("sends", [CLICK, {"action": "press", "value": "Enter"}], ids=["a click", "a key press"])
@pytest.mark.anyio
async def test_a_refused_form_is_not_signed_in_because_its_answer_has_not_come(monkeypatch: pytest.MonkeyPatch, sends: dict[str, Any]) -> None:
    """ "Wrong password" is not on the page the form was sent from: that says nothing about the answer."""
    clock = _Clock(monkeypatch)
    hidden = [{"kind": "hidden", "target": {"text": "Wrong password"}}]
    result, _ = await _cold_sign_in(monkeypatch, clock, _Site(clock, SENT), [sends], lambda _exp, now: now < 8, hidden)
    assert not result.passed


@pytest.mark.parametrize(
    "then",
    [
        {"action": "goto", "value": "/home"},
        {"action": "fill", "target": {"label": "Email"}, "value": "a"},
        {"action": "press", "value": "Enter"},
    ],
    ids=["goto, which would cancel the form", "a field both pages have", "a key press with no target"],
)
@pytest.mark.anyio
async def test_the_next_step_waits_for_the_page_a_cold_click_opens(monkeypatch: pytest.MonkeyPatch, then: dict[str, Any]) -> None:
    clock = _Clock(monkeypatch)
    _result, taken = await _cold_sign_in(monkeypatch, clock, _Site(clock, SENT), [CLICK, then])
    assert [action for action, *_ in taken] == ["click", then["action"]]
    assert 8 <= taken[1][1] <= 9.5  # with the short pause before a goto (#460)


@pytest.mark.parametrize(("opens", "frame"), [([], "main"), (SENT, "an advert")])
@pytest.mark.anyio
async def test_a_click_that_opens_no_page_costs_a_moment(monkeypatch: pytest.MonkeyPatch, opens: Any, frame: str) -> None:
    clock = _Clock(monkeypatch)
    _result, taken = await _cold_sign_in(monkeypatch, clock, _Site(clock, opens, frame), [CLICK, {"action": "goto", "value": "/home"}])
    assert 0 < taken[1][1] <= 1


@pytest.mark.parametrize(("answered", "at_least", "at_most"), [(8, 8, 9), (NEVER, 10, 11)])
@pytest.mark.anyio
async def test_what_the_click_asks_the_server_is_waited_for_before_a_goto(
    monkeypatch: pytest.MonkeyPatch, answered: float, at_least: float, at_most: float
) -> None:
    """It may be what signs in: a `goto` would cancel it (#460)."""
    clock = _Clock(monkeypatch)
    _result, taken = await _cold_sign_in(monkeypatch, clock, _Site(clock, [("fetch", 0, answered)]), [CLICK, {"action": "goto", "value": "/home"}])
    assert at_least <= taken[1][1] <= at_most


@pytest.mark.anyio
async def test_a_page_that_does_not_come_in_time_fails_the_step(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock(monkeypatch)
    page = _Site(clock, [("document", 0, NEVER)])
    result, taken = await _cold_sign_in(monkeypatch, clock, page, [CLICK, {"action": "goto", "value": "/home"}])
    assert not result.passed and "the page it opens did not come" in result.failed_step
    assert len(taken) == 1 and 60 <= clock.now <= 61


@pytest.mark.anyio
async def test_when_the_deadline_is_over_a_click_waits_for_its_page_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock(monkeypatch)
    _result, taken = await _cold_sign_in(monkeypatch, clock, _Site(clock, []), [{"action": "goto", "value": "/"}, CLICK], slow_step=61)
    assert [cold for *_, cold in taken] == [True, False]


@pytest.mark.parametrize(
    ("met", "opens", "at_least", "at_most"),
    [
        (30, [("fetch", 0, 29.5)], 30, 31),
        (30, [("fetch", 0, 10), ("script", 12, 29)], 30, 31),
        (15, [], 15, 16),
        (9, [("fetch", 0, 0.5)], 9, 10),
        (7, [("fetch", 0, 0.5)], 7, 8),
        (NEVER, [("fetch", 0, 1)], 20, 22),
        (NEVER, [], 20, 22),
        (NEVER, _polls("fetch"), 20, 22),
        (NEVER, [("fetch", 0, 25)], 30, 31),
        (NEVER, [("fetch", 0, NEVER)], 60, 61),
    ],
    ids=[
        "a slow answer", "an answer, then the page it leads to", "an answer over a websocket",
        "loading, while its data comes over a websocket", "a page that says redirecting and stands still",
        "a wrong password", "nothing asked and nothing said", "refused on a page that polls", "refused after a slow answer", "never answers",
    ],
)  # fmt: skip
@pytest.mark.anyio
async def test_how_long_the_answer_to_the_sign_in_is_waited_for(
    monkeypatch: pytest.MonkeyPatch, met: float, opens: list[tuple[str, float, float]], at_least: float, at_most: float
) -> None:
    """Seen on a Next.js app: the form was sent, and its API route and the next page were compiled for the first time.

    A page that stands still is no answer: it may wait for a websocket or a timer, so an expectation has its 20 s.
    """
    clock = _Clock(monkeypatch)
    result, _ = await _cold_sign_in(monkeypatch, clock, _Site(clock, opens), [CLICK], lambda _exp, now: now >= met)
    assert result.passed is (met != NEVER)
    assert at_least <= clock.now <= at_most


@pytest.mark.anyio
async def test_an_expectation_that_has_held_is_not_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """A "Welcome back" that goes away before the dashboard is there."""
    clock = _Clock(monkeypatch)
    expect = [{"kind": "visible", "target": {"text": "Welcome back"}}, {"kind": "url", "contains": "/dash"}]

    def held(exp: Any, now: float) -> bool:
        return 1 <= now <= 5 if exp.kind == "visible" else now >= 10

    result, _ = await _cold_sign_in(monkeypatch, clock, _Site(clock, [("fetch", 0, 9.9)]), [CLICK], held, expect)
    assert result.passed, result.outcomes
    assert 10 <= clock.now <= 11


@pytest.mark.parametrize(("frame", "left_behind"), [("main", False), ("an advert", True)])
def test_a_request_of_the_page_that_was_left_is_not_waited_for(monkeypatch: pytest.MonkeyPatch, frame: str, left_behind: bool) -> None:
    """The browser does not always say that such a request ended; counted, a refused password took the whole 60 s."""
    monkeypatch.setattr(runner_module, "_SLOW_ANSWER", 0.0)
    page: Any = SimpleNamespace(on=lambda *_a: None, main_frame="main")
    under_way = runner_module._UnderWay(page)
    under_way._begins(_Request("fetch", "main"))
    document = _Request("document", frame)
    under_way._begins(document)
    under_way._ends(document)
    assert under_way.compiling(0.0) is left_behind


SENT_BY = {"click": "click action done\n  -   waiting for scheduled navigations to finish", "press": 'elementHandle.press("Enter")'}


@pytest.mark.parametrize("signs_in", [True, False])
@pytest.mark.parametrize("names", [{"role": "button", "name": "Go"}, {"label": "Go"}], ids=["a button", "by its label"])
@pytest.mark.parametrize("action", ["click", "press"])
@pytest.mark.anyio
async def test_the_page_that_a_step_of_a_sign_in_opens_may_take_longer_than_the_step_has(
    monkeypatch: pytest.MonkeyPatch, action: str, names: dict[str, str], signs_in: bool
) -> None:
    """The driver waits for that page within the step's 3 s. It is never told not to: then it does not say that something took the click (#543)."""
    told: list[dict[str, Any]] = []

    async def acts(*_a: Any, **options: Any) -> None:
        told.append(options)
        raise PlaywrightTimeout(f"Locator.{action}: Timeout 3000ms exceeded.\nCall log:\n  -   {SENT_BY[action]}\n")

    async def no_hidden_box(*_a: Any) -> dict[str, Any]:
        return {}

    async def target(*_a: Any, **_options: Any) -> Any:
        return SimpleNamespace(click=acts, press=acts, evaluate=no_hidden_box), [], True

    monkeypatch.setattr(runner_module, "_step_target", target)
    runner = CheckRunner()
    runner.signs_in = signs_in
    step = Check.model_validate({"steps": [{"action": action, "target": names, **({"value": "Enter"} if action == "press" else {})}], "expect": CHECK["expect"]}).steps[0]
    with contextlib.nullcontext() if signs_in else pytest.raises(runner_module._OutOfTime, match="Timeout 3000ms"):
        await runner._perform(_Page(), step, _Page.url)  # type: ignore[arg-type]
    assert told == [{"timeout": pytest.approx(3000.0, abs=500)}]  # less what the look for a hidden box took


# -- nothing the sign-in types is in what is said ----------------------------------------------------------

ODD = "p@ss w0rd!"
QUERIES = ["p%2540ss%2Bw0rd%2521", "p%252540ss%252520w0rd%252521", "p%40ss+w0rd%21", "p%40ss%20w0rd!", "p@ss%20w0rd!", "p%40ss%20w0rd%21", ODD]


@pytest.mark.parametrize("written", QUERIES)
def test_a_typed_value_is_masked_as_an_address_writes_it(written: str) -> None:
    assert "w0rd" not in redact(f"expected /home, got /login?email=a&password={written}&x=1", [ODD])


async def _sign_in_error(monkeypatch: pytest.MonkeyPatch, address: str, summary: str) -> str:
    """What ``sign_in`` raises for a browser that ended on ``address``; the browser is replaced."""

    async def exercised(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(passed=False, summary=lambda: summary), SimpleNamespace(url=address)

    async def nothing(*_a: Any, **_k: Any) -> str:
        return ""

    async def context(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(on=lambda *_a: None, pages=[])

    @contextlib.asynccontextmanager
    async def browser(_headless: bool) -> Any:
        yield SimpleNamespace(new_context=context)

    monkeypatch.setattr(runner_module, "chromium", browser)
    monkeypatch.setattr(runner_module, "close_browser", nothing)
    monkeypatch.setattr(runner_module, "_alert_text", nothing)
    monkeypatch.setattr(CheckRunner, "_exercise", exercised)
    flow = Check.model_validate(
        {"steps": [{"action": "fill", "target": {"label": "Password"}, "value": ODD}], "expect": CHECK["expect"]}
    )
    with pytest.raises(SignInError) as failed:
        await CheckRunner().sign_in("http://127.0.0.1:9", "/login", flow)
    return str(failed.value)


@pytest.mark.parametrize("written", QUERIES)
@pytest.mark.anyio
async def test_a_form_sent_as_get_leaves_no_credential_in_the_error(monkeypatch: pytest.MonkeyPatch, written: str) -> None:
    """The error is posted on the issue. A form without a method puts what was typed in the address."""
    address = f"http://127.0.0.1:9/login?email=demo%40example.com&password={written}#top"
    said = await _sign_in_error(monkeypatch, address, f"url contains /home: actual {address}")
    assert "the browser ended on http://127.0.0.1:9/login" in said
    assert "w0rd" not in said and "demo" not in said and "?" not in said and "#top" not in said


@pytest.mark.parametrize(("first_load", "cold", "navigation"), [(60.0, True, 60.0), (0.0, False, 15.0)])
@pytest.mark.anyio
async def test_only_a_sign_in_with_a_first_load_is_cold(monkeypatch: pytest.MonkeyPatch, first_load: float, cold: bool, navigation: float) -> None:
    given: list[tuple[bool, float, float]] = []

    async def exercised(self: CheckRunner, *_a: Any, first_load: float, **_k: Any) -> Any:
        given.append((self.cold, self.navigation_timeout, first_load))
        return SimpleNamespace(passed=True), None

    async def context(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(storage_state=context, on=lambda *_a: None, pages=[])

    @contextlib.asynccontextmanager
    async def browser(_headless: bool) -> Any:
        yield SimpleNamespace(new_context=context)

    monkeypatch.setattr(runner_module, "chromium", browser)
    monkeypatch.setattr(runner_module, "close_browser", context)
    monkeypatch.setattr(CheckRunner, "_exercise", exercised)
    runner = CheckRunner()
    await runner.sign_in("http://127.0.0.1:9", "/login", Check.model_validate(CHECK), first_load=first_load)
    assert given == [(cold, navigation, first_load)]
    assert runner.cold is False  # the checks after it act as they always did


# -- a variable [auth] names that is not set ---------------------------------------------------------------


@pytest.fixture
def unset(monkeypatch: pytest.MonkeyPatch) -> str:
    """contexer.toml for a sign-in whose password is a variable nobody set, as it is in the issue workflow."""
    monkeypatch.delenv("CONTEXER_TEST_PASSWORD", raising=False)

    async def fails(self: CheckRunner, *_a: Any, **_k: Any) -> dict[str, Any]:
        raise SignInError("secret(s) not set: CONTEXER_TEST_PASSWORD (set them in the environment or .env)")

    monkeypatch.setattr(CheckRunner, "sign_in", fails)
    return AUTH_TOML.replace(PASSWORD, "${CONTEXER_TEST_PASSWORD}")


def test_an_unset_variable_is_named_with_where_to_set_it(project: Path, unset: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    (project / "contexer.toml").write_text(unset, encoding="utf-8")
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm())
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project)], env={"COLUMNS": "600"})
    out = _plain(result.output)
    assert result.exit_code == 3
    assert "Set CONTEXER_TEST_PASSWORD in the environment or in the project's .env" in out
    assert "Check the test credentials" not in out and "Fix the [auth] steps" not in out  # neither is what is wrong


@pytest.mark.parametrize("in_actions", [True, False])
def test_the_issue_is_told_that_the_workflow_has_no_sign_in_values_on_purpose(
    github: Any, unset: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, in_actions: bool  # noqa: F811
) -> None:
    fake, root = github
    (root / "contexer.toml").write_text(unset, encoding="utf-8")
    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_: fake_llm())
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    if in_actions:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])
    assert result.exit_code == 3, result.output
    [comment] = fake.comments  # the comment that said "drafting" says why it stopped
    said = comment["body"]
    assert "CONTEXER_TEST_PASSWORD" in said and "drafting the checks" not in said
    assert ("not given" in said and "on purpose" in said) is in_actions
    assert len(" ".join(said.split())) < 1000  # what the second job keeps of it


def test_an_approved_build_in_actions_says_the_same_before_anything_starts(github: Any, unset: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    fake, root = github
    (root / "contexer.toml").write_text(unset, encoding="utf-8")
    _post_draft(fake)
    ran: list[Any] = []
    monkeypatch.setattr(issue_cli, "execute_graph", lambda *a, **_k: ran.append(a))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    turns = root.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    command = ["issue", "build", "7", "--by", "alice", "--dir", str(root), "--agent", "scripted", "--model", str(turns), "--allow-write-token"]
    result = CliRunner().invoke(cli, command)
    said = fake.comments[-1]["body"]
    assert result.exit_code == 2 and ran == [], result.output
    assert "CONTEXER_TEST_PASSWORD" in said and "not given" in said and "on purpose" in said and "Nothing was built" in said
    assert "Set CONTEXER_TEST_PASSWORD" not in said
    assert not list((root / ".contexer").glob("contracts/todo-basics*"))  # not approved in anybody's name either


@pytest.mark.parametrize("pictured", [True, False])
@pytest.mark.anyio
async def test_a_run_names_the_picture_of_the_sign_in_only_when_there_is_one(project: Path, monkeypatch: pytest.MonkeyPatch, pictured: bool) -> None:
    run = RunDir.create(project)

    async def fails(self: CheckRunner, *_a: Any, **_k: Any) -> dict[str, Any]:
        if pictured:
            (run.path / "sign-in.jpg").write_bytes(b"jpg")
        raise SignInError("no field Email")

    monkeypatch.setattr(CheckRunner, "sign_in", fails)
    monkeypatch.setattr(nodes, "_start_app", lambda *_a: None)
    app = SimpleNamespace(url="http://127.0.0.1:9", kind="external")
    ctx: Any = SimpleNamespace(signed_in_checked=False, project=project, run=run, app=app, config=lambda: load_project_config(project))
    said = await nodes._sign_in_problem(ctx)
    assert said is not None and "no field Email" in said
    assert ("sign-in.jpg" in said) is pictured


# -- the other commands ------------------------------------------------------------------------------------


def test_verify_with_probe_says_the_sign_in_failed_and_not_that_auth_is_missing(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm())
    result = CliRunner().invoke(cli, ["verify", GOAL, "--probe", "--dir", str(project)], env={"COLUMNS": "600"})
    out = _plain(result.output)
    assert result.exit_code == 3
    assert "needs an [auth] sign-in" not in out and "access probe did not run: the [auth] sign-in failed" in out


def _not_tried_in(monkeypatch: pytest.MonkeyPatch, module: Any) -> None:
    monkeypatch.setattr(module, "why_not_tried", lambda _contract: "RULE")

    async def tried(_session: Any, _app: Any, _analyzer: Any, drafted: Contract, *_a: Any, **_k: Any) -> tuple[Contract, None]:
        return drafted, None

    monkeypatch.setattr(module, "try_draft", tried)


def test_contract_draft_says_the_rule_when_nothing_was_tried(
    project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any
) -> None:
    (project / "contexer.toml").unlink()
    _not_tried_in(monkeypatch, gate_cli)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT))
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(project)], env={"COLUMNS": "600"})
    assert result.exit_code == 0 and "not tried on the app as it is now: RULE" in _plain(result.output)


def _run(project: Path, monkeypatch: pytest.MonkeyPatch, model: Any) -> str:
    """`contexer run GOAL` with no crew model and nobody at the terminal: it ends at the approval."""
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_: model)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    args = ["run", GOAL, "--dir", str(project), "--agent", "scripted", "--model", str(turns)]
    result = CliRunner().invoke(cli, args, env={"COLUMNS": "600"})
    assert result.exit_code == 2, result.output
    return _plain(result.output)


def test_run_says_the_rule_when_nothing_was_tried(project: Path, signed_out: list[str], monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    (project / "contexer.toml").unlink()
    _not_tried_in(monkeypatch, run_cli)
    assert "not tried on the app as it is now: RULE" in _run(project, monkeypatch, fake_llm(DRAFT))


def test_run_says_the_checks_were_not_tried_when_the_app_did_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "not tried on the app as it is now: the app did not start (" in _run(empty, monkeypatch, fake_llm(DRAFT))


# -- in Chromium -----------------------------------------------------------------------------------------

# A dev server on a cold start: the page answers late, and its form comes from a module that answers later still.
SERVER = """
import http.server, socketserver, sys, time
PAGES = {
    "/login": "<!doctype html><title>Sign in</title><div id=root></div><script>import('/form.js')</script>",
    "/form.js": __FORM__,
}
class App(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        time.sleep({"/login": 1.6, "/form.js": __COMPILE__}.get(path, 0))
        body = PAGES.get(path, "<!doctype html><title>Home</title><h1>Dashboard</h1>").encode()
        self.send_response(200)
        self.send_header("content-type", "text/javascript" if path.endswith(".js") else "text/html")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner.
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
"""
FORM = (
    "document.getElementById('root').innerHTML = '<label>Email <input></label><label>Password <input type=password></label>"
    "<button onclick=\"location.href=\\'/home\\'\">Sign in</button>'"
)


def _dev_app(folder: Path, form: str, compile_seconds: float) -> Path:
    folder.mkdir()
    (folder / "server.py").write_text(SERVER.replace("__FORM__", repr(form)).replace("__COMPILE__", str(compile_seconds)), encoding="utf-8")
    start = f"""[app]\nstart = '"{Path(sys.executable).as_posix()}" server.py {{port}}'\ninstall = false\nready_timeout = 30\n\n"""
    (folder / "contexer.toml").write_text(start + AUTH_TOML, encoding="utf-8")
    return folder


def _impatient(session: VerificationSession, a_step: float = 1.0) -> None:
    """``a_step``: seconds, fewer than the app needs for what the step acts on. A busy computer needs more than one for a click."""
    session.verifier.runner = CheckRunner(navigation_timeout=1.0, action_timeout=a_step, expect_timeout=1.0)


@pytest.mark.anyio
async def test_a_first_page_slower_than_a_step_still_signs_in(tmp_path: Path) -> None:
    project = _dev_app(tmp_path / "cold", FORM, 5.0)
    session = VerificationSession(project, RunDir.create(project))
    _impatient(session, a_step=3.0)
    with open_app(project, None) as app:
        assert app.kind == "dev"
        state = await session.signed_in_state(app)
    assert state is not None, session.sign_in_error
    assert session.sign_in_tried == 1  # one patient try: a password is not typed again


@pytest.mark.anyio
async def test_a_form_that_a_step_opens_and_the_server_compiles_then_is_waited_for(tmp_path: Path) -> None:
    opens = (
        "document.getElementById('root').innerHTML = '<button id=open>Open</button><p>Splash</p>';"
        "document.getElementById('open').onclick = () => import('/form.js')"
    )
    project = _dev_app(tmp_path / "late", FORM, 5.0)
    server = project / "server.py"
    server.write_text(server.read_text(encoding="utf-8").replace("import('/form.js')", opens), encoding="utf-8")
    config = project / "contexer.toml"
    first = 'steps = [\n  { action = "click", target = { role = "button", name = "Open" } },\n'
    config.write_text(config.read_text(encoding="utf-8").replace("steps = [\n", first), encoding="utf-8")
    session = VerificationSession(project, RunDir.create(project))
    _impatient(session, a_step=3.0)
    with open_app(project, None) as app:
        state = await session.signed_in_state(app)
    assert state is not None, session.sign_in_error


@pytest.mark.anyio
async def test_a_sign_in_page_without_the_field_is_reported_without_the_whole_wait(tmp_path: Path) -> None:
    project = _dev_app(tmp_path / "renamed", FORM.replace("Email", "Phone"), 0.1)
    session = VerificationSession(project, RunDir.create(project))
    _impatient(session)
    with open_app(project, None) as app:
        started = time.monotonic()
        assert await session.signed_in_state(app) is None
    assert time.monotonic() - started < 20
    assert session.sign_in_error is not None and "Email" in session.sign_in_error


def _asks_the_server(tmp_path: Path, answer: str, seconds: float) -> VerificationSession:
    """A form whose button asks the server and stays on the page until the answer: ``answer`` is run, ``seconds`` later."""
    form = FORM.replace("location.href=\\'/home\\'", "import(\\'/late.js\\')")
    assert "late.js" in form
    project = _dev_app(tmp_path / "asks", form, 0.1)
    server = project / "server.py"
    text = server.read_text(encoding="utf-8").replace("PAGES = {", f"PAGES = {{\n    '/late.js': {answer!r},")
    server.write_text(text.replace('{"/login": 1.6,', f'{{"/late.js": {seconds}, "/login": 0,'), encoding="utf-8")
    return VerificationSession(project, RunDir.create(project))


@pytest.mark.anyio
async def test_an_answer_slower_than_the_expectations_wait_still_signs_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 1.0)
    session = _asks_the_server(tmp_path, "location.href = '/home'", 4.0)
    _impatient(session)
    with open_app(session.project_dir, None) as app:
        state = await session.signed_in_state(app)
    assert state is not None, session.sign_in_error


@pytest.mark.anyio
async def test_a_form_sent_as_post_and_refused_late_is_not_signed_in(tmp_path: Path) -> None:
    """`expect: hidden "Wrong password"` holds on the page the form was sent from for as long as the answer takes."""
    form = "document.getElementById('root').innerHTML = '<form method=post action=/refused><label>Email <input name=e></label>" + (
        "<label>Password <input type=password name=p></label><button>Sign in</button></form>'"
    )
    project = _dev_app(tmp_path / "post", form, 0.1)
    server = project / "server.py"
    text = server.read_text(encoding="utf-8").replace("PAGES = {", "PAGES = {\n    '/refused': '<!doctype html><p role=alert>Wrong password</p>',")
    text = text.replace('{"/login": 1.6,', '{"/refused": 4, "/login": 0,').replace(
        "    def log_message", "    def do_POST(self):\n        self.rfile.read(int(self.headers['content-length']))\n        self.do_GET()\n    def log_message"
    )
    server.write_text(text, encoding="utf-8")
    config = project / "contexer.toml"
    before = config.read_text(encoding="utf-8")
    after = re.sub(r"expect = \[.*?\]", 'expect = [{ kind = "hidden", target = { text = "Wrong password" } }]', before, flags=re.S)
    assert after != before
    config.write_text(after, encoding="utf-8")
    session = VerificationSession(project, RunDir.create(project))
    with open_app(project, None) as app:
        assert await session.signed_in_state(app) is None
    assert session.sign_in_error is not None and "Wrong password" in session.sign_in_error


@pytest.mark.anyio
async def test_a_wrong_password_that_is_answered_at_once_has_an_expectations_own_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "SIGN_IN_EXPECT_SECONDS", 6.0)
    refused = "document.body.insertAdjacentHTML('beforeend', '<p role=alert>Wrong password</p>')"
    session = _asks_the_server(tmp_path, refused, 0.1)
    with open_app(session.project_dir, None) as app:
        started = time.monotonic()
        assert await session.signed_in_state(app) is None
        took = time.monotonic() - started
    assert session.sign_in_error is not None and "Wrong password" in session.sign_in_error
    assert 6 <= took < 30  # the time an expectation has, and not the 60 s of a cold page
