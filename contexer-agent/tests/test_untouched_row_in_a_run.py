"""A run does not have the app repaired for a value that was never on the page (#404).

The check edits one loan and expects "Rate 0%" of another, which has always said 6%. A program sees that the page said the
same before the change. So the check is doubted: no coding turn is spent on it, and a person is told which text to
correct. The coding agent and the models are scripted; the app, the browser and the checks are real.

What the page said is read before the first turn. Asking the old code afterwards is too late: a change that spoils a row
in a database no snapshot holds spoils it for the old code too, and the run said "it has always said that".
"""

from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.graph import GraphController
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import GOAL, OPEN, SAVE, STUDENT, check, fill, shows
from tests.loop_helpers import fast_runner

pytestmark = pytest.mark.anyio

WRONG = "Balance $20,000 | Rate 0%"
EDIT = [OPEN, fill("Loan name", "q1 atlas"), fill("Loan amount", "8123"), fill("Interest rate", "5.1"), SAVE]
OTHERS = check("others-stay", "The other loan stays as it is", EDIT, [shows("q1 atlas"), shows("Student loan"), shows(WRONG)])
SAVES = check("saves", "Save updates the loan", EDIT, [shows("Balance $8,123 | Rate 5.1%")])


def _project(tmp_path: Path, *checks: dict[str, Any]) -> tuple[Path, Contract | None]:
    root = loan_page.project(tmp_path / "loans")
    if not checks:
        return root, None
    store = ContractStore(root)
    criteria = [{**c, "verification_method": "interactive_test"} for c in checks]
    store.save(Contract.model_validate({"version": 1, "id": "loans", "goal": GOAL, "criteria": criteria}))
    return root, store.approve("loans", by="test")


def _run(root: Path, agent: ScriptedAgent, events: list[str], **kwargs: Any) -> GraphController:
    settings = RunSettings(max_repair_rounds=2, review=False)
    return GraphController(root, agent, settings, runner=fast_runner(), on_event=lambda _kind, said: events.append(said), **kwargs)


async def test_an_approved_check_with_a_value_the_page_never_had_is_not_repaired(tmp_path: Path) -> None:
    root, made = _project(tmp_path, SAVES, OTHERS)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit()}] * 3), list[str]()
    outcome = await _run(root, agent, events).run(made)

    assert len(agent.prompts) == 1, outcome.reason  # nothing was repaired for it
    assert outcome.terminal == "needs_human" and outcome.final is not None
    assert outcome.doubted_checks.keys() == {"loans/others-stay"}
    assert "that none of its steps acts on" in outcome.reason and "said the same before the change" in outcome.reason
    assert (outcome.final.decision.verified, outcome.final.decision.total) == (1, 2)  # nothing was passed or dropped
    # The page was read before the first turn. Nothing went back to the old code for it.
    assert not any("on the code as it was found" in said for said in events)
    # The person sees both texts, and the files of the attempt are the ones that are left.
    [failed] = [r for o in outcome.final.contracts for r in o.verification.criteria_results if r.verdict != "verified"]  # type: ignore[union-attr]
    assert failed.check_result is not None and STUDENT[1] in failed.check_result.outcomes[-1].actual
    assert "Edit Car loan" in (root / "index.html").read_text(encoding="utf-8")


async def test_a_check_drafted_in_the_run_is_compared_with_the_page_it_was_drafted_from(tmp_path: Path) -> None:
    """The page was read before the change, so nothing has to be replayed on the old code."""
    root, _none = _project(tmp_path)
    model = AgentScript(intent=[submit(behaviours=["A loan can be corrected"], checks=[SAVES, OTHERS])] * 3)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit()}] * 3), list[str]()

    outcome = await _run(root, agent, events, model=model, ask=lambda _request: {"approve": True}).run_goal(GOAL)
    assert len(agent.prompts) == 1, outcome.reason
    assert outcome.terminal == "needs_human" and len(outcome.doubted_checks) == 1
    assert not any("replayed once on the code" in said for said in events)


async def test_a_row_the_change_broke_is_repaired(tmp_path: Path) -> None:
    right = check("others-stay", "The other loan stays as it is", EDIT, [shows("q1 atlas"), shows(STUDENT[1])])
    root, made = _project(tmp_path, right)
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit("0%")}, {"index.html": loan_page.with_edit()}]), list[str]()
    outcome = await _run(root, agent, events).run(made)
    assert len(agent.prompts) == 2 and outcome.terminal == "succeeded", outcome.reason
    assert not outcome.doubted_checks


@pytest.mark.parametrize("where", ["site", "file"])
async def test_only_the_app_is_read_before_the_change(tmp_path: Path, where: str) -> None:
    """A check of a contract may name any address. The replay opens none but the app's, and neither does what reads the page before it."""
    asked: list[str] = []

    class Other(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

    private = tmp_path / "private.html"
    private.write_text("<h2>Accounts</h2><ul><li>Bank <b>PRIVATE 4711</b></li><li>Mail <b>PRIVATE 0815</b></li></ul>", encoding="utf-8")
    server = HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}/collect" if where == "site" else private.as_uri()
    root, made = _project(tmp_path, {**OTHERS, "check": {**OTHERS["check"], "steps": [{"action": "goto", "value": address}, *EDIT]}})
    try:
        outcome = await _run(root, ScriptedAgent([{"index.html": loan_page.with_edit()}] * 3), []).run(made)
    finally:
        server.shutdown()
        server.server_close()
    assert asked == [] and outcome.terminal != "succeeded"
    assert not [f for f in root.rglob("*") if f.is_file() and b"PRIVATE" in f.read_bytes()]


