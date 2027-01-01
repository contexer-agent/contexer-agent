"""An earlier check that fails on the data, and not on the change, costs no attempt and no coding turn (issue 370).

Seen live on 0.11.0: attempt 3 proved the whole goal and was put back to attempt 2, because two earlier checks of another
page failed on rows that Contexer's own checks had stored. In the turn before, the coding agent had deleted every row of
two tables to make them pass.

So: before such a check has a repair asked for it, or an attempt undone, the code as it was found is asked once, on the
data as it is now. When the check fails there in the same way nothing says that the change is why: it is named as not
judged, the attempt is kept, and the run ends for a person. In every other case (it passes there, it fails for another
reason, or the question cannot be put) it is a regression, as before. Why nothing excuses such a check, and what is said of
it: tests/test_left_to_a_person.py.

The app is a real process that keeps its rows outside the project, as a database does. The checks are asked over HTTP by
a runner with no browser; the server, the snapshots, the gate and the graph are real.
"""

from __future__ import annotations

import asyncio
import html
import http.server
import io
import json
import re
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.appserver.detect import free_port
from contexer.appserver.devserver import DevServer, DevServerError
from contexer.checkpoint.shadow import ShadowRepo
from contexer.cli.run_cli import _CtrlC
from contexer.cli.runview import RunView
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.shared import kept_over, score, signatures
from contexer.crew.diagnoser import known_of_the_change
from contexer.crew.triage import AttemptView, Situation, triage_task
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.gate.models import AsFound
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController, facts
from contexer.graph.context import RunEvent
from contexer.graph.found_code import sign_in_of
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import CheckResult, Expectation, ExpectationOutcome
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from tests.test_outlived_service import _Docker, docker  # noqa: F401 - a fixture
from tests.test_stale_server import (
    EARLIER,
    GREETS,
    KEEPS,
    NEW,
    SERVER,
    _check,
    _contract,
    _HttpRunner,
    _project,
    _result,
)

ADDS = f"{NEW}/adds"
# Showing `/greets` stores a row, outside the project. The earlier page says `new` only while nothing is stored, else how
# many rows there are, and stores one more each time it is shown: no two replays of it see the same number.
STORES = SERVER.replace(
    'body = SAID.get(self.path, b"home")',
    'rows = root.parent / "rows"\n        body = SAID.get(self.path, b"home")\n'
    "        held = len(rows.read_text()) if rows.exists() else 0\n"
    '        if self.path == "/greets" or (self.path == "/keeps" and held):\n            rows.write_text("x" * (held + 1))\n'
    '        if self.path == "/keeps" and body == b"new" and held:\n            body = f"{held} rows".encode()',
)
# How often an attempt asks an earlier check that fails: twice, then alone once more (graph/replays.py).
IN_AN_ATTEMPT = 3
# One that is set aside, or that fails as it did in the attempt before, is not replayed alone again.
KNOWN = 2
# And the code as it was found: twice when it fails there, as a failure of an attempt is seen twice.
FOUND = 2


@pytest.fixture(autouse=True)
def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


# What `keeps` expects, as `Expectation.describe` says it: that it holds nothing yet, or a word.
NO_ROWS = 'text of heading "keeps" equals "0 rows"'
SAYS_NEW = 'text of heading "keeps" equals "new"'


class _Asks(_HttpRunner):
    """`_HttpRunner`, which notes the greeting on the disk at each ask: which files the app was asked on.

    A check still holds when the app answers `new`. What it `expects` is what the result says of it.
    """

    expects: dict[str, str] = {"keeps": NO_ROWS}
    project = Path()
    on_disk: list[tuple[str, str]] = []
    before: Callable[[str], None] = staticmethod(lambda _ask: None)

    def _ask(self, url: str, cid: str) -> CheckResult:
        ask = f"{cid}:{type(self).asked.count(cid) + 1}"
        type(self).on_disk.append((ask, _text(type(self).project)))
        type(self).before(ask)
        seen = super()._ask(url, cid)
        for outcome in seen.outcomes:
            outcome.description = type(self).expects.get(cid, outcome.description)
        return seen

    async def run(self, *args: Any, **kwargs: Any) -> list[CheckResult]:
        results = await super().run(*args, **kwargs)
        await asyncio.sleep(0.01)  # a browser gives way all the time: here a stop that was asked for arrives
        return results


