"""The draft suite: can drafted checks be used as they are, before the feature exists? (#352)

A draft is made on the app before the feature and replayed, unedited, on the correct app after it. The suite
has to be able to give a bad score, so most of these tests are about the scoring: what a failing check is put
down to, when a draft counts as usable, and what is not scored at all. They start no browser. The last group
does: recorded drafts through the path `contexer contract draft` takes, on the fixture apps.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.appserver import AppStartError
from contexer.bench import draft as suite
from contexer.bench import draft_score as scoring
from contexer.bench.draft import CONTRACT_DRAFT, RUN, RecordedModel, load_cases, run_draft_bench
from contexer.bench.draft_score import (
    ALREADY_TRUE,
    COULD_NOT_RUN,
    NO_CHECK,
    NO_ELEMENT,
    NOT_MET,
    ONLY_WITH_THE_FEATURE,
    SEVERAL,
    BugRun,
    CheckScore,
    DraftBenchReport,
    DraftRun,
    not_usable,
    results_markdown,
    score_checks,
    why_not,
)
from contexer.bench.runner import FixtureApp, Workspace
from contexer.bench.stats import Rate
from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import Contract
from contexer.gate.grounding import Grounding
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion
from contexer.workflow.criteria import RUNTIME_CRITERION_ID, parse_check
from contexer.workflow.inspector import RepositoryInspector
from tests.fakes import AgentScript, submit

pytestmark = pytest.mark.anyio

BENCH = Path(__file__).resolve().parents[1] / "bench"
FIXTURES, CASES = BENCH / "fixtures", BENCH / "draft"


# -- what a failing check is put down to ------------------------------------------------------------


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": steps or [], "expect": list(expect)})


def _saw(check: Check, *actual: str | None, **fields: Any) -> CheckResult:
    """A failed replay of ``check``: what each expectation saw, None for one that held."""
    outcomes = [
        ExpectationOutcome(description=e.describe(), passed=seen is None, actual=seen or "ok") for e, seen in zip(check.expect, actual, strict=True)
    ]
    return CheckResult(criterion_id="c", passed=False, outcomes=outcomes, **fields)


VISIBLE = {"kind": "visible", "target": {"text": "Buy milk"}}
ONCE = {"kind": "count", "target": {"text": "Buy milk"}, "min": 1, "max": 1}
EACH = {"kind": "count", "target": {"role": "button", "name": "Unstar"}, "within": {"role": "listitem"}, "min": 1}


@pytest.mark.parametrize(
    ("expect", "actual", "label"),
    [
        (VISIBLE, "<no matching element>", NO_ELEMENT),
        (VISIBLE, '<no matching element>: only a button "Unsave A" contains that name', NO_ELEMENT),
        (EACH, "<no matching element> to count in", NO_ELEMENT),
        (ONCE, "0 matching", NO_ELEMENT),  # a count finds an invented test id zero times: the page has no such thing
        (ONCE, "2 matching", SEVERAL),  # one item shown in two lists
        ({**ONCE, "max": 3}, "4 matching", NOT_MET),  # a wrong number, not a name that means two things
        ({"kind": "count", "target": {"text": "Buy milk"}, "max": 0}, "1 matching", NOT_MET),  # still there
        (VISIBLE, 'listitem "Buy milk" matched 2 elements on the page; "within" has to name one', SEVERAL),
        (EACH, 'item 2 of 3 has 0 ("Walk the dog × Star")', NOT_MET),  # a change expected in every row
        (VISIBLE, "present but not visible", NOT_MET),
    ],
)
def test_a_failed_expectation_is_put_down_to_what_the_replay_saw(expect: dict[str, Any], actual: str, label: str) -> None:
    check = _check(expect)
    found, why = why_not(check, _saw(check, actual))
    assert found == label
    assert actual in why and check.expect[0].describe() in why  # the reason is the browser's evidence, not a guess


def test_a_failed_step_is_put_down_to_its_target() -> None:
    check = _check(VISIBLE)
    missing = CheckResult(criterion_id="c", passed=False, failed_step="step 1 'click [data-testid=\"row-2\"]' (Timeout)", missing_target='[data-testid="row-2"]')
    assert why_not(check, missing)[0] == NO_ELEMENT

    said = "step 3 'click button \"Unstar\" in listitem \"Buy milk\"' (listitem \"Buy milk\" matched 2 elements on the page; \"within\" has to name one)"
    label, why = why_not(check, CheckResult(criterion_id="c", passed=False, failed_step=said))
    assert label == SEVERAL and "matched 2 elements" in why

    # The app took too long, or the reset failed: nothing about the check is known.
    assert why_not(check, CheckResult(criterion_id="c", passed=False, failed_step="navigation to http://x (Timeout)"))[0] == COULD_NOT_RUN
    limited = CheckResult(criterion_id="c", passed=False, rate_limited=["GET /api"], outcomes=[ExpectationOutcome(description="x", passed=False)])
    assert why_not(check, limited)[0] == COULD_NOT_RUN


def test_a_step_that_was_there_and_did_nothing_is_an_expectation_not_met() -> None:
    check = _check(ONCE, steps=[{"action": "click", "target": {"role": "button", "name": "Star"}}])
    did_nothing = ExpectationOutcome(description="step 1 'click button \"Star\"' takes effect", passed=False, actual="the button is disabled")
    assert why_not(check, CheckResult(criterion_id="c", passed=False, outcomes=[did_nothing]))[0] == NOT_MET


def test_an_expectation_that_failed_after_a_step_took_the_first_of_several_says_both() -> None:
    check = _check(VISIBLE)
    guessed = 'the step on button "Star" matched 2 elements on the page; the first was used'
    label, why = why_not(check, _saw(check, "present but not visible", ambiguous=[guessed]))
    assert label == SEVERAL and guessed in why and "present but not visible" in why


def test_the_first_thing_that_failed_is_the_reason() -> None:
    check = _check(VISIBLE, ONCE)
    assert why_not(check, _saw(check, None, "2 matching"))[0] == SEVERAL
    assert why_not(check, _saw(check, "<no matching element>", "2 matching"))[0] == NO_ELEMENT


# -- what a draft is worth ----------------------------------------------------------------------------


def _criterion(cid: str, runs: bool = True) -> AcceptanceCriterion:
    return AcceptanceCriterion(id=cid, description=cid, verification_method="interactive_test", check=_check(VISIBLE) if runs else None)


def _contract(*criteria: AcceptanceCriterion, source: str = "llm") -> Contract:
    return Contract(id="g", goal="g", summary="", criteria=list(criteria), source=source)  # type: ignore[arg-type]


def _results(**passed: bool) -> dict[str, CheckResult]:
    check = _check(VISIBLE)
    return {
        cid.replace("_", "-"): CheckResult(criterion_id=cid, passed=True) if ok else _saw(check, "<no matching element>") for cid, ok in passed.items()
    }


SMOKE = AcceptanceCriterion(
    id=RUNTIME_CRITERION_ID, description="loads", verification_method="console_check", check=_check({"kind": "no_errors"})
)


def test_each_check_gets_one_label_from_the_two_replays() -> None:
    contract = _contract(_criterion("new"), _criterion("old"), _criterion("wrong"), _criterion("judged", runs=False))
    checks = score_checks(contract, _results(new=False, old=True, wrong=False), _results(new=True, old=True, wrong=False))
    assert {c.id: c.label for c in checks} == {"new": ONLY_WITH_THE_FEATURE, "old": ALREADY_TRUE, "wrong": NO_ELEMENT, "judged": NO_CHECK}
    assert [c.id for c in checks if c.why] == ["wrong"]


def test_a_draft_is_usable_when_every_check_passes_and_one_of_them_needs_the_feature() -> None:
    good = _contract(_criterion("new"), _criterion("old"))
    assert not_usable(good, score_checks(good, _results(new=False, old=True), _results(new=True, old=True))) == ""


def test_a_draft_with_one_failing_check_is_not_usable() -> None:
    contract = _contract(_criterion("new"), _criterion("wrong"))
    why = not_usable(contract, score_checks(contract, _results(new=False, wrong=False), _results(new=True, wrong=False)))
    assert "1 of 2 checks" in why and "wrong" in why


def test_a_draft_that_passes_before_the_feature_proves_nothing_and_is_not_usable() -> None:
    """The score a draft of checks that hold whatever is built must not get."""
    contract = _contract(_criterion("old"), SMOKE)
    held = _results(old=True) | {RUNTIME_CRITERION_ID: CheckResult(criterion_id=RUNTIME_CRITERION_ID, passed=True)}
    assert "already" in not_usable(contract, score_checks(contract, held, held))


def test_a_draft_of_fixed_rules_or_with_no_check_that_runs_is_not_usable() -> None:
    rules = _contract(_criterion("new"), source="rules")
    assert "fixed rules" in not_usable(rules, score_checks(rules, _results(new=False), _results(new=True)))
    judged = _contract(_criterion("judged", runs=False))
    assert not_usable(judged, score_checks(judged, {}, {})) != ""


def _run(case: str = "a", *labels: str, usable: bool = False, **fields: Any) -> DraftRun:
    passing = (ONLY_WITH_THE_FEATURE, ALREADY_TRUE)
    checks = [
        CheckScore(id=f"c{i}", description="", label=label, before=label == ALREADY_TRUE, after=label in passing)  # type: ignore[arg-type]
        for i, label in enumerate(labels)
    ]
    return DraftRun(case=case, checks=checks, usable=usable, **fields)


def _live(*runs: DraftRun, **fields: Any) -> DraftBenchReport:
    return DraftBenchReport(started_at="2026-12-24T00:00:00Z", drafter=CONTRACT_DRAFT, cases=sorted({r.case for r in runs}), runs=list(runs), **fields)


def test_the_rates_count_checks_drafts_and_bugs() -> None:
    caught, missed = BugRun(bug="x", verdict="caught"), BugRun(bug="y", verdict="missed")
    report = _live(
        _run("a", ONLY_WITH_THE_FEATURE, ONLY_WITH_THE_FEATURE, ALREADY_TRUE, usable=True, seeded=2, bugs=[caught, missed]),
        _run("b", ONLY_WITH_THE_FEATURE, NO_ELEMENT, SEVERAL, NO_CHECK, seeded=2),
    )
    assert report.rates() == {
        scoring.PASS: Rate(4, 6),  # a criterion no browser runs is no check
        scoring.NEEDS_FEATURE: Rate(3, 6),
        scoring.ALREADY: Rate(1, 6),
        scoring.USABLE: Rate(1, 2),
        scoring.CAUGHT: Rate(1, 2),
        scoring.CAUGHT_OF_ALL: Rate(1, 4),  # the unusable draft catches none of its two
    }


def test_the_check_code_adds_is_left_out_of_the_rates_of_checks() -> None:
    """`crit-runtime` is added by code to a draft without one. It passes on every app: counted, it would flatter the drafter."""
    contract = _contract(_criterion("wrong"), SMOKE)
    held = {RUNTIME_CRITERION_ID: CheckResult(criterion_id=RUNTIME_CRITERION_ID, passed=True)}
    checks = score_checks(contract, _results(wrong=False) | held, _results(wrong=False) | held)
    assert _live(DraftRun(case="a", checks=checks)).rates()[scoring.PASS] == Rate(0, 1)


def test_a_run_that_was_not_scored_is_in_no_rate() -> None:
    report = _live(_run("a", ONLY_WITH_THE_FEATURE, usable=True), DraftRun(case="b", error="the model did not answer: 429", seeded=2))
    assert report.rates()[scoring.USABLE] == Rate(1, 1) and report.rates()[scoring.CAUGHT_OF_ALL] == Rate(0, 0)
    page = results_markdown(report)
    assert "not scored" in page and "429" in page and "2026-12-24" in page


def test_the_page_says_what_each_failing_check_failed_on() -> None:
    run = _run("a", ONLY_WITH_THE_FEATURE)
    run.checks.append(CheckScore(id="rows", description="Rows", label=NO_ELEMENT, before=False, after=False, why='[data-testid="row"]: 0 matching'))
    page = results_markdown(_live(run, model="some-model"))
    assert "`rows`" in page and "no element" in page and "0 matching" in page and "some-model" in page
    assert "contexer contract draft" in page  # which command's drafts these are


def test_reports_of_other_cases_or_another_drafter_are_not_compared() -> None:
    first = _live(_run("a", ONLY_WITH_THE_FEATURE))
    assert first.unlike(_live(_run("a", NO_ELEMENT))) == ""
    assert "cases" in first.unlike(_live(_run("b", NO_ELEMENT)))
    assert "recorded" in first.unlike(_live(_run("a", NO_ELEMENT), recorded=True))
    other = _live(_run("a", NO_ELEMENT))
    other.drafter = RUN
    assert RUN in first.unlike(other)


# -- the cases on disk --------------------------------------------------------------------------------


def _names(case: suite.DraftCase) -> list[str]:
    return re.findall(r'"([^"]+)"', case.goal)


def test_there_are_at_least_four_cases_and_each_can_be_run() -> None:
    cases = load_cases(CASES, FIXTURES)
    assert len(cases) >= 4
    for case in cases:
        assert case.shape and case.after.is_dir(), case.name
        assert case.reference.name == "good" and case.reference.usable, case.name
        assert case.bugs, f"{case.name} has no seeded bug: nothing would say what a usable draft catches"


def test_every_goal_quotes_what_is_new_and_the_app_does_not_have_it_yet() -> None:
    """A fair guess is not counted as wrong: the name of a new control is in the goal, and it is new."""
    for case in load_cases(CASES, FIXTURES):
        assert _names(case), case.name
        with Workspace(case.app) as workspace:
            work = workspace.materialise(*case.before)
            source = "\n".join(p.read_text(encoding="utf-8") for p in work.rglob("*") if p.suffix in (".html", ".js", ".jsx"))
        for name in _names(case):
            assert f'"{name}"' not in source and f">{name}<" not in source, f"{case.name}: the app already has {name!r}"


def test_every_recorded_draft_is_whole_and_says_what_it_should_score() -> None:
    faults: set[str] = set()
    for case in load_cases(CASES, FIXTURES):
        bugs = {bug.name for bug in case.bugs}
        for draft in case.drafts:
            criteria = draft.reply["acceptance_criteria"]
            assert {c["id"] for c in criteria} == set(draft.checks), f"{case.name}/{draft.name}"
            for criterion in criteria:
                assert parse_check(criterion["id"], criterion["check"]) is not None, f"{case.name}/{draft.name}/{criterion['id']}"
            assert set(draft.caught) <= bugs and (draft.usable or not draft.caught), f"{case.name}/{draft.name}"
            faults |= set(draft.checks.values())
        assert set(case.reference.caught) == bugs, f"{case.name}: the good draft must catch every seeded bug"
    # The scoring is only tested by drafts that score badly, in every way a check can.
    assert {ONLY_WITH_THE_FEATURE, ALREADY_TRUE, NO_ELEMENT, SEVERAL, NOT_MET} <= faults


def test_the_long_page_hides_its_section_from_what_a_drafter_is_given() -> None:
    """Seen live: the goal's section came after the first 4,000 characters of the outline, so every name was invented."""
    [case] = load_cases(CASES, FIXTURES, only=["members-team"])
    with Workspace(case.app) as workspace:
        work = workspace.materialise(*case.before)
        rows = re.findall(r'^  "(.+)",$', (work / "activity.js").read_text(encoding="utf-8"), re.MULTILINE)
        page = (work / "index.html").read_text(encoding="utf-8")
        assert (work / "contexer.toml").read_text(encoding="utf-8").count("[auth]") == 1  # behind a sign-in
        assert sum(len(row) for row in rows) > 4000
        assert page.index('id="activity"') < page.index('id="team"')
        assert case.section in (work / "team.js").read_text(encoding="utf-8")
        excerpt = RepositoryInspector().inspect(work).source_excerpt
        assert case.section not in excerpt  # the source a drafter is shown does not give it away either


