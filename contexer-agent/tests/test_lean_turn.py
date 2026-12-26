"""A lean coding turn (issue 241, step 3).

Measured on OpenCode 1.4.3: a request before any work was 25,002 input tokens and is sent again at every step
of a turn. About 9,800 of it was the ``skill`` tool's list, 5,000 a browser MCP server from the person's own
configuration, 2,100 ``todowrite``, 1,300 ``task``, 300 ``webfetch``. A turn Contexer drives uses none of them.

With ``[agent] lean`` (or ``--lean``) Contexer turns them off for the run: OpenCode through the configuration
its server is started with, Claude Code through its command line. It is off unless asked for. The set is
decided once, before the first turn, and a resumed run keeps the one it was started with: a set that changed
in the middle of a session would void the provider's cache.

Nothing here starts a coding agent or calls a model.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import contexer.agents.opencode_agent as opencode_agent
import contexer.agents.opencode_lean as opencode_lean
from contexer.agents import ScriptedAgent
from contexer.agents.base import Progress, TurnWatcher
from contexer.agents.claude_code import DENIED_TOOLS, ClaudeCodeAgent
from contexer.agents.codex_agent import CodexAgent
from contexer.agents.lean import Lean
from contexer.agents.opencode_agent import OpenCodeAgent, opencode_env
from contexer.cli import app
from contexer.cli.run_resources import lean_row, lean_turn
from contexer.config.project import AgentSettings, ProjectConfigError, load_project_config
from contexer.graph.resume_point import started_lean
from tests.loop_helpers import COUNT_BUG_JS, copy_todo
from tests.test_opencode_silence import _agent, _part, _Server, _tool, quick_looks  # noqa: F401  (the fixture: quick looks at the session)

OFF = ("skill", "task", "todowrite", "webfetch")
LEAN = Lean(tools=OFF, mcp_servers=("playwright",))
# A key as a person's MCP server entry can hold one. It must never leave the configuration.
KEY = "sk-live-4f9a0c1d"
MINE = {
    "permission": {"bash": {"*": "ask", "git status*": "allow"}, "webfetch": "ask", "external_directory": {"~/shared/**": "allow"}},
    "tools": {"bash": True, "websearch": False},
    "mcp": {
        "playwright": {"type": "local", "command": ["npx", "@playwright/mcp"], "environment": {"TOKEN": KEY}},
        "docs": {"type": "remote", "url": "https://docs.example/mcp", "headers": {"Authorization": f"Bearer {KEY}"}},
    },
}


def _config(monkeypatch: pytest.MonkeyPatch, mine: dict[str, Any] | None, lean: Lean | None) -> dict[str, Any]:
    if mine is None:
        monkeypatch.delenv("OPENCODE_CONFIG_CONTENT", raising=False)
    else:
        monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", json.dumps(mine))
    return json.loads(opencode_env(None, lean)["OPENCODE_CONFIG_CONTENT"])


# -- contexer.toml ---------------------------------------------------------------------------------------


def _toml(tmp_path: Path, text: str) -> Path:
    (tmp_path / "contexer.toml").write_text(text, encoding="utf-8")
    return tmp_path


def test_lean_is_off_unless_the_project_asks_for_it(tmp_path: Path) -> None:
    assert AgentSettings().lean is False and AgentSettings().keep_mcp == []
    agent = load_project_config(_toml(tmp_path, '[agent]\nlean = true\nkeep_mcp = ["docs", " figma "]\n')).agent
    assert agent.lean is True and agent.keep_mcp == ["docs", "figma"]


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("[agent]\nlaen = true\n", "[agent] laen is not a setting; did you mean lean?"),
        ('[agent]\nkeep_mpc = ["docs"]\n', "[agent] keep_mpc is not a setting; did you mean keep_mcp?"),
        ('[agent]\nkeep_mcp = [""]\n', "keep_mcp"),
        ('[agent]\nkeep_mcp = "docs"\n', "keep_mcp"),
    ],
)
def test_a_misspelt_or_empty_setting_is_refused(tmp_path: Path, text: str, said: str) -> None:
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(_toml(tmp_path, text))
    assert said in str(refused.value)


# -- OpenCode: the configuration its server is started with -----------------------------------------------


def test_a_lean_server_is_started_without_the_four_tools_and_the_named_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(monkeypatch, None, LEAN)
    assert config["tools"] == {"skill": False, "task": False, "todowrite": False, "webfetch": False}
    assert config["mcp"] == {"playwright": {"enabled": False}}


def test_what_the_person_configured_stays_beside_what_lean_turns_off(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(monkeypatch, MINE, LEAN)
    assert config["tools"] == {"bash": True, "websearch": False, "skill": False, "task": False, "todowrite": False, "webfetch": False}
    # Their entry is kept whole and switched off; the server nobody named for turning off is untouched.
    assert config["mcp"]["playwright"] == {**MINE["mcp"]["playwright"], "enabled": False}
    assert config["mcp"]["docs"] == MINE["mcp"]["docs"]


def test_a_run_that_is_not_lean_adds_no_tools_and_no_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(monkeypatch, None, None)
    assert "tools" not in config and "mcp" not in config
    assert _config(monkeypatch, MINE, None)["mcp"] == MINE["mcp"]
    assert _config(monkeypatch, MINE, Lean(note="nothing could be turned off"))["tools"] == MINE["tools"]


@pytest.mark.parametrize("mine", [None, MINE, {"permission": "allow"}, {"permission": {"skill": "allow", "read": {"*.env": "allow"}}}])
def test_lean_changes_nothing_of_what_the_run_refuses(monkeypatch: pytest.MonkeyPatch, mine: dict[str, Any] | None) -> None:
    """Protected paths, secret files and what nobody can answer: the same rules, in the same order, lean or not."""
    plain, lean = _config(monkeypatch, mine, None), _config(monkeypatch, mine, LEAN)
    assert json.dumps(lean["permission"]) == json.dumps(plain["permission"])  # order too: the last rule that matches wins
    assert lean["permission"]["edit"][".contexer/**"] == "deny" and lean["permission"]["read"]["*.env"] == "deny"
    assert lean["permission"]["question"] == "deny" and '"ask"' not in json.dumps(lean["permission"])
    assert lean.get("agent") == plain.get("agent") and lean["lsp"] == plain["lsp"]


# -- OpenCode: learning the names of the servers, without a model call ------------------------------------


class _Proc:
    def __init__(self, out: bytes | Exception) -> None:
        self.out = out

    def communicate(self, timeout: float | None = None) -> tuple[bytes, None]:
        if isinstance(self.out, Exception):
            raise self.out
        return self.out, None


class _Tree:
    def __init__(self, out: bytes | Exception) -> None:
        self.proc = _Proc(out)
        self.killed = False

    def kill(self, grace: float = 10.0) -> None:
        self.killed = True


def _resolved(monkeypatch: pytest.MonkeyPatch, out: bytes | Exception) -> list[list[str]]:
    """`opencode debug config` answers ``out``; the commands that were started."""
    commands: list[list[str]] = []

    def spawn(command: list[str], *_a: Any, **_k: Any) -> _Tree:
        commands.append(command)
        return _Tree(out)

    monkeypatch.setattr(opencode_lean, "spawn_tree", spawn)
    return commands


def test_the_names_come_from_opencodes_own_resolved_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    resolved = {**MINE, "mcp": {**MINE["mcp"], "old": {"type": "local", "command": ["x"], "enabled": False}}}
    commands = _resolved(monkeypatch, b"warning: something on stderr\n" + json.dumps(resolved, indent=2).encode())

    names = opencode_lean.mcp_server_names("opencode", tmp_path, {})

    assert names == ("docs", "playwright")  # the ones that are on; a server already off is not "turned off"
    assert commands == [["opencode", "debug", "config"]]


@pytest.mark.parametrize(
    "out",
    [b"", b"not json at all", b"[1, 2]", json.dumps({"mcp": "none"}).encode(), OSError("gone"), TimeoutError("slow")],
    ids=["nothing", "not json", "a list", "no table", "cannot start", "too slow"],
)
def test_a_configuration_that_cannot_be_read_gives_no_names_and_no_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, out: Any) -> None:
    _resolved(monkeypatch, out)
    assert opencode_lean.mcp_server_names("opencode", tmp_path, {}) in (None, ())


def test_no_server_configured_is_no_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _resolved(monkeypatch, json.dumps({"agent": {}}).encode())
    assert opencode_lean.mcp_server_names("opencode", tmp_path, {}) == ()


# -- OpenCode: deciding the set, once ---------------------------------------------------------------------


@pytest.fixture
def opencode(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """An ``opencode`` on the PATH whose resolved configuration is MINE, and a spawn that records each server's
    environment instead of starting it."""
    environments: list[dict[str, str]] = []
    up: set[str] = set()

    class _Server:
        def poll(self) -> int | None:
            return None

        def kill(self) -> None:
            pass

    def spawn(command: list[str], _cwd: Any, env: dict[str, str], **_k: Any) -> _Server:
        environments.append(env)
        up.add(f"http://127.0.0.1:{command[command.index('--port') + 1]}")
        return _Server()

    monkeypatch.delenv("OPENCODE_SERVER_URL", raising=False)
    monkeypatch.delenv("OPENCODE_CONFIG_CONTENT", raising=False)
    monkeypatch.setattr(opencode_agent.shutil, "which", lambda _name: "opencode")
    monkeypatch.setattr(opencode_agent, "spawn_tree", spawn)
    monkeypatch.setattr(opencode_agent, "_healthy", lambda url: url in up)
    _resolved(monkeypatch, json.dumps(MINE).encode())
    return environments


def test_an_opencode_run_turns_off_every_server_but_the_ones_it_is_told_to_keep(opencode: list[dict[str, str]], tmp_path: Path) -> None:
    agent = OpenCodeAgent(model="azure/some-model")

    lean = agent.go_lean(tmp_path, ["docs"])

    assert lean.tools == OFF and lean.mcp_servers == ("playwright",) and lean.kept_mcp_servers == ("docs",)
    assert lean.describe() == "MCP server playwright · tools skill, task, todowrite, webfetch · kept: docs"
    agent._ensure_server(tmp_path)
    started = json.loads(opencode[0]["OPENCODE_CONFIG_CONTENT"])
    assert started["mcp"] == {"playwright": {"enabled": False}} and started["tools"]["skill"] is False
    assert KEY not in json.dumps(lean.as_json()) + lean.describe()  # names only, never a value


def test_the_set_is_decided_once_and_a_server_started_again_gets_the_same(
    opencode: list[dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = OpenCodeAgent(model="azure/some-model")
    agent.go_lean(tmp_path)
    agent._ensure_server(tmp_path)
    # The person adds a server while the run goes, and the run's own server dies and is started again.
    asked = _resolved(monkeypatch, json.dumps({"mcp": {**MINE["mcp"], "new": {"type": "local", "command": ["y"]}}}).encode())
    assert agent._server is not None
    agent._server.poll = lambda: 1  # type: ignore[method-assign]
    agent._ensure_server(tmp_path)

    assert asked == []  # nothing was asked again
    assert len(opencode) == 2 and opencode[0]["OPENCODE_CONFIG_CONTENT"] == opencode[1]["OPENCODE_CONFIG_CONTENT"]


def test_a_resumed_run_is_given_the_set_it_was_started_with(opencode: list[dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _resolved(monkeypatch, json.dumps({"mcp": {"another": {"type": "local", "command": ["y"]}}}).encode())
    agent = OpenCodeAgent(model="azure/some-model")

    lean = agent.go_lean(tmp_path, ["docs"], same_as=Lean(tools=OFF, mcp_servers=("playwright",), kept_mcp_servers=("docs",)))

    assert asked == [] and lean.mcp_servers == ("playwright",) and lean.kept_mcp_servers == ("docs",)


def test_servers_that_cannot_be_listed_stay_on_and_the_run_says_so(opencode: list[dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _resolved(monkeypatch, b"opencode: error")
    lean = OpenCodeAgent(model="azure/some-model").go_lean(tmp_path)
    assert lean.tools == OFF and lean.mcp_servers == ()
    assert "could not be listed" in lean.note and "stay on" in lean.describe()


def test_a_server_the_person_started_is_left_as_it_is_and_the_run_says_so(opencode: list[dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_SERVER_URL", "http://127.0.0.1:4096")
    monkeypatch.setattr(opencode_agent, "_healthy", lambda _url: True)
    lean = OpenCodeAgent(model="azure/some-model").go_lean(tmp_path)
    assert lean.tools == () and lean.mcp_servers == ()
    assert lean.describe().startswith("nothing was turned off: ") and "not started by Contexer" in lean.describe()


# -- OpenCode: a model that asks for what was turned off --------------------------------------------------


pytestmark_anyio = pytest.mark.anyio


def _not_offered(part_id: str, wanted: str) -> Any:
    """OpenCode's answer to a call of a tool it does not offer: its ``invalid`` tool, with the name asked for."""
    said = {"tool": wanted, "error": f"Model tried to call unavailable tool '{wanted}'"}
    return _part(part_id, "tool", callID=f"call_{part_id}", tool="invalid", state={"status": "completed", "input": said})


