"""What Contexer starts runs with the variables it has without Contexer: nothing of ``.env`` is given to it (#442).

The app's own reader decides which file counts (``.env.local`` before ``.env``, ``.env.test`` for a test), and in nearly
every reader a variable that is set wins over a file. With the values of ``.env`` given as variables, an app worked on
the hosted server although ``.env.local`` named a local one, and a test suite that reads no file and falls back to a
local database emptied the hosted one. The processes here are real; each says what it was given.
"""

from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from contexer.appserver.app import AppStartError, open_app
from contexer.appserver.reset import run_reset
from contexer.appserver.services import services_of
from contexer.config import project as project_config
from contexer.config.project import (
    AppSettings,
    ServiceSettings,
    given_to_the_app,
    load_project_config,
    load_project_env,
)
from contexer.controller import RunSettings
from contexer.crew.reviewer import CommandRun, ProjectCommand, failing_before_line, run_commands
from contexer.evidence import RunDir
from contexer.gate.session import VerificationSession
from contexer.github import handoff
from contexer.graph import GraphController, nodes
from contexer.integrations import replay as replaying
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

LIVE, LOCAL = "postgres://db.live.example/shop", "postgres://localhost/shop"
NAMES = ("DATABASE_URL", "ACME_API_KEY", "OTHER")
SAYS = "import os\nsaid = ' '.join(os.environ.get(name, '-') for name in ('DATABASE_URL', 'ACME_API_KEY', 'OTHER'))\n"
WRITES = SAYS + "import pathlib\npathlib.Path('seen.txt').write_text(said, encoding='utf-8')\n"
# Reads `.env` as dotenv does: a variable that is set wins over the file.
READS = (
    "import os, pathlib\n"
    "for line in pathlib.Path('.env').read_text(encoding='utf-8').split():\n"
    "    name, _, value = line.partition('=')\n"
    "    os.environ.setdefault(name, value)\n"
)
SERVES = """
import http.server, sys
class Says(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(said.encode())
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Says).serve_forever()
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(project_config, "_env_loaded", set())
    monkeypatch.setattr(project_config, "_APP_VALUES", {})
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CONTEXER_TEST_PYTHON", sys.executable)
    (tmp_path / ".env").write_text(f"DATABASE_URL={LIVE}\nACME_API_KEY=made-up-live\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(SAYS + SERVES, encoding="utf-8")
    (tmp_path / "once.py").write_text(WRITES, encoding="utf-8")
    return tmp_path


def _python(script: str) -> str:
    return f'"%CONTEXER_TEST_PYTHON%" {script}' if sys.platform == "win32" else f'"$CONTEXER_TEST_PYTHON" {script}'


def _settings(**settings: object) -> AppSettings:
    return AppSettings.model_validate({"start": _python("app.py {port}"), "ready_timeout": 40, **settings})


def _app_says(project: Path, settings: AppSettings) -> str:
    load_project_env(project)
    with open_app(project, settings=settings) as app:
        return urllib.request.urlopen(app.url, timeout=10).read().decode()


# -- each process Contexer starts -----------------------------------------------------


def test_the_app_is_given_nothing_of_env(project: Path) -> None:
    assert _app_says(project, _settings()) == "- - -"
    assert os.environ["ACME_API_KEY"] == "made-up-live"  # what Contexer reads for itself it keeps


def test_an_exported_variable_and_app_env_reach_the_app(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACME_API_KEY", "made-up-exported")
    assert _app_says(project, _settings(env={"OTHER": "chosen"})) == "- made-up-exported chosen"


def test_a_service_is_given_nothing_of_env(project: Path) -> None:
    load_project_env(project)
    services = services_of(project, [_service_that_ends(project)])
    try:
        assert services.start(go_on=True) is not None
    finally:
        services.stop()
    assert (project / "seen.txt").read_text(encoding="utf-8") == "- - -"


def _service_that_ends(project: Path) -> ServiceSettings:
    """It writes down what it was given and ends with an error, so its start is over once that is written, however slow the machine."""
    (project / "api.py").write_text(WRITES + "raise SystemExit(1)\n", encoding="utf-8")
    return ServiceSettings(name="api", start=_python("api.py"), ready_timeout=40, ready_url="http://127.0.0.1:1/")


def test_the_reset_is_given_nothing_of_env(project: Path) -> None:
    (project / "contexer.toml").write_text("[app]\nreset = 'a command'\n", encoding="utf-8")
    session = VerificationSession(project, RunDir.create(project))
    assert run_reset(_python("once.py"), project, session.app_env) is None
    assert (project / "seen.txt").read_text(encoding="utf-8") == "- - -"


@pytest.mark.parametrize("pass_env", [False, True])
def test_the_projects_own_tests_never_run_on_the_database_of_env(project: Path, pass_env: bool) -> None:
    """The suite of a project falls back to a local database and often empties it. ``pass_env`` is about the app."""
    (project / "contexer.toml").write_text(f"[app]\npass_env = {str(pass_env).lower()}\n", encoding="utf-8")
    load_project_env(project)
    [ran] = run_commands(project, [ProjectCommand(name="test", argv=[sys.executable, "once.py"])])
    assert ran.status == "passed", ran.output_tail
    assert (project / "seen.txt").read_text(encoding="utf-8") == "- - -"


def test_a_hook_of_the_project_is_given_nothing_of_env(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hand-over commits with the project's hooks, and husky's `pre-commit` often runs the tests."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    (project / ".env").write_text("ACME_API_KEY=made-up-live\nGITHUB_TOKEN=made-up-token\n", encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "a@b.invalid"], ["config", "user.name", "a"], ["config", "core.hooksPath", ".git/hooks"]):
        subprocess.run(["git", *args], cwd=project, check=True)
    hook = project / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\necho "key: $ACME_API_KEY" > seen.txt\n', encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    load_project_env(project)
    assert handoff._git_or_fail(project, "commit", "-q", "--allow-empty", "-m", "x") is not None
    assert (project / "seen.txt").read_text(encoding="utf-8").strip() == "key:"
    env = handoff._git_env(True)
    assert "ACME_API_KEY" not in env and env["GITHUB_TOKEN"] == "made-up-token"  # for a call to the remote, as before


# -- the app's own reader decides ------------------------------------------------------


def test_an_app_that_reads_env_itself_gets_a_value_that_changed_during_the_run(project: Path) -> None:
    """It kept the one from before, because that was given as a variable at every start (#361)."""
    (project / "app.py").write_text(READS + SAYS + SERVES, encoding="utf-8")
    load_project_env(project)
    with open_app(project, settings=_settings()) as app:
        assert LIVE in urllib.request.urlopen(app.url, timeout=10).read().decode()
        (project / ".env").write_text(f"DATABASE_URL={LOCAL}\n", encoding="utf-8")
        app.restart()
        assert LOCAL in urllib.request.urlopen(app.url, timeout=10).read().decode()


# -- an app that reads no file ---------------------------------------------------------


def test_pass_env_gives_the_values_to_the_app_its_services_and_the_reset(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "contexer.toml").write_text("[app]\npass_env = true\n", encoding="utf-8")
    assert _app_says(project, _settings(pass_env=True)) == f"{LIVE} made-up-live -"
    given = given_to_the_app(load_project_config(project).app)
    assert given["DATABASE_URL"] == LIVE and VerificationSession(project, RunDir.create(project)).app_env == given
    monkeypatch.setenv("DATABASE_URL", LOCAL)  # exported by the person, and `[app] env`, win over the file
    assert _app_says(project, _settings(pass_env=True, env={"ACME_API_KEY": "chosen"})) == f"{LOCAL} chosen -"


def test_pass_env_reaches_a_service(project: Path) -> None:
    load_project_env(project)
    with pytest.raises(AppStartError), open_app(project, settings=_settings(pass_env=True, services=[_service_that_ends(project)])):
        pass
    assert (project / "seen.txt").read_text(encoding="utf-8") == f"{LIVE} made-up-live -"


def test_the_projects_own_file_counts_before_one_above_it(project: Path) -> None:
    inner = project / "web"
    inner.mkdir()
    (inner / ".env").write_text(f"DATABASE_URL={LOCAL}\n", encoding="utf-8")
    load_project_env(project)  # the one nearest the folder a command is started in is read first
    load_project_env(inner)
    assert given_to_the_app(_settings(pass_env=True))["DATABASE_URL"] == LOCAL


def test_pass_env_says_which_names_now_win_over_another_file(project: Path) -> None:
    """With the value given as a variable, `.env.local` no longer counts for it: the hosted server is back."""
    (project / ".env.local").write_text(f"DATABASE_URL={LOCAL}\nOWN=1\n", encoding="utf-8")
    load_project_env(project)
    said: list[str] = []
    with open_app(project, settings=_settings(pass_env=True), on_status=said.append):
        pass
    [line] = [line for line in said if "pass_env" in line]
    assert "DATABASE_URL" in line and ".env.local" in line and "ACME_API_KEY" not in line and "OWN" not in line
    assert LIVE not in line and LOCAL not in line
    said.clear()
    with open_app(project, settings=_settings(), on_status=said.append):
        pass
    assert not [line for line in said if "pass_env" in line]


def test_pass_env_gives_no_repository_token(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    (project / ".env").write_text("GITHUB_TOKEN=made-up\nDATABASE_URL=x\n", encoding="utf-8")
    load_project_env(project)
    assert set(given_to_the_app(_settings(pass_env=True))) == {"DATABASE_URL"}


def test_a_service_that_ends_for_want_of_a_name_of_env_is_told_too(project: Path) -> None:
    (project / "once.py").write_text("import sys\nsys.exit('DATABASE_URL is not set')\n", encoding="utf-8")
    load_project_env(project)
    service = ServiceSettings(name="api", start=_python("once.py"), ready_timeout=20, ready_url="http://127.0.0.1:1/")
    with pytest.raises(AppStartError, match="api.*pass_env = true"), open_app(project, settings=_settings(services=[service])):
        pass


@pytest.mark.parametrize("missing, told", [("DATABASE_URL", True), ("SOMETHING_ELSE", False)])
def test_an_app_that_ends_for_want_of_a_name_of_env_is_told_of_pass_env(project: Path, missing: str, told: bool) -> None:
    (project / "app.py").write_text(f"import sys\nsys.exit('{missing} is not set')\n", encoding="utf-8")
    load_project_env(project)
    with pytest.raises(AppStartError) as failed, open_app(project, settings=_settings()):
        pass
    assert ("pass_env = true" in str(failed.value)) is told
    assert LIVE not in str(failed.value)


def test_a_reset_that_fails_for_want_of_a_name_of_env_is_told_of_pass_env(project: Path) -> None:
    (project / "once.py").write_text("import sys\nsys.exit('KeyError: DATABASE_URL')\n", encoding="utf-8")
    load_project_env(project)
    assert "pass_env = true" in (run_reset(_python("once.py"), project, {}) or "")
    assert "pass_env" not in (run_reset(_python("once.py"), project, given_to_the_app(_settings(pass_env=True))) or "")


def test_a_reset_is_told_too_when_only_its_command_names_the_variable(project: Path) -> None:
    """`psql "$DATABASE_URL"` with an empty value says that no server answers here, and names nothing."""
    (project / "once.py").write_text("import sys\nsys.exit('could not connect')\n", encoding="utf-8")
    load_project_env(project)
    named = "%DATABASE_URL%" if sys.platform == "win32" else "$DATABASE_URL"
    assert "pass_env = true" in (run_reset(_python(f'once.py "{named}"'), project, {}) or "")


HINTS = [
    ("KeyError: 'DATABASE_URL'", "", True),
    ("database_url\n  Field required [type=missing]", "", True),  # pydantic prints the name of the field
    ("MY_DATABASE_URL is not set; DATABASE_URL_2 neither", "", False),
    ("bad port in DATABASE_URL", f"DATABASE_URL={LOCAL}\n", False),  # the app reads its files, or it would lose this one
    ("> cross-env NODE_ENV=development vite\nDEBUG: started on PORT", "", False),
]


@pytest.mark.parametrize(("printed", "local", "told"), HINTS)
def test_when_pass_env_is_named(project: Path, printed: str, local: str, told: bool) -> None:
    (project / ".env").write_text(f"DATABASE_URL={LIVE}\nNODE_ENV=production\nDEBUG=1\nPORT=3000\n", encoding="utf-8")
    if local:
        (project / ".env.local").write_text(local, encoding="utf-8")
    load_project_env(project)
    said = project_config.pass_env_hint(printed, project)
    assert ("pass_env = true" in said and "DATABASE_URL" in said) is told and bool(said) is told


def test_the_projects_own_commands_that_fail_for_want_of_a_name_are_told_of_it(project: Path) -> None:
    load_project_env(project)
    failed = CommandRun(name="test", command="npm run test", status="failed", output_tail="Error: DATABASE_URL is not set")
    said = failing_before_line([failed], project)
    assert "`npm run test` fails before this change" in said and "DATABASE_URL" in said and "pass_env" not in said
    assert "DATABASE_URL" not in failing_before_line([failed.model_copy(update={"output_tail": "1 test failed"})], project)


# -- the coding agent is not sent to change contexer.toml ------------------------------


SERVE_TODO = """
import http.server, os, sys
{first}
http.server.test(HandlerClass=http.server.SimpleHTTPRequestHandler, port=int(sys.argv[1]), bind="127.0.0.1")
"""


def _served_todo(tmp_path: Path, first: str = "") -> Path:
    project = copy_todo(tmp_path)
    (project / "serve.py").write_text(SERVE_TODO.format(first=first), encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '{_python('serve.py {port}')}'\nready_timeout = 40\n", encoding="utf-8")
    (project / ".env").write_text(f"DATABASE_URL={LIVE}\n", encoding="utf-8")
    load_project_env(project)
    return project


async def _run(project: Path, agent: RecordingAgent) -> Any:
    settings = RunSettings(max_repair_rounds=1, review=False, plan=False)
    return await GraphController(project, agent, settings, runner=fast_runner()).run(contract(project))


@pytest.mark.anyio
async def test_a_run_stops_before_the_first_turn_when_the_app_lacks_a_name_of_env(project: Path, tmp_path: Path) -> None:
    agent = RecordingAgent([{"app.js": GOOD_JS}])
    outcome = await _run(_served_todo(tmp_path / "todo-app", 'os.environ["DATABASE_URL"]'), agent)
    assert agent.prompts == [] and outcome.terminal == "needs_human"
    assert "pass_env = true" in outcome.reason and "nothing was spent" in outcome.reason and LIVE not in outcome.reason


@pytest.mark.anyio
async def test_a_page_is_not_started_to_find_that_out(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Files that are served as they are read no variable, whatever `.env` beside them holds."""
    folder = copy_todo(tmp_path / "todo-app")
    (folder / ".env").write_text(f"DATABASE_URL={LIVE}\n", encoding="utf-8")
    load_project_env(folder)
    agent, start, turns_before = RecordingAgent([{"app.js": GOOD_JS}]), nodes._start_app, list[int]()

    def started(ctx: Any, changed: list[str]) -> str | None:
        turns_before.append(len(agent.prompts))
        return start(ctx, changed)

    monkeypatch.setattr(nodes, "_start_app", started)
    outcome = await _run(folder, agent)
    assert outcome.terminal == "succeeded" and turns_before and 0 not in turns_before


@pytest.mark.anyio
async def test_the_agent_is_told_the_error_and_not_the_setting(project: Path, tmp_path: Path) -> None:
    """contexer.toml is closed to it: a turn that wrote `pass_env` there would end the run as tampered."""
    folder = _served_todo(tmp_path / "todo-app")
    broken = SERVE_TODO.format(first='os.environ["DATABASE_URL"]')
    agent = RecordingAgent([{"app.js": GOOD_JS + "// one\n", "serve.py": broken}, {"app.js": GOOD_JS + "// two\n"}])
    outcome = await _run(folder, agent)
    assert len(agent.prompts) == 2 and "DATABASE_URL" in agent.prompts[1]
    assert not [prompt for prompt in agent.prompts if "pass_env" in prompt]
    assert "pass_env = true" in outcome.reason


@pytest.mark.anyio
async def test_a_check_that_fails_on_an_app_whose_log_names_a_variable_of_env_says_it(project: Path, tmp_path: Path) -> None:
    """An app can start, answer 200 and show nothing. The person is told beside the result, an agent that asked is not."""
    folder = _served_todo(tmp_path / "todo-app", 'print("DATABASE_URL is not set, using nothing", flush=True)')
    checks = [contract(folder)]
    passed = await replaying.replay(folder, checks, fast_runner())
    assert passed.decision.outcome == "pass" and not [line for line in passed.decision.caveats if "pass_env" in line]
    (folder / "app.js").write_text("throw new Error('nothing here');\n", encoding="utf-8")
    failed = await replaying.replay(folder, checks, fast_runner())
    assert failed.decision.outcome == "fail" and [line for line in failed.decision.caveats if "pass_env = true" in line]
    assert "pass_env" not in replaying.verdict(failed, then="call it again")