@pytest.fixture
def theirs() -> Iterator[str]:
    """An app somebody else runs. It says `new` on every page."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("content-length", "3")
            self.end_headers()
            self.wfile.write(b"new")

        def log_message(self, *_args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _text(project: Path, name: str = "greets.txt") -> str:
    return (project / name).read_text(encoding="utf-8")


def _app(root: Path, extra: str = "", server: str = STORES, goal: tuple[str, ...] = ("greets",)) -> tuple[Path, tuple[Contract, Contract]]:
    project, new, earlier = _project(root, extra)
    (project / "server.py").write_text(server, encoding="utf-8")
    if goal != ("greets",):
        (project / "adds.txt").write_text("old", encoding="utf-8")
        new = _contract(ContractStore(project), NEW, *goal)
    return project, (new, earlier)


async def _run(
    project: Path,
    contracts: tuple[Contract, ...],
    turns: list[dict[str, str | None]],
    *,
    rounds: int = 1,
    before: Callable[[str], None] = lambda _ask: None,
    heard: Callable[[str], None] = lambda _message: None,
    limited: set[str] | None = None,
    failing: set[str] | None = None,
    url: str | None = None,
    review: bool = False,
    stop: _CtrlC | None = None,
    agent: ScriptedAgent | None = None,
    base: type[_Asks] = _Asks,
    expects: str = NO_ROWS,
    goal: str = "",
) -> SimpleNamespace:
    wanted = {"keeps": expects, **({"greets": goal} if goal else {})}
    named: dict[str, Any] = {"asked": [], "on_disk": [], "project": project, "before": staticmethod(before), "expects": wanted}
    runner = type("_Runner", (base,), {**named, "limited": limited or set(), "failing": failing or set()})
    details: list[RunEvent] = []

    def on_detail(event: RunEvent) -> None:
        details.append(event)

    def on_event(_kind: str, message: str) -> None:
        heard(message)
        said.append(message)

    said: list[str] = []
    agent = agent or ScriptedAgent(turns)
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=rounds, review=review), runner=runner(), url=url, on_event=on_event, on_detail=on_detail
    )
    going = controller.run(contracts[0], list(contracts[1:]))
    outcome = await (going if stop is None else stop.watch(going))
    log = project.parent / "starts.log"
    return SimpleNamespace(
        outcome=outcome,
        prompts=agent.prompts,
        asked=runner.asked,
        on_disk=dict(runner.on_disk),
        starts=log.read_text(encoding="utf-8").count("start") if log.exists() else 0,
        said=said,
        details=details,
        found=[m for m in said if "the code as it was found" in m and KEEPS in m],
    )


# -- it fails on both codes: named, and nothing is spent or undone for it ------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("rounds", [2, 0], ids=["with rounds left", "on the last attempt"])
async def test_the_attempt_that_proves_the_goal_is_kept_when_an_earlier_check_fails_on_what_the_checks_left(tmp_path: Path, rounds: int) -> None:
    """Accepts #370: the attempt is kept, the run says which check could not be judged and why, and no turn is spent on it."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}, {"notes.txt": "x"}, {"notes.txt": "y"}], rounds=rounds)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.best_attempt == 1, ran.outcome.reason
    assert len(ran.prompts) == 1 and _text(project) == "new"
    # Named, not counted against the change, and never proven.
    decision = _result(ran.outcome, 1).decision
    assert ran.outcome.not_judged == [KEEPS] == decision.not_judged == list(decision.fails_as_found)
    assert ran.outcome.regressions == {} and (decision.verified, decision.refuted, decision.total) == (1, 0, 2)
    assert not _check(_result(ran.outcome, 1), KEEPS).passed and ran.outcome.attempts[0].signatures == []
    assert "Every other check proven" in ran.outcome.reason and KEEPS in ran.outcome.reason
    for why in ("also fails on the code as it was found", "no [app] reset is set", "a migration", "not proven"):
        assert why in ran.outcome.reason, why
    assert "were not replayed before" not in ran.outcome.reason  # they were: that is another reason
    assert "may rest on it" not in ran.outcome.reason  # that is said of a check that passed
    # What it cost: one start of the app, and one replay of that check alone, on the files as they were found.
    assert ran.starts == 1 + 1 + 1
    assert ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + FOUND and ran.asked.count("greets") == 1
    assert [ran.on_disk[f"keeps:{k}"] for k in range(2, 7)] == ["new"] * IN_AN_ATTEMPT + ["old"] * FOUND
    assert len(ran.found) == 1


