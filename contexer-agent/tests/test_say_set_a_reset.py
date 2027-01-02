"""A right app that keeps data fails without `[app] reset`, and Contexer says so (issue 537).

Seen with a small notes server and a new user's contexer.toml: "After one note the count says 1 notes" failed with "3
notes", because the checks before it had added two. No line said that nothing puts the data back.

So a failed check says how many checks may have saved something before it, where data can be why it failed, and a command
that ends says once what to do about it. Both say "may": a sign-in is sent like a save, and a run that goes back to an
earlier attempt takes its files away. Both are for a person: no verdict changes, and no prompt and no answer to a coding
agent holds them, because "left data may be why" is an excuse for a real fault.
"""

from __future__ import annotations

import asyncio
import io
import json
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

from contexer.agents import ScriptedAgent
from contexer.cli import app, term
from contexer.cli.gate_cli import render_result
from contexer.cli.run_cli import _render
from contexer.cli.runview import RunView
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.evidence.report import render_report
from contexer.gate.models import ContractOutcome, GateDecision, RunResult
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from contexer.integrations.replay import verdict
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import wait_in_run
from tests.test_pass_on_left_data import _go, _no_page, _Storing  # noqa: F401  (_no_page: the runs here open no page either)
from tests.test_stale_server import NEW
from tests.test_stale_server import _contract as _asks
from tests.test_stale_server import _project as _three_files

MAY = "may have saved something"  # both texts
KEPT = f"{MAY} that is still in the app's data."
TWO_AND_ITSELF = f"2 checks that ran earlier and an earlier replay of this one {KEPT}"
ONE_BEFORE = f"1 check that ran earlier {KEPT}"
ITSELF = f"An earlier replay of this check {KEPT}"
ADVICE = "If a check fails because of that, set [app] reset in contexer.toml to a command that puts the data back before each check."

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


def _row(count: int) -> str:
    """The last word of a command on the app's data."""
    return f"Data {count} check{'' if count == 1 else 's'} {MAY} in the app's data, and it may still be there. {ADVICE}"


def _contract(checks: dict[str, Any], contract_id: str = "notes") -> Contract:
    criteria = [{"id": cid, "description": f"The {cid} one", "verification_method": "interactive_test", "check": check} for cid, check in checks.items()]
    return Contract.model_validate({"id": contract_id, "goal": "People can keep notes", "criteria": criteria}).approved_by("tester")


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
    assert ran.said.count(TWO_AND_ITSELF) == ran.said.count(_row(3)) == 1, ran.said
    assert ran.said.index("The counted one") < ran.said.index(TWO_AND_ITSELF) < ran.said.index("FAIL:") < ran.said.index(_row(3))
    assert ran.said.count("[app] reset") == 1  # what was seen beside the failure, what to do about it once, at the end
    assert ran.rows["counted"].left_data == TWO_AND_ITSELF
    assert ran.rows["listed"].left_data == ran.rows["cleared"].left_data == ""
    assert ran.result.may_have_saved == ["notes/cleared", "notes/counted", "notes/listed"]
    assert ran.report.count(TWO_AND_ITSELF.replace("'", "&#x27;")) == ran.report.count(ADVICE) == ran.report.count("[app] reset") == 1
    assert not any("[app] reset" in reason for reason in ran.result.decision.reasons)  # those go to an agent and a commit status
    assert "[app] reset" not in ran.rows["counted"].failure_report() + ran.rows["counted"].summary()
    assert MAY not in verdict(ran.result, then="Go on.")  # what the MCP server and the stop hook answer an agent


def test_with_a_reset_the_notes_server_passes_and_nothing_is_said(tmp_path: Path) -> None:
    ran = _verified(_project(tmp_path, ADDING, reset=True))

    assert ran.code == 0 and ran.result.decision.verified == 3
    assert MAY not in ran.said and "[app] reset" not in ran.said and "[app] reset" not in ran.report
    assert not any(check.left_data for check in ran.rows.values()) and ran.result.may_have_saved == []


def test_checks_that_pass_and_saved_something_say_so_once_at_the_end(tmp_path: Path) -> None:
    project = _project(tmp_path, {cid: ADDING[cid] for cid in ("listed", "cleared")})
    ran = _verified(project)

    assert ran.code == 0 and _row(2) in ran.said, ran.said
    assert json.loads((project / "notes.json").read_text(encoding="utf-8")) == ["Milk", "Bread"]  # which is so here
    assert "[app] reset" not in ran.report  # no check of it failed


