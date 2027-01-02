"""An earlier check that fails on the code as it was found too: what may be said of it, and who decides (issue 370).

The first version of the fix took such a failure for the data's, and let the run end as succeeded. Its review found four
ordinary ways to a wrong app that ended so: a migration that forgets a page, a table made again without its rows, a row
the new form stores and an old page cannot show, and a coding turn that empties a table. Each fails the check on both
codes. The second version took a count that grows on both codes for proof that the checks store the rows; a form that now
stores two rows for one submit does that too. So nothing excuses such a check: the attempt that proved the goal is kept,
and the run ends for a person, always.

And what the question itself may leave behind: a file the app holds open, an app that does not end, a restore that fails, a
run that is killed while the project holds the code as it was found, and a next run that would take the check for one that
always failed, or open an ordinary pull request beside it.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.appserver import RunningApp
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import DevServer
from contexer.appserver.services import ServiceError, Services
from contexer.checkpoint.lock import run_lock
from contexer.checkpoint.shadow import ShadowRepo, SnapshotError
from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.cli.issue_cli import _result_headline
from contexer.contract import Contract, ContractStore
from contexer.contract.unproven import note_approval
from contexer.controller import RunSettings
from contexer.gate.models import GateDecision, RunResult
from contexer.github.handoff import hand_off, left_open_checks, plan_handoff, pull_request_body
from contexer.graph import GraphController, facts, nodes, resume_point
from contexer.graph.baseline_reuse import not_judged_since
from contexer.graph.resume_point import FilesNotPutBack, left_asking
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import CriterionResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.test_false_regression import (
    FOUND,
    IN_AN_ATTEMPT,
    KNOWN,
    STORES,
    _app,
    _Asks,
    _failure,
    _no_page,  # noqa: F401 - a fixture every test here needs
    _packages,
    _run,
    _text,
)
from tests.test_handoff import FakeGitHub, git
from tests.test_stale_server import KEEPS, LEAK, SERVER, _check, _contract, _result

ASKING = "asking.json"

# An app with its rows in a SQLite file that git ignores. A page that raises is answered with 500, as a server does.
HEAD = """
import http.server, pathlib, socketserver, sqlite3, sys
root = pathlib.Path(__file__).parent
with open(root.parent / "starts.log", "a") as f:
    f.write("start\\n")
def db():
    return sqlite3.connect(root / "app.db", isolation_level=None)
def columns():
    return [c[1] for c in db().execute("pragma table_info(tasks)")]
def titles():
    try:
        return [r[0] for r in db().execute("select title from tasks")]
    except sqlite3.Error:
        return []
"""
TAIL = """
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            code, body = 200, PAGES.get(self.path, lambda: "home")()
        except Exception:
            code, body = 500, "Internal Server Error"
        self.send_response(code)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())
    def log_message(self, *args):
        pass
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""
MADE = 'db().execute("create table if not exists tasks(title)")'
SHOWS_MILK = '"new" if "Milk" in titles() else "Milk not visible"'
UNLESS_UNTITLED = '"new" if "Milk" in titles() and None not in titles() else "Milk not visible"'
NEEDS_TITLES = '"new" if "milk" in [t.lower() for t in titles()] else "Milk not visible"'
ADDS_EGGS = 'db().execute("insert into tasks(title) values(\'Eggs\')")'
TAKES_THEM_BACK = 'db().execute("delete from tasks where rowid = (select max(rowid) from tasks)")'
WITHOUT_EGGS = '"new" if "Eggs" not in titles() else "Milk not visible"'
# What the check of the earlier page expects in these apps: Milk in the list.
NAMES_MILK = 'text of list "Tasks" contains "Milk"'


def _server(greets: str = '"old"', keeps: str = SHOWS_MILK, at_start: str = MADE) -> str:
    return f'{HEAD}\n{at_start}\nPAGES = {{"/greets": lambda: {greets}, "/keeps": lambda: {keeps}}}\n{TAIL}'


def _then(statement: str, shown: str = "new") -> str:
    """A page that changes the data, and then shows ``shown``."""
    return f'[db().execute("{statement}"), "{shown}"][1]'


def _with_rows(root: Path, server: str, extra: str = "") -> tuple[Path, tuple[Contract, Contract]]:
    """The app on ``server``, with a person's one row in its database."""
    project, contracts = _app(root, extra=extra, server=server)
    (project / ".gitignore").write_text("*.db\nnode_modules/\n", encoding="utf-8")
    held = sqlite3.connect(project / "app.db", isolation_level=None)
    held.execute("create table tasks(title)")
    held.execute("insert into tasks values('Milk')")
    held.close()
    return project, contracts


class _Empties(ScriptedAgent):
    """A coding agent that also empties the table, as the one of the live run did."""

    async def run_turn(self, project: Any, *args: Any, **kwargs: Any) -> Any:
        held = sqlite3.connect(Path(project) / "app.db", isolation_level=None)
        held.execute("delete from tasks")
        held.close()
        return await super().run_turn(project, *args, **kwargs)


# What each wrong app was, what the change makes of it, and the agent that wrote it.
WRONG: dict[str, tuple[str, str, type[ScriptedAgent]]] = {
    "a migration renames the column and the earlier page is forgotten": (
        _server(),
        _server('"new"', at_start='if "title" in columns(): db().execute("alter table tasks rename column title to name")'),
        ScriptedAgent,
    ),
    "the table is dropped and made again": (
        _server(),
        _server('"new"', at_start='if "due" not in columns(): db().execute("drop table tasks"); db().execute("create table tasks(title, due)")'),
        ScriptedAgent,
    ),
    "the new form stores a row the earlier page cannot show": (
        _server(keeps=UNLESS_UNTITLED),
        _server(_then("insert into tasks values(null)"), keeps=UNLESS_UNTITLED),
        ScriptedAgent,
    ),
    "the coding turn empties the table": (_server(), _server('"new"'), _Empties),
    # The check adds a row and deletes it. With the change it stays, and it is there for the code as it was found too.
    "the change no longer deletes a row": (
        _server(keeps=f"[{ADDS_EGGS}, {TAKES_THEM_BACK}, {WITHOUT_EGGS}][2]"),
        _server('"new"', keeps=f"[{ADDS_EGGS}, {WITHOUT_EGGS}][1]"),
        ScriptedAgent,
    ),
}


async def _wrong(root: Path, name: str, **kwargs: Any) -> tuple[Path, tuple[Contract, Contract], Any]:
    old, new, agent = WRONG[name]
    project, contracts = _with_rows(root, old)
    ran = await _run(project, contracts, [{"server.py": new}], agent=agent([{"server.py": new}]), expects=NAMES_MILK, **kwargs)
    return project, contracts, ran


# -- a wrong app is not a success, and the attempt stays --------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("name", WRONG)
async def test_a_check_that_fails_on_both_codes_is_left_to_a_person_with_the_attempt_kept(tmp_path: Path, name: str) -> None:
    project, contracts, ran = await _wrong(tmp_path, name)
    outcome = ran.outcome

    assert outcome.terminal == "needs_human", outcome.reason
    # The attempt that proved the goal is the one that is left, and no turn was spent on the check.
    assert outcome.best_attempt == 1 and [a.reverted_to for a in outcome.attempts] == [None] and len(ran.prompts) == 1
    assert _text(project, "server.py") == WRONG[name][1] and _check(_result(outcome, 1), "greeting/greets").passed
    assert outcome.not_judged == [KEEPS] and outcome.regressions == {}
    # The check, what it saw on both codes, and what to look at.
    assert "a person has to decide" in outcome.reason and KEEPS in outcome.reason and outcome.reason.count("Milk not visible") == 2
    for look in ("migration", "a table made again", "a coding turn", "rows the change no longer removes", "a delete that no longer deletes"):
        assert look in outcome.reason, look
    assert "[app] reset in contexer.toml" in outcome.reason and "avoids this question" in outcome.reason
    assert outcome.final.decision.outcome == "needs_action" and list(outcome.final.decision.fails_as_found) == [KEEPS]

    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    body = pull_request_body(outcome, contracts[0])
    top = "\n".join(body.splitlines()[:3])
    assert top.startswith("⚠️") and KEEPS in top and "a person has to decide" in top
    for said in (*ran.said, outcome.reason, report, body):
        # Only what is known is said. That the change is not why, or that the data is what changed, is not known.
        for claim in ("change is not why", "data is what changed", "the data is not why", "because of the data"):
            assert claim not in said, claim


