"""The draft suite: can drafted checks be used as they are, before the feature exists? (#352)

The suite has to be able to give a bad score, and to give none when something was not measured, so most of these
tests are about the scoring. They start no browser. CI replays the recorded drafts of every case with
`contexer bench --suite draft`; here only the way through `contexer run` is tried in a browser.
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
    NEW_NAME,
    NO_ELEMENT,
    NO_TEXT,
    NOT_MET,
    ONLY_WITH_THE_FEATURE,
    SEVERAL,
    BugRun,
    CheckScore,
    DraftBenchReport,
    DraftRun,
    LeftOut,
    could_not_run,
    left_out,
    not_usable,
    own_ids,
    results_markdown,
    score_checks,
    why_not,
)
from contexer.bench.runner import Workspace
from contexer.bench.stats import Rate
from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import Contract
from contexer.contract.models import Unobservable
from contexer.gate.grounding import Grounding
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion
from contexer.workflow.criteria import RUNTIME_CRITERION_ID
from contexer.workflow.inspector import RepositoryInspector
from tests.fakes import AgentScript, submit

pytestmark = pytest.mark.anyio

BENCH = Path(__file__).resolve().parents[1] / "bench"
FIXTURES, CASES = BENCH / "fixtures", BENCH / "draft"
GOAL = 'Tasks get a "Star" button'


# -- what a failing check is put down to ------------------------------------------------------------


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": steps or [], "expect": list(expect)})


def _failed(**fields: Any) -> CheckResult:
    return CheckResult(criterion_id="c", passed=False, **fields)


def _saw(check: Check, *actual: str | None, **fields: Any) -> CheckResult:
    """A failed replay of ``check``: what each expectation saw, None for one that held."""
    seen = zip(check.expect, actual, strict=True)
    return _failed(outcomes=[ExpectationOutcome(description=e.describe(), passed=said is None, actual=said or "ok") for e, said in seen], **fields)


VISIBLE = {"kind": "visible", "target": {"text": "Buy milk"}}
MARK = {"kind": "visible", "target": {"test_id": "star-mark"}}
ONCE = {"kind": "count", "target": {"test_id": "star-mark"}, "min": 1, "max": 1}
EACH = {"kind": "count", "target": {"role": "button", "name": "Unstar"}, "within": {"role": "listitem"}, "min": 1}


@pytest.mark.parametrize(
    ("expect", "actual", "label"),
    [
        (VISIBLE, "<no matching element>", NO_TEXT),  # another wording or a wrong value: it cannot be told
        (MARK, "<no matching element>", NEW_NAME),
        (ONCE, "0 matching", NEW_NAME),
        (ONCE, "2 matching", SEVERAL),  # one item shown in two lists
        ({**ONCE, "max": 3}, "4 matching", NOT_MET),  # a wrong number, not a name that means two things
        ({"kind": "count", "target": {"text": "Buy milk"}, "max": 0}, "1 matching", NOT_MET),
        (MARK, 'listitem "Buy milk" matched 2 elements on the page; "within" has to name one', SEVERAL),
        (EACH, 'item 2 of 3 has 0 ("Walk the dog × Star")', NOT_MET),  # a change expected in every row
        (VISIBLE, "present but not visible", NOT_MET),
    ],
)
def test_a_failed_expectation_is_put_down_to_what_the_replay_saw(expect: dict[str, Any], actual: str, label: str) -> None:
    check = _check(expect)
    found, why = why_not(check, _saw(check, actual), _failed(), GOAL)
    assert found == label
    assert actual in why and check.expect[0].describe() in why  # the reason is the browser's evidence, not a guess


@pytest.mark.parametrize(
    ("target", "near", "before", "label"),
    [
        # Nothing on the page is called that and the goal does not say it: the coding agent is told the name.
        ({"test_id": "remove-2"}, 'no [data-testid="remove-2"] on the page; closest: a button named "Remove"', False, NEW_NAME),
        ({"role": "button", "name": "Mark"}, "", False, NEW_NAME),
        # The goal names it, so the app that is right has it: the check looks for it in the wrong place.
        ({"role": "link", "name": "star"}, "", False, NO_ELEMENT),
        # The page has it as something else: this is an existing thing under an invented name.
        ({"role": "listitem", "name": "Grace Hopper"}, 'no listitem "Grace Hopper" on the page; closest: a div with text "Grace Hopper, Editor"', False, NO_ELEMENT),
        ({"test_id": "remove-2"}, "", True, NO_ELEMENT),  # it was there before the feature
    ],
)
def test_a_missing_target_is_a_new_name_only_when_nothing_says_it_exists(target: dict[str, Any], near: str, before: bool, label: str) -> None:
    check = _check(VISIBLE, steps=[{"action": "click", "target": target}])
    named = check.steps[0].target
    assert named is not None
    after = _failed(failed_step="step 1 'click it' (Timeout)", missing_target=named.describe(), near=near)
    assert why_not(check, after, CheckResult(criterion_id="c", passed=before), GOAL)[0] == label


def test_what_a_target_is_within_is_judged_when_that_is_what_is_missing() -> None:
    check = _check(VISIBLE, steps=[{"action": "click", "target": {"role": "button", "name": "Star", "within": {"test_id": "row-2"}}}])
    scope = check.steps[0].target.within  # type: ignore[union-attr]
    after = _failed(failed_step="step 1 'click' (not on the page)", missing_target=scope.describe())  # type: ignore[union-attr]
    assert why_not(check, after, _failed(), GOAL)[0] == NEW_NAME  # "Star" is in the goal, and was never looked for


def test_a_step_whose_target_was_there_is_the_checks_own_fault() -> None:
    check = _check(MARK, steps=[{"action": "click", "target": {"role": "button", "name": "Star"}}])
    several = "step 1 'click button \"Star\"' (listitem \"Buy milk\" matched 2 elements on the page; \"within\" has to name one)"
    assert why_not(check, _failed(failed_step=several), _failed(), GOAL)[0] == SEVERAL
    did_nothing = ExpectationOutcome(description="step 1 'click button \"Star\"' takes effect", passed=False, actual="the button is disabled")
    assert why_not(check, _failed(outcomes=[did_nothing]), _failed(), GOAL)[0] == NOT_MET
    guessed = 'the step on button "Star" matched 2 elements on the page; the first was used'
    label, why = why_not(check, _saw(check, "present but not visible", ambiguous=[guessed]), _failed(), GOAL)
    assert label == SEVERAL and guessed in why and "present but not visible" in why


def test_a_replay_that_never_got_to_the_check_says_nothing_about_it() -> None:
    for step in ("browser launch (no executable)", "navigation to http://x (Timeout)", "check execution (closed)", "the [app] reset (exit 1)"):
        assert could_not_run(_failed(failed_step=step)) == step
    assert "429" in could_not_run(_failed(rate_limited=["GET /api"]))
    # What the check itself asks for and does not get is its own fault, and is scored.
    for step in ("step 1 'click' (Timeout)", "secret(s) not set: TEST_X", "sign-in (this check needs a signed-in user)", 'the starting data "x" (none)'):
        assert could_not_run(_failed(failed_step=step)) == ""


# -- what a draft is worth ----------------------------------------------------------------------------


def _criterion(cid: str, runs: bool = True, description: str = "") -> AcceptanceCriterion:
    # A check of its own: two criteria with one check are taken for checks that observe nothing.
    check = _check({"kind": "visible", "target": {"text": f"Buy {cid}"}}) if runs else None
    return AcceptanceCriterion(id=cid, description=description or cid, verification_method="interactive_test", check=check)


def _contract(*criteria: AcceptanceCriterion, **fields: Any) -> Contract:
    return Contract(id="g", goal=GOAL, summary="", criteria=list(criteria), source="llm").model_copy(update=fields)


def _results(**passed: bool) -> dict[str, CheckResult]:
    check = _check(VISIBLE)
    return {cid: CheckResult(criterion_id=cid, passed=True) if ok else _saw(check, "present but not visible") for cid, ok in passed.items()}


SMOKE = AcceptanceCriterion(id=RUNTIME_CRITERION_ID, description="loads", verification_method="console_check", check=_check({"kind": "no_errors"}))
HELD = {RUNTIME_CRITERION_ID: CheckResult(criterion_id=RUNTIME_CRITERION_ID, passed=True)}


def _worth(contract: Contract, before: dict[str, CheckResult], after: dict[str, CheckResult]) -> str:
    return not_usable(contract, score_checks(contract, before, after))


def test_a_draft_is_usable_when_every_check_passes_and_one_of_them_needs_the_feature() -> None:
    two = _contract(_criterion("new"), _criterion("old"))
    assert _worth(two, _results(new=False, old=True), _results(new=True, old=True)) == ""
    failing = _worth(two, _results(new=False, old=True), _results(new=True, old=False))
    assert "1 of 2 checks" in failing and "old" in failing
    # The score a draft of checks that hold whatever is built must not get.
    assert "already" in _worth(_contract(_criterion("old"), SMOKE), _results(old=True) | HELD, _results(old=True) | HELD)
    assert "fixed rules" in _worth(_contract(_criterion("new"), source="rules"), _results(new=False), _results(new=True))
    assert _worth(_contract(_criterion("judged", runs=False)), {}, {}) != ""


def test_a_check_that_passed_only_the_second_time_or_by_a_guess_says_so() -> None:
    guessed = CheckResult(criterion_id="new", passed=True, flaky=True, ambiguous=["matched 2 elements; the first was used"])
    [row] = score_checks(_contract(_criterion("new")), _results(new=False), {"new": guessed})
    assert row.label == ONLY_WITH_THE_FEATURE and "replayed" in row.said() and "matched 2" in row.said()


def test_two_checks_with_one_id_each_get_their_own_result() -> None:
    contract = own_ids(_contract(_criterion("same"), _criterion("other"), _criterion("same", description="second")))
    assert [c.id for c in contract.criteria] == ["same", "other", "same-2"]


def test_what_the_model_wrote_and_is_no_check_of_its_own_is_listed_with_the_reason() -> None:
    written = [
        {"id": "kept", "description": "Kept", "check": {}},
        {"id": "kept", "description": "Twice", "check": {}},
        {"id": "refused", "description": "Refused", "check": {"expect": []}},
        {"id": "judged", "description": "Judged"},
        {"id": "hollow", "description": "Hollow", "check": {}},
        {"id": "gone", "description": "Gone", "check": {}},
    ]
    contract = _contract(
        _criterion("kept", description="Kept"),
        _criterion("kept", description="Twice"),
        _criterion("refused", runs=False, description="Refused"),
        _criterion("judged", runs=False, description="Judged"),
        SMOKE,
        unobservable=[Unobservable(description="Hollow")],
    )
    assert [(item.id, item.why) for item in left_out(written, contract)] == [
        ("kept-2", scoring.DOUBLE_ID),
        ("refused", scoring.REFUSED),
        ("judged", scoring.NOT_WRITTEN),
        ("hollow", scoring.SET_ASIDE),
        ("gone", scoring.DROPPED),
    ]


# -- the numbers -----------------------------------------------------------------------------------------


def _run(case: str = "a", *labels: str, usable: bool = False, **fields: Any) -> DraftRun:
    passing = (ONLY_WITH_THE_FEATURE, ALREADY_TRUE)
    checks = [CheckScore(id=f"c{i}", description="", label=label, before=label == ALREADY_TRUE, after=label in passing) for i, label in enumerate(labels)]  # type: ignore[arg-type]
    return DraftRun(case=case, checks=checks, usable=usable, **fields)


def _live(*runs: DraftRun, **fields: Any) -> DraftBenchReport:
    return DraftBenchReport(started_at="2026-12-24T09:15:00Z", drafter=CONTRACT_DRAFT, cases=sorted({r.case for r in runs}), runs=list(runs), **fields)


CAUGHT, MISSED, UNMEASURED = BugRun(bug="x", verdict="caught"), BugRun(bug="y", verdict="missed"), BugRun(bug="z", verdict="not measured", why="no port")


def test_only_drafts_have_rates_and_checks_are_counted() -> None:
    report = _live(
        _run("a", ONLY_WITH_THE_FEATURE, ALREADY_TRUE, usable=True, bugs=[CAUGHT]),
        _run("b", ONLY_WITH_THE_FEATURE, usable=True, bugs=[CAUGHT, MISSED]),
        _run("c", ONLY_WITH_THE_FEATURE, NEW_NAME, left_out=[LeftOut(id="x", description="", why=scoring.REFUSED)]),
        _run("d", NEW_NAME, SEVERAL),
    )
    assert report.rates() == {scoring.CATCHES_ALL: Rate(1, 4), scoring.USABLE: Rate(2, 4), scoring.COULD_BE_USED: Rate(3, 4)}
    counts = report.counts()
    assert counts["pass on this app"] == "4 of 7" and counts["could pass on an app built to these checks"] == "at most 6 of 7"
    assert counts["already true before"] == "1 of 7" and counts["seeded bugs caught by the usable drafts"] == "2 of 3"
    assert counts["written, and no check of its own"] == "1 (refused 1)"
    assert not any("%" in count for count in counts.values())  # the checks of one draft are not independent
    assert report.beside() == {"drafts not scored": "0 of 4", "checks per draft": "1.8 on average (2, 1, 2, 2)"}


def test_the_check_code_adds_is_in_no_count() -> None:
    """`crit-runtime` passes on every app: counted, it would flatter the drafter."""
    contract = _contract(_criterion("wrong"), SMOKE)
    checks = score_checks(contract, _results(wrong=False) | HELD, _results(wrong=False) | HELD)
    assert _live(DraftRun(case="a", checks=checks)).counts()["pass on this app"] == "0 of 1"


def test_what_was_not_measured_is_in_no_rate_and_makes_the_run_no_baseline() -> None:
    failed = _live(_run("a", ONLY_WITH_THE_FEATURE, usable=True, bugs=[CAUGHT]), DraftRun(case="b", error="the model did not answer: 429"))
    assert failed.rates()[scoring.USABLE] == Rate(1, 1) and failed.beside()["drafts not scored"] == "1 of 2" and not failed.whole()
    bug = _live(_run("a", ONLY_WITH_THE_FEATURE, usable=True, bugs=[CAUGHT, UNMEASURED]))
    assert bug.rates()[scoring.USABLE] == Rate(1, 1) and bug.rates()[scoring.CATCHES_ALL] == Rate(0, 0) and not bug.whole()
    assert "1 not measured" in bug.counts()["seeded bugs caught by the usable drafts"]
    assert _live(_run("a", SEVERAL)).whole() and not _live().whole()


def test_the_page_starts_with_what_is_missing_and_shows_every_draft() -> None:
    run = _run("a", ONLY_WITH_THE_FEATURE, pages=["/login.html"], left_out=[LeftOut(id="mark", description="It is yellow", why=scoring.REFUSED)])
    run.checks.append(CheckScore(id="rows", description="Rows", label=NEW_NAME, why='[data-testid="row"]: 0 matching'))
    page = results_markdown(_live(run, model="some-model"))
    first = page.index("drafts not scored")
    assert first < page.index("checks per draft") < page.index(scoring.CATCHES_ALL) < page.index(scoring.USABLE) < page.index("pass on this app")
    for said in ("2026-12-24", "some-model", "/login.html", "0 matching", "It is yellow", scoring.LIMIT):
        assert said in page
    assert "95% interval" in page


def test_reports_that_are_not_alike_are_not_compared() -> None:
    first = _live(_run("a", SEVERAL), digests={"a": "1"})
    assert first.unlike(_live(_run("a", SEVERAL), digests={"a": "1"})) == ""
    assert "changed" in first.unlike(_live(_run("a", SEVERAL), digests={"a": "2"}))
    assert "different cases" in first.unlike(_live(_run("b", SEVERAL)))
    assert "recorded" in first.unlike(_live(_run("a", SEVERAL), recorded=True))
    other = _live(_run("a", SEVERAL))
    other.drafter = RUN
    assert RUN in first.unlike(other)


# -- the cases on disk --------------------------------------------------------------------------------


def _source(work: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in work.rglob("*") if p.suffix in (".html", ".js", ".jsx"))


def test_every_case_can_be_laid_and_its_goal_quotes_what_is_new() -> None:
    cases = load_cases(CASES, FIXTURES)
    assert len(cases) >= 4
    for case in cases:
        quoted = re.findall(r'"([^"]+)"', case.goal)
        assert quoted and case.shape and case.bugs, case.name
        with Workspace(case.app) as workspace:
            before = _source(case.lay(workspace, *case.drafted_on))
            for name in quoted:  # a fair guess is not counted as wrong: the goal says the name, and it is new
                assert f'"{name}"' not in before and f">{name}<" not in before, f"{case.name}: the app already has {name!r}"
            for bug in case.bugs.values():  # an edit that does not fit is a ValueError
                case.lay(workspace, *case.after, bug)


def test_the_recorded_drafts_hold_every_fault_and_the_good_one_catches_every_bug() -> None:
    labels: set[str] = set()
    for case in load_cases(CASES, FIXTURES):
        assert case.reference.usable and set(case.reference.caught) == set(case.bugs), case.name
        for draft in case.drafts:
            assert draft.usable or not draft.caught, f"{case.name}/{draft.name}"
            labels |= set(draft.labels.values())
    assert {ONLY_WITH_THE_FEATURE, ALREADY_TRUE, NEW_NAME, NO_ELEMENT, NO_TEXT, SEVERAL, NOT_MET, scoring.REFUSED, scoring.SET_ASIDE} <= labels


def test_the_live_shapes_are_in_the_app_before_the_feature() -> None:
    cases = {case.name: case for case in load_cases(CASES, FIXTURES)}
    team = cases["members-team"]
    with Workspace(team.app) as workspace:
        work = team.lay(workspace)
        people = json.loads((work / "team.json").read_text(encoding="utf-8"))
        given = team.goal + RepositoryInspector().inspect(work).source_excerpt
        for person in people:  # neither the goal nor the source a drafter is shown gives the names away
            assert person.partition(",")[0] not in given
    signed_out = cases["members-signed-out"]
    with Workspace(signed_out.app) as workspace:
        assert "[auth]" in (signed_out.lay(workspace) / "contexer.toml").read_text(encoding="utf-8")
        work = signed_out.lay(workspace, *signed_out.drafted_on)
        assert "[auth]" not in (work / "contexer.toml").read_text(encoding="utf-8")
        assert len(json.loads((work / "projects.json").read_text(encoding="utf-8"))) == 2


def test_a_case_that_is_not_whole_and_an_edit_that_does_not_fit_are_refused(tmp_path: Path) -> None:
    (tmp_path / "broken.toml").write_text('app = "todo"\ngoal = "g"\nshape = "s"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="broken"):
        load_cases(tmp_path, FIXTURES)
    with pytest.raises(ValueError, match="nothing-like-it"):
        load_cases(CASES, FIXTURES, only=["nothing-like-it"])
    (tmp_path / "x.js").write_text("a a", encoding="utf-8")
    with pytest.raises(ValueError, match="2 times"):
        suite.Edit(file="x.js", find="a", put="b").lay(tmp_path)


# -- the suite, with the app and the browser stood in for -----------------------------------------------


CASE = f"""
app = "todo"
shape = "a shape"
goal = '{GOAL}'
[[after]]
file = "variant.txt"
put = "after"
[bugs.loses-task]
what = "w"
file = "variant.txt"
find = "after"
put = "bug"
[drafts.good]
what = "w"
usable = true
caught = ["loses-task"]
[[drafts.good.checks]]
id = "new"
description = "Starring works"
label = "{ONLY_WITH_THE_FEATURE}"
expect = [{{ kind = "visible", target = {{ text = "Starred" }} }}, {{ kind = "no_errors" }}]
[[drafts.good.checks]]
id = "second"
description = "So does this"
label = "{ONLY_WITH_THE_FEATURE}"
expect = [{{ kind = "count", target = {{ test_id = "star-mark" }}, min = 1, max = 1 }}]
"""


def _write_case(root: Path) -> Path:
    (root / "draft").mkdir(parents=True)
    (root / "draft" / "starred.toml").write_text(CASE, encoding="utf-8")
    return root / "draft"


class _Stage:
    """Stands in for the app and the browser: ``passes`` says which checks hold on which variant."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, passes: dict[str, set[str]]) -> None:
        self.passes = passes
        self.replayed: list[str] = []
        self.goals: list[str] = []
        self.start_error = ""
        self.pages: tuple[str, ...] = ("/",)
        self.tried: dict[str, CheckResult] = {}
        self.instead: dict[str, Any] = {}  # variant -> the result of `new` there, or what replaying it raises
        monkeypatch.setattr(suite, "replay", self.replay)
        monkeypatch.setattr(gate_cli, "draft_on_the_app", self.draft)
        monkeypatch.setattr(suite, "_check_results", lambda _preview: self.tried)

    async def replay(self, work: Path, contract: Contract) -> suite.Replayed:
        marker = work / "variant.txt"
        variant = marker.read_text(encoding="utf-8") if marker.is_file() else "before"
        self.replayed.append(variant)
        ids = [c.id for c in contract.criteria if c.check is not None]
        held = {cid: cid in self.passes.get(variant, set()) or cid == RUNTIME_CRITERION_ID for cid in ids}
        results = {cid: CheckResult(criterion_id=cid, passed=True) if ok else _saw(_check(ONCE), "2 matching") for cid, ok in held.items()}
        instead = self.instead.get(variant)
        if isinstance(instead, Exception):
            raise instead
        return suite.Replayed(results | ({"new": instead} if instead else {}), [cid for cid in ids if not held[cid]], [])

    async def draft(self, project: Path, goal: str, analyzer: Any, contract_id: str, url: str | None = None, **_: Any) -> gate_cli.DraftedOnTheApp:
        self.goals.append(goal)
        if self.start_error:
            return gate_cli.DraftedOnTheApp(Contract(id="x", goal=goal, summary="", source="rules"), None, Grounding(), self.start_error)
        contract = Contract.from_analysis(await analyzer.analyze(goal), contract_id)
        return gate_cli.DraftedOnTheApp(contract, None, Grounding(ui_snapshot='- list "Tasks"', pages=self.pages))