def test_a_case_that_is_not_whole_is_refused_by_name(tmp_path: Path) -> None:
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "case.json").write_text('{"app": "todo", "goal": "g", "shape": "s"}', encoding="utf-8")
    with pytest.raises(ValueError, match="broken"):
        load_cases(tmp_path, FIXTURES)
    with pytest.raises(ValueError, match="nothing-like-it"):
        load_cases(CASES, FIXTURES, only=["nothing-like-it"])


def test_overlays_are_laid_in_order_and_the_next_variant_starts_clean(tmp_path: Path) -> None:
    for folder, text in (("app", "app"), ("before", "before"), ("after", "after")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "x.txt").write_text(text, encoding="utf-8")
    (tmp_path / "before" / "only-before.txt").write_text("", encoding="utf-8")
    with Workspace(FixtureApp(name="x", root=tmp_path, contracts=[])) as workspace:
        work = workspace.materialise(tmp_path / "before", tmp_path / "after")
        assert (work / "x.txt").read_text(encoding="utf-8") == "after" and (work / "only-before.txt").is_file()
        work = workspace.materialise()
        assert (work / "x.txt").read_text(encoding="utf-8") == "app" and not (work / "only-before.txt").exists()
        assert (workspace.materialise(None) / "x.txt").read_text(encoding="utf-8") == "app"  # as every other suite calls it