@pytest.mark.anyio
async def test_a_server_error_on_the_code_as_it_was_found_is_no_answer(tmp_path: Path) -> None:
    """A row without a title: the earlier page answers 500 on both codes, and 500 says nothing of why."""
    project, contracts = _with_rows(tmp_path, _server(keeps=NEEDS_TITLES))
    ran = await _run(project, contracts, [{"server.py": _server(_then("insert into tasks values(null)"), keeps=NEEDS_TITLES)}], rounds=0, expects=NAMES_MILK)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    assert "GET /keeps 500" in ran.found[0] and "no answer" in ran.found[0]


def _counts(added: int, holds: int) -> str:
    """A page that stores ``added`` tasks each time it is shown, and is right when there are ``holds`` then: a check that adds one."""
    return f"[[{ADDS_EGGS} for _ in range({added})], (lambda n: 'new' if n == {holds} else '%d tasks' % n)(len(titles()))][1]"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("found", "change", "holds", "saw"),
    [
        # The review of the second version: 4, 6 and 8 on the change, then 9 and 10 on the code as it was found.
        pytest.param(1, 2, 2, ("8 tasks", "10 tasks"), id="two rows for one submit"),
        # Nothing is wrong here: each replay of the check leaves the row it added. No number tells it from the one above.
        pytest.param(1, 1, 2, ("5 tasks", "7 tasks"), id="a row for each replay"),
    ],
)
async def test_a_count_that_grows_on_both_codes_excuses_nothing(
    tmp_path: Path, found: int, change: int, holds: int, saw: tuple[str, str]
) -> None:
    project, contracts = _with_rows(tmp_path, _server(keeps=_counts(found, holds)))
    turn = {"server.py": _server('"new"', keeps=_counts(change, holds))}
    ran = await _run(project, contracts, [turn], expects=f'text of list "Tasks" equals "{holds} tasks"')

    assert ran.outcome.terminal == "needs_human", ran.outcome.reason
    assert ran.outcome.best_attempt == 1 and _text(project, "server.py") == turn["server.py"] and len(ran.prompts) == 1
    assert ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}
    assert "a person has to decide" in ran.outcome.reason and all(said in ran.outcome.reason for said in saw), ran.outcome.reason


class _Near(_Asks):
    """What the live run saw: no element with the text of the check, and beside it the closest ones the page has."""

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        if not seen.passed:
            said, seen.outcomes[0].actual = seen.outcomes[0].actual, "<no matching element>"
            wanted = "0 rows" if said.endswith("rows") else cid
            seen.outcomes[0].description, seen.missing_target = f'text "{wanted}" is visible', f'text "{wanted}"'
            seen.near = f'no text "{wanted}" on the page; closest: a p with text "{said}"'
        return seen


@pytest.mark.anyio
async def test_a_check_of_the_goal_is_never_set_aside(tmp_path: Path) -> None:
    """The goal changes a count itself: 7 entries, not 5. The agent makes 9 of it, and the code as it was found is asked about
    an earlier check beside it. The goal's own check failed before the change too, and that excuses nothing.
    """
    project, contracts = _app(tmp_path)
    (project / "greets.txt").write_text("5 entries", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "9 entries"}], rounds=0, goal='text of heading "greets" equals "7 entries"')

    assert ran.outcome.terminal == "failed_checks" and not _check(_result(ran.outcome, 1), "greeting/greets").passed
    assert ran.outcome.not_judged == list(ran.outcome.final.decision.fails_as_found) == [KEEPS]  # it was asked, for this one alone
    assert {text for ask, text in ran.on_disk.items() if ask.startswith("greets:")} == {"9 entries"}


@pytest.mark.anyio
async def test_the_two_checks_of_the_live_run_keep_the_attempt_and_both_are_left_to_a_person(tmp_path: Path) -> None:
    """One counted the rows ("3 symptoms logged"), the other looked for "No symptoms logged". The run of the issue ends for a
    person as well: what it lost, the attempt that proved the whole goal, is kept, and no turn is spent on either.
    """
    server = STORES.replace("            body = f\"{held} rows\".encode()", "            body = f\"{held} rows\".encode()\n        if self.path == \"/adds\" and held:\n            body = b\"Symptoms\"")
    assert server != STORES
    project, contracts = _app(tmp_path, server=server)
    (project / "adds.txt").write_text("new", encoding="utf-8")
    none_yet = _contract(ContractStore(project), "noted", "adds")
    ran = await _run(project, (*contracts, none_yet), [{"greets.txt": "new"}, {"notes.txt": "x"}], base=_Near)

    assert ran.outcome.best_attempt == 1 and _text(project) == "new" and len(ran.prompts) == 1
    assert sorted(ran.outcome.not_judged) == sorted(ran.outcome.final.decision.fails_as_found) == [KEEPS, "noted/adds"]
    assert ran.outcome.terminal == "needs_human" and ran.outcome.regressions == {}
    [asked] = re.findall(r"a person has to decide about ([^.]+)\.", ran.outcome.reason)
    assert sorted(asked.split(", ")) == [KEEPS, "noted/adds"]


@pytest.mark.anyio
async def test_a_repair_a_review_asked_for_that_leaves_a_check_to_a_person_is_undone(tmp_path: Path) -> None:
    """Attempt 1 passed everything. The review asked for a repair, and since then an earlier check fails, on the code as it
    was found too. A review can ask for more, it cannot take a pass away: that holds when nobody can say what broke it.
    """
    project, contracts = _app(tmp_path, server=STORES.replace('if self.path == "/greets" or', "if"))

    def rows_come(ask: str) -> None:
        if ask == "keeps:3":  # once before the first turn, once in attempt 1, and now in the repair
            (tmp_path / "rows").write_text("x", encoding="utf-8")

    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "key.js": LEAK}, {"key.js": "// none\n"}]
    ran = await _run(project, contracts, turns, review=True, before=rows_come)

    assert _check(_result(ran.outcome, 1), KEEPS).passed and not _check(_result(ran.outcome, 2), KEEPS).passed
    assert ran.outcome.best_attempt == 1 and ran.outcome.attempts[1].reverted_to == 1 and _text(project, "key.js") == LEAK
    assert ran.outcome.terminal == "succeeded" and ran.outcome.not_judged == [] and ran.outcome.regressions == {}, ran.outcome.reason
    assert KEEPS in ran.outcome.attempts[1].note and "went back to attempt 1" in ran.outcome.attempts[1].note
    # It is not forgotten: said beside the pass, and to the next run.
    assert any(KEEPS in said and "another attempt" in said for said in ran.outcome.caveats)
    assert ran.outcome.not_judged_since == {KEEPS: ran.outcome.run_id}


class _SignsOut(_Asks):
    """The app ends the session of the asks in ``limited``, where the other stand-in answers them 429."""

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        return CheckResult(criterion_id=cid, passed=False, signed_out="/login") if seen.rate_limited else seen


STOPPED_IN_2 = {"keeps:3", "keeps:4"}  # once before the first turn, once in attempt 1, and now in the repair and its last replay


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("base", "why"),
    [(_Asks, "the app limited the replay's requests (429 on /keeps)"), (_SignsOut, "the replay was signed out: the browser was on /login")],
    ids=["429", "signed out"],
)
async def test_a_repair_a_review_asked_for_that_the_app_did_not_let_be_checked_broke_nothing(tmp_path: Path, base: type[_Asks], why: str) -> None:
    """It is undone, since nothing was seen of it. Who reads "broke a check" looks for a fault that is not there (#473)."""
    project, contracts = _app(tmp_path, server=SERVER)
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "key.js": LEAK}, {"key.js": "// none\n"}]
    ran = await _run(project, contracts, turns, review=True, limited=STOPPED_IN_2, base=base)

    assert _check(_result(ran.outcome, 2), KEEPS).limited
    assert ran.outcome.terminal == "succeeded" and ran.outcome.best_attempt == 1, ran.outcome.reason
    assert ran.outcome.attempts[1].reverted_to == 1 and _text(project, "key.js") == LEAK
    note = ran.outcome.attempts[1].note
    for said in (note, ran.outcome.reason):
        assert f"could not be checked: {why} ({KEEPS})" in said and "broke" not in said, said
        # It stayed signed in on the attempt that passed. A rate limit says nothing of the repair.
        assert ("the check passed on attempt 1, so the repair may be why" in said) is (base is _SignsOut), said
    assert "went back to attempt 1" in note and note in ran.said

    # A sign-in Contexer itself doubts is none that worked.
    failed, signed_in = (_result(ran.outcome, n).model_copy(update=u) for n, u in ((2, {"sign_in_failed": "no"}), (1, {"sign_in_tries": 1})))
    assert "it worked on attempt 1, so the repair may be why" in facts.repair_not_checked(failed, signed_in, 1)
    assert "worked" not in facts.repair_not_checked(failed, signed_in.model_copy(update={"sign_in_doubt": "It may not have worked."}), 1)


