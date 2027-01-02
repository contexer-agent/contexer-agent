"""An attempt is proven on an app started on its files, not on one from before the change (issue 341).

Seen live on 0.11.0: a correct app failed three attempts and 43 minutes. The dev server had been running since
before the first attempt, through a new column, a new route and three coding turns; `contexer verify` on the same
files, on a server it had just started, proved 6 of 6. The same old server also hides a check the change broke. So
what Contexer started is started again once before an attempt's replay, whenever files changed since it started.

The app here is a real process that reads its files once, when it starts, so only a restart shows a change. The
checks are asked over HTTP by a runner with no browser; the server, the snapshots and the graph are real.
"""

from __future__ import annotations

import asyncio
import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp, open_app
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import DevServer, DevServerError, port_in_use
from contexer.appserver.services import ServiceError
from contexer.cli.run_cli import _CtrlC
from contexer.config.project import load_project_config
from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.crew.review_check import ReviewCheck
from contexer.crew.reviewer import ReviewNote
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController, nodes, replays
from contexer.graph.kept_secrets import keep_before_the_first_turn, put_back_at_the_end, put_back_missing
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, CheckResult, ExpectationOutcome
from contexer.verification.runner import CheckRunner, _put_data_back
from tests.fakes import AgentScript, StandInServer, submit
from tests.test_repair_prompt import run_result

pytestmark = pytest.mark.anyio

NEW, EARLIER = "greeting", "earlier"
GREETS, KEEPS = f"{NEW}/greets", f"{EARLIER}/keeps"

# Reads its files once: what it answers after a change is the old text until it is started again. It does not start
# while `wont-start.txt` is there, fails one start for a `fails-once.txt` and never answers with a `hangs.txt`. With a
# `home.txt` its first page answers with the status in it.
SERVER = """
import http.server, pathlib, socketserver, sys, time
root = pathlib.Path(__file__).parent
with open(root.parent / "starts.log", "a") as f:
    f.write("start\\n")
if (root / "wont-start.txt").exists():
    sys.exit("the port of the database is taken")
if (root / "fails-once.txt").exists() and not (root.parent / "failed").exists():
    (root.parent / "failed").touch()
    sys.exit("a lock of the old process is still there")
if (root / "hangs.txt").exists():
    time.sleep(120)
HOME = int((root / "home.txt").read_text()) if (root / "home.txt").exists() else 200
SAID = {"/" + name: (root / f"{name}.txt").read_bytes() for name in ("greets", "keeps", "adds") if (root / f"{name}.txt").exists()}
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = SAID.get(self.path, b"home")
        self.send_response(HOME if self.path == "/" else 200)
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
# The same app on a server that reads the file at every request, as one with hot reload does.
CURRENT = SERVER.replace(
    'body = SAID.get(self.path, b"home")',
    'f = root / (self.path[1:] + ".txt"); body = f.read_bytes() if self.path != "/" and f.exists() else b"home"',
)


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
        answer = None if ask in type(self).failing else httpx.get(url.rstrip("/") + f"/{cid}", timeout=60)  # a busy machine is no finding
        said = "HTTP 500" if answer is None else answer.text.strip()
        seen = ExpectationOutcome(description=f"{cid} says new", passed=said == "new", actual=said)
        broke = [f"GET /{cid} {answer.status_code}"] if answer is not None and answer.status_code >= 500 else []
        return CheckResult(criterion_id=cid, passed=seen.passed, outcomes=[seen], server_trouble=broke)

    async def run(self, url: str, checks: Any, artifacts_dir: Any = None, storage_state: Any = None, before_each: Any = None, **_: Any) -> list[CheckResult]:
        results = []
        for cid, check in checks:
            first: CheckResult | None = None
            for last in (not self.replay_failed, True):
                assert await _put_data_back(before_each, check) is None
                result = self._ask(url, cid)
                if first is not None and result.passed:
                    result.flaky, result.first_failure = True, first.summary()
                first = result
                if result.passed or result.limited or last:
                    break
            results.append(result)
        return results


@pytest.fixture(autouse=True)
def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


def _contract(store: ContractStore, contract_id: str, *check_ids: str) -> Contract:
    made = Contract.model_validate(
        {
            "id": contract_id,
            "goal": f"The app {check_ids[0]}",
            "criteria": [
                {
                    "id": check_id,
                    "description": f"The app {check_id}",
                    "verification_method": "interactive_test",
                    "check": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading", "name": check_id}, "equals": "new"}]},
                }
                for check_id in check_ids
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
    contracts: tuple[Contract, Contract | None],
    turns: list[dict[str, str | None]],
    *,
    rounds: int = 2,
    limited: set[str] | None = None,
    failing: set[str] | None = None,
    review: bool = False,
    model: Any = None,
    agent: ScriptedAgent | None = None,
    ask: Any = None,
    **settings: Any,
) -> SimpleNamespace:
    runner = type("_Runner", (_HttpRunner,), {"asked": [], "limited": limited or set(), "failing": failing or set()})
    events: list[tuple[str, str]] = []
    agent = agent or ScriptedAgent(turns)
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=rounds, review=review, **settings),
        runner=runner(),
        model=model,
        on_event=lambda kind, message: events.append((kind, message)),
        ask=ask,
    )
    outcome = await controller.run(contracts[0], [contracts[1]] if contracts[1] is not None else [])
    log = project.parent / "starts.log"
    starts = log.read_text(encoding="utf-8").count("start") if log.exists() else 0
    return SimpleNamespace(outcome=outcome, agent=agent, asked=runner.asked, events=events, starts=starts, said=[m for _k, m in events])


def _result(outcome: RunOutcome, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


def _check(result: RunResult, label: str) -> CheckResult:
    cid, check_id = label.split("/")
    [found] = [r for o in result.contracts if o.contract.id == cid and o.verification for r in o.verification.criteria_results if r.criterion_id == check_id]
    assert found.check_result is not None
    return found.check_result


def _restarts_said(ran: SimpleNamespace) -> list[str]:
    return [m for k, m in ran.events if k == "app" and "changed files" in m]


# -- what an attempt is judged on ------------------------------------------------------------------------------------


@pytest.mark.parametrize("rounds", [2, 0], ids=["with rounds left", "on the last attempt"])
async def test_a_right_app_whose_server_is_older_than_the_change_passes_with_one_replay(tmp_path: Path, rounds: int) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=rounds, flaky_policy="fail")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert len(ran.agent.prompts) == 1 and ran.starts == 2  # the start, and the one restart
    assert sorted(ran.asked) == ["greets", "keeps", "keeps"]  # the baseline, then each check once
    assert _result(ran.outcome, 1).decision.flaky == [] and ran.outcome.caveats == []
    assert len(_restarts_said(ran)) == 1


async def test_a_check_the_change_breaks_fails_though_the_old_server_would_pass_it(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "greets.txt").write_text("new", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{"greets.txt": "broken"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks", ran.outcome.reason
    assert _check(_result(ran.outcome, 1), GREETS).outcomes[0].actual == "broken"


async def test_an_earlier_check_the_change_breaks_is_a_regression(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new", "keeps.txt": "broken"}], rounds=0)

    first = _result(ran.outcome, 1)
    assert ran.outcome.terminal == "failed_checks" and first.decision.regressions == {KEEPS: 1}
    assert _check(first, GREETS).passed


async def test_a_repair_is_proven_on_its_own_files_and_costs_one_restart(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}, {"greets.txt": "new"}], rounds=1)

    assert [a.outcome for a in ran.outcome.attempts] == ["fail", "pass"] and ran.outcome.terminal == "succeeded"
    assert _check(_result(ran.outcome, 1), GREETS).outcomes[0].actual == "wrong"  # what the repair is asked for
    assert ran.starts == 3 and len(_restarts_said(ran)) == 2


async def test_a_flaky_check_on_a_server_that_was_current_stays_flaky(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(CURRENT, encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=0, failing={"greets:1"}, flaky_policy="fail")

    assert ran.outcome.terminal != "succeeded"
    assert _check(_result(ran.outcome, 1), GREETS).flaky


async def test_a_check_that_fails_twice_on_a_server_that_was_current_fails(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(CURRENT, encoding="utf-8")
    ran = await _run(
        project, tuple(contracts), [{"greets.txt": "new"}], rounds=0, failing={"greets:1", "greets:2"}, flaky_policy="fail"
    )
    assert ran.outcome.terminal == "failed_checks", ran.outcome.reason
    assert ran.asked.count("greets") == 2  # no third chance


async def test_a_check_the_app_limited_first_is_asked_again_on_the_new_server(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=0, limited={"greets:1"})

    assert ran.starts == 2
    assert "old" not in [o.actual for o in _check(_result(ran.outcome, 1), GREETS).outcomes]
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


@pytest.mark.parametrize("path", ["data/app.db", "node_modules/greeter/index.js"])
async def test_a_change_no_snapshot_holds_restarts_the_app_too(tmp_path: Path, path: str) -> None:
    project, *contracts = _project(tmp_path)
    reads = SERVER.replace("Quick((", f"SAID['/greets'] = (root / {path!r}).read_bytes()\nQuick((")
    (project / "server.py").write_text(reads, encoding="utf-8")
    (project / path).parent.mkdir(parents=True, exist_ok=True)
    (project / path).write_text("before", encoding="utf-8")
    (project / ".gitignore").write_text(".env\ndata/\nnode_modules/\n", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{path: "new"}, {"notes.txt": "x"}, {}], rounds=0)

    assert ran.outcome.attempts[0].changed_files == []  # nothing a snapshot holds
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == 2


# Reads `.env` as dotenv, Vite and Next.js do: a variable that is set already wins over the file.
READS_ENV = SERVER.replace(
    "Quick((",
    "import os\nfile = dict(line.split('=') for line in (root / '.env').read_text().split())\n"
    "SAID['/greets'] = os.environ.get('STALE_GREETS', file.get('STALE_GREETS', 'nothing')).encode()\nQuick((",
)


async def test_a_name_added_to_env_reaches_the_app(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(READS_ENV, encoding="utf-8")
    (project / ".env").write_text("OTHER=1\n", encoding="utf-8")
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{".env": "OTHER=1\nSTALE_GREETS=new\n"}], rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == 2


@pytest.mark.parametrize("given", [False, True])
async def test_a_changed_value_in_env_reaches_the_restarted_app_that_reads_the_file(tmp_path: Path, given: bool) -> None:
    """#361. With `pass_env` it does not, a limit written down in docs/usage.md: the app then has the values of the start."""
    project, *contracts = _project(tmp_path)
    config = project / "contexer.toml"
    if given:
        config.write_text(config.read_text(encoding="utf-8").replace("[app]\n", "[app]\npass_env = true\n"), encoding="utf-8")
        assert "pass_env" in config.read_text(encoding="utf-8")
    (project / "server.py").write_text(READS_ENV, encoding="utf-8")
    (project / ".env").write_text("STALE_GREETS=before\n", encoding="utf-8")
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{".env": "STALE_GREETS=new\n"}], rounds=0)

    assert ran.starts == 2
    assert _check(_result(ran.outcome, 1), GREETS).outcomes[0].actual == ("before" if given else "new")