# -- the suite, with the app and the browser stood in for -----------------------------------------------


GOAL = 'Tasks get a "Star" button'
REPLY = {
    "summary": "s",
    "acceptance_criteria": [
        {"id": "new", "description": "Starring works", "check": {"expect": [VISIBLE, {"kind": "no_errors"}]}},
        {"id": "second", "description": "So does this", "check": {"expect": [ONCE]}},
    ],
}


def _write_case(root: Path) -> Path:
    """One case on the todo fixture whose files say what each variant is, for a replay that reads them."""
    case = root / "draft" / "starred"
    for folder, text in (("after", "after"), ("bugs/loses-task", "bug")):
        (case / folder).mkdir(parents=True)
        (case / folder / "variant.txt").write_text(text, encoding="utf-8")
    (case / "case.json").write_text(json.dumps({"app": "todo", "goal": GOAL, "shape": "a shape", "section": "Buy milk"}), encoding="utf-8")
    expect = {"usable": True, "checks": {"new": ONLY_WITH_THE_FEATURE, "second": ONLY_WITH_THE_FEATURE}, "caught": ["loses-task"]}
    (case / "drafts").mkdir()
    (case / "drafts" / "good.json").write_text(json.dumps({"what": "w", "expect": expect, "reply": REPLY}), encoding="utf-8")
    return root / "draft"


