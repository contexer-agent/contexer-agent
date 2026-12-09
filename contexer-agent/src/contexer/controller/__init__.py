"""What a run is made of: its settings and outcome, the prompts for the coding agent, and the scoring rules.

The loop itself is the graph in ``contexer.graph``.

The names below are loaded when first asked for: ``models.py`` holds the review and triage types, and those
come with the agent loop and LangChain. ``prompts.py`` needs none of it, and the MCP server imports only that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from contexer.controller.models import Attempt, Engine, RunOutcome, RunSettings, TerminalState

__all__ = ["Attempt", "Engine", "RunOutcome", "RunSettings", "TerminalState"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from contexer.controller import models

        value = getattr(models, name)
        globals()[name] = value  # asked for once
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