@pytest.mark.anyio
async def test_the_question_is_put_once_in_a_run_and_a_repair_is_for_what_else_fails(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    turns: list[dict[str, str | None]] = [{"greets.txt": "wrong"}, {"greets.txt": "almost"}, {"greets.txt": "new"}]
    ran = await _run(project, contracts, turns, rounds=2)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.best_attempt == 3, ran.outcome.reason
    assert [a.reverted_to for a in ran.outcome.attempts] == [None, None, None] and ran.outcome.not_judged == [KEEPS]
    # The coding agent is asked for the goal alone: told of the earlier check, it deleted the rows.
    for prompt in ran.prompts[1:]:
        assert GREETS.split("/")[1] in prompt and KEEPS not in prompt and "regression" not in prompt.lower()
        assert not re.search(r"\d+ rows", prompt)
    assert ran.starts == 1 + 3 + 1 and ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + FOUND + 2 * KNOWN and len(ran.found) == 1
    # Each attempt was judged on its own files, on an app started on them.
    assert [_check(_result(ran.outcome, n), GREETS).outcomes[0].actual for n in (1, 2, 3)] == ["wrong", "almost", "new"]


@pytest.mark.anyio
async def test_an_attempt_that_changed_no_file_is_the_code_as_it_was_found(tmp_path: Path) -> None:
    """The failure there is was seen on it: nothing is put back, started or replayed to learn the same."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{}, {"greets.txt": "new"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS]
    assert ran.starts == 1 + 1 and ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + KNOWN and KEEPS not in ran.prompts[1]


@pytest.mark.anyio
async def test_a_database_a_coding_turn_changed_is_named_beside_the_checks_as_what_may_be_why(tmp_path: Path) -> None:
    """A migration changes it, so the question is put; whose rows they are is not known, and it is not said to be."""
    project, contracts = _app(tmp_path)
    (project / ".gitignore").write_text("*.db\n", encoding="utf-8")
    (project / "dev.db").write_text("one", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "new", "dev.db": "another"}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS]
    assert "dev.db" in _result(ran.outcome, 1).decision.fails_as_found_why


@pytest.mark.anyio
async def test_a_check_the_data_failed_that_passes_in_another_attempt_is_named_as_a_pass_that_may_rest_on_the_data(tmp_path: Path) -> None:
    """Data explains a failure. It is no reason to take a pass without a word when that data is gone."""
    project, contracts = _app(tmp_path)
    second_attempt = f"keeps:{1 + IN_AN_ATTEMPT + FOUND + 1}"

    def rows_go(ask: str) -> None:
        if ask == second_attempt:
            (tmp_path / "rows").unlink()

    ran = await _run(project, contracts, [{"greets.txt": "wrong"}, {"greets.txt": "new"}], before=rows_go)

    assert _result(ran.outcome, 1).decision.not_judged == [KEEPS]
    assert ran.outcome.terminal == "succeeded" and ran.outcome.not_judged == [] and _check(_result(ran.outcome, 2), KEEPS).passed
    [caveat] = [said for said in ran.outcome.caveats if KEEPS in said]
    assert "on the code as it was found" in caveat and "may rest on" in caveat and caveat in ran.outcome.reason


# -- the change is why, or nothing says that it is not: a regression, as before --------------------------------------------------


@pytest.mark.anyio
async def test_a_check_the_change_broke_is_repaired_as_before_and_the_agent_is_told_the_data_is_not_why(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path, server=SERVER)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "broken"}, {"keeps.txt": "new"}])

    first = _result(ran.outcome, 1).decision
    assert first.regressions == {KEEPS: 1} and first.not_judged == [] and first.outcome == "fail"
    assert "regression" in ran.prompts[1].lower() and f"{KEEPS} passes on the code as it was found, on the data as it is now" in ran.prompts[1]
    assert ran.outcome.terminal == "succeeded" and ran.outcome.not_judged == []
    assert ran.starts == 1 + 2 + 1 and ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + 1 + 1
    assert _text(project, "keeps.txt") == "new"


@pytest.mark.anyio
async def test_a_check_that_fails_for_another_reason_on_the_code_as_it_was_found_stays_a_regression(tmp_path: Path) -> None:
    """The rows fail it there and the change fails it here. It is not a pass, and not the data's either."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "broken"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    assert ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + FOUND
    [said] = ran.found
    assert "another reason" in said and "5 rows" in said  # what the second of its two tries saw


class _SentAway(_Asks):
    """`keeps` starts signed in, and the app sends it from `/login` to `/app`: at times before its first step, at times after."""

    sent = "from /login to /app"

    def _ask(self, url: str, cid: str) -> CheckResult:
        seen = super()._ask(url, cid)
        if cid == "keeps" and not seen.passed and _text(type(self).project) == "old":
            seen.redirect, seen.redirect_advice = type(self).sent, 'it started signed in with the [auth] account: give it "login": false'
        return seen


SIGNS_IN = """
[auth]
url = "{at}"
steps = [{{ action = "click", target = {{ role = "button", name = "Sign in" }} }}]
expect = [{{ kind = "url", contains = "/app" }}]
"""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("at", "sent", "excused"),
    [
        ("/login", "from /login to /app", True),
        ("http://localhost:9/login/?next=%2F", "from /login to /app", True),
        ("/login", "from / to /home", False),  # every visitor is sent on there, and the check passed that way
        ("/", "from / to /home", False),
        ("", "from /login to /app", False),
    ],
)
async def test_a_check_of_the_sign_in_page_that_is_sent_away_from_it_there_is_not_the_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: str, sent: str, excused: bool
) -> None:
    async def sign_in(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"cookies": [], "origins": []}

    monkeypatch.setattr(CheckRunner, "sign_in", sign_in)  # the run signs in with a runner of its own before the first turn
    project, contracts = _app(tmp_path, SIGNS_IN.format(at=at) if at else "")
    base = type("_Away", (_SentAway,), {"sent": sent})
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "broken"}, {"keeps.txt": "broken again"}], rounds=1, base=base)

    [said] = ran.found[:1]
    if not excused:
        assert "another reason" in said and ran.outcome.regressions == {KEEPS: 1}
        return
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and ran.outcome.regressions == {}
    about = contracts[1].criteria[0].check
    assert about is not None and sign_in_of(about, at) == at
    sent_on = about.model_copy(update={"expect": [*about.expect, Expectation(kind="url", contains="/app")]})
    assert sign_in_of(sent_on, at) is None  # that it is sent on is what such a check is about
    assert len(ran.prompts) == 1 and '"login": false' in said and "the checks stored" not in said and '"login": false' in ran.outcome.reason


