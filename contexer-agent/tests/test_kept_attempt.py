"""Which attempt a run keeps: a check that failed counts worse than one that could not be checked (#292).

Seen on a real app with a request rate limit (20 checks). Attempt 1: 19 proven, 1 failed. Attempt 2, the
repair: the failed check passes, and another check, which had passed in attempt 1, could not be checked
(the app answered 429). Both scored 19, the tie went to the earlier attempt, and the run put attempt 1
back: the working folder held the code with the known failure, and the repair that fixed it was gone.

The app here is scripted: `/` shows what `greeting.txt` says, and `/dashboard` asks `/auth/me`, which
answers 429 for the requests the test names (counted in a file outside the project).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.shared import kept_over, not_passed
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.graph import GraphController, facts
from contexer.graph import nodes as nodes_module
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner

CHECKS = ("home/greets", "home/shows", "home/lists")


def _row(criterion_id: str, how: str) -> CriterionResult:
    """A check's verdict: ``passed``, ``failed`` (it ran and saw something else), ``limited`` (the app answered 429) or
    ``seen once`` (it failed, and the app stopped the replay that tells flaky from failed, #295)."""
    missed = [ExpectationOutcome(description='"Welcome" is visible', passed=False, actual="not visible")]
    if how == "passed":
        check = CheckResult(criterion_id=criterion_id, passed=True)
    elif how == "failed":
        check = CheckResult(criterion_id=criterion_id, passed=False, outcomes=missed)
    elif how == "seen once":
        stopped = "the app limited the replay's requests (429 on /auth/me), also in the replay after a wait of 6 s"
        check = CheckResult(criterion_id=criterion_id, passed=False, outcomes=missed, second_replay_stopped=stopped)
    else:
        check = CheckResult(criterion_id=criterion_id, passed=False, outcomes=missed, rate_limited=["GET /auth/me"], retry_after=1.0, waited=1.0)
    return CriterionResult(
        criterion_id=criterion_id, description=f"The page {criterion_id}", passed=check.passed, evidence=check.summary(), method="assertion", check_result=check
    )


def _contract_of(ids: list[str]) -> Contract:
    check = {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Welcome"}}]}
    criteria = [{"id": i, "description": f"The page {i}", "verification_method": "interactive_test", "check": check} for i in ids]
    return Contract.model_validate({"version": 1, "id": "home", "goal": "The home page works", "criteria": criteria}).approved_by("tester")


def _result(**how: str) -> RunResult:
    """An attempt's result: ``greets="failed"`` and so on. A check that is not named produced no verdict at all."""
    rows = [_row(criterion_id, verdict) for criterion_id, verdict in how.items()]
    outcomes = [ContractOutcome(contract=_contract_of(["greets", "shows", "lists"]), verification=VerificationResult(passed=False, criteria_results=rows))]
    return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decide(outcomes))


# -- the order, in code --------------------------------------------------------------------------------


def test_a_check_that_could_not_be_checked_is_not_held_against_an_attempt() -> None:
    assert not_passed(_result(greets="failed", shows="passed", lists="passed"), CHECKS) == {"home/greets"}
    assert not_passed(_result(greets="passed", shows="limited", lists="passed"), CHECKS) == set()
    # A check with no verdict at all (the sign-in failed, the replay ended early) did not pass: it is held.
    assert not_passed(_result(greets="passed"), CHECKS) == {"home/shows", "home/lists"}


def test_the_repair_whose_only_unproven_check_could_not_be_checked_is_kept_over_a_real_failure() -> None:
    first = _result(greets="failed", shows="passed", lists="passed")
    repair = _result(greets="passed", shows="limited", lists="passed")
    assert kept_over(repair, first, "home", CHECKS) == "better"
    assert kept_over(first, repair, "home", CHECKS) == "worse"


def test_a_failure_whose_second_replay_the_app_stopped_is_held_against_an_attempt_as_any_failure_is() -> None:
    """#295: it ran and failed once. It is not one of the checks that could not be checked."""
    seen_once = _result(greets="seen once", shows="passed", lists="passed")
    assert not_passed(seen_once, CHECKS) == {"home/greets"} and seen_once.not_checked() == []
    assert seen_once.decision.outcome == "fail" and facts.only_not_checked(seen_once) == ""
    repair = _result(greets="passed", shows="limited", lists="passed")
    assert kept_over(repair, seen_once, "home", CHECKS) == "better"
    assert kept_over(seen_once, _result(greets="failed", shows="passed", lists="passed"), "home", CHECKS) == "neither"


def test_fewer_failures_win_before_the_number_proven() -> None:
    one_failed = _result(greets="failed", shows="passed", lists="passed")  # two proven
    none_failed = _result(greets="passed", shows="limited", lists="limited")  # one proven
    assert kept_over(none_failed, one_failed, "home", CHECKS) == "better"


def test_with_as_many_failures_the_number_proven_decides() -> None:
    more = _result(greets="passed", shows="passed", lists="limited")
    fewer = _result(greets="passed", shows="limited", lists="limited")
    assert kept_over(fewer, more, "home", CHECKS) == "worse"
    assert kept_over(more, fewer, "home", CHECKS) == "better"


def test_on_a_full_tie_the_earlier_attempt_stays() -> None:
    """A repair that proved nothing more is not kept for being later: Triage may go back from it (`rollback_and_retry`)."""
    first = _result(greets="failed", shows="passed", lists="passed")
    again = _result(greets="failed", shows="passed", lists="passed")
    assert kept_over(again, first, "home", CHECKS) == "neither"


def test_a_tie_with_a_new_real_failure_does_not_prefer_the_later_attempt() -> None:
    first = _result(greets="failed", shows="passed", lists="passed")
    swapped = _result(greets="passed", shows="failed", lists="passed")
    assert kept_over(swapped, first, "home", CHECKS) == "neither"


def test_an_attempt_whose_checks_did_not_run_is_never_preferred_for_that() -> None:
    first = _result(greets="failed", shows="passed", lists="passed")
    nothing_ran = RunResult(run_id="r", project_dir="p", started_at="now", contracts=[], decision=decide([]))
    assert not_passed(nothing_ran, CHECKS) == set(CHECKS)
    assert kept_over(nothing_ran, first, "home", CHECKS) == "worse"
    blocked = _result(greets="passed")  # two checks have no verdict: not "could not be checked" by the app
    assert kept_over(blocked, first, "home", CHECKS) == "worse"


def test_a_regression_in_an_earlier_contract_is_a_real_failure() -> None:
    def both(dash: str, greets: str) -> RunResult:
        earlier = Contract.model_validate(
            {
                "version": 1,
                "id": "dash",
                "goal": "The dashboard works",
                "criteria": [
                    {
                        "id": "shows",
                        "description": "The dashboard shows",
                        "verification_method": "interactive_test",
                        "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Welcome"}}]},
                    }
                ],
            }
        ).approved_by("tester")
        outcomes = [
            ContractOutcome(contract=earlier, verification=VerificationResult(passed=False, criteria_results=[_row("shows", dash)])),
            ContractOutcome(contract=_contract_of(["greets"]), verification=VerificationResult(passed=False, criteria_results=[_row("greets", greets)])),
        ]
        return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decide(outcomes))

    checks = ("dash/shows", "home/greets")
    first = both("passed", "failed")
    broke_it = both("failed", "passed")  # the repair passes its own check and breaks an earlier one
    assert kept_over(broke_it, first, "home", checks) == "worse"
    limited = both("limited", "passed")  # the same, but the earlier check could not be checked
    assert kept_over(limited, first, "home", checks) == "better"


