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
from contexer.evidence.rundir import RunDir
from contexer.gate.decision import decide
from contexer.gate.models import ContractOutcome, RunResult
from contexer.graph import GraphController
from contexer.graph.routing import after_review
from contexer.look.models import Finding, Look, Looks, PageFacts
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from tests.test_graph_look import _made, _shows

pytestmark = pytest.mark.anyio

FACTS = [PageFacts(width=375, height=812)]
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
    run.ctx.looks = {0: Looks(looks=[Look(path="/", pages=FACTS)]), **run.ctx.looks, n: Looks(looks=[Look(path="/", after="goal/new", pages=FACTS)])}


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
    assert look == "off" or run.state["look_before"] == {"ran": True, "why": "", "new_app": False}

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


async def test_the_pages_of_signed_out_checks_are_not_opened_after_a_429_either(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _pages(monkeypatch, {"/a": LIMITED})
    signs_in = '[auth]\nurl = "/login"\nsteps = [{action = "click", target = {text = "Sign in"}}]\nexpect = [{kind = "visible", target = {text = "Hi"}}]\n'
    run = _run(tmp_path, toml=signs_in, checks={"a": _shows("/a", "a"), "open": _shows("/open", "open", login=False)})
    run.ctx.app, run.ctx.signed_in_checked, run.ctx.signed_in_state = _App(), True, {"cookies": []}
    await _go(run, "baseline")
    assert seen.asked == ["/", "/a"]
