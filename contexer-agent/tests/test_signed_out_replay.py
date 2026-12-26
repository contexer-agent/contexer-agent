"""#290: a check that ends on the app's sign-in page was signed out, and is not said to name things wrongly.

Seen live (2026-12-16), in the trial replay of a draft on an app with a request rate limit: a check could not
find the search field other checks had just filled, and was told ``no field with placeholder "Search role,
skill, ..." on the page; closest: a textbox with placeholder "Email address", a textbox with placeholder
"Password"``. The browser was on the sign-in page: the app had dropped the session. The check was listed
under "could not run: the element is not there yet, or the check names it differently".

What holds now, each by code:

* a failed check of a signed-in replay whose page is at the ``[auth]`` address says the replay was signed
  out, and offers nothing from the sign-in page as a near match;
* Contexer signs in again and replays that check once, alone. A pass is proof and is not flaky;
* signed out again, it could not be checked: no failure, no regression, no redraft, no repair turn;
* a check whose own steps open the sign-in page, and one that runs signed out, are left as they were;
* a new sign-in is made once for a check, ``SIGN_IN_AGAIN_MAX`` times in a replay, and never after one failed.

The app is scripted: `/jobs` asks `/api/me` and goes to `/login` when the answer is not 200. The browser,
the sign-in and the checks are real.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.appserver import open_app
from contexer.cli.gate_cli import print_draft_preview
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.prompts import failure_report, repair_prompt
from contexer.controller.shared import score, sig_label, signatures
from contexer.evidence.report import render_report
from contexer.evidence.rundir import RunDir
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.gate.redraft import missed_steps
from contexer.gate.session import SIGN_IN_AGAIN_MAX, VerificationSession
from contexer.graph import GraphController, facts
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner, on_sign_in_page
from contexer.verification.verifier import Verifier

PASSWORD = "correct-horse-battery-staple"
SIGNED_OUT = "the replay was signed out: the browser was on /login"

# `sessions.txt`, `me.txt` (the calls of /api/me with a live session), `asked.txt` (all of them) and `sign-ins.txt`
# are kept outside the project, so they outlast a restart of the app.
# DROP says on which signed-in calls of /api/me the app ends the session; REFUSE which sign-ins it refuses.
SERVER = """
import http.server, json, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
kept = here.parent
DROP = __DROP__
REFUSE = __REFUSE__
LOGIN = '''<!doctype html><title>Sign in</title><h1>Sign in</h1>
<input id="email" placeholder="Email address"><input id="password" type="password" placeholder="Password">
<button id="go">Sign in</button><p role="alert" id="said"></p>
<script>
document.getElementById("go").onclick = async () => {
  const password = document.getElementById("password").value;
  const r = await fetch("/session", { method: "POST", body: JSON.stringify({ password }) });
  if (r.ok) location.href = "/welcome";
  else document.getElementById("said").textContent = "Wrong password: " + password;
};
</script>'''
JOBS = '''<!doctype html><title>Jobs</title><h1 id="who">Loading</h1><div id="tools"></div>
<script>
fetch("/api/me").then((r) => {
  if (!r.ok) { location.href = "/login"; return; }
  return r.json().then((u) => {
    document.getElementById("who").textContent = "Jobs for " + u.name;
    document.getElementById("tools").innerHTML = '<input placeholder="Search role, skill">';
  });
});
</script>'''
PAGES = {"/login": LOGIN, "/jobs": JOBS, "/welcome": "<!doctype html><title>Welcome</title><h1>Welcome</h1>"}
def count(name):
    file = kept / name
    seen = (int(file.read_text()) if file.exists() else 0) + 1
    file.write_text(str(seen))
    return seen
def sessions():
    file = kept / "sessions.txt"
    return file.read_text().split() if file.exists() else []
