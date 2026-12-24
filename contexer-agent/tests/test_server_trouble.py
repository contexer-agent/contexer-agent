"""A check that failed while the app's server failed or stalled is seen again before a coding turn is paid for (issue 353).

Seen live on 0.11.0: the dev server stalled for 20.9 s and answered 503 while a check of the goal ran. The Diagnoser
said the cause was not in the code, the app was restarted, the check failed again for another reason, and the repair
prompt still held the 503. The coding agent repaired the 503.

So: a 5xx, a request with no answer or a server that is gone has the goal's own failing checks replayed once on an app
that was started again, whatever a model says; what they show then replaces what they showed before, everywhere; and an
app that really answers 500 goes to its repair after that one replay.

The app is a real process, so a restart is counted by the process itself. What each replay of a check saw is scripted;
the rule that joins two replays, the gate, the snapshots and the graph are real. No browser.
"""

from __future__ import annotations

import copy
import http.server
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


class _Scripted(CheckRunner):
    """The runner without its browser: replay number k of a check saw ``script[check][k]``, or passed when that says nothing."""

    script: dict[str, dict[int, CheckResult]] = {}
    asked: list[str] = []
    statuses: list[int] = []  # what the app answered at each ask
    before: Callable[[str], None] = staticmethod(lambda _ask: None)

    async def _run_one(self, _browser: Any, url: str, criterion_id: str, *_args: Any, **_kwargs: Any) -> CheckResult:
        asked = type(self).asked
        asked.append(criterion_id)
        number = asked.count(criterion_id)
        type(self).before(f"{criterion_id}:{number}")
        type(self).statuses.append(httpx.get(url.rstrip("/") + f"/{criterion_id}").status_code)
        saw = type(self).script.get(criterion_id, {}).get(number, _judged(True, True))
        return copy.deepcopy(saw).model_copy(update={"criterion_id": criterion_id})

    async def run(self, url: str, checks: Any, artifacts_dir: Any = None, storage_state: Any = None, before_each: Any = None, **_: Any) -> list[CheckResult]:
        results = []
        for cid, check in checks:
            assert await _put_data_back(before_each, check) is None
            result = await self._run_one(None, url, cid)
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
) -> SimpleNamespace:
    runner = type("_Runner", (_Scripted,), {"script": script, "asked": [], "statuses": [], "before": staticmethod(before)})
    events: list[tuple[str, str]] = []
    agent = ScriptedAgent(turns if turns is not None else [{"greets.txt": "one"}, {"greets.txt": "two"}])
    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=rounds, review=False),
        runner=runner(),
        model=model,
        url=url,
        on_event=lambda kind, message: events.append((kind, message)),
    )
    outcome = await controller.run(contracts[0], [contracts[1]])
    log = project.parent / "starts.log"
    starts = log.read_text(encoding="utf-8").count("start") if log.exists() else 0
    return SimpleNamespace(
        outcome=outcome,
        prompts=agent.prompts,
        asked=runner.asked,
        statuses=runner.statuses,
        starts=starts,
        events=events,
        said=[m for k, m in events if k == "strategy"],
    )


def _app(root: Path) -> tuple[Path, tuple[Contract, Contract]]:
    project, new, earlier = _project(root)
    (project / "server.py").write_text(SPEAKS, encoding="utf-8")
    return project, (new, earlier)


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
    assert "the wrong greeting" in prompt and f"{GREETS} ran" in prompt and "restarted the app and replayed it once" in prompt
    for gone in ("an empty page", "/api/expenses", "20.9 s", "process 2 answered"):
        assert gone not in prompt, gone
    first = _result(ran.outcome, 1)
    assert _check(first, GREETS).outcomes[0].actual == "the wrong greeting" and _check(first, GREETS).other_replay == ""
    assert "the wrong greeting" in " ".join(first.decision.reasons) and "an empty page" not in first.model_dump_json()
    # What the next attempt is compared with is what is told: the same signature, not the one of the stall.
    assert ran.outcome.attempts[0].signatures == sorted(signatures(first))
    [said] = [m for m in ran.said if "failed or stalled" in m]
    assert GREETS in said and STALL in said and "still fails" in said  # the person is told what went before


@pytest.mark.anyio
async def test_a_check_that_passes_alone_and_with_the_others_after_the_restart_costs_no_turn(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, rounds=0)  # also with no repair round left

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert len(ran.prompts) == 1 and ran.asked.count("greets") == 4 and ran.starts == BASE + ATTEMPT + 1
    held = _check(_result(ran.outcome, 1), GREETS)
    assert held.passed and held.flaky and "an empty page" in held.first_failure
    assert _result(ran.outcome, 1).decision.flaky == [GREETS] and any("flaky" in c for c in ran.outcome.caveats)
    assert [m for m in ran.said if "No repair is asked for it" in m]