def test_a_regression_counts_double_as_it_does_in_the_score() -> None:
    def attempt(dash: str, greets: str, shows: str) -> RunResult:
        earlier = _contract_of(["lists"]).model_copy(update={"id": "dash"})
        outcomes = [
            ContractOutcome(contract=earlier, verification=VerificationResult(passed=False, criteria_results=[_row("lists", dash)])),
            ContractOutcome(
                contract=_contract_of(["greets", "shows"]),
                verification=VerificationResult(passed=False, criteria_results=[_row("greets", greets), _row("shows", shows)]),
            ),
        ]
        return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decide(outcomes))

    checks = ("dash/lists", "home/greets", "home/shows")
    two_of_its_own = attempt("passed", "failed", "failed")
    one_regression = attempt("failed", "passed", "passed")  # fewer checks fail, and one of them worked before
    assert kept_over(one_regression, two_of_its_own, "home", checks) == "neither"


# -- what the outcome says ------------------------------------------------------------------------------


def test_the_reason_says_the_check_passed_on_an_earlier_attempt_as_a_fact_not_as_proof() -> None:
    first = _result(greets="failed", shows="passed", lists="passed")
    repair = _result(greets="passed", shows="limited", lists="passed")
    assert repair.decision.outcome == "needs_action"

    reason = facts.only_not_checked(repair, {1: first})
    assert "home/shows" in reason and "429 on /auth/me" in reason
    assert "It passed on attempt 1" in reason and "not proven on this attempt" in reason
    assert "home/greets" not in reason and "home/lists" not in reason
    # Nothing is said of an attempt where it did not pass, or when there is no earlier attempt.
    assert "passed on attempt" not in facts.only_not_checked(repair, {1: _result(greets="failed", shows="failed", lists="passed")})
    assert "passed on attempt" not in facts.only_not_checked(repair)


