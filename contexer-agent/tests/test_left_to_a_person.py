"""An earlier check that fails on the code as it was found too: what may be said of it, and who decides (issue 370).

The first version of the fix took such a failure for the data's, and let the run end as succeeded. Its review found four
ordinary ways to a wrong app that ended so: a migration that forgets a page, a table made again without its rows, a row
the new form stores and an old page cannot show, and a coding turn that empties a table. Each fails the check on both
codes. So the attempt that proved the goal is kept, and the run succeeds beside such a check only when two replays on the
code as it was found saw more and more of the same. Without that a person decides.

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
    ran = await _run(project, contracts, [{"server.py": new}], agent=agent([{"server.py": new}]), **kwargs)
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
    ran = await _run(project, contracts, [{"server.py": _server(_then("insert into tasks values(null)"), keeps=NEEDS_TITLES)}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    assert "GET /keeps 500" in ran.found[0] and "no answer" in ran.found[0]


@pytest.mark.anyio
async def test_a_count_that_stands_still_is_no_evidence_that_the_replays_store_it(tmp_path: Path) -> None:
    """Two tasks each time, on both codes: the goal's own form may have stored one, or the change something else."""
    project, contracts = _with_rows(tmp_path, _server(keeps=COUNTS))
    ran = await _run(project, contracts, [{"server.py": _server(_then("insert into tasks values('Eggs')"), keeps=COUNTS)}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and "2 tasks" in ran.outcome.reason


@pytest.mark.anyio
async def test_rows_that_only_the_changed_code_stores_are_no_evidence(tmp_path: Path) -> None:
    """The change makes the earlier page store a row each time it is shown. The code as it was found shows the same count twice."""
    project, contracts = _with_rows(tmp_path, _server(keeps=COUNTS))
    stores_too = _server('"new"', keeps='[db().execute("insert into tasks values(\'Eggs\')"), f"{len(titles())} tasks"][1]')
    ran = await _run(project, contracts, [{"server.py": stores_too}])

    assert [_check(_result(ran.outcome, 1), KEEPS).numbers] == ["more"]
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason


class _Near(_Asks):
    """What the live run saw: no element with the text of the check, and beside it the closest ones the page has."""

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        if not seen.passed:
            said, seen.outcomes[0].actual = seen.outcomes[0].actual, "<no matching element>"
            wanted = "1 row" if said.endswith(" rows") else cid  # a check that asks for a count, and one that does not
            seen.missing_target, seen.near = f'text "{wanted}"', f'no text "{wanted}" on the page; closest: a p with text "{said}"'
        return seen


# Each time the page is shown one more row is stored, as a check that adds one does. It shows Milk, or how many rows there are.
ADDS_ONE = (
    '[db().execute("insert into tasks values(\'Eggs\')"), '
    '"new" if "Milk" in titles() else "%d tasks" % db().execute("select count(*) from tasks").fetchone()[0]][1]'
)


@pytest.mark.anyio
async def test_a_counter_beside_what_a_migration_lost_is_no_evidence(tmp_path: Path) -> None:
    """The change renames the column and forgets the page, so Milk is gone on both codes. Beside it stands a counter, which
    grows as each replay stores a row. That it does says nothing of why Milk is gone.
    """
    migrates = 'if "title" in columns(): db().execute("alter table tasks rename column title to name")'
    project, contracts = _with_rows(tmp_path, _server(keeps=ADDS_ONE))
    ran = await _run(project, contracts, [{"server.py": _server('"new"', keeps=ADDS_ONE, at_start=migrates)}], base=_Near)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.final.decision.to_judge == [KEEPS], ran.outcome.reason
    assert ran.outcome.best_attempt == 1 and ran.outcome.regressions == {} and len(ran.prompts) == 1
    assert [_check(_result(ran.outcome, 1), KEEPS).numbers] == ["other"]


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
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "0 rows"}, {"keeps.txt": "99 rows"}])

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


