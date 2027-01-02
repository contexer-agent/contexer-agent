"""Drive Claude Code headlessly (``claude -p --output-format stream-json``).

* The prompt goes in on stdin (no command-line length or quoting limits).
* The NDJSON stream is parsed as it arrives: tool calls become progress lines,
  and the final ``result`` line supplies status, cost and the session id used
  to resume the same conversation for a repair turn.
* Permissions: edits are auto-accepted, a short list of shell commands is
  allowed, and edits under ``.contexer/`` (where the approved contract lives)
  are denied. That deny rule is the first of three tamper layers; Contexer's
  own file hashing and snapshot diff are the ones it relies on.
* Contexer runs the user's own, unmodified ``claude`` binary with whatever
  login it already has. It never reads or handles credentials.
* A turn is not ended early for silence (``silence_timeout``). The stream has
  whole messages, not the model's words as they come: a model that is writing
  a long file sends nothing for minutes, the same as one that is gone. The
  run shows the silence, and ``timeout`` ends the turn.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

from contexer.agents.base import AgentTurn, CodingAgentAdapter, Progress, ProgressFn, SessionTotals, TokenCounts, tell
from contexer.agents.lean import Lean
from contexer.agents.records import RECORD_PATHS, names_records
from contexer.procutil import AGENT_SESSION_PREFIXES, AGENT_SESSION_VARS, REPOSITORY_TOKENS, ProcessTree, spawn_tree

DEFAULT_ALLOWED_TOOLS = (
    "Read",
    "Edit",
    "MultiEdit",
    "Write",
    "Glob",
    "Grep",
    "LS",
    "TodoWrite",
    "Bash(npm install:*)",
    "Bash(npm i:*)",
    "Bash(pnpm add:*)",
    "Bash(pnpm install:*)",
    "Bash(yarn add:*)",
    "Bash(yarn install:*)",
    "Bash(bun add:*)",
    "Bash(bun install:*)",
    "Bash(npx tsc:*)",
    "Bash(npm run build:*)",
    "Bash(npm run lint:*)",
    "Bash(ls:*)",
    "Bash(git status:*)",
    "Bash(git diff:*)",
)
# Contexer's own records (agents/records.py), refused to Claude Code. From its permissions page
# (https://code.claude.com/docs/en/permissions, read 2026-12-19; the CLI here is 2.1.325):
# * `Read(path)` as a deny rule is a gitignore pattern from the directory the turn runs in. It stops the Read
#   tool, "best effort" Grep and Glob on that path, and in Bash the file commands Claude Code recognises
#   (`cat`, `head`, `tail`, `sed`).
# * `Bash(*text*)`: a `*` can stand anywhere in a Bash rule and matches any text, so these refuse every
#   command whose text names the folder (`ls .contexer/runs`, `grep -r x .contexer/runs`); a deny rule is
#   applied to each part of a compound command. The read-only commands (`ls`, `cat`, `grep`) otherwise run
#   in the project without asking.
# What is left, and the page says so: a rule matches the command as written, so a script that opens the
# file, `cd .contexer && cat runs/...` and a search of the whole project that happens to reach the folder
# are not refused. A Windows path written with backslashes in a Bash command is not matched by the Bash
# rules either. Those are for the count the run keeps (graph/turn_events.py).
RECORDS_DENIED = (
    *(f"Read({path}/**)" for path in RECORD_PATHS),
    *(f"Bash(*{path}*)" for path in RECORD_PATHS),
)
DENIED_TOOLS = (
    "Edit(.contexer/**)",
    "MultiEdit(.contexer/**)",
    "Write(.contexer/**)",
    "Bash(git commit:*)",
    "Bash(git push:*)",
    "Bash(git reset:*)",
    "Bash(git checkout:*)",
    "Bash(rm -rf:*)",
    *RECORDS_DENIED,
)

# Variables a hosting Claude Code session sets for its own plumbing. A coding
# agent Contexer starts is a separate session and must not inherit them.
_PARENT_SESSION_PREFIXES = AGENT_SESSION_PREFIXES
_PARENT_SESSION_VARS = AGENT_SESSION_VARS
# Contexer pushes and opens the pull request itself. The agent edits files and needs no way into the
# repository: text from an issue reaches its prompt, and in Actions these tokens can push and comment.
_REPOSITORY_TOKENS = REPOSITORY_TOKENS

_EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
# The inputs of a tool call that say where it looks or what it runs.
_WHERE_KEYS = ("file_path", "path", "command", "pattern", "glob", "notebook_path")

# What a lean turn goes without (agents/lean.py): skills, sub-agents, the to-do list in both its forms, and
# fetching a page. A bare tool name in --disallowedTools removes the tool from the model's context (the CLI
# reference, https://code.claude.com/docs/en/cli-reference, read 2026-12-09; the flag is in `claude --help`
# of 2.1.325, the names are from https://code.claude.com/docs/en/tools-reference and not from the help).
LEAN_TOOLS = ("Skill", "Agent", "TodoWrite", "TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "WebFetch")
# `claude --help` (2.1.325): "Only use MCP servers from --mcp-config, ignoring all other MCP configurations".
# Contexer passes no --mcp-config, so a lean turn has no MCP server. One switch for all of them: it cannot
# keep some by name.
NO_MCP_SERVERS = "--strict-mcp-config"
# `claude --help` (2.1.325): "Disable all skills and commands".
NO_SKILLS = "--disable-slash-commands"


class ClaudeCodeAgent(CodingAgentAdapter):
    name = "claude-code"
    key_of = "anthropic"
    sets_model = True  # --model

    def __init__(
        self,
        executable: str = "claude",
        model: str | None = None,
        allowed_tools: tuple[str, ...] = DEFAULT_ALLOWED_TOOLS,
        denied_tools: tuple[str, ...] = DENIED_TOOLS,
        extra_args: list[str] | None = None,
    ) -> None:
        self.executable = shutil.which(executable) or executable
        self.model = model
        self.allowed_tools = allowed_tools
        self.denied_tools = denied_tools
        self.extra_args = extra_args or []
        self._totals = SessionTotals()

    def describe(self) -> str:
        return f"claude-code{f' ({self.model})' if self.model else ''}"

    def session_totals(self) -> SessionTotals:
        return self._totals

    def go_lean(self, workdir: Path, keep_mcp: Sequence[str] = (), *, same_as: Lean | None = None) -> Lean:
        """Every later turn is started without LEAN_TOOLS, without skills and, unless one is to be kept, without
        MCP servers. The set is the same for every run, so ``same_as`` adds nothing here."""
        keep = tuple(keep_mcp)
        kept_all = "MCP servers stay on: Claude Code turns them off all at once or not at all, and [agent] keep_mcp names one to keep"
        self.lean = Lean(tools=LEAN_TOOLS, every_mcp_server=not keep, kept_mcp_servers=keep, note=kept_all if keep else "")
        return self.lean

    def argv(self, session_id: str | None, budget_usd: float | None) -> list[str]:
        off = self.lean.tools if self.lean is not None else ()
        args = [
            self.executable,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "acceptEdits",
            "--allowedTools",
            ",".join(tool for tool in self.allowed_tools if tool not in off),
            "--disallowedTools",
            ",".join((*self.denied_tools, *off)),  # Contexer's own denials first, unchanged
        ]
        if self.lean is not None:
            args += [NO_SKILLS, *([NO_MCP_SERVERS] if self.lean.every_mcp_server else [])]
        if self.model:
            args += ["--model", self.model]
        if session_id:
            args += ["--resume", session_id]
        if budget_usd is not None:
            args += ["--max-budget-usd", f"{budget_usd:.2f}"]
        return args + self.extra_args

    async def run_turn(
        self,
        workdir: Path,
        prompt: str,
        *,
        session_id: str | None = None,
        timeout: float = 900.0,
        budget_usd: float | None = None,
        on_progress: ProgressFn | None = None,
        silence_timeout: float = 0.0,
        call_timeout: float = 0.0,
    ) -> AgentTurn:
        # silence_timeout and call_timeout are accepted for the interface and not acted on (see the module's text): only
        # `timeout` ends a turn here.
        try:
            return await asyncio.to_thread(
                self._run_blocking, Path(workdir), prompt, session_id, timeout, budget_usd, on_progress
            )
        except asyncio.CancelledError:
            self.stop()  # Ctrl+C: otherwise the worker thread waits for the agent to finish its turn
            raise

    # -- blocking implementation (runs in a worker thread) ------------------------

    def _run_blocking(
        self,
        workdir: Path,
        prompt: str,
        session_id: str | None,
        timeout: float,
        budget_usd: float | None,
        on_progress: ProgressFn | None,
    ) -> AgentTurn:
        started = time.monotonic()
        try:
            # Claude holds --max-budget-usd against the session's running total, so a resumed turn's cap is what
            # the session spent so far plus what this turn may spend; otherwise it stopped early (COST-9).
            cap = None if budget_usd is None else budget_usd + self._totals.so_far(session_id)
            tree = spawn_tree(self.argv(session_id, cap), workdir, agent_env(self.key_of), stdin=subprocess.PIPE)
        except OSError as exc:
            return AgentTurn(status="failed", session_id=session_id, error=f"could not start claude: {exc}")

        state = _StreamState(session_id=session_id)
        reader = threading.Thread(target=_consume, args=(tree, state, on_progress), daemon=True)
        timed_out = self._drive(tree, prompt, reader, timeout, finished=lambda: state.result is not None)
        turn = state.to_turn(timed_out=timed_out, duration=time.monotonic() - started, returncode=tree.poll())
        # The result's total_cost_usd is the session's so far: the turn is charged what it added (COST-9).
        cost = self._totals.turn_cost(session_id, turn.session_id, turn.cost_usd)
        return turn.model_copy(update={"cost_usd": cost})


class _StreamState:
    def __init__(self, session_id: str | None) -> None:
        self.session_id = session_id
        self.result: dict[str, Any] | None = None
        self.tool_calls = 0
        self.files: list[str] = []
        self.last_text = ""
        self.noise: list[str] = []
        # Tool calls whose result has not come back, by id.
        self.running: set[str] = set()
        # Tokens by the model's message. A message can arrive as one event per block, each with the same usage.
        self._usage: dict[str, TokenCounts] = {}

    @property
    def usage(self) -> TokenCounts | None:
        """The turn's tokens so far by what they are paid as, as the stream has said them; None before it said any.

        A message of the model is one model call, so the messages counted are the calls."""
        if not self._usage:
            return None
        used = TokenCounts(calls=0)
        for message in self._usage.values():
            used = used.plus(message)
        return used

    @property
    def tokens(self) -> int | None:
        """Every token of the turn so far; None before the stream said any."""
        used = self.usage
        return None if used is None else used.total

    def count_tokens(self, message: dict[str, Any]) -> bool:
        """Count ``message``'s usage once; whether the total changed."""
        used = _counts(message.get("usage"))
        key = str(message.get("id") or f"#{len(self._usage)}")
        if used is None or self._usage.get(key) == used:
            return False
        self._usage[key] = used
        return True

    def to_turn(self, *, timed_out: bool, duration: float, returncode: int | None) -> AgentTurn:
        r = self.result or {}
        denials = [_denial_text(d) for d in r.get("permission_denials") or []]
        # The result counts the whole turn; without one, what the messages said on their way. The model calls
        # are the messages the stream had either way: the result does not count them.
        whole = _counts(r.get("usage"), calls=len(self._usage) or None)
        usage = whole if whole is not None and whole.total else self.usage
        base: dict[str, Any] = dict(
            session_id=r.get("session_id") or self.session_id,
            summary=str(r.get("result") or self.last_text)[:4000],
            cost_usd=_float(r.get("total_cost_usd")),
            duration_seconds=duration,
            num_turns=r.get("num_turns"),
            tool_calls=self.tool_calls,
            tokens=None if usage is None else usage.total,
            usage=usage,
            # A message of the model is one call: the largest of them, by what it was sent.
            largest_call=max((used.sent for used in self._usage.values()), default=None),
            files_touched=sorted(dict.fromkeys(self.files)),
            permission_denials=denials,
        )
        if timed_out:
            return AgentTurn(status="timeout", error="the agent turn timed out", **base)
        if not r:
            detail = "; ".join(self.noise[-5:]) or f"exit code {returncode}"
            return AgentTurn(status="failed", error=f"no result from claude ({detail})", **base)
        subtype = str(r.get("subtype") or "")
        if "budget" in subtype:
            return AgentTurn(status="budget_exceeded", error=subtype, **base)
        if r.get("is_error") or subtype.startswith("error"):
            reason = r.get("terminal_reason") or subtype or "error"
            return AgentTurn(status="failed", error=f"{reason}: {str(r.get('result') or '')[:300]}", **base)
        return AgentTurn(status="completed", **base)


