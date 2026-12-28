"""#270: a command that drafts says what it is doing while it does it, also where no live line can be drawn.

`contexer contract draft` with its output in a file printed nothing for seven minutes, and every line at the end.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from rich.console import Console

from contexer.appserver import AppStartError, RunningApp
from contexer.cli import gate_cli, run_cli, term
from contexer.contract import Contract
from contexer.verification.checks import Check
from contexer.verification.models import AcceptanceCriterion
from contexer.workflow.criteria import GoalAnalyzer
from tests.test_redirected_page import DRAFT, _Browser, _invoke, _plain, browser, project  # noqa: F401  (two are fixtures)

GOAL = "On /pricing there are 3 plans"
STEPS = ["Starting the app", "Signing in, then reading the first page", "Reading the pages the goal is about", "Asking the model for the checks", "Trying "]


def _in_order(out: str, steps: list[str]) -> bool:
    at = [out.find(step) for step in steps]
    return -1 not in at and at == sorted(at)


def test_each_step_is_in_the_log_when_it_begins() -> None:
    log = io.StringIO()
    with term.working(Console(file=log, width=200), "Starting the app") as step:
        assert log.getvalue() == "Starting the app...\n"
        step("Reading [the] page")
        assert log.getvalue().endswith("\nReading [the] page...\n")
        step("Reading [the] page")
    assert log.getvalue().count("\n") == 2  # what is still going on is not said twice


def test_a_terminal_has_one_live_line(monkeypatch: pytest.MonkeyPatch) -> None:
    screen, said = io.StringIO(), []
    console = Console(file=screen, force_terminal=True, width=80)
    status = console.status
    monkeypatch.setattr(console, "status", lambda text: said.append(text) or status(text))
    with term.working(console, "Starting the app") as step:
        step("Asking the model")
    assert said == ["[dim]Starting the app...[/]"] and "\nStarting" not in screen.getvalue() and "Asking the model" in screen.getvalue()


def test_a_console_that_says_nothing_stays_silent() -> None:
    log = io.StringIO()
    with term.working(Console(file=log, quiet=True), "Starting the app") as step:
        step("Asking the model")
    assert log.getvalue() == ""


def test_contract_draft_says_each_step_before_the_draft(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT))
    result = _invoke("contract", "draft", GOAL, "--dir", str(project))
    out = _plain(result.output)
    assert result.exit_code == 0 and _in_order(out, [*STEPS, "Drafted from", "Saved"]), result.output


def test_the_model_is_asked_after_it_is_said(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    """What takes the minutes is named before it begins, and not when it is over."""
    said: list[str] = []
    model = fake_llm(DRAFT)
    before = model.generate
    asked: list[list[str]] = []

    async def generate(*args: Any, **kwargs: Any) -> Any:
        asked.append(list(said))
        return await before(*args, **kwargs)

    monkeypatch.setattr(model, "generate", generate)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: model)
    printed = Console.print
    monkeypatch.setattr(Console, "print", lambda self, *a, **k: said.append(str(a[0]) if a else "") or printed(self, *a, **k))
    assert _invoke("contract", "draft", GOAL, "--dir", str(project)).exit_code == 0
    assert asked and "Asking the model for the checks" in asked[0][-1]


def test_no_sign_in_is_named_where_there_is_none(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_: fake_llm(DRAFT))
    (project / "contexer.toml").unlink()
    out = _plain(_invoke("contract", "draft", GOAL, "--dir", str(project)).output)
    assert "Signing in" not in out and "Reading the first page" in out


def test_no_model_is_named_where_there_is_none() -> None:
    """`contexer issue draft` still drafts without one, and says so on the issue."""
    signed_out = cast(Any, SimpleNamespace(auth=None))
    assert gate_cli.draft_steps(GoalAnalyzer(llm_provider=None), signed_out)[-1] == "Drafting the checks without a model"


@pytest.mark.parametrize("command", [gate_cli, run_cli], ids=["contract draft", "run"])
def test_an_app_that_does_not_start(project: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, command: Any) -> None:  # noqa: F811
    @contextmanager
    def opened(*_a: Any, on_status: Any = None, **_k: Any) -> Iterator[None]:
        on_status("Starting `npm run dev` on port 5173")
        raise AppStartError("it exited with code 1")
        yield

    monkeypatch.setattr(command, "open_app", opened)
    monkeypatch.setattr(command, "compiler_llm", lambda *_a, **_k: fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    (project.parent / "turns.json").write_text("[{}]", encoding="utf-8")
    words = ["contract", "draft"] if command is gate_cli else ["run", "--agent", "scripted", "--model", str(project.parent / "turns.json")]
    out = _plain(_invoke(*words, GOAL, "--dir", str(project), input="n\n").output)
    assert _in_order(out, ["Starting the app...", "Starting `npm run dev` on port 5173...", "Asking the model for the checks"]), out
    assert "Trying" not in out and "Reading the" not in out


@pytest.mark.anyio
async def test_checks_that_are_not_tried_are_not_said_to_be(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """What a model made of an issue runs only once a person approved it."""
    said: list[str] = []
    session = gate_cli.VerificationSession(project, gate_cli.RunDir.create(project))
    check = {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"text": "3 plans"}}]}
    drafted = Contract(id="c", goal=GOAL, criteria=[AcceptanceCriterion(id="a", description=GOAL, check=Check.model_validate(check))])
    app, analyzer = RunningApp(url="http://127.0.0.1:3000", kind="static"), gate_cli.GoalAnalyzer(llm_provider=None)
    _kept, preview = await gate_cli.try_draft(session, app, analyzer, drafted, "", "GitHub issue #7", said.append)
    assert preview is None and said == []


def test_run_says_the_steps_of_its_draft_too(project: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(DRAFT))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    turns = project.parent / "turns.json"
    turns.write_text("[{}]", encoding="utf-8")
    out = _plain(_invoke("run", GOAL, "--dir", str(project), "--agent", "scripted", "--model", str(turns), input="n\n").output)
    assert _in_order(out, STEPS), out