class _Stage:
    """Stands in for the app and the browser: ``passes`` says which checks hold on which variant."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, passes: dict[str, set[str]]) -> None:
        self.passes, self.replayed, self.goals = passes, [], []  # type: ignore[var-annotated]
        self.start_error = ""
        monkeypatch.setattr(suite, "replay", self.replay)
        monkeypatch.setattr(gate_cli, "draft_on_the_app", self.draft)

    async def replay(self, work: Path, contract: Contract) -> suite.Replayed:
        marker = work / "variant.txt"
        variant = marker.read_text(encoding="utf-8") if marker.is_file() else "before"
        self.replayed.append(variant)
        ids = [c.id for c in contract.criteria if c.check is not None]
        held = {cid: cid in self.passes.get(variant, set()) or cid == RUNTIME_CRITERION_ID for cid in ids}
        refuted = [cid for cid in ids if not held[cid]]
        results = {cid: CheckResult(criterion_id=cid, passed=True) if ok else _saw(_check(ONCE), "2 matching") for cid, ok in held.items()}
        return suite.Replayed(results, refuted, [])

    async def draft(self, project: Path, goal: str, analyzer: Any, contract_id: str, url: str | None = None, **_: Any) -> gate_cli.DraftedOnTheApp:
        self.goals.append(goal)
        if self.start_error:
            return gate_cli.DraftedOnTheApp(Contract(id="x", goal=goal, summary="", source="rules"), None, Grounding(), self.start_error)
        contract = Contract.from_analysis(await analyzer.analyze(goal), contract_id)
        return gate_cli.DraftedOnTheApp(contract, None, Grounding(ui_snapshot='- list "Tasks"', pages=("/",)))


GOOD = {"after": {"new", "second"}, "bug": {"second"}}


async def test_a_recorded_draft_that_scores_as_its_file_says_is_a_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stage = _Stage(monkeypatch, GOOD)
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES))
    [run] = report.runs
    assert run.usable and not run.mismatches and run.draft == "good"
    assert [(b.bug, b.verdict, b.by) for b in run.bugs] == [("loses-task", "caught", ["new"])]
    assert stage.goals == [GOAL] and stage.replayed == ["before", "after", "bug"]
    assert report.recorded and report.rates() == {scoring.AS_RECORDED: Rate(1, 1)}  # never a rate of the drafter


async def test_a_recorded_draft_that_scores_otherwise_is_named_with_what_differs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Were the scoring to let a bad draft through, this is what would say so."""
    _Stage(monkeypatch, {"after": {"new"}, "bug": set()})
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES))
    [run] = report.runs
    assert not run.usable and run.bugs == []  # an unusable draft is not put to the bugs
    said = " ".join(run.mismatches)
    assert "usable" in said and "second" in said and SEVERAL in said and "loses-task" in said
    assert report.rates() == {scoring.AS_RECORDED: Rate(0, 1)}