GOOD = {"after": {"new", "second"}, "bug": {"second"}}


@pytest.fixture
def cases(tmp_path: Path) -> list[suite.DraftCase]:
    return load_cases(_write_case(tmp_path / "cases"), FIXTURES)


@pytest.fixture
def reply(cases: list[suite.DraftCase]) -> str:
    return json.dumps(cases[0].reference.reply)


async def test_a_recorded_draft_is_held_to_what_its_file_says(cases: list[suite.DraftCase], monkeypatch: pytest.MonkeyPatch) -> None:
    stage = _Stage(monkeypatch, GOOD)
    report = await run_draft_bench(cases)
    [run] = report.runs
    assert run.usable and not run.mismatches and run.draft == "good" and run.pages == ["/"]
    assert [(b.bug, b.verdict, b.by) for b in run.bugs] == [("loses-task", "caught", ["new"])]
    assert stage.goals == [GOAL] and stage.replayed == ["before", "after", "bug"]
    assert report.recorded and report.rates() == {scoring.AS_RECORDED: Rate(1, 1)}  # never a rate of the drafter

    _Stage(monkeypatch, {"after": {"new"}, "bug": set()})  # were the scoring to let a bad draft through, this would say so
    report = await run_draft_bench(cases)
    [run] = report.runs
    assert not run.usable and run.bugs == []  # an unusable draft is not put to the bugs
    said = " ".join(run.mismatches)
    assert "usable" in said and "second" in said and SEVERAL in said and "loses-task" in said
    assert report.rates() == {scoring.AS_RECORDED: Rate(0, 1)}


