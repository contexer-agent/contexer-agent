"""ClaudeCodeAgent against a fake `claude` that speaks the stream-json protocol."""

import json
import sys
import textwrap
from pathlib import Path

import pytest

from contexer.agents.base import Progress, TokenCounts, TurnWatcher
from contexer.agents.claude_code import ClaudeCodeAgent, _handle_event, _StreamState, agent_env

pytestmark = pytest.mark.anyio

FAKE = textwrap.dedent(
    r'''
    import json, os, sys, time
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
    if mode == "deaf":  # never reads what it is sent
        time.sleep(60)
    prompt = sys.stdin.read()
    session = args[args.index("--resume") + 1] if "--resume" in args else "sess-new"
    def emit(obj): print(json.dumps(obj), flush=True)
    with open("argv.json", "w") as fh: json.dump({"args": args, "prompt": prompt, "env": sorted(os.environ)}, fh)
    if mode == "total":  # `claude -p --resume` says the session's running total, not the turn's
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": session,
              "total_cost_usd": float(os.environ["FAKE_CLAUDE_TOTAL"])})
        sys.exit(0)
    if mode == "linger":  # the result, then a process it started keeps the output pipe open
        import subprocess
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": session,
              "total_cost_usd": 0.01})
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=sys.stdout, stderr=sys.stdout)
        sys.exit(0)
    emit({"type": "system", "subtype": "init", "session_id": session})
    if mode == "hang":
        time.sleep(60)
    usage = {"input_tokens": 1200, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 300, "output_tokens": 40}
    emit({"type": "assistant", "message": {"id": "msg_1", "usage": usage, "content": [
        {"type": "text", "text": "Fixing the counter"},
        {"type": "tool_use", "id": "toolu_1", "name": "Edit", "input": {"file_path": "app.js", "old_string": "a", "new_string": "b"}}]}})
    with open("app.js", "w") as fh: fh.write("fixed\n")
    emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}})
    if mode == "error":
        emit({"type": "result", "subtype": "success", "is_error": True, "result": "Credit balance is too low",
              "session_id": session, "total_cost_usd": 0, "terminal_reason": "api_error"})
    elif mode == "budget":
        emit({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "session_id": session,
              "total_cost_usd": 0.5})
    else:
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "Changed app.js",
              "session_id": session, "total_cost_usd": 0.0123, "num_turns": 3,
              "usage": {"input_tokens": 1200, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 300, "output_tokens": 260},
              "permission_denials": [{"tool_name": "Write", "tool_input": {"file_path": ".contexer/contracts/x.json"}}]})
    '''
)


@pytest.fixture
def fake_claude(tmp_path: Path) -> Path:
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    if sys.platform == "win32":
        launcher = tmp_path / "claude.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = tmp_path / "claude"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return launcher


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    d = tmp_path / "project"
    d.mkdir()
    (d / "app.js").write_text("broken\n", encoding="utf-8")
    return d