@pytest.mark.anyio
async def test_a_repair_a_review_asked_for_after_which_contexer_cannot_sign_in_broke_no_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No check ran, so none is said to be broken (#473). With a real sign-in: ``test_sign_in_after_turn.py``."""
    real = nodes.measured

    async def measured(ctx: Any, n: int, *args: Any) -> RunResult:
        result = await real(ctx, n, *args)
        if n == 2:
            decision = GateDecision(outcome="error", reasons=["the sign-in failed"])
            return result.model_copy(update={"contracts": [], "decision": decision, "sign_in_failed": "no button"})
        return result

    monkeypatch.setattr(nodes, "measured", measured)
    project, contracts = _app(tmp_path, server=SERVER)
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "key.js": LEAK}, {"key.js": "// none\n"}]
    ran = await _run(project, contracts, turns, review=True)

    assert ran.outcome.terminal == "succeeded" and ran.outcome.attempts[1].reverted_to == 1, ran.outcome.reason
    for said in (ran.outcome.attempts[1].note, ran.outcome.reason):
        assert "could not be checked: Contexer could not sign in (no button)" in said and "broke" not in said, said


@pytest.mark.anyio
@pytest.mark.parametrize("limited", [set(), {"greets:2", "greets:3"}], ids=["alone", "beside one the app stopped"])
async def test_a_repair_a_review_asked_for_that_breaks_a_check_is_still_said_to(tmp_path: Path, limited: set[str]) -> None:
    project, contracts = _app(tmp_path, server=SERVER)
    turns: list[dict[str, str | None]] = [{"greets.txt": "new", "key.js": LEAK}, {"key.js": "// none\n", "keeps.txt": "gone"}]
    ran = await _run(project, contracts, turns, review=True, limited=limited)

    assert ran.outcome.terminal == "succeeded" and ran.outcome.attempts[1].reverted_to == 1, ran.outcome.reason
    assert "asked for broke a check; went back to attempt 1" in ran.outcome.attempts[1].note
    assert "could not be checked" not in ran.outcome.reason


class _TimesOut(ScriptedAgent):
    """A coding agent that is stopped at its time limit, with its files written."""

    async def run_turn(self, *args: Any, **kwargs: Any) -> Any:
        return (await super().run_turn(*args, **kwargs)).model_copy(update={"status": "timeout"})


@pytest.mark.anyio
async def test_what_a_run_does_not_know_is_said_when_it_is_left_to_a_person_too(tmp_path: Path) -> None:
    """Beside "succeeded" a coding turn that was cut off is named, and so are flaky and stubbed checks. Who has to decide
    about an earlier check, and may merge the work, reads them as well.
    """
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [], agent=_TimesOut([{"greets.txt": "new"}]))

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    [caveat] = ran.outcome.caveats
    assert "stopped at its time limit" in caveat and ran.outcome.reason.count(caveat) == 1
    assert f"⚠️ {caveat}" in pull_request_body(ran.outcome, contracts[0]).splitlines()
    assert caveat in (Path(ran.outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert caveat in _result_headline(ran.outcome, None, None)[1]  # the comment on the issue


# -- what stands in the pull request ----------------------------------------------------------------------------------------------


def _on_github(root: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project in git, with a remote that takes a push."""
    git(root, "init", "--quiet", "--bare", str(root / "remote.git"))
    git(project, "init", "--quiet", "-b", "main")
    for name, value in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(project, "config", name, value)
    git(project, "add", "-A", "--", ".", ":!.contexer/contracts")
    git(project, "commit", "--quiet", "-m", "the app")
    git(project, "remote", "add", "origin", str(root / "remote.git"))
    git(project, "push", "--quiet", "-u", "origin", "main")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/todo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")


@pytest.mark.anyio
async def test_the_pull_request_is_a_draft_with_the_check_at_the_top(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old, new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _with_rows(tmp_path, old)
    _on_github(tmp_path, project, monkeypatch)
    plan = plan_handoff(project)
    ran = await _run(project, contracts, [{"server.py": new}])

    assert ran.outcome.terminal == "needs_human", ran.outcome.reason
    github = FakeGitHub()
    handoff = hand_off(plan, ran.outcome, contracts[0], client_factory=github.factory)
    assert handoff is not None and handoff.is_pull_request and handoff.draft and github.pulls[0]["draft"] is True
    top = "\n".join(github.pulls[0]["body"].splitlines()[:5])
    assert KEEPS in top and "also fails on the code as it was found" in top


@pytest.mark.anyio
@pytest.mark.parametrize("settled", [False, True], ids=["it still fails", "it passes again"])
async def test_the_pull_request_of_the_next_run_is_a_draft_until_the_check_is_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settled: bool
) -> None:
    """The next run finds the check failing before its first turn, so it succeeds beside it. Running again would be the way
    around the person who has to decide, were its pull request an ordinary one.
    """
    old, new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _with_rows(tmp_path, old)
    _on_github(tmp_path, project, monkeypatch)
    first = await _run(project, contracts, [{"server.py": new}])
    assert first.outcome.terminal == "needs_human", first.outcome.reason
    git(project, "commit", "--quiet", "-a", "-m", "the work of that run")
    git(project, "push", "--quiet", "origin", "main")
    if settled:  # a person put the row back that the change had lost
        held = sqlite3.connect(project / "app.db", isolation_level=None)
        held.execute("insert into tasks(title) values('Milk')")
        held.close()
    plan = plan_handoff(project)
    ran = await _run(project, contracts, [{"notes.txt": "x"}])

    assert ran.outcome.terminal == "succeeded" and ran.outcome.stale == ([] if settled else [KEEPS]), ran.outcome.reason
    github = FakeGitHub()
    handoff = hand_off(plan, ran.outcome, contracts[0], client_factory=github.factory)
    assert handoff is not None and handoff.is_pull_request
    assert handoff.draft is not settled and github.pulls[0]["draft"] is not settled
    said = f"run {first.outcome.run_id} left {KEEPS} to a person, and nobody has settled it"
    for text in (handoff.note, github.pulls[0]["body"]):
        assert (said in text) is not settled, text


async def _repaired_by_the_next_run(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, tuple[Contract, Contract], str, Any, bool]:
    """A run that left a check to a person and was merged, and the next, whose own change makes the check pass. The app, its
    contracts, the first run's name, what the second ended as, and whether its pull request is a draft."""
    old, new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _with_rows(root, old)
    _on_github(root, project, monkeypatch)
    first = await _run(project, contracts, [{"server.py": new}])
    assert first.outcome.terminal == "needs_human", first.outcome.reason
    git(project, "commit", "--quiet", "-a", "-m", "the work of that run")
    git(project, "push", "--quiet", "origin", "main")
    plan = plan_handoff(project)
    second = await _run(project, contracts, [{"server.py": new.replace(SHOWS_MILK, '"new"')}])  # the page, and not the rows
    github = FakeGitHub()
    handoff = hand_off(plan, second.outcome, contracts[0], client_factory=github.factory)
    assert handoff is not None and handoff.is_pull_request
    return project, contracts, first.outcome.run_id, second.outcome, handoff.draft


@pytest.mark.anyio
async def test_a_run_whose_own_change_makes_the_check_pass_opens_an_ordinary_pull_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It leaves nothing open in what it hands over. Its record still names the run that did: this work may never land."""
    _project, _contracts, first, outcome, draft = await _repaired_by_the_next_run(tmp_path, monkeypatch)

    assert outcome.terminal == "succeeded" and outcome.stale == [] and draft is False, outcome.reason
    assert outcome.not_judged_since == {KEEPS: first}
    assert json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))["not_judged_since"] == {KEEPS: first}


@pytest.mark.anyio
async def test_a_check_that_passed_only_in_work_that_never_landed_is_still_left_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The pull request of the second run is closed, and the third starts from main, where the check fails as before."""
    project, contracts, first, _outcome, _draft = await _repaired_by_the_next_run(tmp_path, monkeypatch)
    git(project, "switch", "--quiet", "main")
    ContractStore(project).save(contracts[0])  # it is in that branch, and went with it
    plan = plan_handoff(project)
    ran = await _run(project, contracts, [{"notes.txt": "x"}])

    assert ran.outcome.terminal == "succeeded" and ran.outcome.stale == [KEEPS], ran.outcome.reason
    github = FakeGitHub()
    handoff = hand_off(plan, ran.outcome, contracts[0], client_factory=github.factory)
    assert handoff is not None and handoff.draft and github.pulls[0]["draft"] is True
    assert f"run {first} left {KEEPS} to a person, and nobody has settled it" in github.pulls[0]["body"]


# -- a later attempt is held to what the code as it was found showed ----------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_one_attempt_broke_and_the_next_repaired_is_not_charged_for_the_rows_that_are_left(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "broken"}, {"keeps.txt": "new"}])

    assert _result(ran.outcome, 1).decision.regressions == {KEEPS: 1}
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}, ran.outcome.reason
    assert ran.outcome.best_attempt == 2 and len(ran.found) == 1
    assert ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + FOUND + KNOWN  # not asked again: what it showed was kept


@pytest.mark.anyio
async def test_a_check_that_passed_there_is_never_set_aside_afterwards(tmp_path: Path) -> None:
    """Rows that come with a later attempt excuse nothing: that is what keeps an agent from writing or deleting some to get out."""
    project, contracts = _app(tmp_path, server=STORES.replace('if self.path == "/greets" or', 'if (self.path == "/greets" and body == b"new") or'))
    ran = await _run(project, contracts, [{"keeps.txt": "broken"}, {"keeps.txt": "new", "greets.txt": "new"}])

    assert f"{KEEPS} passes on the code as it was found" in ran.found[0] and len(ran.found) == 1
    assert "rows" in _check(_result(ran.outcome, 2), KEEPS).outcomes[0].actual
    assert ran.outcome.terminal == "failed_checks" and KEEPS in ran.outcome.regressions and ran.outcome.not_judged == []


@pytest.mark.anyio
async def test_a_number_the_change_made_larger_than_it_is_there_is_not_excused_by_a_still_larger_one(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "99 rows"}, {"keeps.txt": "120 rows"}])

    assert "another reason" in ran.found[0]
    assert ran.outcome.terminal == "failed_checks" and KEEPS in ran.outcome.regressions and ran.outcome.not_judged == []