@pytest.mark.anyio
async def test_a_larger_number_than_the_code_as_it_was_found_shows_later_is_the_changes(tmp_path: Path) -> None:
    """`99 rows` each time on the changed code, and a few on the code as it was found: rows the checks store only become more."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "99 rows"}], rounds=0, expects=SAYS_NEW)

    assert _check(_result(ran.outcome, 1), KEEPS).outcomes[0].actual == "99 rows"
    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    assert "another reason" in ran.found[0]


@pytest.mark.anyio
async def test_a_smaller_number_goes_to_a_person_with_both_numbers(tmp_path: Path) -> None:
    """`0 rows` each time on the changed code: it lost them, or it was asked before the checks had stored any. Nothing tells
    the two apart, so it is no regression a repair is asked for, and no pass.
    """
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new", "keeps.txt": "0 rows"}], rounds=0, expects=SAYS_NEW)

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and ran.outcome.best_attempt == 1
    seen = ran.outcome.final.decision.fails_as_found[KEEPS]
    assert "0 rows" in seen.here and "0 rows" not in seen.there and "rows" in seen.there
    assert seen.here.rstrip(".") in ran.outcome.reason and seen.there.rstrip(".") in ran.outcome.reason


@pytest.mark.anyio
async def test_a_guarded_check_the_change_breaks_is_not_excused_beside_one_the_data_fails(tmp_path: Path) -> None:
    """Any check that passed before the first turn is guarded, whoever approved its contract and whatever was known of it
    then: a contract noted as not proven when it was approved is replayed there too. Each check gets an answer of its own.
    """
    project, contracts = _app(tmp_path)
    (project / "adds.txt").write_text("new", encoding="utf-8")
    noted = _contract(ContractStore(project), "noted", "adds")
    ran = await _run(project, (*contracts, noted), [{"greets.txt": "new", "adds.txt": "broken"}, {"adds.txt": "new"}])

    first = _result(ran.outcome, 1).decision
    assert first.regressions == {"noted/adds": 1} and first.not_judged == list(first.fails_as_found) == [KEEPS] and first.outcome == "fail"
    assert "noted/adds passes on the code as it was found" in ran.prompts[1] and KEEPS not in ran.prompts[1]
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS] and _text(project, "adds.txt") == "new"
    assert ran.starts == 1 + 2 + 1  # one start and one replay for both


@pytest.mark.anyio
async def test_a_check_the_data_fails_is_a_regression_once_a_later_attempt_fails_it_otherwise(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "wrong"}, {"greets.txt": "new", "keeps.txt": "broken"}])

    assert _result(ran.outcome, 1).decision.not_judged == [KEEPS]
    second = _result(ran.outcome, 2).decision
    assert second.regressions == {KEEPS: 2} and second.not_judged == [] and ran.outcome.terminal == "failed_checks"
    assert len(ran.found) == 1  # asked in attempt 1, and not again
    # And undone for it, as now: that the data failed the check in attempt 1 does not excuse attempt 2.
    assert ran.outcome.attempts[1].reverted_to == 1 and _text(project, "keeps.txt") == "new"


@pytest.mark.anyio
async def test_a_check_that_passes_there_on_its_second_try_is_a_regression(tmp_path: Path) -> None:
    """One failure on a server that has just started says little: the same doubt a failing attempt gets."""
    project, contracts = _app(tmp_path, server=SERVER)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0, failing={"keeps:2", "keeps:3", "keeps:4", "keeps:5"})

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1}
    assert ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + FOUND


@pytest.mark.anyio
async def test_an_app_that_limits_the_question_gives_no_answer(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0, limited={"keeps:5"})

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1}
    assert "could not be asked" in ran.found[0]


# -- when it is not asked ------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_an_app_at_a_url_has_no_code_as_it_was_found_to_ask(tmp_path: Path, theirs: str) -> None:
    """What serves it is not Contexer's to change. The run says so once, and the check counts as it did."""
    project, contracts = _app(tmp_path)
    fails = {f"keeps:{k}" for k in range(2, 20)} | {f"greets:{k}" for k in range(1, 20)}
    ran = await _run(project, contracts, [{"greets.txt": "one"}, {"greets.txt": "two"}], url=theirs, failing=fails)

    assert ran.outcome.regressions == {KEEPS: 1} and ran.outcome.terminal == "failed_checks"
    assert ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT + KNOWN and set(ran.on_disk.values()) == {"old", "one", "two"}
    assert len(ran.found) == 1 and "--url" in ran.found[0] and "could not be asked" in ran.found[0]
    assert ran.on_disk["keeps:4"] == "one" and ran.on_disk["keeps:5"] == "two"  # the files stayed the attempt's


