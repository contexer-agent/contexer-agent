"""A check the app's own rate limit stopped is "could not be checked", never the change's fault (#283).

Seen on a real app: it limits requests per user, and replaying 25 signed-in checks made its API answer
`GET /auth/me` with 429. The front end treats that as signed out and sends the browser to `/login`. The run
named regressions, sent two repair turns, and its Triage told the coding agent to revisit the login flow.
Nothing in the change touched sign-in.

The app here is scripted: `/dashboard` asks `/auth/me` and goes to `/login` when the answer is not 200.
"""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import pytest

from contexer.config.project import ProjectConfigError, load_project_config
from contexer.contract import Contract
from contexer.evidence.rundir import RunDir
from contexer.gate import ContractOutcome, decide
from contexer.gate.session import VerificationSession
from contexer.observer.network import MAX_RATE_LIMITED, RateLimits, retry_after_seconds
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import (
    RATE_LIMIT_WAIT_DEFAULT,
    RATE_LIMIT_WAIT_MAX,
    RATE_LIMIT_WAIT_TOTAL,
    CheckRunner,
)

LIMITED = "the app limited the replay's requests (429 on /auth/me)"

DASHBOARD = b"""<!doctype html><title>Dashboard</title><h1 id="who">Loading</h1>
<script>
fetch("/auth/me").then((r) => {
  if (!r.ok) { location.href = "/login"; return; }
  return r.json().then((u) => { document.getElementById("who").textContent = "Opportunities for " + u.name; });
});
</script>"""
LOGIN = b"""<!doctype html><title>Sign in</title><h1>Sign in</h1><label>Email <input name="email"></label>"""
HOME = b"""<!doctype html><title>Home</title><h1>Home</h1>"""

SHOWS = Check.model_validate(
    {"steps": [{"action": "goto", "value": "/dashboard"}], "expect": [{"kind": "visible", "target": {"text": "Opportunities for sam"}}]}
)
# A step whose target the sign-in page does not have: the check cannot act at all.
CLICKS = Check.model_validate(
    {
        "steps": [{"action": "goto", "value": "/dashboard"}, {"action": "click", "target": {"role": "button", "name": "New opportunity"}}],
        "expect": [{"kind": "visible", "target": {"text": "Opportunities for sam"}}],
    }
)


class _Limiting(http.server.ThreadingHTTPServer):
    """`/auth/me` answers `allowed` times, then refuses for `hold` seconds from the first refusal (None: for ever)."""

    daemon_threads = True
    allowed = 1
    hold: float | None = None
    status = 429
    retry_after: str | None = "1"

    def server_bind(self) -> None:  # no look-up of the machine's own name (slow on macOS runners)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
        self.lock = threading.Lock()
        self.served = 0
        self.refused_at: float | None = None
        self.hits: list[tuple[float, int]] = []

    def answer(self) -> int:
        with self.lock:
            now = time.monotonic()
            if self.refused_at is not None and self.hold is not None and now - self.refused_at >= self.hold:
                self.refused_at, self.served = None, 0
            if self.refused_at is None and self.served < self.allowed:
                self.served += 1
                status = 200
            else:
                self.refused_at = now if self.refused_at is None else self.refused_at
                status = self.status
            self.hits.append((now, status))
            return status


class _App(http.server.BaseHTTPRequestHandler):
    server: _Limiting

    def do_GET(self) -> None:
        status, kind, headers = 200, "text/html", {}
        if self.path == "/auth/me":
            status, kind = self.server.answer(), "application/json"
            body = b'{"name": "sam"}' if status == 200 else b'{"error": "refused"}'
            if status == 429 and self.server.retry_after is not None:
                headers["Retry-After"] = self.server.retry_after
        else:
            body = {"/dashboard": DASHBOARD, "/login": LOGIN}.get(self.path, HOME)
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[_Limiting]:
    made = _Limiting(("127.0.0.1", 0), _App)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    try:
        yield made
    finally:
        made.shutdown()
        made.server_close()


def _url(server: _Limiting) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def _runner(**kwargs: Any) -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0, **kwargs)


def _statuses(server: _Limiting) -> list[int]:
    return [status for _at, status in server.hits]


def _verdict(result: CheckResult, description: str = "The dashboard greets the person") -> CriterionResult:
    return CriterionResult(
        criterion_id=result.criterion_id, description=description, passed=result.passed, evidence=result.summary(), method="assertion", check_result=result
    )


def _contract(cid: str, check: Check, criterion: str = "shows") -> Contract:
    made = Contract.model_validate(
        {
            "version": 1,
            "id": cid,
            "goal": f"The {cid} page works",
            "criteria": [
                {
                    "id": criterion,
                    "description": f"The {cid} page shows what it should",
                    "verification_method": "interactive_test",
                    "check": json.loads(check.model_dump_json(exclude_none=True)),
                }
            ],
        }
    )
    return made.approved_by("tester")


