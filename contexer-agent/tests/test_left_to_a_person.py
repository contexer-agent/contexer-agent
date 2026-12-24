"""An earlier check that fails on the code as it was found too: what may be said of it, and who decides (issue 370).

The first version of the fix took such a failure for the data's, and let the run end as succeeded. Its review found four
ordinary ways to a wrong app that ended so: a migration that forgets a page, a table made again without its rows, a row
the new form stores and an old page cannot show, and a coding turn that empties a table. Each fails the check on both
codes. So the attempt that proved the goal is kept, and the run succeeds beside such a check only when the check asks for a
count, and on both codes two replays saw a larger one than it asks for, and a larger one the second time. Without that a
person decides: an app that lost data may show a number that grows as well.

And what the question itself may leave behind: a file the app holds open, a restore that fails, a run that is killed while
the project holds the code as it was found, and a next run that would take the check for one that always failed.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import DevServer
from contexer.appserver.services import Services
from contexer.checkpoint.shadow import ShadowRepo, SnapshotError
from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.github.handoff import hand_off, plan_handoff, pull_request_body
from contexer.graph import GraphController, facts
from contexer.graph.baseline_reuse import not_judged_since
from contexer.graph.resume_point import left_asking
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.runner import CheckRunner, _LimitWaits
from tests.test_false_regression import (
    FOUND,
    IN_AN_ATTEMPT,
    KNOWN,
    NO_ROWS,
    SAYS_NEW,
    STORES,
    _app,
    _Asks,
    _failure,
    _no_page,  # noqa: F401 - a fixture every test here needs
    _run,
    _text,
)
from tests.test_handoff import FakeGitHub, git
from tests.test_stale_server import KEEPS, SERVER, _check, _contract, _result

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
COUNTS = '"new" if len(titles()) == 1 else f"{len(titles())} tasks"'
# What the check of the earlier page expects in these apps: Milk in the list, or one task.
NAMES_MILK = 'text of list "Tasks" contains "Milk"'
ONE_TASK = 'text of list "Tasks" equals "1 task"'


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
    for look in ("migration", "a table made again", "a coding turn"):
        assert look in outcome.reason, look
    assert outcome.final.decision.outcome == "needs_action" and outcome.final.decision.to_judge == [KEEPS]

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


@pytest.mark.anyio
async def test_a_count_that_stands_still_is_no_evidence_that_the_replays_store_it(tmp_path: Path) -> None:
    """Two tasks each time, on both codes: the goal's own form may have stored one, or the change something else."""
    project, contracts = _with_rows(tmp_path, _server(keeps=COUNTS))
    ran = await _run(project, contracts, [{"server.py": _server(_then("insert into tasks values('Eggs')"), keeps=COUNTS)}], expects=ONE_TASK)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and "2 tasks" in ran.outcome.reason


@pytest.mark.anyio
async def test_rows_that_only_the_changed_code_stores_are_no_evidence(tmp_path: Path) -> None:
    """The change makes the earlier page store a row each time it is shown. The code as it was found shows the same count twice."""
    project, contracts = _with_rows(tmp_path, _server(keeps=COUNTS))
    stores_too = _server('"new"', keeps='[db().execute("insert into tasks values(\'Eggs\')"), f"{len(titles())} tasks"][1]')
    ran = await _run(project, contracts, [{"server.py": stores_too}], expects=ONE_TASK)

    assert [_check(_result(ran.outcome, 1), KEEPS).numbers] == ["more"]
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason


class _Near(_Asks):
    """What the live run saw: no element with the text of the check, and beside it the closest ones the page has."""

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        if not seen.passed:
            said, seen.outcomes[0].actual = seen.outcomes[0].actual, "<no matching element>"
            wanted = {"rows": "0 rows", "tasks": "Milk"}.get(said.split()[-1], cid)  # one that asks for a count, and others
            seen.outcomes[0].description, seen.missing_target = f'text "{wanted}" is visible', f'text "{wanted}"'
            seen.near = f'no text "{wanted}" on the page; closest: a p with text "{said}"'
        return seen


