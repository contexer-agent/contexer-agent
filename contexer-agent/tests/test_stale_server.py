"""Checks that fail on a dev server from before the change are replayed on a new one, before any repair (issue 341).

Seen live on 0.11.0: a correct app failed three attempts and 43 minutes. The dev server had been running since
before the first attempt, through a new column, a new route and three coding turns; `contexer verify` on the same
files, on a server it had just started, proved 6 of 6. A model's reading (`not_in_code`, #250) decided whether that
was found, and nothing looked after the last attempt.

The app here is a real process that reads its files once, when it starts, so only a restart shows a change. The
checks are asked over HTTP by a runner with no browser; the server, the snapshots and the graph are real.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp, open_app
from contexer.appserver.detect import free_port
from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.evidence.report import render_report
from contexer.gate import ContractOutcome, decide
from contexer.gate.models import RunResult
from contexer.graph import GraphController, nodes
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner, _put_data_back
from tests.fakes import AgentScript, submit

pytestmark = pytest.mark.anyio

NEW, EARLIER = "greeting", "earlier"
GREETS, KEEPS = f"{NEW}/greets", f"{EARLIER}/keeps"

# Reads its two files once: what it answers after a change is the old text until it is started again.
SERVER = """
import http.server, pathlib, socketserver, sys
root = pathlib.Path(__file__).parent
with open(root.parent / "starts.log", "a") as f:
    f.write("start\\n")
if (root / "wont-start.txt").exists():
    sys.exit("the port of the database is taken")
SAID = {"/" + name: (root / f"{name}.txt").read_bytes() for name in ("greets", "keeps")}
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = SAID.get(self.path, b"home")
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""


class _HttpRunner(CheckRunner):
    """A check passes when the app answers `new` at the check's path. No browser; the reset and the second try are as the real runner's."""

    asked: list[str] = []
    # `check:number` of an ask (from 1) that is answered 429, or fails whatever the app says.
    limited: set[str] = set()
    failing: set[str] = set()

    def _ask(self, url: str, cid: str) -> CheckResult:
        type(self).asked.append(cid)
        ask = f"{cid}:{type(self).asked.count(cid)}"
        if ask in type(self).limited:
            return CheckResult(criterion_id=cid, passed=False, rate_limited=[f"GET /{cid}"])
        said = "HTTP 500" if ask in type(self).failing else httpx.get(url.rstrip("/") + f"/{cid}").text.strip()
        seen = ExpectationOutcome(description=f"{cid} says new", passed=said == "new", actual=said)
        return CheckResult(criterion_id=cid, passed=seen.passed, outcomes=[seen])

    async def run(self, url: str, checks: Any, artifacts_dir: Any = None, storage_state: Any = None, before_each: Any = None, **_: Any) -> list[CheckResult]:
        results = []
        for cid, check in checks:
            for last in (not self.replay_failed, True):
                assert await _put_data_back(before_each, check) is None
                result = self._ask(url, cid)
                if result.passed or result.limited or last:
                    break
            results.append(result)
        return results


@pytest.fixture(autouse=True)
def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


def _contract(store: ContractStore, contract_id: str, check_id: str) -> Contract:
    made = Contract.model_validate(
        {
            "id": contract_id,
            "goal": f"The app {check_id}",
            "criteria": [
                {
                    "id": check_id,
                    "description": f"The app {check_id}",
                    "verification_method": "interactive_test",
                    "check": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "new"}]},
                }
            ],
        }
    ).approved_by("tester")
    store.save(made)
    return made


