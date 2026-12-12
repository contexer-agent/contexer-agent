"""Which model wrote the checks, and when that is worth a warning.

Azure and OpenAI answer with the dated snapshot of the model that was asked for (``gpt-5.4`` is served as
``gpt-5.4-2026-03-05``). That is the same model, and a warning on every draft teaches people to skip warnings.
"""

from __future__ import annotations

import io
from typing import Any

import pytest
from rich.console import Console

from contexer.cli.gate_cli import print_drafted_by
from contexer.workflow.criteria import GoalAnalyzer


def _said(fake_llm: Any, asked: str, served: str) -> str:
    named = type("Named", (fake_llm,), {"model": property(lambda self: asked)})
    analyzer = GoalAnalyzer(llm_provider=named())
    analyzer.drafted_by = served
    out = io.StringIO()
    print_drafted_by(Console(file=out, width=300, color_system=None), analyzer)
    return out.getvalue()


@pytest.mark.parametrize("served", ["gpt-5.4-2026-03-05", "gpt-5.4-20260305", "gpt-5.4"])
def test_the_dated_snapshot_of_the_model_asked_for_is_not_a_fallback(fake_llm: Any, served: str) -> None:
    said = _said(fake_llm, "gpt-5.4", served)
    assert f"Drafted by {served}" in said
    assert "unavailable" not in said and "fell back" not in said


@pytest.mark.parametrize("served", ["gpt-5.4-mini", "gpt-5.4-mini-2026-03-05", "gpt-5.4-2026", "gpt-5.40-2026-03-05", "gpt-4.1-2025-04-14"])
def test_another_model_still_warns(fake_llm: Any, served: str) -> None:
    said = _said(fake_llm, "gpt-5.4", served)
    assert f"Drafted by {served}" in said
    assert "gpt-5.4 was unavailable" in said and "fell back" in said


def test_same_model_compares_the_names_without_a_date_suffix() -> None:
    from contexer.llm.base import same_model

    assert same_model("gpt-5.4", "gpt-5.4-2026-03-05")
    assert same_model("gpt-5.4-2026-03-05", "gpt-5.4")  # asked by its snapshot, answered by its name
    assert same_model("DeepSeek-V4.1-Flash", "deepseek-v4.1-flash-20261017")  # a deployment name's case is not a model
    assert not same_model("gpt-5.4", "gpt-5.4-mini")
    assert not same_model("gpt-5.4-2026-03-05", "gpt-5.4-2025-11-20")  # two snapshots are two models
    assert not same_model("gpt-5.4", "gpt-5.4-13-45-99")  # not a date