# Each time the page is shown one more row is stored, as a check that adds one does. It shows Milk, or how many rows there are.
ADDS_ONE = (
    '[db().execute("insert into tasks values(\'Eggs\')"), '
    '"new" if "Milk" in titles() else "%d tasks" % db().execute("select count(*) from tasks").fetchone()[0]][1]'
)


@pytest.mark.anyio
@pytest.mark.parametrize("base", [_Near, _Asks], ids=["beside what is missing", "in the list the check reads"])
async def test_a_counter_where_a_migration_lost_a_row_is_no_evidence(tmp_path: Path, base: type[_Asks]) -> None:
    """The change renames the column and forgets the page, so Milk is gone on both codes. A counter stands beside it, or in
    the list that should name it, and grows as each replay stores a row. That it does says nothing of why Milk is gone.
    """
    migrates = 'if "title" in columns(): db().execute("alter table tasks rename column title to name")'
    project, contracts = _with_rows(tmp_path, _server(keeps=ADDS_ONE))
    turn = {"server.py": _server('"new"', keeps=ADDS_ONE, at_start=migrates)}
    ran = await _run(project, contracts, [turn], base=base, expects=NAMES_MILK)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.final.decision.to_judge == [KEEPS], ran.outcome.reason
    assert ran.outcome.best_attempt == 1 and ran.outcome.regressions == {} and len(ran.prompts) == 1
    assert [_check(_result(ran.outcome, 1), KEEPS).numbers] == ["other"]


# Each time the page is shown two more rows are stored. It holds with three, which is what a person's one row and those make.
ADDS_TWO = (
    '[db().execute("insert into tasks(title) values(\'Eggs\'), (\'Bread\')"), '
    '(lambda n: "new" if n == 3 else "%d tasks" % n)(len(titles()))][1]'
)


@pytest.mark.anyio
async def test_a_count_that_was_too_small_on_the_change_is_no_evidence(tmp_path: Path) -> None:
    """The change makes the table again without the person's row. The check asks for 3 tasks and sees 2, then 4: a row is
    missing, whatever the code as it was found counts later, when the replays have stored more than was lost.
    """
    project, contracts = _with_rows(tmp_path, _server(keeps=ADDS_TWO))
    again = 'if "due" not in columns(): db().execute("drop table tasks"); db().execute("create table tasks(title, due)")'
    turn = {"server.py": _server('"new"', keeps=ADDS_TWO, at_start=again)}
    ran = await _run(project, contracts, [turn], expects='text of list "Tasks" equals "3 tasks"')

    assert ran.outcome.terminal == "needs_human" and ran.outcome.final.decision.to_judge == [KEEPS], ran.outcome.reason
    assert ran.outcome.best_attempt == 1 and ran.outcome.regressions == {}
    assert [_check(_result(ran.outcome, 1), KEEPS).numbers] == ["other"]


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
async def test_the_two_checks_of_the_live_run_keep_the_attempt_and_one_of_them_needs_a_person(tmp_path: Path) -> None:
    """One counted the rows ("3 symptoms logged"), so its replays show that they store them. The other looked for "No
    symptoms logged" and saw a page without a number: nothing shows why it fails, and the run says so.
    """
    server = STORES.replace("            body = f\"{held} rows\".encode()", "            body = f\"{held} rows\".encode()\n        if self.path == \"/adds\" and held:\n            body = b\"Symptoms\"")
    assert server != STORES
    project, contracts = _app(tmp_path, server=server)
    (project / "adds.txt").write_text("new", encoding="utf-8")
    none_yet = _contract(ContractStore(project), "noted", "adds")
    ran = await _run(project, (*contracts, none_yet), [{"greets.txt": "new"}, {"notes.txt": "x"}], base=_Near)

    assert ran.outcome.best_attempt == 1 and _text(project) == "new" and len(ran.prompts) == 1
    assert sorted(ran.outcome.not_judged) == [KEEPS, "noted/adds"] and ran.outcome.regressions == {}
    assert ran.outcome.terminal == "needs_human" and ran.outcome.final.decision.to_judge == ["noted/adds"]