def test_two_contracts_with_a_check_of_one_name_are_two_checks(tmp_path: Path) -> None:
    project = _project(tmp_path, {"titled": {**ADDING["listed"], "expect": READING["titled"]["expect"]}})
    ContractStore(project).save(_contract({"titled": READING["wrong"]}, "other"))
    ran = _verified(project)

    [failed] = [r.check_result for o in ran.result.contracts for r in o.verification.criteria_results if not r.passed]
    assert failed.left_data == ONE_BEFORE  # of the contract before it, and no replay of its own
    assert ran.result.may_have_saved == ["notes/titled"]


def test_an_app_whose_checks_only_read_gets_neither_text(tmp_path: Path) -> None:
    ran = _verified(_project(tmp_path, READING))
    assert ran.code == 1 and not ran.rows["wrong"].passed
    assert MAY not in ran.said and "[app] reset" not in ran.said and ran.rows["wrong"].left_data == ""


def test_a_static_page_gets_neither_text(tmp_path: Path) -> None:
    """Its button sends a POST too, which a server of files does not keep."""
    page = '<!doctype html><link rel="icon" href="data:,"><h1>Notes</h1><p id="count">0 notes</p><label>Note <input></label><button onclick="fetch(\'/notes\', {method: \'POST\'})">Add</button>'
    ran = _verified(_project(tmp_path, {"asks": ADDING["counted"], "wrong": READING["wrong"]}, page=page))
    assert ran.code == 1 and ran.rows["asks"].wrote and not ran.rows["wrong"].server_trouble
    assert MAY not in ran.said and "[app] reset" not in ran.said and ran.rows["wrong"].left_data == ""


# -- where data can be why, and where not --------------------------------------------------------------------------------


class _Quick(ThreadingHTTPServer):
    def server_bind(self) -> None:  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])