async def test_a_recorded_model_answers_once(reply: str) -> None:
    model = RecordedModel(json.loads(reply))
    assert (await model.generate("p")).text == reply
    with pytest.raises(LookupError, match="recorded"):
        await model.generate("p")


async def test_a_live_draft_is_scored_and_what_it_used_is_counted(cases: Any, reply: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    stage = _Stage(monkeypatch, GOOD)
    report = await run_draft_bench(cases, model=fake_llm(reply, reply), repeats=2)
    assert [(r.usable, r.calls, r.repeat, r.left_out) for r in report.runs] == [(True, 1, 0, []), (True, 1, 1, [])]
    assert not report.recorded and report.rates()[scoring.CATCHES_ALL] == Rate(2, 2) and report.spend()["model calls"].total == 2
    assert stage.replayed[:2] == ["before", "after"]  # the case's own reference draft, before any model call
    assert report.runs[0].contract is not None and report.whole()  # the draft is kept: a bad score can be read


async def test_a_model_that_never_answered_is_not_scored_and_one_that_answered_badly_is(cases: Any, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    """The fixed rules' checks would pass here. They are not the model's draft, and an outage is not a bad draft."""
    _Stage(monkeypatch, {"after": {"new", "second", "crit-text-1"}})
    [run] = (await run_draft_bench(cases, model=fake_llm(RuntimeError("503 from the provider"), RuntimeError("503 from the provider")))).runs
    assert "did not answer" in run.error and "503" in run.error
    report = await run_draft_bench(cases, model=fake_llm("I cannot help.", "Sorry."))
    [run] = report.runs
    assert run.error == "" and not run.usable and "fixed rules" in run.why_not
    assert report.rates()[scoring.USABLE] == Rate(0, 1) and report.counts()["pass on this app"] == "0 of 0"  # no model wrote those checks


async def test_a_case_whose_reference_draft_fails_costs_no_model_call(cases: Any, reply: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    _Stage(monkeypatch, {"after": {"new"}})
    model = fake_llm(reply)
    assert "reference draft" in (await run_draft_bench(cases, model=model)).runs[0].error and model.prompts == []


SLOW = _failed(failed_step="navigation to http://x (Timeout)")


@pytest.mark.parametrize(
    ("setting", "value", "said"),
    [
        ("start_error", "npm install failed", "npm install failed"),
        ("pages", (), "no page"),
        ("tried", {"new": _failed(failed_step="browser launch (no executable)")}, "browser launch"),  # the command's own trial
        ("instead", {"before": SLOW}, "before the feature: navigation"),  # else it would seem to need the feature
        ("instead", {"after": SLOW}, "correct app: navigation"),  # else a slow app would seem a bad check
        ("instead", {"before": _failed(rate_limited=["GET /api"])}, "429"),
        ("instead", {"after": AppStartError("port in use")}, "port in use"),
    ],
)
async def test_what_could_not_run_is_not_scored(cases: Any, monkeypatch: pytest.MonkeyPatch, setting: str, value: Any, said: str) -> None:
    setattr(_Stage(monkeypatch, GOOD), setting, value)
    [run] = (await run_draft_bench(cases)).runs
    assert said in run.error and not run.usable and run.checks == [] and run.mismatches == []


@pytest.mark.parametrize("instead", [AppStartError("port in use"), SLOW])
async def test_a_bug_that_could_not_be_tried_keeps_the_drafts_score(cases: Any, reply: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, instead: Any) -> None:
    _Stage(monkeypatch, GOOD).instead = {"bug": instead}
    report = await run_draft_bench(cases, model=fake_llm(reply))
    [run] = report.runs
    assert run.error == "" and run.usable and [b.verdict for b in run.bugs] == ["not measured"] and run.bugs[0].why
    assert report.rates()[scoring.USABLE] == Rate(1, 1) and not report.whole()


# -- the command ------------------------------------------------------------------------------------------


def _said(output: str) -> str:
    return " ".join(output.split())


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A bench folder like the repository's, with one case, so a whole run of it is the whole suite."""
    app = tmp_path / "bench" / "fixtures" / "todo" / "app"
    app.mkdir(parents=True)
    (app / "index.html").write_text("<h1>Todo</h1>", encoding="utf-8")
    (tmp_path / "bench" / "RESULTS.md").write_text("# Results\n", encoding="utf-8")
    _write_case(tmp_path / "bench")
    return tmp_path / "bench"


def _bench(root: Path, *args: str) -> Any:
    return CliRunner().invoke(cli, ["bench", "--suite", "draft", "--fixtures", str(root / "fixtures"), *args], env={"COLUMNS": "250"})


def test_the_recorded_suite_needs_no_model_and_says_it_measures_no_drafter(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: pytest.fail("a recorded run looked for a model"))
    result = _bench(root, "--out", str(root / "out.json"))
    assert result.exit_code == 0, result.output
    said = _said(result.output)
    assert "starred" in said and "not a measure of" in said and scoring.AS_RECORDED in said and scoring.USABLE not in said
    assert json.loads((root / "out.json").read_text(encoding="utf-8"))["suite"] == "draft"
    assert not (root / "draft-results").exists()  # nothing was measured, so nothing is published
    _Stage(monkeypatch, {"after": {"new"}})
    result = _bench(root)
    assert result.exit_code == 1 and "second" in result.output


def test_a_whole_live_run_writes_a_page_of_its_own_and_any_other_writes_none(root: Path, reply: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    monkeypatch.chdir(root)
    stage = _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(reply))
    result = _bench(root, "--live", "--out", str(root / "live.json"))
    assert result.exit_code == 0, result.output
    [page] = (root / "draft-results").iterdir()
    assert re.fullmatch(r"20\d\d-\d\d-\d\d-\d{6}-contract-draft-fake-model\.md", page.name)
    first, said = page.read_text(encoding="utf-8"), _said(result.output)
    assert said.index("drafts not scored 0 of 1") < said.index(scoring.CATCHES_ALL) and "depend on each other" in said and "drafted from /" in said
    again = _bench(root, "--compare", str(root / "live.json"), "--compare", str(root / "live.json"))
    assert again.exit_code == 0 and "cannot be told apart" in _said(again.output)

    assert _bench(root, "--live", "--case", "starred").exit_code == 0  # a part of the suite is not its result
    stage.instead = {"bug": AppStartError("port in use")}
    assert _bench(root, "--live").exit_code == 1
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(RuntimeError("503"), RuntimeError("503")))
    result = _bench(root, "--live")
    assert result.exit_code == 1 and "drafts not scored 1 of 1" in _said(result.output)
    assert list((root / "draft-results").iterdir()) == [page] and page.read_text(encoding="utf-8") == first


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["--drafter", "somebody"], "contract-draft"),
        (["--drafter", "run"], "--live"),  # nothing is recorded for the Intent agent
        (["--app", "todo"], "--case"),
        (["--sample", "2"], "--case"),
        (["--case", "nothing-like-it"], "starred"),
        (["--live"], "needs a model"),
        (["--live", "--drafter", "run"], "needs a model"),
    ],
)
def test_the_command_refuses_what_the_suite_does_not_take(root: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], said: str) -> None:
    monkeypatch.chdir(root)
    stage = _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    result = _bench(root, *args)
    assert result.exit_code == 2 and said in _said(result.output) and stage.replayed == []