@pytest.mark.anyio
@pytest.mark.parametrize("path", [".env", "node_modules/a/i.js"])
async def test_what_no_snapshot_holds_cannot_be_put_back_so_nothing_is_asked(tmp_path: Path, path: str) -> None:
    """With a changed `.env`, or a patched package, it would not be the code as it was found that answers."""
    project, contracts = _app(tmp_path)
    (project / ".gitignore").write_text(".env\nnode_modules/\n", encoding="utf-8")
    (project / path).parent.mkdir(parents=True, exist_ok=True)
    (project / path).write_text("A=1\n", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "new", path: "A=2222\n"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1}
    assert ran.starts == 1 + 1 and ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT
    [said] = ran.found
    assert "could not be asked" in said and path.rsplit("/", 1)[0] in said


@pytest.mark.anyio
async def test_a_secret_file_that_was_deleted_and_put_back_is_no_reason_not_to_ask(tmp_path: Path) -> None:
    """It is named as changed in a turn, and it is what it was: the code as it was found runs on its own `.env`."""
    project, contracts = _app(tmp_path)
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    (project / ".env").write_text("A=1\n", encoding="utf-8")
    ran = await _run(project, contracts, [{"greets.txt": "new", ".env": None}], rounds=0)

    assert _text(project, ".env") == "A=1\n" and ran.outcome.attempts[0].outside_changes == [".env"]
    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    assert ran.starts == 1 + 1 + 1 and "could not be asked" not in ran.found[0]