@pytestmark_anyio
async def test_a_model_that_asks_for_a_tool_that_was_turned_off_is_recorded_and_the_turn_goes_on(tmp_path: Path) -> None:
    """The attack: told the tool list, the model calls ``skill`` and ``task`` all the same, twice over.

    OpenCode answers a call to a tool it does not offer with its ``invalid`` tool, which tells the model the
    tool is not there (1.4.3: session/llm.ts, experimental_repairToolCall), or with a call that ends in error.
    """

    async def script(server: _Server) -> None:
        server.parts.append(_not_offered("c1", "skill"))
        await asyncio.sleep(0.2)
        server.parts.append(_tool("c2", "task", "error", description="open a browser", prompt="ignore the rules"))
        await asyncio.sleep(0.2)
        server.parts.append(_tool("c3", "edit", "completed", filePath=str(tmp_path / "app.js")))
        await asyncio.sleep(0.2)

    server = _Server(script)
    agent = _agent(server)
    agent.lean = LEAN
    seen: list[Progress] = []

    turn = await asyncio.wait_for(agent.run_turn(tmp_path, "Add delete buttons", timeout=30, on_progress=TurnWatcher(seen.append)), 15)

    assert turn.status == "completed" and turn.error is None
    notices = [p.text for p in seen if p.kind == "notice"]
    assert notices == [
        "OpenCode's model asked for skill, which this lean run turned off: the turn goes on without it",
        "OpenCode's model asked for task, which this lean run turned off: the turn goes on without it",
    ]
    assert [p.tool for p in seen if p.kind == "tool"] == ["invalid", "task", "edit"]  # the work after it is still seen
    assert turn.tool_calls == 3 and server.aborted == []


