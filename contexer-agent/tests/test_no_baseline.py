"""#304: a baseline that cannot run does not make old failing checks the coding agent's job.

Seen on a live run (2026-12-19): the replay of the earlier contracts before the first turn made one sign-in
try, which timed out on a slow dev server. The run said "the app does not start or load yet", charged four
checks of an old contract that were failing on the base branch to the change, and spent two repair turns in
which the coding agent changed nine unrelated files until they passed. The run ended Succeeded.

What holds now, each by code:

* the baseline signs in as a replay after a turn does: the same steps had just worked, so it tries again;
* a baseline that still cannot run says why, in the words of what failed;
* with no baseline an earlier check that fails is not judged: it is not counted against the change, nobody
  is asked to repair it, and it is never called proven. The goal's own checks decide the run;
* Triage and the Diagnoser are told whether a baseline ran, whose check fails and which files changed.

The coding agent is scripted; the app, the browser, the snapshots and the checks are real.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.cli.runview import RunView
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.prompts import failure_report
from contexer.controller.shared import not_passed, score, sig_label, signatures
from contexer.crew.diagnoser import Failure, diagnose
from contexer.crew.triage import AttemptView, Situation, triage_task
from contexer.evidence.rundir import RunDir
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.gate import session as session_module
from contexer.gate.session import SIGN_IN_TRIES, VerificationSession
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController, facts
from contexer.graph.context import RunEvent
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, Check, CheckResult
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult
from contexer.verification.runner import SignInError
from tests.fakes import ScriptedChatModel, submit
from tests.test_sign_in_retry import AUTH, PASSWORD, loads, project_behind_sign_in, runner

pytestmark = pytest.mark.anyio

HOME, MISSING = "old/home", "old/export"
MISSING_TITLE = "The export button downloads the list"
NOT_JUDGED = "could not be judged"


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)


def _earlier(project: Path) -> Contract:
    """A contract approved earlier: one check that holds, and one whose first step clicks a button that is not there."""
    made = Contract.model_validate(
        {
            "version": 1,
            "id": "old",
            "goal": "The home page has a heading and an export",
            "criteria": [
                {
                    "id": "home",
                    "description": "The home page shows its heading",
                    "verification_method": "interactive_test",
                    "check": {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Home"}}]},
                },
                {
                    "id": "export",
                    "description": MISSING_TITLE,
                    "verification_method": "interactive_test",
                    "check": {
                        "steps": [{"action": "click", "target": {"role": "button", "name": "Export"}}],
                        "expect": [{"kind": "visible", "target": {"text": "Exported"}}],
                    },
                },
            ],
        }
    ).approved_by("tester")
    ContractStore(project).save(made)
    return made


class _Run:
    def __init__(self, project: Path, turns: list[dict[str, str | None]], **settings: Any) -> None:
        self.agent = ScriptedAgent(turns)
        self.events: list[tuple[str, str]] = []
        self.details: list[RunEvent] = []
        self.controller = GraphController(
            project,
            self.agent,
            RunSettings(**{"max_repair_rounds": 2, "review": False, **settings}),
            runner=runner(),
            on_event=lambda kind, said: self.events.append((kind, said)),
            on_detail=self.details.append,
        )

    def said(self, words: str = "") -> list[str]:
        return [message for _kind, message in self.events if words in message]


def _saved(outcome: Any) -> dict[str, Any]:
    return json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))


# -- the baseline signs in as a replay does ---------------------------------------------------------------


async def test_a_baseline_whose_sign_in_fails_once_runs_on_the_second_try(tmp_path: Path) -> None:
    # Load 1 is the sign-in asked before anything is spent; load 2, the baseline's first, finds the button loading.
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: seen == 2")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}])
    outcome = await run.controller.run(contract, [_earlier(project)])

    saved = _saved(outcome)
    assert saved["baseline"]["ran"] is True, run.said()
    assert saved["baseline"]["passed"] == [HOME] and saved["baseline"]["failing"] == [MISSING]
    baseline = RunResult.model_validate_json((Path(outcome.run_dir) / "baseline" / "run-result.json").read_text(encoding="utf-8"))
    assert baseline.sign_in_tries == 2 and baseline.sign_in_failed == ""
    assert run.said("signed in on try 2")
    # As before: the check that was failing is named with its reason, is not counted and gets no repair.
    [warned] = run.said("already failing before this change")[:1]
    assert MISSING in warned
    assert not run.said("could not be replayed before the first turn")
    assert outcome.terminal == "succeeded", outcome.reason
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]
    assert outcome.stale == [MISSING] and outcome.not_judged == []
    assert PASSWORD not in " ".join(run.said())


# -- no baseline: an earlier check that fails is not judged ------------------------------------------------


async def test_with_no_baseline_a_failing_earlier_check_costs_no_repair_turn_and_is_named_as_not_judged(tmp_path: Path) -> None:
    # Load 1 signs in; loads 2 to 4 are the baseline's three tries, all on a button that is still loading.
    project, contract = project_behind_sign_in(tmp_path, f"lambda seen: 2 <= seen <= {1 + SIGN_IN_TRIES}")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}, {"notes.md": "three\n"}])
    outcome = await run.controller.run(contract, [_earlier(project)])

    # The message gives the reason the replay gave: a sign-in that failed is called that.
    [told] = run.said("could not be replayed before the first turn")
    assert "Could not sign in" in told and f"{SIGN_IN_TRIES} tries" in told
    assert "does not start" not in told and "counts against this change" not in told
    assert "not judged" in told
    saved = _saved(outcome)
    assert saved["baseline"]["ran"] is False and "Could not sign in" in saved["baseline"]["why"]
    assert saved["baseline"]["passed"] == [] and saved["baseline"]["failing"] == []
    assert loads(project) >= 1 + SIGN_IN_TRIES + 1

    # No repair turn: the goal's check passed, and nothing says the change broke the other one.
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]
    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.not_judged == [MISSING] and saved["not_judged"] == [MISSING]
    assert outcome.stale == [] and outcome.regressions == {}
    assert outcome.attempts[0].signatures == []

    # It is never called proven, and the run never reads as fully clean.
    final = outcome.final
    assert final is not None and final.decision.outcome == "pass"
    assert final.decision.not_judged == [MISSING] and final.decision.verified == 2
    assert final.decision.proven_count() == "2 of 3 checks"
    assert "1 not judged" in final.decision.headline()
    assert "Every check proven" not in outcome.reason and "Every other check proven" in outcome.reason
    assert NOT_JUDGED in outcome.reason and MISSING in outcome.reason and "Could not sign in" in outcome.reason

    verdict = [e.data for e in run.details if e.kind == "verdict"][-1]
    assert verdict["not_judged"] == 1 and verdict["others_failing"] == 0 and verdict["regressions"] == []
    out = io.StringIO()
    view = RunView(Console(record=True, width=200, force_terminal=False, color_system=None, file=out))
    for event in run.details:
        view.handle(event)
    shown = view.console.export_text()
    assert "1 earlier check not judged" in shown and "broke" not in shown and "earlier checks still pass" not in shown

    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "Not judged" in report and MISSING_TITLE in report and "Could not sign in" in report
    assert "counts against this change" not in report
    body = pull_request_body(outcome, contract)
    assert "### Not judged" in body and MISSING_TITLE in body and NOT_JUDGED in body
    assert "**All " not in body
    kept = (Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8") + report + body
    assert PASSWORD not in kept and PASSWORD not in " ".join(run.said()) and PASSWORD not in outcome.reason


# -- the gate ---------------------------------------------------------------------------------------------


def _checked(contract_id: str, results: dict[str, bool]) -> ContractOutcome:
    rows = [
        CriterionResult(criterion_id=cid, description=cid, passed=passed, method="assertion", check_result=CheckResult(criterion_id=cid, passed=passed))
        for cid, passed in results.items()
    ]
    made = Contract(id=contract_id, goal="g", criteria=[AcceptanceCriterion(id=cid, description="d") for cid in results])
    return ContractOutcome(contract=made.approved_by("tester"), verification=VerificationResult(passed=all(results.values()), criteria_results=rows))


def _result(outcomes: list[ContractOutcome], **how: Any) -> RunResult:
    return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decide(outcomes, **how))


def test_the_gate_leaves_out_a_check_nothing_can_judge_and_never_counts_it_as_proven() -> None:
    outcomes = [_checked("new", {"a": True}), _checked("old", {"b": False, "c": True})]
    decision = decide(outcomes, unjudged={"old/b", "old/c"})

    assert decision.outcome == "pass" and decision.not_judged == ["old/b"] and decision.stale == []
    assert (decision.verified, decision.refuted, decision.total) == (2, 0, 3)  # the one that passed ran, and is proven
    assert decision.proven_count() == "2 of 3 checks" and "1 not judged" in decision.headline()
    assert NOT_JUDGED in decision.not_proven() and "old/b" in decision.not_proven()
    assert decision.reasons == []  # nothing to fix: what reads the reasons takes them for that
    assert decide(outcomes).outcome == "fail"  # `contexer verify` and the merge gate name no such check: as before


def test_the_goals_own_failing_check_still_fails_beside_a_check_that_is_not_judged() -> None:
    outcomes = [_checked("new", {"a": False}), _checked("old", {"b": False})]
    decision = decide(outcomes, unjudged={"old/b"})
    assert decision.outcome == "fail" and decision.refuted == 1 and decision.not_judged == ["old/b"]

    result = _result(outcomes, unjudged={"old/b"})
    # Not in the score, not held against an attempt, no signature, not in what a coding agent or the Diagnoser is shown.
    assert score(result, "new") == 0
    assert not_passed(result, {"new/a", "old/b"}) == {"new/a"}
    assert {sig_label(s) for s in signatures(result)} == {"new/a"}
    assert "old/b" not in failure_report(result) and "new/a" in failure_report(result)
    assert facts._others_failing(result, "new") == 0


def test_with_a_baseline_a_failing_earlier_check_is_charged_as_before() -> None:
    outcomes = [_checked("new", {"a": True}), _checked("old", {"b": False})]
    result = _result(outcomes)
    assert result.decision.outcome == "fail" and result.decision.not_judged == []
    assert score(result, "new") == 1 - 2 and {sig_label(s) for s in signatures(result)} == {"old/b"}


# -- the run view: what it says agrees with the state ------------------------------------------------------


def _line(**data: Any) -> str:
    console = Console(record=True, width=160, force_terminal=False, color_system=None, file=io.StringIO())
    view = RunView(console)
    view.handle(RunEvent("checks", "", {"contract_id": "c", "goal": "g", "checks": [{"id": "a", "description": "A"}], "earlier_checks": 3}))
    rows = [{"id": "a", "verdict": "verified", "evidence": ""}]
    view.handle(RunEvent("verdict", "Attempt 1", {"n": 1, "outcome": data.pop("outcome", "fail"), "checks": rows, **data}))
    return console.export_text()


def test_the_view_says_broke_only_of_a_check_the_state_holds_as_a_regression() -> None:
    both = _line(others_failing=3, regressions=[{"check": "old/b", "attempt": 1}])
    assert "1 earlier check broke" in both and "3 earlier checks broke" not in both
    assert "2 earlier checks fail (not seen to pass before the run)" in both
    none = _line(others_failing=1, regressions=[])
    assert "broke" not in none and "1 earlier check fails (not seen to pass before the run)" in none
    # An event of an older run has no list to compare with: it reads as it did.
    assert "2 earlier checks broke" in _line(others_failing=2)


def test_the_view_names_the_checks_that_were_not_judged_on_a_run_that_passes() -> None:
    text = _line(outcome="pass", others_failing=0, regressions=[], not_judged=2)
    assert "2 earlier checks not judged" in text and "broke" not in text and "earlier checks still pass" not in text


# -- what Triage and the Diagnoser are told -----------------------------------------------------------------


def _situation(**given: Any) -> Situation:
    attempt = AttemptView(n=1, outcome="fail", refuted=2, failing=["new/a", "old/b"])
    return Situation(attempts=[attempt], rounds_left=2, findings="new/a failed", **given)


def test_triage_is_told_whose_checks_fail_whether_a_baseline_ran_and_what_the_change_touched() -> None:
    plain = triage_task(_situation())
    told = triage_task(_situation(goal_contract="new", baseline_ran=True, regressions=["old/b"], changed_files=["src/list.ts", "src/row.ts"]))

    assert "`new`" in told and "earlier" in told
    assert "replayed before the first turn" in told and "old/b" in told[told.index("## What is known") :]
    assert "src/list.ts, src/row.ts" in told
    assert len(told) - len(plain) < 700  # a few lines, not a second report

    none = triage_task(_situation(goal_contract="new", baseline_ran=False, not_judged=["old/c"], changed_files=[f"src/f{i}.ts" for i in range(40)]))
    assert "could not be replayed before the first turn" in none and "old/c" in none and "not judged" in none
    assert "src/f0.ts" in none and "src/f39.ts" not in none and "more" in none  # the list is cut
    assert len(none) - len(plain) < 900
    assert "## What is known" not in plain  # nothing is said that code does not know


CLICK = Check.model_validate({"steps": [{"action": "click", "target": {"role": "button", "name": "Export"}}], "expect": [{"kind": "no_errors"}]})


async def _diagnoser_task(tmp_path: Path, failures: list[Failure], **given: Any) -> str:
    model = ScriptedChatModel(submit())
    await diagnose(failures, model, tmp_path, intent="The list can be hidden", run_dir=tmp_path / "run", **given)
    return str(model.seen[0][1].content)


async def test_the_diagnoser_is_told_whose_check_failed_whether_a_baseline_ran_and_what_the_change_touched(tmp_path: Path) -> None:
    failed = CheckResult(criterion_id="x", passed=False)
    own = Failure(title="The list hides", check=CLICK, result=failed, label="new/a")
    old = Failure(title="The export works", check=CLICK, result=failed, label="old/b", earlier=True)
    plain = await _diagnoser_task(tmp_path, [own, old])
    told = await _diagnoser_task(tmp_path, [own, old], baseline_ran=True, changed_files=["src/list.ts"])

    assert "earlier contract" in told and "not seen to pass before the first turn" in told
    known = told[told.index("## What is known of the change") :]
    assert "replayed before the first turn" in known and "src/list.ts" in known
    assert len(told) - len(plain) < 600

    broken = old.model_copy(update={"broken_in": 1})
    regression = await _diagnoser_task(tmp_path, [broken], baseline_ran=True)
    assert "passed before the change" in regression and "not seen to pass" not in regression

    none = await _diagnoser_task(tmp_path, [own], baseline_ran=False, not_judged=["old/b"])
    assert "could not be replayed before the first turn" in none and "old/b" in none and "not yours to explain" in none


# -- one thing judges such a check: a replay of this run where it passed ------------------------------------


class _Kept:
    """What ``facts._unjudged`` reads of a run: its contracts and the results of its attempts."""

    def __init__(self, results: dict[int, RunResult]) -> None:
        self.contract = Contract(id="new", goal="g", criteria=[AcceptanceCriterion(id="a", description="d")])
        self.others = [Contract(id="old", goal="g", criteria=[AcceptanceCriterion(id=cid, description="d") for cid in ("b", "c")])]
        self.unbuilt: list[Contract] = []
        self.results = results

    def result(self, n: int | None) -> RunResult | None:
        return self.results.get(n) if n is not None else None


def test_an_earlier_check_that_passed_after_an_attempt_of_this_run_is_judged_from_then_on() -> None:
    first = _result([_checked("new", {"a": False}), _checked("old", {"b": True, "c": False})])
    kept: Any = _Kept({1: first})
    no_baseline: Any = {"baseline": {"ran": False, "passed": [], "failing": [], "why": "x"}, "n": 2}

    assert facts._unjudged(kept, {**no_baseline, "n": 1}) == {"old/b", "old/c"}
    # Attempt 1 showed old/b passing, in a browser: an attempt after it that fails old/b broke it, and is charged.
    assert facts._unjudged(kept, no_baseline) == {"old/c"}
    assert facts._unjudged(kept, no_baseline, 1) == {"old/b", "old/c"}  # deciding attempt 1 again: nothing came before it
    second = [_checked("new", {"a": True}), _checked("old", {"b": False, "c": False})]
    decision = decide(second, unjudged=facts._unjudged(kept, no_baseline))
    assert decision.outcome == "fail" and decision.not_judged == ["old/c"] and decision.refuted == 1
    # With a baseline, or with no earlier contract at all, nothing is set aside this way.
    assert facts._unjudged(kept, {"baseline": {"ran": True, "passed": ["old/b"], "failing": []}, "n": 2}) == set()
    assert facts._unjudged(kept, {"n": 2}) == set()


# -- the first try's limits ----------------------------------------------------------------------------------


async def test_a_session_gives_the_first_sign_in_try_the_scale_it_is_told_and_one_by_default(tmp_path: Path) -> None:
    project, _contract = project_behind_sign_in(tmp_path, "lambda seen: False")

    async def tried(scale: float | None) -> list[float]:
        session = VerificationSession(project, RunDir.create(project), auth=AUTH)
        scales: list[float] = []

        async def never(*_args: Any, timeout_scale: float = 1.0, **_kwargs: Any) -> dict[str, Any]:
            scales.append(timeout_scale)
            raise SignInError("step 3")

        session.verifier.runner.sign_in = never  # type: ignore[method-assign]
        session.sign_in_tries = 2
        if scale is not None:
            session.sign_in_scale = scale
        assert await session.signed_in_state(SimpleNamespace(url="http://127.0.0.1:9", kind="external")) is None  # type: ignore[arg-type]
        return scales

    assert await tried(None) == [1.0, session_module.SIGN_IN_RETRY_SCALE]  # as before #304
    assert await tried(DEV_SERVER_TIMEOUT_SCALE) == [DEV_SERVER_TIMEOUT_SCALE, DEV_SERVER_TIMEOUT_SCALE]