@pytest.mark.anyio
async def test_it_is_asked_on_a_last_attempt_that_fails_the_goal_too_so_it_is_not_called_a_regression(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "wrong"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {} and ran.outcome.not_judged == [KEEPS]
    assert ran.starts == 1 + 1 + 1 and len(ran.found) == 1


# -- the same failure, and more of the same -------------------------------------------------------------------------------------------


def test_the_closest_elements_are_part_of_a_failure() -> None:
    """A button the change renamed and a row too many are both "no matching element"."""

    def words(near: str) -> str:
        return facts.failure_words(_failure("<no matching element>", near=near))

    renamed, missing = (words(f'no button "Delete Milk" on the page; closest: button "{name}"') for name in ("Remove Milk", "Delete Bread"))
    assert renamed != missing and not facts.same_failure(renamed, missing)


@pytest.mark.parametrize(
    ("then", "now", "same"),
    [
        ("not visible", "not visible", True),
        ("3 rows", "14 rows", True),
        ("14 rows", "3 rows", False),  # rows the checks store only become more
        ("3 rows", "broken", False),
        ("2 of 5 rows", "3 of 4 rows", False),
    ],
)
def test_numbers_make_the_same_failure_only_when_none_became_less(then: str, now: str, same: bool) -> None:
    assert facts.same_failure(facts.failure_words(_failure(then)), facts.failure_words(_failure(now))) is same


def _seen(**doubt: bool) -> CriterionResult:
    missed = ExpectationOutcome(description='text "Milk" is hidden', passed=False, actual="still visible", **doubt)
    return _ended(CheckResult(criterion_id="count", passed=False, outcomes=[missed]))


def test_a_failure_a_rule_doubts_and_one_that_nothing_excuses_are_two() -> None:
    """The page may be right about the one (#346, #350), so neither says anything of the other. With the same doubt it is one."""
    plain, held, untold = _seen(), _seen(held_before=True), _seen(not_told=True)
    words = [facts.failure_words(r) for r in (plain, held, untold)]
    assert [[facts.same_failure(then, now) for now in words] for then in words] == [[True, False, False], [False, True, False], [False, False, True]]
    # Who decides about it reads the doubt.
    assert [("the page may be right" in facts.what_it_saw(r)) for r in (plain, held, untold)] == [False, True, True]


def _doubted(*codes: str) -> type[_Asks]:
    """Runs whose earlier check, where it fails, fails in a way a rule doubts on ``codes``: what `greets.txt` says there."""

    class Doubted(_Asks):
        def _ask(self, url: str, cid: str) -> CheckResult:
            seen = super()._ask(url, cid)
            if cid == "keeps" and not seen.passed and _text(type(self).project) in codes:
                seen.outcomes[0].held_before = True
            return seen

    return Doubted


@pytest.mark.anyio
async def test_a_check_in_doubt_on_both_codes_is_left_to_a_person_with_the_doubt(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], base=_doubted("old", "new"))

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}
    assert ran.outcome.reason.count("the page may be right") == 2 and len(ran.prompts) == 1, ran.outcome.reason


