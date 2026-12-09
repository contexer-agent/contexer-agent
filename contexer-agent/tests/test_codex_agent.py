"""CodexAgent against a fake `codex` that speaks the `codex exec --json` protocol.

The event shapes follow @openai/codex-sdk 0.164's ThreadEvent types; the
auth-failure stream was captured from the real codex 0.164.0 binary.
"""

import json
import sys
import textwrap
from pathlib import Path

import pytest

from contexer.agents import create_agent
from contexer.agents.base import Progress, TokenCounts, TurnWatcher
from contexer.agents.codex_agent import CodexAgent

pytestmark = pytest.mark.anyio

FAKE = textwrap.dedent(
    r'''
    import json, os, sys, time
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_CODEX_MODE", "ok")
    if mode == "deaf":  # never reads what it is sent
        time.sleep(60)
    prompt = sys.stdin.read()
    thread = args[args.index("resume") + 1] if "resume" in args else "0199a213-81c0-7800-8aa1-bbab2a035a53"
    cwd = args[args.index("--cd") + 1]
    def emit(obj): print(json.dumps(obj), flush=True)
    with open("argv.json", "w") as fh: json.dump({"args": args, "prompt": prompt}, fh)
    print("WARNING: proceeding, even though we could not create PATH aliases", flush=True)  # stderr is merged
    emit({"type": "thread.started", "thread_id": thread})
    emit({"type": "turn.started"})
    if mode == "hang":
        time.sleep(60)
    if mode == "linger":  # the turn is over, then a process it started keeps the output pipe open
        import subprocess
        emit({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 1}})
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=sys.stdout, stderr=sys.stdout)
        sys.exit(0)
    if mode == "total":  # `codex exec resume` says the thread's tokens so far, not the turn's
        usage = {"input_tokens": int(os.environ["FAKE_CODEX_TOTAL"]), "output_tokens": int(os.environ.get("FAKE_CODEX_OUT", "0"))}
        if "FAKE_CODEX_CACHED" in os.environ:
            usage["cached_input_tokens"] = int(os.environ["FAKE_CODEX_CACHED"])
        emit({"type": "turn.completed", "usage": usage})
        sys.exit(0)
    if mode == "auth":
        for n in (2, 3):
            emit({"type": "error", "message": f"Reconnecting... {n}/5 (unexpected status 401 Unauthorized)"})
        emit({"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": "Falling back to HTTPS"}})
        emit({"type": "turn.failed", "error": {"message": "unexpected status 401 Unauthorized: Missing bearer or basic authentication in header"}})
        sys.exit(1)
    if mode == "crash":
        sys.exit(2)
    emit({"type": "item.started", "item": {"id": "item_1", "type": "command_execution", "command": "npm test", "aggregated_output": "", "status": "in_progress"}})
    emit({"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "npm test", "aggregated_output": "ok", "exit_code": 0, "status": "completed"}})
    with open("app.js", "w") as fh: fh.write("fixed\n")
    emit({"type": "item.completed", "item": {"id": "item_2", "type": "file_change", "status": "completed", "changes": [
        {"path": os.path.join(cwd, "app.js"), "kind": "update"}, {"path": os.path.join(cwd, "src", "new.js"), "kind": "add"}]}})
    emit({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": "Fixed the counter in app.js"}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 300, "reasoning_output_tokens": 50}})
    '''
)


@pytest.fixture
def fake_codex(tmp_path: Path) -> Path:
    script = tmp_path / "fake_codex.py"
    script.write_text(FAKE, encoding="utf-8")
    if sys.platform == "win32":
        launcher = tmp_path / "codex.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = tmp_path / "codex"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return launcher


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    d = tmp_path / "project"
    d.mkdir()
    (d / "app.js").write_text("broken\n", encoding="utf-8")
    return d


def _recorded(workdir: Path) -> dict:
    return json.loads((workdir / "argv.json").read_text(encoding="utf-8"))


async def test_a_turn_reports_the_thread_edits_and_summary(fake_codex: Path, workdir: Path) -> None:
    progress: list[str] = []
    turn = await CodexAgent(executable=str(fake_codex), model="gpt-5-codex").run_turn(
        workdir, "Make the counter work", on_progress=progress.append
    )

    assert turn.status == "completed", turn.error
    assert turn.session_id == "0199a213-81c0-7800-8aa1-bbab2a035a53"
    assert turn.summary == "Fixed the counter in app.js"
    assert turn.files_touched == ["app.js", "src/new.js"]
    assert turn.tool_calls == 2
    assert turn.cost_usd is None  # Codex reports tokens, not cost
    assert progress == ["$ npm test", "Edited app.js", "Created src/new.js"]
    assert (workdir / "app.js").read_text(encoding="utf-8") == "fixed\n"

    recorded = _recorded(workdir)
    assert recorded["prompt"] == "Make the counter work"  # sent on stdin, not argv
    args = recorded["args"]
    assert args[:2] == ["exec", "--json"] and args[-1] == "-"
    assert args[args.index("--sandbox") + 1] == "workspace-write"
    assert 'approval_policy="never"' in args
    assert "sandbox_workspace_write.network_access=true" in args
    assert args[args.index("--model") + 1] == "gpt-5-codex"
    assert "resume" not in args