async def test_a_recorded_model_answers_once() -> None:
    model = RecordedModel(REPLY)
    assert json.loads((await model.generate("p")).text) == REPLY
    with pytest.raises(LookupError, match="recorded"):
        await model.generate("p")


async def test_a_live_draft_is_scored_and_what_it_used_is_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    stage = _Stage(monkeypatch, GOOD)
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES), model=fake_llm(json.dumps(REPLY), json.dumps(REPLY)), repeats=2)
    assert [(r.usable, r.calls, r.repeat, r.section) for r in report.runs] == [(True, 1, 0, scoring.NOT_IN_OUTLINE), (True, 1, 1, scoring.NOT_IN_OUTLINE)]
    assert not report.recorded and report.rates()[scoring.USABLE] == Rate(2, 2) and report.spend()["model calls"].total == 2
    assert stage.replayed[:2] == ["before", "after"]  # the case's own reference draft, before any model call
    assert report.runs[0].contract is not None  # the draft is kept: a bad score can be read


async def test_a_model_that_never_answered_is_not_scored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    """The fixed rules' checks would pass here. They are not the model's draft, and an outage is not a bad draft."""
    _Stage(monkeypatch, {"after": {"crit-text-1"}} | GOOD)
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES), model=fake_llm(RuntimeError("503 from the provider"), RuntimeError("503 from the provider")))
    [run] = report.runs
    assert "did not answer" in run.error and "503" in run.error and report.rates()[scoring.USABLE] == Rate(0, 0)


