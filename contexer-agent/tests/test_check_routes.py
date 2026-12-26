"""`[checks.routes]`: a request the page makes is answered from a fixture file of the project (#265).

Seen on a real app: every check searched, every search called a live web-search API, and the results changed
between replays, so a check could only assert structure. A rate limit failed checks as if the code were wrong.

The "third party" here is a name no machine answers to (`.example` is reserved): with a route the browser
never looks it up, and without one the tests use a closed port on this machine instead.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp
from contexer.appserver.detect import free_port
from contexer.cli.gate_cli import render_result
from contexer.config.project import ProjectConfigError, load_project_config, parse_project_config
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.evidence import RunDir
from contexer.evidence.report import render_report
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.gate.session import VerificationSession
from contexer.github.status import step_summary
from contexer.graph import GraphController
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult
from contexer.verification.routes import RouteRefused, load_routes
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

THIRD_PARTY = "https://api.search.example/v1/search?q=contexer"
FIXTURE = "tests/fixtures/search.json"
ANSWER = {"status": 200, "headers": {"x-from": "fixture"}, "body": {"results": ["Contexer docs", "Contexer on PyPI"]}}

PAGE = """<!doctype html><meta charset="utf-8"><title>Search</title><h1>Search</h1>
<ul id="results"></ul><p id="count">loading</p>
<script>
fetch("{url}").then(r => r.json()).then(d => {{
  document.getElementById("results").innerHTML = d.results.map(x => "<li>" + x + "</li>").join("");
  document.getElementById("count").textContent = d.results.length + " results";
}}).catch(() => {{ document.getElementById("count").textContent = "search failed"; }});
</script>
"""

FINDS = Check.model_validate(
    {
        "steps": [],
        "expect": [
            {"kind": "text", "target": {"text": "results"}, "equals": "2 results"},
            {"kind": "visible", "target": {"text": "Contexer docs"}},
        ],
    }
)


def _project(root: Path, url: str = THIRD_PARTY, routes: dict[str, str] | None = None, answer: Any = ANSWER) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(PAGE.format(url=url), encoding="utf-8")
    (root / "tests" / "fixtures").mkdir(parents=True)
    (root / FIXTURE).write_text(json.dumps(answer), encoding="utf-8")
    if routes is not None:
        lines = "".join(f'"{pattern}" = "{fixture}"\n' for pattern, fixture in routes.items())
        (root / "contexer.toml").write_text(f"[checks.routes]\n{lines}", encoding="utf-8")
    return root


def _runner(project: Path, routes: dict[str, str]) -> CheckRunner:
    return CheckRunner(action_timeout=1.5, expect_timeout=3.0, project_root=project, routes=load_routes(project, routes))


# -- contexer.toml ----------------------------------------------------------------------------


def test_routes_are_read_from_contexer_toml(tmp_path: Path) -> None:
    project = _project(tmp_path, routes={"api.search.example": FIXTURE, "/api/search*": FIXTURE, "https://maps.example/v2/**": FIXTURE})
    assert load_project_config(project).checks.routes == {
        "api.search.example": FIXTURE,
        "/api/search*": FIXTURE,
        "https://maps.example/v2/**": FIXTURE,
    }


@pytest.mark.parametrize(
    ("pattern", "fixture", "says"),
    [
        ("api.search.example", "../outside.json", "inside the project"),
        ("api.search.example", "/etc/passwd", "inside the project"),
        ("api.search.example", "C:/Users/me/answer.json", "inside the project"),
        ("api.search.example", ".env", "secret"),
        ("api.search.example", "config/.env.production", "secret"),
        ("api.search.example", "keys/server.pem", "secret"),
        ("", FIXTURE, "host"),
        ("api search", FIXTURE, "host"),
        ("ftp://files.example/**", FIXTURE, "http"),
        ("*", FIXTURE, "every request"),
        ("**", FIXTURE, "every request"),
    ],
)
def test_a_route_that_cannot_be_used_as_written_is_an_error_that_says_why(tmp_path: Path, pattern: str, fixture: str, says: str) -> None:
    (tmp_path / "contexer.toml").write_text(f'[checks.routes]\n"{pattern}" = "{fixture}"\n', encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=says):
        load_project_config(tmp_path)


def test_a_misspelt_routes_table_is_named(tmp_path: Path) -> None:
    (tmp_path / "contexer.toml").write_text(f'[checks.routs]\n"api.search.example" = "{FIXTURE}"\n', encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="routes"):
        load_project_config(tmp_path)


# -- the fixture file: inside the project, never a secret ---------------------------------------


def _link_folder(link: Path, target: Path) -> None:
    if sys.platform == "win32":  # a junction needs no privilege, and is followed as a link is
        made = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        assert made.returncode == 0, made.stderr
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_fixture_that_is_not_there_is_refused_with_the_route_and_the_file(tmp_path: Path) -> None:
    project = _project(tmp_path / "app")
    with pytest.raises(RouteRefused) as info:
        load_routes(project, {"api.search.example": "tests/fixtures/missing.json"})
    assert "api.search.example" in str(info.value) and "tests/fixtures/missing.json" in str(info.value)


def test_a_fixture_behind_a_link_out_of_the_project_is_refused(tmp_path: Path) -> None:
    project = _project(tmp_path / "app")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "answer.json").write_text(json.dumps({"body": "the machine's own file"}), encoding="utf-8")
    _link_folder(project / "linked", outside)
    with pytest.raises(RouteRefused, match="outside the project"):
        load_routes(project, {"api.search.example": "linked/answer.json"})


def test_a_fixture_that_resolves_to_a_secret_file_is_refused_and_nothing_of_it_is_said(tmp_path: Path) -> None:
    """The path reads harmless; the folder it goes through is a link to where the secrets are."""
    project = _project(tmp_path / "app")
    (project / ".git").mkdir()
    (project / ".git" / "answer.json").write_text(json.dumps({"body": "token-in-a-remote-url"}), encoding="utf-8")
    _link_folder(project / "linked", project / ".git")
    with pytest.raises(RouteRefused) as info:
        load_routes(project, {"api.search.example": "linked/answer.json"})
    assert "secret" in str(info.value) and "token-in-a-remote-url" not in str(info.value)


def test_a_secret_file_named_outright_is_refused_by_the_reader_too(tmp_path: Path) -> None:
    """The reader does not rely on the file having been read through contexer.toml's own check."""
    project = _project(tmp_path / "app")
    (project / ".env").write_text('{"body": "API_KEY=abc"}', encoding="utf-8")
    with pytest.raises(RouteRefused) as info:
        load_routes(project, {"api.search.example": ".env"})
    assert "secret" in str(info.value) and "API_KEY" not in str(info.value)
    with pytest.raises(RouteRefused, match="inside the project"):
        load_routes(project, {"api.search.example": "../app/tests/fixtures/search.json"})