async def test_a_fix_made_only_outside_the_snapshots_is_not_called_flaky(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(READS_ENV, encoding="utf-8")
    (project / ".env").write_text("OTHER=1\n", encoding="utf-8")
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    turns: list[dict[str, str | None]] = [{"notes.txt": "x"}, {".env": "OTHER=1\nSTALE_GREETS=new\n"}]
    ran = await _run(project, tuple(contracts), turns, rounds=1, flaky_policy="fail")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert [a.outside_changes for a in ran.outcome.attempts] == [[], [".env"]]
    assert ran.outcome.attempts[1].changed_files == [] and _result(ran.outcome, 2).decision.flaky == []


# The two replays of the check in attempt 1 fail, whatever the app says; the one in attempt 2 passes.
BY_CHANCE = {"greets:1", "greets:2"}
DATABASE = "data/app.db"


@pytest.mark.parametrize("policy", ["fail", "pass"])
async def test_a_check_that_failed_by_chance_is_flaky_also_when_the_apps_database_changed(tmp_path: Path, policy: str) -> None:
    """An app writes its database by itself, also while the coding agent works. That is no sign that a turn fixed anything."""
    project, *contracts = _project(tmp_path)
    (project / ".gitignore").write_text("data/\n", encoding="utf-8")
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {DATABASE: "one more row"}]
    ran = await _run(project, tuple(contracts), turns, rounds=1, failing=BY_CHANCE, flaky_policy=policy)

    outcome = ran.outcome
    assert [a.outside_changes for a in outcome.attempts] == [[], [DATABASE]] and outcome.attempts[1].changed_files == []
    assert _result(outcome, 2).decision.flaky == [GREETS]
    assert (outcome.terminal == "succeeded") == (policy == "pass"), outcome.reason
    # A migration is a fix that is only in the database: the person is told what to look at.
    [told] = [part for part in (outcome.caveats if policy == "pass" else [outcome.reason]) if "flaky" in part]
    assert DATABASE in told and "migration" in told
    found = _check(_result(outcome, 2), GREETS)
    assert "attempt 1" in found.first_failure and DATABASE in found.first_failure
    [said] = [m for m in ran.said if "not fixed" in m]
    assert DATABASE in said and "migration" in said


