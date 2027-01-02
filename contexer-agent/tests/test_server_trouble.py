"""A check that failed while the app's server failed or stalled is seen again before a coding turn is paid for (issue 353).

Seen live on 0.11.0: the dev server stalled for 20.9 s and answered 503 while a check of the goal ran. The Diagnoser
said the cause was not in the code, the app was restarted, the check failed again for another reason, and the repair
prompt still held the 503. The coding agent repaired the 503.

So: a 5xx, a request with no answer or a server that is gone has the goal's own failing checks replayed once on an app
that was started again, whatever a model says; what they show then replaces what they showed before, everywhere; and an
app that really answers 500 goes to its repair after that one replay, and pays for it once for the same failure. A pass on such a
replay counts only when the check's data was put back before it: a page that crashes while nothing is stored does not
crash after another check has stored something.

The app is a real process, so a restart is counted by the process itself. What each replay of a check saw is scripted,
or what the app answered; the rule that joins two replays, the gate, the snapshots and the graph are real. No browser.
"""

from __future__ import annotations

import copy
import http.server
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.shared import signatures
from contexer.graph import GraphController
from contexer.observer.models import BrowserObservation
from contexer.observer.network import answered_late
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import CheckResult
from contexer.verification.runner import CheckRunner, _LimitWaits, _put_data_back
from tests.fakes import AgentScript, submit
from tests.test_stale_server import EARLIER, GREETS, KEEPS, NEW, SERVER, _check, _contract, _project, _result
from tests.test_two_failures import JUDGED, STALL, _judged, _limited, _no_effect

ADDS = f"{NEW}/adds"
NOT_IN_CODE = submit(found="not_in_code", cause="I could not find a cause in the code.", files=["server.py"])
BROKEN = "GET /api/loans 500"
LATE = "GET /api/loans 200 after 8.2 s"
# Says in its log which process answered, so a test can tell the log of a server that is gone.
SPEAKS = SERVER.replace(
    'if (root / "wont-start.txt")', 'K = (root.parent / "starts.log").read_text().count("start")\nif (root / "wont-start.txt")'
).replace("        body = SAID", '        print(f"error: process {K} answered {self.path}", flush=True)\n        body = SAID')
# Answers 503 to everything for its first two seconds while `warms.txt` is there, as a dev server that builds.
WARMS = SPEAKS.replace(
    "HOME = int(", 'READY = time.monotonic() + (2 if (root / "warms.txt").exists() else 0)\nHOME = int('
).replace('HOME if self.path == "/" else 200', '503 if time.monotonic() < READY else HOME if self.path == "/" else 200')
# Its list answers 500 while nothing is stored, until it is `fixed`; asking for `/adds` stores a row, outside the project.
# While it is `crowded` it also shows that row wrongly, so it fails for another reason once the row is there.
EMPTY = SPEAKS.replace(
    'body = SAID.get(self.path, b"home")',
    'rows = root.parent / "rows"\n        if self.path == "/adds":\n            rows.touch()\n        body = SAID.get(self.path, b"home")\n        body = b"one row too many" if body == b"crowded" and rows.exists() else body',
).replace(
    'HOME if self.path == "/" else 200', '500 if self.path == "/greets" and not rows.exists() and body != b"fixed" else HOME if self.path == "/" else 200'
)
# `[app] reset` in contexer.toml: a command that works, and one that takes the rows of EMPTY away.
RESET = "reset = 'exit 0'\n"
EMPTIES = f"reset = '\"{sys.executable}\" reset.py'\n"


class _Scripted(CheckRunner):
    """The runner without its browser: replay number k of a check saw ``script[check][k]``, or what the app answered it."""

    script: dict[str, dict[int, CheckResult]] = {}
    asked: list[str] = []
    statuses: list[int] = []  # what the app answered at each ask
    before: Callable[[str], None] = staticmethod(lambda _ask: None)
    notes_trouble = True  # False: a 5xx is not noted, as with `[checks] network_errors = "off"`
    stores: set[str] = {"adds"}  # the checks that send something that can store a row

    async def _run_one(self, _browser: Any, url: str, criterion_id: str, _check: Any = None, artifacts_dir: Any = None, *_: Any) -> CheckResult:
        asked = type(self).asked
        asked.append(criterion_id)
        number = asked.count(criterion_id)
        type(self).before(f"{criterion_id}:{number}")
        page = httpx.get(url.rstrip("/") + f"/{criterion_id}")
        status = page.status_code
        type(self).statuses.append(status)
        answered = _broke(page.text) if "too many" in page.text else _judged(True, True) if status < 500 else _broke(f"HTTP {status}", *([f"GET /{criterion_id} {status}"] if self.notes_trouble else []))
        saw = copy.deepcopy(type(self).script.get(criterion_id, {}).get(number, answered))
        shot = Path(artifacts_dir) / f"{criterion_id}.jpg"
        shot.write_text(str(number), encoding="utf-8")  # every replay in one folder writes the same name
        return saw.model_copy(update={"criterion_id": criterion_id, "screenshot": str(shot), "wrote": criterion_id in type(self).stores})

    async def run(self, url: str, checks: Any, artifacts_dir: Any = None, storage_state: Any = None, before_each: Any = None, **_: Any) -> list[CheckResult]:
        results = []
        Path(artifacts_dir).mkdir(parents=True, exist_ok=True)
        for cid, check in checks:
            assert await _put_data_back(before_each, check) is None
            result = await self._run_one(None, url, cid, check, artifacts_dir)
            if not result.passed and not result.limited and self.replay_failed:
                result, _state, _stopped = await self._replay(
                    None, url, cid, check, artifacts_dir, storage_state, before_each, result, _LimitWaits(60.0, 120.0)  # type: ignore[arg-type]
                )
            results.append(result)
        return results


@pytest.fixture(autouse=True)
def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True)

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