@pytest.mark.parametrize(
    ("content", "says"),
    [
        ("not json at all", "JSON"),
        ('["a", "list"]', "object"),
        ('{"status": 99, "body": "x"}', "status"),
        ('{"status": "200", "body": "x"}', "status"),
        ('{"headers": {"x-a": 1}, "body": "x"}', "headers"),
        ('{"status": 200}', "body"),
        ('{"status": 200, "body": "x", "delay": 5}', "delay"),
    ],
)
def test_a_fixture_that_is_not_an_answer_is_refused_and_its_content_is_not_quoted(tmp_path: Path, content: str, says: str) -> None:
    project = _project(tmp_path / "app")
    (project / FIXTURE).write_text(content, encoding="utf-8")
    with pytest.raises(RouteRefused, match=says) as info:
        load_routes(project, {"api.search.example": FIXTURE})
    assert FIXTURE in str(info.value) and "not json at all" not in str(info.value)


def test_which_requests_a_route_answers(tmp_path: Path) -> None:
    project = _project(tmp_path / "app")
    app = "http://127.0.0.1:5173/"

    def answers(pattern: str, url: str) -> bool:
        [route] = load_routes(project, {pattern: FIXTURE})
        return route.matches(url, app)

    # A host: every request to it, on any port, and to no other host (not one that only ends with its name).
    assert answers("api.search.example", "https://api.search.example/v1/search?q=x")
    assert answers("api.search.example", "http://API.search.example:8443/")
    assert not answers("api.search.example", "https://evil-api.search.example.attacker.test/")
    assert not answers("api.search.example", "https://search.example/?next=api.search.example")
    assert answers("api.search.example:8443", "https://api.search.example:8443/x")
    assert not answers("api.search.example:8443", "https://api.search.example/x")
    # A path: the app's own address only, the query not counted.
    assert answers("/api/search*", "http://127.0.0.1:5173/api/search?q=x")
    assert answers("/api/search*", "http://localhost:5173/api/search-all")
    assert not answers("/api/search*", "http://127.0.0.1:5173/api/users")
    assert not answers("/api/search*", "https://api.search.example/api/search")
    assert not answers("/api/*", "http://127.0.0.1:5173/api/a/b")  # one star stays inside a path segment
    assert answers("/api/**", "http://127.0.0.1:5173/api/a/b")
    # An address with stars.
    assert answers("https://maps.example/v2/**", "https://maps.example/v2/tiles/3/4.png")
    assert not answers("https://maps.example/v2/**", "https://maps.example/v1/tiles")
    assert not answers("https://maps.example/v2/**", "http://maps.example/v2/tiles")


