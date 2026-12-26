"""Contexer's own model calls through OpenCode and the providers it is signed in to (#139).

Someone who codes with OpenCode has chosen a model and given OpenCode a login or a key. With the ``opencode``
provider every call Contexer makes (drafting checks, each step of its agents) is one message to a server of
OpenCode's that Contexer starts for itself, ``opencode serve``:

* every tool is refused and none is offered, so the model reads and changes nothing on the machine;
* it starts in an empty folder with the project's settings off, so neither the project's ``AGENTS.md`` nor
  ``~/.claude/CLAUDE.md`` reaches it. What the person wrote for every project (``AGENTS.md`` in OpenCode's own
  settings folder) does: OpenCode has no switch for it;
* the person's MCP servers stay off. Seen live: a first call took 51 s because one was started for it;
* the server answers only to a password made for it, and each conversation is deleted once it is answered.

Contexer reads no credential. OpenCode's list of providers holds the keys: only the names are taken from it.

One server answers every call of the process, so only the first call waits for a start. The tools of Contexer's
agents are described in the message, as for the ``claude`` CLI (``llm/agent_cli.py``). Written against 1.4.3.
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from contexer.llm.agent_cli import (
    DEFAULT_TIMEOUT,
    LIVE,
    SYSTEM,
    CLIReply,
    Login,
    LoginChatModel,
    LoginProvider,
    agent_environment,
    whole,
)
from contexer.llm.base import (
    LLMAuthenticationError,
    LLMError,
    LLMNetworkError,
    LLMRateLimitError,
    sanitize_sensitive_text,
)
from contexer.llm.catalog import opencode_azure
from contexer.procutil import ProcessTree, spawn_tree

PROVIDER_ID = "opencode"
EXECUTABLE = "opencode"
INSTALL_HINT = "OpenCode is not installed (no `opencode` on PATH): npm i -g opencode-ai@1, then `opencode auth login` once."
_LIST_THEM = "`contexer models --provider opencode` lists the ones it is signed in to."
_ONLY_VERSION_1 = "Contexer can use version 1 only: npm i -g opencode-ai@1"

_HOST = "127.0.0.1"
# The agent every message is sent to: ours, so nothing the person wrote for theirs applies to it.
_AGENT = "contexer-model"
_NOTHING = {"*": "deny"}
_NO_TOOLS = {"*": False}
# Seconds a server may take to start. 13 s on the machine this was written on, 37 s while a test suite ran beside it.
START_TIMEOUT = 90.0
# Seconds between two looks at a call that is not answered yet.
LOOK_EVERY = 1.0
# OpenCode tries a refused request again and again, with longer and longer waits and no end. This many are enough.
_MOST_TRIES = 3
# Times the model may be asked for one answer. A second time is a model that called a tool it does not have, was told
# so and may answer now; OpenCode goes on with one that does not. Seen: 98 requests in 15 s.
_MOST_REQUESTS = 3
# Seconds for a question to the server itself, on this machine.
_SHORT = 5.0
# Seconds to try to remove a server's folder: Windows holds it for a moment after the last process that ran in it.
FOLDER_WAIT = 1.0
_REFUSED = re.compile(r"(rate|usage) limit|too many requests|quota|overloaded|\b(429|529)\b", re.IGNORECASE)


def installed() -> str | None:
    """The path of the ``opencode`` command, or None."""
    return shutil.which(EXECUTABLE)


def run_opencode(prompt: str, model: str | None, timeout: float = DEFAULT_TIMEOUT) -> CLIReply:
    """One model call: ``prompt`` to ``model`` (``provider/model``) with every tool off, and its answer. Blocking.

    The start of the server is not part of ``timeout``: it is paid once, by the first call.
    """
    provider, _, name = (model or "").partition("/")
    if not model or not provider or not name:
        raise LLMError(f"'{model or ''}' does not name a model of OpenCode's: write it as provider/model. {_LIST_THEM}")
    call = _Call()
    live = LIVE.get()
    if live is not None:
        live.append(call)
    server = _server_for(model, call)
    if model not in server.models():  # asked first: OpenCode answers a message for a model it does not have with nothing
        raise LLMError(f"OpenCode has no model '{model}'. {_LIST_THEM}")
    message, asked = call.ask(
        server,
        {
            "model": {"providerID": provider, "modelID": name},
            "agent": _AGENT,
            "tools": _NO_TOOLS,
            "parts": [{"type": "text", "text": prompt}],
        },
        timeout,
    )
    return _reply(message, asked, model)


def _reply(message: dict[str, Any], asked: list[dict[str, Any]], model: str) -> CLIReply:
    """``asked``: a model that calls a tool it was not offered is told so and asked again, and that costs too."""
    info = message.get("info") or {}
    if info.get("error"):
        raise _failure(info["error"])
    # Only what the model wrote as text. With no tool on offer a `tool` part is a call OpenCode refused.
    text = "".join(str(part.get("text") or "") for part in message.get("parts") or [] if part.get("type") == "text")
    finish = str(info.get("finish") or "")
    if not text.strip() and finish != "length":  # cut off before its first word is told apart by who called
        raise LLMError(f"OpenCode's model '{model}' answered nothing.")
    used = [one.get("tokens") or {} for one in asked or [info]]
    caches = [tokens.get("cache") or {} for tokens in used]
    read, written = sum(whole(cache.get("read")) for cache in caches), sum(whole(cache.get("write")) for cache in caches)
    named = f"{info.get('providerID')}/{info.get('modelID')}" if info.get("providerID") and info.get("modelID") else model
    return CLIReply(
        text=text,
        model=named,
        input_tokens=sum(whole(tokens.get("input")) for tokens in used) + read + written,
        output_tokens=sum(whole(tokens.get("output")) + whole(tokens.get("reasoning")) for tokens in used),
        cached_tokens=read,
        cache_write_tokens=written,
        stop_reason=finish,
    )


def _failure(error: Any) -> LLMError:
    """OpenCode's error object as one of ours. Only its sentence is used: beside it stand the response's headers."""
    error = error if isinstance(error, dict) else {}
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    kind, status = str(error.get("name") or "error"), data.get("statusCode")
    said = sanitize_sensitive_text(str(data.get("message") or kind))[:400]  # masked before it is cut
    if kind == "ProviderAuthError" or status in (401, 403):
        return LLMAuthenticationError(f"OpenCode's provider refused its login: {said} Run `opencode auth login`.")
    if status in (429, 529) or (status is None and _REFUSED.search(said)):
        return LLMRateLimitError(f"OpenCode's provider refused the request for now: {said}")
    return LLMError(f"OpenCode failed ({kind}): {said}")


# -- one call ------------------------------------------------------------------------------------------


class _Call:
    """One message and its answer, in a conversation of its own that is deleted afterwards.

    It can be stopped from another thread at every moment, also before there is a server for it: a start takes
    longer than most answers.
    """

    def __init__(self) -> None:
        self._stopped = threading.Event()
        self._starting: ProcessTree | None = None
        self._answers: queue.SimpleQueue[httpx.Response | Exception | None] = queue.SimpleQueue()

    def kill(self, grace: float = 0) -> None:
        """Stop the call (Ctrl+C, an agent's timeout). This runs in the event loop: what may take a moment, telling
        OpenCode above all, is left to the thread that makes the call."""
        self._stopped.set()
        self._answers.put(None)
        starting = self._starting
        if starting is not None:
            starting.kill(grace=grace)

    def check(self) -> None:
        """Raise when the call was stopped: whatever comes next would be started for nobody."""
        if self._stopped.is_set():
            raise LLMNetworkError("the call was stopped")

    def starting(self, tree: ProcessTree | None) -> None:
        """``tree`` is a server being started for this call; None once it is up, and other calls use it too."""
        self._starting = tree
        self.check()

    def ask(self, server: _Server, body: dict[str, Any], timeout: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The answer, and what OpenCode notes of each time it asked the model for it."""
        until = time.monotonic() + timeout
        # Named, because OpenCode asks a model for the name of a conversation that has none.
        session = str(server.get_json("POST", "/session", {"title": "contexer"}).get("id") or "")
        try:
            self.check()
            threading.Thread(target=self._send, args=(server, session, body), daemon=True).start()
            while True:
                try:
                    answer = self._answers.get(timeout=max(0.01, min(LOOK_EVERY, until - time.monotonic())))
                    break
                except queue.Empty:
                    _look(server, session, until, timeout)
            self.check()
            if not isinstance(answer, httpx.Response):
                raise LLMNetworkError(f"OpenCode ended before it answered: {sanitize_sensitive_text(str(answer))[:200]}")
            return server.read(answer), server.asked(session)
        except LLMError:
            server.tell("POST", f"/session/{session}/abort")  # nobody reads what the model would go on to write
            raise
        finally:
            server.tell("DELETE", f"/session/{session}")

    def _send(self, server: _Server, session: str, body: dict[str, Any]) -> None:
        try:
            self._answers.put(server.http.post(f"/session/{session}/message", json=body, timeout=None))
        except Exception as exc:  # whatever it is, the caller waits for something
            self._answers.put(exc)


def _look(server: _Server, session: str, until: float, timeout: float) -> None:
    """Raise when there is no use in waiting on for an answer that is not there yet."""
    left = until - time.monotonic()
    if left <= 0:
        raise LLMNetworkError(f"OpenCode's model did not answer within {timeout:.0f}s")
    try:
        status = server.get_json("GET", "/session/status", timeout=_SHORT).get(session) or {}
    except LLMError:
        return  # the message itself will say what happened
    if status.get("type") == "retry":
        said = sanitize_sensitive_text(str(status.get("message") or "it gave no reason"))[:300]
        wait = whole(status.get("next")) / 1000 - time.time()
        if wait > left:  # it waits as long as the provider asks for, and that can be until tomorrow
            raise LLMRateLimitError(f"OpenCode's provider refuses requests for another {max(1, round(wait / 60))} minutes: {said}")
        if whole(status.get("attempt")) >= _MOST_TRIES:
            raise LLMRateLimitError(f"OpenCode's provider refused the request {_MOST_TRIES} times: {said}")
    times = len(server.asked(session))
    if times > _MOST_REQUESTS:
        raise LLMError(f"OpenCode asked the model {times} times for one answer: it goes on calling tools it was not offered.")


# -- the server ----------------------------------------------------------------------------------------


@dataclass
class _Server:
    tree: ProcessTree
    folder: Path
    http: httpx.Client
    _models: list[str] | None = None

    def alive(self) -> bool:
        return self.tree.poll() is None

    def drain(self) -> None:
        """Take what the server prints off its pipe, where a full one would stop it, and keep none of it.

        With a mistake in its settings OpenCode prints them whole, with the keys already filled in.
        """

        def read() -> None:
            for _ in self.tree.proc.stdout or ():
                pass

        threading.Thread(target=read, daemon=True).start()

    def wait_until_up(self) -> None:
        until = time.monotonic() + START_TIMEOUT
        while True:
            if not self.alive():
                raise LLMError("OpenCode did not start. `opencode serve` in a terminal says why.")
            try:
                answer = self.http.get("/global/health", timeout=_SHORT)
            except httpx.HTTPError:
                answer = None
            if answer is not None and answer.status_code in (200, 404):
                self._refuse_too_new(answer)
                return
            if time.monotonic() > until:
                raise LLMError(f"OpenCode did not start within {START_TIMEOUT:.0f}s. `opencode serve` in a terminal may say why.")
            time.sleep(0.2)

    def _refuse_too_new(self, answer: httpx.Response) -> None:
        """OpenCode 2 has the same name and another API (#385)."""
        try:
            version = str(answer.json()["version"])
        except (ValueError, KeyError, TypeError):
            raise LLMError(f"This OpenCode does not have the server API of version 1. {_ONLY_VERSION_1}") from None
        if version.split(".")[0] not in ("0", "1"):
            raise LLMError(f"This is OpenCode {version}. {_ONLY_VERSION_1}")

    def _get(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 30) -> httpx.Response:
        try:
            return self.http.request(method, path, json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            raise LLMNetworkError(f"OpenCode does not answer: {sanitize_sensitive_text(str(exc))[:200]}") from exc

    def get_json(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        return self.read(self._get(method, path, body, timeout))

    def read(self, answer: httpx.Response) -> dict[str, Any]:
        """The JSON object of an answer. What is in one that is something else is not repeated."""
        try:
            data = answer.json()
        except ValueError:
            data = None
        if answer.status_code != 200 or not isinstance(data, dict):
            raise LLMError(f"OpenCode gave no usable answer (HTTP {answer.status_code}).")
        return data

    def tell(self, method: str, path: str) -> None:
        """Something nothing depends on: a server that is gone has forgotten the conversation as well."""
        try:
            self.http.request(method, path, timeout=_SHORT)
        except httpx.HTTPError:
            pass

    def settings(self) -> dict[str, Any]:
        # The first question about the person's settings can wait for an `npm install` of their plugins.
        return self.get_json("GET", "/config", timeout=START_TIMEOUT)

    def asked(self, session: str) -> list[dict[str, Any]]:
        """OpenCode's note of each time it asked the model in ``session``; empty when it does not say."""
        try:
            said = self._get("GET", f"/session/{session}/message", timeout=_SHORT).json()
        except (LLMError, ValueError):
            return []
        notes = [message.get("info") for message in said if isinstance(message, dict)] if isinstance(said, list) else []
        return [info for info in notes if isinstance(info, dict) and info.get("role") == "assistant"]

    def models(self) -> list[str]:
        """Every model OpenCode can call, as ``provider/model``. The answer also holds the keys: they stay in it."""
        if self._models is None:
            listed = self.get_json("GET", "/config/providers").get("providers") or []
            self._models = [f"{row['id']}/{model}" for row in listed if isinstance(row, dict) and row.get("id") for model in row.get("models") or {}]
        return self._models

    def close(self) -> None:
        self.tree.kill(grace=2)
        self.http.close()
        if not _removed(self.folder):
            _STILL_HELD.append(self.folder)


def _removed(folder: Path) -> bool:
    until = time.monotonic() + FOLDER_WAIT
    while True:
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        if time.monotonic() >= until:
            return False
        time.sleep(0.1)


_LOCK = threading.Lock()
# Folders that were still held when their server had ended: tried once more at the end (`close`).
_STILL_HELD: list[Path] = []
# The servers of this process by the settings they were started with. One, unless two Azure deployments are used.
_SERVERS: dict[str, _Server] = {}


def _server_for(model: str | None, call: _Call) -> _Server:
    """The running server for ``model``, started when there is none."""
    executable = installed()
    if not executable:
        raise LLMError(INSTALL_HINT)
    from contexer.agents.opencode_agent import names_in_the_config

    env = agent_environment((model or "").split("/")[0] or None, names_in_the_config())
    settings = _settings(model, env)
    key = json.dumps(settings, sort_keys=True)
    while not _LOCK.acquire(timeout=0.2):  # another call's start can take a minute
        call.check()
    try:
        call.check()
        server = _SERVERS.pop(key, None)
        if server is not None and not server.alive():
            server.close()
            server = None
        _SERVERS[key] = server = server or _start_without_mcp(executable, settings, env, call)
        return server
    finally:
        _LOCK.release()


def _start_without_mcp(executable: str, settings: dict[str, Any], env: dict[str, str], call: _Call) -> _Server:
    """A server on which none of the person's MCP servers is started.

    They are turned off by name, and only OpenCode knows the names: it is asked, and started again when there are
    any. It starts them with the first message, so the first server has started none.
    """
    server = _start(executable, settings, env, call)
    try:
        servers = server.settings().get("mcp") or {}
        on = [name for name, entry in servers.items() if not (isinstance(entry, dict) and entry.get("enabled") is False)]
        call.starting(None)
    except BaseException:
        server.close()
        raise
    if not on:
        return server
    server.close()
    server = _start(executable, {**settings, "mcp": {name: {"enabled": False} for name in on}}, env, call)
    call.starting(None)
    return server


def _start(executable: str, settings: dict[str, Any], env: dict[str, str], call: _Call) -> _Server:
    """A server that is up. ``call`` still holds it as its own: stopping the call ends it."""
    password = secrets.token_urlsafe(24)
    port = _free_port()
    env = {
        **env,
        "OPENCODE_CONFIG_CONTENT": json.dumps(settings),
        "OPENCODE_SERVER_PASSWORD": password,
        "OPENCODE_DISABLE_PROJECT_CONFIG": "true",
        "OPENCODE_DISABLE_CLAUDE_CODE": "true",
        "OPENCODE_DISABLE_LSP_DOWNLOAD": "true",
    }
    for theirs in ("OPENCODE_SERVER_USERNAME", "OPENCODE_PERMISSION"):
        env.pop(theirs, None)
    folder = Path(tempfile.mkdtemp(prefix="contexer-opencode-"))
    try:
        tree = spawn_tree([executable, "serve", "--hostname", _HOST, "--port", str(port)], folder, env)
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise LLMError(f"could not start OpenCode: {exc}") from exc
    # `trust_env` off: a proxy in the environment is not for a server on this machine.
    server = _Server(tree, folder, httpx.Client(base_url=f"http://{_HOST}:{port}", auth=("opencode", password), trust_env=False))
    server.drain()
    try:
        call.starting(tree)
        server.wait_until_up()
    except BaseException:
        server.close()
        raise
    return server


def _settings(model: str | None, env: dict[str, str]) -> dict[str, Any]:
    """OpenCode's configuration for a server that only passes messages on.

    What the person passed in ``OPENCODE_CONFIG_CONTENT`` stays, their providers above all. What it says about
    tools, permissions and agents does not: those are written here, and the last word on each is a refusal.
    """
    raw = env.get("OPENCODE_CONFIG_CONTENT", "").strip()
    try:
        given = json.loads(raw) if raw else {}
    except ValueError:
        given = None
    if not isinstance(given, dict):
        raise LLMError("OPENCODE_CONFIG_CONTENT is not a JSON object. Correct it or unset it: Contexer adds to it that no tool may be used.")
    settings = {
        **given,
        "permission": _NOTHING,
        "tools": _NO_TOOLS,
        "agent": {_AGENT: {"mode": "primary", "prompt": SYSTEM, "permission": _NOTHING, "tools": _NO_TOOLS}},
        "compaction": {"auto": False},  # a second model call that rewrites the message
        "share": "disabled",
        "autoupdate": False,
        "snapshot": False,
        "formatter": False,
        "lsp": False,
    }
    azure = opencode_azure(model, os.environ)  # with an address of a .env too, which `env` does not hold
    providers = given.get("provider")
    providers = providers if isinstance(providers, dict) else {}
    if azure and "azure" not in providers:
        settings["provider"] = {**providers, "azure": azure}
    return settings


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((_HOST, 0))
        return int(probe.getsockname()[1])


@atexit.register
def close() -> None:
    """End every server this process started for its model calls, and remove their folders."""
    with _LOCK:
        while _SERVERS:
            _SERVERS.popitem()[1].close()
        while _STILL_HELD:
            _removed(_STILL_HELD.pop())


# -- what the provider offers --------------------------------------------------------------------------


def models() -> list[str]:
    """What OpenCode is signed in to: the model it is set to first, its own (``opencode/...``) last.

    Its free models answer nothing to a program (429, or no end of tries), so they are not what to choose first.
    """
    server = _server_for(None, _Call())
    first = str(server.settings().get("model") or "")
    return sorted(server.models(), key=lambda model: (model != first, model.startswith("opencode/")))


def model_set() -> str:
    """The model OpenCode is set to: in its own settings, else the coding model `contexer setup` saved. '' for none."""
    own = str(_server_for(None, _Call()).settings().get("model") or "")
    if own or os.environ.get("CONTEXER_AGENT", "").strip() != PROVIDER_ID:
        return own
    return os.environ.get("CONTEXER_AGENT_MODEL", "").strip()


class OpenCodeProvider(LoginProvider):
    """``LLMProvider`` over OpenCode: text in, text out."""

    provider_id = PROVIDER_ID

    def _run(self, text: str) -> CLIReply:
        return run_opencode(text, self._model, self._timeout)

    def validate_configuration(self) -> tuple[bool, str | None]:
        if not self._model:
            return False, f"No model of OpenCode's is chosen. {_LIST_THEM}"
        return (True, None) if installed() else (False, INSTALL_HINT)


class OpenCodeChatModel(LoginChatModel):
    """A chat model over OpenCode whose tool calls are JSON in the reply."""

    @property
    def _llm_type(self) -> str:
        return PROVIDER_ID

    def _run(self, text: str) -> CLIReply:
        return run_opencode(text, self.model_name, self.timeout)


LOGIN = Login(
    hint=INSTALL_HINT,
    reads="",  # it knows many providers, so any address could be one it would have read
    installed=installed,
    models=models,
    model_set=model_set,
    provider=lambda model: OpenCodeProvider(model),
    chat_model=lambda model: OpenCodeChatModel(model_name=model),
)