async def _run(
    project: Path,
    contracts: tuple[Contract, Contract],
    script: dict[str, dict[int, CheckResult]],
    *,
    turns: list[dict[str, str | None]] | None = None,
    rounds: int = 1,
    model: Any = None,
    url: str | None = None,
    before: Callable[[str], None] = lambda _ask: None,
    heard: Callable[[str], None] = lambda _message: None,
    notes_trouble: bool = True,
    escalate_after: int | None = None,
    correction: str = "",
    stores: set[str] = _Scripted.stores,
) -> SimpleNamespace:
    named = {"script": script, "asked": [], "statuses": [], "before": staticmethod(before), "notes_trouble": notes_trouble, "stores": stores}
    runner = type("_Runner", (_Scripted,), named)
    events: list[tuple[str, str]] = []

    def on_event(kind: str, message: str) -> None:
        events.append((kind, message))
        heard(message)

    agent = ScriptedAgent(turns if turns is not None else [{"greets.txt": "one"}, {"greets.txt": "two"}])
    second = ScriptedAgent([{"greets.txt": "the second model"}])
    pending = [correction] if correction else []
    settings = RunSettings(max_repair_rounds=rounds, review=False, **({"escalate_after": escalate_after} if escalate_after else {}))
    controller = GraphController(
        project, agent, settings, runner=runner(), model=model, url=url, on_event=on_event, escalation=second if escalate_after else None,
        corrections=lambda: pending.pop() if pending and agent.prompts else None,  # typed while the first turn's work was checked
        ask=(lambda _request: {"approve": True}) if correction else None,
    )
    outcome = await controller.run(contracts[0], [contracts[1]])
    log = project.parent / "starts.log"
    starts = log.read_text(encoding="utf-8").count("start") if log.exists() else 0
    return SimpleNamespace(
        outcome=outcome,
        prompts=agent.prompts,
        second=second.prompts,
        asked=runner.asked,
        statuses=runner.statuses,
        starts=starts,
        events=events,
        said=[m for k, m in events if k == "strategy"],
    )


def _app(root: Path, extra: str = RESET, server: str = SPEAKS) -> tuple[Path, tuple[Contract, Contract]]:
    project, new, earlier = _project(root, extra)
    (project / "server.py").write_text(server, encoding="utf-8")
    return project, (new, earlier)


def _saved(check_id: str) -> dict[str, Any]:
    """A check of the goal as the Intent agent hands it in."""
    check = {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading", "name": check_id}, "equals": "new"}]}
    return {"id": check_id, "description": f"The app {check_id}", "check": check}


def _broke(actual: str, *trouble: str) -> CheckResult:
    """A replay whose expectation did not hold, seeing ``actual``, and what the app's server did meanwhile."""
    return _judged(False, True, actual=actual, server_trouble=list(trouble))


# The process of the baseline, and the one each attempt starts on its changed files (issue 341).
BASE, ATTEMPT = 1, 1


# -- the evidence is seen again on a new server ------------------------------------------------------------------------


@pytest.mark.anyio
async def test_what_the_checks_show_on_the_restarted_app_is_all_the_repair_is_told(tmp_path: Path) -> None:
    """Accepts #353: a fake app that answers differently after the restart, and the prompt holds only the new evidence."""
    project, contracts = _app(tmp_path)
    old = _broke("an empty page", STALL)
    ran = await _run(project, contracts, {"greets": {1: old, 2: old, 3: _broke("the wrong greeting")}})

    assert ran.asked.count("greets") == 4  # two in attempt 1, one on the restarted app, and attempt 2, which passes
    assert ran.starts == BASE + ATTEMPT + 1 + ATTEMPT
    prompt = ran.prompts[1]
    assert "the wrong greeting" in prompt and f"restarted the app and replayed 1 failing check once: {GREETS} fails, as shown above." in prompt
    for gone in ("an empty page", "/api/expenses", "20.9 s", "process 2 answered"):
        assert gone not in prompt, gone
    first = _result(ran.outcome, 1)
    assert _check(first, GREETS).outcomes[0].actual == "the wrong greeting" and _check(first, GREETS).other_replay == ""
    # Not in the row alone: what sums the rows up is in result.json too, and is read there as the present reason.
    [summed] = [o.verification for o in first.contracts if o.contract.id == NEW]
    assert summed is not None and "the wrong greeting" in summed.reason and "the wrong greeting" in " ".join(summed.failures)
    assert "the wrong greeting" in " ".join(first.decision.reasons) and "an empty page" not in first.model_dump_json()
    # What the next attempt is compared with is what is told: the same signature, not the one of the stall.
    assert ran.outcome.attempts[0].signatures == sorted(signatures(first))
    [said] = [m for m in ran.said if "failed or stalled" in m]
    assert STALL in said and f"{GREETS} fails now for another reason" in said  # the person is told what went before
    assert "still fail" not in said + prompt


@pytest.mark.anyio
async def test_a_check_that_passes_alone_and_with_the_others_after_the_restart_costs_no_turn(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, rounds=0)  # also with no repair round left

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert len(ran.prompts) == 1 and ran.asked.count("greets") == 4 and ran.starts == BASE + ATTEMPT + 1
    held = _check(_result(ran.outcome, 1), GREETS)
    assert held.passed and held.flaky and "an empty page" in held.first_failure
    # It failed twice, and that is what every reader is told.
    how = "failed twice, then passed after a restart of the app"
    assert how in held.flaky_line() and how in held.summary() and "failed once" not in held.flaky_line()
    [caveat] = [c for c in ran.outcome.caveats if "flaky" in c]
    assert f"{GREETS} {how}" in caveat
    assert _result(ran.outcome, 1).decision.flaky == [GREETS]
    [summed] = [o.verification for o in _result(ran.outcome, 1).contracts if o.contract.id == NEW]
    assert summed is not None and summed.passed and summed.failures == [] and summed.summary == "1/1 proven in browser"
    assert [m for m in ran.said if f"No coding turn is spent on {GREETS}: flaky." in m]


@pytest.mark.anyio
async def test_an_app_that_really_answers_500_goes_to_its_repair_after_one_restart_and_one_replay(tmp_path: Path) -> None:
    """Whatever the Diagnoser says: its `not_in_code` buys no second replay in the same attempt."""
    project, contracts = _app(tmp_path)
    lost = _broke("no loans", BROKEN)
    model = AgentScript(diagnoser=[NOT_IN_CODE])
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: lost}}, model=model)

    assert ran.asked.count("greets") == 4 and ran.starts == BASE + ATTEMPT + 1 + ATTEMPT
    assert BROKEN in ran.prompts[1] and "found no cause" in ran.prompts[1]
    assert ran.prompts[1].count(f"restarted the app and replayed 1 failing check once: {GREETS} still fails.") == 1
    assert ran.outcome.terminal == "succeeded"
    # The Diagnoser read what the restarted app showed.
    assert "no loans" in str(model.seen["diagnoser"][0][1].content)