class App(http.server.BaseHTTPRequestHandler):
    def answer(self, status, body, kind="text/html", cookie=None):
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body.encode())))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body.encode())
    def do_GET(self):
        path = self.path.split("?")[0]
        if path != "/api/me":
            return self.answer(200, PAGES.get(path, "<!doctype html><title>Home</title><h1>Home</h1>"))
        count("asked.txt")
        sid = dict(p.strip().split("=", 1) for p in self.headers.get("Cookie", "").split(";") if "=" in p).get("sid")
        valid = sessions()
        if sid not in valid:
            return self.answer(401, '{"error": "signed out"}', "application/json")
        if DROP(count("me.txt")):
            (kept / "sessions.txt").write_text(" ".join(s for s in valid if s != sid))
            return self.answer(401, '{"error": "signed out"}', "application/json")
        self.answer(200, '{"name": "sam"}', "application/json")
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        n = count("sign-ins.txt")
        if REFUSE(n):
            return self.answer(401, "{}", "application/json")
        (kept / "sessions.txt").write_text(" ".join([*sessions(), str(n)]))
        self.answer(200, "{}", "application/json", cookie=f"sid={n}; Path=/")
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
  { action = "fill", target = { placeholder = "Email address" }, value = "demo@example.com" },
  { action = "fill", target = { placeholder = "Password" }, value = "__PASSWORD__" },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "visible", target = { role = "heading", name = "Welcome" } }]
"""

# The check of the issue: a step on a field the sign-in page does not have.
SEARCHES = Check.model_validate(
    {
        "steps": [{"action": "goto", "value": "/jobs"}, {"action": "fill", "target": {"placeholder": "Search role, skill"}, "value": "nurse"}],
        "expect": [{"kind": "visible", "target": {"text": "Jobs for sam"}}],
    }
)
SHOWS = Check.model_validate({"steps": [{"action": "goto", "value": "/jobs"}], "expect": [{"kind": "visible", "target": {"text": "Jobs for sam"}}]})
# About the sign-in page itself, and failing there.
ABOUT_SIGN_IN = Check.model_validate(
    {"steps": [{"action": "goto", "value": "/login"}], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Forgot password"}}]}
)
AS_A_VISITOR = Check.model_validate({**json.loads(SHOWS.model_dump_json(exclude_none=True)), "login": False})


def _contract(cid: str, *checks: tuple[str, Check]) -> Contract:
    made = Contract.model_validate(
        {
            "version": 1,
            "id": cid,
            "goal": f"The {cid} page works",
            "criteria": [
                {
                    "id": criterion,
                    "description": f"The {cid} page does {criterion}",
                    "verification_method": "interactive_test",
                    "check": json.loads(check.model_dump_json(exclude_none=True)),
                }
                for criterion, check in checks
            ],
        }
    )
    return made.approved_by("tester")


def _project(root: Path, drop: str, refuse: str = "lambda n: False") -> Path:
    project = root / "app"
    project.mkdir(parents=True)
    (project / "server.py").write_text(SERVER.replace("__DROP__", drop).replace("__REFUSE__", refuse), encoding="utf-8")
    (project / "contexer.toml").write_text(
        TOML.replace("__PYTHON__", Path(sys.executable).as_posix()).replace("__PASSWORD__", PASSWORD), encoding="utf-8"
    )
    return project


def _kept(project: Path, name: str) -> int:
    file = project.parent / name
    return int(file.read_text()) if file.exists() else 0


def _sign_ins(project: Path) -> int:
    return _kept(project, "sign-ins.txt")


def _runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0)


async def _verify(project: Path, *contracts: Contract) -> tuple[RunResult, VerificationSession]:
    session = VerificationSession(project, RunDir.create(project), verifier=Verifier(llm_provider=None, runner=_runner()))
    with open_app(project, None) as app:
        result = await session.verify(app, list(contracts))
    return result, session


def _checks(result: RunResult) -> dict[str, CheckResult]:
    return {
        f"{outcome.contract.id}/{r.criterion_id}": r.check_result
        for outcome in result.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.check_result is not None
    }


def _everything_kept(result: RunResult, session: VerificationSession) -> str:
    """The result as it is saved and shown, and every text file of the run folder."""
    files = "".join(p.read_text(encoding="utf-8", errors="replace") for p in session.run.path.rglob("*") if p.suffix in {".json", ".html", ".txt", ".log", ".md"})
    return result.model_dump_json() + render_report(result) + files


# -- the numbers, and the rule ------------------------------------------------------------------------------


def test_how_often_a_replay_signs_in_again_is_written_down() -> None:
    assert SIGN_IN_AGAIN_MAX == 2


def test_the_sign_in_page_is_known_by_its_address() -> None:
    app = "http://localhost:3000"
    assert on_sign_in_page(f"{app}/login", app, "/login", SHOWS) == "/login"
    assert on_sign_in_page(f"{app}/login/?next=%2Fjobs#top", app, "/login?next=/", SHOWS) == "/login"  # the path decides
    assert on_sign_in_page("http://127.0.0.1:3000/login", app, "/login", SHOWS) == "/login"  # the same machine
    assert on_sign_in_page(f"{app}/jobs", app, "/login", SHOWS) == ""
    assert on_sign_in_page(f"{app}/login/help", app, "/login", SHOWS) == ""
    assert on_sign_in_page("http://localhost:4000/login", app, "/login", SHOWS) == ""  # another site
    assert on_sign_in_page("about:blank", app, "/login", SHOWS) == ""
    assert on_sign_in_page(f"{app}/login", app, "", SHOWS) == ""  # no [auth]: no page is the sign-in page


def test_a_check_about_the_sign_in_page_is_never_called_signed_out() -> None:
    app = "http://localhost:3000"
    assert on_sign_in_page(f"{app}/login", app, "/login", ABOUT_SIGN_IN) == ""  # its own step opens it
    leaves = Check.model_validate(
        {"steps": [{"action": "click", "target": {"role": "button", "name": "Sign out"}}], "expect": [{"kind": "url", "contains": "/login"}, {"kind": "visible", "target": {"text": "Bye"}}]}
    )
    assert on_sign_in_page(f"{app}/login", app, "/login", leaves) == ""  # it expects to be there


def test_an_app_that_signs_in_and_works_at_one_address_cannot_be_told_apart() -> None:
    """The limit of the rule: where sign-in lands on the sign-in page's own path, the address says nothing."""
    app = "http://localhost:3000"
    assert on_sign_in_page(f"{app}/", app, "/", SHOWS, signed_in_url=f"{app}/") == ""
    assert on_sign_in_page(f"{app}/", app, "/", SHOWS, signed_in_url=f"{app}/#/inbox") == ""  # a hash router
    assert on_sign_in_page(f"{app}/login", app, "/login", SHOWS, signed_in_url=f"{app}/welcome") == "/login"