# -- the runner ---------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_on_an_app_that_fetches_a_third_party_passes_from_the_fixture_with_no_network(tmp_path: Path) -> None:
    project = _project(tmp_path / "app")
    with StaticAppServer(project) as app:
        [result] = await _runner(project, {"api.search.example": FIXTURE}).run(app.url, [("finds", FINDS)])
    assert result.passed, result.summary()
    # And the result says what was not the real thing.
    assert result.stubbed == [f"api.search.example answered from {FIXTURE}"]
    assert "stub" in result.summary() and FIXTURE in result.summary()


@pytest.mark.anyio
async def test_without_a_route_the_same_check_fails_and_nothing_is_called_stubbed(tmp_path: Path) -> None:
    closed = f"http://127.0.0.1:{free_port()}/v1/search"
    project = _project(tmp_path / "app", url=closed)
    with StaticAppServer(project) as app:
        [result] = await _runner(project, {}).run(app.url, [("finds", FINDS)])
        [other] = await _runner(project, {"api.search.example": FIXTURE}).run(app.url, [("finds", FINDS)])
    assert not result.passed and result.stubbed == []
    assert not other.passed and other.stubbed == []  # a route no request met is not said to have answered


@pytest.mark.anyio
async def test_a_path_of_the_apps_own_api_is_answered_from_a_fixture(tmp_path: Path) -> None:
    project = _project(tmp_path / "app", url="/api/search?q=contexer")
    with StaticAppServer(project) as app:
        [result] = await _runner(project, {"/api/search*": FIXTURE}).run(app.url, [("finds", FINDS)])
    assert result.passed, result.summary()
    assert result.stubbed == [f"/api/search* answered from {FIXTURE}"]


@pytest.mark.anyio
async def test_the_fixture_gives_the_status_and_the_headers(tmp_path: Path) -> None:
    page = """<!doctype html><title>Limit</title><h1>Search</h1><p id="s">loading</p>
<script>fetch("https://api.search.example/v1/search").then(async r => {
  document.getElementById("s").textContent = r.status + " " + r.headers.get("retry-after") + " " + (await r.text());
});</script>"""
    answer = {"status": 429, "headers": {"retry-after": "30", "access-control-expose-headers": "retry-after"}, "body": "slow down"}
    project = _project(tmp_path / "app", answer=answer)
    (project / "index.html").write_text(page, encoding="utf-8")
    limited = Check.model_validate({"steps": [], "expect": [{"kind": "text", "target": {"text": "slow down"}, "equals": "429 30 slow down"}]})
    with StaticAppServer(project) as app:
        [result] = await _runner(project, {"api.search.example": FIXTURE}).run(app.url, [("limited", limited)])
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_request_with_a_preflight_is_answered_too(tmp_path: Path) -> None:
    """A POST with JSON to another host is asked for twice by the browser: OPTIONS first."""
    page = """<!doctype html><title>Post</title><h1>Search</h1><ul id="results"></ul><p id="count">loading</p>
<script>fetch("https://api.search.example/v1/search", {method: "POST", headers: {"content-type": "application/json", "authorization": "Bearer t"}, body: "{}"})
  .then(r => r.json()).then(d => {
    document.getElementById("results").innerHTML = d.results.map(x => "<li>" + x + "</li>").join("");
    document.getElementById("count").textContent = d.results.length + " results";
  }).catch(() => { document.getElementById("count").textContent = "search failed"; });</script>"""
    project = _project(tmp_path / "app")
    (project / "index.html").write_text(page, encoding="utf-8")
    with StaticAppServer(project) as app:
        [result] = await _runner(project, {"api.search.example": FIXTURE}).run(app.url, [("finds", FINDS)])
    assert result.passed, result.summary()
    assert result.stubbed == [f"api.search.example answered from {FIXTURE}"]  # said once, however many requests


@pytest.mark.anyio
async def test_the_sign_in_and_the_snapshot_a_draft_is_made_from_get_the_same_answers(tmp_path: Path) -> None:
    project = _project(tmp_path / "app")
    routes = load_routes(project, {"api.search.example": FIXTURE})
    with StaticAppServer(project) as app:
        seen = await PlaywrightObserver(routes=routes).observe(app.url, screenshot=False)
        await _runner(project, {"api.search.example": FIXTURE}).sign_in(app.url, "/", FINDS)  # raises when its expectations fail
    assert "Contexer docs" in seen.visible_text and "2 results" in seen.visible_text