@pytest.mark.anyio
@pytest.mark.parametrize("said", [BROKEN, BROKEN + " after {}.9 s", "GET /api/loans no answer after {}.0 s"], ids=["500", "slow 500", "no answer"])
async def test_an_app_that_really_answers_500_pays_for_one_restart_and_one_replay_in_a_run(tmp_path: Path, said: str) -> None:
    """The next attempt fails as the restarted app did, whatever the seconds: a second restart would say the same again."""
    project, contracts = _app(tmp_path)
    always = {number: _broke("no loans", said.format(number + 10)) for number in range(1, 40)}
    model = AgentScript(diagnoser=[NOT_IN_CODE, NOT_IN_CODE])
    ran = await _run(project, contracts, {"greets": always}, model=model)

    assert ran.outcome.terminal == "failed_checks" and len(ran.prompts) == 2
    assert ran.asked.count("greets") == 3 + 2 and ran.starts == BASE + 2 * ATTEMPT + 1


@pytest.mark.anyio
@pytest.mark.parametrize("words", ["an empty page", "no loans"])
async def test_another_failure_of_the_server_in_the_next_attempt_is_seen_again(tmp_path: Path, words: str) -> None:
    """Also when the page says the same: a real 500 in attempt 1 and a stall in attempt 2 are not one failure."""
    project, contracts = _app(tmp_path)
    lost, other = _broke("no loans", BROKEN), _broke(words, STALL)
    script = {"greets": {1: lost, 2: lost, 3: lost, 4: other, 5: other}}
    ran = await _run(project, contracts, script)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason  # 6 is the lone replay of attempt 2, 7 every check
    assert ran.asked.count("greets") == 7 and ran.starts == BASE + 2 * (ATTEMPT + 1)


# -- when it is not seen again, or on the app as it runs ---------------------------------------------------------------


@pytest.mark.anyio
async def test_a_failure_with_every_request_answered_is_repaired_at_once_though_its_other_replay_stalled(tmp_path: Path) -> None:
    """The live run's attempt 1, by this rule: no restart, no replay, and the repair is asked for the failed expectation."""
    project, contracts = _app(tmp_path)
    ran = await _run(project, contracts, {"greets": {1: _broke("the wrong greeting"), 2: _no_effect(server_trouble=[STALL])}})

    assert ran.asked.count("greets") == 3 and ran.starts == BASE + 2 * ATTEMPT
    prompt = ran.prompts[1]
    assert prompt.index("the wrong greeting") < prompt.index("Its other replay failed differently") and STALL in prompt
    assert "restarted the app" not in prompt


@pytest.mark.anyio
async def test_a_server_that_answers_too_late_is_replayed_on_as_it_runs(tmp_path: Path) -> None:
    """It is not down, and a new process is cold: a dev server would compile the page again."""
    project, contracts = _app(tmp_path)
    late = _no_effect(server_trouble=[LATE])
    ran = await _run(project, contracts, {"greets": {1: late, 2: late, 3: _broke("the wrong greeting")}})

    assert ran.asked.count("greets") == 4 and ran.starts == BASE + 2 * ATTEMPT
    assert "the wrong greeting" in ran.prompts[1] and LATE not in ran.prompts[1] and "restarted" not in ran.prompts[1]


def test_only_an_answer_that_is_no_server_error_is_late() -> None:
    assert answered_late(LATE) and answered_late("POST /api/x 404 after 12.0 s")
    for down in (STALL, BROKEN, "GET /a no answer after 7.0 s", "GET /a no answer", "GET /a failed (net::ERR_EMPTY_RESPONSE)", "GET /200 500"):
        assert not answered_late(down), down