async def test_completed_turn_is_parsed_and_files_change(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")  # a hosting session's plumbing
    progress: list[str] = []
    turn = await ClaudeCodeAgent(executable=str(fake_claude)).run_turn(
        workdir, "Make the counter work", timeout=60, budget_usd=1.5, on_progress=progress.append
    )
    assert turn.status == "completed", turn.error
    assert turn.session_id == "sess-new"
    assert turn.cost_usd == pytest.approx(0.0123)
    assert turn.tool_calls == 1 and turn.files_touched == ["app.js"]
    assert turn.permission_denials == ["Write .contexer/contracts/x.json"]
    assert progress == ["Edit app.js"]
    assert (workdir / "app.js").read_text(encoding="utf-8") == "fixed\n"

    seen = json.loads((workdir / "argv.json").read_text(encoding="utf-8"))
    assert seen["prompt"] == "Make the counter work"  # delivered on stdin
    args = seen["args"]
    assert args[:2] == ["-p", "--output-format"] and "stream-json" in args
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert "Edit(.contexer/**)" in args[args.index("--disallowedTools") + 1]
    assert args[args.index("--max-budget-usd") + 1] == "1.50"
    assert "CLAUDE_CODE_SESSION_ID" not in seen["env"]  # not inherited by the spawned agent


async def test_a_watcher_is_told_what_the_agent_said_its_calls_and_its_tokens(fake_claude: Path, workdir: Path) -> None:
    seen: list[Progress] = []
    turn = await ClaudeCodeAgent(executable=str(fake_claude)).run_turn(workdir, "Make the counter work", timeout=60, on_progress=TurnWatcher(seen.append))
    assert turn.status == "completed", turn.error
    assert seen == [
        Progress("session", session_id="sess-new"),  # from the stream's first line, not from its result (issue 238)
        Progress("message", "Fixing the counter"),
        Progress("tool", "Edit app.js", tool="Edit", target="app.js", running=True, files=1),
        # As the stream has it so far: in, read from the cache, out, of the one model call it has seen.
        Progress("usage", tokens=1540, usage=TokenCounts(input=1200, cache_read=300, output=40, calls=1)),
        Progress("idle"),  # the tool's result came back: the next thing is the model's to send
    ]
    assert turn.tokens == 1760  # the result's own count of the whole turn
    # `input_tokens` leaves the cache out: what was read from it stands beside it, and is not part of it.
    assert turn.usage == TokenCounts(input=1200, cache_read=300, cache_write=0, output=260, calls=1)


def test_a_turn_counts_fresh_input_the_cache_output_and_model_calls_apart() -> None:
    """Issue 241: four counts from a recorded stream. A message's blocks repeat its usage and are one model call."""
    state, seen = _StreamState(session_id=None), []
    watcher = TurnWatcher(seen.append)

    def assistant(message_id: str, text: str, **usage: int) -> dict:
        return {"type": "assistant", "message": {"id": message_id, "usage": usage, "content": [{"type": "text", "text": text}]}}

    first = dict(input_tokens=12, cache_creation_input_tokens=9000, cache_read_input_tokens=0, output_tokens=80)
    second = dict(input_tokens=30, cache_creation_input_tokens=500, cache_read_input_tokens=9000, output_tokens=120)
    _handle_event(assistant("msg_1", "Reading.", **first), state, watcher)
    _handle_event(assistant("msg_1", "Still reading.", **first), state, watcher)
    _handle_event(assistant("msg_2", "Done.", **second), state, watcher)
    assert [p.usage for p in seen if p.kind == "usage"] == [
        TokenCounts(input=12, cache_write=9000, output=80, calls=1),
        TokenCounts(input=42, cache_read=9000, cache_write=9500, output=200, calls=2),
    ]
    turn = state.to_turn(timed_out=True, duration=1.0, returncode=None)  # cut off: no result, the stream's own count
    assert turn.usage == TokenCounts(input=42, cache_read=9000, cache_write=9500, output=200, calls=2)
    assert turn.tokens == 18742 == turn.usage.total


def test_a_turn_says_its_largest_model_call() -> None:
    """Issue 241, step 2: the largest of the messages' own counts, cached input and cache writes included."""
    state = _StreamState(session_id=None)
    assert state.to_turn(timed_out=True, duration=1.0, returncode=None).largest_call is None  # the stream said nothing

    def assistant(message_id: str, **usage: int) -> dict:
        return {"type": "assistant", "message": {"id": message_id, "usage": usage, "content": [{"type": "text", "text": "."}]}}

    _handle_event(assistant("msg_1", input_tokens=12, cache_creation_input_tokens=9000, cache_read_input_tokens=0, output_tokens=80), state, None)
    _handle_event(assistant("msg_2", input_tokens=30, cache_creation_input_tokens=500, cache_read_input_tokens=9000, output_tokens=120), state, None)
    _handle_event(assistant("msg_3", input_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=9000, output_tokens=4000), state, None)
    assert state.to_turn(timed_out=True, duration=1.0, returncode=None).largest_call == 9530


async def test_a_resumed_session_reports_the_turn_and_not_the_session_again(fake_claude: Path, workdir: Path) -> None:
    """The stream and the result's `usage` are the turn's own: a repair turn is not the first one counted again."""
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    first = await agent.run_turn(workdir, "Make the counter work", timeout=60)
    second = await agent.run_turn(workdir, "Fix it", timeout=60, session_id=first.session_id)
    assert second.usage == first.usage == TokenCounts(input=1200, cache_read=300, output=260, calls=1)
    assert second.tokens == first.tokens == 1760


def test_calls_made_together_are_over_when_the_last_result_is_back_and_tokens_count_once_a_message() -> None:
    state, seen = _StreamState(session_id=None), []
    watcher = TurnWatcher(seen.append)

    def assistant(message_id: str, *blocks: dict, out: int = 10) -> dict:
        usage = {"input_tokens": 100, "cache_read_input_tokens": 0, "output_tokens": out}
        return {"type": "assistant", "message": {"id": message_id, "usage": usage, "content": list(blocks)}}

    def call(call_id: str, name: str, **params: str) -> dict:
        return {"type": "tool_use", "id": call_id, "name": name, "input": params}

    def result(call_id: str) -> dict:
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": call_id}]}}

    # One message of the model arrives as one event per block, each with the message's id and usage.
    _handle_event(assistant("msg_1", call("a", "Read", file_path="app.js")), state, watcher)
    _handle_event(assistant("msg_1", call("b", "Bash", command="npm test")), state, watcher)
    _handle_event(result("a"), state, watcher)
    assert [p.kind for p in seen] == ["tool", "usage", "tool"]  # one result is back, the other call still runs
    _handle_event(result("b"), state, watcher)
    _handle_event({"type": "user", "message": {"content": "a line of text, not a result"}}, state, watcher)
    _handle_event(assistant("msg_2", {"type": "text", "text": "All green."}, out=30), state, watcher)

    assert [(p.kind, p.text) for p in seen] == [
        ("tool", "Read app.js"), ("usage", ""), ("tool", "Bash npm test"), ("idle", ""), ("message", "All green."), ("usage", ""),
    ]  # fmt: skip
    assert [p.tokens for p in seen if p.kind == "usage"] == [110, 240]  # msg_1 once, then msg_2
    assert [p.usage.calls for p in seen if p.usage] == [1, 2]  # two messages of the model: two model calls
    assert seen[0].files is None and state.tool_calls == 2  # a read changes no file: nothing is said, not 0


async def test_resume_passes_the_session_id(fake_claude: Path, workdir: Path) -> None:
    turn = await ClaudeCodeAgent(executable=str(fake_claude)).run_turn(workdir, "again", session_id="sess-7", timeout=60)
    assert turn.session_id == "sess-7"
    args = json.loads((workdir / "argv.json").read_text(encoding="utf-8"))["args"]
    assert args[args.index("--resume") + 1] == "sess-7"


async def test_api_errors_and_budget_are_reported_not_hidden(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    turn = await agent.run_turn(workdir, "x", timeout=60)
    assert turn.status == "failed"
    assert turn.error == "api_error: Credit balance is too low"

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "budget")
    turn = await agent.run_turn(workdir, "x", timeout=60)
    assert turn.status == "budget_exceeded"


async def test_a_hung_agent_times_out_and_is_killed(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    seen: list[Progress] = []
    turn = await ClaudeCodeAgent(executable=str(fake_claude)).run_turn(workdir, "x", timeout=3, on_progress=TurnWatcher(seen.append))
    assert turn.status == "timeout"
    assert turn.session_id == "sess-new"  # known from the init line, so a repair can resume it
    # And said while the turn ran: a turn that is cut off has no result to say it in (issue 238).
    assert seen == [Progress("session", session_id="sess-new")]
    assert turn.duration_seconds < 20


async def test_stopping_a_turn_kills_the_agent_at_once(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    """Ctrl+C cancels the turn: the agent must not keep editing files after Contexer stops."""
    import asyncio
    import time

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    task = asyncio.create_task(agent.run_turn(workdir, "x", timeout=120))
    deadline = time.monotonic() + 30
    while not (workdir / "argv.json").exists() or not agent._in_flight:
        assert time.monotonic() < deadline, "the fake agent never started"
        await asyncio.sleep(0.1)
    tree = next(iter(agent._in_flight))
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert tree.poll() is not None, "the agent process is still running"
    assert time.monotonic() - started < 10
    while agent._in_flight and time.monotonic() - started < 10:
        await asyncio.sleep(0.1)  # the worker thread notices the exit and lets go
    assert not agent._in_flight
    assert (workdir / "app.js").read_text(encoding="utf-8") == "broken\n"  # it never got to edit


async def test_a_turn_costs_what_it_added_to_the_session_not_the_running_total(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    """COST-9: three turns of one session report 1.06, 1.21, 1.32; they cost 1.06, 0.15, 0.11 and 1.32 in all."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "total")
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    costs = []
    session = None
    for total in ("1.06", "1.21", "1.32"):
        monkeypatch.setenv("FAKE_CLAUDE_TOTAL", total)
        turn = await agent.run_turn(workdir, "x", session_id=session, timeout=60)
        session = turn.session_id
        costs.append(turn.cost_usd)
    assert costs == pytest.approx([1.06, 0.15, 0.11])
    assert sum(c or 0 for c in costs) == pytest.approx(1.32)

    monkeypatch.setenv("FAKE_CLAUDE_TOTAL", "0.40")  # a fresh session starts from nothing
    fresh = await agent.run_turn(workdir, "x", timeout=60)
    assert fresh.cost_usd == pytest.approx(0.40)


async def test_a_resumed_turn_is_given_its_budget_on_top_of_what_the_session_spent(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    """Claude checks --max-budget-usd against the session's running total: $1.94 left after $1.06 is a cap of $3.00."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "total")
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    monkeypatch.setenv("FAKE_CLAUDE_TOTAL", "1.06")
    first = await agent.run_turn(workdir, "x", timeout=60, budget_usd=3.0)
    args = json.loads((workdir / "argv.json").read_text(encoding="utf-8"))["args"]
    assert args[args.index("--max-budget-usd") + 1] == "3.00"
    monkeypatch.setenv("FAKE_CLAUDE_TOTAL", "1.21")
    await agent.run_turn(workdir, "x", session_id=first.session_id, timeout=60, budget_usd=1.94)
    args = json.loads((workdir / "argv.json").read_text(encoding="utf-8"))["args"]
    assert args[args.index("--max-budget-usd") + 1] == "3.00"


async def test_a_resumed_run_in_a_new_adapter_charges_what_the_session_added_since_its_last_turn(
    fake_claude: Path, workdir: Path, monkeypatch
) -> None:
    """Issue 209: `--resume` starts a new process, and its first turn was charged the session's whole total again."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "total")
    first = ClaudeCodeAgent(executable=str(fake_claude))
    costs = []
    session = None
    for total in ("1.06", "1.21"):
        monkeypatch.setenv("FAKE_CLAUDE_TOTAL", total)
        turn = await first.run_turn(workdir, "x", session_id=session, timeout=60)
        session = turn.session_id
        costs.append(turn.cost_usd)
    kept = first.session_totals()
    assert kept is not None and kept.saved() == {session: pytest.approx(1.21)}

    resumed = ClaudeCodeAgent(executable=str(fake_claude))  # the resumed run's process
    resumed_totals = resumed.session_totals()
    assert resumed_totals is not None
    resumed_totals.carry(kept.saved())
    monkeypatch.setenv("FAKE_CLAUDE_TOTAL", "1.32")
    third = await resumed.run_turn(workdir, "x", session_id=session, timeout=60, budget_usd=1.0)
    costs.append(third.cost_usd)

    assert costs == pytest.approx([1.06, 0.15, 0.11])
    assert sum(c or 0 for c in costs) == pytest.approx(1.32)  # the session's last total
    args = json.loads((workdir / "argv.json").read_text(encoding="utf-8"))["args"]
    assert args[args.index("--max-budget-usd") + 1] == "2.21"  # its cap is on top of what the session spent


def test_totals_carried_into_an_adapter_are_what_it_knows_of_those_sessions() -> None:
    from contexer.agents.base import SessionTotals

    totals = SessionTotals()
    totals.carry({"s": 1.5, "t": 2.0, "": 9.0, "bad": "x"})  # a state edited by hand
    assert totals.so_far("s") == pytest.approx(1.5) and totals.so_far("t") == pytest.approx(2.0)
    assert totals.saved() == {"s": 1.5, "t": 2.0}
    assert totals.turn_cost("s", "s", 1.75) == pytest.approx(0.25)


def test_a_total_lower_than_the_last_is_a_session_that_started_again() -> None:
    from contexer.agents.claude_code import SessionTotals

    totals = SessionTotals()
    assert totals.turn_cost("s", "s", 2.0) == pytest.approx(2.0)
    assert totals.turn_cost("s", "s", 0.5) == pytest.approx(0.5)  # never a negative cost
    assert totals.turn_cost("s", "s", None) is None


async def test_a_turn_ends_when_the_agent_ends_though_a_process_it_started_holds_the_pipe(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    """REL-24: the result arrived and the CLI exited; a leftover child must not make the turn a timeout."""
    import time

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "linger")
    started = time.monotonic()
    turn = await ClaudeCodeAgent(executable=str(fake_claude)).run_turn(workdir, "x", timeout=30)
    assert turn.status == "completed"
    assert time.monotonic() - started < 20


async def test_an_agent_that_never_reads_its_prompt_is_ended_at_the_limit(fake_claude: Path, workdir: Path, monkeypatch) -> None:
    """REL-24: writing a long prompt to a CLI that does not read it blocked with no limit at all."""
    import time

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "deaf")
    agent = ClaudeCodeAgent(executable=str(fake_claude))
    started = time.monotonic()
    turn = await agent.run_turn(workdir, "x" * 4_000_000, timeout=4)
    assert turn.status == "timeout"
    assert time.monotonic() - started < 25
    assert not agent._in_flight


def test_agent_env_strips_only_parent_session_plumbing(monkeypatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_TOKEN", "secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "user-key")
    env = agent_env()
    assert "CLAUDECODE" not in env and "CLAUDE_CODE_MESSAGING_TOKEN" not in env
    assert env["ANTHROPIC_API_KEY"] == "user-key"  # the user's own credentials pass through untouched


def test_agent_env_holds_no_repository_tokens(monkeypatch) -> None:
    """Issue text reaches the agent's prompt; a token in its environment could push or comment."""
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"):
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "model-key")
    env = agent_env()
    assert not {"GITHUB_TOKEN", "GH_TOKEN", "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"} & set(env)
    assert env["OPENROUTER_API_KEY"] == "model-key"