def _project(root: Path, extra: str = "") -> tuple[Path, Contract, Contract]:
    """An app that greets with the old text, the contract of the run, and one that passes already."""
    project = root / "app"
    project.mkdir()
    (project / "server.py").write_text(SERVER, encoding="utf-8")
    (project / "greets.txt").write_text("old", encoding="utf-8")
    (project / "keeps.txt").write_text("new", encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\nready_timeout = 30\n{extra}", encoding="utf-8")
    store = ContractStore(project)
    return project, _contract(store, NEW, "greets"), _contract(store, EARLIER, "keeps")


async def _run(
    project: Path,
    contracts: tuple[Contract, Contract],
    turns: list[dict[str, str | None]],
    *,
    rounds: int = 2,
    limited: set[str] | None = None,
    failing: set[str] | None = None,
    model: Any = None,
    **settings: Any,
) -> SimpleNamespace:
    runner = type("_Runner", (_HttpRunner,), {"asked": [], "limited": limited or set(), "failing": failing or set()})
    events: list[tuple[str, str]] = []
    agent = ScriptedAgent(turns)
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=rounds, review=False, **settings),
        runner=runner(),
        model=model,
        on_event=lambda kind, message: events.append((kind, message)),
    )
    outcome = await controller.run(contracts[0], [contracts[1]])
    starts = (project.parent / "starts.log").read_text(encoding="utf-8").count("start")
    return SimpleNamespace(outcome=outcome, agent=agent, asked=runner.asked, events=events, starts=starts, said=[m for _k, m in events])


def _result(outcome: RunOutcome, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _check(result: RunResult, label: str) -> CheckResult:
    cid, check_id = label.split("/")
    [found] = [r for o in result.contracts if o.contract.id == cid and o.verification for r in o.verification.criteria_results if r.criterion_id == check_id]
    assert found.check_result is not None
    return found.check_result


# -- the app is right and its server is old -----------------------------------------------------------------------


@pytest.mark.parametrize("rounds", [2, 0], ids=["with rounds left", "on the last attempt"])
async def test_a_right_app_on_an_old_server_passes_with_no_repair_turn_and_the_run_says_why(tmp_path: Path, rounds: int) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=rounds, flaky_policy="fail")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason  # `[gate] flaky = "fail"` has nothing to hold
    assert len(ran.agent.prompts) == 1 and len(ran.outcome.attempts) == 1
    assert ran.starts == 2  # the start, and the one restart
    # Baseline: keeps. The attempt: both, and a second try of the one that fails. Then that one alone, then both.
    assert sorted(ran.asked) == ["greets"] * 4 + ["keeps"] * 3
    first = _result(ran.outcome, 1)
    held = _check(first, GREETS)
    assert held.passed and not held.flaky and not held.first_failure and first.decision.flaky == []
    assert "got old" in held.old_server_failure and "new one" in held.old_server_line()
    assert not _check(first, KEEPS).old_server_failure  # it passed on both
    # Said in the decision (`--json`, the report), where the run ends, and when it happened.
    for said in (first.decision.caveats, ran.outcome.caveats, [m for k, m in ran.events if k == "strategy"]):
        [line] = [line for line in said if GREETS in line and "new one" in line]
        assert "flaky" not in line or "not flaky" in line
    assert any("restarting it" in m for k, m in ran.events if k == "app")


async def test_the_same_after_a_repair_that_was_needed(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}, {"greets.txt": "new"}], rounds=1)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert [a.outcome for a in ran.outcome.attempts] == ["fail", "pass"]
    assert ran.starts == 3  # one restart for each attempt
    assert _check(_result(ran.outcome, 2), GREETS).old_server_failure


# -- the app is wrong ----------------------------------------------------------------------------------------------


async def test_a_wrong_app_pays_one_restart_and_one_replay_of_its_failing_checks_and_is_repaired_as_before(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.starts == 2
    assert sorted(ran.asked) == ["greets"] * 3 + ["keeps"] * 2  # two tries and one replay; the check that passes is not run again
    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "fail" and not _check(first, GREETS).old_server_failure
    assert [m for m in ran.said if GREETS in m and "still fails" in m and "new" in m]


async def test_the_diagnosers_not_in_code_does_not_restart_and_replay_the_same_checks_again(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    model = AgentScript(diagnoser=[submit(found="not_in_code", files=["server.py"])])
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}, {"greets.txt": "new"}], rounds=1, model=model)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == 3 and ran.asked.count("greets") == 3 + 4  # nothing between the attempts
    assert "found no cause" in ran.agent.prompts[1] and "restarted" in ran.agent.prompts[1] and "still fails" in ran.agent.prompts[1]


