"""Whether a coding agent's command is on this machine, asked before anything is drafted or spent.

An adapter finds a missing command only when its first turn starts: after the checks were drafted and
approved with model calls (issue 178). ``contexer run`` asks here first, and ``setup`` and ``doctor`` say it.
"""

from __future__ import annotations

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

    Agents that run no command of their own (``scripted``, a test's fake) are never missing.
    """
    command = COMMANDS.get("claude-code" if name == "claude" else name)
    return command if command is not None and not on_path(command) else None


def installed_agents() -> list[str]:
    return [name for name, command in COMMANDS.items() if on_path(command)]
