"""The page a draft is made from shows the data every check starts from, not what an earlier run left (#351).

Seen live: a check of an earlier run had saved "8111" as the loan's amount, and nothing put the data back after it. The next
`contexer contract draft` read "Balance $8,111" on the page and expected it in five checks, though `[app] reset` puts
$8,000 back before every one of them.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp
from contexer.cli import app as cli
from contexer.cli import gate_cli, issue_cli, run_cli
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.evidence import RunDir
from contexer.gate.grounding import read_goal_pages
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, check, fill, shows
from tests.loop_helpers import fast_runner
from tests.test_issue_flow import github  # noqa: F401  (the fake GitHub and a project with a remote)
from tests.test_untouched_row_in_a_run import _EVERY_RATE, _RIGHT, _SERVER

LEFT = "Balance $8,111 | Rate 4.5%"
DRAFT = [check("crit-1", "The loans are listed", [{"action": "goto", "value": "/"}], [shows("Car loan"), shows(CAR[1])])]
REPLY = json.dumps({"summary": "loans", "acceptance_criteria": DRAFT})
# Puts the page back as it starts, and counts how often it did.
RESET = "import shutil\nshutil.copy('start.html', 'index.html')\nopen('resets.txt', 'a').write('x')\n"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _left_by_a_run(root: Path, reset: str = RESET) -> Path:
    """The page as an earlier run's check left it, beside the one the reset puts back."""
    root = loan_page.project(root, loan_page.page().replace(CAR[1], LEFT))
    (root / "start.html").write_text(loan_page.page(), encoding="utf-8")
    (root / "reset.py").write_text(reset, encoding="utf-8")
    return root


@pytest.fixture
def loans(tmp_path: Path) -> Path:
    return _left_by_a_run(tmp_path / "loans")


def _resets(root: Path) -> int:
    counted = root / "resets.txt"
    return len(counted.read_text(encoding="utf-8")) if counted.exists() else 0


def _approved(root: Path, one: dict[str, Any]) -> Contract:
    store = ContractStore(root)
    criteria = [{**one, "verification_method": "interactive_test"}]
    store.save(Contract.model_validate({"version": 1, "id": "loans", "goal": GOAL, "criteria": criteria}))
    return store.approve("loans", by="test")


# -- the commands ------------------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["contract draft", "verify", "run"])
def test_the_page_is_read_after_the_data_was_put_back(loans: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, command: str) -> None:
    llm = fake_llm(REPLY)
    for module in (gate_cli, run_cli):
        monkeypatch.setattr(module, "compiler_llm", lambda *_a, **_k: llm)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    (loans / "turns.json").write_text("[{}]", encoding="utf-8")
    args = {
        "contract draft": ["contract", "draft", GOAL, "--id", "loans"],
        "verify": ["verify", GOAL],
        "run": ["run", "--agent", "scripted", GOAL, "--model", str(loans / "turns.json")],
    }[command]
    result = CliRunner().invoke(cli, [*args, "--dir", str(loans)], input="n\n")
    assert llm.prompts, result.output
    shown = llm.prompts[0].replace(f"<p>{LEFT}</p>", "")  # the source of index.html is quoted as a file of the project
    assert f"paragraph: {CAR[1]}" in shown and LEFT not in shown


def test_verify_without_a_goal_puts_the_data_back_only_before_its_checks(loans: Path) -> None:
    _approved(loans, DRAFT[0])
    result = CliRunner().invoke(cli, ["verify", "--contract", "loans", "--dir", str(loans)])
    assert result.exit_code == 0, result.output
    assert _resets(loans) == 1


# -- what the reset may run on -------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(("kind", "origin", "put_back"), [("external", "GitHub issue #7", False), ("external", "", True), ("static", "GitHub issue #7", True)])
async def test_for_an_issue_nothing_is_run_on_an_app_a_person_runs(loans: Path, kind: Any, origin: str, put_back: bool) -> None:
    """The checks of an issue are not tried on that app before somebody approved them, and its data is not touched either."""
    session = VerificationSession(loans, RunDir.create(loans))
    app = RunningApp(url=(loans / "index.html").as_uri(), kind=kind)
    await session.observe_to_draft(app, origin=origin)
    assert _resets(loans) == int(put_back)
    assert (CAR[1] in (await read_goal_pages(session, app, GOAL)).ui_snapshot) is put_back