@pytest.mark.parametrize(
    ("first", "second", "numbers"),
    [
        ("3 rows", "3 rows", ""),
        ("3 rows", "4 rows", "more"),
        ("4 rows", "3 rows", "other"),
        ("3 of 5 rows", "4 of 5 rows", "more"),
        ("3 of 5 rows", "4 of 4 rows", "other"),
        ("(3)", "(4)", "more"),
        ("3 rows", "broken", ""),  # another failure, and not the same with another number
        # A clock moves too, and says nothing of what the checks store.
        ("saved at 12:01", "saved at 12:02", "other"),
        ("on 2026-12-24", "on 2026-12-25", "other"),
        ("3 seconds ago", "9 seconds ago", "other"),
        ("took 1.2 s", "took 1.3 s", "other"),
        ("order-17", "order-18", "other"),
    ],
)
def test_only_a_count_that_became_larger_is_more_of_the_same(first: str, second: str, numbers: str) -> None:
    [before, after] = [_failure(said).check_result for said in (first, second)]
    assert before is not None and after is not None and after.numbers_since(before) == numbers


@pytest.mark.parametrize(
    ("wanted", "closest", "numbers"),
    [
        # The two of the live run's kind: the page shows another number of what the check asks for.
        ('text "1 symptom logged"', 'a p with text "{} symptoms logged in the last 7 days.", a heading "Log a symptom"', "more"),
        ('heading "1 task"', 'a heading "Tasks ({})"', "more"),
        # An element of the same role is among the closest whatever it is called. Its number says nothing of what is missing.
        ('heading "Milk"', 'a heading "Tasks ({})"', "other"),
        ('heading "Milk 2"', 'a heading "Tasks ({})"', "other"),
        ('heading "2"', 'a heading "Tasks ({})"', "other"),
        ('text "Added in the last 7 days"', 'a p with text "{} added in the last 7 days"', "other"),  # 7 days are no count
        ('heading "Milk" in region "1 task"', 'a heading "Tasks ({})"', "other"),  # where it looks is not what it looks for
        # One that grows for each of the two: the count the check asks for is among them.
        ('text "1 task"', 'a p with text "{0} tasks", a heading "Stored: {0}"', "more"),
    ],
)
def test_a_number_beside_a_missing_element_is_a_count_only_when_the_check_asks_for_it(wanted: str, closest: str, numbers: str) -> None:
    def seen(count: int) -> CheckResult:
        found = _failure("<no matching element>", near=f"no {wanted} on the page; closest: {closest.format(count)}").check_result
        assert found is not None
        return found

    assert seen(10).numbers_since(seen(9)) == numbers


def test_a_number_in_an_exception_is_no_count() -> None:
    """A page that fails on a row names it, and the next replay fails on the next one: a migration does that too."""
    [before, after] = [_failure("not visible", page_errors=[f"TypeError: task {n} has no title"]).check_result for n in (5, 6)]
    assert before is not None and after is not None and after.numbers_since(before) == "other"


@pytest.mark.anyio
@pytest.mark.parametrize(("seen", "numbers"), [(["3 rows", "4 rows"], "more"), (["4 rows", "3 rows"], "other"), (["3 rows", "3 rows"], "")])
async def test_the_runner_says_how_the_second_replay_differs_from_the_first(monkeypatch: pytest.MonkeyPatch, seen: list[str], numbers: str) -> None:
    results = [
        CheckResult(criterion_id="c", passed=False, got_to=2, outcomes=[ExpectationOutcome(description="d", passed=False, actual=said)]) for said in seen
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


def test_the_next_run_says_that_the_files_were_not_put_back_and_a_restore_settles_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, contracts = _app(tmp_path)
    run, _said = asyncio.run(_left_on_the_found_code(project, contracts, monkeypatch))

    async def stopped(_self: Any, *_args: Any, **_kwargs: Any) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(GraphController, "run", stopped)

    def told() -> str:
        console = Console(file=io.StringIO(), width=400)
        with pytest.raises(typer.Exit):
            run_cli.execute_graph(console, project, ScriptedAgent([]), ContractStore(project), RunSettings(review=False), contract=contracts[0])
        assert isinstance(console.file, io.StringIO)
        return console.file.getvalue()

    said = told()
    assert run in said and "was ended while" in said and f"contexer restore {run} --attempt 1" in said

    assert CliRunner().invoke(cli, ["restore", run, "--attempt", "1", "--dir", str(project)]).exit_code == 0
    assert _text(project) == "new" and "was ended while" not in told()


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