# -- what stands in the pull request ----------------------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("evidence", [True, False], ids=["the replays store it", "nothing shows why"])
async def test_the_pull_request_is_a_draft_with_the_check_at_the_top(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evidence: bool) -> None:
    old, new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _app(tmp_path) if evidence else _with_rows(tmp_path, old)
    git(tmp_path, "init", "--quiet", "--bare", str(tmp_path / "remote.git"))
    git(project, "init", "--quiet", "-b", "main")
    for name, value in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(project, "config", name, value)
    git(project, "add", "-A", "--", ".", ":!.contexer/contracts")
    git(project, "commit", "--quiet", "-m", "the app")
    git(project, "remote", "add", "origin", str(tmp_path / "remote.git"))
    git(project, "push", "--quiet", "-u", "origin", "main")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/todo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    plan = plan_handoff(project)
    ran = await _run(project, contracts, [{"greets.txt": "new"} if evidence else {"server.py": new}])

    assert ran.outcome.terminal == ("succeeded" if evidence else "needs_human"), ran.outcome.reason
    github = FakeGitHub()
    handoff = hand_off(plan, ran.outcome, contracts[0], client_factory=github.factory)
    assert handoff is not None and handoff.is_pull_request and handoff.draft and github.pulls[0]["draft"] is True
    top = "\n".join(github.pulls[0]["body"].splitlines()[:5])
    assert KEEPS in top and "also fails on the code as it was found" in top
    if evidence:
        assert "**Opened as a draft: an earlier check could not be judged.**" in github.pulls[0]["body"] and "could not be judged" in handoff.note


# -- a later attempt is held to what the code as it was found showed ----------------------------------------------------------------


@pytest.mark.anyio
async def test_a_check_one_attempt_broke_and_the_next_repaired_is_not_charged_for_the_rows_that_are_left(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "broken"}, {"keeps.txt": "new"}])

    assert _result(ran.outcome, 1).decision.regressions == {KEEPS: 1}
    assert ran.outcome.terminal == "succeeded" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}, ran.outcome.reason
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
async def test_a_number_that_was_another_there_is_not_excused_by_a_larger_one_later(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "0 rows"}, {"keeps.txt": "99 rows"}], expects=SAYS_NEW)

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


def _saw(*missed: tuple[str, str], near: str = "", **more: Any) -> CheckResult:
    """A check that failed on each of ``missed``: what the expectation says of itself, and what it saw."""
    outcomes = [ExpectationOutcome(description=expects, passed=False, actual=actual) for expects, actual in missed]
    return CheckResult(criterion_id="c", passed=False, got_to=1, outcomes=outcomes, near=near, **more)


READS = 'text of list "Tasks" '