@pytest.mark.parametrize("beside", [".env", "node_modules/left-pad/index.js"])
async def test_a_turn_that_changed_what_no_app_writes_by_itself_is_a_fix_also_beside_the_database(tmp_path: Path, beside: str) -> None:
    project, *contracts = _project(tmp_path)
    (project / ".gitignore").write_text(".env\ndata/\nnode_modules/\n", encoding="utf-8")
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {DATABASE: "one more row", beside: "FLAG=on\n"}]
    ran = await _run(project, tuple(contracts), turns, rounds=1, failing=BY_CHANCE, flaky_policy="fail")

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert _result(ran.outcome, 2).decision.flaky == []


async def test_what_the_person_changed_at_a_question_is_in_the_app_of_the_next_attempt(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(READS_ENV, encoding="utf-8")
    (project / ".env").write_text("OTHER=1\n", encoding="utf-8")
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    asked: list[str] = []

    def ask(request: dict[str, Any]) -> dict[str, Any]:
        asked.append(request["question"])
        (project / ".env").write_text("OTHER=1\nSTALE_GREETS=new\n", encoding="utf-8")
        return {"answer": "The key is in .env now."}

    model = AgentScript(triage=[submit(move="ask_user", reason="Which key?")])
    ran = await _run(project, tuple(contracts), [{"notes.txt": "x"}, {}], rounds=1, model=model, ask=ask)

    assert len(asked) == 1 and ran.starts == 3
    assert _check(_result(ran.outcome, 2), GREETS).passed


async def test_a_change_outside_the_snapshots_counts_for_its_own_turn_only(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{".env": "A=1", "greets.txt": "wrong"}, {}], rounds=1)

    assert len(ran.outcome.attempts) == 2 and ran.starts == 2  # the second turn changed nothing: no restart


# -- the files are put back, or a review asks for more ---------------------------------------------------------------


def _two_checks(root: Path) -> tuple[Path, Contract, Contract]:
    project, _new, earlier = _project(root)
    (project / "adds.txt").write_text("old", encoding="utf-8")
    return project, _contract(ContractStore(project), NEW, "greets", "adds"), earlier


async def test_the_app_is_started_again_on_files_that_were_put_back(tmp_path: Path) -> None:
    project, *contracts = _two_checks(tmp_path)
    turns: list[dict[str, str | None]] = [{"adds.txt": "new", "greets.txt": "wrong"}, {"adds.txt": "worse", "greets.txt": "worse"}, {}]
    ran = await _run(project, tuple(contracts), turns, rounds=2)

    assert [a.reverted_to for a in ran.outcome.attempts] == [None, 1, None]
    third = _result(ran.outcome, 3)  # its turn changed nothing: it is attempt 1's files that are replayed
    assert _check(third, f"{NEW}/adds").passed and _check(third, GREETS).outcomes[0].actual == "wrong"
    assert ran.starts == 4


async def test_the_last_look_at_what_was_failing_before_is_on_the_restored_files_after_one_restart(tmp_path: Path) -> None:
    project, *contracts = _two_checks(tmp_path)
    (project / "keeps.txt").write_text("old", encoding="utf-8")  # failing before the run
    turns: list[dict[str, str | None]] = [
        {"adds.txt": "new", "greets.txt": "wrong", "keeps.txt": "new"},
        {"adds.txt": "worse", "greets.txt": "worse", "keeps.txt": "worse"},
    ]
    ran = await _run(project, tuple(contracts), turns, rounds=1)

    assert ran.outcome.best_attempt == 1 and (project / "keeps.txt").read_text(encoding="utf-8") == "new"
    assert [m for m in ran.said if "replayed once on the attempt that is kept" in m and f"now passing: {KEEPS}" in m]
    assert ran.starts == 4  # one for each attempt, and one for the files that were put back


async def test_the_last_look_is_on_the_kept_files_when_the_end_of_the_run_puts_them_back(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "keeps.txt").write_text("old", encoding="utf-8")
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}, {"keeps.txt": "new"}], rounds=1)  # the same failure: not kept

    assert ran.outcome.best_attempt == 1 and ran.outcome.attempts[1].reverted_to is None
    assert [m for m in ran.said if f"still failing: {KEEPS}" in m]
    assert ran.starts == 4


async def test_the_app_is_started_again_when_triage_goes_back_to_an_earlier_attempt(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    back = submit(move="rollback_and_retry", reason="The second attempt fixed nothing.")
    model = AgentScript(triage=[submit(move="fresh_approach", reason="Try again."), back])
    ran = await _run(project, tuple(contracts), [{"greets.txt": "wrong"}, {"notes.txt": "x"}, {}], rounds=2, model=model)

    assert [a.reverted_to for a in ran.outcome.attempts] == [None, 1, None]
    assert ran.starts == 4


LEAK = 'const SERVICE_KEY = "' + "q7Rk2ZpX9vLm" + "4TnB8sWd3Yf6" + '";\n'


async def test_a_repair_a_review_asked_for_is_proven_on_its_own_files(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "keeps.txt").write_text("old", encoding="utf-8")  # failing before the run
    turns: list[dict[str, str | None]] = [
        {"greets.txt": "new", "key.js": LEAK},
        {"greets.txt": "broken", "key.js": "// none\n", "keeps.txt": "new"},
    ]
    ran = await _run(project, tuple(contracts), turns, review=True)

    assert [a.outcome for a in ran.outcome.attempts] == ["pass", "fail"]
    assert ran.outcome.attempts[1].reverted_to == 1 and ran.outcome.best_attempt == 1
    assert (project / "greets.txt").read_text(encoding="utf-8") == "new"
    assert [m for m in ran.said if f"still failing: {KEEPS}" in m]  # looked at on attempt 1's files, not on the repair's
    assert ran.starts == 4


class _StoppedRepair(ScriptedAgent):
    """Its second turn is stopped at the time limit after it wrote its files."""

    async def run_turn(self, *args: Any, **kwargs: Any) -> Any:
        turn = await super().run_turn(*args, **kwargs)
        return turn.model_copy(update={"status": "timeout"}) if len(self.prompts) == 2 else turn


async def test_after_a_review_repair_that_was_stopped_the_last_look_is_on_the_files_that_are_kept(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / "keeps.txt").write_text("old", encoding="utf-8")
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "key.js": LEAK}, {"key.js": "// none\n", "keeps.txt": "new"}]
    ran = await _run(project, tuple(contracts), turns, review=True, agent=_StoppedRepair(turns))

    assert ran.outcome.terminal == "succeeded" and ran.outcome.attempts[1].reverted_to == 1
    assert [m for m in ran.said if f"still failing: {KEEPS}" in m]
    assert ran.starts == 3


# -- when there is nothing to restart, or it is restarted already ------------------------------------------------------


async def test_a_server_started_after_the_change_is_not_restarted(tmp_path: Path) -> None:
    project, new, _earlier = _project(tmp_path)
    runner = type("_Runner", (_HttpRunner,), {"asked": []})
    outcome = await GraphController(
        project, ScriptedAgent([{"greets.txt": "new"}]), RunSettings(max_repair_rounds=0, review=False), runner=runner()
    ).run(new, [])  # nothing to replay before the first turn, so the app starts on the changed files

    assert outcome.terminal == "succeeded"
    assert (project.parent / "starts.log").read_text(encoding="utf-8").count("start") == 1 and runner.asked == ["greets"]