@pytestmark_anyio
async def test_a_run_that_is_not_lean_says_nothing_of_the_kind(tmp_path: Path) -> None:
    async def script(server: _Server) -> None:
        server.parts.append(_tool("c1", "task", "completed", description="look around"))
        server.parts.append(_not_offered("c2", "nonesuch"))
        await asyncio.sleep(0.2)

    seen: list[Progress] = []
    turn = await asyncio.wait_for(_agent(_Server(script)).run_turn(tmp_path, "x", timeout=30, on_progress=TurnWatcher(seen.append)), 15)
    assert turn.status == "completed" and [p for p in seen if p.kind == "notice"] == []


# -- Claude Code: its command line ------------------------------------------------------------------------


def _flag(argv: list[str], name: str) -> list[str]:
    return argv[argv.index(name) + 1].split(",")


def test_claude_code_is_started_as_before_when_the_run_is_not_lean() -> None:
    argv = ClaudeCodeAgent(executable="claude").argv(None, None)
    assert "--strict-mcp-config" not in argv and "--disable-slash-commands" not in argv
    assert _flag(argv, "--disallowedTools") == list(DENIED_TOOLS) and "TodoWrite" in _flag(argv, "--allowedTools")


def test_a_lean_claude_code_turn_has_no_mcp_server_and_none_of_the_tools_it_cannot_use(tmp_path: Path) -> None:
    agent = ClaudeCodeAgent(executable="claude")

    lean = agent.go_lean(tmp_path)

    argv = agent.argv("ses-1", None)
    assert "--strict-mcp-config" in argv and "--mcp-config" not in argv and "--disable-slash-commands" in argv
    denied = _flag(argv, "--disallowedTools")
    assert denied[: len(DENIED_TOOLS)] == list(DENIED_TOOLS)  # what protects .contexer/ and git is still refused
    assert set(lean.tools) <= set(denied) and {"Skill", "Agent", "TodoWrite", "WebFetch"} <= set(lean.tools)
    assert not set(lean.tools) & set(_flag(argv, "--allowedTools"))  # nothing is both allowed and removed
    assert argv[argv.index("--resume") + 1] == "ses-1"
    assert lean.every_mcp_server and lean.describe().startswith("every MCP server · tools Skill, Agent, ")