@pytest.mark.parametrize(
    ("expects", "first", "second", "numbers"),
    [
        # A count is asked for, and there is more of the same each time.
        pytest.param(READS + 'equals "0 rows"', "3 rows", "4 rows", "more", id="equals"),
        pytest.param(READS + 'equals "1 row"', '"3 rows"', '"4 rows"', "more", id="one and several"),
        pytest.param(READS + 'equals "2 of 5 rows"', "3 of 5 rows", "4 of 5 rows", "more", id="of so many"),
        pytest.param(READS + 'equals "Tasks (1)"', '"Tasks (3)"', '"Tasks (4)"', "more", id="in brackets"),
        pytest.param(READS + 'contains "1 entry"', '"Open: 3 entries. Milk"', '"Open: 4 entries. Milk"', "more", id="contains"),
        pytest.param('text of [data-testid="count"] equals "1"', '"3"', '"4"', "more", id="a number alone"),
        pytest.param('exactly 1 × listitem "Milk"', "3 matching", "4 matching", "more", id="exactly"),
        pytest.param('at most 2 × listitem "Milk"', "3 matching", "4 matching", "more", id="at most"),
        pytest.param('between 1 and 2 × listitem "Milk"', "3 matching", "4 matching", "more", id="between"),
        # The numbers did not change, or not only to more.
        pytest.param(READS + 'equals "0 rows"', "3 rows", "3 rows", "", id="the same"),
        pytest.param(READS + 'equals "0 rows"', "3 rows", "broken", "", id="another failure"),
        pytest.param(READS + 'equals "0 rows"', "4 rows", "3 rows", "other", id="fewer"),
        pytest.param(READS + 'equals "2 of 5 rows"', "3 of 5 rows", "4 of 4 rows", "other", id="more and fewer"),
        # Something else is asked for, and a number grows where it should be: it is missing.
        pytest.param(READS + 'contains "Milk"', '"5 tasks"', '"6 tasks"', "other", id="a name"),
        pytest.param(READS + 'contains "1 note"', '"5 tasks"', '"6 tasks"', "other", id="another thing"),
        pytest.param(READS + 'contains "1"', '"Milk 5 tasks"', '"Milk 6 tasks"', "other", id="a number alone among words"),
        pytest.param(READS + 'equals "Order 3"', '"Order 17"', '"Order 18"', "other", id="a number in a name"),
        pytest.param(READS + 'matches /^1 task$/', '"5 tasks"', '"6 tasks"', "other", id="a pattern"),
        pytest.param(READS + 'equals "1 task" and contains "Milk"', '"5 tasks"', '"6 tasks"', "other", id="two things at once"),
        pytest.param('status of the response equals "200"', '"403"', '"404"', "other", id="a status"),
        pytest.param('exactly 1 × button "Delete" in each listitem', 'item 1 of 2 has 3 ("Milk")', 'item 1 of 2 has 4 ("Milk")', "other", id="in each"),
        # Fewer than were asked for: some are missing, though the replays store more.
        pytest.param(READS + 'equals "9 tasks"', '"5 tasks"', '"6 tasks"', "other", id="too few"),
        pytest.param('exactly 9 × listitem "Milk"', "5 matching", "6 matching", "other", id="too few elements"),
        pytest.param('at least 9 × listitem "Milk"', "5 matching", "6 matching", "other", id="at least"),
        # A clock moves too, and says nothing of what the checks store.
        pytest.param(READS + 'equals "saved at 11:00"', "saved at 12:01", "saved at 12:02", "other", id="a time"),
        pytest.param(READS + 'equals "on 2026-12-01"', "on 2026-12-24", "on 2026-12-25", "other", id="a date"),
        pytest.param(READS + 'equals "1 second ago"', "3 seconds ago", "9 seconds ago", "other", id="a while"),
        pytest.param(READS + 'equals "took 1.0 s"', "took 1.2 s", "took 1.3 s", "other", id="a duration"),
        pytest.param(READS + 'equals "order-1"', "order-17", "order-18", "other", id="an identifier"),
    ],
)
def test_a_growing_number_is_evidence_only_where_a_count_is_asked_for_and_it_is_too_large(expects: str, first: str, second: str, numbers: str) -> None:
    assert _saw((expects, second)).numbers_since(_saw((expects, first))) == numbers


@pytest.mark.parametrize(
    ("wanted", "closest", "numbers"),
    [
        pytest.param(
            'text "1 symptom logged in the last 7 days."',
            'a p with text "{} symptoms logged in the last 7 days.", a heading "Log a symptom", a span with text "Main symptom"',
            "more",
            id="the live run",
        ),
        pytest.param('heading "1 task"', 'a heading "{} tasks"', "more", id="a heading"),
        # An element of the same role is among the closest whatever it is called. Its number says nothing of what is missing.
        pytest.param('heading "Milk"', 'a heading "Tasks ({})"', "other", id="a name"),
        pytest.param('heading "Milk 2"', 'a heading "Tasks ({})"', "other", id="a name with a number"),
        pytest.param('heading "Order 3"', 'a heading "Order {}"', "other", id="another of that name"),
        pytest.param('heading "2"', 'a heading "Tasks ({})"', "other", id="a number alone"),
        pytest.param('text "Added in the last 7 days"', 'a p with text "{} added in the last 7 days"', "other", id="7 days are no count"),
        pytest.param('heading "Milk" in region "1 task"', 'a heading "{} tasks"', "other", id="where it looks"),
        pytest.param('text "1 task"', 'a p with text "{} tasks archived"', "other", id="more than was asked for"),
        pytest.param('text "20 tasks"', 'a p with text "{} tasks"', "other", id="too few"),
    ],
)
def test_a_number_beside_a_missing_element_is_a_count_only_when_the_check_asks_for_it(wanted: str, closest: str, numbers: str) -> None:
    first, second = (
        _saw((f"{wanted} is visible", "<no matching element>"), near=f"no {wanted} on the page; closest: {closest.format(count)}") for count in (9, 10)
    )
    assert second.numbers_since(first) == numbers


