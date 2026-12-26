"""What Contexer starts runs with the variables it has without Contexer: nothing of ``.env`` is given to it (#442).

The app's own reader decides which file counts (``.env.local`` before ``.env``, ``.env.test`` for a test), and in nearly
every reader a variable that is set wins over a file. With the values of ``.env`` given as variables, an app worked on
the hosted server although ``.env.local`` named a local one, and a test suite that reads no file and falls back to a
local database emptied the hosted one. The processes here are real; each says what it was given.
"""

from __future__ import annotations

import os
import sys
import urllib.request
from pathlib import Path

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
from contexer.crew.reviewer import ProjectCommand, run_commands
from contexer.evidence import RunDir
from contexer.gate.session import VerificationSession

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
    service = ServiceSettings(name="api", start=_python("app.py 0"), ready_timeout=0.1, ready_url="http://127.0.0.1:1/")
    (project / "app.py").write_text(WRITES + "import time; time.sleep(30)\n", encoding="utf-8")
    services = services_of(project, [service])
    try:
        services.start(go_on=True)  # it never answers: what it was given is all that is asked
        _wait_for(project / "seen.txt")
    finally:
        services.stop()
    assert (project / "seen.txt").read_text(encoding="utf-8") == "- - -"


def _wait_for(file: Path) -> None:
    import time

    ends = time.monotonic() + 20
    while not file.is_file() and time.monotonic() < ends:
        time.sleep(0.05)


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
