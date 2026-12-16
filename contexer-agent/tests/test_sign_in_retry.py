"""#286: the [auth] sign-in is tried again where the same steps are known to have worked.

Seen on a live run (2026-12-15): after a coding turn the click on "Sign In" timed out, the button was still in
its loading state on a dev server that had just restarted. One try decided it. A session that is told the
steps worked before (``sign_in_tries``) now tries at most ``SIGN_IN_TRIES`` times, each later try after the
page went quiet and with longer limits. Every other sign-in is tried once: a wrong password typed three
times can lock a test account.

The app and the browser are real.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from contexer.appserver import open_app
from contexer.config.project import AuthSettings
from contexer.contract import Contract, ContractStore
from contexer.evidence.rundir import RunDir
from contexer.gate import session as session_module
from contexer.gate.session import SIGN_IN_TRIES, VerificationSession
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner

PASSWORD = "correct-horse-battery-staple"

LOGIN = """<!doctype html><title>Sign in</title><h1>Welcome back</h1>
<label>Email <input id="email"></label>
<label>Password <input id="password" type="password"></label>
<button id="go">Sign in</button>
<script>
document.getElementById("go").onclick = () => { document.cookie = "session=1; path=/"; location.href = "/dashboard"; };
</script>
"""
DASHBOARD = "<!doctype html><title>Dashboard</title><h1>Dashboard</h1>"

# The sign-in page counts how often it was loaded, outside the project (kept if the app is started again).
# On the loads SLOW names its button is still loading: disabled, a spinner and no text, as on the live run.
SERVER = """
import http.server, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
count = here.parent / "login-loads.txt"
SLOW = __SLOW__
class App(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/login":
            seen = (int(count.read_text()) if count.exists() else 0) + 1
            count.write_text(str(seen))
            body = (here / "login.html").read_text(encoding="utf-8")
            if SLOW(seen):
                body = body.replace('<button id="go">Sign in</button>', '<button id="go" disabled aria-busy="true"></button>')
        elif path == "/dashboard":
            body = (here / "dashboard.html").read_text(encoding="utf-8")
        else:
            body = "<!doctype html><title>Home</title><h1>Home</h1>"
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.send_header("content-length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner.
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
"""

TOML = """[app]
start = '"__PYTHON__" server.py {port}'
install = false
ready_timeout = 30

[auth]
url = "/login"
steps = [
  { action = "fill", target = { label = "Email" }, value = "demo@example.com" },
  { action = "fill", target = { label = "Password" }, value = "__PASSWORD__" },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "visible", target = { role = "heading", name = "Dashboard" } }]
"""

SHOWS = Check.model_validate(
    {"steps": [{"action": "goto", "value": "/dashboard"}], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Dashboard"}}]}
)
AUTH = AuthSettings.model_validate(
    {
        "url": "/login",
        "steps": [
            {"action": "fill", "target": {"label": "Email"}, "value": "demo@example.com"},
            {"action": "fill", "target": {"label": "Password"}, "value": PASSWORD},
            {"action": "click", "target": {"role": "button", "name": "Sign in"}},
        ],
        "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Dashboard"}}],
    }
)


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)


def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0)


def project_behind_sign_in(root: Path, slow: str) -> tuple[Path, Contract]:
    """An app behind a sign-in; ``slow`` says on which loads of the sign-in page its button is still loading."""
    project = root / "app"
    project.mkdir(parents=True)
    (project / "server.py").write_text(SERVER.replace("__SLOW__", slow), encoding="utf-8")
    (project / "login.html").write_text(LOGIN, encoding="utf-8")
    (project / "dashboard.html").write_text(DASHBOARD, encoding="utf-8")
    (project / "contexer.toml").write_text(
        TOML.replace("__PYTHON__", Path(sys.executable).as_posix()).replace("__PASSWORD__", PASSWORD), encoding="utf-8"
    )
    contract = Contract.model_validate(
        {
            "version": 1,
            "id": "dash",
            "goal": "The dashboard has a heading",
            "criteria": [
                {
                    "id": "shows",
                    "description": "The dashboard shows its heading",
                    "verification_method": "interactive_test",
                    "check": json.loads(SHOWS.model_dump_json(exclude_none=True)),
                }
            ],
        }
    ).approved_by("tester")
    ContractStore(project).save(contract)
    return project, contract


def loads(project: Path) -> int:
    count = project.parent / "login-loads.txt"
    return int(count.read_text()) if count.exists() else 0


# -- the tries --------------------------------------------------------------------------------------------


def test_the_number_of_tries_is_written_down() -> None:
    assert SIGN_IN_TRIES == 3


@pytest.mark.anyio
async def test_a_session_signs_in_once_unless_it_is_told_the_steps_worked_before(tmp_path: Path) -> None:
    """Wrong credentials must not be typed three times: an account can be locked for that."""
    project, _contract = project_behind_sign_in(tmp_path, "lambda seen: True")
    session = VerificationSession(project, RunDir.create(project), auth=AUTH)
    session.verifier.runner = runner()
    assert session.sign_in_tries == 1
    with open_app(project, None) as app:
        assert await session.signed_in_state(app) is None
    assert session.sign_in_error is not None and "Sign in" in session.sign_in_error
    assert PASSWORD not in session.sign_in_error
    assert session.sign_in_tried == 1 and loads(project) == 1


@pytest.mark.anyio
async def test_a_sign_in_that_is_slow_once_works_on_the_second_try(tmp_path: Path) -> None:
    project, _contract = project_behind_sign_in(tmp_path, "lambda seen: seen == 1")
    session = VerificationSession(project, RunDir.create(project), auth=AUTH)
    session.verifier.runner = runner()
    session.sign_in_tries = SIGN_IN_TRIES
    with open_app(project, None) as app:
        state = await session.signed_in_state(app)
    assert state is not None and session.sign_in_error is None
    assert session.sign_in_tried == 2 and loads(project) == 2


@pytest.mark.anyio
async def test_a_sign_in_that_never_works_is_tried_the_stated_number_of_times_and_no_more(tmp_path: Path) -> None:
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: True")
    session = VerificationSession(project, RunDir.create(project), auth=AUTH)
    session.verifier.runner = runner()
    session.sign_in_tries = SIGN_IN_TRIES
    with open_app(project, None) as app:
        result = await session.verify(app, [contract])
    assert session.sign_in_tried == SIGN_IN_TRIES and loads(project) == SIGN_IN_TRIES
    assert result.decision.outcome == "error" and result.contracts == []
    assert result.sign_in_failed and "Sign in" in result.sign_in_failed and result.sign_in_tries == SIGN_IN_TRIES
    [reason] = result.decision.reasons
    assert "Could not sign in" in reason and f"{SIGN_IN_TRIES} tries" in reason
    assert PASSWORD not in result.model_dump_json()
