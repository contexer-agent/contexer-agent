"""A run that looks at the pages ends as one that does not: the same files, the same app, the same money, the same verdict.

The nodes, the snapshots, the guard and the routing are real; the coding agent is scripted, and the app and what was
measured of it are given, so most of these need no browser. The two runs that are stopped inside a repair of the looks do.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.graph.look as graph_look
import contexer.graph.nodes as graph_nodes
from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn
from contexer.appserver.app import installs_first
from contexer.config.project import AppSettings
from contexer.controller import RunSettings
from contexer.controller.models import Attempt
from contexer.crew.budget import Budget
from contexer.crew.reviewer import ReviewNote
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import decide
from contexer.gate.models import ContractOutcome, RunResult
from contexer.graph import GraphController
from contexer.graph.routing import after_review
from contexer.look.models import DEFAULT_WIDTHS, Element, Finding, Look, Looks, PageFacts, Problem
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from tests.loop_helpers import BROKEN_JS, GOOD_JS, RecordingAgent, copy_todo, wait_in_run
from tests.test_graph_look import CLEAN, CUT_SHORT, PURPLE, SLOP, _contract, _graph, _made, _shows

pytestmark = pytest.mark.anyio

FACTS = [PageFacts(width=width, height=812, elements=3) for width in DEFAULT_WIDTHS]
GRADIENT = Finding(rule="purple-gradient", family="slop", path="/", widths=[375], said="a purple gradient", elements=["button.cta"])
LIMITED = "the app answered with an error (429)"
PORT_TAKEN = "port 5173 is already in use, so `npm run dev` cannot start there. Stop what is running on it."
TAMPERS = {"contexer.toml": '[look]\nallow = ["purple-gradient"]\n'}


def _run(
    tmp_path: Path, agent: Any = None, toml: str = "", budget: Budget | None = None, checks: dict[str, Any] | None = None, **settings: Any
) -> SimpleNamespace:
    """A run whose checks are approved and whose first turn is still to come: its context, its state and its nodes."""
    project = tmp_path / "app"
    project.mkdir()
    (project / "index.html").write_text("<!doctype html><title>App</title><p>hi</p>", encoding="utf-8")
    if toml:
        (project / "contexer.toml").write_text(toml, encoding="utf-8")
    contract = _made(project, checks or {"new": _shows("/", "hi")})
    said: list[str] = []
    controller = GraphController(
        project,
        agent or ScriptedAgent([]),
        RunSettings(**{"look": "report", **settings}),
        budget=budget,
        on_event=lambda _kind, message: said.append(message),
    )
    ctx = controller._context(RunDir.create(project))
    ctx.contract = contract
    state: Any = controller.initial_state(ctx, goal=contract.goal, contract_id=contract.id)
    state.update(approved_hash=contract.content_hash(), prompt="The job.")
    return SimpleNamespace(project=project, ctx=ctx, state=state, nodes=graph_nodes.make_nodes(ctx), said=said, contract=contract)


async def _go(run: SimpleNamespace, *names: str) -> None:
    for name in names:
        run.state.update(await run.nodes[name](run.state))


def _result(run: SimpleNamespace, n: int, *, passed: bool = True, flaky: bool = False) -> None:
    """The replay of attempt ``n``: its one check passed, at the second try when it is ``flaky``, or failed."""
    seen = [ExpectationOutcome(description="hi is visible", passed=passed, actual="visible" if passed else "not found")]
    check = CheckResult(criterion_id="new", passed=passed, outcomes=seen, flaky=flaky, first_failure="hi was not found" if flaky else "")
    row = CriterionResult(criterion_id="new", description="new", passed=passed, method="assertion", evidence=check.summary(), check_result=check)
    outcome = ContractOutcome(contract=run.contract, verification=VerificationResult(passed=passed, criteria_results=[row]))
    result = RunResult(run_id=f"{run.ctx.run.run_id}/{n}", project_dir="app", started_at="2026-12-25T00:00:00Z", contracts=[outcome], decision=decide([outcome]))
    run.ctx.save_result(n, result)


def _attempt(run: SimpleNamespace, n: int, text: str, **more: Any) -> None:
    """Attempt ``n`` as the run has it when its checks were replayed: ``text`` is what the turn made of the page."""
    (run.project / "index.html").write_text(text, encoding="utf-8")
    snapshot = run.ctx.shadow.snapshot(f"{run.ctx.run.run_id}/{n}", f"attempt {n}")
    turn = AgentTurn(status="completed", cost_usd=more.get("cost_usd", 0.0))
    kept = Attempt(n=n, kind="implement" if n == 1 else "repair", fresh_session=True, agent=turn, snapshot=snapshot, outcome="pass", score=1)
    run.state.update(
        n=n,
        current=snapshot,
        snapshots={**run.state["snapshots"], str(n): snapshot},
        attempts=[*run.state["attempts"], kept.model_dump(mode="json")],
        look_before={"ran": True, "why": "", "new_app": False},
        baseline_commands=[],
        **more,
    )
    # `opened`: the pages no check ends on were looked at too.
    looks = Looks(looks=[Look(path="/", after="goal/new", pages=FACTS)], opened={"/": "/"})
    run.ctx.looks = {0: Looks(looks=[Look(path="/", pages=FACTS)]), **run.ctx.looks, n: looks}


def _passed_with_a_gradient(run: SimpleNamespace, **more: Any) -> None:
    text = "<!doctype html><title>App</title><p>hi</p><button class=cta>x</button>"
    _attempt(run, 1, text, best=1, terminal="succeeded", reason="Every check proven.", **more)
    _result(run, 1)
    run.ctx.look_findings[1] = [GRADIENT]


async def _asked_for_a_repair(tmp_path: Path, **more: Any) -> SimpleNamespace:
    """A run whose first attempt passed with a new gradient, and whose review asked for the one turn against that."""
    run = _run(tmp_path, look="repair", **more)
    _passed_with_a_gradient(run)
    await _go(run, "review")
    assert after_review(run.state) == "coder_turn" and graph_look.looks_alone(run.state)
    return run


# -- the money ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("spent", "then"), [(1.0, "finalize"), (0.2, "coder_turn")])
async def test_no_repair_is_asked_for_that_the_budget_of_the_run_does_not_pay_for(tmp_path: Path, spent: float, then: str) -> None:
    """The next turn would end the run as over its budget, and the pass it was to follow with it."""
    run = _run(tmp_path, look="repair", budget=Budget(max_total_usd=1.0))
    _passed_with_a_gradient(run, cost_usd=spent)
    await _go(run, "review")
    assert after_review(run.state) == then
    assert [note["category"] for note in run.state["review"]] == ["look"]  # said, whether or not a turn is spent on it
    if then == "finalize":
        assert run.state["terminal"] == "succeeded" and run.state["reason"] == "Every check proven."


# -- the start of the app before the first turn ---------------------------------------------------------------


class _App:
    """An app that Contexer started, as far as looking at it goes."""

    url, kind, server, files_changed, needs_install, restartable = "http://127.0.0.1:1/", "dev", None, False, False, True

    def __init__(self, ends: bool = True) -> None:
        self.ends, self.stopped = ends, 0

    def stop(self) -> None:
        self.stopped += 1
        if not self.ends:
            raise subprocess.TimeoutExpired("npm run dev", 5)


def _starts(monkeypatch: pytest.MonkeyPatch, error: str = "", writes: str = "", ends: bool = True) -> list[_App]:
    """What `_start_app` does: write the file an install or a dev server writes, then run, or fail with ``error``."""
    started: list[_App] = []

    def start(ctx: Any, _changed: list[str]) -> str | None:
        if writes:
            (ctx.project / writes).write_text("{}", encoding="utf-8")
        if error:
            ctx.app_error = error
            return f"{error}\nand the last lines of its log"
        ctx.app, ctx.app_error = _App(ends), ""
        started.append(ctx.app)
        return None

    monkeypatch.setattr(graph_nodes, "_start_app", start)
    return started


def _pages(monkeypatch: pytest.MonkeyPatch, problems: dict[str, str] | None = None) -> SimpleNamespace:
    """In place of a browser: each page that is asked for is measured, or has a problem of its own."""
    seen = SimpleNamespace(asked=[], pause=[])

    async def measure(_url: str, paths: Any, meter: Any, **how: Any) -> None:
        seen.pause.append(how.get("pause", 0.0))
        for path in paths:
            seen.asked.append(path)
            problem = (problems or {}).get(path, "")
            meter.looks.append(Look(path=path, problem=problem, pages=[] if problem else FACTS))

    monkeypatch.setattr(graph_look, "measure_pages", measure)
    return seen


@pytest.mark.parametrize("look", ["off", "report"])
async def test_a_start_only_to_look_leaves_no_file_and_no_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, look: str) -> None:
    """A lockfile that the start wrote would be taken for the work of an agent that did nothing."""
    started = _starts(monkeypatch, writes="package-lock.json")
    _pages(monkeypatch)
    run = _run(tmp_path, ScriptedAgent([], fail_after=0), look=look)
    await _go(run, "baseline")
    assert run.ctx.app is None and [app.stopped for app in started] == ([1] if look == "report" else [])
    assert look == "off" or run.state["look_before"] == {"ran": True, "why": "", "new_app": False, "from": ""}

    await _go(run, "coder_turn", "guard_snapshot")
    assert run.state["changed"] == [] and run.state["terminal"] == "agent_error"
    assert not (run.project / "package-lock.json").exists()


async def test_what_a_person_wrote_since_the_run_began_is_not_taken_back_with_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _starts(monkeypatch, writes="package-lock.json")
    _pages(monkeypatch)
    run = _run(tmp_path)
    (run.project / "notes.txt").write_text("written while the checks were approved", encoding="utf-8")
    await _go(run, "baseline")
    assert (run.project / "notes.txt").is_file() and not (run.project / "package-lock.json").exists()


async def test_a_run_that_is_stopped_while_it_looks_leaves_no_file_and_no_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = _starts(monkeypatch, writes="package-lock.json")
    looking = asyncio.Event()

    async def hangs(*_args: Any, **_kwargs: Any) -> None:
        looking.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(graph_look, "measure_pages", hangs)
    run = _run(tmp_path)
    task = asyncio.create_task(run.nodes["baseline"](run.state))
    await asyncio.wait_for(looking.wait(), 60)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [app.stopped for app in started] == [1] and not (run.project / "package-lock.json").exists()


async def test_an_app_that_does_not_end_is_said_and_kept_for_the_next_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next start has to end it first: a second one beside it would find its port taken."""
    started = _starts(monkeypatch, ends=False)
    _pages(monkeypatch)
    run = _run(tmp_path)
    await _go(run, "baseline")
    [app] = started
    assert run.ctx.app is app and app.stopped == 1
    assert run.state["look_before"]["ran"] and any("did not stop" in line for line in run.said)