async def test_a_model_that_answered_with_nothing_usable_wrote_an_unusable_draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    _Stage(monkeypatch, {"after": {"new", "second", "crit-text-1"}})
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES), model=fake_llm("I cannot help.", "Sorry."))
    [run] = report.runs
    assert run.error == "" and not run.usable and "fixed rules" in run.why_not
    assert report.rates()[scoring.USABLE] == Rate(0, 1)
    assert report.rates()[scoring.PASS] == Rate(0, 0)  # checks no model wrote are not counted as the model's


async def test_a_case_whose_reference_draft_fails_is_broken_and_costs_no_model_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    _Stage(monkeypatch, {"after": {"new"}})
    model = fake_llm(json.dumps(REPLY))
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES), model=model)
    assert "reference draft" in report.runs[0].error and model.prompts == [] and report.rates()[scoring.USABLE] == Rate(0, 0)


async def test_an_app_that_does_not_start_is_not_scored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    stage = _Stage(monkeypatch, GOOD)
    stage.start_error = "npm install failed"
    report = await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES), model=fake_llm(json.dumps(REPLY)))
    assert "npm install failed" in report.runs[0].error

    async def no_app(_work: Path, _contract: Contract) -> suite.Replayed:
        raise AppStartError("port in use")

    monkeypatch.setattr(suite, "replay", no_app)
    report = await run_draft_bench(load_cases(_write_case(tmp_path / "again"), FIXTURES))
    assert "port in use" in report.runs[0].error and report.runs[0].mismatches == []