@pytest.fixture
def elsewhere() -> Iterator[str]:
    """An app somebody else runs."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.mark.anyio
async def test_an_app_at_a_url_is_replayed_on_and_not_restarted(tmp_path: Path, elsewhere: str) -> None:
    project, contracts = _app(tmp_path, extra="")
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: _broke("the wrong greeting")}}, url=elsewhere)

    assert ran.starts == 0 and ran.asked.count("greets") == 4
    assert "the wrong greeting" in ran.prompts[1] and "Contexer replayed 1 failing check once" in ran.prompts[1]


@pytest.mark.anyio
async def test_an_app_that_answers_503_after_the_restart_is_still_starting_and_is_waited_for(tmp_path: Path) -> None:
    """The replay is not made on an app that is not there yet: it would see the same trouble again."""
    project, contracts = _app(tmp_path, server=WARMS)
    lost = _broke("an empty page", "GET /api/loans 503")

    def builds_at_its_next_start(ask: str) -> None:
        if ask == "greets:2":
            (project / "warms.txt").write_text("x", encoding="utf-8")

    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, rounds=0, before=builds_at_its_next_start)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == BASE + ATTEMPT + 1 and set(ran.statuses) == {200}


@pytest.mark.anyio
async def test_a_secret_file_that_was_put_back_does_not_keep_a_failing_server_from_being_seen_again(tmp_path: Path) -> None:
    """Putting it back marks the app as older than its files, and nothing is replayed on such an app: it is started on them first."""
    project, contracts = _app(tmp_path)
    (project / ".env").write_text("A=1\n", encoding="utf-8")
    (project / ".gitignore").write_text(".env\n", encoding="utf-8")
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, turns=[{".env": None}], rounds=0)

    assert (project / ".env").read_text(encoding="utf-8") == "A=1\n" and [m for k, m in ran.events if k == "revert" and ".env" in m]
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.asked.count("greets") == 4 and ran.starts == BASE + ATTEMPT + 1


@pytest.mark.anyio
async def test_a_restart_that_fails_leaves_the_evidence_there_was(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)

    def stops_starting(ask: str) -> None:
        if ask == "greets:2":
            (project / "wont-start.txt").write_text("x", encoding="utf-8")

    turns: list[dict[str, str | None]] = [{"greets.txt": "one"}, {"greets.txt": "two", "wont-start.txt": None}]
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, turns=turns, before=stops_starting)

    assert [m for k, m in ran.events if k == "app" and "did not restart" in m]
    assert len([m for k, m in ran.events if k == "app" and "trying once more" in m]) == 1  # it ended at once
    assert "an empty page" in ran.prompts[1] and "restarted the app" not in ran.prompts[1]
    assert ran.asked.count("greets") == 3 and ran.outcome.terminal == "succeeded", ran.outcome.reason


@pytest.mark.anyio
async def test_the_replay_after_a_restart_that_failed_restarts_first(tmp_path: Path) -> None:
    """The app was new for the attempt until its restart failed. Nothing is replayed on what is left of it."""
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    broken = project / "wont-start.txt"

    def stops_starting(ask: str) -> None:
        if ask == "greets:2":
            broken.write_text("x", encoding="utf-8")

    def starts_again(message: str) -> None:
        if "nothing was replayed" in message:
            broken.unlink()

    script = {"greets": {1: lost, 2: lost, 3: _broke("the wrong greeting")}}
    ran = await _run(project, contracts, script, model=AgentScript(diagnoser=[NOT_IN_CODE]), before=stops_starting, heard=starts_again)

    # Two starts that failed at once, then the one the Diagnoser's `not_in_code` asked for, on which the check was seen.
    assert ran.starts == BASE + ATTEMPT + 2 + 1 + ATTEMPT and ran.asked.count("greets") == 4
    assert ran.prompts[1].index("the wrong greeting") < ran.prompts[1].index("an empty page")  # a 500 is quoted, whatever came after


# -- a pass counts only on data that was put back ------------------------------------------------------------------------------


def _empty(root: Path, extra: str, status: int = 500) -> tuple[Path, tuple[Contract, Contract]]:
    """The app of the review: a new list page that crashes while nothing is stored, and a later check that stores a row."""
    project, (_new, earlier) = _app(root, extra, EMPTY.replace("500 if self.path", f"{status} if self.path"))
    (project / "reset.py").write_text('import pathlib\n(pathlib.Path(__file__).parent.parent / "rows").unlink(missing_ok=True)\n', encoding="utf-8")
    return project, (_contract(ContractStore(project), NEW, "greets", "adds"), earlier)


LEFT = "passed when replayed on the data the other checks left"


@pytest.mark.anyio
async def test_a_page_that_crashes_on_no_data_is_not_proven_by_the_data_another_check_left(tmp_path: Path) -> None:
    project, contracts = _empty(tmp_path, extra="")
    ran = await _run(project, contracts, {}, rounds=0)

    assert ran.statuses[-1] == 200 and ran.asked[-1] == "greets"  # it did pass on the restarted app, alone
    assert ran.outcome.terminal == "failed_checks", ran.outcome.reason
    first = _result(ran.outcome, 1)
    assert not _check(first, GREETS).passed and first.decision.flaky == []
    assert _check(first, GREETS).other_line() == f"Its other replay {LEFT}"
    assert [m for m in ran.said if f"{GREETS} {LEFT}" in m and "[app] reset" in m]


@pytest.mark.anyio
@pytest.mark.parametrize("notes_trouble", [True, False], ids=["the server's 500 is noted", "the Diagnoser finds no cause"])
async def test_that_crash_goes_to_a_repair_with_its_500_and_its_log(tmp_path: Path, notes_trouble: bool) -> None:
    project, contracts = _empty(tmp_path, extra="")
    ran = await _run(
        project,
        contracts,
        {},
        turns=[{"greets.txt": "one"}, {"greets.txt": "fixed"}],
        model=AgentScript(diagnoser=[NOT_IN_CODE]),
        notes_trouble=notes_trouble,
    )

    assert len(ran.prompts) == 2 and not _check(_result(ran.outcome, 1), GREETS).passed
    for told in ("HTTP 500", f"{GREETS} {LEFT}", "process 2 answered /greets"):
        assert told in ran.prompts[1], told
    assert ran.asked.count("greets") == 4  # one replay in the attempt, whoever asked for it
    assert ran.starts == BASE + 2 * ATTEMPT + (1 if notes_trouble else 0)
    # Attempt 2 passes, and the row of attempt 1 is still there: the run says that it does not know.
    assert ran.outcome.terminal == "succeeded" and _rests_on_what_was_left(ran)


@pytest.mark.anyio
@pytest.mark.parametrize("notes_trouble", [True, False], ids=["the server's 500 is noted", "the Diagnoser finds no cause"])
async def test_a_crash_that_gives_way_to_another_failure_is_still_told(tmp_path: Path, notes_trouble: bool) -> None:
    """The page crashes while nothing is stored, and shows a stored row wrongly. Told of the row alone, the agent left the crash."""
    project, contracts = _empty(tmp_path, extra="")
    turns: list[dict[str, str | None]] = [{"greets.txt": "crowded"}, {"greets.txt": "fixed"}]
    ran = await _run(project, contracts, {}, turns=turns, model=AgentScript(diagnoser=[NOT_IN_CODE, NOT_IN_CODE]), notes_trouble=notes_trouble)

    assert ran.outcome.terminal == "succeeded" and len(ran.prompts) == 2
    prompt = ran.prompts[1]
    assert prompt.index("one row too many") < prompt.index("Its other replay failed differently") < prompt.index("HTTP 500")
    assert "process 2 answered /greets" in prompt  # the log of the crash, from the process that is gone
    assert f"{GREETS} fails otherwise on the data the other checks left, as shown above" in prompt
    first = _check(_result(ran.outcome, 1), GREETS)
    assert first.outcomes[0].actual == "one row too many" and "HTTP 500" in first.other_replay
    assert _rests_on_what_was_left(ran)


@pytest.mark.anyio
async def test_a_crash_the_code_answers_503_for_is_no_server_that_was_not_up(tmp_path: Path) -> None:
    """`catch` -> `status(503)`. It was taken for a stall and dropped, and the run succeeded with the crash in the code."""
    project, contracts = _empty(tmp_path, extra="", status=503)
    ran = await _run(project, contracts, {}, turns=[{"greets.txt": "crowded"}, {"greets.txt": "fixed"}])

    assert "one row too many" in ran.prompts[1] and "HTTP 503 (GET /greets 503)" in ran.prompts[1]
    assert ran.outcome.terminal == "succeeded" and _rests_on_what_was_left(ran)


def _rests_on_what_was_left(ran: SimpleNamespace) -> list[str]:
    return [c for c in ran.outcome.caveats if GREETS in c and "[app] reset" in c]


@pytest.mark.anyio
@pytest.mark.parametrize(("extra", "stores"), [("", {"keeps"}), ("", set()), (RESET, {"keeps"})], ids=["no reset", "nothing was stored", "a reset"])
@pytest.mark.parametrize(
    ("old", "new", "told"),
    [
        (_broke("an empty page", "GET /api/loans no answer after 14.0 s"), _broke("the wrong greeting"), f"{GREETS} fails, as shown above."),
        (_broke("no loans", BROKEN), _broke("no loans"), f"{GREETS} still fails."),  # the same words, and only the 500 went away
    ],
    ids=["a stall that is not quoted", "the same words"],
)
async def test_a_pass_after_any_failure_that_was_replaced_on_what_was_left_is_said_to_rest_on_it(
    tmp_path: Path, old: CheckResult, new: CheckResult, told: str, extra: str, stores: set[str]
) -> None:
    project, contracts = _app(tmp_path, extra)
    ran = await _run(project, contracts, {"greets": {1: old, 2: old, 3: new}}, stores=stores)

    assert ran.outcome.terminal == "succeeded" and told in ran.prompts[1]
    assert bool(_rests_on_what_was_left(ran)) is (not extra and bool(stores))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("drafted", "said"),
    [
        ({"checks": [{**_saved("greets"), "check": {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading", "name": "greets"}, "equals": "hello"}]}}]}, False),
        ({"checks": [], "remove_checks": ["greets"]}, False),
        ({"checks": [_saved("lists")]}, True),  # another check, so what was seen of this one still holds
    ],
    ids=["corrected", "removed", "another one added"],
)
async def test_a_check_a_person_changed_is_not_said_to_rest_on_what_the_old_one_left(tmp_path: Path, drafted: dict[str, Any], said: bool) -> None:
    project, contracts = _empty(tmp_path, extra="")
    old = _broke("an empty page", BROKEN)
    model = AgentScript(intent=[submit(behaviours=["The app greets"], **drafted)])
    ran = await _run(project, contracts, {"greets": {1: old, 2: old, 3: _broke("the wrong greeting")}}, model=model, correction="Not so.")

    assert ran.outcome.terminal == "succeeded" and ran.outcome.corrections == ["Not so."], ran.outcome.reason
    assert bool(_rests_on_what_was_left(ran)) is said


def _threw() -> CheckResult:
    result = _broke("an empty page")
    result.page_errors = ["TypeError: rows[0] is undefined"]
    return result


CRASHED, WRONG = _broke("an empty page", BROKEN), _broke("the old greeting")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("first", "then", "crashed"),
    [
        (CRASHED, CRASHED, True),
        (_threw(), _threw(), True),
        (CRASHED, WRONG, True),  # the later replay is the result, and the crash stands beside it
        (WRONG, WRONG, False),
        (_broke("an empty page", STALL), _broke("an empty page", STALL), False),
    ],
    ids=["a server error", "an error of the page", "a server error in one replay", "only what the old check expected", "a stall"],
)
async def test_a_corrected_check_answers_for_a_crash_of_its_page_and_not_for_the_old_expectation(
    tmp_path: Path, first: CheckResult, then: CheckResult, crashed: bool
) -> None:
    """A person corrected a word of the check, no file changed, and it passes on what another check had saved."""
    project, contracts = _app(tmp_path, extra="")
    check = {"steps": [], "expect": [{"kind": "text", "target": {"role": "heading", "name": "greets"}, "equals": "hello"}]}
    model = AgentScript(intent=[submit(behaviours=["The app greets"], checks=[{**_saved("greets"), "check": check}])])
    script = {"greets": {1: first, 2: then, **({3: then} if then.server_trouble else {})}}  # only then it is replayed in attempt 1 again
    turns: list[dict[str, str | None]] = [{"greets.txt": "one"}, {}]
    ran = await _run(project, contracts, script, turns=turns, model=model, correction="Not so.", stores={"keeps"})

    assert ran.outcome.corrections == ["Not so."] and not ran.outcome.attempts[1].changed_files
    second = _check(_result(ran.outcome, 2), GREETS)
    assert (ran.outcome.terminal == "succeeded") is not crashed, ran.outcome.reason
    assert (second.passed, second.flaky, second.passed_on_left_data) == (not crashed, False, crashed)
    assert ("set [app] reset in contexer.toml" in ran.outcome.reason) is crashed


@pytest.mark.anyio
async def test_a_failure_the_other_replay_ended_with_is_not_lost_when_the_check_still_fails(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    one, two = _broke("no loans", BROKEN), _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: one, 2: two, 3: two}})

    assert f"{GREETS} still fails." in ran.prompts[1]
    assert ran.prompts[1].index("an empty page") < ran.prompts[1].index("Its other replay failed differently") < ran.prompts[1].index("no loans")
    assert ran.outcome.caveats == []  # with a reset nothing rests on what was left


@pytest.mark.anyio
async def test_with_a_reset_that_crash_is_seen_again_on_the_replay(tmp_path: Path) -> None:
    project, contracts = _empty(tmp_path, EMPTIES)
    ran = await _run(project, contracts, {}, rounds=0)

    assert ran.outcome.terminal == "failed_checks" and ran.statuses[-1] == 500
    assert [m for m in ran.said if f"{GREETS} still fails" in m]


@pytest.mark.anyio
@pytest.mark.parametrize("own_data", [True, False])
async def test_a_check_with_data_of_its_own_has_it_put_back_without_a_reset(tmp_path: Path, own_data: bool) -> None:
    project, (new, earlier) = _app(tmp_path, "[app.data]\nempty = 'exit 0'\n")
    if own_data:
        [criterion] = new.criteria
        assert criterion.check is not None
        named = criterion.model_copy(update={"check": criterion.check.model_copy(update={"data": "empty"})})
        new = new.model_copy(update={"criteria": [named], "approval": None}).approved_by("tester")
        ContractStore(project).save(new)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, (new, earlier), {"greets": {1: lost, 2: lost}}, rounds=0, stores={"keeps"})

    assert ran.outcome.terminal == ("succeeded" if own_data else "failed_checks"), ran.outcome.reason


# -- a failure stays a failure, and each says what it is ------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_failure_that_got_further_stands_and_quotes_what_the_restarted_app_did(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    far = _broke("no loans", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: far, 2: far, 3: _no_effect()}}, rounds=0)

    kept = _check(_result(ran.outcome, 1), GREETS)
    assert ran.outcome.terminal == "failed_checks"
    assert kept.got_to == JUDGED and kept.outcomes[0].actual == "no loans" and "step 2" in kept.other_replay
    # The picture of the failure that stands is the one taken then: a replay after it writes in a folder of its own.
    shot = Path(kept.screenshot or "")
    attempt = shot.parents[2]
    assert attempt.name == "attempt-1" and shot.read_text(encoding="utf-8") == "2"
    assert (attempt / "replay-1" / shot.relative_to(attempt)).read_text(encoding="utf-8") == "3"


@pytest.mark.anyio
async def test_a_replay_the_app_limits_after_the_restart_hides_no_failure(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("no loans", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: _limited()}}, rounds=0)

    kept = _check(_result(ran.outcome, 1), GREETS)
    assert not kept.limited and kept.outcomes[0].actual == "no loans" and ran.outcome.terminal == "failed_checks"
    assert [m for m in ran.said if "could not be checked then, so the failure seen before stands" in m]


@pytest.mark.anyio
async def test_a_check_that_passes_alone_beside_another_failure_stays_failed_and_says_so(tmp_path: Path) -> None:
    """A lone pass proves nothing (REL-20), and a coding turn is due anyway: every check is not replayed for it."""
    project, (_new, earlier) = _app(tmp_path)
    both = _contract(ContractStore(project), NEW, "greets", "adds")
    lost = _broke("an empty page", BROKEN)
    script = {"greets": {1: lost, 2: lost}, "adds": {1: _broke("nothing added"), 2: _broke("nothing added")}}
    ran = await _run(project, (both, earlier), script)

    assert ran.asked.count("greets") == 4 and ran.asked.count("adds") == 3 and ran.asked.count("keeps") == 3
    first = _result(ran.outcome, 1)
    assert first.decision.outcome == "fail" and not _check(first, GREETS).passed and not _check(first, ADDS).passed
    assert _check(first, GREETS).other_line() == "Its other replay passed when replayed alone"
    assert f"{GREETS} passed when replayed alone" in ran.prompts[1] and "nothing added" in ran.prompts[1]


def _held() -> CheckResult:
    """A failure a rule doubts (#346): what holds the name was there before the check's steps, so no coding turn is spent on it."""
    result = _broke('visible: button "Save profile" holds that name')
    result.outcomes[0].held_before = True
    return result


@pytest.mark.anyio
async def test_a_check_no_repair_is_asked_for_does_not_keep_another_from_being_proven(tmp_path: Path) -> None:
    """No coding turn is due for a doubted check, so the one that passes alone is settled now, and the run asks a person."""
    project, (_new, earlier) = _app(tmp_path)
    both = _contract(ContractStore(project), NEW, "greets", "adds")
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, (both, earlier), {"greets": {1: lost, 2: lost}, "adds": {number: _held() for number in range(1, 9)}})

    assert len(ran.prompts) == 1 and ran.asked.count("greets") == 4  # twice, alone, with the others
    first = _result(ran.outcome, 1)
    assert _check(first, GREETS).passed and _check(first, GREETS).flaky and not _check(first, ADDS).passed
    assert ran.outcome.terminal == "needs_human" and ADDS in ran.outcome.reason and "no correct page can pass" in ran.outcome.reason