async def test_a_watcher_is_told_the_commands_the_edits_what_was_said_and_the_tokens(fake_codex: Path, workdir: Path) -> None:
    seen: list[Progress] = []
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Make the counter work", on_progress=TurnWatcher(seen.append))
    assert turn.status == "completed", turn.error
    assert seen == [
        Progress("session", session_id="0199a213-81c0-7800-8aa1-bbab2a035a53"),  # at `thread.started` (issue 238)
        Progress("tool", "$ npm test", tool="shell", target="npm test", running=True),
        Progress("idle"),  # the command ended: the next thing is the model's to send
        Progress("tool", "Edited app.js", tool="edit", target="app.js", files=1),
        Progress("tool", "Created src/new.js", tool="write", target="src/new.js", files=2),
        Progress("message", "Fixed the counter in app.js"),
        # Codex says them once, when the turn is over, and never how many model calls the turn made.
        Progress("usage", tokens=1500, usage=TokenCounts(input=1200, output=300)),
    ]
    assert turn.tokens == 1500 and turn.tool_calls == 2
    assert turn.usage == TokenCounts(input=1200, output=300, calls=None)  # reasoning (50) is part of the output


async def test_cached_input_is_a_part_of_codex_input_and_is_counted_once(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue 241: `cached_input_tokens` is inside `input_tokens` (OpenAI's count), so the fresh input is the rest."""
    monkeypatch.setenv("FAKE_CODEX_MODE", "total")
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "5000")
    monkeypatch.setenv("FAKE_CODEX_CACHED", "3000")
    monkeypatch.setenv("FAKE_CODEX_OUT", "300")
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it")
    assert turn.usage == TokenCounts(input=2000, cache_read=3000, output=300)
    assert turn.tokens == 5300 == turn.usage.total  # the total is what it was: input and output


async def test_a_resumed_thread_counts_each_part_the_turn_added(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The thread's totals come back at every turn: fresh input, cached input and output are each the difference."""
    monkeypatch.setenv("FAKE_CODEX_MODE", "total")
    agent = CodexAgent(executable=str(fake_codex))
    session, seen = None, []
    for total, cached, out in (("1000", "600", "100"), ("2500", "1800", "150")):
        monkeypatch.setenv("FAKE_CODEX_TOTAL", total)
        monkeypatch.setenv("FAKE_CODEX_CACHED", cached)
        monkeypatch.setenv("FAKE_CODEX_OUT", out)
        turn = await agent.run_turn(workdir, "Fix it", session_id=session)
        session = turn.session_id
        seen.append((turn.tokens, turn.usage))
    assert seen == [
        (1100, TokenCounts(input=400, cache_read=600, output=100)),
        (1550, TokenCounts(input=300, cache_read=1200, output=50)),
    ]

    # A resumed run is a new process: the parts are carried with the total (issue 209).
    resumed = CodexAgent(executable=str(fake_codex))
    resumed.session_totals().carry(agent.session_totals().saved())
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "2600")
    monkeypatch.setenv("FAKE_CODEX_CACHED", "1850")
    monkeypatch.setenv("FAKE_CODEX_OUT", "160")
    turn = await resumed.run_turn(workdir, "Fix it", session_id=session)
    assert (turn.tokens, turn.usage) == (110, TokenCounts(input=50, cache_read=50, output=10))


async def test_a_run_kept_before_the_parts_were_counts_the_total_and_says_no_parts(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A state written by an older Contexer holds a thread's total only: the parts of the first turn after it are
    not known, and the thread's whole count is not given as the turn's."""
    thread = "0199a213-81c0-7800-8aa1-bbab2a035a53"
    monkeypatch.setenv("FAKE_CODEX_MODE", "total")
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "1500")
    monkeypatch.setenv("FAKE_CODEX_CACHED", "900")
    agent = CodexAgent(executable=str(fake_codex))
    agent.session_totals().carry({thread: 1000.0})
    turn = await agent.run_turn(workdir, "Fix it", session_id=thread)
    assert turn.tokens == 500 and turn.usage is None
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "1800")
    monkeypatch.setenv("FAKE_CODEX_CACHED", "1100")
    turn = await agent.run_turn(workdir, "Fix it", session_id=thread)
    assert turn.tokens == 300 and turn.usage == TokenCounts(input=100, cache_read=200)  # known from here on


async def test_a_repair_turn_resumes_the_same_thread(fake_codex: Path, workdir: Path) -> None:
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it", session_id="thread-7")
    assert turn.ok and turn.session_id == "thread-7"
    assert _recorded(workdir)["args"][-3:] == ["resume", "thread-7", "-"]


async def test_auth_failure_is_a_failed_turn_not_retry_noise(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "auth")
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it")
    assert turn.status == "failed"
    assert turn.error is not None and turn.error.startswith("unexpected status 401")
    assert turn.session_id == "0199a213-81c0-7800-8aa1-bbab2a035a53"


async def test_a_crash_without_a_result_is_reported(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "crash")
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it")
    assert turn.status == "failed"
    assert turn.error is not None and "no result from codex" in turn.error


async def test_a_hung_turn_times_out_and_is_killed(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "hang")
    seen: list[Progress] = []
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it", timeout=3, on_progress=TurnWatcher(seen.append))
    assert turn.status == "timeout"
    # The thread was said while the turn ran: a turn that is cut off never completes to say it (issue 238).
    assert seen == [Progress("session", session_id="0199a213-81c0-7800-8aa1-bbab2a035a53")]


async def test_a_turn_ends_when_codex_ends_though_a_process_it_started_holds_the_pipe(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REL-24: the turn was over and the CLI had exited; a leftover child must not make it a timeout."""
    import time

    monkeypatch.setenv("FAKE_CODEX_MODE", "linger")
    started = time.monotonic()
    turn = await CodexAgent(executable=str(fake_codex)).run_turn(workdir, "Fix it", timeout=30)
    assert turn.status == "completed"
    assert time.monotonic() - started < 20


async def test_codex_that_never_reads_its_prompt_is_ended_at_the_limit(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    monkeypatch.setenv("FAKE_CODEX_MODE", "deaf")
    agent = CodexAgent(executable=str(fake_codex))
    started = time.monotonic()
    turn = await agent.run_turn(workdir, "x" * 4_000_000, timeout=4)
    assert turn.status == "timeout"
    assert time.monotonic() - started < 25
    assert not agent._in_flight


async def test_a_resumed_thread_counts_the_tokens_the_turn_added(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """COST-9's shape in Codex: `turn.completed` carries the thread's total, so each turn is the difference."""
    monkeypatch.setenv("FAKE_CODEX_MODE", "total")
    agent = CodexAgent(executable=str(fake_codex))
    tokens = []
    session = None
    for total in ("1000", "1500", "1600"):
        monkeypatch.setenv("FAKE_CODEX_TOTAL", total)
        turn = await agent.run_turn(workdir, "Fix it", session_id=session)
        session = turn.session_id
        tokens.append(turn.tokens)
    assert tokens == [1000, 500, 100]


async def test_a_resumed_run_in_a_new_adapter_counts_the_tokens_its_first_turn_added(
    fake_codex: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue 209: a resumed run is a new process, and its first turn was given the thread's whole count."""
    monkeypatch.setenv("FAKE_CODEX_MODE", "total")
    first = CodexAgent(executable=str(fake_codex))
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "1000")
    session = (await first.run_turn(workdir, "Fix it")).session_id
    kept = first.session_totals()
    assert kept is not None

    resumed = CodexAgent(executable=str(fake_codex))
    resumed_totals = resumed.session_totals()
    assert resumed_totals is not None
    resumed_totals.carry(kept.saved())
    monkeypatch.setenv("FAKE_CODEX_TOTAL", "1500")
    assert (await resumed.run_turn(workdir, "Fix it", session_id=session)).tokens == 500


async def test_a_missing_binary_is_a_failed_turn(workdir: Path) -> None:
    turn = await CodexAgent(executable=str(workdir / "no-such-codex")).run_turn(workdir, "Fix it")
    assert turn.status == "failed" and "could not start codex" in (turn.error or "")


def test_create_agent_knows_codex() -> None:
    agent = create_agent("codex", "gpt-5-codex")
    assert isinstance(agent, CodexAgent) and agent.describe() == "codex (gpt-5-codex)"
    with pytest.raises(ValueError, match="claude-code, codex or opencode"):
        create_agent("copilot")