@pytest.mark.anyio
@pytest.mark.parametrize("doubted_on", ["new", "old"], ids=["on the change alone", "on the code as it was found alone"])
async def test_a_check_in_doubt_on_one_code_alone_is_not_excused_by_the_other(tmp_path: Path, doubted_on: str) -> None:
    """It is a regression and is repaired as one, doubted or not: it passed before the change, so a page did pass it."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "x"}], base=_doubted(doubted_on))

    assert "another reason" in ran.found[0] and ran.outcome.not_judged == []
    assert ran.outcome.terminal == "failed_checks" and KEEPS in ran.outcome.regressions and len(ran.prompts) == 2, ran.outcome.reason
    assert not any("the page may be right" in prompt for prompt in ran.prompts)


# A list on a page, once with the rows the change has and once with those the code as it was found has.
MILK = ["Milk", "Milk, fresh", "Milk (2)", "Milk for Ann", "Milk, half"]
LISTED = {"kind": "count", "target": {"role": "listitem"}}
DONE = {"kind": "count", "target": {"role": "button", "name": "Done"}, "within": {"role": "listitem"}}


def _page(rows: list[str]) -> str:
    items = "".join(f"<li>{row}</li>" for row in rows)
    return f'<!doctype html><html><head><title>Tasks</title><link rel="icon" href="data:,"></head><body><ul>{items}</ul></body></html>'


def _buttons(**rows: int) -> list[str]:
    return [f"{name} {'<button>Done</button>' * n}" for name, n in rows.items()]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("expects", "here", "there", "same"),
    [
        # One row more is another number and other names, in a list that says its rows in another order too. Of the two codes
        # either may have more: the checks add rows between the replays, and an app may show only the last few.
        pytest.param({**LISTED, "min": 1, "max": 1}, MILK[:3], MILK[1:], True, id="more there"),
        pytest.param({**LISTED, "min": 1, "max": 1}, MILK[1:], MILK[:3], True, id="more here"),
        pytest.param({**LISTED, "max": 2}, MILK[1:], MILK[:3], True, id="at most"),
        pytest.param({**LISTED, "min": 9}, MILK[1:], MILK[:3], True, id="at least"),
        pytest.param({**DONE, "min": 1, "max": 1}, _buttons(Milk=1, Eggs=3), _buttons(Tea=2, Milk=1, Eggs=2), True, id="in each"),
        # A row that is gone is not a row too many.
        pytest.param({**LISTED, "min": 2, "max": 2}, MILK[:1], MILK[:3], False, id="too few here, too many there"),
        pytest.param({**LISTED, "min": 2, "max": 2}, [], MILK[:3], False, id="none here, too many there"),
        pytest.param({**DONE, "min": 1, "max": 1}, _buttons(Milk=1, Eggs=0), _buttons(Milk=1, Eggs=2), False, id="too few in one, too many in one"),
        pytest.param({**DONE, "min": 1, "max": 1}, [], _buttons(Milk=2), False, id="nothing to count in"),
    ],
)
async def test_a_count_fails_in_the_same_way_whatever_the_number_and_the_names_are(
    tmp_path: Path, expects: dict[str, Any], here: list[str], there: list[str], same: bool
) -> None:
    """On a real page, in the words the runner has today: a later version names the elements it counted (#321)."""
    (tmp_path / "here.html").write_text(_page(here), encoding="utf-8")
    (tmp_path / "there.html").write_text(_page(there), encoding="utf-8")
    runner = CheckRunner(action_timeout=1.0, expect_timeout=1.0, replay_failed=False)
    words: list[str] = []
    with StaticAppServer(tmp_path) as server:
        for page in ("here.html", "there.html"):
            [seen] = await runner.run(f"{server.url.rstrip('/')}/{page}", [("count", Check.model_validate({"expect": [expects]}))])
            assert not seen.passed and not seen.blocked, seen.summary()
            words.append(facts.failure_words(_ended(seen)))
    assert facts.same_failure(*words) is same, words


def _ended(seen: CheckResult) -> CriterionResult:
    return CriterionResult(criterion_id="count", description="", passed=False, evidence=seen.summary(), method="assertion", check_result=seen)


@pytest.mark.parametrize(
    ("expects", "here", "there", "same"),
    [
        ('exactly 1 × listitem "Milk"', '3 matching: listitem "Milk", listitem "Milk 2", listitem "Milk 3"', '2 matching: listitem "Milk", listitem "Milk 4"', True),
        ('at most 2 × text "Milk"', '12 matching: li "Milk", li "3 matching", and 10 more', '3 matching: li "Milk", li "Milk", li "Milk"', True),
        ("exactly 1 × strong in each listitem", 'item 1 of 3 has 5: strong "a", em "b" ("Milk")', 'item 2 of 2 has 2: strong "c" ("Eggs")', True),
        ('exactly 2 × button "Delete"', '1 matching: button "Delete"', '3 matching: button "Delete", button "Delete", button "Delete"', False),
        ('exactly 1 × button "Delete"', "0 matching", '2 matching: button "Delete", button "Delete"', False),
        # Not a count, though it says one: what the page reads is all there is to go by.
        ('text of list "Tasks" equals "exactly 1 × Milk"', '"3 matching: Milk"', '"3 matching: Eggs"', False),
    ],
)
def test_so_does_a_count_that_names_what_it_counted(expects: str, here: str, there: str, same: bool) -> None:
    """The words of the version that names them, given here by hand: the test above gets them from the runner once it says them."""
    words = [
        facts.failure_words(_ended(CheckResult(criterion_id="c", passed=False, outcomes=[ExpectationOutcome(description=expects, passed=False, actual=saw)])))
        for saw in (here, there)
    ]
    assert facts.same_failure(*words) is same, words


# -- the files of the two codes ----------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_app_and_its_services_are_stopped_before_the_files_change_and_before_they_are_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = free_port()
    service = f"[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" server.py {{port}}'\ncwd = \"worker\"\nport = {port}\n"
    project, contracts = _app(tmp_path, extra=service)
    (project / "worker").mkdir()
    (project / "worker" / "server.py").write_text(SERVER, encoding="utf-8")
    log: list[str] = []

    def noted(owner: Any, name: str, word: str) -> None:
        was = getattr(owner, name)

        def called(self: Any, *args: Any, **kwargs: Any) -> Any:
            log.append(word)
            return was(self, *args, **kwargs)

        monkeypatch.setattr(owner, name, called)

    noted(DevServer, "start", "app starts")
    noted(DevServer, "stop", "app stops")
    noted(Services, "start", "services start")
    noted(Services, "stop", "services stop")
    noted(ShadowRepo, "restore", "files")
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    changes = [i for i, word in enumerate(log) if word == "files"]
    assert len(changes) == 2
    for i in changes:
        since_a_start = log[max(k for k in range(i) if log[k].endswith(("starts", "start"))) + 1 : i]
        assert {"app stops", "services stop"} <= set(since_a_start), log


@pytest.mark.anyio
async def test_a_changed_file_the_app_holds_open_does_not_end_the_run(tmp_path: Path) -> None:
    """On Windows a file a program has open cannot be replaced. Elsewhere it can, and this passes without a stop."""
    server = STORES.replace("root = pathlib.Path(__file__).parent", "root = pathlib.Path(__file__).parent\nHELD = open(root / 'words.txt')", 1)
    project, contracts = _app(tmp_path, server=server)
    (project / "words.txt").write_text("a", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "new", "words.txt": "b"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    assert (_text(project), _text(project, "words.txt")) == ("new", "b")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("which", "terminal", "aside"),
    [
        pytest.param(1, "failed_checks", [], id="before the files are changed"),
        pytest.param(2, "needs_human", [KEEPS], id="before they are put back"),
    ],
)
async def test_an_app_that_does_not_end_is_no_failure_of_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: int, terminal: str, aside: list[str]
) -> None:
    """A process may outlive its kill for the seconds Contexer waits. Before the question no file is changed then, and after it
    the files are put back all the same: either way they are the attempt's and the run goes on.
    """
    stop, calls = RunningApp.stop, []

    def stops(self: RunningApp) -> None:
        calls.append(1)
        if len(calls) == which:
            self.files_changed = True
            raise subprocess.TimeoutExpired(["python", "server.py", "--password=hunter2"], 5)
        stop(self)

    monkeypatch.setattr(RunningApp, "stop", stops)
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0)

    assert ran.outcome.terminal == terminal and ran.outcome.not_judged == aside, ran.outcome.reason
    assert _text(project) == "new" and not list(project.glob(f".contexer/runs/*/{ASKING}"))
    assert ("could not be asked" in ran.found[0]) is (which == 1)
    assert any("did not end" in said for said in ran.said) and not any("hunter2" in said for said in ran.said)


def test_the_services_are_stopped_when_the_app_does_not_end() -> None:
    log: list[str] = []

    def stays() -> None:
        raise subprocess.TimeoutExpired("npm run dev", 5)

    server: Any = SimpleNamespace(stop=stays)
    services: Any = SimpleNamespace(stop=lambda: log.append("services"))
    app = RunningApp(url="x", kind="dev", server=server, services=services)
    with pytest.raises(subprocess.TimeoutExpired):
        app.stop()
    assert log == ["services"] and app.files_changed


def _with_a_database(root: Path) -> tuple[Path, tuple[Contract, Contract]]:
    """An app with a service, and a reset that needs the service: it writes the shape the code on the disk gives the data."""
    port = free_port()
    worker = f"[[app.services]]\nname = \"worker\"\nstart = '\"{sys.executable}\" server.py {{port}}'\ncwd = \"worker\"\nport = {port}\n"
    project, contracts = _app(root, extra=f"reset = '\"{sys.executable}\" reset.py'\n{worker}")
    (project / "worker").mkdir()
    (project / "worker" / "server.py").write_text(SERVER, encoding="utf-8")
    (project / "reset.py").write_text(
        "import http.client, pathlib\nroot = pathlib.Path(__file__).parent\n"
        f"asked = http.client.HTTPConnection('127.0.0.1', {port}, timeout=5)\nasked.request('GET', '/')\nasked.getresponse().read()\n"
        "(root.parent / 'schema').write_text((root / 'greets.txt').read_text())\n",
        encoding="utf-8",
    )
    return project, contracts


