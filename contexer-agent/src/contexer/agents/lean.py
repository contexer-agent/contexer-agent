"""A lean coding turn: what a run turned off in its coding agent, because the turn cannot use it (issue 241).

A coding agent sends its tools' descriptions with every model call of a turn. Measured on OpenCode 1.4.3, a
request before any work was 25,002 input tokens, and about 18,500 of them described a list of skills, a
browser MCP server, a to-do list, sub-agents and web fetching. Contexer writes the prompt, proves the result
in its own browser and repairs by rule, so a turn it drives uses none of those.

``Lean`` is the record of what was turned off: names of tools and of MCP servers, never a value of anyone's
configuration (a server's entry can hold a key). An adapter decides it once, before the run's first turn
(``CodingAgentAdapter.go_lean``), and keeps to it for every turn after: a set that changed in the middle of
a session would change the start of the next request, and the provider's cache would be lost. The record
is kept in the run's state, so a resumed run is given the same one.

How each agent does it is in its adapter: ``opencode_lean.py``, ``claude_code.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# A name read back from a run's state: short text, and not many of them.
_NAME_CHARS = 100
_NAMES = 200


@dataclass(frozen=True)
class Lean:
    """What one run turned off in its coding agent. All names; nothing here is a setting's value."""

    # The agent's own tools that were turned off, as the agent names them.
    tools: tuple[str, ...] = ()
    # The MCP servers that were turned off, by the names the person gave them.
    mcp_servers: tuple[str, ...] = ()
    # Every MCP server was turned off, where the agent has one switch for all and never says their names.
    every_mcp_server: bool = False
    # The servers the project asked to keep ([agent] keep_mcp).
    kept_mcp_servers: tuple[str, ...] = ()
    # What could not be turned off, and why, in a sentence; "" when everything asked for was done.
    note: str = ""

    @property
    def nothing(self) -> bool:
        """Whether the run is as the person set the agent up: lean was asked for, and nothing could be turned off."""
        return not (self.tools or self.mcp_servers or self.every_mcp_server)

    def describe(self) -> str:
        """In one line, for a run's header: ``MCP server playwright · tools skill, task · kept: docs``."""
        parts: list[str] = []
        if self.every_mcp_server:
            parts.append("every MCP server")
        elif self.mcp_servers:
            parts.append(f"MCP server{'' if len(self.mcp_servers) == 1 else 's'} {', '.join(self.mcp_servers)}")
        if self.tools:
            parts.append(f"tools {', '.join(self.tools)}")
        if self.kept_mcp_servers and not self.nothing:
            parts.append(f"kept: {', '.join(self.kept_mcp_servers)}")
        if self.note:
            parts.append(self.note)
        return " · ".join(parts)

    def as_json(self) -> dict[str, Any]:
        """Plain data, for the ``run-start`` event and the run's state."""
        return {
            "tools": list(self.tools),
            "mcp_servers": list(self.mcp_servers),
            "every_mcp_server": self.every_mcp_server,
            "kept_mcp_servers": list(self.kept_mcp_servers),
            "note": self.note,
        }

    @classmethod
    def from_json(cls, data: Any) -> Lean | None:
        """The record a run's state holds, or None when it holds none.

        The state is a file in the run folder, where a coding agent's shell can write, so what is read is
        held to a shape: lists of short strings, one true-or-false, one sentence. Anything else is dropped.
        """
        if not isinstance(data, dict):
            return None
        note = data.get("note")
        return cls(
            tools=_names(data.get("tools")),
            mcp_servers=_names(data.get("mcp_servers")),
            every_mcp_server=data.get("every_mcp_server") is True,
            kept_mcp_servers=_names(data.get("kept_mcp_servers")),
            note=note[:300] if isinstance(note, str) else "",
        )


def _names(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(name for name in value[:_NAMES] if isinstance(name, str) and 0 < len(name) <= _NAME_CHARS)


def nothing_off(agent: str, keep_mcp: tuple[str, ...], why: str) -> Lean:
    """The record of a lean run in which ``agent`` runs as the person set it up, with the reason."""
    return Lean(kept_mcp_servers=keep_mcp, note=f"nothing was turned off: {why}")