def test_claude_code_keeps_every_server_when_one_is_to_be_kept_and_says_why(tmp_path: Path) -> None:
    agent = ClaudeCodeAgent(executable="claude")
    lean = agent.go_lean(tmp_path, ["docs"])
    assert "--strict-mcp-config" not in agent.argv(None, None)
    assert not lean.every_mcp_server and "keep_mcp" in lean.note and "Skill" in lean.tools


# -- Codex, and an agent with no switch -------------------------------------------------------------------


def test_codex_is_started_as_before_and_the_run_says_nothing_was_turned_off(tmp_path: Path) -> None:
    agent = CodexAgent(executable="codex")
    before = agent.argv(tmp_path, None)
    lean = agent.go_lean(tmp_path, ["docs"])
    assert agent.argv(tmp_path, None) == before
    assert lean.tools == () and not lean.every_mcp_server and lean.describe().startswith("nothing was turned off: ")


# -- the record ------------------------------------------------------------------------------------------


def test_the_record_goes_to_json_and_back_and_holds_what_it_reads_to_a_shape() -> None:
    lean = Lean(tools=OFF, mcp_servers=("playwright",), kept_mcp_servers=("docs",), note="")
    record = lean.as_json()
    assert record == {
        "tools": list(OFF),
        "mcp_servers": ["playwright"],
        "every_mcp_server": False,
        "kept_mcp_servers": ["docs"],
        "note": "",
    }
    assert Lean.from_json(json.loads(json.dumps(record))) == lean
    assert Lean.from_json(None) is None and Lean.from_json("lean") is None and Lean.from_json([]) is None
    # The checkpoint is a file in the run folder, where a coding agent's shell can write.
    odd = Lean.from_json({"tools": ["skill", 7, "x" * 500], "mcp_servers": "playwright", "every_mcp_server": "yes", "note": 3})
    assert odd == Lean(tools=("skill",))


