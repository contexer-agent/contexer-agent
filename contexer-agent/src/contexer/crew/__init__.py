"""Contexer's own agents: they test, review and write fix prompts. They never write application code.

The four names below are loaded when first asked for. The agent loop (``base.py``) brings LangChain with it,
which takes seconds to import, and the masker and the untrusted-text wrapper in this package are used by
code that never calls a model: the MCP server and the stop hook (``integrations/``) among it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from contexer.crew.base import AgentResult, AgentSpec, AgentStatus, run_agent

__all__ = ["AgentResult", "AgentSpec", "AgentStatus", "run_agent"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from contexer.crew import base

        value = getattr(base, name)
        globals()[name] = value  # asked for once
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
