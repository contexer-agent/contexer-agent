"""Contexer's own records in a project, and whether a coding agent's tool call names them (#301).

``.contexer/runs`` holds every run's trace, prompts, agent logs and reports, and ``.contexer/shadow.git`` the
snapshots. A coding agent needs neither: what the checks do and what they saw is in its prompt. In a live run
one spent five of a turn's six and a half minutes there, on this run's trace and an earlier run's Diagnoser
log, and a model that reads how its work is checked can shape the page to the check.

Two layers, and neither is the prompt:

* an adapter denies these folders in the configuration it starts its agent with, where the agent has rules
  for that (``opencode_agent.py``, ``claude_code.py``). A list of patterns is a first layer: a script that
  opens the file, or a command run from inside the folder, names no path a pattern matches;
* every call a turn reports is looked at here, for every agent, and the run says how many named the folders
  (``graph/turn_events.py``). That counts a call that was refused too: it says the agent went looking.

The approved contract (``.contexer/contracts``) and ``contexer.toml`` are not part of this: they stay readable.
"""

from __future__ import annotations

import re

from contexer.checkpoint.shadow import SHADOW_DIR
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR

# The folders under .contexer/ a coding agent is kept out of.
RECORD_DIRS = (RUNS_DIR, SHADOW_DIR.name)
# The same as paths in the project, for a rule or a sentence: ".contexer/runs", ".contexer/shadow.git".
RECORD_PATHS = tuple(f"{CONTEXER_DIR}/{name}" for name in RECORD_DIRS)

# `.contexer/runs` or `.contexer\runs` anywhere in a path or a command, and not a longer name (`runsheet.md`).
# Windows does not tell the case of a path apart, so neither does this.
_NAMED = re.compile(
    re.escape(CONTEXER_DIR) + r"[\\/]+(?:" + "|".join(re.escape(name) for name in RECORD_DIRS) + r")(?![\w.-])",
    re.IGNORECASE,
)


def names_records(*inputs: str) -> bool:
    """Whether any of a tool call's inputs (a path, a command, a pattern) names a path under Contexer's records.

    It reads the call as the agent wrote it. ``cd .contexer && ls runs`` names no such path and is not found:
    this says what an agent asked for in so many words, and is no proof that it read nothing.
    """
    return any(_NAMED.search(text) for text in inputs if text)