async def test_an_app_that_was_started_for_the_checks_is_left_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = _starts(monkeypatch)
    _pages(monkeypatch)
    run = _run(tmp_path)
    run.ctx.app = app = _App()
    await _go(run, "baseline")
    assert started == [] and run.ctx.app is app and app.stopped == 0 and run.state["look_before"]["ran"]


@pytest.mark.parametrize("look", ["off", "report"])
async def test_a_port_that_is_taken_when_the_app_is_only_to_be_looked_at_ends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, look: str
) -> None:
    _starts(monkeypatch, error=PORT_TAKEN)
    agent = ScriptedAgent([{"index.html": "<p>hi</p><p>more</p>"}])
    run = _run(tmp_path, agent, look=look)
    await _go(run, "baseline", "coder_turn")
    assert not run.state.get("terminal") and len(agent.prompts) == 1, run.state.get("reason")
    assert run.ctx.app_error == ""
    assert look == "off" or "port 5173 is already in use" in run.state["look_before"]["why"]


@pytest.mark.parametrize("installed", [False, True])
async def test_no_dependency_is_installed_only_to_look(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed: bool) -> None:
    started = _starts(monkeypatch)
    seen = _pages(monkeypatch)
    run = _run(tmp_path)
    (run.project / "package.json").write_text('{"scripts": {"dev": "vite"}, "dependencies": {"vite": "7"}}', encoding="utf-8")
    if installed:
        (run.project / "node_modules" / "vite").mkdir(parents=True)
    run.ctx.repo = None  # it was read before there was a package.json
    await _go(run, "baseline")
    found = run.state["look_before"]
    assert found["ran"] is installed and len(started) == installed and bool(seen.asked) is installed
    assert installed or "dependencies are not installed" in found["why"]
    assert run.ctx.app is None and run.ctx.app_error == ""