async def test_a_check_the_app_refused_before_the_feature_is_not_said_to_need_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 429 on the app before is a failed check too. Counted, an overloaded app would make a draft look good."""
    stage = _Stage(monkeypatch, GOOD)

    async def limited(work: Path, contract: Contract) -> suite.Replayed:
        done = await stage.replay(work, contract)
        if stage.replayed[-1] == "before":
            done.results["new"] = CheckResult(criterion_id="new", passed=False, rate_limited=["GET /api"])
        return done

    monkeypatch.setattr(suite, "replay", limited)
    [run] = (await run_draft_bench(load_cases(_write_case(tmp_path), FIXTURES))).runs
    assert "before the feature" in run.error and not run.usable and run.checks == []


# -- the command ------------------------------------------------------------------------------------------


def _said(output: str) -> str:
    return " ".join(output.split())


def _bench_root(tmp_path: Path) -> Path:
    """A bench folder like the repository's, with one case, so a whole run of it is the whole suite."""
    root = tmp_path / "bench"
    (root / "fixtures" / "todo").mkdir(parents=True)
    (root / "fixtures" / "todo" / "app").mkdir()
    (root / "fixtures" / "todo" / "app" / "index.html").write_text("<h1>Todo</h1>", encoding="utf-8")
    (root / "RESULTS.md").write_text("# Results\n", encoding="utf-8")
    _write_case(root)
    return root


def _bench(root: Path, *args: str) -> Any:
    return CliRunner().invoke(cli, ["bench", "--suite", "draft", "--fixtures", str(root / "fixtures"), *args], env={"COLUMNS": "250"})


def test_the_recorded_suite_needs_no_model_and_says_it_measures_no_drafter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: pytest.fail("a recorded run looked for a model"))
    root = _bench_root(tmp_path)
    result = _bench(root, "--out", str(tmp_path / "out.json"))
    assert result.exit_code == 0, result.output
    said = _said(result.output)
    assert "starred" in said and "not a measure of" in said and scoring.AS_RECORDED in said and scoring.USABLE not in said
    assert json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["suite"] == "draft"
    assert not (root / "draft-results").exists()  # nothing was measured, so nothing is published


def test_the_recorded_suite_fails_when_a_draft_scores_otherwise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _Stage(monkeypatch, {"after": {"new"}})
    result = _bench(_bench_root(tmp_path))
    assert result.exit_code == 1 and "second" in result.output