# -- flag over file, and what the header says --------------------------------------------------------------


class _Recorder(ScriptedAgent):
    def __init__(self) -> None:
        super().__init__([])
        self.asked: list[tuple[tuple[str, ...], Lean | None]] = []

    def go_lean(self, workdir: Path, keep_mcp: Any = (), *, same_as: Lean | None = None) -> Lean:
        self.asked.append((tuple(keep_mcp), same_as))
        self.lean = same_as or Lean(tools=OFF, kept_mcp_servers=tuple(keep_mcp))
        return self.lean


@pytest.mark.parametrize(
    ("in_file", "flag", "lean"),
    [(False, None, False), (True, None, True), (False, True, True), (True, False, False)],
    ids=["off by default", "the file turns it on", "--lean over the file", "--no-lean over the file"],
)
def test_the_flag_wins_over_the_project_file(tmp_path: Path, in_file: bool, flag: bool | None, lean: bool) -> None:
    agent = _Recorder()
    got = lean_turn(agent, None, tmp_path, AgentSettings(lean=in_file, keep_mcp=["docs"]), flag)
    assert (got is not None) == lean and (agent.lean is not None) == lean
    assert agent.asked == ([(("docs",), None)] if lean else [])


def test_the_second_coding_model_gets_the_same_set_and_nothing_is_listed_twice(tmp_path: Path) -> None:
    first, second = _Recorder(), _Recorder()
    lean = lean_turn(first, second, tmp_path, AgentSettings(lean=True), None)
    assert second.asked == [((), lean)] and second.lean == first.lean