# -- the replay ---------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_that_was_signed_out_once_is_replayed_after_a_new_sign_in_and_passes(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: seen == 1")
    first, second = _contract("jobs", ("finds", SEARCHES)), _contract("board", ("shows", SHOWS))
    result, session = await _verify(project, first, second)

    checks = _checks(result)
    finds = checks["jobs/finds"]
    assert finds.passed, finds.summary()
    assert _sign_ins(project) == 2 and session.signed_in_again == 1  # one new sign-in, and the next contract uses it
    assert _kept(project, "me.txt") == 3  # the dropped replay, the one after the sign-in, the other contract's
    # It ran and passed: that is proof. It is not called flaky, which fails a merge gate in CI.
    assert not finds.flaky and not finds.limited and finds.signed_in_again and finds.signed_out == ""
    assert finds.first_failure == SIGNED_OUT
    assert SIGNED_OUT in finds.summary() and "after a new sign-in" in finds.summary()
    assert checks["board/shows"].passed and not checks["board/shows"].signed_in_again

    assert result.decision.outcome == "pass" and result.decision.reasons == [] and result.decision.flaky == []
    [caveat] = result.decision.caveats
    assert "jobs/finds" in caveat and SIGNED_OUT in caveat and "after a new sign-in" in caveat
    assert PASSWORD not in _everything_kept(result, session)

    out = io.StringIO()
    print_draft_preview(Console(file=out, width=200, force_terminal=False), result)
    assert "2 already pass" in out.getvalue() and SIGNED_OUT in " ".join(out.getvalue().split())