@pytest.mark.parametrize("crew", [True, False], ids=["the Intent agent", "no crew model"])
def test_the_draft_of_an_issue_says_where_its_goal_came_from(
    github: Any, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, crew: bool  # noqa: F811
) -> None:
    _fake, root = github
    (root / "reset.py").write_text("open('resets.txt', 'a').write('x')\n", encoding="utf-8")
    (root / "contexer.toml").write_text(f"[app]\nreset = '\"{sys.executable}\" reset.py'\n", encoding="utf-8")
    asked: list[str] = []
    observe = VerificationSession.observe_to_draft

    async def noted(self: VerificationSession, app: RunningApp, **kwargs: Any) -> Any:
        asked.append(kwargs.get("origin", ""))
        return await observe(self, app, **kwargs)

    monkeypatch.setattr(VerificationSession, "observe_to_draft", noted)
    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_: fake_llm(REPLY))
    model = AgentScript(intent=[submit(behaviours=["The loans are listed"], checks=DRAFT)] * 4)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model if crew else None)
    monkeypatch.setattr(issue_cli, "crew_models", lambda *_a, **_k: {"intent": model} if crew else {})
    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])
    assert len(asked) == 1 and "7" in asked[0], result.output
    assert _resets(root) == 1  # the app is Contexer's own copy, started for this


# -- a reset that does not work --------------------------------------------------------------------------


def test_a_reset_that_fails_is_said_beside_the_draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    loans = _left_by_a_run(tmp_path / "loans", "print('cannot reach the database'); raise SystemExit(1)\n")
    llm = fake_llm(REPLY)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(loans), "--id", "loans"], env={"COLUMNS": "600"})
    assert LEFT in llm.prompts[0]  # the page is still read: it has the names the checks need
    said = " ".join(result.output.split())
    assert "The data was not put back before the page was read" in said and "cannot reach the database" in said


# -- in a run --------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_puts_the_data_back_once_for_its_draft_and_again_for_a_correction(loans: Path) -> None:
    """The run tries the reset before it asks a model, and nothing has used the app between that and the draft."""
    model = AgentScript(intent=[submit(behaviours=["The loans are listed"], checks=DRAFT)] * 6)
    seen: list[int] = []

    def answer(_request: Any) -> dict[str, Any]:
        seen.append(_resets(loans))
        page = loans / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace(CAR[1], LEFT), encoding="utf-8")
        return {"correction": "Show the rate too"} if len(seen) == 1 else {"approve": False}

    settings = RunSettings(max_repair_rounds=1, review=False)
    await GraphController(loans, ScriptedAgent([{}]), settings, runner=fast_runner(), model=model, ask=answer).run_goal(GOAL)
    assert seen == [1, 2]
    prompts = [" ".join(m.text for m in turn) for turn in model.seen["intent"]]
    assert prompts and all(CAR[1] in prompt and LEFT not in prompt for prompt in prompts)


@pytest.mark.anyio
async def test_what_an_earlier_run_spoiled_is_not_what_the_page_always_said(tmp_path: Path) -> None:
    """A wrong change of an earlier run left "Rate 5.1%" on the other loan. The same mistake again is repaired, not doubted."""
    root = tmp_path / "loans"
    root.mkdir()
    (root / "server.py").write_text(_SERVER % (False, _RIGHT), encoding="utf-8")
    (root / ".gitignore").write_text("*.db\n", encoding="utf-8")
    (root / "reset.py").write_text(
        "import sqlite3\nc = sqlite3.connect('loans.db')\n"
        "c.execute(\"update loans set rate='6' where name='Student loan'\")\n"
        "c.execute(\"update loans set rate='4.5', amount=8000 where name='Car loan'\")\nc.commit()\n",
        encoding="utf-8",
    )
    python = f'"{Path(sys.executable).as_posix()}"'
    toml = f"[app]\nstart = '{python} server.py {{port}}'\nreset = '{python} reset.py'\nready_timeout = 30\n"
    (root / "contexer.toml").write_text(toml, encoding="utf-8")
    spoiled = sqlite3.connect(root / "loans.db")
    spoiled.execute("create table loans(name text, amount int, rate text)")
    spoiled.executemany("insert into loans values(?,?,?)", [("Car loan", 8123, "5.1"), ("Student loan", 20000, "5.1")])
    spoiled.commit()
    spoiled.close()

    steps = [OPEN, fill("Loan amount", "8123"), fill("Interest rate", "5.1"), SAVE]
    right = check("others-stay", "The other loan stays as it is", steps, [shows("Balance $8,123 | Rate 5.1%"), shows(STUDENT[1])])
    agent = ScriptedAgent([{"server.py": _SERVER % (True, _EVERY_RATE)}, {"server.py": _SERVER % (True, _RIGHT)}] * 2)
    settings = RunSettings(max_repair_rounds=2, review=False)
    outcome = await GraphController(root, agent, settings, runner=fast_runner()).run(_approved(root, right))
    assert len(agent.prompts) == 2 and outcome.terminal == "succeeded", outcome.reason
    assert not outcome.doubted_checks