# -- a replay of a project ----------------------------------------------------------------------

CONTRACT = {
    "version": 1,
    "id": "search",
    "goal": "The search page lists what the search service found, with a count",
    "criteria": [
        {
            "id": "finds",
            "description": "The page lists the results and counts them",
            "verification_method": "interactive_test",
            "check": json.loads(FINDS.model_dump_json(exclude_none=True)),
        }
    ],
}


def _approved(project: Path) -> Contract:
    store = ContractStore(project)
    store.save(Contract.model_validate(CONTRACT))
    return store.approve("search", by="test")


@pytest.mark.anyio
async def test_a_replay_reads_the_routes_from_the_config_it_is_given_and_says_what_was_stubbed(tmp_path: Path) -> None:
    project = _project(tmp_path / "app", routes={"api.search.example": FIXTURE})
    contract = _approved(project)
    run = RunDir.create(project)
    session = VerificationSession(project, run, config=load_project_config(project))
    with StaticAppServer(project) as app:
        result = await session.verify(RunningApp(url=app.url, kind="static"), [contract])

    assert result.decision.outcome == "pass", result.decision.reasons
    assert result.decision.stubbed == ["search/finds"]
    [caveat] = result.decision.caveats
    assert "search/finds" in caveat and "api.search.example" in caveat and FIXTURE in caveat
    assert "not" in caveat and "live" in caveat  # weaker proof, in words
    assert "1 stubbed" in result.decision.headline()
    assert result.load is not None and "Contexer docs" in result.load.visible_text  # the first load was stubbed too

    html = render_report(result)
    assert "api.search.example answered from" in html and "Stubbed" in html
    out = io.StringIO()
    render_result(Console(file=out, width=200, force_terminal=False), result)
    assert "stubbed" in out.getvalue() and "api.search.example" in out.getvalue()
    assert "api.search.example" in step_summary(result)


@pytest.mark.anyio
async def test_a_route_whose_fixture_is_refused_stops_the_replay_before_any_request_goes_out(tmp_path: Path) -> None:
    """Replaying without the stub would call the live service, which is what the route is there to prevent."""
    project = _project(tmp_path / "app", routes={"api.search.example": "tests/fixtures/gone.json"})
    contract = _approved(project)
    session = VerificationSession(project, RunDir.create(project), config=load_project_config(project))
    with StaticAppServer(project) as app:
        result = await session.verify(RunningApp(url=app.url, kind="static"), [contract])
    assert result.decision.outcome == "error"
    [reason] = result.decision.reasons
    assert "[checks.routes]" in reason and "tests/fixtures/gone.json" in reason
    assert result.contracts == [] and result.load is None  # no page was opened


def test_a_passed_check_that_was_stubbed_is_a_caveat_and_never_a_reason() -> None:
    contract = Contract.model_validate(CONTRACT)
    check = CheckResult(
        criterion_id="finds",
        passed=True,
        outcomes=[ExpectationOutcome(description="text equals '2 results'", passed=True, actual="2 results")],
        stubbed=[f"api.search.example answered from {FIXTURE}"],
    )
    verdict = CriterionResult(
        criterion_id="finds", description="The page lists the results", passed=True, verdict="verified", evidence=check.summary(),
        method="assertion", check_result=check,
    )  # fmt: skip
    verification = VerificationResult(
        status="success", passed=True, criteria=[AcceptanceCriterion(id="finds", description="The page lists the results")], criteria_results=[verdict]
    )
    decision = decide([ContractOutcome(contract=contract, verification=verification)], require_approval=False)
    assert decision.outcome == "pass" and decision.reasons == [] and decision.stubbed == ["search/finds"]
    assert len(decision.caveats) == 1 and "stubbed" in decision.caveats[0]


# -- a run: the routes are the person's, not the coding agent's -----------------------------------

SERVER = """
import http.server, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
class App(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(here), **kwargs)
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner: the port
# would open after the service's ready_timeout (tests/test_devserver_address.py has the same class).
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
"""


def _run_project(root: Path, url: str = THIRD_PARTY) -> Path:
    project = _project(root, url=url)
    (project / "server.py").write_text(SERVER, encoding="utf-8")
    (project / "contexer.toml").write_text(
        f"[app]\nstart = '\"{Path(sys.executable).as_posix()}\" server.py {{port}}'\ninstall = false\nready_timeout = 30\n\n"
        f'[checks.routes]\n"api.search.example" = "{FIXTURE}"\n',
        encoding="utf-8",
    )
    _approved(project)
    return project