@pytest.mark.anyio
async def test_the_services_run_when_the_reset_is_run_again_on_the_files_that_are_left(tmp_path: Path) -> None:
    project, contracts = _with_a_database(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.not_judged == [KEEPS] and _text(tmp_path, "schema") == "new", ran.said


@pytest.mark.anyio
async def test_a_reset_that_is_not_run_again_for_want_of_a_service_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ensure = Services.ensure_running

    def ends(self: Services) -> None:
        if not all(service.is_alive() for service in self.services):  # stopped with the app, for the files
            raise ServiceError('The service "worker" did not get ready.', "worker")
        ensure(self)

    monkeypatch.setattr(Services, "ensure_running", ends)
    project, contracts = _with_a_database(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    [said] = [said for said in ran.said if "reset was not run again" in said]
    assert "attempt 1" in said and '"worker"' in said and _text(tmp_path, "schema") == "old"


def _restores_that_fail(monkeypatch: pytest.MonkeyPatch, fails: Callable[[int], bool], error: type[Exception] = SnapshotError) -> None:
    was, calls = ShadowRepo.restore, []

    def restore(self: ShadowRepo, commit: str) -> list[str]:
        calls.append(commit)
        if fails(len(calls)):
            raise error("git read-tree failed: error: unable to unlink old 'words.txt': Invalid argument")
        return was(self, commit)

    monkeypatch.setattr(ShadowRepo, "restore", restore)


@pytest.mark.anyio
async def test_a_code_that_cannot_be_put_into_the_project_could_not_be_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    _restores_that_fail(monkeypatch, lambda call: call == 1)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1}
    assert "could not be asked" in ran.found[0] and "words.txt" in ran.found[0]
    assert _text(project) == "new" and not list(project.glob(f".contexer/runs/*/{ASKING}"))


def _a_database_is_open(monkeypatch: pytest.MonkeyPatch, which: int) -> None:
    """Another program has `app.db` open at the ``which``-th change of the files: on Windows that restore leaves it, and says so."""
    was, calls = ShadowRepo.restore, []

    def restore(self: ShadowRepo, commit: str) -> list[str]:
        calls.append(commit)
        left = was(self, commit)
        return ["app.db"] if len(calls) == which else left

    monkeypatch.setattr(ShadowRepo, "restore", restore)


@pytest.mark.anyio
async def test_a_database_that_did_not_go_back_with_the_code_leaves_the_question_unasked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project would hold the old code on the database of the change, and nobody would know it."""
    project, contracts = _app(tmp_path)
    _a_database_is_open(monkeypatch, 1)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    assert "could not be asked" in ran.found[0] and "app.db" in ran.found[0]
    assert ran.starts == 1 + 1 and _text(project) == "new" and not list(project.glob(f".contexer/runs/*/{ASKING}"))


@pytest.mark.anyio
async def test_a_database_that_was_not_put_back_is_named_with_the_command_that_does_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    _a_database_is_open(monkeypatch, 2)
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and _text(project) == "new"
    [said] = [said for said in ran.said if "app.db" in said]
    assert "are back, except app.db" in said and f"`contexer restore {ran.outcome.run_id} --attempt 1`" in said
    assert not left_asking(project)  # the run reached its end, so it keeps no other from starting


@pytest.mark.parametrize("left", [[], ["app.db"]], ids=["all of it", "but a database"])
def test_a_restore_ends_the_refusal_only_when_it_put_everything_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, left: list[str]) -> None:
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))
    if left:
        _a_database_is_open(monkeypatch, 1)
    shown = CliRunner().invoke(cli, ["restore", run, "--attempt", "1", "--dir", str(project)], env={"COLUMNS": "400"})

    assert shown.exit_code == 0 and _text(project) == "new" and ("app.db" in shown.output) is bool(left), shown.output
    assert (project / ".contexer" / "runs" / run / ASKING).exists() is bool(left)


@pytest.mark.anyio
async def test_a_run_that_ends_on_an_error_and_puts_a_known_state_back_leaves_no_such_mark(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    _restores_that_fail(monkeypatch, lambda call: call == 2, OSError)
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "internal_error" and "Left the project as it was" in ran.outcome.reason
    assert _text(project) == "old" and not list(project.glob(f".contexer/runs/*/{ASKING}"))


async def _left_on_the_found_code(
    project: Path, contracts: tuple[Contract, ...], monkeypatch: pytest.MonkeyPatch, turn: dict[str, str | None] | None = None
) -> tuple[str, str]:
    """A run whose files could not be put back, which leaves what a kill in that moment leaves. The run, and what it said."""
    with monkeypatch.context() as patched:
        _restores_that_fail(patched, lambda call: call >= 2)
        with pytest.raises(SnapshotError) as failed:
            await _run(project, contracts, [turn or {"greets.txt": "new"}])
    [run] = (project / ".contexer" / "runs").iterdir()
    assert _text(project) == "old" and (run / ASKING).is_file()
    return run.name, str(failed.value)


@pytest.mark.anyio
async def test_files_that_cannot_be_put_back_are_named_with_the_command_and_a_resume_puts_them_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, contracts = _app(tmp_path)
    run, said = await _left_on_the_found_code(project, contracts, monkeypatch)
    assert f"`contexer restore {run} --attempt 1`" in said and "the code as it was found" in said

    shown = CliRunner().invoke(cli, ["runs", "show", run, "--dir", str(project)], env={"COLUMNS": "400"}).output
    assert "the code as it was found" in shown and f"contexer restore {run} --attempt 1" in shown

    heard: list[str] = []
    runner = type("_Again", (_Asks,), {"asked": [], "on_disk": [], "project": project, "limited": set(), "failing": set()})
    controller = GraphController(
        project, ScriptedAgent([]), RunSettings(max_repair_rounds=1, review=False), runner=runner(), on_event=lambda _kind, message: heard.append(message)
    )
    outcome = await controller.resume(run)
    assert outcome.terminal == "needs_human" and outcome.not_judged == [KEEPS] and _text(project) == "new"
    [told] = [message for message in heard if "was ended while" in message]
    assert "the code as it was found, to compare the attempt with it" in told and "attempt 1" in told  # which may have been a page
    assert not (project / ".contexer" / "runs" / run / ASKING).exists()


def test_a_new_run_does_not_take_the_code_a_killed_one_left_for_the_projects_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its first snapshot is what its change is measured from and what it goes back to: the attempt's work would be in neither."""
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))
    saved = ShadowRepo(project).resolve(f"{run}/1")
    agent = ScriptedAgent([{"greets.txt": "new"}])
    runner = type("_Next", (_Asks,), {"asked": [], "on_disk": [], "project": project, "limited": set(), "failing": set()})
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=runner())

    for start in (lambda: controller.run(contracts[0], [contracts[1]]), lambda: controller.run_goal("Greet", draft=contracts[0])):
        with pytest.raises(Exception, match="was ended while the project held the code as it was found, to compare"):
            asyncio.run(start())
    # Nothing was started: no folder and no snapshot of its own, no turn, and what was saved is still there.
    assert [folder.name for folder in (project / ".contexer" / "runs").iterdir()] == [run] and agent.prompts == []
    assert _text(project) == "old" and saved is not None and ShadowRepo(project).resolve(f"{run}/1") == saved