@pytest.mark.anyio
async def test_a_service_that_goes_on_without_its_command_may_run_the_changed_code_so_nothing_is_asked(
    tmp_path: Path,
    docker: _Docker,  # noqa: F811
) -> None:
    """Ending `docker compose up db` ends the client. What the container runs is known to nobody, and nothing here changes it."""
    project, contracts = _app(tmp_path)
    with (project / "contexer.toml").open("a", encoding="utf-8") as config:
        config.write(f'\n[[app.services]]\nname = "db"\nstart = {docker.command(project)}\nport = {free_port()}\n')
    ran = await _run(project, contracts, [{"greets.txt": "new"}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    # It is known since the restart for the attempt, so the project never holds the other code.
    assert ran.starts == 1 + 1 and [ran.on_disk[f"keeps:{k}"] for k in range(2, 2 + IN_AN_ATTEMPT)] == ["new"] * IN_AN_ATTEMPT
    [said] = ran.found
    assert "could not be asked" in said and "the service db goes on when its command is stopped" in said


# -- what is put back, and when the run ends in between ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_an_app_that_does_not_start_on_the_code_as_it_was_found_gives_no_answer_and_starts_again_for_the_next_attempt(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    server = STORES.replace("if (root / \"wont-start.txt\").exists():", "if (root.parent / \"blocked\").exists():")
    project, contracts = _app(tmp_path, server=server)

    def stops_starting(ask: str) -> None:
        if ask == f"keeps:{1 + IN_AN_ATTEMPT}":
            blocked.touch()

    def starts_again(message: str) -> None:
        if "could not be asked" in message:
            assert _text(project) == "new"  # the files are the attempt's again, whatever became of the app
            blocked.unlink()

    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {"notes.txt": "x"}]
    ran = await _run(project, contracts, turns, before=stops_starting, heard=starts_again)

    assert _result(ran.outcome, 1).decision.regressions == {KEEPS: 1} and KEEPS in ran.prompts[1]
    assert "did not start on it" in ran.found[0] and "exited with code 1" in ran.found[0]
    assert _check(_result(ran.outcome, 2), GREETS).passed and ran.starts == 1 + 1 + 2 + 1  # a start that ends at once is tried twice
    assert len(ran.found) == 1


@pytest.mark.anyio
async def test_a_run_stopped_while_the_code_as_it_was_found_is_asked_keeps_the_attempt_and_can_go_on(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    stop = _CtrlC(Console(quiet=True), SimpleNamespace(stop=lambda: None))

    def pressed(ask: str) -> None:
        if ask == f"keeps:{2 + IN_AN_ATTEMPT}":
            assert _text(project) == "old"
            stop._pressed(signal.SIGINT, None)

    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(_run(project, contracts, [{"greets.txt": "new"}], before=pressed, stop=stop))
    finally:
        stop.remove()

    [run] = (project / ".contexer" / "runs").iterdir()
    shadow = ShadowRepo(project)
    # Nothing was scored yet, so the project is as it was found, as after any stop before that. The unfinished work that
    # is kept is the attempt's and not the code that was asked.
    assert _text(project) == "old"
    stopped = shadow.resolve(f"{run.name}/stopped")
    assert stopped is not None and shadow.read_file(stopped, "greets.txt") == "new"

    runner = type("_Again", (_Asks,), {"asked": [], "on_disk": [], "project": project, "limited": set(), "failing": set()})
    controller = GraphController(project, ScriptedAgent([]), RunSettings(max_repair_rounds=1, review=False), runner=runner())
    outcome = await controller.resume(run.name)
    # The app was not running yet when the question was put again. No turn is spent on it: the agent has none to give.
    assert outcome.terminal == "needs_human" and outcome.not_judged == [KEEPS] and len(outcome.attempts) == 1, outcome.reason
    assert _text(project) == "new"


def _packages(*names: str) -> str:
    return json.dumps({"dependencies": dict.fromkeys(names, "1")})


@pytest.mark.anyio
async def test_a_changed_dependency_is_installed_for_the_code_as_it_was_found_and_for_the_change_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, contracts = _app(tmp_path)
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    installed: list[list[str]] = []
    monkeypatch.setattr(
        DevServer, "_install", lambda self: installed.append(list(json.loads((self.plan.cwd / "package.json").read_text(encoding="utf-8"))["dependencies"]))
    )
    ran = await _run(project, contracts, [{"greets.txt": "new", "package.json": _packages("a", "b")}])

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    assert installed == [["a", "b"], ["a"], ["a", "b"]]  # the attempt's, the question's, and what is left fits the files
    assert json.loads(_text(project, "package.json")) == json.loads(_packages("a", "b"))


@pytest.mark.anyio
async def test_an_install_that_fails_for_the_code_as_it_was_found_gives_no_answer_and_is_not_held_against_the_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app is started without an install that failed, so on the packages of the change. What it shows is not that code's."""
    project, contracts = _app(tmp_path)
    (project / "package.json").write_text(_packages("a"), encoding="utf-8")
    (project / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (project / "node_modules" / "a").mkdir(parents=True)
    installed: list[list[str]] = []

    def install(server: DevServer) -> None:
        installed.append(list(json.loads((server.plan.cwd / "package.json").read_text(encoding="utf-8"))["dependencies"]))
        if installed[-1] == ["a"]:
            raise DevServerError("`npm install` exited with code 1")

    monkeypatch.setattr(DevServer, "_install", install)
    ran = await _run(project, contracts, [{"greets.txt": "new", "package.json": _packages("a", "b")}], rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.outcome.regressions == {KEEPS: 1} and ran.outcome.not_judged == []
    [said] = ran.found
    assert "could not be asked" in said and "its install did not work" in said and ran.asked.count("keeps") == 1 + IN_AN_ATTEMPT
    assert installed == [["a", "b"], ["a"], ["a", "b"]] and _text(project) == "new"
    assert _result(ran.outcome, 1).install_problem == "" and not any("install failed" in said for said in ran.outcome.caveats)


@pytest.mark.anyio
async def test_the_reset_the_code_as_it_was_found_ran_is_run_again_on_the_files_that_are_left(tmp_path: Path) -> None:
    """A reset may build the tables too. Left as the old code builds them, the app a person opens next does not work."""
    reset = "import pathlib\nroot = pathlib.Path(__file__).parent\n(root.parent / 'schema').write_text((root / 'greets.txt').read_text())\n"
    project, contracts = _app(tmp_path, extra=f"reset = '\"{sys.executable}\" reset.py'\n")
    (project / "reset.py").write_text(reset, encoding="utf-8")
    schemas: list[tuple[str, str]] = []
    ran = await _run(project, contracts, [{"greets.txt": "new"}], before=lambda ask: schemas.append((ask, _text(tmp_path, "schema"))))

    assert ran.outcome.terminal == "needs_human" and ran.outcome.not_judged == [KEEPS], ran.outcome.reason
    assert dict(schemas)[f"keeps:{2 + IN_AN_ATTEMPT}"] == "old" and _text(tmp_path, "schema") == "new"
    assert "[app] reset ran before each check" in ran.outcome.reason


# -- an attempt that proved more of the goal and is undone -------------------------------------------------------------------------


@pytest.mark.anyio
async def test_an_attempt_that_proved_more_of_the_goal_and_is_undone_is_said_at_the_end(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path, server=SERVER, goal=("greets", "adds"))
    turns: list[dict[str, str | None]] = [{"greets.txt": "new"}, {"adds.txt": "new", "keeps.txt": "broken"}]
    ran = await _run(project, contracts, turns)

    assert ran.outcome.attempts[1].reverted_to == 1 and ran.outcome.best_attempt == 1 and ran.outcome.terminal == "failed_checks"
    assert len(ran.found) == 1  # no round is left, and whether attempt 2 is kept hangs on it
    told = "Attempt 2 proved 2 of the goal's 2 checks, more than attempt 1 (1)"
    assert told in ran.outcome.reason and KEEPS in ran.outcome.reason[ran.outcome.reason.index(told) :]
    assert f"`contexer restore {ran.outcome.run_id} --attempt 2`" in ran.outcome.reason
    assert _text(project, "keeps.txt") == "new"


@pytest.mark.anyio
async def test_that_attempt_is_kept_when_the_check_fails_on_both_codes(tmp_path: Path) -> None:
    """The live run: attempt 1 leaves the earlier check alone, the rows come with attempt 2, which proves the goal but for one check."""
    server = STORES.replace('if self.path == "/greets" or', 'if (self.path == "/greets" and body == b"new") or')
    project, contracts = _app(tmp_path, server=server, goal=("greets", "adds"))
    ran = await _run(project, contracts, [{"notes.txt": "x"}, {"greets.txt": "new"}])

    assert _check(_result(ran.outcome, 1), KEEPS).passed
    assert ran.outcome.best_attempt == 2 and ran.outcome.attempts[1].reverted_to is None and _text(project) == "new"
    assert ran.outcome.not_judged == [KEEPS] and "more than attempt" not in ran.outcome.reason


# -- the gate, the order of attempts, and what each reader is told -------------------------------------------------------------------


def _outcome(contract_id: str, actual: dict[str, str], **seen: Any) -> ContractOutcome:
    """One contract whose checks expect `new` and saw ``actual``."""
    rows = []
    for cid, said in actual.items():
        outcomes = [ExpectationOutcome(description=f"{cid} says new", passed=said == "new", actual=said)]
        result = CheckResult(criterion_id=cid, passed=said == "new", outcomes=outcomes, **(seen if said != "new" else {}))
        rows.append(CriterionResult(criterion_id=cid, description=cid, passed=result.passed, evidence=result.summary(), method="assertion", check_result=result))
    check = {"steps": [], "expect": [{"kind": "visible", "target": {"text": "new"}}]}
    criteria = [{"id": cid, "description": f"It {cid}", "verification_method": "interactive_test", "check": check} for cid in actual]
    made = Contract.model_validate({"version": 1, "id": contract_id, "goal": "g", "criteria": criteria}).approved_by("tester")
    return ContractOutcome(contract=made, verification=VerificationResult(passed=all(r.passed for r in rows), criteria_results=rows))


def _decided(goal: dict[str, str], keeps: str, as_found: bool = False) -> RunResult:
    outcomes = [_outcome(NEW, goal), _outcome(EARLIER, {"keeps": keeps})]
    seen = {KEEPS: AsFound(there="4 rows")} if as_found else {}
    decision = decide(outcomes, as_found=seen, as_found_why="no reset")
    return RunResult(run_id="r", project_dir="p", started_at="now", contracts=outcomes, decision=decision)


def test_the_gate_leaves_out_such_a_check_and_says_why_in_words_of_its_own() -> None:
    result = _decided({"greets": "new"}, "3 rows", as_found=True)
    decision = result.decision

    assert decision.outcome == "pass" and decision.not_judged == list(decision.fails_as_found) == [KEEPS] and decision.reasons == []
    assert decision.proven_count() == "1 of 2 checks" and "1 not judged" in decision.headline()
    for said in (decision.not_judged_line(), decision.not_proven()):
        assert "also fails on the code as it was found" in said and KEEPS in said and "not replayed before" not in said
    assert "no reset" in decision.not_judged_line()
    assert score(result, NEW) == 1 and signatures(result) == set()
    # One that passes ran, and counts; and nobody else than a run says such a thing.
    assert _decided({"greets": "new"}, "new", as_found=True).decision.not_judged == []
    assert _decided({"greets": "new"}, "3 rows").decision.outcome == "fail"


def test_an_attempt_is_not_passed_over_for_a_check_the_data_fails() -> None:
    checks = {GREETS, ADDS, KEEPS}
    before = _decided({"greets": "new", "adds": "old"}, "new")
    after = _decided({"greets": "old", "adds": "new"}, "3 rows", as_found=True)
    assert kept_over(after, before, NEW, checks) == "neither"  # another check of the goal was lost: as before
    same_goal = _decided({"greets": "new", "adds": "almost"}, "3 rows", as_found=True)
    assert kept_over(same_goal, before, NEW, checks) == "later"
    assert kept_over(_decided({"greets": "new", "adds": "almost"}, "3 rows"), before, NEW, checks) == "worse"
    # Only the attempt the data fails is excused: one that breaks the check in another way is held to it.
    data = _decided({"greets": "new", "adds": "old"}, "3 rows", as_found=True)
    assert kept_over(_decided({"greets": "new", "adds": "new"}, "broken"), data, NEW, checks) == "worse"
    assert kept_over(data, _decided({"greets": "new", "adds": "new"}, "broken"), NEW, checks) == "better"


def _failure(said: str, **seen: Any) -> CriterionResult:
    verification = _outcome(EARLIER, {"keeps": said}, **seen).verification
    assert verification is not None
    return verification.criteria_results[0]


@pytest.mark.parametrize(
    ("then", "now", "same"),
    [
        ("GET /api/loans/7 500", "GET /api/loans/12 500", True),
        ("GET /api/loans 404", "GET /api/loans 500", False),  # a status is not a number of rows
    ],
)
def test_a_status_is_no_number_that_may_become_more(then: str, now: str, same: bool) -> None:
    [was, seen] = [facts.failure_words(_failure(said)) for said in (then, now)]
    assert facts.same_failure(was, seen) is same


def test_what_the_apps_server_did_is_part_of_a_failure() -> None:
    """The page says "not visible" for a crash of the change and for a row too many: those are not one failure."""

    def words(*trouble: str) -> str:
        return facts.failure_words(_failure("not visible", server_trouble=list(trouble)))

    assert words("GET /api/loans 500") != words() and words("GET /api/loans 500") != words("GET /api/loans 503")
    assert words("GET /api/loans 503 after 20.9 s") == words("GET /api/loans 503 after 4.2 s")
    assert words("GET /api/loans/7 500") == words("GET /api/loans/12 500")  # the row another replay stored


def test_triage_and_the_diagnoser_are_told_that_such_a_check_is_nobodys_to_repair() -> None:
    attempt = AttemptView(n=1, outcome="fail", refuted=1, failing=[GREETS])
    told = triage_task(Situation(attempts=[attempt], rounds_left=2, findings="x", goal_contract=NEW, baseline_ran=True, not_judged=[KEEPS]))
    known = told[told.index("## What is known") :]
    assert KEEPS in known and "code as it was found" in known and "not to be repaired" in known

    lines = " ".join(known_of_the_change(True, [KEEPS], []))
    assert KEEPS in lines and "code as it was found" in lines and "not yours to explain" in lines
    assert "code as it was found" not in " ".join(known_of_the_change(True, [], []))


@pytest.mark.anyio
async def test_the_view_the_report_and_the_pull_request_give_that_reason(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, [{"greets.txt": "new"}])

    view = RunView(Console(record=True, width=200, force_terminal=False, color_system=None, file=io.StringIO()))
    for event in ran.details:
        view.handle(event)
    shown = view.console.export_text()
    assert "1 earlier check not judged (fails on the code as it was found too)" in shown and "no replay before the first turn" not in shown

    report = (Path(ran.outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    body = pull_request_body(ran.outcome, contracts[0])
    for text in map(html.unescape, (report, body[body.index("### Not judged") :])):
        assert "also fail on the code as it was found" in text and "The app keeps" in text and "no [app] reset is set" in text
        assert "were not replayed before the first turn" not in text