def _decided(contract: Contract, result: CheckResult, **kwargs: Any) -> Any:
    verification = VerificationResult(passed=result.passed, criteria_results=[_verdict(result)])
    return decide([ContractOutcome(contract=contract, verification=verification)], **kwargs)


# -- the numbers -------------------------------------------------------------------------------------


def test_the_waits_are_bounded_and_written_down() -> None:
    assert (RATE_LIMIT_WAIT_DEFAULT, RATE_LIMIT_WAIT_MAX, RATE_LIMIT_WAIT_TOTAL) == (2.0, 30.0, 120.0)
    assert MAX_RATE_LIMITED == 5


# -- what is recorded ----------------------------------------------------------------------------------


def test_a_429_from_the_app_is_recorded_as_its_request_and_what_it_asked_to_wait() -> None:
    app = "http://localhost:5173"
    seen = RateLimits()
    seen.saw("GET", "http://127.0.0.1:8000/auth/me?token=abc", 429, "30", app)  # the app's API on another port
    seen.saw("GET", "http://localhost:5173/auth/me", 429, "5", app)  # said once
    seen.saw("POST", "http://localhost:5173/api/save", 429, None, app)
    seen.saw("GET", "https://cdn.example/lib.js", 429, "900", app)  # another host: not the app
    seen.saw("GET", "http://localhost:5173/api/me", 401, None, app)  # not a rate limit
    assert seen.requests == ["GET /auth/me", "POST /api/save"]  # the path only: a query can carry a token
    assert seen.retry_after == 30.0


def test_only_a_few_rate_limited_requests_are_kept() -> None:
    seen = RateLimits()
    for n in range(MAX_RATE_LIMITED + 4):
        seen.saw("GET", f"http://localhost:3000/api/{n}", 429, None, "http://localhost:3000")
    assert len(seen.requests) == MAX_RATE_LIMITED


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("30", 30.0), (" 1 ", 1.0), ("0", 0.0), (None, None), ("", None), ("soon", None), ("-5", None), ("1e9", None)],
)
def test_retry_after_is_read_as_seconds(value: str | None, seconds: float | None) -> None:
    assert retry_after_seconds(value) == seconds


def test_retry_after_may_be_a_date() -> None:
    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)
    assert retry_after_seconds(format_datetime(now + timedelta(seconds=20), usegmt=True), now=now) == 20.0
    assert retry_after_seconds(format_datetime(now - timedelta(seconds=20), usegmt=True), now=now) == 0.0


# -- the replay ----------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_rate_limited_check_is_replayed_after_the_wait_the_app_asked_for_and_passes(server: _Limiting) -> None:
    server.allowed, server.hold = 1, 0.8  # the wait the app asks for (1 s) outlasts it
    first, second = await _runner().run(_url(server), [("a", SHOWS), ("b", SHOWS)])

    assert first.passed and first.waited == 0 and not first.rate_limited
    assert second.passed, second.summary()
    assert _statuses(server) == [200, 429, 200]  # one replay, after the wait
    assert server.hits[2][0] - server.hits[1][0] >= 1.0
    assert second.waited == 1.0
    # It ran and passed: that is proof. It is not called flaky, which fails a merge gate in CI.
    assert not second.flaky and not second.limited
    assert "429 on /auth/me" in second.first_failure
    said = second.summary()
    assert "429 on /auth/me" in said and "[checks] pause" in said and "1 s" in said

    decision = _decided(_contract("dash", SHOWS), second.model_copy(update={"criterion_id": "shows"}), flaky="fail")
    assert decision.outcome == "pass" and decision.reasons == [] and decision.flaky == []
    [caveat] = decision.caveats
    assert "dash/shows" in caveat and "429 on /auth/me" in caveat and "[checks] pause" in caveat


@pytest.mark.parametrize("check", [SHOWS, CLICKS], ids=["an expectation fails", "a step cannot act"])
@pytest.mark.anyio
async def test_a_check_still_rate_limited_after_the_wait_could_not_be_checked(server: _Limiting, check: Check) -> None:
    server.allowed = 0
    [result] = await _runner().run(_url(server), [("shows", check)])

    assert not result.passed and result.limited
    assert _statuses(server) == [429, 429]  # replayed once more, alone, and no third time
    assert result.rate_limited == ["GET /auth/me"] and result.retry_after == 1.0 and result.waited == 1.0
    said = result.summary()
    assert said.startswith(LIMITED), said
    assert "[checks] pause" in said
    # Nobody is told that sign-in is what to look at.
    assert result.redirect_advice == "" and "[auth]" not in said and "signed in" not in said
    assert _verdict(result).verdict == "unverified"
    report = result.failure_report()
    assert "COULD NOT BE CHECKED" in report and LIMITED in report and "FAILED" not in report and "BLOCKED" not in report

    # The merge gate: not a pass (nothing ran to the end) and not a failure of the code.
    for flaky in ("pass", "fail"):
        decision = _decided(_contract("dash", check), result, flaky=flaky)
        assert decision.outcome == "needs_action"
        assert (decision.verified, decision.refuted, decision.unverified) == (0, 0, 1)
        [reason] = decision.reasons
        assert reason.startswith(f"[dash/shows] could not be checked: {LIMITED}")


