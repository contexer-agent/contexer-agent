"""Whether a coding agent's command is on this machine, asked before anything is drafted or spent.

An adapter finds a missing command only when its first turn starts: after the checks were drafted and
approved with model calls (issue 178). ``contexer run`` asks here first, and ``setup`` and ``doctor`` say it.
"""

from __future__ import annotations

import os
import shutil

# The command each coding agent runs, and how it is installed.
COMMANDS = {"claude-code": "claude", "codex": "codex", "opencode": "opencode"}
INSTALL = {
    "claude-code": "npm i -g @anthropic-ai/claude-code",
    "codex": "npm i -g @openai/codex",
    "opencode": "npm i -g opencode-ai",
}


def on_path(command: str) -> bool:
    return shutil.which(command) is not None


def missing_command(name: str) -> str | None:
    """The command coding agent ``name`` runs when it is not on the PATH; None when it is there.

    Agents that run no command of their own (``scripted``, a test's fake) are never missing, and neither is
    OpenCode when ``OPENCODE_SERVER_URL`` names a server it runs on elsewhere (a container, another host):
    the adapter then starts no ``opencode`` here.
    """
    name = "claude-code" if name == "claude" else name
    if name == "opencode" and os.environ.get("OPENCODE_SERVER_URL", "").strip():
        return None
    command = COMMANDS.get(name)
    return command if command is not None and not on_path(command) else None


def installed_agents() -> list[str]:
    return [name for name, command in COMMANDS.items() if on_path(command)]