@pytest.mark.anyio
async def test_a_doubted_check_that_passes_after_the_restart_is_proven_too(tmp_path: Path) -> None:
    """The doubt was about what a failing server showed: gone with it, nobody has to be asked."""
    project, contracts = _app(tmp_path)
    lost = _held()
    lost.server_trouble = [BROKEN]
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.asked.count("greets") == 4 and _check(_result(ran.outcome, 1), GREETS).flaky


@pytest.mark.anyio
async def test_a_check_that_is_not_shown_to_the_coding_agent_is_not_said_to_be_shown_above(tmp_path: Path) -> None:
    project, (_new, earlier) = _app(tmp_path)
    both = _contract(ContractStore(project), NEW, "greets", "adds")
    lost, wrong = _broke("an empty page", BROKEN), _broke("the wrong greeting")
    slow = _broke("an empty page", STALL)  # a 500 would be repaired: the next test
    script = {"greets": {1: lost, 2: lost, 3: wrong}, "adds": {1: slow, 2: slow, 3: _held()}}
    ran = await _run(project, (both, earlier), script)

    prompt = ran.prompts[1]
    assert f"1 more check(s) did not pass and are not shown: {ADDS}" in prompt and "Save profile" not in prompt
    assert f"replayed 2 failing checks once: {ADDS} still fails; {GREETS} fails, as shown above." in prompt