def _consume(tree: ProcessTree, state: _StreamState, on_progress: ProgressFn | None) -> None:
    stdout = tree.proc.stdout
    assert stdout is not None
    for raw in iter(stdout.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            state.noise.append(line[:200])
            continue
        _handle_event(event, state, on_progress)


def _handle_event(event: dict[str, Any], state: _StreamState, on_progress: ProgressFn | None) -> None:
    """One line of the stream: kept in ``state``, and passed on as progress.

    The stream has whole messages, not the model's words as they come, so between a tool's result and
    the next message nothing arrives however hard the model works. A tool call is known to be running
    from its ``tool_use`` to its ``tool_result``.
    """
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        state.session_id = event.get("session_id") or state.session_id
        if state.session_id:
            # The first line of the stream. Said now: a turn that is cut off has no `result` to say it (issue 238).
            tell(on_progress, Progress("session", session_id=str(state.session_id)))
    elif kind == "assistant":
        message = event.get("message") or {}
        for block in message.get("content") or []:
            if block.get("type") == "tool_use":
                state.tool_calls += 1
                name = str(block.get("name") or "tool")
                params = block.get("input") or {}
                target = params.get("file_path") or params.get("path") or params.get("command") or params.get("pattern")
                if name in _EDIT_TOOLS and params.get("file_path"):
                    state.files.append(str(params["file_path"]))
                call_id = str(block.get("id") or "")
                if call_id:
                    state.running.add(call_id)
                line = f"{name} {str(target)[:400]}" if target else name
                edited = len(set(state.files)) or None
                # Where the call looks, whole: never what a file is given to hold (a .gitignore may name the folder).
                records = names_records(*(str(params[key]) for key in _WHERE_KEYS if params.get(key)))
                call = Progress("tool", line, tool=name, target=str(target or "")[:400], running=bool(call_id), files=edited, records=records)
                tell(on_progress, call)
            elif block.get("type") == "text" and block.get("text"):
                state.last_text = str(block["text"])
                tell(on_progress, Progress("message", state.last_text))
        if state.count_tokens(message):
            tell(on_progress, Progress("usage", tokens=state.tokens, usage=state.usage))
    elif kind == "user":
        content = (event.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []  # a line of text is a string, not blocks
        back = {str(b.get("tool_use_id")) for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"}
        if state.running & back:
            state.running -= back
            if not state.running:
                tell(on_progress, Progress("idle"))
    elif kind == "result":
        state.result = event
        state.session_id = event.get("session_id") or state.session_id


def _counts(usage: Any, calls: int | None = 1) -> TokenCounts | None:
    """A ``usage`` object by what its tokens are paid as; None when it has none of the four counts.

    Anthropic's ``input_tokens`` leaves the cache out: what was read from it and what was written to it
    stand beside it, so the four are apart as they come and add up to every token. ``calls``: the model
    calls the usage is of (a message's usage is of one).
    """
    if not isinstance(usage, dict):
        return None
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
    said = [usage.get(key) for key in keys]
    if not any(isinstance(count, (int, float)) for count in said):
        return None
    fresh, read, written, out = (int(count) if isinstance(count, (int, float)) else 0 for count in said)
    return TokenCounts(input=fresh, cache_read=read, cache_write=written, output=out, calls=calls)


def agent_env(provider: str | None = None, also: Collection[str] = ()) -> dict[str, str]:
    """The environment for a spawned agent: the user's, minus a parent agent session's plumbing, repository tokens, and
    of a project's .env the addresses and the keys that are the app's.

    An agent keeps credentials in files of its own and chooses what it sends. Contexer can answer for the key of the
    same .env and not for those, so an address that is not the person's choice goes to no agent. And a key of the app
    would win over ``.env.local`` in every command the agent types (``config/project.py: for_a_coding_agent``, #448).
    ``provider``: whose model the agent uses, and so whose key it needs. ``also``: names its own configuration refers to.
    """
    from contexer.config.project import FROM_A_FILE, addresses_from_files, for_a_coding_agent, from_a_file, marked

    addresses = addresses_from_files()
    of_a_file = {name for name in os.environ if from_a_file(name)}
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in _PARENT_SESSION_VARS
        and k not in _REPOSITORY_TOKENS
        and k not in addresses
        and not k.startswith(_PARENT_SESSION_PREFIXES)
        and (k not in of_a_file or for_a_coding_agent(k, provider, also))
    }
    env.pop(FROM_A_FILE, None)
    if passed_on := sorted(of_a_file & env.keys()):
        env[FROM_A_FILE] = ",".join(map(marked, passed_on))
    env.setdefault("CI", "1")
    return env


def _denial_text(denial: Any) -> str:
    if isinstance(denial, dict):
        tool = denial.get("tool_name") or denial.get("tool") or "tool"
        params = denial.get("tool_input") or {}
        target = params.get("file_path") or params.get("command") or ""
        return f"{tool} {target}".strip()
    return str(denial)


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