@pytest.fixture
def rows() -> Iterator[str]:
    """The address of an app that takes a save on every page, says on `/count` how many it took, and answers 500 on `/broken`."""
    took: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            title = f"{len(took)} notes" if self.path == "/count" else "Notes"
            page = f'<!doctype html><link rel="icon" href="data:,"><h1>{title}</h1><button onclick="fetch(\'/rows\', {{method: \'POST\'}})">Add</button>'
            raw = page.encode()
            self.send_response(500 if self.path == "/broken" else 200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            took.append(self.path)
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
    assert runner.left_in_app.checks == set()  # that command took away what the check before it had added

    await runner.run(rows, [("adds", ADDS)])
    [gone] = await runner.run("http://127.0.0.1:1", [("wrong", WRONG)])
    assert gone.failed_step and gone.failed_step.startswith("navigation to") and gone.left_data == ""


@pytest.mark.anyio
async def test_a_check_that_fails_the_same_way_with_nothing_before_it_has_no_hint(rows: str) -> None:
    """A wrong app: its first replay met what no check had touched, so what that replay added is not why the second failed."""
    adds_wrong = _of("/", _press("Add"), says="Tasks")
    runner = _runner(again=True)
    [failed] = await runner.run(rows, [("adds", adds_wrong)])
    assert not failed.passed and failed.failed_twice and failed.left_data == ""
    assert runner.left_in_app.checks == {"/adds"}  # the end of the command still counts it
    [failed] = await runner.run(rows, [("wrong", WRONG)])
    assert failed.left_data == ONE_BEFORE  # another check had been there before both of its replays


@pytest.mark.anyio
async def test_a_check_whose_second_replay_saw_something_else_names_its_own_earlier_replay(rows: str) -> None:
    counts = _of("/count", _press("Add"), {"action": "goto", "value": "/count"}, says="none")
    [failed] = await _runner(again=True).run(rows, [("adds", counts)])
    assert [o.actual for o in failed.outcomes] == ['"2 notes"'] and '"1 notes"' in failed.other_replay
    assert failed.left_data == ITSELF
    [failed] = await _runner(again=True, stays=False).run(rows, [("adds", counts)])
    assert not failed.passed and failed.left_data == ""


@pytest.mark.anyio
async def test_a_check_that_is_played_with_other_names_each_time_is_one_check(rows: str) -> None:
    """Each replay may add under names of its own (issue 585): the check is known by its id, not by what is played."""

    class Renames(CheckRunner):
        played = 0

        async def _run_one(self, browser: Any, url: str, criterion_id: str, check: Check, *rest: Any, **more: Any) -> CheckResult:
            type(self).played += 1
            steps = [step.model_copy(update={"value": f"{step.value}?as={self.played}"}) if step.action == "goto" else step for step in check.steps]
            return await super()._run_one(browser, url, criterion_id, check.model_copy(update={"steps": steps}), *rest, **more)

    runner = Renames(action_timeout=1.0, expect_timeout=0.5, replay_failed=True)
    runner.data_stays = True
    checks = [("adds", _of("/", _press("Add"), says="Tasks")), ("wrong", WRONG)]
    adds, wrong = await runner.run(rows, checks)
    assert Renames.played == 4 and (adds.left_data, wrong.left_data) == ("", ONE_BEFORE)
    adds, wrong = await runner.run(rows, checks)  # as in the next attempt of a run
    assert (adds.left_data, wrong.left_data) == (ITSELF, ONE_BEFORE)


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


def test_a_pass_that_was_not_counted_says_what_to_set_in_place_of_the_hint() -> None:
    held = _failed(left_data=ONE_BEFORE)
    held.not_counted()
    assert held.passed_on_left_data and ONE_BEFORE not in held.left_data and "set [app] reset in contexer.toml" in held.left_data


# -- what a terminal shows -------------------------------------------------------------------------------------------------


def _result(*results: CheckResult, saved: int = 1, caveats: tuple[str, ...] = ()) -> RunResult:
    contract = _contract({r.criterion_id: READING["wrong"] for r in results})
    judged = [CriterionResult(criterion_id=r.criterion_id, description=r.criterion_id, passed=r.passed, method="assertion", check_result=r) for r in results]
    passed = all(r.passed for r in results)
    decision = GateDecision(outcome="pass" if passed else "fail", caveats=list(caveats))
    ran = ContractOutcome(contract=contract, verification=VerificationResult(passed=passed, criteria_results=judged))
    names = [f"notes/{n}" for n in range(saved)]
    return RunResult(run_id="r", project_dir=".", started_at="", decision=decision, contracts=[ran], may_have_saved=names)


def _shown(result: RunResult) -> str:
    out = io.StringIO()
    render_result(Console(file=out, width=500), result)
    return " ".join(out.getvalue().split())


PASSED = CheckResult(criterion_id="a", passed=True, wrote=True)


def test_what_to_do_is_said_once_after_all_the_checks_that_failed() -> None:
    failed = _failed(left_data=ONE_BEFORE)
    result = _result(PASSED, failed, failed.model_copy(update={"criterion_id": "d"}))
    said, report = _shown(result), render_report(result)
    assert said.count(ONE_BEFORE) == 2 and said.count(_row(1)) == said.count("[app] reset") == 1
    assert report.count("1 check that ran earlier") == 2 and report.count("[app] reset") == 1


def test_in_ci_the_end_line_is_printed_only_when_a_failed_check_says_what_was_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """The data goes with the job, so it is nobody's to clean up there, and a person still has to learn what a failure may need."""
    passed, failed = _result(PASSED), _result(PASSED, _failed(left_data=ONE_BEFORE))
    assert _row(1) in _shown(passed)
    monkeypatch.setenv("CI", "true")
    assert MAY not in _shown(passed)
    assert ONE_BEFORE in _shown(failed) and _row(1) in _shown(failed)


def test_no_end_line_beside_one_that_names_the_reset_already() -> None:
    named = "notes/a failed first and passed later. Such a pass counts only when the app's data is put back first: set [app] reset in contexer.toml."
    result = _result(PASSED, _failed(left_data=ONE_BEFORE), caveats=(named,))
    said, report = _shown(result), render_report(result)
    assert ONE_BEFORE in said and "Data" not in said and said.count("[app] reset") == report.count("[app] reset") == 1


def test_no_end_line_where_nothing_was_saved() -> None:
    assert "Data" not in _shown(_result(PASSED, saved=0))


@pytest.mark.parametrize("plain", [False, True])
def test_the_run_view_says_it_under_the_check_that_failed(plain: bool) -> None:
    out = io.StringIO()
    console = term.plain_console(out) if plain else Console(file=out, width=500, force_terminal=False)
    checks = [{"id": cid, "verdict": "refuted", "evidence": 'got "3 notes"', "left_data": ONE_BEFORE} for cid in ("a", "b")]
    RunView(console).handle(RunEvent("verdict", "", {"n": 1, "outcome": "fail", "checks": checks}, 0.0))
    said = [" ".join(line.split()) for line in out.getvalue().splitlines()]
    if plain:  # one line for each check, of two sentences
        assert said[-2:] == [f'not ok: {cid}: got "3 notes". {ONE_BEFORE}' for cid in ("a", "b")], said
    else:
        assert said.count(ONE_BEFORE) == said.count('got "3 notes"') == 2, said
    assert "[app] reset" not in " ".join(said)  # the end of the run says it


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
    assert held.left_data == ONE_BEFORE
    for prompt in ran.prompts:
        assert "[app] reset" not in prompt and MAY not in prompt and "ran earlier" not in prompt
    assert _row(1) in _end(ran.outcome) and MAY not in ran.outcome.reason


@pytest.mark.anyio
async def test_the_first_check_on_the_list_is_told_of_one_that_ran_in_an_earlier_attempt(tmp_path: Path) -> None:
    """Not of one "before this one": the list has none."""
    ran = await _go(tmp_path, [{"greets.txt": "wrong"}, {"greets.txt": "still wrong"}], stores={"adds"}, order=("greets", "adds"))
    assert _failures(ran.outcome.run_dir, 2) == [ONE_BEFORE] and ran.outcome.data_left == 1


def _failures(run_dir: str, attempt: int) -> list[str]:
    """What the checks that failed in an attempt say of the data."""
    seen = RunResult.model_validate_json((Path(run_dir) / f"attempt-{attempt}" / "run-result.json").read_text(encoding="utf-8"))
    return [r.check_result.left_data for o in seen.contracts for r in o.verification.criteria_results if not r.passed]


@pytest.mark.anyio
async def test_a_run_that_passes_says_at_its_end_what_may_be_in_the_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = await _go(tmp_path, [{"greets.txt": "new"}], stores={"adds"})

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _row(1) in _end(ran.outcome), _end(ran.outcome)
    assert MAY not in ran.outcome.reason  # so not in a pull request, and no caveat makes it a draft
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert MAY not in _end(ran.outcome)


class _StopsInTurn(ScriptedAgent):
    """Plays its turns, and never returns from its second."""

    def __init__(self, turns: list[dict[str, str | None]]) -> None:
        super().__init__(turns)
        self.reached = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        if len(self.prompts) == 1:
            self.reached.set()
            await asyncio.sleep(3600)
        return await super().run_turn(workdir, prompt, **kwargs)


@pytest.mark.anyio
async def test_a_run_that_is_resumed_knows_what_was_saved_before_it_stopped(tmp_path: Path) -> None:
    """A resume is a new process with a new runner, and what the checks of the first one saved may still be there."""
    project, _new, _earlier = _three_files(tmp_path)
    contract = _asks(ContractStore(project), NEW, "greets", "adds")
    (project / "adds.txt").write_text("new", encoding="utf-8")
    settings = RunSettings(max_repair_rounds=1, review=False)
    agent = _StopsInTurn([{"greets.txt": "wrong"}])
    first = GraphController(project, agent, settings, runner=type("_First", (_Storing,), {"asked": [], "stores": {"adds"}})())
    task = asyncio.create_task(first.run(contract))
    await wait_in_run(agent.reached, task, project)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert first.last_outcome is not None and first.last_outcome.data_left == 1  # a run that is stopped says it too

    nothing_more = type("_Second", (_Storing,), {"asked": [], "stores": set()})()
    second = GraphController(project, ScriptedAgent([{"greets.txt": "still wrong"}]), settings, runner=nothing_more)
    outcome = await second.resume(first.last_outcome.run_id)

    assert outcome.terminal == "failed_checks", outcome.reason
    assert _failures(outcome.run_dir, 2) == [ONE_BEFORE] and outcome.data_left == 1


def test_a_result_that_cannot_be_read_does_not_stop_a_resume(tmp_path: Path) -> None:
    from contexer.graph.replays import saved_so_far

    def result(n: int) -> RunResult:
        return _result(PASSED) if n == 1 else RunResult.model_validate_json("{")

    ctx: Any = SimpleNamespace(run=SimpleNamespace(path=tmp_path), result=result)
    assert saved_so_far(ctx, 2) == ["notes/0"] and saved_so_far(ctx, 0) == []


@pytest.mark.anyio
async def test_a_run_with_a_reset_says_nothing_of_the_data(tmp_path: Path) -> None:
    turns: list[dict[str, str | None]] = [{"greets.txt": "wrong"}, {"greets.txt": "new"}]
    ran = await _go(tmp_path, turns, stores={"adds"}, order=("adds", "greets"), extra="reset = 'exit 0'\n")
    assert ran.outcome.terminal == "succeeded" and MAY not in _end(ran.outcome)
    assert _failures(ran.outcome.run_dir, 1) == [""] and ran.outcome.data_left == 0


@pytest.mark.anyio
async def test_a_run_whose_reason_names_the_reset_does_not_say_it_again(tmp_path: Path) -> None:
    """After a repair the reason says that the checks began from what earlier attempts stored, and names the reset."""
    ran = await _go(tmp_path, [{"greets.txt": "wrong"}, {"greets.txt": "new"}], stores={"adds"})
    assert ran.outcome.terminal == "succeeded" and "[app] reset" in ran.outcome.reason
    said = _end(ran.outcome)
    assert ran.outcome.data_left == 1 and MAY not in said and ADVICE not in said
