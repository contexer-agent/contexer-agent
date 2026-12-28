"""A right app that keeps data fails without `[app] reset`, and Contexer says so (issue 537).

Seen with a small notes server and a new user's contexer.toml: "After one note the count says 1 notes" failed with "3
notes", because the checks before it had added two. No line said that nothing puts the data back.

So a failed check says how many checks before it may have changed the app's data, where data can be why it failed, and a
command that ends says once that what the checks added is still there. Both are for a person: no verdict changes, and a
coding agent is told neither, because "left data may be why" is an excuse for a real fault.
"""

from __future__ import annotations

import io
import json
import re
import socketserver
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app, term
from contexer.cli.gate_cli import render_result
from contexer.cli.run_cli import _render
from contexer.cli.runview import RunView
from contexer.contract import Contract, ContractStore
from contexer.gate.models import ContractOutcome, GateDecision, RunResult
from contexer.graph.context import RunEvent
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from tests.test_pass_on_left_data import _go, _no_page  # noqa: F401  (_no_page: the runs here open no page either)

STILL = "may have changed the app's data, and nothing puts it back"
REMEDY = "Set [app] reset in contexer.toml to a command that puts the data back before each check."
TWO_AND_ITSELF = f"2 checks before this one and an earlier replay of it {STILL}: what they added to a file or a database is still there. {REMEDY}"
ONE_BEFORE = f"1 check before this one {STILL}: what it added to a file or a database is still there. {REMEDY}"