def test_drafter_belongs_to_the_draft_suite() -> None:
    result = CliRunner().invoke(cli, ["bench", "--suite", "gate", "--drafter", "run"], env={"COLUMNS": "250"})
    assert result.exit_code == 2 and "--suite draft" in _said(result.output)


def test_the_run_drafter_uses_the_models_of_the_run_command(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(root)
    given: dict[str, Any] = {}

    async def bench(_cases: Any, **options: Any) -> DraftBenchReport:
        given.update(options)
        return _live(_run("starred", SEVERAL))

    default, own = AgentScript(), AgentScript()
    monkeypatch.setattr(suite, "run_draft_bench", bench)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: default)
    monkeypatch.setattr(run_cli, "crew_models", lambda *_a, **options: {"intent": own} if options["agents"] == run_cli.RUN_AGENTS else {})
    monkeypatch.setattr("contexer.llm.chat.describe_model", lambda model: "the Intent agent's" if model is own else "the default")
    result = _bench(root, "--live", "--drafter", "run", "--case", "starred")
    assert given["model"] is default and given["models"] == {"intent": own} and "the Intent agent's" in _said(result.output)


def test_contract_draft_and_the_suite_draft_with_the_same_function(tmp_path: Path, reply: str, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    """The number is about the command a user runs. Were `contract draft` to stop calling it, this says so."""
    stage = _Stage(monkeypatch, GOOD)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a: fake_llm(reply))
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(tmp_path), "--id", "starred"])
    assert result.exit_code == 0, result.output
    assert stage.goals == [GOAL]


# -- in a browser -------------------------------------------------------------------------------------------


async def test_the_run_drafter_is_the_intent_agent_of_contexer_run() -> None:
    """The checks come out of `contexer run`'s own graph, at the question whether to approve them. Nothing is built."""
    [case] = load_cases(CASES, FIXTURES, only=["todo-two-lists"])
    checks = case.reference.reply["acceptance_criteria"]
    model = AgentScript(intent=[submit(behaviours=["A task can be starred"], checks=checks)] * 3)
    report = await run_draft_bench([case], drafter=RUN, model=model)
    [run] = report.runs
    assert run.error == "" and run.usable, run.why_not
    assert run.calls >= 1 and run.pages and run.left_out == [] and {b.verdict for b in run.bugs} == {"caught"}
    assert set(model.seen) == {"intent"}  # no other agent, and no coding agent, was asked for anything