def test_a_live_run_of_every_case_writes_a_dated_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    monkeypatch.chdir(tmp_path)
    _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(json.dumps(REPLY)))
    root = _bench_root(tmp_path)
    out = tmp_path / "live.json"
    result = _bench(root, "--live", "--out", str(out))
    assert result.exit_code == 0, result.output
    page = (root / "draft-results" / "contract-draft.md").read_text(encoding="utf-8")
    assert re.search(r"20\d\d-\d\d-\d\d", page) and "fake-model" in page and "95% interval" in page
    assert scoring.USABLE in _said(result.output)

    again = _bench(root, "--compare", str(out), "--compare", str(out))
    assert again.exit_code == 0 and "cannot be told apart" in _said(again.output)

    (root / "draft-results" / "contract-draft.md").unlink()
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(json.dumps(REPLY)))
    assert _bench(root, "--live", "--case", "starred").exit_code == 0
    assert not (root / "draft-results" / "contract-draft.md").exists()  # a part of the suite is not the published result


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["--drafter", "somebody"], "contract-draft"),
        (["--drafter", "run"], "--live"),  # nothing is recorded for the Intent agent
        (["--app", "todo"], "--case"),
        (["--sample", "2"], "--case"),
        (["--case", "nothing-like-it"], "starred"),
    ],
)
def test_the_command_refuses_what_the_suite_does_not_take(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], said: str) -> None:
    stage = _Stage(monkeypatch, GOOD)
    result = _bench(_bench_root(tmp_path), *args)
    assert result.exit_code == 2 and said in _said(result.output) and stage.replayed == []


@pytest.mark.parametrize("drafter", [CONTRACT_DRAFT, RUN])
def test_a_live_run_without_a_model_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drafter: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    result = _bench(_bench_root(tmp_path), "--live", "--drafter", drafter)
    assert result.exit_code == 2 and "needs a model" in _said(result.output)


def test_drafter_belongs_to_the_draft_suite() -> None:
    result = CliRunner().invoke(cli, ["bench", "--suite", "gate", "--drafter", "run"], env={"COLUMNS": "250"})
    assert result.exit_code == 2 and "--suite draft" in _said(result.output)


def test_contract_draft_and_the_suite_draft_with_the_same_function(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    """The number is about the command a user runs. Were `contract draft` to stop calling it, this says so."""
    stage = _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(json.dumps(REPLY)))
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(tmp_path), "--id", "starred"])
    assert result.exit_code == 0, result.output
    assert stage.goals == [GOAL]


# -- in a browser -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["todo-starred", "members-team"])
async def test_the_drafts_with_the_live_faults_score_as_their_files_say(name: str) -> None:
    """One item in two lists, a change expected in every row, an invented test id: each is unusable, for its reason."""
    [case] = load_cases(CASES, FIXTURES, only=[name])
    report = await run_draft_bench([case])
    assert [(r.draft, r.error, r.mismatches) for r in report.runs] == [(d.name, "", []) for d in case.drafts]
    assert {r.draft for r in report.runs if r.usable} == {"good"}
    if name == "members-team":
        assert {r.section for r in report.runs} == {scoring.NOT_IN_OUTLINE}


async def test_the_run_drafter_is_the_intent_agent_of_contexer_run() -> None:
    """The checks come out of `contexer run`'s own graph, at the question whether to approve them. Nothing is built."""
    [case] = load_cases(CASES, FIXTURES, only=["todo-starred"])
    checks = [{"id": c["id"], "description": c["description"], "check": c["check"]} for c in case.reference.reply["acceptance_criteria"]]
    model = AgentScript(intent=[submit(behaviours=["A task can be starred"], checks=checks)] * 3)
    report = await run_draft_bench([case], drafter=RUN, model=model)
    [run] = report.runs
    assert run.error == "" and run.usable, run.why_not
    assert run.calls >= 1 and {b.verdict for b in run.bugs} == {"caught"}
    assert set(model.seen) == {"intent"}  # no other agent, and no coding agent, was asked for anything