@pytest.mark.anyio
async def test_a_check_signed_out_again_after_the_new_sign_in_could_not_be_checked(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: True")
    contract = _contract("jobs", ("finds", SEARCHES))
    result, session = await _verify(project, contract)

    [finds] = _checks(result).values()
    assert not finds.passed and finds.limited and finds.signed_out == "/login" and finds.signed_in_again
    assert _sign_ins(project) == 2 and _kept(project, "me.txt") == 2  # one new sign-in and one replay for the check
    said = finds.summary()
    assert said.startswith(SIGNED_OUT), said
    assert "signed in again" in said and "sign-in page again" in said
    # Nothing of the sign-in page is offered as if it were the goal's page, and nobody is sent to rename a target.
    assert finds.near == "" and finds.missing_target == "" and finds.redirect_advice == ""
    report = finds.failure_report()
    for text in (said, report):
        assert "Email address" not in text and "closest" not in text and "login\": false" not in text
    assert "COULD NOT BE CHECKED" in report and "FAILED" not in report and "BLOCKED" not in report

    # The gate: not a pass (nothing ran to the end) and not a failure of the code.
    decision = result.decision
    assert decision.outcome == "needs_action" and (decision.verified, decision.refuted, decision.unverified) == (0, 0, 1)
    [reason] = decision.reasons
    assert reason.startswith(f"[jobs/finds] could not be checked: {SIGNED_OUT}")
    # No signature (so never a regression), no failure to diagnose, no step to redraft.
    assert signatures(result) == set() and facts._failures(result) == [] and missed_steps(contract, result) == []
    assert facts.only_not_checked(result).startswith("1 check could not be checked: " + SIGNED_OUT)
    assert "No repair turn" in facts.only_not_checked(result)
    assert PASSWORD not in _everything_kept(result, session)

    # The person approving a draft is not told the check names its target wrongly.
    out = io.StringIO()
    print_draft_preview(Console(file=out, width=200, force_terminal=False), result)
    shown = " ".join(out.getvalue().split())
    assert "1 could not be checked" in shown and SIGNED_OUT in shown
    assert "names it differently" not in shown and "Email address" not in shown


@pytest.mark.anyio
async def test_a_replay_signs_in_again_a_stated_number_of_times_and_once_for_a_check(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: True")
    contract = _contract("jobs", ("a", SHOWS), ("b", SHOWS), ("c", SHOWS), ("d", SHOWS))
    result, session = await _verify(project, contract)

    checks = list(_checks(result).values())
    assert all(c.limited and c.signed_out == "/login" for c in checks)
    assert session.signed_in_again == SIGN_IN_AGAIN_MAX and _sign_ins(project) == 1 + SIGN_IN_AGAIN_MAX
    assert [c.signed_in_again for c in checks] == [True, True, False, False]
    assert _kept(project, "asked.txt") == 2 + 2 + 1 + 1  # a check with no new sign-in is not replayed again
    assert "no new sign-in" in checks[2].summary() and checks[2].summary().startswith(SIGNED_OUT)
    assert result.decision.outcome == "needs_action" and result.decision.refuted == 0


@pytest.mark.anyio
async def test_a_new_sign_in_that_fails_is_the_last_and_shows_nothing_it_typed(tmp_path: Path) -> None:
    """The app refuses the second sign-in and prints the password it was sent. A third could lock the account."""
    project = _project(tmp_path, "lambda seen: True", refuse="lambda n: n >= 2")
    result, session = await _verify(project, _contract("jobs", ("a", SHOWS), ("b", SHOWS)))

    checks = list(_checks(result).values())
    assert all(c.limited and c.signed_out == "/login" and not c.signed_in_again for c in checks)
    assert _sign_ins(project) == 2  # the one that failed, and none after it
    assert session.sign_in_error is None  # the replay goes on: the first sign-in worked
    assert "no new sign-in" in checks[0].summary()
    assert result.decision.outcome == "needs_action" and result.decision.refuted == 0
    assert PASSWORD not in _everything_kept(result, session)
    assert PASSWORD not in "".join(result.decision.reasons)


@pytest.mark.anyio
async def test_a_check_about_sign_in_and_a_check_that_runs_signed_out_are_left_alone(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: False")
    result, session = await _verify(project, _contract("door", ("forgot", ABOUT_SIGN_IN), ("visitor", AS_A_VISITOR)))

    checks = _checks(result)
    for check in checks.values():
        assert not check.passed and not check.limited and check.signed_out == "" and not check.signed_in_again
    assert _sign_ins(project) == 1 and session.signed_in_again == 0
    assert checks["door/visitor"].redirect == "from /jobs to /login"  # said as it always was
    assert result.decision.outcome == "fail" and result.decision.refuted == 2
    assert {sig_label(s) for s in signatures(result)} == {"door/forgot", "door/visitor"}


@pytest.mark.anyio
async def test_a_runner_with_nothing_to_sign_in_again_says_signed_out_and_replays_nothing(tmp_path: Path) -> None:
    """A replay outside a session (no hook): the check is still not blamed, and is not replayed blind."""
    project = _project(tmp_path, "lambda seen: True")
    session = VerificationSession(project, RunDir.create(project), verifier=Verifier(llm_provider=None, runner=_runner()))
    with open_app(project, None) as app:
        state = await session.signed_in_state(app)
        bare = _runner()
        bare.sign_in_page = "/login"
        [result] = await bare.run(app.url, [("finds", SEARCHES)], storage_state=state)
    assert result.limited and result.signed_out == "/login" and not result.signed_in_again
    assert _sign_ins(project) == 1 and _kept(project, "me.txt") == 1


# -- a check that failed, and whose second replay was signed out (#295) -----------------------------------------

# Each fails on the app as it is: the page greets sam, and its field is "Search role, skill".
GREETS_ALEX = Check.model_validate({"steps": [{"action": "goto", "value": "/jobs"}], "expect": [{"kind": "visible", "target": {"text": "Jobs for alex"}}]})
WRONG_FIELD = Check.model_validate(
    {
        "steps": [{"action": "goto", "value": "/jobs"}, {"action": "fill", "target": {"placeholder": "Search jobs"}, "value": "nurse"}],
        "expect": [{"kind": "visible", "target": {"text": "Jobs for sam"}}],
    }
)
ONCE = "the replay that tells flaky from failed could not be made"


@pytest.mark.anyio
async def test_a_failed_check_signed_out_on_its_second_replay_is_replayed_after_a_new_sign_in_and_fails(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: seen == 2")  # the first replay fails; the second is signed out
    result, session = await _verify(project, _contract("jobs", ("greets", GREETS_ALEX)))

    [greets] = _checks(result).values()
    assert _sign_ins(project) == 2 and session.signed_in_again == 1
    assert _kept(project, "me.txt") == 3  # first, second, and one more: never a fourth
    assert not greets.passed and not greets.limited and not greets.flaky and greets.signed_out == ""
    assert greets.second_replay_stopped == "" and "Jobs for alex" in greets.summary()  # the third replay ran to the end
    assert result.decision.outcome == "fail" and (result.decision.refuted, result.decision.unverified) == (1, 0)
    assert PASSWORD not in _everything_kept(result, session)


@pytest.mark.anyio
async def test_a_failed_check_whose_later_replays_are_all_signed_out_is_the_failure_it_was(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: seen >= 2")
    contract = _contract("jobs", ("finds", WRONG_FIELD))
    result, session = await _verify(project, contract)

    [finds] = _checks(result).values()
    assert _sign_ins(project) == 2 and _kept(project, "me.txt") == 3
    # It ran and could not act once: that is what it is. It is not "could not be checked".
    assert not finds.passed and not finds.limited and not finds.flaky and finds.signed_out == "" and not finds.signed_in_again
    # What it saw is the first replay's page, not the sign-in page the later ones ended on.
    assert finds.missing_target == 'field with placeholder "Search jobs"' and "Search role, skill" in finds.near
    said = finds.summary()
    assert ONCE in said and SIGNED_OUT in said and "after a new sign-in" in said
    report = finds.failure_report()
    assert "COULD NOT BE CHECKED" not in report and ONCE in report
    for text in (said, report):
        assert "Email address" not in text
    # Its step goes back for a redraft, it is no check the app stopped, and a run is not ended for it.
    [missed] = missed_steps(contract, result)
    assert (missed.criterion_id, missed.step) == ("finds", 2)
    assert result.not_checked() == [] and facts.only_not_checked(result) == ""
    assert [failure.label for failure in facts._failures(result)] == ["jobs/finds"]
    assert PASSWORD not in _everything_kept(result, session)

    out = io.StringIO()
    print_draft_preview(Console(file=out, width=200, force_terminal=False), result)
    shown = " ".join(out.getvalue().split())
    assert "could not be checked" not in shown and "1 could not run" in shown
    assert ONCE in shown and SIGNED_OUT in shown and "Email address" not in shown


@pytest.mark.anyio
async def test_a_failed_check_signed_out_on_its_second_replay_with_no_sign_in_to_make_is_the_failure_it_was(tmp_path: Path) -> None:
    project = _project(tmp_path, "lambda seen: seen >= 2")
    session = VerificationSession(project, RunDir.create(project), verifier=Verifier(llm_provider=None, runner=_runner()))
    with open_app(project, None) as app:
        state = await session.signed_in_state(app)
        bare = _runner()
        bare.sign_in_page = "/login"
        [result] = await bare.run(app.url, [("greets", GREETS_ALEX)], storage_state=state)
    assert _sign_ins(project) == 1 and _kept(project, "me.txt") == 2  # no third replay
    assert not result.passed and not result.limited and result.signed_out == ""
    assert ONCE in result.summary() and "no new sign-in was made" in result.summary()


# -- what a run makes of it: no regression, no repair for it ----------------------------------------------------


def _signed_out_result(criterion_id: str = "finds") -> CheckResult:
    return CheckResult(
        criterion_id=criterion_id,
        passed=False,
        failed_step="step 2 'fill field with placeholder \"Search role, skill\"' (Timeout 1000ms exceeded)",
        blocked=True,
        signed_out="/login",
        signed_in_again=True,
    )


def _verdict(result: CheckResult, description: str) -> CriterionResult:
    return CriterionResult(
        criterion_id=result.criterion_id, description=description, passed=result.passed, evidence=result.summary(), method="assertion", check_result=result
    )


def _mixed() -> RunResult:
    """An earlier contract whose check was signed out, and the contract being built with a check that failed."""
    earlier, new = _contract("jobs", ("finds", SEARCHES)), _contract("home", ("greets", SHOWS))
    broken = CheckResult(
        criterion_id="greets",
        passed=False,
        outcomes=[ExpectationOutcome(description='"Welcome" is visible', passed=False, actual="not visible")],
    )
    outcomes = [
        ContractOutcome(contract=earlier, verification=VerificationResult(passed=False, criteria_results=[_verdict(_signed_out_result(), "Jobs can be searched")])),
        ContractOutcome(contract=new, verification=VerificationResult(passed=False, criteria_results=[_verdict(broken, "The home page greets")])),
    ]
    return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decide(outcomes))


def test_a_signed_out_check_is_no_signature_costs_no_score_and_is_not_a_failure_to_diagnose() -> None:
    result = _mixed()
    assert result.decision.outcome == "fail" and (result.decision.refuted, result.decision.unverified) == (1, 1)
    assert {sig_label(s) for s in signatures(result)} == {"home/greets"}
    assert score(result, "home") == 0
    assert [failure.label for failure in facts._failures(result)] == ["home/greets"]
    assert [label for label, _r in result.not_checked()] == ["jobs/finds"]
    assert result.rate_limited() == [] and facts.rate_limited_checks(result) == []  # it is not called a rate limit
    assert facts.only_not_checked(result) == ""  # another check failed: the repair goes on for that one


def test_the_repair_prompt_names_a_signed_out_check_apart_and_shows_nothing_of_the_sign_in_page() -> None:
    result = _mixed()
    prompt = repair_prompt(_contract("home", ("greets", SHOWS)), result, repeated=[], reverted_from=None)

    assert "1 check(s) did not pass" in prompt and "home/greets" in prompt
    aside = prompt[prompt.index("could not be checked") :]
    assert "jobs/finds" in aside and SIGNED_OUT in aside and "not regressions" in aside
    assert "429" not in prompt and "[checks] pause" not in prompt  # no rate limit was seen
    assert "Email address" not in prompt and "These are regressions" not in prompt
    findings = failure_report(result)
    assert "home/greets" in findings and SIGNED_OUT in findings and "Email address" not in findings


def test_the_report_says_the_replay_was_signed_out() -> None:
    html = render_report(_mixed())
    assert SIGNED_OUT in html and "Email address" not in html


class _Run:
    def __init__(self, project: Path, turns: list[dict[str, str | None]]) -> None:
        self.agent = ScriptedAgent(turns)
        self.events: list[tuple[str, str]] = []
        self.controller = GraphController(
            project,
            self.agent,
            RunSettings(max_repair_rounds=2, review=False),
            runner=_runner(),
            on_event=lambda kind, said: self.events.append((kind, said)),
        )

    def said(self) -> str:
        return " ".join(message for _kind, message in self.events)


def _attempt(outcome: Any, n: int = 1) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _run_project(root: Path, drop: str) -> tuple[Path, Contract, Contract]:
    """A new contract about the public page, and an earlier one behind the sign-in that passed before the change."""
    project = _project(root, drop)
    home = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Home"}}]})
    new, earlier = _contract("home", ("shows", home)), _contract("jobs", ("finds", SEARCHES))
    store = ContractStore(project)
    store.save(new)
    store.save(earlier)
    return project, new, earlier


@pytest.mark.anyio
async def test_a_run_whose_replay_is_signed_out_once_passes_with_no_repair_turn(tmp_path: Path) -> None:
    # Call 1 of /api/me is the replay before the first turn; call 2, the first after it, ends the session.
    project, new, earlier = _run_project(tmp_path, "lambda seen: seen == 2")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}])
    outcome = await run.controller.run(new, [earlier])

    assert outcome.terminal == "succeeded", outcome.reason
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]
    first = _attempt(outcome)
    assert first.decision.outcome == "pass" and first.decision.verified == 2
    assert any("jobs/finds" in caveat and SIGNED_OUT in caveat for caveat in first.decision.caveats)
    assert outcome.regressions == {}
    assert PASSWORD not in run.said()