def test_every_expectation_that_failed_has_to_show_it() -> None:
    """A count that is too large excuses itself alone: the row that is gone beside it is still gone."""
    count = READS + 'equals "1 task"'

    def seen(n: int, *beside: tuple[str, str], near: str = "") -> CheckResult:
        return _saw((count, f"{n} tasks"), *beside, near=near)

    gone = ('text "Milk" is visible', "<no matching element>")
    near = 'no text "Milk" on the page; nothing on the page is close'
    assert seen(6).numbers_since(seen(5)) == "more"
    assert seen(6, gone, near=near).numbers_since(seen(5, gone, near=near)) == "other"
    assert seen(6, (count, "3 tasks")).numbers_since(seen(5, (count, "3 tasks"))) == "other"  # that one stood still


def test_a_step_that_found_nothing_to_act_on_asks_for_no_count() -> None:
    first, second = (
        _saw(near=f'no text "1 task" on the page; closest: a p with text "{n} tasks"', failed_step='step 1 of 2: click text "1 task"') for n in (5, 6)
    )
    assert second.numbers_since(first) == "other"


def test_a_number_in_an_exception_is_no_count() -> None:
    """A page that fails on a row names it, and the next replay fails on the next one: a migration does that too."""
    before, after = (_saw(('text "Milk" is visible', "not visible"), page_errors=[f"TypeError: task {n} has no title"]) for n in (5, 6))
    assert after.numbers_since(before) == "other"


@pytest.mark.anyio
@pytest.mark.parametrize(("seen", "numbers"), [(["3 rows", "4 rows"], "more"), (["4 rows", "3 rows"], "other"), (["3 rows", "3 rows"], "")])
async def test_the_runner_says_how_the_second_replay_differs_from_the_first(monkeypatch: pytest.MonkeyPatch, seen: list[str], numbers: str) -> None:
    results = [
        CheckResult(criterion_id="c", passed=False, got_to=2, outcomes=[ExpectationOutcome(description=NO_ROWS, passed=False, actual=said)]) for said in seen
    ]
    runner = CheckRunner()

    async def last(*_args: Any, **_kwargs: Any) -> CheckResult:
        return results[1]

    monkeypatch.setattr(runner, "_run_one", last)
    browser, check = cast(Any, None), cast(Any, SimpleNamespace(data=None))
    stands, _state, _stopped = await runner._replay(browser, "http://x", "c", check, None, None, None, results[0], _LimitWaits(1.0, 1.0))
    assert stands.failed_twice and stands.numbers == numbers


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

        def called(self: Any, *args: Any) -> Any:
            log.append(word)
            return was(self, *args)

        monkeypatch.setattr(owner, name, called)

    noted(DevServer, "start", "app starts")
    noted(DevServer, "stop", "app stops")
    noted(Services, "start", "services start")
    noted(Services, "stop", "services stop")
    noted(ShadowRepo, "restore", "files")
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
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

    assert ran.outcome.terminal == "succeeded" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    assert (_text(project), _text(project, "words.txt")) == ("new", "b")


def _restores_that_fail(monkeypatch: pytest.MonkeyPatch, fails: Callable[[int], bool]) -> None:
    was, calls = ShadowRepo.restore, []

    def restore(self: ShadowRepo, commit: str) -> None:
        calls.append(commit)
        if fails(len(calls)):
            raise SnapshotError("git read-tree failed: error: unable to unlink old 'words.txt': Invalid argument")
        was(self, commit)

    monkeypatch.setattr(ShadowRepo, "restore", restore)


