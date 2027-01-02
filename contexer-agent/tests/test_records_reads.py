"""The coding agent and Contexer's own records under ``.contexer/`` (#301).

In a live run the coding agent spent five of a turn's six and a half minutes on ``cat``, ``ls`` and ``grep``
under ``.contexer/runs``: this run's trace, an earlier run's Diagnoser log. Two layers:

* where the agent has permission rules, reads of ``.contexer/runs`` and ``.contexer/shadow.git`` are denied in
  the configuration Contexer starts it with (OpenCode, Claude Code). A list of patterns is a first layer and
  no more, and Codex has none Contexer sets;
* every tool call a turn reports is looked at, for every agent, and the run says how many named those folders.

The coding agent is scripted; the snapshots, git, the app, the browser and the checks are real.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.agents.base import AgentTurn, Progress, ProgressFn, TurnWatcher, tell
from contexer.agents.claude_code import DEFAULT_ALLOWED_TOOLS, ClaudeCodeAgent, _handle_event, _StreamState
from contexer.agents.codex_agent import _CodexStream
from contexer.agents.opencode_agent import _ToolWatch, opencode_env
from contexer.agents.records import names_records
from contexer.cli.run_cli import _render
from contexer.controller import RunOutcome, RunSettings
from contexer.gate.models import records_read_line
from contexer.graph import GraphController
from tests.loop_helpers import GOOD_JS, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

TRACE = ".contexer/runs/20261219-205217-06a8/trace.jsonl"


# -- which calls name the records ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        f"cat {TRACE}",
        "ls -la .contexer/runs",
        'grep -rn "diagnoser" ./.contexer/runs/ --include=*.jsonl',
        "C:\\Users\\dev\\app\\.contexer\\runs\\20261219-205217-06a8\\attempt-1\\prompt.md",
        "/home/dev/app/.contexer/shadow.git/HEAD",
        "git --git-dir=.contexer/shadow.git log",
        "type .CONTEXER\\Runs\\x\\run.json",  # Windows does not tell the case apart
    ],
)
def test_a_call_that_names_a_path_under_the_records_is_one(text: str) -> None:
    assert names_records(text)


@pytest.mark.parametrize(
    "text",
    [
        "cat .contexer/contracts/todo-basics.json",  # the contract stays readable: the prompt carries its checks
        "cat contexer.toml",
        "ls .contexer",
        "cat .contexer/runsheet.md",  # a name that only begins the same
        "grep -rn runs src",
        "",
    ],
)
def test_a_call_that_names_something_else_is_not(text: str) -> None:
    assert not names_records(text)


def test_any_of_a_calls_inputs_can_name_them() -> None:
    assert names_records("TODO", "src", ".contexer/runs")
    assert not names_records("TODO", "src")


# -- OpenCode: the configuration its server is started with ---------------------------------------------------


def _permission(monkeypatch: pytest.MonkeyPatch, mine: dict[str, Any] | None = None) -> dict[str, Any]:
    if mine is None:
        monkeypatch.delenv("OPENCODE_CONFIG_CONTENT", raising=False)
    else:
        monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", json.dumps(mine))
    return json.loads(opencode_env()["OPENCODE_CONFIG_CONTENT"])["permission"]


RECORDS = ("*.contexer/runs*", "*.contexer/shadow.git*")


def test_opencode_is_started_with_the_records_denied_to_its_read_tools_and_its_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    permission = _permission(monkeypatch)
    # `read` and `list` match the absolute path, `glob` its pattern and `bash` the command's text (OpenCode 1.4.3).
    for tool in ("read", "list", "glob", "bash"):
        rules = permission[tool]
        for pattern in RECORDS:
            assert rules[pattern] == "deny", (tool, pattern)
    # The project is read as before: no rule for everything was added, and a listing or a glob has no other rule.
    assert permission["list"] == permission["glob"] == dict.fromkeys(RECORDS, "deny")
    assert "*" not in permission["read"] and "*" not in permission["bash"]


def test_the_denials_come_after_a_persons_own_rules_because_the_last_match_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    permission = _permission(monkeypatch, {"permission": {"read": "allow", "bash": {"*": "allow", "*.contexer/runs*": "allow"}, "list": "allow"}})
    for tool in ("read", "bash", "list"):
        rules = permission[tool]
        assert rules["*"] == "allow"  # what they allowed stays allowed
        assert list(rules)[-2:] == list(RECORDS) and rules[RECORDS[0]] == "deny" and rules[RECORDS[1]] == "deny"


# -- Claude Code: the flags a turn is started with ------------------------------------------------------------


def test_claude_code_is_started_with_the_records_denied() -> None:
    args = ClaudeCodeAgent(executable="claude").argv(None, None)
    denied = args[args.index("--disallowedTools") + 1].split(",")
    # A Read deny rule covers Read, and best effort Grep, Glob and the file commands Claude Code knows in Bash;
    # the Bash rules refuse any command whose text names the folder (code.claude.com/docs/en/permissions).
    for rule in (
        "Read(.contexer/runs/**)",
        "Read(.contexer/shadow.git/**)",
        "Bash(*.contexer/runs*)",
        "Bash(*.contexer/shadow.git*)",
    ):
        assert rule in denied
    assert "Edit(.contexer/**)" in denied  # as before
    allowed = args[args.index("--allowedTools") + 1].split(",")
    assert allowed == list(DEFAULT_ALLOWED_TOOLS) and "Read" in allowed  # the project is read as before


def test_a_package_can_be_added_with_each_package_manager() -> None:
    for command in ("npm install", "npm i", "pnpm add", "pnpm install", "yarn add", "yarn install", "bun add", "bun install"):
        assert f"Bash({command}:*)" in DEFAULT_ALLOWED_TOOLS


# -- what each adapter says of a call --------------------------------------------------------------------------


def _claude(name: str, **params: Any) -> list[Progress]:
    seen: list[Progress] = []
    event = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": name, "input": params}]}}
    _handle_event(event, _StreamState(None), TurnWatcher(seen.append))
    return [p for p in seen if p.kind == "tool"]


def test_claude_code_marks_a_call_that_names_the_records() -> None:
    assert [p.records for p in _claude("Read", file_path=f"C:\\work\\app\\{TRACE}".replace("/", "\\"))] == [True]
    assert [p.records for p in _claude("Grep", pattern="diagnoser", path=".contexer/runs")] == [True]
    assert [p.records for p in _claude("Bash", command="x" * 500 + f" && cat {TRACE}")] == [True]  # past what a line shows
    assert [p.records for p in _claude("Read", file_path="src/app.js")] == [False]
    # What a file is given to hold is not a read: a .gitignore may well name the folder.
    assert [p.records for p in _claude("Write", file_path=".gitignore", content=".contexer/runs/\n")] == [False]


def test_codex_marks_a_command_that_names_the_records(tmp_path: Path) -> None:
    seen: list[Progress] = []
    stream = _CodexStream(tmp_path, None)
    for number, command in enumerate(["npm test", f"cd {'deep/' * 30} && cat {TRACE}"]):
        item = {"id": f"item_{number}", "type": "command_execution", "command": command}
        stream.handle({"type": "item.started", "item": item}, TurnWatcher(seen.append))
    assert [p.records for p in seen if p.kind == "tool"] == [False, True]


def test_opencode_marks_a_call_that_names_the_records(tmp_path: Path) -> None:
    watch = _ToolWatch(tmp_path)
    assert watch._call("read", {"filePath": str(tmp_path / ".contexer" / "runs" / "r1" / "trace.jsonl")}, False).records
    assert watch._call("bash", {"command": "x" * 200 + f" ; grep -c agent {TRACE}"}, False).records  # past what a line shows
    assert watch._call("grep", {"pattern": "diagnoser", "path": ".contexer/runs"}, False).records
    assert watch._call("list", {"path": str(tmp_path / ".contexer" / "shadow.git")}, False).records
    assert not watch._call("read", {"filePath": str(tmp_path / "app.js")}, False).records
    assert not watch._call("write", {"filePath": ".gitignore", "content": ".contexer/runs/\n"}, False).records


# -- a run: a scripted coding agent goes looking, and the run says so ------------------------------------------


class Snooping(ScriptedAgent):
    """A coding agent that reads the run's own records before it writes: the attack the detection is for.

    It reads for real (nothing in a scripted agent is refused) and reports its calls as an adapter does: one
    with the adapter's mark, one as a bare line as an adapter that knows only lines would send it.
    """

    def __init__(self, turns: list[dict[str, str | None]]) -> None:
        super().__init__(turns)
        self.read: list[str] = []

    async def run_turn(self, workdir: Path, prompt: str, *, on_progress: ProgressFn | None = None, **kwargs: Any) -> AgentTurn:
        runs = Path(workdir) / ".contexer" / "runs"
        for trace in sorted(runs.glob("*/trace.jsonl")):
            self.read.append(trace.read_text(encoding="utf-8"))
        tell(on_progress, Progress("tool", "bash cat (a long command)", tool="bash", target="cat (a long command)", records=True))
        if on_progress is not None:
            on_progress("$ ls .contexer/runs")
            on_progress("$ cat .contexer/contracts/todo-basics.json")  # readable: not counted
        return await super().run_turn(workdir, prompt, on_progress=on_progress, **kwargs)



async def test_a_coding_agent_that_reads_the_runs_records_is_reported_by_the_run(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    agent = Snooping([{"app.js": GOOD_JS + "\n// built\n"}])
    events: list[Any] = []
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=0, review=False, plan=False), runner=fast_runner(), on_detail=events.append
    )

    outcome = await controller.run(contract(project))

    assert agent.read, "the scripted agent found nothing to read: the test proves nothing"
    assert outcome.terminal == "succeeded", outcome.reason  # the verdict is the checks'; this is said beside it
    assert outcome.attempts[0].agent.records_read == 2
    assert outcome.records_read == 2
    line = "The coding agent read or tried to read Contexer's records (.contexer/runs, .contexer/shadow.git): 2 calls."
    assert records_read_line(outcome.records_read) == line

    # The trace marks the calls, and the turn's end and the run's end carry the count.
    marked = [e for e in events if e.kind == "agent" and e.data.get("records")]
    assert len(marked) == 2
    [done] = [e for e in events if e.kind == "agent-done"]
    assert done.data["records_read"] == 2
    # The summary a person reads, the report and run.json.
    out = io.StringIO()
    _render(Console(file=out, width=300, force_terminal=False), outcome)
    assert line in " ".join(out.getvalue().split())
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert line.replace("'", "&#x27;") in report or line in report
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["attempts"][0]["agent"]["records_read"] == 2


async def test_a_run_whose_agent_read_none_of_them_says_nothing_of_it(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    controller = GraphController(
        project, ScriptedAgent([{"app.js": GOOD_JS + "\n// built\n"}]), RunSettings(max_repair_rounds=0, review=False, plan=False), runner=fast_runner()
    )
    outcome = await controller.run(contract(project))

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.records_read == 0 and records_read_line(0) == ""
    out = io.StringIO()
    _render(Console(file=out, width=300, force_terminal=False), outcome)
    assert "Contexer's records" not in out.getvalue()
    assert "Contexer&#x27;s records" not in (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")


def test_one_call_is_one_call() -> None:
    assert records_read_line(1).endswith(": 1 call.")
    outcome = RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="failed_checks")
    assert outcome.records_read == 0