@pytest.mark.anyio
async def test_a_server_error_is_sent_to_the_coding_agent_though_the_check_is_in_doubt_after_the_restart(tmp_path: Path) -> None:
    """The run asked a person about the check, and nobody was asked to repair the 500 (#392)."""
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: _held()}})

    assert len(ran.prompts) == 2, ran.outcome.reason
    assert BROKEN in ran.prompts[1] and "Save profile" not in ran.prompts[1]
    cured = f"{GREETS} did not show that server error again after the restart, and fails in a way only a person can judge"
    assert cured in ran.prompts[1] and "as shown above" not in ran.prompts[1]
    assert [m for m in ran.said if cured in m]


@pytest.mark.anyio
async def test_a_server_error_that_repairs_do_not_end_leaves_the_question_about_the_check_to_the_person(tmp_path: Path) -> None:
    """Each attempt sees the 500 in one replay and the doubt in the other. The run that gives up still says what is in doubt."""
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    script = {"greets": {1: lost, 2: _held(), 3: _held(), 4: lost, 5: _held(), 6: lost, 7: _held()}}
    turns: list[dict[str, str | None]] = [{"greets.txt": said} for said in ("one", "two", "three", "four")]
    ran = await _run(project, contracts, script, turns=turns, rounds=3)

    assert ran.outcome.terminal == "needs_human" and "the same failure three times" in ran.outcome.reason, ran.outcome.reason
    assert "Its other replay failed in a way only a person can judge: what still holds a name" in ran.outcome.reason


