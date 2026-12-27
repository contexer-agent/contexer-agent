"""`[app] reset` runs before every check, so checks don't see each other's server-side data."""

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.appserver import RunningApp
from contexer.appserver.reset import reset_command, run_reset
from contexer.cli import app
from contexer.evidence.rundir import RunDir
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from tests.test_devserver import _pid_alive

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo"
PYTHON = f'"{sys.executable}"'  # a path with spaces on many machines, so it must be quoted


def test_reset_command_fills_in_the_running_app() -> None:
    assert reset_command("curl -X POST {url}/api/reset", "http://127.0.0.1:5173/") == (
        "curl -X POST http://127.0.0.1:5173/api/reset"
    )
    assert reset_command("npm run db:reset -- --port {port}", "http://127.0.0.1:5173/") == (
        "npm run db:reset -- --port 5173"
    )


def test_run_reset_reports_success_failure_and_output(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("open('done.txt', 'w').write('1')\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("print('database is locked'); raise SystemExit(3)\n", encoding="utf-8")
    assert run_reset(f"{PYTHON} ok.py", tmp_path) is None
    assert (tmp_path / "done.txt").read_text() == "1"
    problem = run_reset(f"{PYTHON} bad.py", tmp_path)
    assert problem is not None and "exited with code 3" in problem and "database is locked" in problem


def test_a_key_in_the_command_is_in_no_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reason goes into the result, the report and the pull request. What the command prints was masked, the command was not."""
    key, shaped = "tr0ub4dor-and3horse", "sk-proj-" + "Ab3dEf6hIj9kLm2nOp5q" * 2  # made up
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    (tmp_path / "bad.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    problem = run_reset(f"{PYTHON} bad.py --token {key} --key {shaped}", tmp_path)
    assert problem is not None and "bad.py --token" in problem and key not in problem and shaped not in problem


# A command that takes far longer than its limit: it says who it is, sleeps, and says it reached its end.
SLOW = (
    "import os, time\n"
    "open('slow.pid', 'w').write(str(os.getpid()))\n"
    "time.sleep(30)\n"
    "open('finished.txt', 'w').write('1')\n"
)
# `&&` keeps the shell waiting as the parent on every system, so the sleeper is a process the shell started.
SLOW_COMMAND = f"{PYTHON} slow.py && echo done"


def _gone(pid: int, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    return not _pid_alive(pid)


def test_the_limit_on_a_reset_ends_the_command_and_what_it_started(tmp_path: Path) -> None:
    """Proven on Windows: ``run_reset(timeout=3)`` on a 20 s command answered after 20.3 s, and the command ran
    to its end. The limit killed the shell, the real command held the pipe, and the read had no limit."""
    (tmp_path / "slow.py").write_text(SLOW, encoding="utf-8")

    started = time.monotonic()
    problem = run_reset(SLOW_COMMAND, tmp_path, timeout=3)
    took = time.monotonic() - started

    assert problem == f"`{SLOW_COMMAND}` did not finish within 3s"  # the sentence a person is shown did not change
    assert took < 20, f"the limit was 3s and the answer came after {took:.1f}s"
    assert _gone(int((tmp_path / "slow.pid").read_text())), "the reset command outlived its limit"
    assert not (tmp_path / "finished.txt").exists()


@pytest.mark.anyio
async def test_a_run_that_is_stopped_during_a_reset_ends_the_reset(todo_app: Path) -> None:
    """The reset runs in a worker thread. Cancelling the wait (the first Ctrl+C) left the command running,
    and the process then waited for it before it could end."""
    (todo_app / "slow.py").write_text(SLOW, encoding="utf-8")
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{SLOW_COMMAND}'\n", encoding="utf-8")
    running = RunningApp(url="http://127.0.0.1:5173/", kind="static")
    reset = VerificationSession(todo_app, RunDir.create(todo_app)).reset_before_each(running)
    assert reset is not None

    task = asyncio.ensure_future(reset())
    deadline = time.monotonic() + 20
    while not (todo_app / "slow.pid").exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.2)  # the pid is written in full
    pid = int((todo_app / "slow.pid").read_text())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert _gone(pid), "the reset command went on after the run was stopped"
    assert not (todo_app / "finished.txt").exists()


@pytest.fixture
def todo_app(tmp_path: Path) -> Path:
    target = tmp_path / "todo"
    shutil.copytree(FIXTURE / "app", target, ignore=shutil.ignore_patterns("runs"))
    return target


def _replay(project: Path) -> tuple[int, RunResult]:
    result = CliRunner().invoke(app, ["replay", "--dir", str(project), "--trace", "off"])
    run = sorted((project / ".contexer" / "runs").iterdir())[-1]
    return result.exit_code, RunResult.model_validate_json((run / "result.json").read_text(encoding="utf-8"))


def test_reset_runs_before_every_check(todo_app: Path) -> None:
    (todo_app / "reset.py").write_text("open('resets.txt', 'a').write('x')\n", encoding="utf-8")
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{PYTHON} reset.py'\n", encoding="utf-8")
    code, result = _replay(todo_app)

    assert code == 0, result.decision.reasons
    checks = sum(len(o.verification.criteria_results) for o in result.contracts if o.verification)
    assert (todo_app / "resets.txt").read_text() == "x" * checks
    assert result.reset_seconds > 0  # DX-11: where a replay's time went, kept with it


@pytest.mark.anyio
async def test_the_trace_of_a_replay_holds_its_reset_time(todo_app: Path) -> None:
    """DX-11: a run's replays spent their time on `[app] reset` and sign-in, and nothing recorded how much."""
    from contexer.agents import ScriptedAgent
    from contexer.contract import ContractStore
    from contexer.controller import RunSettings
    from contexer.graph import GraphController
    from tests.loop_helpers import CONTRACT_ID, GOOD_JS, fast_runner

    (todo_app / "reset.py").write_text("import time\ntime.sleep(0.05)\n", encoding="utf-8")
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{PYTHON} reset.py'\n", encoding="utf-8")
    agent = ScriptedAgent([{"app.js": GOOD_JS + "\n// done\n"}])
    settings = RunSettings(max_repair_rounds=1, review=False)
    outcome = await GraphController(todo_app, agent, settings, runner=fast_runner()).run(ContractStore(todo_app).load(CONTRACT_ID))

    assert outcome.terminal == "succeeded", outcome.reason
    trace = [json.loads(line) for line in (Path(outcome.run_dir) / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    [verdict] = [line for line in trace if line.get("event") == "verdict"]
    assert verdict["reset_seconds"] >= 0.05
    assert verdict["sign_in_seconds"] == 0  # the project has no [auth]


def test_a_failing_reset_blocks_the_checks_without_refuting_them(todo_app: Path) -> None:
    (todo_app / "reset.py").write_text("print('cannot reach the database'); raise SystemExit(1)\n", encoding="utf-8")
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{PYTHON} reset.py'\n", encoding="utf-8")
    code, result = _replay(todo_app)

    assert code == 2 and result.decision.outcome == "needs_action"
    assert result.decision.refuted == 0
    assert any("[app] reset" in r and "cannot reach the database" in r for r in result.decision.reasons)


def test_the_reason_a_reset_failed_is_the_first_lines_of_what_it_printed(tmp_path: Path) -> None:
    """REL-26: only the last 300 characters were kept, and npm says why in its first line."""
    (tmp_path / "bad.py").write_text(
        "print('npm error Missing script: \"db:reset\"')\n"
        "for n in range(40): print(f'npm error at line {n} of a long log')\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    problem = run_reset(f"{PYTHON} bad.py", tmp_path)
    assert problem is not None and 'Missing script: "db:reset"' in problem
    assert len(problem) < 700

    # A traceback says why on its last line.
    (tmp_path / "trace.py").write_text("def f():\n    raise ValueError('the seed file is missing')\nf()\n", encoding="utf-8")
    problem = run_reset(f"{PYTHON} trace.py", tmp_path)
    assert problem is not None and "Traceback" in problem and "the seed file is missing" in problem


def test_a_replay_stops_at_the_first_reset_that_fails_and_says_it_once(todo_app: Path) -> None:
    """REL-26: the same reset failure was run and printed once per check."""
    (todo_app / "reset.py").write_text(
        "open('tries.txt', 'a').write('x')\nimport time; print('cannot reach the database'); print(f'log: {time.time_ns()}.log'); raise SystemExit(1)\n", encoding="utf-8"
    )
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{PYTHON} reset.py'\n", encoding="utf-8")
    code, result = _replay(todo_app)

    assert code == 2 and result.decision.refuted == 0
    checks = sum(len(o.verification.criteria_results) for o in result.contracts if o.verification)
    assert checks > 1
    assert (todo_app / "tries.txt").read_text() == "xx"  # once more after the first failure, then not again
    assert sum("cannot reach the database" in r for r in result.decision.reasons) == 1


def test_a_reset_that_fails_once_and_then_works_costs_that_one_check(todo_app: Path) -> None:
    """A dev server still compiling can fail one reset: the checks after it still run."""
    (todo_app / "reset.py").write_text(
        "import os\n"
        "if not os.path.exists('failed-once.txt'):\n"
        "    open('failed-once.txt', 'w').write('1'); print('busy'); raise SystemExit(1)\n",
        encoding="utf-8",
    )
    (todo_app / "contexer.toml").write_text(f"[app]\nreset = '{PYTHON} reset.py'\n", encoding="utf-8")
    _code, result = _replay(todo_app)
    results = [r for o in result.contracts if o.verification for r in o.verification.criteria_results]
    assert sum(not r.passed for r in results) == 1, [r.criterion_id for r in results]