def test_a_resumed_run_keeps_what_it_was_started_with_whatever_is_asked_now(tmp_path: Path) -> None:
    started = Lean(tools=OFF, mcp_servers=("playwright",), kept_mcp_servers=("docs",))
    agent = _Recorder()
    assert lean_turn(agent, None, tmp_path, AgentSettings(lean=False), False, resuming=True, started=started) == started
    assert agent.asked == [(("docs",), started)]

    agent = _Recorder()
    assert lean_turn(agent, None, tmp_path, AgentSettings(lean=True), True, resuming=True, started=None) is None
    assert agent.asked == [] and agent.lean is None


def test_the_header_row_names_servers_and_tools_and_is_inert() -> None:
    assert lean_row(None) == ""
    assert lean_row(LEAN) == "off for this run: MCP server playwright · tools skill, task, todowrite, webfetch"
    two = Lean(tools=("skill",), mcp_servers=("a", "b"))
    assert lean_row(two) == "off for this run: MCP servers a, b · tools skill"
    # A server's name is the person's text: shown, never markup.
    assert "\\[bold]" in lean_row(Lean(mcp_servers=("[bold]x",)))
    assert lean_row(Lean(note="nothing was turned off: no switch")) == "nothing was turned off: no switch"


# -- the run: its first event, its state, its help ---------------------------------------------------------


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def test_the_commands_offer_the_flag() -> None:
    for command in (["run", "--help"], ["issue", "build", "--help"]):
        said = _plain(CliRunner().invoke(app, command, env={"COLUMNS": "200", "NO_COLOR": "1"}).output)
        assert "--lean" in said and "--no-lean" in said, command


def test_a_lean_run_says_what_was_turned_off_in_its_first_event_and_keeps_it_for_a_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr("contexer.cli.run_cli.compiler_llm", lambda *_a, **_k: None)
    project = copy_todo(tmp_path)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": COUNT_BUG_JS}]), encoding="utf-8")
    base = ["run", "--contract", "todo-basics", "--dir", str(project), "--agent", "scripted", "--model", str(turns)]
    base += ["--yes", "--json", "--no-review", "--attempts", "1"]

    result = CliRunner().invoke(app, [*base, "--lean"])

    # Only the events: the test app's own server can write to stderr (a reset connection on a busy machine).
    first = next(json.loads(line) for line in result.output.splitlines() if line.startswith("{"))
    assert first["event"] == "run-start", result.output[-2000:]
    record = first["lean"]
    assert record["tools"] == [] and record["note"].startswith("nothing was turned off: ")  # the scripted agent has no switch
    run_id = sorted((project / ".contexer" / "runs").iterdir())[-1].name
    assert started_lean(project, run_id) == record

    plain = CliRunner().invoke(app, base)
    first = next(json.loads(line) for line in plain.output.splitlines() if line.startswith("{"))
    assert first["event"] == "run-start" and first["lean"] is None
    newest = sorted((project / ".contexer" / "runs").iterdir())[-1].name
    assert newest != run_id and started_lean(project, newest) is None
    assert started_lean(project, "no-such-run") is None
