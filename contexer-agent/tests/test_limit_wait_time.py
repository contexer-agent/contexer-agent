"""A run says what it waited on the app's rate limit, and keeps the pause it learned from one (#302).

Seen on a real project: the fifth check of each of a run's three replays was answered 429, and the run
waited 46 s, 48 s and 44 s: 2m 18s of the 4m 49s its replays took. Only that one check's evidence said so.
The runner counts the seconds and learns the pause (``tests/test_check_pacing.py``); here the run keeps both
in its state, writes them to ``run.json``, and the summary, ``runs show`` and the report say them.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.cli import app
from contexer.cli.run_cli import _render
from contexer.cli.usage import limit_hint, phase_words
from contexer.contract import ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController, facts
from contexer.graph.nodes import _mirrored
from contexer.verification.runner import CheckRunner
from tests.test_rate_limited_checks import HOME_CHECK, SHOWS, _contract, _runner

WAITING = "waiting for the app's rate limit"


def test_a_wait_is_added_to_the_phase_it_was_made_in() -> None:
    assert facts.with_wait({}, "test", 46.0) == {"replays": 46.0}
    assert facts.with_wait({"replays": 46.0}, "score", 48.0) == {"replays": 94.0}  # the replay before a run ends
    assert facts.with_wait({"replays": 46.0}, "finalize", 2.0) == {"replays": 48.0}
    assert facts.with_wait({"replays": 46.0}, "baseline", 44.0) == {"replays": 46.0, "baseline": 44.0}
    assert facts.with_wait({"replays": 46.0}, "test", 0.0) is None


class _Ctx(SimpleNamespace):
    def event(self, kind: str, message: str, **_data: Any) -> None:
        self.events.append((kind, message))


def _ctx(runner: CheckRunner) -> Any:
    return _Ctx(runner=runner, app=None, contract=None, mirror={}, events=[])


@pytest.mark.anyio
async def test_a_node_that_waited_on_the_limit_says_so_in_the_state() -> None:
    runner = CheckRunner()
    ctx = _ctx(runner)

    async def test(_state: Any) -> dict[str, Any]:
        runner.limits.waited += 46.0
        runner.limits.pace, runner.limits.why = 12.0, "the app asked for a wait of 46 s at check 5 of a replay"
        return {"attempts": []}

    updates = await _mirrored(ctx, test)({"limit_waits": {"baseline": 3.0}})  # type: ignore[typeddict-item]

    assert updates["limit_waits"] == {"baseline": 3.0, "replays": 46.0} and updates["check_pace"] == 12.0
    [(kind, said)] = ctx.events
    assert kind == "strategy" and "12 s between checks" in said and "asked for a wait of 46 s at check 5" in said
    assert "[checks] pause" in said and "429" in said


@pytest.mark.anyio
async def test_a_node_that_met_no_limit_adds_nothing_and_says_nothing() -> None:
    ctx = _ctx(CheckRunner())

    async def test(_state: Any) -> dict[str, Any]:
        return {"attempts": []}

    updates = await _mirrored(ctx, test)({})  # type: ignore[typeddict-item]
    assert "limit_waits" not in updates and "check_pace" not in updates and ctx.events == []


@pytest.mark.anyio
async def test_a_resumed_run_paces_its_checks_as_the_run_had_learned() -> None:
    runner = CheckRunner()
    ctx = _ctx(runner)
    seen: list[float] = []

    async def test(_state: Any) -> dict[str, Any]:
        seen.append(runner.limits.pace)
        return {}

    updates = await _mirrored(ctx, test)({"check_pace": 12.0})  # type: ignore[typeddict-item]
    assert seen == [12.0] and "check_pace" not in updates and ctx.events == []  # said once, in the run that learned it


SERVER = """
import http.server, pathlib, socketserver, sys
here = pathlib.Path(__file__).parent
count = here.parent / "auth-me-calls.txt"
DASHBOARD = '''<!doctype html><title>Dashboard</title><h1 id="who">Loading</h1>
<script>
fetch("/auth/me").then((r) => {
  if (!r.ok) { location.href = "/login"; return; }
  return r.json().then((u) => { document.getElementById("who").textContent = "Opportunities for " + u.name; });
});
</script>'''
PAGES = {"/dashboard": DASHBOARD, "/login": "<!doctype html><title>Sign in</title><h1>Sign in</h1>"}
class App(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        status, kind, body = 200, "text/html", PAGES.get(self.path, "<!doctype html><title>Home</title><h1>Home</h1>")
        if self.path == "/auth/me":
            seen = int(count.read_text()) if count.exists() else 0
            count.write_text(str(seen + 1))
            status, kind = (429 if seen == 1 else 200), "application/json"
            body = '{"name": "sam"}' if status == 200 else '{"error": "refused"}'
        self.send_response(status)
        self.send_header("content-type", kind)
        if status == 429:
            self.send_header("Retry-After", "6")
        self.send_header("content-length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())
    def log_message(self, *args):
        pass
# HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner.
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
"""


@pytest.mark.anyio
async def test_a_run_keeps_what_it_waited_on_the_limit_and_the_pause_it_learned(tmp_path: Path) -> None:
    """`/auth/me` answers the replay before the first turn, then 429 once (asking for 6 s), then answers again."""
    project = tmp_path / "app"
    project.mkdir(parents=True)
    (project / "server.py").write_text(SERVER, encoding="utf-8")
    (project / "contexer.toml").write_text(
        f"[app]\nstart = '\"{Path(sys.executable).as_posix()}\" server.py {{port}}'\ninstall = false\nready_timeout = 30\n", encoding="utf-8"
    )
    store = ContractStore(project)
    new, earlier = _contract("home", HOME_CHECK), _contract("dash", SHOWS)
    store.save(new)
    store.save(earlier)
    runner, slept, events = _runner(), [], []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    runner.sleep = sleep
    runner.learn_pace = True  # off by default (#302)
    controller = GraphController(
        project,
        ScriptedAgent([{"notes.md": "one\n"}]),
        RunSettings(max_repair_rounds=1, review=False),
        runner=runner,
        on_event=lambda kind, said: events.append((kind, said)),
    )
    outcome = await controller.run(new, [earlier])

    assert outcome.terminal == "succeeded", outcome.reason
    assert slept == [6.0]
    assert outcome.limit_waits == {"replays": 6.0} and outcome.check_pace == 6.0
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["limit_waits"] == {"replays": 6.0} and saved["check_pace"] == 6.0
    paced = [said for kind, said in events if kind == "strategy" and "between checks" in said]
    assert len(paced) == 1 and "6 s between checks" in paced[0], events
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "6.0s of the replays" in report and WAITING in report and "[checks] pause" in report


# -- what a person reads ---------------------------------------------------------------------------------

PHASES = {"baseline": 95.0, "turns": 240.0, "replays": 289.0}
WORDS = f"baseline 1m 35s · coding turns 4m 00s · replays 4m 49s, of which 2m 18s {WAITING} · the rest 16s"


def test_the_time_line_says_what_part_of_a_phase_was_waiting_for_the_app() -> None:
    assert phase_words(PHASES, 640.0, {"replays": 138.0}) == WORDS
    both = phase_words(PHASES, 640.0, {"replays": 138.0, "baseline": 46.0})
    assert both.startswith(f"baseline 1m 35s, of which 46s {WAITING} · coding turns")
    plain = "baseline 1m 35s · coding turns 4m 00s · replays 4m 49s · the rest 16s"
    assert phase_words(PHASES, 640.0) == plain and phase_words(PHASES, 640.0, {}) == plain
    assert phase_words(PHASES, 640.0, {"replays": 0.4}) == plain  # under a second is not said
    assert phase_words(PHASES, 640.0, "not a table") == plain  # a run.json that holds something else


def test_the_hint_names_the_pause_the_run_learned() -> None:
    assert limit_hint({}, 0.0) == ""
    assert limit_hint({"replays": 0.4}, 12.0) == ""
    said = limit_hint({"replays": 138.0}, 12.0)
    assert "[checks] pause = 12" in said and "contexer.toml" in said
    assert "[checks] pause" in limit_hint({"replays": 138.0}, 0.0)  # the pause is set already, or none was learned
    assert limit_hint("not a table", "nor a number") == ""


def test_the_end_of_a_run_says_what_it_waited_and_names_the_setting() -> None:
    outcome = RunOutcome(
        run_id="r",
        contract_id="c",
        agent="scripted",
        terminal="succeeded",
        duration_seconds=640.0,
        phases=PHASES,
        limit_waits={"replays": 138.0},
        check_pace=12.0,
    )
    out = io.StringIO()
    _render(Console(file=out, width=300, force_terminal=False), outcome)
    shown = " ".join(out.getvalue().split())
    assert WORDS in shown and "[checks] pause = 12" in shown


def test_the_end_of_a_run_that_waited_for_no_limit_says_nothing_of_one() -> None:
    outcome = RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="succeeded", duration_seconds=640.0, phases=PHASES)
    out = io.StringIO()
    _render(Console(file=out, width=300, force_terminal=False), outcome)
    assert "rate limit" not in out.getvalue() and "[checks] pause" not in out.getvalue()


def test_runs_show_says_what_the_run_waited(tmp_path: Path) -> None:
    run = "20261219-100000-aaaa"
    folder = tmp_path / ".contexer" / "runs" / run
    folder.mkdir(parents=True)
    attempt = {"n": 1, "kind": "implement", "changed_files": [], "outcome": "pass", "verified": 1, "refuted": 0, "unverified": 0}
    saved = {"terminal": "succeeded", "attempts": [attempt], "duration_seconds": 640.0, "phases": PHASES, "limit_waits": {"replays": 138.0}}
    (folder / "run.json").write_text(json.dumps(saved), encoding="utf-8")
    shown = CliRunner().invoke(app, ["runs", "show", run, "--dir", str(tmp_path)], env={"COLUMNS": "300"})
    assert shown.exit_code == 0, shown.output
    assert WORDS in " ".join(shown.output.split())
