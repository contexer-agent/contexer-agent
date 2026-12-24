"""#337: a sign-in that fails while checks are drafted is said, and nothing is drafted from the signed-out site.

Seen live with 0.11.0: the first `contexer contract draft` after a cold start signed in while Vite was still
compiling, met a blank page and gave up after a step's 3 s. Seven checks were drafted from the signed-out site,
they were not tried, the exit code was 0, and none of that was said.

Most tests here replace the two places a browser is started (the sign-in and the observer), so the commands
run whole without one. The ones at the end need Chromium.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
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
from contexer.verification.checks import Check, Locator
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import CheckRunner, SignInError
from tests.test_issue_flow import github  # noqa: F401  (the fake GitHub and a project with a remote)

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
    said = fake.comments[-1]["body"]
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


class _Page:
    """A page as the wait for it sees one: when its field, its first content and its silence come, in seconds."""

    def __init__(self, field: float, shows: float, quiet: float) -> None:
        self.at, self.field, self.shows, self.quiet = time.monotonic(), field, shows, quiet

    def _past(self, moment: float) -> bool:
        return time.monotonic() - self.at >= moment

    async def wait_for_load_state(self, _state: str, timeout: float) -> None:
        await asyncio.sleep(min(self.quiet, timeout / 1000))
        if self.quiet > timeout / 1000:
            raise TimeoutError("not quiet")

    async def evaluate(self, _script: str) -> bool:
        return self._past(self.shows)

    def is_closed(self) -> bool:
        return False


NEVER = 1000.0


@pytest.mark.parametrize(
    ("page", "at_least", "at_most"),
    [
        ((0.6, 0.6, NEVER), 0.6, 1.0),  # blank while it compiles, longer than the patience below: waited for
        ((NEVER, 0.0, 0.1), 0.0, 0.3),  # the page is there and quiet, the field is not: a wrong step is said at once
        ((NEVER, 0.0, NEVER), 0.3, 0.7),  # a page that polls: not waited for to the end
        ((NEVER, NEVER, 0.1), 0.3, 0.7),  # blank with nothing under way: the app is broken, not compiling
        ((NEVER, NEVER, NEVER), 1.5, 2.0),  # blank and loading: the whole time, and no more
    ],
    ids=["compiling", "wrong step", "polling", "broken", "never ends"],
)
@pytest.mark.anyio
async def test_how_long_the_first_page_is_waited_for(
    monkeypatch: pytest.MonkeyPatch, page: tuple[float, float, float], at_least: float, at_most: float
) -> None:
    async def visible(found: _Page, _target: Any) -> bool:
        return found._past(found.field)

    monkeypatch.setattr(runner_module, "SIGN_IN_QUIET_SECONDS", 0.3)
    monkeypatch.setattr(runner_module, "_FIRST_PAGE_POLL", 0.02)
    monkeypatch.setattr(runner_module, "_target_shows", visible)
    started = time.monotonic()
    await runner_module._first_page(_Page(*page), Locator(label="Email"), 1.5)  # type: ignore[arg-type]
    assert at_least <= time.monotonic() - started <= at_most + 0.5  # a busy machine is late, never early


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


def _impatient(session: VerificationSession) -> None:
    session.verifier.runner = CheckRunner(navigation_timeout=1.0, action_timeout=1.0, expect_timeout=1.0)


@pytest.mark.anyio
async def test_a_first_page_slower_than_a_step_still_signs_in(tmp_path: Path) -> None:
    project = _dev_app(tmp_path / "cold", FORM, 2.5)
    session = VerificationSession(project, RunDir.create(project))
    _impatient(session)
    with open_app(project, None) as app:
        assert app.kind == "dev"
        state = await session.signed_in_state(app)
    assert state is not None, session.sign_in_error
    assert session.sign_in_tried == 1  # one patient try: a password is not typed again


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