@pytest.mark.anyio
async def test_a_code_that_cannot_be_put_into_the_project_could_not_be_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    _restores_that_fail(monkeypatch, lambda call: call == 1)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1}
    assert "could not be asked" in ran.found[0] and "words.txt" in ran.found[0]
    assert _text(project) == "new" and not list(project.glob(f".contexer/runs/*/{ASKING}"))


async def _left_on_the_found_code(project: Path, contracts: tuple[Contract, ...], monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A run whose files could not be put back, which leaves what a kill in that moment leaves. The run, and what it said."""
    with monkeypatch.context() as patched:
        _restores_that_fail(patched, lambda call: call >= 2)
        with pytest.raises(SnapshotError) as failed:
            await _run(project, contracts, [{"greets.txt": "new"}])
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
    assert outcome.terminal == "succeeded" and _text(project) == "new"
    [told] = [message for message in heard if "was ended while" in message]
    assert "the code as it was found" in told and "attempt 1" in told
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
        with pytest.raises(Exception, match="was ended while the project held the code as it was found"):
            asyncio.run(start())
    # Nothing was started: no folder and no snapshot of its own, no turn, and what was saved is still there.
    assert [folder.name for folder in (project / ".contexer" / "runs").iterdir()] == [run] and agent.prompts == []
    assert _text(project) == "old" and saved is not None and ShadowRepo(project).resolve(f"{run}/1") == saved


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


def test_a_newer_run_ends_what_an_older_one_left(tmp_path: Path) -> None:
    """It took the files as they were. Said once more, it would no longer be true of them."""
    runs = tmp_path / ".contexer" / "runs"
    for name, holds in (("20261224-100000-aaaa", ASKING), ("20261224-110000-bbbb", None), ("not a run", ASKING)):
        (runs / name).mkdir(parents=True)
        if holds:
            (runs / name / holds).write_text('{"attempt": 2}', encoding="utf-8")
            (runs / name / "checkpoint.sqlite").touch()
    # The second one is a `contexer verify`: it has no checkpoint, and took no snapshot of the files.
    assert "20261224-100000-aaaa --attempt 2" in left_asking(tmp_path)
    (runs / "20261224-110000-bbbb" / "checkpoint.sqlite").touch()
    assert left_asking(tmp_path) == ""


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


def test_what_an_earlier_run_left_unjudged_is_read_from_its_records(tmp_path: Path) -> None:
    runs = tmp_path / ".contexer" / "runs"

    def ran(name: str, record: Any) -> None:
        (runs / name).mkdir(parents=True)
        (runs / name / "run.json").write_text(json.dumps(record), encoding="utf-8")

    one, two, three, four = (f"2026122{k}-100000-aaaa" for k in range(1, 5))
    ran(one, {"not_judged_since": {"a/x": one, "a/passed": one, "a/settled": one, "a/odd": "../../elsewhere"}})
    ran(two, {"not_judged_since": {"a/settled": ""}, "baseline": None})
    ran(three, {"baseline": {"passed": ["a/passed"]}})
    ran(four, {"not_judged_since": {"a/x": four}})
    asked = ["a/x", "a/passed", "a/settled", "a/odd", "a/other"]
    assert not_judged_since(tmp_path, asked, four) == {"a/x": one}  # four is this run
    (runs / three / "run.json").write_text("not json", encoding="utf-8")
    assert not_judged_since(tmp_path, asked, four) == {"a/x": one, "a/passed": one}
    assert not_judged_since(tmp_path / "nowhere", asked, four) == {}


# -- a run that ends on something else -------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_that_fails_its_goal_keeps_its_ending_and_names_the_check(tmp_path: Path) -> None:
    old, _new, _agent = WRONG["the table is dropped and made again"]
    project, contracts = _with_rows(tmp_path, old)
    wrong = _server('"wrong"', at_start='if "due" not in columns(): db().execute("drop table tasks"); db().execute("create table tasks(title, due)")')
    ran = await _run(project, contracts, [{"server.py": wrong}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}
    assert re.search(rf"a person has to decide about {re.escape(KEEPS)}", ran.outcome.reason)
