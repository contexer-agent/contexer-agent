"""A lean turn in OpenCode: which tools and MCP servers its server is started without (``agents/lean.py``).

Checked on OpenCode 1.4.3, the version this was written against: with ``tools.<name> = false`` and
``mcp.<name>.enabled = false`` in ``OPENCODE_CONFIG_CONTENT`` a request before any work went from 25,002
input tokens to about 6,500. Both are written into the configuration Contexer already starts the server
with (``opencode_agent.opencode_env``); the ``permission`` block beside them is not touched.

A server is turned off by its name, so the names have to be known before the server starts. They are asked
of OpenCode itself: ``opencode debug config`` prints the configuration as OpenCode resolved it, from the
person's own file, the project's and the environment, and calls no model. Only the names of its ``mcp``
table are read. Nothing else of that output is kept, logged or shown: a server's entry can hold a key.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from contexer.agents.lean import Lean
from contexer.procutil import spawn_tree

# The tools a turn Contexer drives has no use for: the list of installed skills, sub-agents, the to-do
# list, and fetching a page (the names as of 1.4.3, tool/registry.ts).
LEAN_TOOLS = ("skill", "task", "todowrite", "webfetch")
# The tool OpenCode answers with when the model calls one that is not offered. Its input names the tool
# that was asked for (1.4.3, session/llm.ts: experimental_repairToolCall).
NOT_OFFERED = "invalid"
# Seconds `opencode debug config` may take. On the machine this was written on it took 4.5 s, and 22 s
# while a test suite ran beside it.
LIST_TIMEOUT = 60.0


def mcp_server_names(exe: str, workdir: Path, env: dict[str, str], timeout: float = LIST_TIMEOUT) -> tuple[str, ...] | None:
    """The names of the MCP servers OpenCode would start in ``workdir``, sorted; None when it did not say.

    A server the person already turned off is left out: it is not this run that turns it off.
    """
    try:
        tree = spawn_tree([exe, "debug", "config"], workdir, env)
    except OSError:
        return None
    try:
        out, _ = tree.proc.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, TimeoutError, OSError, ValueError):
        return None
    finally:
        tree.kill(grace=2)
    return _names_in(out.decode("utf-8", errors="replace"))


def _names_in(text: str) -> tuple[str, ...] | None:
    """The names in the ``mcp`` table of a configuration printed as JSON, with whatever came before it on stderr."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        config = json.loads(text[start : end + 1])
    except ValueError:
        return None
    if not isinstance(config, dict):
        return None
    servers = config.get("mcp")
    if servers is None:
        return ()
    if not isinstance(servers, dict):
        return None
    return tuple(sorted(str(name) for name, entry in servers.items() if not (isinstance(entry, dict) and entry.get("enabled") is False)))


def lean_config(config: dict[str, Any], lean: Lean | None) -> None:
    """Turn off in ``config`` what ``lean`` names. What the person wrote beside it stays as they wrote it."""
    if lean is None or lean.nothing:
        return
    if lean.tools:
        tools = config.get("tools")
        config["tools"] = {**(tools if isinstance(tools, dict) else {}), **{name: False for name in lean.tools}}
    if lean.mcp_servers:
        servers = config.get("mcp")
        servers = dict(servers) if isinstance(servers, dict) else {}
        for name in lean.mcp_servers:
            entry = servers.get(name)
            servers[name] = {**(entry if isinstance(entry, dict) else {}), "enabled": False}
        config["mcp"] = servers


def asked_for(tool: str, params: Mapping[str, Any], off: Collection[str]) -> str:
    """The turned-off tool a call of the model asked for, or '' when the call is to a tool the run offers."""
    if tool in off:
        return tool
    wanted = params.get("tool") if tool == NOT_OFFERED else None
    return wanted if isinstance(wanted, str) and wanted in off else ""