@pytest.mark.anyio
async def test_a_change_that_breaks_sign_in_with_no_429_fails_as_it_did(server: _Limiting) -> None:
    server.allowed, server.status, server.retry_after = 0, 401, None
    began = time.monotonic()
    [result] = await _runner().run(_url(server), [("shows", SHOWS)])

    assert not result.passed and not result.limited
    assert result.rate_limited == [] and result.waited == 0 and result.retry_after == 0
    assert _statuses(server) == [401, 401]  # the second replay every failed check gets, with no wait
    assert time.monotonic() - began < 15
    assert result.redirect == "from /dashboard to /login"
    said = result.summary()
    assert "sent the browser from /dashboard to /login" in said and "429" not in said and "limited" not in said
    assert _verdict(result).verdict == "refuted"
    decision = _decided(_contract("dash", SHOWS), result)
    assert decision.outcome == "fail" and decision.refuted == 1 and decision.unverified == 0
    assert "FAILED" in result.failure_report()


@pytest.mark.anyio
async def test_a_429_with_no_retry_after_waits_the_default(server: _Limiting, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "RATE_LIMIT_WAIT_DEFAULT", 0.3)
    server.allowed, server.retry_after = 0, None
    [result] = await _runner().run(_url(server), [("shows", SHOWS)])
    assert result.limited and result.retry_after == 0 and result.waited == 0.3


@pytest.mark.anyio
async def test_the_wait_is_capped_for_a_check_and_for_a_replay_round(server: _Limiting, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module, "RATE_LIMIT_WAIT_MAX", 0.3)
    monkeypatch.setattr(runner_module, "RATE_LIMIT_WAIT_TOTAL", 0.4)
    server.allowed, server.retry_after = 0, "3600"
    began = time.monotonic()
    results = await _runner().run(_url(server), [("a", SHOWS), ("b", SHOWS), ("c", SHOWS)])

    assert time.monotonic() - began < 60
    assert [round(r.waited, 2) for r in results] == [0.3, 0.1, 0.0]
    assert all(r.limited and r.retry_after == 3600.0 for r in results)
    assert "asked for 3600 s" in results[0].summary()
    assert len(server.hits) == 6  # every check got its one replay, the last with no wait left


@pytest.mark.anyio
async def test_a_pause_between_checks_is_kept(server: _Limiting) -> None:
    server.allowed = 99
    results = await _runner(pause=0.6, settle_ms=0).run(_url(server), [("a", SHOWS), ("b", SHOWS), ("c", SHOWS)])

    assert all(r.passed for r in results)
    at = [when for when, _status in server.hits]
    assert at[1] - at[0] >= 0.6 and at[2] - at[1] >= 0.6


# -- [checks] pause ------------------------------------------------------------------------------------


def test_pause_is_nothing_unless_contexer_toml_says_otherwise(tmp_path: Path) -> None:
    assert load_project_config(tmp_path).checks.pause == 0
    (tmp_path / "contexer.toml").write_text("[checks]\npause = 0.5\n", encoding="utf-8")
    assert load_project_config(tmp_path).checks.pause == 0.5
    (tmp_path / "contexer.toml").write_text("[checks]\npause = 2\n", encoding="utf-8")
    assert load_project_config(tmp_path).checks.pause == 2.0


@pytest.mark.parametrize("value", ["-1", '"0.5"', "true", "61", "[1]"])
def test_a_pause_that_is_not_seconds_from_0_to_60_is_refused(tmp_path: Path, value: str) -> None:
    (tmp_path / "contexer.toml").write_text(f"[checks]\npause = {value}\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(tmp_path)
    assert "[checks] pause" in str(refused.value)


def test_a_verification_session_replays_with_the_projects_pause(tmp_path: Path) -> None:
    assert VerificationSession(tmp_path, RunDir.create(tmp_path)).verifier.runner.pause == 0
    (tmp_path / "contexer.toml").write_text("[checks]\npause = 0.5\n", encoding="utf-8")
    assert VerificationSession(tmp_path, RunDir.create(tmp_path)).verifier.runner.pause == 0.5