SERVER = """
import json, pathlib, socketserver, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
DATA = pathlib.Path(__file__).with_name("notes.json")
PAGE = '''<!doctype html><title>Notes</title><link rel="icon" href="data:,"><h1>Notes</h1>
<form method="post" action="/notes"><label>Note <input name="text"></label><button>Add</button></form>
<ul>{items}</ul><p id="count">{n} notes</p>'''
def kept():
    return json.loads(DATA.read_text()) if DATA.exists() else []
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE.format(items="".join(f"<li>{note}</li>" for note in kept()), n=len(kept())).encode()
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        text = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())["text"][0]
        DATA.write_text(json.dumps([*kept(), text]))
        self.send_response(303)
        self.send_header("location", "/")
        self.send_header("content-length", "0")
        self.end_headers()
    def log_message(self, *args):
        pass
class Quick(ThreadingHTTPServer):
    def server_bind(self):  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""


def _adds(note: str, expect: dict[str, Any]) -> dict[str, Any]:
    steps = [{"action": "fill", "target": {"label": "Note"}, "value": note}, {"action": "click", "target": {"role": "button", "name": "Add"}}]
    return {"steps": steps, "expect": [expect]}


ADDING = {
    "listed": _adds("Milk", {"kind": "visible", "target": {"text": "Milk"}}),
    "cleared": _adds("Bread", {"kind": "value", "target": {"label": "Note"}, "equals": ""}),
    "counted": _adds("Eggs", {"kind": "text", "target": {"css": "#count"}, "equals": "1 notes"}),
}
READING = {
    "titled": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Notes"}]},
    "wrong": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Tasks"}]},
}


@pytest.fixture(autouse=True)
def _a_persons_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)


def _contract(checks: dict[str, Any]) -> Contract:
    criteria = [{"id": cid, "description": f"The {cid} one", "verification_method": "interactive_test", "check": check} for cid, check in checks.items()]
    return Contract.model_validate({"id": "notes", "goal": "People can keep notes", "criteria": criteria}).approved_by("tester")


def _project(root: Path, checks: dict[str, Any], *, reset: bool = False, page: str = "") -> Path:
    """The notes server, or with ``page`` a folder with that one page."""
    project = root / "app"
    project.mkdir()
    if page:
        (project / "index.html").write_text(page, encoding="utf-8")
    else:
        (project / "server.py").write_text(SERVER, encoding="utf-8")
        (project / "reset.py").write_text("import pathlib\npathlib.Path('notes.json').write_text('[]')\n", encoding="utf-8")
        python = Path(sys.executable).as_posix()
        more = f"reset = '\"{python}\" reset.py'\n" if reset else ""
        (project / "contexer.toml").write_text(f"[app]\nstart = '\"{python}\" server.py {{port}}'\nready_timeout = 60\n{more}", encoding="utf-8")
    ContractStore(project).save(_contract(checks))
    return project


def _verified(project: Path, *more: str) -> SimpleNamespace:
    """`contexer verify --all` as a person runs it: what the terminal said, the checks of the evidence, and the report."""
    ran = CliRunner().invoke(app, ["verify", "--all", "--json", "--dir", str(project), *more], env={"COLUMNS": "400"})
    result = RunResult.model_validate_json(ran.stdout)
    rows = {r.criterion_id: r.check_result for o in result.contracts if o.verification for r in o.verification.criteria_results}
    report = Path(result.run_dir, "report.html").read_text(encoding="utf-8")
    return SimpleNamespace(code=ran.exit_code, said=" ".join(ran.stderr.split()), result=result, rows=rows, report=report)


# -- `contexer verify` on a real app, in a browser ------------------------------------------------------------------------


def test_the_notes_server_fails_and_the_failure_names_the_reset(tmp_path: Path) -> None:
    ran = _verified(_project(tmp_path, ADDING))

    assert ran.code == 1 and ran.result.decision.refuted == 1  # a hint, and the verdict is what it was
    assert ran.said.count(TWO_AND_ITSELF) == 1, ran.said
    assert ran.said.index("The counted one") < ran.said.index(TWO_AND_ITSELF) < ran.said.index("FAIL:")
    assert ran.said.count("[app] reset") == 1 and ran.said.count(STILL) == 1  # one text, not a second at the end
    assert ran.rows["counted"].left_data == TWO_AND_ITSELF
    assert ran.rows["listed"].left_data == ran.rows["cleared"].left_data == ""
    assert TWO_AND_ITSELF.replace("'", "&#x27;") in ran.report
    assert not any("[app] reset" in reason for reason in ran.result.decision.reasons)  # those go to an agent and a commit status
    assert "[app] reset" not in ran.rows["counted"].failure_report() + ran.rows["counted"].summary()


def test_with_a_reset_the_notes_server_passes_and_nothing_is_said(tmp_path: Path) -> None:
    ran = _verified(_project(tmp_path, ADDING, reset=True))

    assert ran.code == 0 and ran.result.decision.verified == 3
    assert STILL not in ran.said and "[app] reset" not in ran.said and "[app] reset" not in ran.report
    assert not any(check.left_data for check in ran.rows.values())


def test_checks_that_pass_and_added_something_say_once_that_it_is_still_there(tmp_path: Path) -> None:
    project = _project(tmp_path, {cid: ADDING[cid] for cid in ("listed", "cleared")})
    ran = _verified(project)

    assert ran.code == 0
    assert f"Data 2 checks {STILL}: what they added to a file or a database is still there. {REMEDY}" in ran.said, ran.said
    assert json.loads((project / "notes.json").read_text(encoding="utf-8")) == ["Milk", "Bread"]  # which is so


def test_an_app_whose_checks_only_read_gets_neither_text(tmp_path: Path) -> None:
    ran = _verified(_project(tmp_path, READING))
    assert ran.code == 1 and not ran.rows["wrong"].passed
    assert STILL not in ran.said and "[app] reset" not in ran.said and ran.rows["wrong"].left_data == ""


def test_a_static_page_gets_neither_text(tmp_path: Path) -> None:
    """Its button sends a POST too, which a server of files does not keep."""
    page = '<!doctype html><link rel="icon" href="data:,"><h1>Notes</h1><p id="count">0 notes</p><label>Note <input></label><button onclick="fetch(\'/notes\', {method: \'POST\'})">Add</button>'
    ran = _verified(_project(tmp_path, {"asks": ADDING["counted"], "wrong": READING["wrong"]}, page=page))
    assert ran.code == 1 and ran.rows["asks"].wrote and not ran.rows["wrong"].server_trouble
    assert STILL not in ran.said and "[app] reset" not in ran.said and ran.rows["wrong"].left_data == ""


# -- where data can be why, and where not --------------------------------------------------------------------------------


class _Quick(ThreadingHTTPServer):
    def server_bind(self) -> None:  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])


@pytest.fixture
def rows() -> Iterator[str]:
    """The address of an app that takes a save on every page, and answers 500 on `/broken`."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            page = '<!doctype html><link rel="icon" href="data:,"><h1>Notes</h1><button onclick="fetch(\'/rows\', {method: \'POST\'})">Add</button>'
            raw = page.encode()
            self.send_response(500 if self.path == "/broken" else 200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = _Quick(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _of(path: str, *steps: dict[str, Any], says: str = "Notes", **more: Any) -> Check:
    expect = [{"kind": "text", "target": {"role": "heading"}, "equals": says}]
    return Check.model_validate({"steps": [{"action": "goto", "value": path}, *steps], "expect": expect, **more})


def _press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


ADDS, WRONG = _of("/", _press("Add")), _of("/", says="Tasks")


def _runner(*, stays: bool = True, again: bool = False) -> CheckRunner:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.5, replay_failed=again)
    runner.data_stays = stays
    return runner


@pytest.mark.anyio
async def test_only_a_failure_that_data_can_explain_gets_the_hint(rows: str) -> None:
    async def put_back(data: str | None = None) -> None:
        return None

    unset = _of("/", {"action": "fill", "target": {"role": "button", "name": "Add"}, "value": "${CONTEXER_TEST_NOT_SET}"})
    checks = {
        "before": WRONG,  # nothing was sent yet
        "adds": ADDS,
        "wrong": WRONG,
        "missing": _of("/", _press("Edit")),
        "broken": _of("/broken", says="Tasks"),  # the server says what is wrong
        "unset": unset,
        "own": WRONG.model_copy(update={"data": "full"}),  # began from its own data
        "after": WRONG,  # and that command took away what was there
    }
    runner = _runner()
    results = {r.criterion_id: r for r in await runner.run(rows, list(checks.items()), before_each=put_back)}

    assert [cid for cid, r in results.items() if r.passed] == ["adds"]
    assert {cid: r.left_data for cid, r in results.items() if r.left_data} == {"wrong": ONE_BEFORE, "missing": ONE_BEFORE}

    await runner.run(rows, [("adds", ADDS)])
    [gone] = await runner.run("http://127.0.0.1:1", [("wrong", WRONG)])
    assert gone.failed_step and gone.failed_step.startswith("navigation to") and gone.left_data == ""


@pytest.mark.anyio
async def test_a_check_that_added_something_itself_names_its_own_earlier_replay(rows: str) -> None:
    adds_wrong = _of("/", _press("Add"), says="Tasks")
    [failed] = await _runner(again=True).run(rows, [("adds", adds_wrong)])
    assert failed.left_data == f"An earlier replay of this check {STILL}: what it added to a file or a database is still there. {REMEDY}"
    [failed] = await _runner(again=True, stays=False).run(rows, [("adds", adds_wrong)])
    assert not failed.passed and failed.left_data == ""


def _failed(**more: Any) -> CheckResult:
    seen = {"outcomes": [ExpectationOutcome(description="the count", passed=False, actual="3 notes")], "got_to": 2, **more}
    return CheckResult(criterion_id="c", passed=False, **seen)


ERROR = [ExpectationOutcome(description="the count", passed=False, actual="error: Execution context was destroyed")]


@pytest.mark.parametrize(
    ("result", "can"),
    [
        (_failed(), True),
        (_failed(outcomes=[], failed_step="step 1 'click button \"Edit\"' (not found)", missing_target='button "Edit"', got_to=1), True),
        (_failed(server_trouble=["GET /api/notes 200 after 9.0 s"]), True),  # late, and it did answer
        (_failed(server_trouble=["GET /api/notes 500"]), False),
        (_failed(server_trouble=["GET /api/notes not answered"]), False),
        (_failed(rate_limited=["GET /api/notes"]), False),
        (_failed(signed_out="/login"), False),
        (_failed(outcomes=[], failed_step="step 1 'click' (needs a target)", got_to=1), False),
        (_failed(outcomes=[], failed_step="navigation to http://localhost/ (Timeout 15000ms exceeded.)", got_to=0), False),
        (_failed(outcomes=ERROR), False),
        (CheckResult(criterion_id="c", passed=False, failed_step="browser launch (no room)", no_browser="It did not start."), False),
        (CheckResult(criterion_id="c", passed=True, got_to=2), False),
    ],
    ids=["a wrong text", "a missing target", "late", "5xx", "no answer", "429", "signed out", "malformed", "no page", "an error", "no browser", "passed"],
)
def test_which_failures_data_can_explain(result: CheckResult, can: bool) -> None:
    from contexer.verification.left_data import can_be_why

    assert can_be_why(result) is can


def test_a_result_that_names_the_reset_already_has_no_hint_beside_it() -> None:
    held = _failed(left_data=ONE_BEFORE)
    held.not_counted()
    assert held.passed_on_left_data and held.left_data == ""


# -- what a terminal shows -------------------------------------------------------------------------------------------------


def _result(*results: CheckResult, stays: bool = True, caveats: tuple[str, ...] = (), checks: dict[str, Any] | None = None) -> RunResult:
    contract = _contract(checks or {r.criterion_id: READING["wrong"] for r in results})
    judged = [CriterionResult(criterion_id=r.criterion_id, description=r.criterion_id, passed=r.passed, method="assertion", check_result=r) for r in results]
    passed = all(r.passed for r in results)
    decision = GateDecision(outcome="pass" if passed else "fail", caveats=list(caveats))
    ran = ContractOutcome(contract=contract, verification=VerificationResult(passed=passed, criteria_results=judged))
    return RunResult(run_id="r", project_dir=".", started_at="", decision=decision, contracts=[ran], data_stays=stays)


def _shown(result: RunResult) -> str:
    out = io.StringIO()
    render_result(Console(file=out, width=500), result)
    return " ".join(out.getvalue().split())


def _wrote(cid: str) -> CheckResult:
    return CheckResult(criterion_id=cid, passed=True, wrote=True)


def test_the_second_hint_of_a_terminal_leaves_the_remedy_out() -> None:
    said = _shown(_result(_wrote("a"), _failed(left_data=ONE_BEFORE), _failed(left_data=ONE_BEFORE)))
    assert said.count("1 check before this one") == 2 and said.count(REMEDY) == 1
    assert "Data 1 check may" not in said


def test_the_end_line_is_not_printed_in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    passed, failed = _result(_wrote("a")), _result(_wrote("a"), _failed(left_data=ONE_BEFORE))
    assert f"Data 1 check {STILL}: what it added" in _shown(passed)
    monkeypatch.setenv("CI", "true")
    assert STILL not in _shown(passed)
    assert ONE_BEFORE in _shown(failed)  # why a check may have failed is said there too


def test_the_end_line_leaves_the_remedy_to_a_line_that_names_the_reset_already() -> None:
    named = "notes/a failed first and passed later. Such a pass counts only when the app's data is put back first: set [app] reset in contexer.toml."
    said = _shown(_result(_wrote("a"), caveats=(named,)))
    assert f"Data 1 check {STILL}: what it added to a file or a database is still there." in said and said.count("[app] reset") == 1


def test_no_end_line_where_the_data_is_put_back_or_nothing_was_sent() -> None:
    assert STILL not in _shown(_result(_wrote("a"), stays=False))
    assert STILL not in _shown(_result(CheckResult(criterion_id="a", passed=True)))


def test_a_command_of_app_data_takes_away_what_the_checks_before_it_added() -> None:
    checks = {"a": READING["titled"], "b": {**READING["titled"], "data": "full"}}
    assert STILL not in _shown(_result(_wrote("a"), CheckResult(criterion_id="b", passed=True), checks=checks))
    assert "Data 1 check may" in _shown(_result(_wrote("a"), _wrote("b"), checks=checks))


@pytest.mark.parametrize("plain", [False, True])
def test_the_run_view_says_it_under_the_check_that_failed(plain: bool) -> None:
    out = io.StringIO()
    console = term.plain_console(out) if plain else Console(file=out, width=500, force_terminal=False)
    checks = [{"id": cid, "verdict": "refuted", "evidence": 'got "3 notes"', "left_data": ONE_BEFORE} for cid in ("a", "b")]
    RunView(console).handle(RunEvent("verdict", "", {"n": 1, "outcome": "fail", "checks": checks}, 0.0))
    said = " ".join(out.getvalue().split())
    assert said.count("1 check before this one") == 2 and said.count(REMEDY) == 1, said


# -- a run, with a coding agent -------------------------------------------------------------------------------------------


def _end(outcome: Any) -> str:
    out = io.StringIO()
    _render(Console(file=out, width=900), outcome)
    return " ".join(out.getvalue().split())


@pytest.mark.anyio
async def test_a_run_tells_the_person_and_never_the_coding_agent(tmp_path: Path) -> None:
    """The check that fails runs after one that adds: a repair that reads "left data may be why" would stop looking."""
    ran = await _go(tmp_path, [{"greets.txt": "wrong"}, {"greets.txt": "still wrong"}], stores={"adds"}, order=("adds", "greets"))

    assert ran.outcome.terminal == "failed_checks" and len(ran.prompts) == 2
    [held] = [r.check_result for o in ran.outcome.final.contracts for r in o.verification.criteria_results if not r.passed]
    assert held.left_data.startswith("1 check before this one") and REMEDY in held.left_data
    for prompt in ran.prompts:
        assert "[app] reset" not in prompt and "nothing puts it back" not in prompt and "still there" not in prompt
    assert STILL not in _end(ran.outcome)  # the last verdict said it, right above


@pytest.mark.anyio
async def test_a_run_that_passes_says_at_its_end_what_is_still_in_the_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = await _go(tmp_path, [{"greets.txt": "new"}], stores={"adds"})

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    said = _end(ran.outcome)
    assert re.search(rf"Data 1 check {re.escape(STILL)}: what it added to a file or a database is still there\. {re.escape(REMEDY)}", said), said
    assert STILL not in ran.outcome.reason  # so not in a pull request, and no caveat makes it a draft
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert STILL not in _end(ran.outcome)


def test_a_result_that_cannot_be_read_is_no_second_crash_at_the_end_of_a_run(tmp_path: Path) -> None:
    from contexer.graph.replays import data_left

    def result(n: int) -> RunResult:
        return _result(_wrote("a")) if n == 1 else RunResult.model_validate_json("{")

    ctx: Any = SimpleNamespace(run=SimpleNamespace(path=tmp_path), result=result)
    assert data_left(ctx, [SimpleNamespace(n=1), SimpleNamespace(n=2)]).startswith(f"1 check {STILL}")  # type: ignore[list-item]


@pytest.mark.anyio
async def test_a_run_with_a_reset_says_nothing_of_the_data(tmp_path: Path) -> None:
    turns: list[dict[str, str | None]] = [{"greets.txt": "wrong"}, {"greets.txt": "new"}]
    ran = await _go(tmp_path, turns, stores={"adds"}, order=("adds", "greets"), extra="reset = 'exit 0'\n")
    assert ran.outcome.terminal == "succeeded" and STILL not in _end(ran.outcome)
    first = RunResult.model_validate_json((Path(ran.outcome.run_dir) / "attempt-1" / "run-result.json").read_text(encoding="utf-8"))
    assert not any(r.check_result.left_data for o in first.contracts for r in o.verification.criteria_results)


@pytest.mark.anyio
async def test_a_run_whose_reason_names_the_reset_says_the_rest_only(tmp_path: Path) -> None:
    """After a repair the reason says that the checks began from what earlier attempts stored, and names the reset."""
    ran = await _go(tmp_path, [{"greets.txt": "wrong"}, {"greets.txt": "new"}], stores={"adds"})
    assert ran.outcome.terminal == "succeeded" and "[app] reset" in ran.outcome.reason
    said = _end(ran.outcome)
    assert f"Data 1 check {STILL}" in said and REMEDY not in said
