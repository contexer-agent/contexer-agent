"""Drive OpenCode through its HTTP server.

If no server answers at the configured URL, the adapter starts
``opencode serve`` itself (in its own process tree) and stops it on
``close()``. Models are named ``provider/model``. Which one a run uses when
none is named, and when it is refused instead, is in ``agents/opencode_model.py``.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import socket
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from contexer.addresses import without_credentials
from contexer.agents.base import AgentTurn, CodingAgentAdapter, Progress, ProgressFn, TokenCounts, span, tell
from contexer.agents.claude_code import agent_env
from contexer.agents.lean import Lean, nothing_off
from contexer.agents.opencode_lean import LEAN_TOOLS, asked_for, lean_config, mcp_server_names
from contexer.agents.records import RECORD_PATHS, names_records
from contexer.checkpoint.shadow import SECRET_FILES
from contexer.opencode.adapter import OpenCodeAdapter
from contexer.opencode.models import ExecutionStatus, OpenCodeExecutionResult, OpenCodePart, OpenCodePermission
from contexer.procutil import ProcessTree, spawn_tree

if TYPE_CHECKING:
    from contexer.config.project import CompilerSettings


class OpenCodeAgent(CodingAgentAdapter):
    name = "opencode"
    sets_model = True  # provider/model, on every message
    # The turn's result (opencode/adapter.py) carries no cost, so a turn's cost is recorded as unknown.
    reports_cost = False

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        start_server: bool = True,
        *,
        compiler: CompilerSettings | None = None,
    ) -> None:
        from contexer.agents.opencode_model import choose_opencode_model
        from contexer.config.settings import load_config

        config = load_config()
        # The model that was named, else Contexer's own (``compiler``: the project's [compiler]). With
        # neither this raises NoCodingModel: OpenCode's own free models answer nothing to a program,
        # so there is no default to fall back to, and the command says what to set instead.
        chosen = choose_opencode_model(model, config, compiler)
        self.provider, self.model_id = chosen.provider, chosen.model_id
        # Where the model came from; the run's header and `contexer doctor` say it (run_resources.model_origin).
        self.model_source = chosen.source
        # Never None here: OpenCode is always sent a model.
        self.model = chosen.name
        self.base_url = (base_url or config.opencode_server_url).rstrip("/")
        # Nobody named a server, so the run has its own, on a port of its own (REL-12). The default
        # port was shared: a second run borrowed the first run's server, which had been started in
        # another project, and lost it when the first run ended.
        self._own_server = start_server and base_url is None and not os.environ.get("OPENCODE_SERVER_URL", "").strip()
        self.start_server = start_server
        self._server: ProcessTree | None = None
        self._adapter: OpenCodeAdapter | None = None

    def describe(self) -> str:
        return f"opencode ({self.provider}/{self.model_id})"

    def go_lean(self, workdir: Path, keep_mcp: Sequence[str] = (), *, same_as: Lean | None = None) -> Lean:
        """The server this run starts goes without LEAN_TOOLS and without the person's MCP servers, except
        ``keep_mcp`` (agents/opencode_lean.py). Decided here, once: a server started again gets the same set."""
        keep = tuple(keep_mcp)
        if not self._own_server and _healthy(self.base_url):
            # Its configuration was read when the person started it; nothing Contexer writes reaches it.
            self.lean = nothing_off(self.name, keep, "the OpenCode server this run uses was not started by Contexer")
            return self.lean
        note = ""
        if same_as is not None:
            servers: tuple[str, ...] = same_as.mcp_servers
        else:
            exe = shutil.which("opencode")
            listed = mcp_server_names(exe, Path(workdir), agent_env()) if exe else None
            servers = tuple(name for name in listed or () if name not in keep)
            if listed is None:
                note = "MCP servers stay on: they could not be listed (`opencode debug config` did not answer)"
        self.lean = Lean(tools=LEAN_TOOLS, mcp_servers=servers, kept_mcp_servers=keep, note=note)
        return self.lean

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
        started = time.monotonic()
        tools = _ToolWatch(Path(workdir))
        tools.off = frozenset(self.lean.tools) if self.lean is not None else frozenset()
        tools.call_limit = call_timeout
        result: OpenCodeExecutionResult | None = None
        quiet, left = 0.0, timeout
        try:
            adapter = self._ensure_server(Path(workdir))
            if session_id is None:
                session = await adapter.create_session(title="Contexer run", directory=str(Path(workdir).resolve()))
                session_id = session.id
            else:
                await tools.poll(adapter, session_id, None, count=False)  # earlier turns' calls are not this turn's
            # The session exists on the server before the prompt is sent, and outlives this process (issue 238).
            tell(on_progress, Progress("session", session_id=session_id))
            tell(on_progress, Progress("note", f"OpenCode session {session_id} working"))
            ask, asked, written = prompt, 0, 0
            while True:
                result, quiet = await self._answer(adapter, tools, session_id, ask, left, on_progress, silence_timeout)
                going_round = result is None and tools.going_round
                if result is None and not going_round:
                    break
                if going_round:  # OpenCode calls the model again by itself, and would until the turn's limit
                    await _stop(adapter, session_id)
                await tools.poll(adapter, session_id, on_progress)  # the calls made since the last poll
                if result is not None and not (tools.cut_off and result.status is ExecutionStatus.COMPLETED):
                    break
                # An answer was cut off, and what it had not finished writing is not saved (#425).
                left = timeout - (time.monotonic() - started)
                if left <= 0 or asked >= _MOST_CUTS or (asked and len(tools.written) == written):
                    # No time, or asked before with nothing written since: asking again gives the same.
                    again = " again after it was asked for smaller pieces" if asked else ""
                    return AgentTurn(
                        status="failed",
                        session_id=session_id,
                        error=f"{_at_the_limit(f'{self.provider}/{self.model_id}', tools.cut_at)}{again}. {_NOT_SAVED} {_RAISE_IT}",
                        stopped_early=f"its model's answer was cut off at the output limit{again}",
                        duration_seconds=time.monotonic() - started,
                        tool_calls=tools.count,
                        usage=tools.usage,
                        largest_call=tools.largest,
                        files_touched=sorted(tools.edited),
                    )
                tools.cuts_were_answered()
                ask, asked, written = _GO_ON_SMALLER, asked + 1, len(tools.written)
                tell(on_progress, Progress("notice", f"{_at_the_limit('The model', tools.cut_at)}: asked to go on in smaller pieces"))
            if result is None:
                # The model never answered, or stopped answering. Waiting out `timeout` would say no more.
                if tools.overrun is not None:
                    await self._note_command()
                await _stop(adapter, session_id)
                if tools.overrun is not None:
                    goes_on = "" if await self._end_server() else _MAY_GO_ON
                    return AgentTurn(
                        status="failed",
                        session_id=session_id,
                        error=f"OpenCode's {tools.overrun.said()}, so the turn was stopped{goes_on}.",
                        stopped_early=f"its {tools.overrun.said()}{goes_on}",
                        stopped_command=tools.overrun.command,
                        duration_seconds=time.monotonic() - started,
                        tool_calls=tools.count,
                        usage=tools.usage,
                        largest_call=tools.largest,
                        files_touched=sorted(tools.edited),
                    )
                return AgentTurn(
                    status="failed",
                    session_id=session_id,
                    error=_stopped_silent(f"{self.provider}/{self.model_id}", quiet, tools.error, tools.waiting),
                    stopped_early=(
                        "it was waiting for a permission nobody could give" if tools.waiting
                        else f"its model sent nothing for {span(quiet)}"
                    ),  # fmt: skip
                    duration_seconds=time.monotonic() - started,
                    tool_calls=tools.count,
                    usage=tools.usage,
                    largest_call=tools.largest,
                    files_touched=sorted(tools.edited),
                )
        except asyncio.CancelledError:
            # Ctrl+C: the server would carry on with the turn, editing files after Contexer stopped.
            if session_id is not None and self._adapter is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._adapter.abort(session_id)), 5)
                except Exception:
                    pass
            raise
        except Exception as exc:
            return AgentTurn(
                status="failed",
                session_id=session_id,
                error=f"OpenCode unavailable: {exc}",
                duration_seconds=time.monotonic() - started,
                tool_calls=tools.count,
                usage=tools.usage,
                largest_call=tools.largest,
            )
        status = {
            ExecutionStatus.COMPLETED: "completed",
            ExecutionStatus.ABORTED: "cancelled",
        }.get(result.status, "failed")
        timed_out = bool(result.error and "timed out" in result.error)
        error = result.error
        if timed_out:
            if asked:  # the limit of the whole turn, not of what was left of it
                error = f"Execution timed out after {timeout:.1f} seconds."
            if tools.in_call:
                await self._note_command()
            await _stop(adapter, session_id)
            if tools.in_call:  # the turn's limit came first: what the command started must not go on either
                await self._end_server()
            if tools.waiting:  # not a bare timeout when the server was waiting, or said why nothing came
                error = f"{error} {_WAITED}: {tools.waiting}."
            elif tools.error:
                error = f"{error} OpenCode reported: {tools.error}."
            if tools.cuts:
                error = f"{error} {_at_the_limit('The model', tools.cut_at)} in {len(tools.cuts)} of its answers."
        return AgentTurn(
            status="timeout" if timed_out else status,  # type: ignore[arg-type]
            session_id=session_id,
            summary=result.response_text[:4000],
            error=error,
            duration_seconds=time.monotonic() - started,
            tool_calls=tools.count,
            usage=tools.usage,
            largest_call=tools.largest,
            files_touched=[d.file for d in result.diff],
        )

    async def _answer(
        self,
        adapter: OpenCodeAdapter,
        tools: _ToolWatch,
        session_id: str,
        prompt: str,
        timeout: float,
        on_progress: ProgressFn | None,
        silence: float,
    ) -> tuple[OpenCodeExecutionResult | None, float]:
        """Send ``prompt`` and wait for the answer: (the result, 0), or (None, the seconds of silence) when the watcher
        ended it.

        The message endpoint answers only when the turn ends; what the session gains is reported as it happens. The
        watcher ends on its own only when the session has gained nothing for ``silence`` seconds, when a command
        runs well past its own limit (``tools.overrun``), or when the model is cut off in call after call
        (``tools.going_round``).
        """
        tools.heard = time.monotonic()
        send = asyncio.ensure_future(adapter.send_prompt(session_id=session_id, prompt=prompt, wait=True, timeout=timeout))
        watcher = asyncio.create_task(tools.follow(adapter, session_id, on_progress, silence))
        try:
            await asyncio.wait({send, watcher}, return_when=asyncio.FIRST_COMPLETED)
            if send.done() or watcher.exception() is not None:
                return await send, 0.0  # the answer is what counts, also when it came with the silence
            quiet = watcher.result()
        finally:
            watcher.cancel()
            send.cancel()
        await asyncio.wait({send}, timeout=5)  # the request is given up before the server is told
        return None, quiet

    def close(self) -> None:
        if self._server is not None:
            self._server.kill()
            self._server = None

    async def _note_command(self) -> None:
        """Before the server is told to stop a command: which process groups are its commands (procutil.py)."""
        if self._server is not None:
            await asyncio.to_thread(self._server.note_detached)

    async def _end_server(self) -> bool:
        """End the server this adapter started and every process under it, a command it is running included.
        False when there is none: the person started the server.

        The server is told to stop the turn first (``_stop``), which records the call as aborted. That is not
        relied on to end the command: OpenCode's own timeout should have ended this one, and had not. The next turn
        starts a server again and continues the session, which OpenCode keeps on disk. A server the person
        started is theirs and is left alone.
        """
        server = self._server
        if server is None:
            return False
        self._adapter = None
        await asyncio.to_thread(server.kill, 5)  # still `_server` meanwhile, so that close() can end it too
        self._server = None
        return True

    def _ensure_server(self, workdir: Path) -> OpenCodeAdapter:
        if self._adapter is not None and (self._server is None or self._server.poll() is None):
            return self._adapter
        if self._own_server:
            self.base_url = f"http://127.0.0.1:{_free_port()}"
        if self._own_server or not _healthy(self.base_url):
            if not self.start_server:
                raise RuntimeError(f"no OpenCode server at {without_credentials(self.base_url)}")
            exe = shutil.which("opencode")
            if exe is None:
                raise RuntimeError("the opencode CLI is not installed")
            port = self.base_url.rsplit(":", 1)[-1]
            self._server = spawn_tree([exe, "serve", "--port", port], workdir, opencode_env(self.model, self.lean))
            self._server.ends_detached = True  # it starts a command in a process group of its own (1.4.3, tool/bash.ts)
            deadline = time.monotonic() + 60
            while not _healthy(self.base_url):
                if self._server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("opencode serve did not become healthy")
                time.sleep(0.5)
        self._adapter = OpenCodeAdapter(base_url=self.base_url, model_provider=self.provider, model_id=self.model_id)
        return self._adapter


# Edits OpenCode is told to refuse: the approved contract, the intent and the run evidence live there.
# The rule is the first layer. A shell command can still write there, and the tamper guard catches that.
PROTECTED_EDIT_PATTERNS = (".contexer/**", "**/.contexer/**")

# The project's secret files, refused to OpenCode's `read` tool and to its shell. Seen in a field test: the coding
# agent ran `cat .env`, then signed in to the app with the test account it found there.
# OpenCode's `permission` config (https://opencode.ai/docs/permissions; the page as of 1.4.3, the version this was
# written against: https://github.com/anomalyco/opencode/blob/v1.4.3/packages/web/src/content/docs/permissions.mdx):
# `read` matches the file's path, `bash` matches each parsed command, `*` is any run of characters, and the last
# rule that matches wins. That page says OpenCode itself denies `*.env` and `*.env.*` to `read` (its code asks:
# see ENV_READ_RULES); it has no rule for .dev.vars, and none for the shell.
SECRET_READ_PATTERNS = tuple(f"*{name}" for name in SECRET_FILES)
# The file as an argument of a command: `cat .env`, `grep KEY apps/web/.env -n`. The space before the name is what
# keeps `grep -rn process.env src` allowed. A deny-list of command text is a first layer and no more: a script
# that opens the file, a quoted name or a pattern (`cat .e*`) is not matched.
SECRET_SHELL_PATTERNS = tuple(
    pattern for name in SECRET_FILES for pattern in (f"* {name}", f"* {name} *", f"* */{name}", f"* */{name} *")
)


# Contexer's own records (agents/records.py), refused to OpenCode (#301). What each permission is matched against
# is the same page as above and, for the absolute paths, the tools themselves (1.4.3: tool/read.ts, tool/ls.ts,
# tool/glob.ts, tool/bash.ts; util/wildcard.ts turns a backslash into a slash before it matches):
# * `read`: the file's absolute path, and a folder's when the tool is given one. `list`: the folder's absolute path.
# * `glob`: the glob pattern as the model wrote it (`.contexer/runs/**/*.jsonl`).
# * `bash`: the text of each parsed command, so `cat .contexer/runs/x/trace.jsonl` and `ls .contexer/runs`.
# What is left: `grep` is matched by its regular expression and not by the folder it searches, so the grep
# tool pointed at the folder is not refused; nor is a command that names no such path (`cd .contexer && ls
# runs`, a script that opens the file). Those are for the count the run keeps (graph/turn_events.py).
RECORD_PATTERNS = tuple(f"*{path}*" for path in RECORD_PATHS)
RECORD_TOOLS = ("list", "glob")


def _with_denials(current: object, denied: tuple[str, ...], default: str | None = None) -> dict[str, str]:
    """A permission's rules with ``denied`` refused. The denials go last, because the last rule that matches wins.

    ``current`` is what the person's own configuration holds for it: one word for everything, rules by pattern,
    or nothing. ``default`` is the rule for everything else when they gave none; with None there is no such
    rule, and theirs (or OpenCode's own) stands.
    """
    rules: dict[str, str] = {}
    if isinstance(current, str):
        rules["*"] = current
    elif isinstance(current, dict):
        rules = {str(k): str(v) for k, v in current.items()}
    if default is not None and "*" not in rules:
        rules = {"*": default, **rules}
    for pattern in denied:
        rules.pop(pattern, None)
        rules[pattern] = "deny"
    return rules


# What OpenCode asks a person about unless a rule says otherwise: a path outside the project, and the same
# call three times (1.4.3, agent/agent.ts: `doom_loop: "ask"`, `external_directory: {"*": "ask"}` for every
# agent). Nobody is there to answer during a run, and the server waits for the answer for as long as the
# turn lasts. Seen on 2026-12-05: a `glob` from the root of the drive held a turn until its time limit.
ASKED_BY_DEFAULT = ("external_directory", "doom_loop")
# The same file has `read` ask for `*.env` and `*.env.*` and allow `*.env.example` (the documentation page
# says they are denied). The names in SECRET_FILES are refused by name; these refuse the other env files.
ENV_READ_RULES = {"*.env.*": "deny", "*.env.example": "allow"}
# The tool with which the model asks the person a question. `opencode serve` offers it (tool/registry.ts),
# its answer too would never come, and no rule of the person's can change that.
ASKS_A_PERSON = "question"


def _unasked(rules: Any) -> Any:
    """Rules as a run can use them: every ``ask`` is a ``deny``, because nobody can answer.

    A permission's value is one word or rules by pattern, and the whole ``permission`` block is a map of
    those: this takes any of the three.
    """
    if isinstance(rules, str):
        return "deny" if rules == "ask" else rules
    if isinstance(rules, dict):
        return {str(key): _unasked(value) for key, value in rules.items()}
    return rules


def _for_a_run(given: Any) -> dict[str, Any]:
    """The ``permission`` block the server is started with, from the one the person passed (or nothing).

    What they allow or deny stays. What would be asked is refused: an ``ask`` of theirs, and OpenCode's own
    defaults that ask, unless a rule of theirs already decides the same thing. Their rules come first and
    Contexer's denials last, because the last rule that matches wins.
    """
    if isinstance(given, str):
        given = {"*": given}  # one word for every permission is OpenCode's short form of a rule for "*"
    permission: dict[str, Any] = _unasked(given) if isinstance(given, dict) else {}
    decided = "*" in permission  # they have a rule for every permission: none of OpenCode's defaults is left
    permission["edit"] = _with_denials(permission.get("edit"), PROTECTED_EDIT_PATTERNS, default="allow")
    read = permission.get("read")
    theirs = read if isinstance(read, dict) else {}
    if not decided and not isinstance(read, str) and "*" not in theirs:
        read = {**ENV_READ_RULES, **theirs}  # theirs after, so a file they allow by name stays allowed
    permission["read"] = _with_denials(read, SECRET_READ_PATTERNS)
    permission["read"] = _with_denials(permission["read"], RECORD_PATTERNS)
    permission["bash"] = _with_denials(permission.get("bash"), (*SECRET_SHELL_PATTERNS, *RECORD_PATTERNS))
    for name in RECORD_TOOLS:
        permission[name] = _with_denials(permission.get(name), RECORD_PATTERNS)
    for name in ASKED_BY_DEFAULT:
        rules = permission.get(name)
        if decided or isinstance(rules, str):
            continue
        if not isinstance(rules, dict):
            permission[name] = "deny"
        elif "*" not in rules:  # their folders stay allowed; every other path is refused, not asked about
            permission[name] = {"*": "deny", **rules}
    permission.pop(ASKS_A_PERSON, None)
    permission[ASKS_A_PERSON] = "deny"
    return permission


def opencode_env(model: str | None = None, lean: Lean | None = None) -> dict[str, str]:
    """The environment for `opencode serve`: the agent environment, plus rules that deny edits under .contexer/,
    reading the project's secret files and reading Contexer's own records (.contexer/runs, .contexer/shadow.git),
    and that refuse whatever OpenCode would ask a person.
    ``model`` is the ``provider/model`` the turns will ask for: an Azure deployment is described to OpenCode
    here (:func:`_azure_provider`). ``lean`` names the tools and MCP servers the server goes without
    (agents/opencode_lean.py); the rules above are the same with it and without."""
    env = agent_env()
    raw = env.get("OPENCODE_CONFIG_CONTENT", "").strip()
    try:
        config = json.loads(raw) if raw else {}
    except ValueError:
        return env  # not ours to repair; OpenCode reports it
    if not isinstance(config, dict):
        return env
    config["permission"] = _for_a_run(config.get("permission"))
    agents = config.get("agent")
    if isinstance(agents, dict):  # an agent's own rules win over the ones above, so an ask there is turned too
        config["agent"] = {
            name: {**agent, "permission": _unasked(agent["permission"])} if isinstance(agent, dict) and "permission" in agent else agent
            for name, agent in agents.items()
        }
    # No language servers, unless the person asked for them. Seen in a live run: after its first edit
    # OpenCode waited 45 seconds for a TypeScript server, then began downloading and building an ESLint
    # server and never came back, so a one-line change took the whole turn. The work is proven in a
    # browser; the editor's diagnostics are not needed for that.
    config.setdefault("lsp", False)
    lean_config(config, lean)
    azure = _azure_provider(model, os.environ)  # with an address of a .env too, which `env` does not hold
    providers = config.get("provider")
    providers = dict(providers) if isinstance(providers, dict) else {}
    if azure and "azure" not in providers:  # a person who configured it themselves keeps what they wrote
        config["provider"] = {**providers, "azure": azure}
    env.setdefault("OPENCODE_DISABLE_LSP_DOWNLOAD", "true")
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    return env


def _azure_provider(model: str | None, env: Mapping[str, str]) -> dict[str, Any] | None:
    """OpenCode's `azure` provider for the deployment in ``model`` (``azure/<deployment>``), or None.

    OpenCode knows the provider and not the resource: it needs the address and, for a deployment whose
    name is not a model it lists, the name. The address is the one Contexer itself calls, without `/v1`
    (tried on OpenCode 1.4.3). The key is named, not copied: OpenCode reads `AZURE_OPENAI_API_KEY` from
    its own environment. The name has to be there: the address can be one from a project's .env, and
    without a name OpenCode chooses the credential itself.

    OpenCode calls an azure model through the Responses API. A DeepSeek deployment stops at 4,096 output tokens there,
    whatever limit is asked for, and the file it was writing is lost (#425): it is called through the chat API, whose
    address ends in `/v1`. The provider's own switch for that (`useCompletionUrls`) does nothing in 1.4.3.
    """
    from contexer.llm.catalog import normalize_endpoint

    provider, _, deployment = (model or "").partition("/")
    if provider != "azure" or not deployment or not env.get("AZURE_OPENAI_API_KEY", "").strip():
        return None
    saved = env.get("CONTEXER_LLM_BASE_URL", "") if env.get("CONTEXER_LLM_PROVIDER", "").lower() == "azure" else ""
    endpoint = normalize_endpoint(saved.strip() or env.get("AZURE_OPENAI_ENDPOINT", "").strip())
    if not endpoint.lower().endswith("/openai/v1"):
        return None
    chat = deployment.lower().startswith("deepseek")
    return {
        "options": {"baseURL": endpoint if chat else endpoint[: -len("/v1")], "apiKey": "{env:AZURE_OPENAI_API_KEY}"},
        "models": {deployment: {"provider": {"npm": "@ai-sdk/openai-compatible"}} if chat else {}},
    }


_TARGET_KEYS = ("filePath", "path", "command", "pattern", "url")
# The inputs that say where a call looks or what it runs: never what a file is given to hold.
_WHERE_KEYS = ("filePath", "path", "command", "pattern")


# OpenCode's tools that write a file.
_EDIT_TOOLS = {"edit", "write", "multiedit", "patch", "apply_patch"}
# The files an `apply_patch` call names in its text: "*** Update File: src/app.js".
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.MULTILINE)


# OpenCode's tool that runs a command. Its input, stored with the call and so in every look at the session, holds
# `command` and, when the model gave one, `timeout` in milliseconds (1.4.3, tool/bash.ts; read back from the stored
# session of the run in #324: `"timeout": 60000` on a call that ran 700 s).
_COMMAND_TOOL = "bash"
# Seconds a command may run past the timeout it asked for before the turn is ended. OpenCode ends a command at its
# timeout itself, and that takes a moment; this is for when it did not work. Ending a turn costs more than a minute.
CALL_GRACE = 60.0
# The most one look at the session may add to the time a command has run. Looks are two seconds apart and a slow
# one takes a few more; a longer gap is a machine that slept, or a server that did not answer, and is not counted.
_LOOK_CAP = 10.0
# How often a session is asked to go on after an answer that was cut off at the model's output limit (#425). After the
# first time only when a file was written, or a command run, since the last cut.
_MOST_CUTS = 3
# So many cut answers in a row, with nothing written or run in between, and the session is stopped and asked. OpenCode
# ends the turn on a cut answer only when the provider sent no part of the call it was cut in; otherwise the call
# counts as failed and it calls the model again by itself, for as long as that goes on (1.4.3).
_CUTS_IN_A_ROW = 2
_NOT_SAVED = "What it had not finished writing is not saved."
_GO_ON_SMALLER = (
    "Your last answer was cut off at your output limit. What it had not finished writing is not saved. "
    "Go on with the work in smaller pieces: no more than about 100 lines in one call. Write the first part of a long file, "
    "then add the rest with further edits, or split it into several files. Do not repeat what is already written."
)
_RAISE_IT = "Raise the model's output limit in OpenCode (docs/usage.md says where), or try another model with --model."


def _at_the_limit(who: str, tokens: int) -> str:
    """``tokens`` is what the answer held when it was cut, 0 when the server did not say."""
    return f"{who} was cut off at its output limit" + (f" ({tokens:,} tokens)" if tokens else "")


# Said when the command was not ended with the turn: the server is not Contexer's to end.
_MAY_GO_ON = "; the OpenCode server was not started by Contexer, so the command may still be running"


@dataclass(frozen=True)
class _Overrun:
    """A command that ran well past its limit. ``limit`` is the timeout it ``asked`` for, else the project's."""

    command: str
    ran: float
    limit: float
    asked: bool

    def said(self) -> str:
        past = f"the {span(self.limit)} it asked for" if self.asked else f"the {span(self.limit)} a command may take ([agent] call_timeout)"
        return f"command was still running after {span(self.ran)}, past {past}"


def _asked_seconds(given: dict[str, Any]) -> float | None:
    """The timeout a command named, in seconds; None when it named none that can be used (a model writes the value)."""
    asked = given.get("timeout")
    if isinstance(asked, bool) or not isinstance(asked, (int, float)):
        return None
    return asked / 1000 if math.isfinite(asked) and asked > 0 else None


class _ToolWatch:
    """Reads the session while a turn runs and passes on what it gained: the tool calls ("edit app.js",
    "bash npm test"), what the agent said, what the model has begun, and the tokens so far.

    The server stores a part when it begins and again when it ends (opencode 1.4.3, session/processor.ts):
    a thought and a message first with no text and no end time, a tool call as ``pending`` while the model
    writes its input, then ``running``, then ``completed`` or ``error``. The words in between are not
    stored, so a part that has begun and not ended is all that says the model is at work.
    """

    # The tools a lean run turned off (agents/opencode_lean.py): a call that asks for one is said.
    off: frozenset[str] = frozenset()

    # Seconds a command may run when it named no timeout ([agent] call_timeout); 0: commands are not timed.
    call_limit: float = 0.0

    def __init__(self, workdir: Path, interval: float = 2.0) -> None:
        self.workdir = workdir.resolve()
        self.interval = interval
        self.count = 0
        # The tokens of this turn's model calls so far, by what they are paid as. None: the server has said none yet.
        self.usage: TokenCounts | None = None
        # The input tokens of the largest of those calls, cached ones included. None: no call has ended yet.
        self.largest: int | None = None
        self._seen: set[str] = set()
        # Parts and messages the session held before this turn: an earlier turn's, never this one's.
        self._earlier: set[str] = set()
        # The files this turn's edit tools were given, as paths in the project.
        self.edited: set[str] = set()
        # The edits and commands of this turn that completed: whether anything was done since an answer was cut off.
        self.written: set[str] = set()
        # The turn's answers that ended at the model's output limit (`finish: "length"`, with no error, 1.4.3), by the
        # id of their message; whether the last answer is one; the output tokens the newest one held (0: not said);
        # and how many came one after the other since the session was last asked for smaller pieces, with nothing
        # written or run in between.
        self.cuts: set[str] = set()
        self.cut_off = False
        self.cut_at = 0
        self._in_a_row = 0
        self._answered: set[str] = set()
        # What the agent has begun and not finished, as it was last passed on; "" when nothing is.
        self._begun = ""
        # When the session last gained anything from the agent (time.monotonic), and what it held then.
        self.heard = time.monotonic()
        self._held: tuple[Any, ...] = ()
        # What the server said went wrong: the error on this turn's message, and the provider's answer
        # while it retries a call. The second is forgotten once the agent is heard from again: a rate
        # limit the model got past is not why a turn ended later.
        self._failed = ""
        self._retrying = ""
        # Permission requests of this turn that were refused (each is said once), and what the server is
        # still waiting to be allowed ("external_directory C:\*"): a refusal that failed, or did not take.
        self._refused: set[str] = set()
        self.waiting = ""
        # The commands that are running: the seconds each has been seen to run, added up look by look (`_LOOK_CAP`),
        # and its input. The part's own start time is not used: OpenCode writes it anew when the call ends (0.012 s
        # stored for a command that took 152), and it is the server's clock. No other tool is here: a sub-agent, a
        # batch or an MCP call has no timeout OpenCode would have ended it at, and is left to the turn's own limit.
        self.running: dict[str, tuple[float, dict[str, Any]]] = {}
        self._looked = time.monotonic()
        # Whether any tool call was running at the last look, a sub-agent's with a command of its own included.
        self.in_call = False
        # The call that ended the turn, once ``follow`` found one.
        self.overrun: _Overrun | None = None

    @property
    def error(self) -> str:
        """What the server last said went wrong, for the error of a turn that ends at a limit; "" when nothing."""
        return self._failed or self._retrying

    @property
    def going_round(self) -> bool:
        """Whether the model is cut off again and again and gets nothing written."""
        return self.overrun is None and self._in_a_row >= _CUTS_IN_A_ROW

    def cuts_were_answered(self) -> None:
        """The session is asked for smaller pieces: the answers cut off until now no longer count towards the next time."""
        self._answered |= self.cuts
        self._in_a_row = 0

    async def follow(
        self, adapter: OpenCodeAdapter, session_id: str, on_progress: ProgressFn | None, silence: float = 0.0
    ) -> float:
        """Look at the session every ``interval`` seconds, until cancelled.

        Returns on its own for a command that runs well past its limit (``overrun`` then holds it, #324), for a
        model that is cut off in call after call (``going_round``, #425), and for a silence, with its length: ``silence`` is set, the session has gained
        nothing from the agent for that long, and nothing the agent began is unfinished. A command that
        runs for ten minutes is a running tool call, and a model that is writing a long file is a tool
        call whose input has begun: neither is silent. A call that waits for a permission nobody can
        give is not at work either: that ends the turn too, with the permission as the reason.
        """
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.poll(adapter, session_id, on_progress)
            except Exception:  # progress is best effort; the turn's own result is what counts
                continue  # and a look that failed says nothing about a silence
            await self._ask_what_is_wrong(adapter, session_id)
            await self._refuse_what_is_asked(adapter, session_id, on_progress)
            quiet = time.monotonic() - self.heard
            self.overrun = self._past_its_limit()
            if self.overrun is not None or self.going_round:
                return quiet
            if silence > 0 and quiet >= silence and (not self._begun or self.waiting):
                return quiet

    def _past_its_limit(self) -> _Overrun | None:
        """The running command that is well past its limit, or None. One held by a permission nobody can give is not
        at work: the silence rule ends that turn, with the permission as the reason."""
        if self.call_limit <= 0 or self.waiting:
            return None
        for ran, given in self.running.values():
            asked = _asked_seconds(given)
            limit, grace = (asked, CALL_GRACE) if asked is not None else (self.call_limit, 0.0)
            if ran >= limit + grace:
                return _Overrun(str(given.get("command") or ""), ran, limit, asked is not None)
        return None

    async def _refuse_what_is_asked(self, adapter: OpenCodeAdapter, session_id: str, on_progress: ProgressFn | None) -> None:
        """Refuse the permission requests the server is waiting on for this session, and say so.

        The server's own rules are the first guard (``opencode_env``): this is for what gets past them, such
        as an ``ask`` in a configuration file of the person's that Contexer never sees. Nobody is there to
        answer, and the server waits for as long as the turn lasts. A call that fails is harmless: the
        request stays, and a turn that ends at a limit names it.
        """
        directory = str(self.workdir)
        try:
            pending = await adapter.pending_permissions(session_id, directory)
        except Exception:  # a server that cannot say: the turn goes on as it did before
            return
        waiting: list[str] = []
        for request in pending:
            try:
                refused = await adapter.refuse_permission(request.id, REFUSAL, directory)
            except Exception:
                refused = False
            if refused and request.id not in self._refused:
                self._refused.add(request.id)
                tell(on_progress, Progress("notice", f"OpenCode asked {_asked(request)}: refused"))
            else:  # the refusal failed, or it was refused at an earlier look and is still there
                waiting.append(f"{request.permission} {', '.join(request.patterns)}".strip())
        self.waiting = "; ".join(waiting)

    async def _ask_what_is_wrong(self, adapter: OpenCodeAdapter, session_id: str) -> None:
        """Keep the provider's answer while the server retries a call (a rate limit, an overload), for the turn's error."""
        try:
            status = await adapter.get_status(session_id)
        except Exception:  # a server that does not say: the reason is a detail of the error, the turn goes on
            return
        if status is not None and status.type == ExecutionStatus.RETRY and status.message:
            said = status.message.strip().rstrip(".")
            self._retrying = f"{said} (retry {status.attempt})" if status.attempt else said

    async def poll(
        self, adapter: OpenCodeAdapter, session_id: str, on_progress: ProgressFn | None, count: bool = True
    ) -> None:
        running = writing_call = writing_message = thinking = False
        now = time.monotonic()
        passed, self._looked = min(now - self._looked, _LOOK_CAP), now
        # The counts after each model call that ended since the last look: each is said, so a call can be told apart.
        after_each: list[TokenCounts] = []
        held: list[Any] = []
        in_a_row = 0
        for message in await adapter.get_messages(session_id):
            if not count:
                self._earlier.add(message.info.id)
            elif message.info.id not in self._earlier and message.info.role == "assistant":
                if message.info.error:
                    self._failed = _error_text(message.info.error) or self._failed
                if any(_did_something(part) for part in message.parts):
                    in_a_row = 0
                self.cut_off = message.info.finish == "length"
                if self.cut_off:
                    self.cuts.add(message.info.id)
                    self.cut_at = _last_output(message.parts)
                    in_a_row += message.info.id not in self._answered
            for index, part in enumerate(message.parts):
                key = part.id or part.callID or f"{message.info.id}:{index}"
                if not count:
                    self._earlier.add(key)
                    continue
                if key in self._earlier or message.info.role != "assistant":
                    continue  # an earlier turn's, or the prompt itself
                status = (part.state or {}).get("status")
                unfinished = bool(part.time and part.time.get("start") and not part.time.get("end"))
                held.append((key, status, len(part.text or ""), unfinished))
                if part.type == "tool":
                    running = running or status == "running"
                    if status == "running" and part.tool == _COMMAND_TOOL:
                        ran = self.running[key][0] + passed if key in self.running else 0.0
                        self.running[key] = (ran, (part.state or {}).get("input") or {})
                    else:
                        self.running.pop(key, None)
                    writing_call = writing_call or status == "pending"
                    if _did_something(part):
                        self.written.add(key)
                    if status in ("running", "completed", "error") and key not in self._seen:
                        self._seen.add(key)
                        self.count += 1
                        tell(on_progress, self._call(part.tool or "tool", (part.state or {}).get("input") or {}, status == "running"))
                        wanted = asked_for(part.tool or "", (part.state or {}).get("input") or {}, self.off)
                        if wanted:  # the server answers such a call itself; this only says that it happened
                            tell(on_progress, Progress("notice", _TURNED_OFF.format(tool=wanted)))
                elif part.type == "reasoning":
                    thinking = thinking or unfinished
                elif part.type == "text":
                    writing_message = writing_message or unfinished
                    if part.text and not unfinished and key not in self._seen:
                        self._seen.add(key)
                        tell(on_progress, Progress("message", part.text))
                elif part.type == "step-finish" and part.tokens and key not in self._seen:
                    self._seen.add(key)
                    step = _step_tokens(part.tokens)
                    self.usage = (self.usage or TokenCounts(calls=0)).plus(step)
                    self.largest = max(self.largest or 0, step.sent)
                    after_each.append(self.usage)
        self.in_call = running
        self._in_a_row = in_a_row
        if tuple(held) != self._held:  # a new part, a call that went on, text that grew, a part that ended
            self._held = tuple(held)
            self.heard = time.monotonic()
            self._retrying = ""
        begun = (
            "tool" if running
            else "Writing a tool call" if writing_call
            else "Writing a message" if writing_message
            else "Thinking" if thinking
            else ""
        )  # fmt: skip
        if begun != self._begun:
            self._begun = begun
            if not begun:
                tell(on_progress, Progress("idle"))
            elif begun != "tool":  # a running call was passed on as the call itself
                tell(on_progress, Progress("busy", begun))
        for so_far in after_each:
            tell(on_progress, Progress("usage", tokens=so_far.total, usage=so_far))

    def _call(self, tool: str, params: dict, running: bool) -> Progress:
        target = next((str(params[k]) for k in _TARGET_KEYS if params.get(k)), "")
        # A patch is one text with its files named inside it (the gpt-5 family edits this way).
        patched = [self._in_project(name) for name in _PATCH_FILE.findall(str(params.get("patchText") or ""))]
        try:
            target = Path(target).resolve().relative_to(self.workdir).as_posix() if target else target
        except (ValueError, OSError):
            pass
        target = (target or (patched[0] if patched else ""))[:100]
        if tool in _EDIT_TOOLS:
            self.edited.update(name[:100] for name in (patched or [target]) if name)
        files = len(self.edited) or None
        # Where the call looks or what it runs, whole: the target above is cut to what a view shows.
        records = names_records(*(str(params[key]) for key in _WHERE_KEYS if params.get(key)))
        return Progress("tool", f"{tool} {target}".strip(), tool=tool, target=target, running=running, files=files, records=records)

    def _in_project(self, name: str) -> str:
        """``name`` as a path inside the project when it is one, as given otherwise."""
        try:
            return (self.workdir / name.strip()).resolve().relative_to(self.workdir).as_posix()
        except (ValueError, OSError):
            return name.strip()


async def _stop(adapter: OpenCodeAdapter, session_id: str) -> None:
    """Tell the server to end the turn. It keeps working after we stop waiting; left alone it would edit
    files while Contexer checks them, or during the next repair turn."""
    try:
        await adapter.abort(session_id)
    except Exception:
        pass


# What the model is told when a permission it needs is refused. With a reason the server gives it to the model and
# the turn goes on; a refusal without one ends the turn (1.4.3, permission/index.ts and session/processor.ts).
REFUSAL = "Nobody is here to answer during this run, so this was refused. Work inside the project folder."
_WAITED = "OpenCode was waiting for a permission nobody could give"
# Said when the model calls a tool a lean run turned off. Nothing is done to the turn: this is the record.
_TURNED_OFF = "OpenCode's model asked for {tool}, which this lean run turned off: the turn goes on without it"


def _asked(request: OpenCodePermission) -> str:
    """What a permission request asks for, as it reads after "OpenCode asked": ``to use C:\\ outside the project``."""
    patterns = ", ".join(request.patterns)
    if request.permission == "external_directory":
        where = request.metadata.get("filepath") or request.metadata.get("parentDir") or patterns
        return f"to use {where} outside the project"
    if request.permission == "doom_loop":
        return f"whether to make the same {request.metadata.get('tool') or 'tool'} call again"
    return f"for permission to use {request.permission}" + (f" ({patterns})" if patterns else "")


def _stopped_silent(model: str, seconds: float, reported: str, waiting: str = "") -> str:
    """Why a turn was ended for silence: who, how long, and what to try.

    ``reported`` is what the server said went wrong. ``waiting`` is a permission it was waiting to be given
    and Contexer could not refuse: then that is the reason, not the model.
    """
    if waiting:
        return f"{_WAITED}: {waiting}, so the turn was stopped after {span(seconds)}."
    said = f"{model} sent nothing for {span(seconds)}, so the turn was stopped."
    if reported:
        return f"{said} OpenCode reported: {reported}. Try another model with --model, or run `contexer setup`."
    return f"{said} The model may be rate-limited or not available: try another with --model, or run `contexer setup`."


def _error_text(error: dict[str, Any]) -> str:
    """A message's error as the server holds it (``{"name", "data": {"message"}}``), in one line; "" for an abort."""
    name = str(error.get("name") or "")
    data = error.get("data")
    detail = str(data.get("message") or "") if isinstance(data, dict) else ""
    if "abort" in name.lower() or "aborted" in detail.lower():
        return ""  # Contexer's own stop, not a reason
    text = f"{name}: {detail}" if name and detail else name or detail
    return " ".join(text.split()).rstrip(".")[:300]


def _step_tokens(tokens: dict[str, Any]) -> TokenCounts:
    """One model call as its ``step-finish`` part counts it. ``input`` leaves the cache out (1.4.3); reasoning is output."""
    cache: dict[str, Any] = tokens["cache"] if isinstance(tokens.get("cache"), dict) else {}
    counts = [tokens.get("input"), tokens.get("output"), tokens.get("reasoning"), cache.get("read"), cache.get("write")]
    fresh, out, thought, read, written = (int(c) if isinstance(c, (int, float)) else 0 for c in counts)
    return TokenCounts(input=fresh, cache_read=read, cache_write=written, output=out + thought, calls=1)


def _did_something(part: OpenCodePart) -> bool:
    """Whether this is an edit or a command that completed."""
    return part.type == "tool" and part.tool in (*_EDIT_TOOLS, _COMMAND_TOOL) and (part.state or {}).get("status") == "completed"


def _last_output(parts: Sequence[OpenCodePart]) -> int:
    """The output tokens of the last model call these parts hold; 0 when they do not say."""
    return next((_step_tokens(part.tokens).output for part in reversed(parts) if part.type == "step-finish" and part.tokens), 0)


def _free_port() -> int:
    """A port nothing listens on now. Another program can take it before the server does; the start then fails and says so."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _healthy(base_url: str) -> bool:
    try:
        return httpx.get(f"{base_url}/global/health", timeout=2.0).status_code == 200
    except httpx.HTTPError:
        return False