@pytest.mark.anyio
async def test_a_check_that_fails_with_the_others_after_the_restart_is_judged_on_that(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 4: _broke("two greetings")}})

    kept = _check(_result(ran.outcome, 1), GREETS)
    assert kept.outcomes[0].actual == "two greetings" and not kept.flaky
    assert "failed again with the other checks" in ran.prompts[1]
    assert f"got an empty page ({BROKEN}). Another passed when replayed alone" in kept.other_line() and kept.other_line() in ran.prompts[1]


@pytest.mark.anyio
async def test_a_check_that_breaks_when_all_are_replayed_is_a_failure_of_the_attempt(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    script = {"greets": {1: lost, 2: lost}, "keeps": {3: _broke("not kept")}}  # 1 is the baseline, 2 the attempt
    ran = await _run(project, contracts, script, rounds=0)

    first = _result(ran.outcome, 1)
    assert ran.outcome.terminal == "failed_checks" and first.decision.regressions == {KEEPS: 1}
    assert _check(first, GREETS).passed and _check(first, GREETS).flaky
    assert "passed in attempt 1, on the same files" in _check(first, KEEPS).other_line() and KEEPS.startswith(EARLIER)


@pytest.mark.anyio
@pytest.mark.parametrize("trouble", [STALL, LATE, "GET /api/loans no answer after 13.1 s"])
async def test_a_check_that_passed_and_then_met_a_server_that_stalled_is_replayed_once_more(tmp_path: Path, trouble: str) -> None:
    """Seen live (#423): the server was slow again while every check was replayed, a check that had passed failed on that, and a
    coding turn of seven minutes rewrote how the page loads its data, which was right."""
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    script = {"greets": {1: lost, 2: lost}, "keeps": {3: _broke("Loading your loans", trouble)}}
    ran = await _run(project, contracts, script)

    assert ran.outcome.terminal == "succeeded" and len(ran.prompts) == 1, ran.outcome.reason
    assert ran.asked.count("keeps") == 4 and ran.asked.count("greets") == 4  # the baseline, the attempt, with every check, and once more
    first = _result(ran.outcome, 1)
    held = _check(first, KEEPS)
    assert held.passed and held.flaky and "Loading your loans" in held.first_failure and trouble in held.first_failure
    assert "passed, then failed once while the app's server stalled, then passed when replayed again" in held.flaky_line()
    assert first.decision.flaky == [GREETS, KEEPS] and first.decision.regressions == {}
    assert [m for m in ran.said if f"No coding turn is spent on {KEEPS}, {GREETS}: flaky." in m]


@pytest.mark.anyio
@pytest.mark.parametrize("replayed", [{3: _broke("Loading your loans", STALL), 4: _broke("Loading your loans", STALL)}, {3: _broke("Loading your loans", STALL), 4: _broke("not kept")}])
async def test_a_page_the_change_makes_hang_still_fails(tmp_path: Path, replayed: dict[int, CheckResult]) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}, "keeps": replayed}, rounds=0)

    first = _result(ran.outcome, 1)
    # The baseline, the attempt, with every check, once more, and on the code as it was found.
    assert ran.asked.count("keeps") == 5 and ran.outcome.terminal == "failed_checks" and first.decision.regressions == {KEEPS: 1}
    assert _check(first, KEEPS).outcomes[0].actual == replayed[4].outcomes[0].actual  # judged on what it showed last
    assert "passed in attempt 1, on the same files" in _check(first, KEEPS).other_line()


@pytest.mark.anyio
@pytest.mark.parametrize("extra", ["", RESET], ids=["no reset", "a reset"])
async def test_a_stall_is_no_excuse_where_another_check_changed_the_data(tmp_path: Path, extra: str) -> None:
    """The page showed one row too many next to a late answer. A pass on data another check changed since says nothing of that."""
    project, contracts = _app(tmp_path, extra)
    lost = _broke("an empty page", BROKEN)
    script = {"keeps": {2: lost, 3: lost}, "greets": {2: _broke("one row too many", LATE)}}
    ran = await _run(project, contracts, script, rounds=0, stores={"keeps"})

    held = _check(_result(ran.outcome, 1), GREETS)
    assert held.passed is bool(extra) and held.flaky is bool(extra)
    assert ran.outcome.terminal == ("succeeded" if extra else "failed_checks"), ran.outcome.reason