def test_the_latest_attempt_where_it_passed_is_the_one_named() -> None:
    passed = _result(greets="failed", shows="passed", lists="passed")
    repair = _result(greets="passed", shows="limited", lists="passed")
    assert facts.passed_before(repair, {1: passed, 2: passed, 3: repair}) == {"home/shows": 2}


# -- a whole run ----------------------------------------------------------------------------------------

SERVER = """
import http.server, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
count = here.parent / "auth-me-count.txt"  # outside the project: kept if the app is started again
REFUSED = range(__FROM__, __UNTIL__)  # the requests to /auth/me, counted from 0, that are answered 429
DASHBOARD = '''<!doctype html><title>Dashboard</title><h1 id="who">Loading</h1>
<script>
fetch("/auth/me").then((r) => {
  if (!r.ok) { location.href = "/login"; return; }
  return r.json().then((u) => { document.getElementById("who").textContent = "Opportunities for " + u.name; });
});
</script>'''
PAGES = {"/dashboard": DASHBOARD, "/login": "<!doctype html><title>Sign in</title><h1>Sign in</h1>"}
class App(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        greeting = (here / "greeting.txt").read_text() if (here / "greeting.txt").exists() else "Nothing yet"
        status, kind, body = 200, "text/html", PAGES.get(self.path, "<!doctype html><title>Home</title><h1>" + greeting + "</h1>")
        if self.path == "/auth/me":
            seen = int(count.read_text()) if count.exists() else 0
            count.write_text(str(seen + 1))
            status, kind = (429 if seen in REFUSED else 200), "application/json"
            body = '{"name": "sam"}' if status == 200 else '{"error": "refused"}'
        self.send_response(status)
        self.send_header("content-type", kind)
        if status == 429:
            self.send_header("Retry-After", "1")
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
GREETS = {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Welcome"}}]}
SHOWS = {"steps": [{"action": "goto", "value": "/dashboard"}], "expect": [{"kind": "visible", "target": {"text": "Opportunities for sam"}}]}
WRONG, RIGHT = {"greeting.txt": "Hello"}, {"greeting.txt": "Welcome"}


def _project(root: Path, refused: tuple[int, int], criteria: dict[str, dict[str, Any]]) -> tuple[Path, Contract]:
    """An app whose `/auth/me` answers 429 to the requests from ``refused[0]`` up to ``refused[1]``, and its one contract."""
    project = root / "app"
    project.mkdir(parents=True)
    script = SERVER.replace("__FROM__", str(refused[0])).replace("__UNTIL__", str(refused[1]))
    (project / "server.py").write_text(script, encoding="utf-8")
    (project / "contexer.toml").write_text(
        f"[app]\nstart = '\"{Path(sys.executable).as_posix()}\" server.py {{port}}'\ninstall = false\nready_timeout = 30\n", encoding="utf-8"
    )
    contract = Contract.model_validate(
        {
            "version": 1,
            "id": "home",
            "goal": "The home page greets and the dashboard shows",
            "criteria": [
                {"id": cid, "description": f"The app {cid}", "verification_method": "interactive_test", "check": check} for cid, check in criteria.items()
            ],
        }
    ).approved_by("tester")
    ContractStore(project).save(contract)
    return project, contract


def _runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0)


def _attempt(outcome: Any, n: int) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


@pytest.mark.anyio
async def test_a_repair_with_a_check_that_could_not_be_checked_is_kept_over_the_attempt_it_repaired(tmp_path: Path) -> None:
    # /auth/me answers once (attempt 1) and then never again: attempt 2's replay, its second try and the last replay.
    project, contract = _project(tmp_path, (1, 10**6), {"greets": GREETS, "shows": SHOWS})
    agent = ScriptedAgent([WRONG, RIGHT, {"greeting.txt": "A third turn"}])
    events: list[tuple[str, str]] = []
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=2, review=False), runner=_runner(), on_event=lambda kind, said: events.append((kind, said))
    )
    outcome = await controller.run(contract, [])

    first, repair = _attempt(outcome, 1), _attempt(outcome, 2)
    assert (first.decision.verified, first.decision.refuted, first.decision.unverified) == (1, 1, 0)
    assert (repair.decision.verified, repair.decision.refuted, repair.decision.unverified) == (1, 0, 1)
    assert [a.score for a in outcome.attempts] == [1, 1]  # the tie that went to attempt 1

    assert outcome.best_attempt == 2, outcome.reason
    assert (project / "greeting.txt").read_text(encoding="utf-8") == "Welcome"  # the repair is what is left
    said = " ".join(message for _kind, message in events)
    assert "Restored attempt 1" not in said
    assert len(agent.prompts) == 2  # no third turn for a check that could not be checked

    # Not a pass: the check stays unproven, whatever it did on attempt 1.
    assert outcome.terminal == "needs_human", outcome.reason
    assert "home/shows" in outcome.reason and "429 on /auth/me" in outcome.reason
    assert "home/greets" not in outcome.reason  # only the check that could not be checked is named
    assert "It passed on attempt 1" in outcome.reason and "not proven on this attempt" in outcome.reason
    # It was replayed once more, on the attempt that is kept, and that is said.
    assert "replayed once more" in outcome.reason and "replayed once more" in said
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["best_attempt"] == 2 and saved["terminal"] == "needs_human"


@pytest.mark.anyio
async def test_a_check_that_passes_in_the_last_replay_is_proven_by_that_replay(tmp_path: Path) -> None:
    # /auth/me refuses attempt 2's replay and its second try, and answers the one replay that follows.
    project, contract = _project(tmp_path, (1, 3), {"greets": GREETS, "shows": SHOWS})
    agent = ScriptedAgent([WRONG, RIGHT])
    events: list[tuple[str, str]] = []
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=2, review=False), runner=_runner(), on_event=lambda kind, said: events.append((kind, said))
    )
    outcome = await controller.run(contract, [])

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.best_attempt == 2
    repair = _attempt(outcome, 2)
    assert repair.decision.outcome == "pass" and repair.decision.verified == 2
    said = " ".join(message for _kind, message in events)
    assert "replayed once more" in said and "now passing: home/shows" in said
    assert (project / "greeting.txt").read_text(encoding="utf-8") == "Welcome"
    assert int((tmp_path / "auth-me-count.txt").read_text()) == 4  # attempt 1, attempt 2 twice, and one replay more


@pytest.mark.anyio
async def test_the_checks_that_could_not_be_checked_are_replayed_once_more_and_no_oftener(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contract = _project(tmp_path, (0, 10**6), {"greets": GREETS, "shows": SHOWS})  # /auth/me never answers
    replays: list[set[str]] = []
    real = nodes_module._replay_only

    async def counted(ctx: Any, folder: Any, labels: set[str], *, second_try: bool) -> Any:
        replays.append(set(labels))
        return await real(ctx, folder, labels, second_try=second_try)

    monkeypatch.setattr(nodes_module, "_replay_only", counted)
    controller = GraphController(project, ScriptedAgent([RIGHT]), RunSettings(max_repair_rounds=2, review=False), runner=_runner())
    outcome = await controller.run(contract, [])

    assert nodes_module.NOT_CHECKED_REPLAYS == 1
    assert replays == [{"home/shows"}]  # only the check that could not be checked, once
    assert outcome.terminal == "needs_human" and outcome.best_attempt == 1
    assert "passed on attempt" not in outcome.reason  # it never did, in this run


@pytest.mark.anyio
async def test_an_attempt_with_a_new_real_failure_is_not_preferred(tmp_path: Path) -> None:
    lists = {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Hello"}}]}
    # Two checks no page can pass at once: attempt 1 passes `lists` and fails `greets`, attempt 2 the other way round.
    project, contract = _project(tmp_path, (0, 0), {"greets": GREETS, "lists": lists})
    agent = ScriptedAgent([WRONG, RIGHT])
    events: list[tuple[str, str]] = []
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=1, review=False), runner=_runner(), on_event=lambda kind, said: events.append((kind, said))
    )
    outcome = await controller.run(contract, [])

    assert [a.score for a in outcome.attempts] == [1, 1]
    assert outcome.terminal == "failed_checks", outcome.reason
    assert outcome.best_attempt == 1
    assert (project / "greeting.txt").read_text(encoding="utf-8") == "Hello"
    assert any("Restored attempt 1" in message for _kind, message in events)
