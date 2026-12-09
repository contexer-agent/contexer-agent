"""A coding turn's tokens by what they are paid as, wherever a run shows them (issue 241).

One figure read as `165.6k tokens` for a turn that sent 56.5k fresh, read 108k from the cache and wrote 1k, in
6 model calls. The view, the summary, `run.json`, `runs show` and `runs --stats` say the parts, and a `run.json`
from before the parts were recorded is still read.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents.base import AgentTurn, TokenCounts
from contexer.cli import app, term
from contexer.cli.runview import RunView
from contexer.cli.usage import turns_words, usage_parts, usage_words
from contexer.controller.models import Attempt, RunOutcome
from contexer.graph.context import RunEvent

# The turn of the issue: OpenCode on azure/DeepSeek-V4.1-Flash-1017, 2026-12-09.
REAL = {"input": 56_531, "cache_read": 108_016, "cache_write": 0, "output": 1_004, "calls": 6}
MODEL = "azure/gpt-5.4"
CHECKS = [{"id": "add", "description": "Adding a task shows it in the list", "executable": True}]


@pytest.fixture(autouse=True)
def unicode_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)


# -- the words ---------------------------------------------------------------------------------------


def test_the_parts_are_said_apart_and_the_cache_is_not_part_of_what_went_in() -> None:
    assert usage_words(REAL) == "56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls"
    assert usage_words(REAL, exact=True) == "56,531 tokens in, 108,016 more from cache, 1,004 out, 6 model calls"
    assert REAL["input"] + REAL["cache_read"] + REAL["output"] == 165_551  # the one figure it was


def test_a_part_the_agent_did_not_report_is_left_out_and_never_zero() -> None:
    assert usage_words({"input": 1200, "output": 300}) == "1.2k tokens in, 300 out"  # Codex: no model calls said
    assert usage_words({"input": 900, "cache_read": 0, "output": 100, "calls": 1}) == "900 tokens in, 100 out, 1 model call"
    # What was written to a cache was sent fresh, and is in what went in (run.json keeps it apart).
    assert usage_words({"input": 12, "cache_write": 9000, "output": 80, "calls": 1}) == "9.0k tokens in, 80 out, 1 model call"
    assert usage_words(TokenCounts(input=12, cache_write=9000, output=80, calls=1).model_dump()) == "9.0k tokens in, 80 out, 1 model call"


def test_what_is_not_a_usage_says_nothing() -> None:
    for junk in (None, {}, "165k", 7, {"input": "many"}, {"input": True}, {"input": -5, "output": -1}, {"calls": 3}):
        assert usage_words(junk) == "" and usage_parts(junk) == []


def test_turns_add_up_and_a_turn_with_only_a_total_is_said_beside_them() -> None:
    assert turns_words([(REAL, 165_551), (REAL, 165_551)]) == "113.1k tokens in, 216.0k more from cache, 2.0k out, 12 model calls"
    assert turns_words([(None, 12_431)]) == "12.4k tokens"  # an older run.json, or an agent that says one figure
    assert turns_words([(None, None)]) == "" and turns_words([]) == ""
    mixed = turns_words([(REAL, 165_551), (None, 12_431), (None, None)], exact=True)
    assert mixed == "56,531 tokens in, 108,016 more from cache, 1,004 out, 6 model calls · 12,431 tokens of 1 turn not told apart"


# -- the run view -------------------------------------------------------------------------------------


def _view(width: int = 80, **options: Any) -> tuple[RunView, Console]:
    console = Console(record=True, width=width, force_terminal=False, color_system=None)
    return RunView(console, **options), console


def _send(view: RunView, kind: str, message: str = "", at: float = 0.0, **data: Any) -> None:
    view.handle(RunEvent(kind, message, data, at))


def _block(view: RunView, now: float, width: int = 80) -> list[str]:
    block = Console(record=True, width=width, force_terminal=False, color_system=None)
    block.print(view.live_block(now=now))
    return [line.rstrip() for line in block.export_text().splitlines() if line.strip()]


def _start(view: RunView) -> None:
    _send(view, "checks", contract_id="todo", goal="A todo list", checks=CHECKS, earlier_checks=0)
    _send(view, "attempt-start", n=1, doing="implementing", fresh=False, agent=f"opencode ({MODEL})", model=MODEL)
    _send(view, "agent", "read src/app.js", at=3, tool="read", target="src/app.js", files=1)


def test_the_block_says_the_parts_on_a_line_of_their_own_under_the_counts() -> None:
    view, _ = _view()
    _start(view)
    _send(view, "agent-usage", at=6, tokens=165_551, usage=REAL, cost_usd=0.31)
    lines = _block(view, 7.0)
    counts = next(index for index, line in enumerate(lines) if "tool call" in line)
    assert lines[counts] == "      1 tool call · 1 file changed · $0.31"  # the one figure is gone from here
    assert lines[counts + 1] == "      56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls"
    assert all(len(line) <= 80 for line in lines)


def test_a_narrow_terminal_drops_whole_parts_and_never_half_of_one() -> None:
    def at(width: int) -> list[str]:
        view, _ = _view(width=width)
        _start(view)
        _send(view, "agent-usage", at=6, tokens=165_551, usage=REAL)
        return _block(view, 7.0, width=width)

    assert "      56.5k tokens in, 108.0k more from cache, 1.0k out" in at(58)  # the model calls went first
    assert "      56.5k tokens in, 108.0k more from cache" in at(46)
    assert not any("…" in line and "tokens in" in line for line in at(46))


def test_an_agent_that_says_one_figure_is_shown_as_it_was() -> None:
    view, _ = _view()
    _start(view)
    _send(view, "agent-usage", at=6, tokens=12_431)
    assert "      1 tool call · 1 file changed · 12.4k tokens" in _block(view, 7.0)


def test_the_line_that_stays_says_the_parts_under_the_turn() -> None:
    view, console = _view()
    _start(view)
    _send(view, "agent-usage", at=14, tokens=165_551, usage=REAL)
    _send(view, "agent-done", "x", at=76, n=1, status="completed", seconds=76.0, cost_usd=None, files=1, spent_usd=0.0, tool_calls=4, tokens=165_551, usage=REAL)
    lines = console.export_text().splitlines()
    turn = lines.index("  1 file changed · 4 tool calls · 1m 16s")
    assert lines[turn + 1] == "  56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls"
    assert "165.6k" not in console.export_text()


def test_the_turns_own_parts_win_over_the_ones_the_stream_said_on_its_way() -> None:
    view, console = _view()
    _start(view)
    _send(view, "agent-usage", at=14, tokens=1540, usage={"input": 1200, "cache_read": 300, "output": 40, "calls": 1})
    _send(view, "agent-done", "x", at=20, n=1, status="completed", seconds=20.0, files=1, spent_usd=0.0, tool_calls=1, tokens=1760,
          usage={"input": 1200, "cache_read": 300, "cache_write": 0, "output": 260, "calls": 1})  # fmt: skip
    assert "  1.2k tokens in, 300 more from cache, 260 out, 1 model call" in console.export_text().splitlines()


def test_a_plain_run_prints_the_parts_as_a_line() -> None:
    out = io.StringIO()
    view = RunView(term.plain_console(out))
    _start(view)
    _send(view, "agent-done", "x", at=200, n=1, status="completed", seconds=200.0, cost_usd=None, files=1, spent_usd=0.0, tool_calls=4, tokens=165_551, usage=REAL)
    lines = out.getvalue().splitlines()
    assert "  1 file changed, 4 tool calls, 3m 20s" in lines
    assert "  56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls" in lines


# -- run.json -----------------------------------------------------------------------------------------


def _attempt(n: int, usage: TokenCounts | None, tokens: int | None = None) -> Attempt:
    turn = AgentTurn(status="completed", usage=usage, tokens=tokens)
    return Attempt(n=n, kind="implement" if n == 1 else "repair", fresh_session=n == 1, agent=turn, snapshot="s", outcome="pass", score=1)


def test_run_json_holds_the_parts_beside_the_total() -> None:
    outcome = RunOutcome(run_id="r", contract_id="c", agent="opencode", terminal="succeeded", attempts=[_attempt(1, TokenCounts(**REAL))])
    agent = json.loads(outcome.model_dump_json())["attempts"][0]["agent"]
    assert agent["usage"] == REAL
    assert agent["tokens"] == 165_551  # still every token: a script that reads it sees what it saw


def test_a_run_json_from_before_the_parts_is_still_a_run() -> None:
    old = {"run_id": "r", "contract_id": "c", "agent": "opencode", "terminal": "succeeded", "attempts": [
        {"n": 1, "kind": "implement", "fresh_session": True, "agent": {"status": "completed", "tokens": 165_551}, "snapshot": "s", "outcome": "pass", "score": 1},
    ]}  # fmt: skip
    turn = RunOutcome.model_validate(old).attempts[0].agent
    assert turn.tokens == 165_551 and turn.usage is None  # not known is not zero


def _write_run(project: Path, run: str, attempts: list[dict[str, Any]]) -> None:
    folder = project / ".contexer" / "runs" / run
    folder.mkdir(parents=True)
    data = {"terminal": "succeeded", "attempts": attempts, "cost_usd": 0.0, "duration_seconds": 60, "engine": "graph"}
    (folder / "run.json").write_text(json.dumps(data), encoding="utf-8")


def _row(n: int, agent: dict[str, Any]) -> dict[str, Any]:
    return {"n": n, "kind": "implement" if n == 1 else "repair", "agent": agent, "changed_files": ["app.js"], "outcome": "pass", "verified": 3, "refuted": 0, "unverified": 0}


OLD, NEW = "20261201-100000-aaaa", "20261209-100000-bbbb"


def _two_runs(project: Path) -> Path:
    _write_run(project, OLD, [_row(1, {"status": "completed", "tokens": 12_431}), _row(2, {"status": "completed"})])
    _write_run(project, NEW, [_row(1, {"status": "completed", "tokens": 165_551, "usage": REAL}), _row(2, {"status": "completed", "tokens": 165_551, "usage": REAL})])
    return project


def _cli(*args: str) -> str:
    result = CliRunner().invoke(app, list(args), env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def test_runs_show_says_the_parts_of_each_attempt_and_reads_a_run_without_them(tmp_path: Path) -> None:
    project = _two_runs(tmp_path)
    new = _cli("runs", "show", NEW, "--dir", str(project))
    assert "1 implement · 3 of 3 checks proven · 1 file changed · 56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls" in new
    old = _cli("runs", "show", OLD, "--dir", str(project))
    assert "1 implement · 3 of 3 checks proven · 1 file changed · 12.4k tokens" in old
    assert "2 repair · 3 of 3 checks proven · 1 file changed" in old and "0 tokens" not in old


def test_runs_stats_add_up_the_parts_and_say_what_was_not_told_apart(tmp_path: Path) -> None:
    from contexer.cli.runs_cli import run_stats

    project = _two_runs(tmp_path)
    stats = run_stats(project)
    assert stats.coder_usage == {"input": 113_062, "cache_read": 216_032, "cache_write": 0, "output": 2_008, "calls": 12}
    assert stats.coder_tokens == 165_551 * 2 + 12_431  # every token of every turn that said any
    assert stats.coder_turns_without_parts == 1  # the turn that said nothing at all is not one of them
    out = _cli("runs", "--stats", "--dir", str(project))
    assert "Coding agent 113,062 tokens in, 216,032 more from cache, 2,008 out, 12 model calls · 12,431 tokens of 1 turn not told apart" in out
    assert json.loads(CliRunner().invoke(app, ["runs", "--stats", "--json", "--dir", str(project)]).output)["coder_usage"]["cache_read"] == 216_032


def test_runs_stats_of_runs_from_before_the_parts_say_the_total_only(tmp_path: Path) -> None:
    from contexer.cli.runs_cli import run_stats

    _write_run(tmp_path, OLD, [_row(1, {"status": "completed", "tokens": 12_431})])
    stats = run_stats(tmp_path)
    assert stats.coder_usage == {} and stats.coder_tokens == 12_431
    assert "Coding agent 12,431 tokens" in _cli("runs", "--stats", "--dir", str(tmp_path))
    _write_run(tmp_path / "silent", OLD, [_row(1, {"status": "completed"})])
    assert "Coding agent" not in _cli("runs", "--stats", "--dir", str(tmp_path / "silent"))  # never "0 tokens"


# -- the summary of a run -----------------------------------------------------------------------------


def _summary(attempts: list[Attempt]) -> str:
    from contexer.cli.run_cli import _render

    outcome = RunOutcome(run_id="r", contract_id="c", agent="opencode", terminal="succeeded", engine="graph", attempts=attempts, run_dir=".")
    console = Console(record=True, width=160, force_terminal=False, color_system=None)
    _render(console, outcome)
    return " ".join(console.export_text().split())


def test_the_summary_says_what_the_coding_agent_used_by_its_parts() -> None:
    both = _summary([_attempt(1, TokenCounts(**REAL)), _attempt(2, TokenCounts(**REAL))])
    assert "Coding agent 113.1k tokens in, 216.0k more from cache, 2.0k out, 12 model calls" in both
    assert "Coding agent 12.4k tokens" in _summary([_attempt(1, None, tokens=12_431)])
    assert "Coding agent" not in _summary([_attempt(1, None)])  # an agent that reports none: no row, not "0 tokens"