@pytest.mark.anyio
@pytest.mark.parametrize("trouble", [[BROKEN], [BROKEN, STALL], []])
async def test_a_check_that_broke_on_anything_but_a_stall_is_not_asked_again(tmp_path: Path, trouble: list[str]) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}, "keeps": {3: _broke("not kept", *trouble)}}, rounds=0)
    assert ran.asked.count("keeps") == 4 and ran.outcome.terminal == "failed_checks" and _result(ran.outcome, 1).decision.regressions == {KEEPS: 1}


@pytest.mark.anyio
async def test_an_earlier_check_and_the_goals_share_one_restart_and_one_replay(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    script = {"greets": {1: lost, 2: lost}, "keeps": {2: _broke("not kept"), 3: _broke("not kept")}}
    ran = await _run(project, contracts, script, rounds=0)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == BASE + ATTEMPT + 1
    assert ran.asked.count("greets") == 4 and ran.asked.count("keeps") == 1 + 4  # the baseline; twice, alone, with the others
    assert _result(ran.outcome, 1).decision.flaky == [GREETS, KEEPS]
    assert len([m for m in ran.said if "replayed alone" in m]) == 1


@pytest.mark.anyio
async def test_an_earlier_check_that_went_away_is_not_held_against_an_attempt_that_fails_for_another(tmp_path: Path) -> None:
    """A regression counts against an attempt when the best one is kept, so it is settled though a coding turn is due."""
    project, contracts = _app(tmp_path)
    wrong = _broke("the wrong greeting")
    script = {"greets": {1: wrong, 2: wrong, 3: wrong}, "keeps": {2: _broke("not kept"), 3: _broke("not kept")}}
    ran = await _run(project, contracts, script, rounds=0)

    first = _result(ran.outcome, 1)
    assert ran.outcome.terminal == "failed_checks" and first.decision.regressions == {}
    assert _check(first, KEEPS).flaky and _check(first, GREETS).outcomes[0].actual == "the wrong greeting"


# -- a cause the Diagnoser did not find in the code (#250) -------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_diagnosers_replay_replaces_the_evidence_and_does_not_restart_a_new_app(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    old, new = _broke("the first reason"), _broke("the second reason")
    model = AgentScript(diagnoser=[NOT_IN_CODE, submit(found="code", cause="The text is wrong.", instruction="Change it.")])
    ran = await _run(project, contracts, {"greets": {1: old, 2: old, 3: new}}, model=model)

    assert ran.asked.count("greets") == 4 and ran.starts == BASE + 2 * ATTEMPT  # the app was started for this attempt
    prompt = ran.prompts[1]
    # Every request was answered, so the first failure was no stall: it is quoted beside the one that stands.
    assert prompt.index("the second reason") < prompt.index("Its other replay failed differently") < prompt.index("the first reason")
    # What was said of the first failure is gone with it: the failure that stands was read about on its own.
    assert "found no cause" not in prompt and "The text is wrong." in prompt
    assert "the second reason" in str(model.seen["diagnoser"][1][1].content)
    first = _result(ran.outcome, 1)
    assert _check(first, GREETS).outcomes[0].actual == "the second reason"
    assert ran.outcome.attempts[0].signatures == sorted(signatures(first))


@pytest.mark.anyio
@pytest.mark.parametrize(("after", "switched_at"), [(2, None), (1, 3)])
async def test_an_attempt_that_is_scored_again_is_counted_once(tmp_path: Path, after: int, switched_at: int | None) -> None:
    """Attempt 2 is the first repair that did not help. Scored twice, it is still one, and a switch that was due stays due."""
    project, contracts = _app(tmp_path)
    script = {"greets": {1: _broke("a"), 2: _broke("a"), 3: _broke("b"), 4: _broke("b"), 5: _broke("c")}}
    code = submit(found="code", cause="The text is wrong.", instruction="Change it.")
    turns: list[dict[str, str | None]] = [{"greets.txt": "one"}, {"greets.txt": "two"}, {"greets.txt": "three"}]
    ran = await _run(project, contracts, script, turns=turns, rounds=2, model=AgentScript(diagnoser=[code, NOT_IN_CODE, code]), escalate_after=after)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.asked.count("greets") == 6 and ran.outcome.escalated_at == switched_at
    assert (len(ran.prompts), len(ran.second)) == ((3, 0) if switched_at is None else (2, 1))


@pytest.mark.anyio
async def test_the_same_failure_again_keeps_what_the_diagnoser_read(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    same = _broke("the first reason")
    ran = await _run(project, contracts, {"greets": {1: same, 2: same, 3: same}}, model=AgentScript(diagnoser=[NOT_IN_CODE]))

    assert "the first reason" in ran.prompts[1] and "found no cause" in ran.prompts[1] and "`server.py`" in ran.prompts[1]


@pytest.mark.anyio
async def test_an_app_that_is_older_than_the_attempt_is_restarted_for_the_diagnosers_replay(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    fails = {number: _broke("the first reason") for number in range(1, 6)}
    model = AgentScript(diagnoser=[submit(found="code", cause="The text.", instruction="Change it."), NOT_IN_CODE])
    # Attempt 2's turn changes no file, so nothing was started for it. Asks 1 and 2, 3 and 4, then 5 is the replay.
    ran = await _run(project, contracts, {"greets": fails}, turns=[{"greets.txt": "one"}, {}, {"greets.txt": "two"}], rounds=2, model=model)

    assert ran.asked.count("greets") == 6 and ran.starts == BASE + ATTEMPT + 1 + ATTEMPT
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason


@pytest.mark.anyio
async def test_what_an_earlier_check_shows_on_a_restarted_server_replaces_what_it_showed_before(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)  # its log says "error", as a server that throws does, so it is restarted
    script = {"keeps": {2: _broke("an empty page"), 3: _broke("an empty page"), 4: _broke("not kept")}}
    ran = await _run(project, contracts, script, rounds=0)

    first = _result(ran.outcome, 1)
    assert _check(first, KEEPS).outcomes[0].actual == "not kept" and first.decision.regressions == {KEEPS: 1}
    assert ran.starts == BASE + ATTEMPT + 1 + 1  # the last is for the code as it was found, where the check passes (#370)