async def test_a_check_that_passes_alone_and_fails_with_the_others_is_repaired(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=0, failing={"greets:4"})  # 3 is alone, 4 with every check

    assert ran.outcome.terminal == "failed_checks"
    assert not _check(_result(ran.outcome, 1), GREETS).old_server_failure
    assert [m for m in ran.said if GREETS in m and "failed again with the other checks" in m]


async def test_a_check_that_fails_only_on_the_new_server_keeps_the_attempt_from_passing(tmp_path: Path) -> None:
    """The change broke an earlier check, and the old server hid it: what the new one shows is what counts."""
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new", "keeps.txt": "broken"}], rounds=0)

    first = _result(ran.outcome, 1)
    assert ran.outcome.terminal == "failed_checks" and first.decision.outcome == "fail"
    assert first.decision.regressions == {KEEPS: 1} and _check(first, GREETS).passed
    assert _check(first, KEEPS).outcomes[0].actual == "broken"


async def test_what_the_new_server_proves_is_kept_when_another_check_still_fails(tmp_path: Path) -> None:
    """The repair is asked for what fails on the files as they are, not for what an old process said."""
    project, *contracts = _project(tmp_path)
    ran = await _run(
        project, tuple(contracts), [{"greets.txt": "wrong"}, {"greets.txt": "new"}], rounds=1, failing={"keeps:2", "keeps:3"}
    )  # keeps:1 is the baseline

    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "fail" and first.decision.regressions == {}
    assert _check(first, KEEPS).passed and not _check(first, KEEPS).flaky and _check(first, KEEPS).old_server_failure
    assert GREETS in ran.agent.prompts[1] and f"[{KEEPS}]" not in ran.agent.prompts[1]
    assert ran.starts == 3  # the earlier check's own replay (REL-20) did not restart it once more


# -- when the server is not suspect, and what stays as it was -------------------------------------------------------


async def test_a_server_started_after_the_change_is_not_restarted(tmp_path: Path) -> None:
    project, new, earlier = _project(tmp_path)
    runner = type("_Runner", (_HttpRunner,), {"asked": []})
    outcome = await GraphController(
        project, ScriptedAgent([{"greets.txt": "wrong"}]), RunSettings(max_repair_rounds=0, review=False), runner=runner()
    ).run(new, [])  # nothing to replay before the first turn, so the app starts on the changed files

    assert outcome.terminal == "failed_checks"
    assert (project.parent / "starts.log").read_text(encoding="utf-8").count("start") == 1 and runner.asked == ["greets", "greets"]


async def test_a_check_the_app_limited_is_not_a_reason_to_restart(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"notes.txt": "x", "greets.txt": "new"}], rounds=0, limited={"greets:1", "greets:2"})

    assert ran.starts == 1 and ran.outcome.terminal == "needs_human", ran.outcome.reason
    assert "could not be checked" in ran.outcome.reason


async def test_the_reset_runs_before_each_check_on_the_new_server(tmp_path: Path) -> None:
    reset = tmp_path / "reset.py"
    reset.write_text(f"open({str(tmp_path / 'resets.log')!r}, 'a').write('reset\\n')", encoding="utf-8")
    project, *contracts = _project(tmp_path, extra=f"reset = '\"{sys.executable}\" \"{reset}\"'\n")
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    resets = (tmp_path / "resets.log").read_text(encoding="utf-8").count("reset")
    assert resets == len(ran.asked) + 1  # one before every ask, and the one that is tried before anything is spent