# An app whose rows are in a database git ignores. ``SQL`` is what "Save" runs; one without a WHERE sets every rate.
_SERVER = '''import sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs
EDIT = %s
SQL = "%s"
def db():
    c = sqlite3.connect("loans.db"); c.execute("create table if not exists loans(name text, amount int, rate text)")
    if not c.execute("select count(*) from loans").fetchone()[0]:
        c.executemany("insert into loans values(?,?,?)", [("Car loan", 8000, "4.5"), ("Student loan", 20000, "6")]); c.commit()
    return c
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()); c = db()
        c.execute(SQL, {"amount": q["amount"][0], "rate": q["rate"][0], "name": q["name"][0]}); c.commit(); c.close()
        self.send_response(303); self.send_header("Location", "/"); self.end_headers()
    def do_GET(self):
        if self.path != "/": self.send_response(404); self.end_headers(); return
        c = db(); rows = ""
        for name, amount, rate in c.execute("select * from loans"):
            form = f"<details><summary role=button>Edit {name}</summary><form method=post><input type=hidden name=name value='{name}'><label>Loan amount <input name=amount></label><label>Interest rate <input name=rate></label><button>Save</button></form></details>" if EDIT else ""
            rows += f"<div class=row><div><p>{name}</p><p>Balance ${amount:,} | Rate {rate}%%</p></div>{form}</div>"
        c.close(); out = f"<!doctype html><title>Loans</title><h1>Loans</h1><h2>Saved loans</h2><div>{rows}</div>".encode()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers(); self.wfile.write(out)
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''
_RIGHT = "update loans set amount=:amount, rate=:rate where name=:name"
_EVERY_RATE = "update loans set rate=:rate, amount=case when name=:name then :amount else amount end"


@pytest.mark.parametrize("drafted", [True, False])
async def test_a_row_the_change_spoiled_in_a_database_is_repaired(tmp_path: Path, drafted: bool) -> None:
    root = tmp_path / "loans"
    root.mkdir()
    (root / "server.py").write_text(_SERVER % (False, _RIGHT), encoding="utf-8")
    (root / ".gitignore").write_text("*.db\n", encoding="utf-8")
    start = f"[app]\nstart = '\"{Path(sys.executable).as_posix()}\" server.py {{port}}'\nready_timeout = 30\n"
    (root / "contexer.toml").write_text(start, encoding="utf-8")
    steps = [OPEN, fill("Loan amount", "8123"), fill("Interest rate", "5.1"), SAVE]
    right = check("others-stay", "The other loan stays as it is", steps, [shows("Balance $8,123 | Rate 5.1%"), shows(STUDENT[1])])
    agent, events = ScriptedAgent([{"server.py": _SERVER % (True, _EVERY_RATE)}, {"server.py": _SERVER % (True, _RIGHT)}] * 2), list[str]()
    if drafted:
        model = AgentScript(intent=[submit(behaviours=["A loan can be corrected"], checks=[right])] * 3)
        outcome = await _run(root, agent, events, model=model, ask=lambda _request: {"approve": True}).run_goal(GOAL)
    else:
        store = ContractStore(root)
        store.save(Contract.model_validate({"version": 1, "id": "loans", "goal": GOAL, "criteria": [{**right, "verification_method": "interactive_test"}]}))
        outcome = await _run(root, agent, events).run(store.approve("loans", by="test"))
    assert len(agent.prompts) >= 2, outcome.reason
    assert not outcome.doubted_checks and "said the same before" not in outcome.reason


async def test_a_value_that_is_worked_out_again_is_repaired(tmp_path: Path) -> None:
    """The check does not say that the other loan stays as it is, so the page may well have to say something new there."""
    root, made = _project(tmp_path, check("shares", "Every rate is worked out again", EDIT, [shows("q1 atlas"), shows("Balance $20,000 | Rate 3%")]))
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit()}, {"index.html": loan_page.with_edit("3%")}]), list[str]()
    outcome = await _run(root, agent, events).run(made)
    assert len(agent.prompts) == 2 and outcome.terminal == "succeeded", outcome.reason
    assert not outcome.doubted_checks


async def test_a_feature_that_does_nothing_is_repaired_whatever_the_other_row_says(tmp_path: Path) -> None:
    """Nothing the check expects of its own row holds: the app did not do it, and that comes first."""
    root, made = _project(tmp_path, check("others-stay", "Only that loan changes", EDIT, [shows("q1 atlas"), shows(WRONG)]))
    dead = "const b=document.createElement('button');b.textContent='Edit Car loan';document.body.append(b)"
    agent, events = ScriptedAgent([{"index.html": loan_page.with_edit(script=dead)}, {"index.html": loan_page.with_edit()}] * 2), list[str]()
    outcome = await _run(root, agent, events).run(made)
    assert len(agent.prompts) == 2 and outcome.terminal == "needs_human", outcome.reason