def _by_hand(project: Path, **files: str) -> None:
    for name, text in files.items():
        (project / name.replace("_", ".")).write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("files", "starts"),
    [
        # One of the files the attempt changed was edited since, or all are the attempt's: the project is somebody's again.
        pytest.param({"greets_txt": "mine"}, True, id="edited"),
        pytest.param({"greets_txt": "new", "words_txt": "b"}, True, id="put back by hand"),
        # What the kill left is still there: a README beside it says nothing, nor does the app, which writes its data
        # whenever it is opened. And a kill while the files were being replaced leaves some of each.
        pytest.param({"README_md": "mine"}, False, id="another file edited"),
        pytest.param({"data_json": "xxxx"}, False, id="the app was opened"),
        pytest.param({"greets_txt": "new"}, False, id="half put back"),
    ],
)
def test_a_new_run_is_refused_only_while_the_files_are_as_the_killed_one_left_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], starts: bool
) -> None:
    server = STORES.replace('rows = root.parent / "rows"', 'rows = root / "data.json"')  # its data is in the snapshots
    project, contracts = _app(tmp_path, server=server)
    (project / "words.txt").write_text("a", encoding="utf-8")
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch, {"greets.txt": "new", "words.txt": "b"}))
    _by_hand(project, **files)
    mark = project / ".contexer" / "runs" / run / ASKING

    if not starts:
        with pytest.raises(Exception, match="was ended while the project held the code as it was found, to compare"):
            asyncio.run(_run(project, contracts, [{"greets.txt": "new"}]))
        assert mark.is_file() and [folder.name for folder in mark.parent.parent.iterdir()] == [run]
        return
    ran = asyncio.run(_run(project, contracts, [{"notes.txt": "x"}], rounds=0))
    [line] = [said for said in ran.said if run in said]
    assert "So this run takes the files as they are" in line and f"`contexer restore {run} --attempt 1`" in line and "\n" not in line
    first = ShadowRepo(project).resolve(f"{ran.outcome.run_id}/0")
    assert not mark.exists() and first is not None and ShadowRepo(project).read_file(first, "greets.txt") == files["greets_txt"]


@pytest.mark.parametrize("way", ["delete the mark", "restore"])
def test_files_a_person_wrote_after_the_kill_are_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    """New files do not say that the project is somebody's again: the rest is still the code as it was found. The commands that
    put files back leave them (tests/test_saved_meanwhile.py), and the refusal says so.
    """
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))
    (project / "mine.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(FilesNotPutBack) as refused:
        asyncio.run(_run(project, contracts, [{"greets.txt": "new"}]))
    said = str(refused.value)
    assert f"To go on from the files as they are now, delete .contexer/runs/{run}/asking.json." in said
    assert "Each of these keeps files made since, and names those it puts back." in said
    assert _text(project, "mine.txt") == "mine"

    # Each does what the text says of it.
    if way == "delete the mark":
        (project / ".contexer" / "runs" / run / ASKING).unlink()
    else:
        assert CliRunner().invoke(cli, ["restore", run, "--attempt", "0", "--dir", str(project)]).exit_code == 0
        assert _text(project, "mine.txt") == "mine"
    ran = asyncio.run(_run(project, contracts, [{"notes.txt": "x"}], rounds=0))
    first = ShadowRepo(project).resolve(f"{ran.outcome.run_id}/0")
    assert first is not None and ShadowRepo(project).read_file(first, "mine.txt") == "mine" == _text(project, "mine.txt")


def test_a_lock_file_the_install_for_the_question_wrote_does_not_end_the_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The code as it was found has no lock file, or an old one, and an install writes it: that is nobody who went on from there."""

    def install(server: DevServer) -> None:
        lock, wanted = server.plan.cwd / "package-lock.json", " ".join(json.loads(_text(server.plan.cwd, "package.json"))["dependencies"])
        if not lock.is_file() or lock.read_text(encoding="utf-8") != wanted:
            lock.write_text(wanted, encoding="utf-8")

    monkeypatch.setattr(DevServer, "_install", install)
    project, contracts = _app(tmp_path)
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    turn: dict[str, str | None] = {"greets.txt": "new", "package.json": _packages("a", "b"), "package-lock.json": "a b"}
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch, turn))
    assert _text(project, "package-lock.json") == "a"  # neither code's

    with pytest.raises(FilesNotPutBack):
        asyncio.run(_run(project, contracts, [{"greets.txt": "new"}]))
    assert (project / ".contexer" / "runs" / run / ASKING).is_file()


LOCKED = {"app.js": "old", "yarn.lock": "1"}


@pytest.mark.parametrize(
    ("turn", "now", "refused"),
    [
        pytest.param({"app.js": "new", "yarn.lock": "2"}, {"yarn.lock": "3"}, True, id="another lock file"),
        pytest.param({"yarn.lock": "2"}, {"yarn.lock": "3"}, True, id="another lock file, and it is all the attempt changed"),
        # The code itself says that somebody went on from there, whatever an install made of the lock file since.
        pytest.param({"app.js": "new", "yarn.lock": "2"}, {"app.js": "mine", "yarn.lock": "3"}, False, id="edited"),
        pytest.param({"app.js": "new", "yarn.lock": "2"}, {"app.js": "new", "yarn.lock": "3"}, False, id="put back by hand"),
        pytest.param({"yarn.lock": "2"}, {"yarn.lock": "2"}, False, id="the lock file put back, and it is all the attempt changed"),
    ],
)
def test_a_lock_file_does_not_say_whose_the_project_is(tmp_path: Path, turn: dict[str, str], now: dict[str, str], refused: bool) -> None:
    run, shadow = "20261224-100000-aaaa", ShadowRepo(tmp_path)
    _a_run(tmp_path, run, asking={"attempt": 1})
    for files, names in ((LOCKED, ["0"]), (turn, ["1", "asked"]), ({**LOCKED, **now}, [])):
        for name, text in files.items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        for name in names:
            shadow.snapshot(f"{run}/{name}")

    if refused:
        with pytest.raises(FilesNotPutBack):
            resume_point.settle_left_asking(tmp_path)
    else:
        assert run in resume_point.settle_left_asking(tmp_path)
    assert bool(left_asking(tmp_path)) is refused


@pytest.mark.parametrize("resumed", ["", "20250101-100000-aaaa"], ids=["a goal", "an older run"])
def test_contexer_run_refuses_before_a_draft_is_paid_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, resumed: str) -> None:
    """With no model for Contexer's own agents the checks are drafted, and approved, before the run asks whether it may start."""
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))
    if resumed:
        (project / ".contexer" / "runs" / resumed).mkdir()
        (project / ".contexer" / "runs" / resumed / "checkpoint.sqlite").touch()
    spent: list[str] = []

    def drafts(*_args: Any, **_kwargs: Any) -> Any:
        spent.append("a draft")
        raise typer.Exit(code=9)

    monkeypatch.setattr(run_cli, "_draft", drafts)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm())
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    (tmp_path / "turns.json").write_text("[{}]", encoding="utf-8")
    what = ["--resume", resumed] if resumed else ["Greet everybody"]
    args = ["run", *what, "--dir", str(project), "--agent", "scripted", "--model", str(tmp_path / "turns.json")]
    result = CliRunner().invoke(cli, args, env={"COLUMNS": "2000"})

    assert spent == [] and result.exit_code == 2 and "was ended while" in result.output, result.output
    assert f"contexer restore {run} --attempt 0" in result.output and f"contexer run --resume {run}" in result.output
    assert f"delete .contexer/runs/{run}/asking.json" in result.output
    assert _text(project) == "old" and (project / ".contexer" / "runs" / run / ASKING).is_file()