async def test_a_server_that_does_not_come_back_is_said_and_the_attempt_goes_on_as_it_was_judged(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(
        project,
        tuple(contracts),
        [{"greets.txt": "new", "wont-start.txt": "x"}, {"wont-start.txt": None}],
        rounds=1,
    )

    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "fail" and first.error is None and not _check(first, GREETS).old_server_failure
    assert [m for k, m in ran.events if k == "app" and "did not restart" in m]
    assert ran.asked.count("greets") == 3  # two tries, nothing on the app that is down, and attempt 2
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


# -- which app is restarted ------------------------------------------------------------------------------------------


class _Process:
    """A dev server, or the services, that only counts."""

    def __init__(self, log: list[str], name: str, alive: bool = True) -> None:
        self.log, self.name, self.alive = log, name, alive

    def start(self) -> None:
        self.log.append(f"start {self.name}")

    def stop(self) -> None:
        self.log.append(f"stop {self.name}")

    def restart(self, install: bool = False) -> str:
        self.log.append(f"restart {self.name}")
        return "http://127.0.0.1:5999"

    def ensure_running(self) -> str:
        self.alive = True
        return "http://127.0.0.1:5999"

    def is_alive(self) -> bool:
        return self.alive


def test_a_restart_covers_the_services_and_leaves_an_app_contexer_did_not_start_alone() -> None:
    log: list[str] = []
    server: Any = _Process(log, "app")
    services: Any = _Process(log, "worker")
    both = RunningApp(url="x", kind="dev", server=server, services=services, files_changed=True)

    assert both.restartable and both.restart() == "http://127.0.0.1:5999"
    # The worker ran the old code too. It is back before the app that calls it.
    assert log == ["stop app", "stop worker", "start worker", "restart app"]
    assert not both.files_changed
    assert RunningApp(url="x", kind="static", services=services).restartable
    assert not RunningApp(url="x", kind="static").restartable and not RunningApp(url="x", kind="external").restartable


def test_a_worker_that_read_its_code_before_the_change_answers_with_the_new_one_after_a_restart(tmp_path: Path) -> None:
    port = free_port()
    service = f"[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" server.py {{port}}'\ncwd = \"worker\"\nport = {port}\n"
    project, *_ = _project(tmp_path, extra=service)
    (project / "worker").mkdir()
    for name in ("server.py", "greets.txt", "keeps.txt"):
        (project / "worker" / name).write_bytes((project / name).read_bytes())
    with open_app(project) as app:
        (project / "worker" / "greets.txt").write_text("new", encoding="utf-8")
        assert httpx.get(f"http://127.0.0.1:{port}/greets").text == "old"
        app.restart()
        assert httpx.get(f"http://127.0.0.1:{port}/greets").text == "new"
        assert httpx.get(app.url).status_code == 200


def test_an_app_that_had_ended_and_was_started_again_is_a_new_one() -> None:
    log: list[str] = []
    ended: Any = _Process(log, "app", alive=False)
    app = RunningApp(url="x", kind="dev", server=ended, files_changed=True)
    app.ensure_running()
    assert not app.files_changed

    app.files_changed = True
    app.ensure_running()  # it runs: nothing was started
    assert app.files_changed


async def test_the_app_at_a_url_is_never_suspect() -> None:
    ctx: Any = SimpleNamespace(app=RunningApp(url="x", kind="external", files_changed=True))
    assert await nodes._replay_on_a_new_server(ctx, {"n": 1}, None, None) is None  # type: ignore[arg-type, typeddict-item]


# -- how it is said ----------------------------------------------------------------------------------------------------


def test_the_gate_the_report_and_the_json_say_it_and_do_not_call_it_flaky(tmp_path: Path) -> None:
    store = ContractStore(tmp_path)
    contract = _contract(store, NEW, "greets")
    seen = ExpectationOutcome(description="greets says new", passed=True, actual="new")
    check = CheckResult(criterion_id="greets", passed=True, outcomes=[seen], old_server_failure="expected new, got sk-secret-value")
    check = check.masked(lambda text: text.replace("sk-secret-value", "***"))
    row = CriterionResult(criterion_id="greets", description="The app greets", passed=True, method="assertion", evidence=check.summary(), check_result=check)
    outcome = ContractOutcome(contract=contract, verification=VerificationResult(passed=True, criteria_results=[row]))
    decision = decide([outcome], flaky="fail")

    assert decision.outcome == "pass" and decision.flaky == [] and decision.verified == 1
    [caveat] = decision.caveats
    assert GREETS in caveat and "new one" in caveat and "not flaky" in caveat and "***" in caveat
    assert "sk-secret-value" not in json.dumps(outcome.model_dump(mode="json"))
    assert "new one" in check.summary()
    result = RunResult(run_id="r", project_dir=str(tmp_path), app_url="x", started_at="now", duration_seconds=1, contracts=[outcome], decision=decision)
    assert check.old_server_line() in render_report(result).replace("&#x27;", "'")