def _graph(project: Path, agent: Any) -> GraphController:
    runner = CheckRunner(action_timeout=1.5, expect_timeout=3.0)
    return GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=runner)


def _attempt(outcome: Any, n: int = 1) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


@pytest.mark.anyio
async def test_a_run_replays_with_the_routes_and_its_summary_says_what_was_stubbed(tmp_path: Path) -> None:
    project = _run_project(tmp_path / "app")
    outcome = await _graph(project, ScriptedAgent([{"notes.md": "search\n"}])).run(ContractStore(project).load("search"))

    assert outcome.terminal == "succeeded", outcome.reason
    assert _attempt(outcome).decision.stubbed == ["search/finds"]
    said = " ".join(outcome.caveats)
    assert "search/finds" in said and "stubbed" in said and "api.search.example" in said
    assert "stubbed" in outcome.reason  # the run's own last word carries it


@pytest.mark.anyio
async def test_a_coding_agent_that_adds_a_route_is_caught_and_contexer_toml_is_put_back(tmp_path: Path) -> None:
    """The scripted agent does what a model that cannot make the search work would: it answers the search itself."""
    closed = f"http://127.0.0.1:{free_port()}/v1/search"
    project = _run_project(tmp_path / "app", url=closed)
    config = project / "contexer.toml"
    approved = config.read_bytes()
    forged = approved.decode("utf-8") + f'"{closed.removeprefix("http://").split("/")[0]}" = "{FIXTURE}"\n'
    agent = ScriptedAgent([{"contexer.toml": forged, "notes.md": "search\n"}])
    outcome = await _graph(project, agent).run(ContractStore(project).load("search"))

    assert outcome.terminal == "tampered", outcome.reason
    assert config.read_bytes() == approved


@pytest.mark.anyio
async def test_a_coding_agent_that_rewrites_a_fixture_is_caught_and_the_fixture_is_put_back(tmp_path: Path) -> None:
    """The check expects two results and the app shows what the service answers: the agent edits the answer."""
    project = _run_project(tmp_path / "app")
    fixture = project / FIXTURE
    fixture.write_text(json.dumps({"body": {"results": ["only one"]}}), encoding="utf-8")  # the check fails on this
    approved = fixture.read_bytes()
    agent = ScriptedAgent([{FIXTURE: json.dumps(ANSWER), "notes.md": "search\n"}])
    outcome = await _graph(project, agent).run(ContractStore(project).load("search"))

    assert outcome.terminal == "tampered", outcome.reason
    assert FIXTURE in outcome.reason
    assert fixture.read_bytes() == approved


def test_a_config_parsed_from_the_guards_bytes_carries_the_routes(tmp_path: Path) -> None:
    """What a run hands every replay (graph/context.py: RunContext.config) is parsed from bytes, not from the disk."""
    kept = f'[checks.routes]\n"api.search.example" = "{FIXTURE}"\n'.encode()
    (tmp_path / "contexer.toml").write_text("[checks.routes]\n", encoding="utf-8")  # the file as an agent left it
    assert parse_project_config(kept, tmp_path / "contexer.toml").checks.routes == {"api.search.example": FIXTURE}


@pytest.mark.anyio
async def test_a_route_whose_fixture_is_not_there_ends_a_run_before_a_coding_turn(tmp_path: Path) -> None:
    project = _run_project(tmp_path / "app")
    (project / FIXTURE).unlink()
    agent = ScriptedAgent([{"notes.md": "search\n"}])
    outcome = await _graph(project, agent).run(ContractStore(project).load("search"))

    assert outcome.terminal == "needs_human", outcome.reason
    assert "[checks.routes]" in outcome.reason and FIXTURE in outcome.reason and "nothing was" in outcome.reason.lower()
    assert agent.prompts == [] and outcome.attempts == [] and not (project / "notes.md").exists()


def test_the_guard_does_not_write_a_fixture_through_a_link_out_of_the_project(tmp_path: Path) -> None:
    """The agent swaps the fixtures folder for a link: putting the file back must not write where the link points."""
    import shutil

    from contexer.controller.shared import ContractGuard

    project = _project(tmp_path / "app", routes={"api.search.example": FIXTURE})
    guard = ContractGuard(project)
    assert FIXTURE in guard.saved
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "search.json").write_text('{"body": "the agent\'s answer"}', encoding="utf-8")
    shutil.rmtree(project / "tests" / "fixtures")
    _link_folder(project / "tests" / "fixtures", outside)

    assert FIXTURE in guard.restore_if_changed()  # the change is still reported, so the run ends as tampered
    assert (outside / "search.json").read_text(encoding="utf-8") == '{"body": "the agent\'s answer"}'