def test_a_run_that_is_working_is_not_taken_for_one_that_was_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It has the same mark for the seconds it asks. What refuses the second run then is the lock, as before."""
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))
    with run_lock(project, run):
        assert run_cli._left_by_a_kill(project, "") == ""
    assert run in run_cli._left_by_a_kill(project, "") and run_cli._left_by_a_kill(project, run) == ""  # its own resume puts them back


@pytest.mark.parametrize(("attempt", "holds"), [("1", "new"), ("0", "old")], ids=["with its work", "without it"])
def test_contexer_run_names_the_ways_out_and_starts_after_one_of_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attempt: str, holds: str) -> None:
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))

    def stopped(_self: Any, *_args: Any, **_kwargs: Any) -> Any:  # where the first snapshot is taken: the run did start
        raise asyncio.CancelledError

    monkeypatch.setattr(GraphController, "initial_state", stopped)

    def started() -> tuple[int, str]:
        console = Console(file=io.StringIO(), width=2000)  # no command is broken at the end of a line
        with pytest.raises(typer.Exit) as ended:
            run_cli.execute_graph(console, project, ScriptedAgent([]), ContractStore(project), RunSettings(review=False), contract=contracts[0])
        assert isinstance(console.file, io.StringIO)
        return ended.value.exit_code, console.file.getvalue()

    code, said = started()
    assert code == 2 and "was ended while" in said
    for way in (f"contexer restore {run} --attempt 1", f"contexer run --resume {run}", f"contexer restore {run} --attempt 0"):
        assert way in said, way

    assert CliRunner().invoke(cli, ["restore", run, "--attempt", attempt, "--dir", str(project)]).exit_code == 0
    assert _text(project) == holds and started()[0] == 130


@pytest.mark.anyio
async def test_nothing_is_left_that_says_so_when_the_files_were_put_back(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    there: list[bool] = []
    ran = await _run(project, contracts, [{"greets.txt": "new"}], before=lambda _ask: there.append(any(project.glob(f".contexer/runs/*/{ASKING}"))))

    # At each ask on the code as it was found, and at no other: the first ask is the one before the first turn.
    assert there == [k > 0 and text == "old" for k, text in enumerate(ran.on_disk.values())] and any(there)
    assert not list(project.glob(f".contexer/runs/*/{ASKING}"))


def _a_run(project: Path, name: str, *, checkpoint: bool = True, **files: Any) -> None:
    folder = project / ".contexer" / "runs" / name
    folder.mkdir(parents=True)
    if checkpoint:
        (folder / "checkpoint.sqlite").touch()
    for file, holds in files.items():
        (folder / f"{file}.json").write_text(json.dumps(holds), encoding="utf-8")


def test_a_newer_run_ends_what_an_older_one_left(tmp_path: Path) -> None:
    """It took the files as they were. Said once more, it would no longer be true of them."""
    _a_run(tmp_path, "20261224-100000-aaaa", asking={"attempt": 2})
    _a_run(tmp_path, "not a run", asking={"attempt": 2})
    _a_run(tmp_path, "20261224-110000-bbbb", checkpoint=False)  # a `contexer verify`: it took no snapshot of the files
    assert left_asking(tmp_path) == "20261224-100000-aaaa"
    (tmp_path / ".contexer" / "runs" / "20261224-110000-bbbb" / "checkpoint.sqlite").touch()
    assert not left_asking(tmp_path)


@pytest.mark.parametrize(
    ("terminal", "over"),
    [
        ("succeeded", True),
        ("needs_human", True),
        ("failed_checks", True),
        # Stopped or ended on an error, resumed, and killed: that outcome is the one of before.
        ("cancelled", False),
        ("internal_error", False),
    ],
)
def test_a_run_that_reached_its_end_left_nothing_to_put_back(tmp_path: Path, terminal: str, over: bool) -> None:
    run = "20261224-100000-aaaa"
    _a_run(tmp_path, run, asking={"attempt": 2}, run={"terminal": terminal, "attempts": []})
    assert bool(left_asking(tmp_path)) is not over
    shown = CliRunner().invoke(cli, ["runs", "show", run, "--dir", str(tmp_path)], env={"COLUMNS": "400"}).output
    assert (f"If it is not running: Run {run} was ended while" in shown) is not over, shown


# -- the data that goes back with the code -------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_nothing_is_said_of_the_data_when_the_app_keeps_it_in_a_file_that_went_back_with_the_code(tmp_path: Path) -> None:
    """`data.json` is in the snapshots, so the code as it was found was asked on the rows of before."""
    project, contracts = _app(tmp_path, server=STORES.replace('rows = root.parent / "rows"', 'rows = root / "data.json"'))
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "x"}])

    assert _result(ran.outcome, 1).decision.regressions == {KEEPS: 1}
    assert KEEPS in ran.prompts[1] and "the data is not why" not in ran.prompts[1]
    assert "data.json" in ran.found[0] and "on the data as it is now" not in ran.found[0]


# -- the next run ----------------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_next_run_does_not_take_it_for_one_that_always_failed(tmp_path: Path) -> None:
    project, contracts, first = await _wrong(tmp_path, "the table is dropped and made again")
    run = first.outcome.run_id
    kept = json.loads((Path(first.outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert kept["not_judged_since"] == {KEEPS: run}

    for _again in range(2):  # and the one after it still says since when
        ran = await _run(project, contracts, [{"notes.txt": str(_again)}])
        assert ran.outcome.stale == [KEEPS]
        since = f"not judged since run {run}"
        assert any(since in said and KEEPS in said for said in ran.said) and since in ran.outcome.reason
        assert since in pull_request_body(ran.outcome, contracts[0])
        assert since in (Path(ran.outcome.run_dir) / "report.html").read_text(encoding="utf-8")
        assert json.loads((Path(ran.outcome.run_dir) / "run.json").read_text(encoding="utf-8"))["not_judged_since"] == {KEEPS: run}


@pytest.mark.anyio
async def test_a_contract_that_never_passed_is_asked_about_for_what_worked_and_stays_open_in_the_next_run(tmp_path: Path) -> None:
    """A stopped run leaves an approved contract (#319). Its check that passed before the first turn is guarded as any earlier
    one, so it is asked about; the other was never built. The next run leaves both out as never built, and one of them is not.
    """
    server = STORES.replace('            body = f"{held} rows".encode()', '            body = f"{held} rows".encode()\n        if self.path == "/adds" and held:\n            body = b"Symptoms"')
    assert server != STORES
    project, (goal, _earlier) = _app(tmp_path, server=server)
    (project / "adds.txt").write_text("new", encoding="utf-8")
    noted = _contract(ContractStore(project), "noted", "adds", "later")
    note_approval(project, noted.model_copy(update={"approval": None}))
    first = await _run(project, (goal, noted), [{"greets.txt": "new"}])

    assert first.outcome.terminal == "needs_human" and first.outcome.not_judged == ["noted/adds"], first.outcome.reason
    assert "noted/later" not in first.outcome.reason and first.outcome.stale == [] and len(first.prompts) == 1
    never = max(i for i, cid in enumerate(first.asked) if cid == "later")
    assert never < first.asked.index("greets")  # before the first turn, and not since

    second = await _run(project, (goal, noted), [{"notes.txt": "x"}])
    assert second.outcome.terminal == "succeeded" and second.outcome.stale == [], second.outcome.reason
    assert left_open_checks(second.outcome) == {"noted/adds": first.outcome.run_id}
    assert any(f"noted/adds is not judged since run {first.outcome.run_id}" in said for said in second.said)


def test_what_an_earlier_run_left_unjudged_is_read_from_its_records(tmp_path: Path) -> None:
    runs = tmp_path / ".contexer" / "runs"

    def ran(name: str, record: Any) -> None:
        (runs / name).mkdir(parents=True)
        (runs / name / "run.json").write_text(json.dumps(record), encoding="utf-8")

    one, two, three, four, five = (f"2026122{k}-100000-aaaa" for k in range(1, 6))
    ran(one, {"not_judged_since": {"a/x": one, "a/passed": one, "a/reused": one, "a/odd": "../../elsewhere"}})
    ran(two, {"not_judged_since": {"a/x": "", "a/odd": 7}, "baseline": None})  # no run is named, so nothing is said
    ran(three, {"baseline": {"passed": ["a/passed"]}})
    # On the commit of a run before the first one: these passes are from its memory, and nobody saw them in this run.
    ran(four, {"baseline": {"passed": ["a/passed", "a/reused"], "reused": 2, "reused_from": "20261220-100000-aaaa"}})
    ran(five, {"not_judged_since": {"a/x": five}})
    asked = ["a/x", "a/passed", "a/reused", "a/odd", "a/other"]
    assert not_judged_since(tmp_path, asked, five) == {"a/x": one, "a/reused": one}  # five is this run
    (runs / three / "run.json").write_text("not json", encoding="utf-8")
    assert not_judged_since(tmp_path, asked, five) == {"a/x": one, "a/reused": one, "a/passed": one}
    assert not_judged_since(tmp_path / "nowhere", asked, five) == {}


# -- a run that ends on something else -------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_that_fails_its_goal_keeps_its_ending_and_names_the_check(tmp_path: Path) -> None:
    old, _new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _with_rows(tmp_path, old)
    wrong = _server('"wrong"', at_start='if "due" not in columns(): db().execute("drop table tasks"); db().execute("create table tasks(title, due)")')
    ran = await _run(project, contracts, [{"server.py": wrong}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}
    assert re.search(rf"a person has to decide about {re.escape(KEEPS)}", ran.outcome.reason)