@pytest.mark.anyio
async def test_an_app_that_really_answers_500_goes_to_its_repair_after_one_restart_and_one_replay(tmp_path: Path) -> None:
    """Whatever the Diagnoser says: its `not_in_code` buys no second replay in the same attempt."""
    project, contracts = _app(tmp_path)
    lost = _broke("no loans", BROKEN)
    model = AgentScript(diagnoser=[NOT_IN_CODE])
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: lost}}, model=model)

    assert ran.asked.count("greets") == 4 and ran.starts == BASE + ATTEMPT + 1 + ATTEMPT
    assert BROKEN in ran.prompts[1] and "found no cause" in ran.prompts[1]
    assert ran.prompts[1].count("restarted the app and replayed it once") == 1
    assert ran.outcome.terminal == "succeeded"
    # The Diagnoser read what the restarted app showed.
    assert "no loans" in str(model.seen["diagnoser"][0][1].content)


@pytest.mark.anyio
async def test_each_attempt_gets_its_own_replay_and_no_more(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    always = {number: _broke("no loans", BROKEN) for number in range(1, 40)}
    model = AgentScript(diagnoser=[NOT_IN_CODE, NOT_IN_CODE])
    ran = await _run(project, contracts, {"greets": always}, model=model)

    assert ran.outcome.terminal == "failed_checks" and len(ran.prompts) == 2
    assert ran.asked.count("greets") == 6 and ran.starts == BASE + 2 * (ATTEMPT + 1)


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
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 3: _broke("the wrong greeting")}}, url=elsewhere)

    assert ran.starts == 0 and ran.asked.count("greets") == 4
    assert "the wrong greeting" in ran.prompts[1] and "Contexer replayed it once" in ran.prompts[1]


@pytest.mark.anyio
async def test_an_app_that_answers_503_after_the_restart_is_still_starting_and_is_waited_for(tmp_path: Path) -> None:
    """The replay is not made on an app that is not there yet: it would see the same trouble again."""
    project, contracts = _app(tmp_path)
    (project / "server.py").write_text(WARMS, encoding="utf-8")
    lost = _broke("an empty page", "GET /api/loans 503")

    def builds_at_its_next_start(ask: str) -> None:
        if ask == "greets:2":
            (project / "warms.txt").write_text("x", encoding="utf-8")

    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost}}, rounds=0, before=builds_at_its_next_start)

    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    assert ran.starts == BASE + ATTEMPT + 1 and set(ran.statuses) == {200}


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


# -- a failure stays a failure, and each says what it is ------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_failure_that_got_further_stands_and_quotes_what_the_restarted_app_did(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    far = _broke("no loans", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: far, 2: far, 3: _no_effect()}}, rounds=0)

    kept = _check(_result(ran.outcome, 1), GREETS)
    assert ran.outcome.terminal == "failed_checks"
    assert kept.got_to == JUDGED and kept.outcomes[0].actual == "no loans" and "step 2" in kept.other_replay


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
    assert "passed when it was replayed alone after the app was restarted" in _check(first, GREETS).other_line()
    assert "passed when it was replayed alone" in ran.prompts[1] and "nothing added" in ran.prompts[1]


@pytest.mark.anyio
async def test_a_check_that_fails_with_the_others_after_the_restart_is_judged_on_that(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    lost = _broke("an empty page", BROKEN)
    ran = await _run(project, contracts, {"greets": {1: lost, 2: lost, 4: _broke("two greetings")}})

    kept = _check(_result(ran.outcome, 1), GREETS)
    assert kept.outcomes[0].actual == "two greetings" and not kept.flaky
    assert "failed again with the other checks" in ran.prompts[1] and "an empty page" not in ran.prompts[1]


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


# -- a cause the Diagnoser did not find in the code (#250) -------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_diagnosers_replay_replaces_the_evidence_and_does_not_restart_a_new_app(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path)
    old, new = _broke("the first reason"), _broke("the second reason")
    ran = await _run(project, contracts, {"greets": {1: old, 2: old, 3: new}}, model=AgentScript(diagnoser=[NOT_IN_CODE]))

    assert ran.asked.count("greets") == 4 and ran.starts == BASE + 2 * ATTEMPT  # the app was started for this attempt
    prompt = ran.prompts[1]
    assert "the second reason" in prompt and "the first reason" not in prompt
    assert "found no cause" not in prompt  # it was said of a failure that is not there any more
    first = _result(ran.outcome, 1)
    assert _check(first, GREETS).outcomes[0].actual == "the second reason"
    assert ran.outcome.attempts[0].signatures == sorted(signatures(first))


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
    assert ran.starts == BASE + ATTEMPT + 1