@pytest.mark.anyio
async def test_a_run_whose_replay_is_always_signed_out_names_no_regression_and_sends_no_repair(tmp_path: Path) -> None:
    project, new, earlier = _run_project(tmp_path, "lambda seen: seen >= 2")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}, {"notes.md": "three\n"}])
    outcome = await run.controller.run(new, [earlier])

    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["baseline"]["passed"] == ["jobs/finds"], saved["baseline"]  # it passed before the change
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]  # no repair turn
    # Not a pass either: a change that broke the session would otherwise have hidden a failing check.
    assert outcome.terminal == "needs_human", outcome.reason
    assert outcome.regressions == {} and saved["regressions"] == {}
    assert "jobs/finds" in outcome.reason and SIGNED_OUT in outcome.reason and "No repair turn" in outcome.reason

    first = _attempt(outcome)
    assert first.decision.outcome == "needs_action" and first.decision.regressions == {}
    assert (first.decision.verified, first.decision.refuted, first.decision.unverified) == (1, 0, 1)
    assert any(reason.startswith(f"[jobs/finds] could not be checked: {SIGNED_OUT}") for reason in first.decision.reasons)
    assert outcome.attempts[0].signatures == []
    assert "Regression" not in run.said() and "regression" not in run.said()
    kept = "".join(
        p.read_text(encoding="utf-8", errors="replace") for p in Path(outcome.run_dir).rglob("*") if p.suffix in {".json", ".html", ".txt", ".log", ".md"}
    )
    assert SIGNED_OUT in kept and "broken in attempt" not in kept
    assert PASSWORD not in kept and PASSWORD not in run.said() and PASSWORD not in outcome.reason
