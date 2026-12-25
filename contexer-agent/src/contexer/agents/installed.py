"""Whether a coding agent's command is on this machine, asked before anything is drafted or spent.

An adapter finds a missing command only when its first turn starts: after the checks were drafted and
approved with model calls (issue 178). ``contexer run`` asks here first, and ``setup`` and ``doctor`` say it.
The same goes for OpenCode 2: it has the name of version 1 and another server API, so no turn could start (#385).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from contexer.procutil import run_tree

# The command each coding agent runs, and how it is installed.
COMMANDS = {"claude-code": "claude", "codex": "codex", "opencode": "opencode"}
INSTALL = {
    "claude-code": "npm i -g @anthropic-ai/claude-code",
    "codex": "npm i -g @openai/codex",
    "opencode": "npm i -g opencode-ai@1",
}
# The first version of OpenCode whose server Contexer cannot talk to (opencode/client.py speaks version 1's API).
_OPENCODE_TOO_NEW = 2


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


def version_of(command: str) -> str:
    """The version ``command --version`` prints ("2.6.7"); '' when it is not there, does not answer or says none.

    The lowest it names: a launcher may say its own version too, and the command which newer one there is. A version
    that is taken for too old lets a run go on to the error it had before; one taken for too new would stop a good one.
    """
    exe = shutil.which(command)
    if exe is None:
        return ""
    try:
        said = run_tree([exe, "--version"], Path.cwd(), timeout=20).stdout  # npm's launcher starts node: the limit has to end both
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.findall(r"\d+\.\d+\.\d+", said.decode("utf-8", "replace"))
    return min(found, key=lambda version: [int(part) for part in version.split(".")], default="")


def too_new(name: str) -> str | None:
    """The version of the OpenCode installed here when Contexer cannot drive it; None for any other agent.

    A command that does not say its version is let through: the run then finds out as it did before.
    """
    if name != "opencode" or missing_command(name) or os.environ.get("OPENCODE_SERVER_URL", "").strip():
        return None
    version = version_of(COMMANDS[name])
    return version if version and int(version.split(".")[0]) >= _OPENCODE_TOO_NEW else None


def installed_agents() -> list[str]:
    return [name for name, command in COMMANDS.items() if on_path(command)]