def test_which_starts_install_first(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    assert not installs_first(tmp_path, AppSettings())  # a static site
    assert not installs_first(tmp_path, AppSettings(start="python app.py"))
    (tmp_path / "package.json").write_text('{"scripts": {"dev": "vite"}}', encoding="utf-8")
    assert installs_first(tmp_path, AppSettings()) and not installs_first(tmp_path, AppSettings(install=False))
    (tmp_path / "package.json").write_text('{"name": "no-script-to-start"}', encoding="utf-8")
    assert not installs_first(tmp_path, AppSettings())  # it does not start, so nothing is installed for it


# -- an app that limits its requests --------------------------------------------------------------------------


async def test_the_pages_are_opened_at_the_pace_of_the_checks_and_not_after_a_429(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _starts(monkeypatch)
    seen = _pages(monkeypatch, {"/b": LIMITED})
    run = _run(tmp_path, toml="[checks]\npause = 2.5\n", checks={name: _shows(f"/{name}", name) for name in "abc"})
    await _go(run, "baseline")
    assert seen.asked == ["/", "/a", "/b"] and seen.pause == [2.5]
    assert run.state["look_before"]["ran"] and "(429)" in run.state["look_before"]["why"]


@pytest.mark.parametrize(("limited", "asked"), [("/open", ["/open"]), ("/", ["/open", "/"])])
async def test_no_page_is_opened_after_a_429_whoever_is_signed_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limited: str, asked: list[str]
) -> None:
    """The pages of signed-out checks are opened first, in a browser of their own: the app is the same one."""
    seen = _pages(monkeypatch, {limited: LIMITED})
    signs_in = '[auth]\nurl = "/login"\nsteps = [{action = "click", target = {text = "Sign in"}}]\nexpect = [{kind = "visible", target = {text = "Hi"}}]\n'
    run = _run(tmp_path, toml=signs_in, checks={"a": _shows("/a", "a"), "open": _shows("/open", "open", login=False)})
    run.ctx.app, run.ctx.signed_in_checked, run.ctx.signed_in_state = _App(), True, {"cookies": []}
    await _go(run, "baseline")
    assert seen.asked == asked
    assert run.state["look_before"]["why"].startswith("the app limits how many requests it answers")


# -- a repair of the looks that is not worth keeping ----------------------------------------------------------


@pytest.mark.parametrize(("policy", "kept"), [("fail", 1), ("pass", 2)])
async def test_a_look_repair_whose_checks_pass_only_at_the_second_try_costs_no_pass(tmp_path: Path, policy: Any, kept: int) -> None:
    """`[gate] flaky = "fail"` would end the run as failed, for a turn that no check had asked for."""
    run = await _asked_for_a_repair(tmp_path, flaky_policy=policy)
    before = (run.project / "index.html").read_text(encoding="utf-8")
    _attempt(run, 2, "<!doctype html><title>App</title><p>hi</p><button>x</button>")
    _result(run, 2, flaky=True)
    await _go(run, "score", "finalize")
    outcome = run.ctx.outcome
    assert (outcome.terminal, outcome.best_attempt) == ("succeeded", kept), outcome.reason
    if kept == 1:
        assert (run.project / "index.html").read_text(encoding="utf-8") == before
        assert "goal/new" in outcome.attempts[1].note and "flaky" in outcome.attempts[1].note


def _wide(path: str, broken: int, **more: Any) -> Look:
    problems = [Problem(rule="sideways-scroll", element=Element(tag="html"), found="200 px")] * broken
    return Look(path=path, after=f"goal{path}", pages=[PageFacts(width=375, height=812, elements=3, problems=problems)], **more)


@pytest.mark.parametrize(
    ("was", "now", "worse"),
    [
        ([_wide("/", 1)], [_wide("/", 0), _wide("/b", 1), _wide("/c", 1)], False),  # nobody measured /b and /c after the first turn
        ([_wide("/", 0, problem=CUT_SHORT)], [_wide("/", 1)], False),  # nor all of this one
        ([_wide("/", 0), _wide("/b", 1)], [_wide("/", 1), _wide("/b", 1)], True),
    ],
)
def test_a_look_repair_is_worse_only_by_what_was_measured_after_both_turns(was: list[Look], now: list[Look], worse: bool) -> None:
    note = ReviewNote(source="browser", category="look", backed=True, severity="medium", explanation="A purple gradient.")
    ctx: Any = SimpleNamespace(
        settings=RunSettings(look="repair"),
        config=lambda: None,
        contract=None,
        looks={0: Looks(looks=[_wide(path, 0) for path in ("/", "/b", "/c")]), 1: Looks(looks=was), 2: Looks(looks=now)},
        look_findings={},
        shadow=SimpleNamespace(diff=lambda *_args, **_kwargs: ""),
        result=lambda _n: None,
    )
    state: Any = {"n": 2, "review_passed": 1, "review": [note.model_dump()], "snapshots": {"0": "a", "1": "b", "2": "c"}}
    state["look_before"] = {"ran": True, "why": "", "new_app": False}
    said = graph_look.looks_worse(ctx, state)
    assert bool(said) is worse and (not worse or "(2 broken, 1 before it)" in said), said


async def test_a_look_repair_that_changed_a_protected_file_is_named_in_the_reason_of_the_run(tmp_path: Path) -> None:
    run = await _asked_for_a_repair(tmp_path, agent=ScriptedAgent([TAMPERS]))
    await _go(run, "coder_turn", "guard_snapshot")
    assert run.state["terminal"] == "succeeded" and run.state["best"] == 1
    assert "contexer.toml" in run.state["reason"] and "protected file" in run.state["reason"]


# -- a person corrects the run before the repair --------------------------------------------------------------


async def test_the_turn_for_a_correction_is_no_repair_of_the_looks_though_no_check_changed(tmp_path: Path) -> None:
    """It was undone as one when it changed a protected file or broke a page, and the run said it had succeeded."""
    run = await _asked_for_a_repair(tmp_path, agent=ScriptedAgent([TAMPERS]))
    run.state.update(restate="Make the button green.")
    await _go(run, "approve")
    assert "Make the button green." in run.state["prompt"] and not graph_look.looks_alone(run.state)
    await _go(run, "coder_turn", "guard_snapshot")
    assert run.state["terminal"] == "tampered"


async def test_a_correction_that_breaks_a_check_does_not_lose_the_attempt_that_passed(tmp_path: Path) -> None:
    run = await _asked_for_a_repair(tmp_path)
    passed = run.state["snapshots"]["1"]
    run.state.update(restate="Make the button green.")
    await _go(run, "approve")
    _attempt(run, 2, "<p>gone</p>")
    _result(run, 2, passed=False)
    await _go(run, "score")
    assert not run.state.get("terminal"), run.state["reason"]  # what was asked for is not there yet
    assert run.state["best"] == 1 and run.state["current"] == passed


# -- what is said when the record is gone ---------------------------------------------------------------------


def test_a_look_before_that_cannot_be_read_is_not_taken_for_nothing_new(tmp_path: Path) -> None:
    (tmp_path / "baseline").mkdir()
    (tmp_path / "baseline" / "look.json").write_text('{"looks": [', encoding="utf-8")
    said: list[str] = []
    ctx: Any = SimpleNamespace(
        settings=RunSettings(look="report"),
        config=lambda: None,
        contract=None,
        project=tmp_path,
        run=SimpleNamespace(path=tmp_path, run_id="20270101-000000-abcd"),
        looks={1: Looks(looks=[Look(path="/", after="goal/new", pages=FACTS)])},
        look_findings={},
        shadow=SimpleNamespace(diff=lambda *_args, **_kwargs: ""),
        secrets=list,
        event=lambda _kind, message: said.append(message),
    )
    state: Any = {"n": 1, "look_before": {"ran": True, "why": "", "new_app": False}, "snapshots": {"0": "a", "1": "b"}}
    summary = graph_look.look_summary(ctx, state, 1)
    assert summary is not None and "could not be read" in summary.why_before
    graph_look.look_notes(ctx, state)
    assert len(said) == 1 and "could not be read" in said[0]


# -- stopped inside the repair, and resumed -------------------------------------------------------------------


class _StopsInTheRepair(RecordingAgent):
    """Its second turn, the repair of the looks, writes half of its work and never ends."""

    def __init__(self, turns: list[dict[str, str | None]]) -> None:
        super().__init__(turns)
        self.reached = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        turn = await super().run_turn(workdir, prompt, **kwargs)
        if len(self.prompts) == 2:
            self.reached.set()
            await asyncio.sleep(3600)
        return turn


@pytest.mark.parametrize("mends", [True, False])
async def test_a_run_that_is_stopped_inside_a_look_repair_keeps_its_pass_when_it_is_resumed(tmp_path: Path, mends: bool) -> None:
    project = copy_todo(tmp_path)
    agent = _StopsInTheRepair([SLOP, {"app.js": BROKEN_JS}])
    controller = _graph(project, agent, look="repair")
    task = asyncio.create_task(controller.run(_contract(project)))
    await wait_in_run(agent.reached, task, project, timeout=240)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None and controller.last_outcome.terminal == "cancelled"
    assert (project / "app.js").read_text(encoding="utf-8") != BROKEN_JS  # the stop took the half of a turn back

    # The turn goes on with the half it had written: mended, or left as it was.
    again = RecordingAgent([{**CLEAN, "app.js": GOOD_JS} if mends else {}])
    outcome = await _graph(project, again, look="repair").resume(controller.last_outcome.run_id)
    assert outcome.terminal == "succeeded" and outcome.exit_code == 0, outcome.reason
    assert again.found == [BROKEN_JS] and outcome.best_attempt == (2 if mends else 1)
    assert (project / "app.js").read_text(encoding="utf-8") != BROKEN_JS
    assert ((project / "style.css").read_text(encoding="utf-8") == PURPLE) is not mends