async def test_changed_dependencies_are_one_restart_with_an_install_and_not_two(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    turn: dict[str, str | None] = {"greets.txt": "new", "requirements.txt": "x", "package-lock.json": "{}", "node_modules/a/i.js": "1"}
    ran = await _run(project, tuple(contracts), [turn], rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == 2 and not _restarts_said(ran)


async def test_the_reset_runs_before_each_check_on_the_new_server(tmp_path: Path) -> None:
    reset = tmp_path / "reset.py"
    reset.write_text(f"open({str(tmp_path / 'resets.log')!r}, 'a').write('reset\\n')", encoding="utf-8")
    project, *contracts = _project(tmp_path, extra=f"reset = '\"{sys.executable}\" \"{reset}\"'\n")
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    resets = (tmp_path / "resets.log").read_text(encoding="utf-8").count("reset")
    assert resets == len(ran.asked) + 1  # one before every ask, and the one that is tried before anything is spent


async def test_the_first_sign_in_on_a_server_that_just_started_gets_the_time_its_checks_get(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scales: list[float] = []
    verify = VerificationSession.verify

    async def seen(self: VerificationSession, *args: Any, **kwargs: Any) -> RunResult:
        scales.append(self.sign_in_scale)
        return await verify(self, *args, **kwargs)

    monkeypatch.setattr(VerificationSession, "verify", seen)
    project, *contracts = _two_checks(tmp_path)
    (project / "keeps.txt").write_text("old", encoding="utf-8")
    turns: list[dict[str, str | None]] = [{"adds.txt": "new", "greets.txt": "wrong"}, {"adds.txt": "worse"}]
    await _run(project, tuple(contracts), turns, rounds=1)

    # The baseline has its own rule (#304). Then two attempts, and the last look after the files were put back.
    assert scales[1:] == [DEV_SERVER_TIMEOUT_SCALE] * 3


# -- a restart that fails ------------------------------------------------------------------------------------------------


async def test_a_restart_that_fails_once_is_tried_once_more(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new", "fails-once.txt": "x"}], rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == 3 and [m for k, m in ran.events if k == "app" and "once more" in m]


async def test_a_restart_that_fails_twice_is_the_attempts_result_and_the_next_attempt_starts_the_app(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "wont-start.txt": "x"}, {"wont-start.txt": None}]
    ran = await _run(project, tuple(contracts), turns, rounds=1)

    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "error" and "did not start" in " ".join(first.decision.reasons)
    assert "the port of the database is taken" in ran.agent.prompts[1]
    assert ran.starts == 1 + 2 + 1  # the start, two tries, and attempt 2's
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


def _waits(project: Path, seconds: int) -> None:
    config = project / "contexer.toml"
    config.write_text(config.read_text(encoding="utf-8").replace("ready_timeout = 30", f"ready_timeout = {seconds}"), encoding="utf-8")


async def test_an_app_that_does_not_answer_in_time_is_not_waited_for_twice(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    _waits(project, 8)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new", "hangs.txt": "x"}], rounds=0)

    assert _result(ran.outcome, 1).decision.outcome == "error"
    assert ran.starts == 2 and not [m for m in ran.said if "once more" in m]


# Never answers on its third start, and says at every request that one failed: the log a restart is asked for by.
STALLS_ON_ITS_THIRD_START = SERVER.replace(
    'SAID = {', 'if (root.parent / "starts.log").read_text().count("start") == 3:\n    time.sleep(120)\nSAID = {'
).replace("    def do_GET(self):\n", "    def do_GET(self):\n        print(f'GET /api{self.path} 500', flush=True)\n")


def _fails_after_the_log(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    """A check that fails by script fails once the log says what was asked for the others so far.

    A thread writes that log. A real check waits for its expectation before it fails, and by then the thread is
    done; one that fails at once was at times looked at first, and no restart was asked for (#424).
    """
    ask = _HttpRunner._ask

    def later(self: _HttpRunner, url: str, cid: str) -> CheckResult:
        result, until = ask(self, url, cid), time.monotonic() + 30
        while not result.passed and time.monotonic() < until:
            logs = [log.read_text(encoding="utf-8") for log in project.glob(".contexer/runs/*/server.log")]
            if sum(log.count("GET /api/greets 500") for log in logs) >= type(self).asked.count("greets"):
                break
            time.sleep(0.01)
        return result

    monkeypatch.setattr(_HttpRunner, "_ask", later)


@pytest.mark.parametrize(
    ("also", "starts"),
    [
        # With a package changed the code as it was found cannot be asked (#370), so nothing starts the app in between.
        ({"node_modules/left-pad/index.js": "x"}, 4),
        # Asked, it is one more start, and the app is started again on the files of the attempt.
        ({}, 5),
    ],
)
async def test_the_attempt_after_a_restart_that_timed_out_starts_the_app_again_though_its_turn_changed_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, also: dict[str, str | None], starts: int
) -> None:
    """The server of that restart runs and answers nothing. Taken for running, it was what the next attempt was judged on."""
    project, *contracts = _project(tmp_path)
    (project / "server.py").write_text(STALLS_ON_ITS_THIRD_START, encoding="utf-8")
    _waits(project, 8)
    _fails_after_the_log(monkeypatch, project)
    # The earlier check fails in attempt 1, twice and again alone, so the server is restarted for it: its third start.
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new", **also}, {}], rounds=1, failing={"keeps:2", "keeps:3", "keeps:4"})

    assert [m for m in ran.said if "did not restart" in m and "did not answer on port" in m]
    assert ran.outcome.attempts[1].changed_files == [] and ran.starts == starts
    assert _check(_result(ran.outcome, 2), GREETS).passed and _check(_result(ran.outcome, 2), KEEPS).passed
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


async def test_a_change_that_breaks_the_first_page_is_checked_and_not_put_back_as_an_app_that_did_not_start(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    _waits(project, 8)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "almost", "home.txt": "500"}], rounds=0)

    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "fail" and _check(first, GREETS).outcomes[0].actual == "almost"
    assert _check(first, KEEPS).passed
    assert ran.starts == 2 and [m for k, m in ran.events if k == "app" and "server error" in m]
    assert ran.outcome.best_attempt == 1 and (project / "greets.txt").read_text(encoding="utf-8") == "almost"


async def test_a_goal_with_a_local_database_reaches_the_coding_agent_as_it_was_typed(tmp_path: Path) -> None:
    address = "postgres://shop:shop123@localhost:5432/shop"
    project, goal, earlier = _project(tmp_path)
    goal = goal.model_copy(update={"goal": f"Store the greeting in {address}."}).approved_by("tester")
    ContractStore(project).save(goal)
    ran = await _run(project, (goal, earlier), [{"greets.txt": "wrong"}, {"greets.txt": "new"}], rounds=1)
    assert ran.outcome.terminal == "succeeded" and address in ran.agent.prompts[0]
    assert not [prompt for prompt in ran.agent.prompts if "[MASKED]@localhost" in prompt]


async def test_an_app_that_does_not_start_is_told_in_one_line_and_repaired_with_its_log(tmp_path: Path) -> None:
    """The reason goes into a comment on the issue, 200 characters of it: with the log in it, that was what the app printed."""
    project, *contracts = _project(tmp_path)
    crash = 'import sys\nsys.exit("ConfigError: no plan named gold-7f3a")\n'
    ran = await _run(project, tuple(contracts), [{"server.py": crash}, {"notes.txt": "2"}], rounds=1)

    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "error" and first.decision.reasons[0].startswith("App did not start: ")
    assert "gold-7f3a" not in " ".join(first.decision.reasons) and "gold-7f3a" not in ran.outcome.reason
    assert "gold-7f3a" in first.server_log_tail and "gold-7f3a" in ran.agent.prompts[1]


# -- a changed dependency file ---------------------------------------------------------------------------------------------


# A service that needs the packages named in `need.txt`, as a worker needs its imports.
WORKER = """
import http.server, pathlib, socketserver, sys
root = pathlib.Path(__file__).parent
for name in (root / "need.txt").read_text().split():
    if not (root / "node_modules" / name).exists():
        sys.exit("Cannot find module " + name)
class Quick(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind  # without looking the machine's own name up
Quick(("127.0.0.1", int(sys.argv[1])), http.server.SimpleHTTPRequestHandler).serve_forever()
"""


def _packages(*names: str) -> str:
    return json.dumps({"dependencies": dict.fromkeys(names, "1")})


def _with_packages(root: Path, extra: str = "") -> tuple[Path, Contract, Contract]:
    """An app that depends on one package, installed; its server does not start without what `need.txt` names."""
    project, new, earlier = _project(root, extra)
    needs = "for name in (root / 'need.txt').read_text().split():\n    if not (root / 'node_modules' / name).exists():\n        sys.exit('Cannot find module ' + name)\nHOME ="
    (project / "server.py").write_text(SERVER.replace("HOME =", needs, 1), encoding="utf-8")
    (project / "need.txt").write_text("a", encoding="utf-8")
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    return project, new, earlier


def _with_a_worker(root: Path) -> tuple[Path, Contract, Contract]:
    port = free_port()
    service = f"[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" worker.py {{port}}'\nport = {port}\nready_timeout = 15\n"
    project, new, earlier = _project(root, extra=service)
    (project / "worker.py").write_text(WORKER, encoding="utf-8")
    (project / "need.txt").write_text("a", encoding="utf-8")
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    return project, new, earlier


def _installs(monkeypatch: pytest.MonkeyPatch, *problems: DevServerError) -> list[str]:
    """Stand in for npm: one folder for each dependency of package.json. The first installs end with ``problems``."""
    left, done = list(problems), []

    def install(self: DevServer) -> None:
        done.append("failed" if left else "installed")
        if left:
            raise left.pop(0)
        for name in json.loads((self.plan.cwd / "package.json").read_text(encoding="utf-8"))["dependencies"]:
            (self.plan.cwd / "node_modules" / name).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(DevServer, "_install", install)
    return done


ADDS_A_PACKAGE: dict[str, str | None] = {"package.json": _packages("a", "b"), "need.txt": "a b", "greets.txt": "new"}


async def test_a_package_a_service_needs_is_installed_before_the_service_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_a_worker(tmp_path)
    done = _installs(monkeypatch)
    ran = await _run(project, tuple(contracts), [ADDS_A_PACKAGE], rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert done == ["installed"] and ran.starts == 2


@pytest.mark.parametrize(
    ("npm", "service_ran"),
    [
        ("waits for the service", [True]),
        ("goes on without the service", [True]),
        ("replaces a file the service holds", [True, False]),
        ("runs a wrong migration, and then a right one", [True, False, True]),
    ],
)
async def test_an_install_is_made_beside_the_services_and_again_without_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, npm: str, service_ran: list[bool]
) -> None:
    """A `postinstall` that migrates the database, as `wait-on && migrate` or `migrate || true`, needs it to run. A program
    that runs holds its files on Windows, and an install that replaces one ends with an error."""
    project, *contracts = _with_a_worker(tmp_path)
    port = load_project_config(project).app.services[0].port
    _installs(monkeypatch)
    install, ran_then = DevServer._install, []

    def beside(self: DevServer) -> None:
        ran_then.append(port_in_use(port or 0))
        if npm.startswith("waits") and not ran_then[-1]:
            raise DevServerError("the install timed out")
        if npm.startswith("replaces") and ran_then[-1]:
            raise DevServerError("npm exited with code 1: EBUSY", quick=True)
        install(self)
        if npm.startswith("runs") and not (ran_then[-1] and (project / "right.txt").exists()):
            raise DevServerError("npm exited with code 1: postinstall", quick=True)  # the packages are there by then

    monkeypatch.setattr(DevServer, "_install", beside)
    turns: list[dict[str, str | None]] = [ADDS_A_PACKAGE]
    if npm.startswith("runs"):  # the app starts without what failed, so the first turn has to be wrong too
        turns = [{**ADDS_A_PACKAGE, "greets.txt": "almost"}, {"right.txt": "x", "greets.txt": "new"}]
    ran = await _run(project, tuple(contracts), turns, rounds=len(turns) - 1)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason  # the new worker has its new package
    assert ran_then == service_ran and ran.starts == 1 + len(turns)


async def test_an_install_that_failed_is_made_again_by_the_next_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_a_worker(tmp_path)
    done = _installs(monkeypatch, DevServerError("the install timed out"))  # a time limit is not tried twice
    ran = await _run(project, tuple(contracts), [ADDS_A_PACKAGE, {"notes.txt": "x"}], rounds=1)

    assert _result(ran.outcome, 1).decision.outcome == "error" and "the install timed out" in ran.agent.prompts[1]
    assert done == ["failed", "installed"]  # the second turn changed no dependency file
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


async def test_an_install_that_ends_with_an_error_is_tried_once_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_a_worker(tmp_path)
    done = _installs(monkeypatch, DevServerError("npm exited with code 1: EBUSY", quick=True))
    ran = await _run(project, tuple(contracts), [ADDS_A_PACKAGE], rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert done == ["failed", "installed"] and [m for m in ran.said if "once more" in m]


async def test_an_install_that_always_fails_is_made_twice_only_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Beside the service and with it stopped, at each of three attempts: six installs that could not work."""
    project, *contracts = _with_a_worker(tmp_path)
    done = _installs(monkeypatch, *(DevServerError("npm exited with code 1: husky was not found", quick=True) for _ in range(9)))
    turns: list[dict[str, str | None]] = [{"package.json": _packages("a") + "\n", "greets.txt": "1"}, {"greets.txt": "2"}, {"greets.txt": "3"}]
    ran = await _run(project, tuple(contracts), turns, rounds=2)

    assert len(ran.outcome.attempts) == 3 and done == ["failed"] * 4


async def test_an_app_that_first_starts_after_a_dependency_change_has_it_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, new, _earlier = _with_packages(tmp_path)
    done = _installs(monkeypatch)
    ran = await _run(project, (new, None), [ADDS_A_PACKAGE], rounds=0)  # nothing to replay before the turn: no app until then

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert done == ["installed"] and ran.starts == 1


async def test_an_install_that_worked_is_not_made_again_because_the_app_did_not_start_after_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, new, _earlier = _with_packages(tmp_path)
    done = _installs(monkeypatch)
    turns: list[dict[str, str | None]] = [{**ADDS_A_PACKAGE, "wont-start.txt": "x"}, {"wont-start.txt": None}]
    ran = await _run(project, (new, None), turns, rounds=1)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert done == ["installed"] and [a.outcome for a in ran.outcome.attempts] == ["error", "pass"]


@pytest.mark.parametrize("started_before", [True, False], ids=["the app ran before the turn", "the app first starts after it"])
async def test_an_install_that_failed_is_made_again_by_a_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started_before: bool) -> None:
    """`node_modules` is there, so nothing on the disk says that the package is missing: the run has to."""
    project, new, earlier = _with_packages(tmp_path)
    done = _installs(monkeypatch, DevServerError("the install timed out"))

    class Killed(BaseException):
        """As when the process dies: no handler of the run's sees it."""

    class Dies(ScriptedAgent):
        async def run_turn(self, *args: Any, **kwargs: Any) -> Any:
            if len(self.prompts) == 1:
                raise Killed
            return await super().run_turn(*args, **kwargs)

    with pytest.raises(Killed):
        await _run(project, (new, earlier if started_before else None), [], rounds=1, agent=Dies([ADDS_A_PACKAGE]))
    [run_dir] = [p for p in (project / ".contexer" / "runs").iterdir() if (p / "checkpoint.sqlite").is_file()]
    assert done == ["failed"]

    runner = type("_Runner", (_HttpRunner,), {"asked": []})
    agent = ScriptedAgent([{"notes.txt": "x"}])
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=runner()).resume(run_dir.name)

    assert outcome.terminal == "succeeded", outcome.reason
    assert done == ["failed", "installed"]


@pytest.mark.parametrize("started_before", [True, False], ids=["the app ran before the turn", "the app first starts after it"])
async def test_a_project_whose_install_always_fails_passes_at_the_first_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started_before: bool) -> None:
    """A `prepare` script that never works, and a first turn that touches `package.json`."""
    project, new, earlier = _with_packages(tmp_path)
    done = _installs(monkeypatch, *[DevServerError("npm exited with code 1: husky was not found", quick=True)] * 9)
    turn: dict[str, str | None] = {"package.json": _packages("a") + "\n", "greets.txt": "new"}
    ran = await _run(project, (new, earlier if started_before else None), [turn], rounds=2)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert [a.outcome for a in ran.outcome.attempts] == ["pass"] and done == ["failed"]
    assert [m for m in ran.said if "The install failed" in m and "husky was not found" in m]
    # And whoever reads only how the run ended: the checks were proven on the packages from before the change.
    assert [c for c in ran.outcome.caveats if "husky was not found" in c] and "husky was not found" in ran.outcome.reason


async def test_a_run_that_does_not_pass_after_a_failed_install_ends_with_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_packages(tmp_path)
    _installs(monkeypatch, *[DevServerError("npm exited with code 1: husky was not found", quick=True)] * 9)
    ran = await _run(project, tuple(contracts), [{"package.json": _packages("a") + "\n", "greets.txt": "almost"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and "husky was not found" in ran.outcome.reason


async def test_an_install_that_works_at_the_next_attempt_leaves_a_clean_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_packages(tmp_path)
    done = _installs(monkeypatch, DevServerError("the install timed out"))
    turns: list[dict[str, str | None]] = [{"package.json": _packages("a") + "\n", "greets.txt": "almost"}, {"greets.txt": "new"}]
    ran = await _run(project, tuple(contracts), turns, rounds=1)

    assert ran.outcome.terminal == "succeeded" and done == ["failed", "installed"]
    assert "timed out" in _result(ran.outcome, 1).install_problem and _result(ran.outcome, 2).install_problem == ""
    assert ran.outcome.caveats == [] and "timed out" not in ran.outcome.reason


async def test_an_attempt_that_is_decided_again_still_names_its_failed_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An earlier check that failed with the others and passed alone: the decision is made anew from the verdicts.

    With a reset, because a pass on the data the other checks left is not counted.
    """
    project, *contracts = _with_packages(tmp_path, extra=f"reset = '\"{sys.executable}\" -c \"pass\"'\n")
    _installs(monkeypatch, *[DevServerError("npm exited with code 1: husky was not found", quick=True)] * 9)
    turn: dict[str, str | None] = {"package.json": _packages("a") + "\n", "greets.txt": "new"}
    ran = await _run(project, tuple(contracts), [turn], rounds=0, failing={"keeps:2", "keeps:3"})

    first = _result(ran.outcome, 1)
    assert ran.outcome.terminal == "succeeded" and first.decision.flaky == [KEEPS], ran.outcome.reason
    assert [c for c in first.decision.caveats if "husky was not found" in c]


async def test_a_run_whose_service_misses_what_did_not_install_ends_with_the_installs_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, *contracts = _with_a_worker(tmp_path)
    (project / "node_modules" / "a").rmdir()
    _installs(monkeypatch, *[DevServerError("`npm ci` exited with code 1: npm error code E401", quick=True)] * 9)
    ran = await _run(project, tuple(contracts), [{"greets.txt": "new"}], rounds=0)

    reason = ran.outcome.reason
    assert ran.outcome.terminal == "needs_human" and not ran.outcome.attempts and ran.agent.prompts == []
    assert reason.startswith("`npm ci` exited with code 1: npm error code E401") and "server.log" in reason
    assert "start command" not in reason and "nothing was spent" in reason


def test_a_revert_with_no_app_running_leaves_its_install_to_the_next_start() -> None:
    ctx, _said = _ctx(None)
    ctx.shadow = SimpleNamespace(changed_paths=lambda _a, _b: ["package.json"])
    nodes._restart_if_dependencies_changed(ctx, "a", "b")
    assert ctx.needs_install


# -- Ctrl+C while the app restarts -----------------------------------------------------------------------------------------


async def test_ctrl_c_during_a_restart_does_not_wait_for_the_app(tmp_path: Path) -> None:
    project, *contracts = _project(tmp_path)
    _waits(project, 60)
    stop = _CtrlC(Console(quiet=True), SimpleNamespace(stop=lambda: None))
    pressed: list[float] = []

    def heard(_kind: str, message: str) -> None:
        if "on the changed files" in message:
            pressed.append(time.monotonic())
            stop._pressed(signal.SIGINT, None)  # as the handler is called while the restart holds the event loop

    runner = type("_Runner", (_HttpRunner,), {"asked": []})
    agent = ScriptedAgent([{"greets.txt": "new", "hangs.txt": "x"}])
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=runner(), on_event=heard)
    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(stop.watch(controller.run(contracts[0], [contracts[1]])))
    finally:
        stop.remove()

    assert len(pressed) == 1 and time.monotonic() - pressed[0] < 30  # the app would have been waited for 60 s
    assert controller.last_outcome is not None and controller.last_outcome.terminal == "cancelled"
    assert (project / "greets.txt").read_text(encoding="utf-8") == "old" and not (project / "hangs.txt").exists()


# -- which app is restarted ------------------------------------------------------------------------------------------


class _Process(StandInServer):
    """A dev server, or the services, that only says what was asked of it."""

    def __init__(self, log: list[str], name: str, fails: int = 0, quick: bool = True) -> None:
        super().__init__()
        self.log, self.name, self.fails, self.quick = log, name, fails, quick
        self.on_status: Any = log.append

    def install(self) -> None:
        self.log.append(f"install {self.name}")

    def start(self, go_on: bool = False) -> None:
        if not go_on:  # that starts what does not run, and this runs
            self.log.append(f"start {self.name}")

    def stop(self) -> None:
        self.log.append(f"stop {self.name}")

    def restart(self, install: bool = True) -> str:
        self.log.append(f"restart {self.name}")
        if self.fails:
            self.fails -= 1
            raise DevServerError(f"{self.name} exited", quick=self.quick)
        return "http://127.0.0.1:5999"

    def ensure_running(self) -> str:
        self.log.append(f"look at {self.name}")
        return "http://127.0.0.1:5999"

    def is_alive(self) -> bool:
        return True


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


def _ctx(app: RunningApp | None) -> tuple[Any, list[str]]:
    said: list[str] = []
    event = lambda _kind, message, **_data: said.append(message)  # noqa: E731
    return SimpleNamespace(app=app, event=event, app_error="", service_error="", needs_install=False), said


def test_a_restart_that_brings_back_only_the_services_leaves_the_app_to_be_restarted() -> None:
    log: list[str] = []
    server: Any = _Process(log, "app", fails=2)
    services: Any = _Process(log, "worker")
    app = RunningApp(url="x", kind="dev", server=server, services=services, files_changed=True)
    ctx, said = _ctx(app)

    assert "app exited" in (nodes._start_app(ctx, []) or "")
    once = ["stop app", "stop worker", "start worker", "restart app"]
    assert log == once * 2  # everything is stopped before the second try
    assert app.files_changed and "services" in said[0]

    log.clear()
    assert nodes._start_app(ctx, []) is None and log == once and not app.files_changed
    log.clear()
    assert nodes._start_app(ctx, []) is None and log == ["look at worker", "look at app"]  # nothing changed since


@pytest.mark.parametrize("kind", ["external", "static"])
def test_an_app_contexer_runs_no_process_for_is_left_alone(kind: Any) -> None:
    ctx, said = _ctx(RunningApp(url="x", kind=kind, files_changed=True))
    assert nodes._start_app(ctx, ["app.js"]) is None and said == [] and ctx.app.url == "x"


def test_the_services_of_a_static_site_are_restarted() -> None:
    log: list[str] = []
    services: Any = _Process(log, "worker")
    ctx, said = _ctx(RunningApp(url="x", kind="static", services=services, files_changed=True))
    assert nodes._start_app(ctx, ["package.json"]) is None and log == ["stop worker", "start worker"] and len(said) == 1


def test_every_restart_of_a_run_covers_the_services() -> None:
    """A worker behind the app runs the old code as the app does."""
    log: list[str] = []
    server: Any = _Process(log, "app")
    services: Any = _Process(log, "worker")
    app = RunningApp(url="x", kind="dev", server=server, services=services)
    ctx, _said = _ctx(app)
    ctx.shadow = SimpleNamespace(changed_paths=lambda _a, _b: ["package.json"])
    installs: list[Any] = [
        lambda: nodes._start_app(ctx, ["package.json"]),
        lambda: nodes._restart_if_dependencies_changed(ctx, "a", "b"),
    ]
    for restart in installs:
        log.clear()
        restart()
        assert log == ["stop app", "install app", "stop worker", "start worker", "restart app"] and not app.needs_install
    log.clear()
    replays._restart(ctx, app, "before the failing checks are replayed")
    assert log == ["stop app", "stop worker", "start worker", "restart app"]


def test_an_install_after_a_revert_has_the_same_one_retry_and_a_failure_is_not_forgotten() -> None:
    log: list[str] = []
    server: Any = _Process(log, "app", fails=1)
    app = RunningApp(url="x", kind="dev", server=server)
    ctx, said = _ctx(app)
    ctx.shadow = SimpleNamespace(changed_paths=lambda _a, _b: ["web/package.json"])

    nodes._restart_if_dependencies_changed(ctx, "a", "b")
    assert log == ["stop app", "install app", "restart app", "restart app"] and not app.needs_install  # installed once

    def broken() -> None:
        raise DevServerError("the install timed out")

    server.install, server.on_status = broken, said.append
    log.clear()
    nodes._restart_if_dependencies_changed(ctx, "a", "b")  # said, and the app runs on the packages that are there
    assert app.needs_install and "the install timed out" in said[-1] and log == ["stop app", "restart app"]
    log.clear()
    del server.install
    assert nodes._start_app(ctx, []) is None and log == ["look at app"]  # not at every look at the app
    log.clear()
    app.files_changed = True  # the next turn
    assert nodes._start_app(ctx, []) is None and log == ["stop app", "install app", "restart app"] and not app.needs_install


@pytest.mark.parametrize("asked_by", ["an attempt", "a revert", "a replay"])
def test_a_fault_of_contexer_is_not_told_as_an_app_that_did_not_restart(asked_by: str) -> None:
    """It went to the coding agent as the app's, to repair. A run ends on it, and says that it is Contexer's."""
    server = StandInServer()
    server.wait_for_another_install = lambda: server.no_such_method()  # type: ignore[attr-defined, method-assign]
    app = RunningApp(url="x", kind="dev", server=server, files_changed=True)
    ctx, said = _ctx(app)
    ctx.shadow = SimpleNamespace(changed_paths=lambda _a, _b: ["package.json"])
    failed: Any = {"notes/one": None}
    replay = lambda: replays._replay_failing(ctx, {"n": 1}, None, failed, {}, restart=True, why="Why")  # type: ignore[arg-type]  # noqa: E731
    asks: dict[str, Any] = {
        "an attempt": lambda: nodes._start_app(ctx, []),
        "a revert": lambda: nodes._restart_if_dependencies_changed(ctx, "a", "b"),
        "a replay": lambda: asyncio.run(replay()),
    }
    with pytest.raises(AttributeError):
        asks[asked_by]()
    assert not [m for m in said if "did not" in m]

    def refused() -> None:
        raise ValueError("embedded null character")  # what Popen says to a NUL in a value of .env: the project's

    server.wait_for_another_install = refused  # type: ignore[method-assign]
    asks[asked_by]()
    assert [m for m in said if "did not restart" in m and "embedded null character" in m]

    def held() -> None:
        raise subprocess.TimeoutExpired("npm run dev", 5)  # an old process a disk or a driver holds after its kill

    server.wait_for_another_install = held  # type: ignore[method-assign]
    asks[asked_by]()
    assert [m for m in said if "did not restart" in m and "timed out" in m]


def test_a_start_that_took_all_its_time_is_not_tried_again() -> None:
    log: list[str] = []
    slow: Any = _Process(log, "app", fails=1, quick=False)
    app = RunningApp(url="x", kind="dev", server=slow, files_changed=True)
    ctx, said = _ctx(app)
    assert nodes._start_app(ctx, []) is not None and log == ["restart app"] and app.files_changed
    assert not [m for m in said if "once more" in m]


async def test_a_restart_that_did_not_work_is_made_again_whoever_asked_for_it() -> None:
    """Nothing changed since the last start that worked, and the process is alive: a look at it says that it runs."""
    log: list[str] = []
    slow: Any = _Process(log, "app", fails=1, quick=False)
    app = RunningApp(url="x", kind="dev", server=slow)
    ctx, said = _ctx(app)
    ctx.app_is_new = True
    failed: Any = {GREETS: None}
    so_far: dict[str, Any] = {"n": 1, "said": "", "checks": [], "again": []}

    # A server error had the app restarted before a replay, and it did not come up in its time.
    assert await replays._replay_failing(ctx, {"n": 1}, None, failed, so_far, restart=True, why="Why") == so_far  # type: ignore[arg-type]
    assert app.files_changed and not ctx.app_is_new and "nothing was replayed" in said[-1]
    log.clear()
    assert nodes._start_app(ctx, []) is None and log == ["restart app"] and not app.files_changed


async def test_a_check_that_could_not_be_checked_is_not_replayed_on_an_app_that_did_not_come_back() -> None:
    """Every check fails on a dead server: "could not be checked" would become a failure of the change."""
    limited = CheckResult(criterion_id="complete-decrements", passed=False, rate_limited=["GET /auth/me"], retry_after=30.0)
    result = run_result({"complete-decrements": limited})
    assert result.not_checked()
    before = result.model_dump_json()
    log: list[str] = []
    server: Any = _Process(log, "app")
    ctx, said = _ctx(RunningApp(url="x", kind="dev", server=server, files_changed=True))

    assert await replays._replay_not_checked(ctx, {"n": 1}, result) == ""  # and the 30 s are not waited for
    assert await replays._replay_only(ctx, 1, {"any/check"}) == {}
    assert result.model_dump_json() == before and said == [] and log == []


@pytest.mark.parametrize("what", ["app", "worker"])
def test_an_app_or_a_service_that_did_not_come_back_after_a_crash_is_started_again(what: str) -> None:
    log: list[str] = []
    server: Any = _Process(log, "app")
    services: Any = _Process(log, "worker")
    app = RunningApp(url="x", kind="dev", server=server, services=services)
    ctx, _said = _ctx(app)

    def crashed() -> str:
        raise DevServerError("did not answer") if what == "app" else ServiceError("did not get ready", "worker")

    (server if what == "app" else services).ensure_running = crashed
    assert "did not" in (nodes._start_app(ctx, []) or "") and app.files_changed
    log.clear()
    assert nodes._start_app(ctx, []) is None and log == ["stop app", "stop worker", "start worker", "restart app"]


# -- the review runs commands in the project, and may replay a check ---------------------------------------------------------


def test_files_a_review_command_wrote_are_put_back_and_only_then_is_the_app_marked() -> None:
    app = RunningApp(url="x", kind="external")
    ctx, _said = _ctx(app)
    restored: list[str] = []
    written: list[str] = []
    ctx.shadow = SimpleNamespace(snapshot=lambda: "now", changed_paths=lambda _a, _b: written, restore=restored.append)

    nodes._back_to(ctx, "passed")
    assert restored == [] and not app.files_changed
    written.append("app.js")
    nodes._back_to(ctx, "passed")
    assert restored == ["passed"] and app.files_changed


@pytest.mark.parametrize("when", ["after a turn", "at the end"])
def test_a_secret_file_that_is_put_back_has_the_app_started_again_with_it(tmp_path: Path, when: str) -> None:
    """An app that loaded its files while the secret file was gone would be asked the checks without it."""
    env, log = tmp_path / ".env.production", []
    env.write_text("KEY=mine\n", encoding="utf-8")
    server: Any = _Process(log, "app")
    ctx, _said = _ctx(RunningApp(url="x", kind="dev", server=server))
    ctx.project, ctx.run, ctx.kept = tmp_path, SimpleNamespace(run_id="r1"), None
    ctx.shadow = SimpleNamespace(resolve=lambda _name: None, unread_inside=list)
    keep_before_the_first_turn(ctx, begun=False)

    def put() -> None:
        put_back_missing(ctx) if when == "after a turn" else put_back_at_the_end(ctx, [], [])

    put()
    assert not ctx.app.files_changed  # nothing was gone
    env.unlink()
    put()
    assert env.is_file() and ctx.app.files_changed
    assert nodes._start_app(ctx, []) is None and log == ["restart app"]


async def test_the_check_of_a_review_note_is_not_replayed_on_an_app_from_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    server: Any = _Process(log, "app", fails=1, quick=False)
    ctx, _said = _ctx(RunningApp(url="x", kind="dev", server=server, files_changed=True))
    ctx.model_for = lambda _agent: object()
    ctx.settings = SimpleNamespace(prove_notes=True)
    ctx.project, ctx.run = tmp_path, SimpleNamespace(path=tmp_path)
    check = {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Hello"}}]}
    note = ReviewNote(explanation="The heading is gone.", check=ReviewCheck(check=check, status="refuted"))
    contract = _contract(ContractStore(tmp_path), NEW, "greets")

    kept = await nodes._review_check(ctx, {"review_check": note.model_dump(mode="json")}, contract, SimpleNamespace(notes=[]))  # type: ignore[typeddict-item]
    assert log == ["restart app"]  # the app has to run these files first, and it did not start
    assert kept["review_check"]["check"]["status"] == "not_run"
