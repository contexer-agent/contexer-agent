"""The review's own scans read the whole change; a model reads it masked and cut.

A diff over 200,000 characters is masked before it is cut (``checkpoint/shadow.py: cut_diff``). When the scans
read that text, a secret the change adds was "[MASKED]" to them, and its note and its repair turn were gone.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from contexer.checkpoint.shadow import ShadowRepo
from contexer.controller import RunSettings
from contexer.crew.reviewer import prescan, review, secret_kind
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from contexer.look.change import changed_lines
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import CheckResult, ExpectationOutcome
from contexer.verification.runner import CheckRunner
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo

pytestmark = pytest.mark.anyio

BODY = "a1B2c3D4" * 5  # made up
TOKEN = "ghp_" + BODY
LEAK = f"const t = '{TOKEN}';\n"
FILLER = "let filler = 1;\n" * 14_000  # over 200,000 characters in a diff


class _Passes(CheckRunner):
    """Every check passes, and no browser is started."""

    async def run(self, url: str, checks: Any, *_args: Any, **_kwargs: Any) -> list[CheckResult]:
        return [CheckResult(criterion_id=cid, passed=True, outcomes=[ExpectationOutcome(description="seen", passed=True)]) for cid, _check in checks]


def _left(text: str) -> list[str]:
    return [part for part in (BODY[at : at + 8] for at in range(8)) if part in text]


@pytest.mark.parametrize("filler", ["", FILLER], ids=["small", "large"])
async def test_a_secret_in_a_change_of_any_size_is_noted_repaired_and_never_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filler: str) -> None:
    async def loads(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True, status_code=200, page_title="Todo", visible_text="Todo")

    monkeypatch.setattr(PlaywrightObserver, "observe", loads)
    project = copy_todo(tmp_path)
    leaks = GOOD_JS + LEAK
    turns: list[dict[str, str | None]] = [{"app.js": leaks, **({"big.js": filler} if filler else {})}, {"app.js": GOOD_JS + "// from the environment\n"}]
    agent, model = RecordingAgent(turns), AgentScript()
    seen: list[RunEvent] = []
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2, plan=False), runner=_Passes(), model=model, on_detail=seen.append).run(
        contract(project)
    )
    assert outcome.terminal == "succeeded", outcome.reason
    assert len(agent.prompts) == 2 and "what looks like a secret: a GitHub token" in agent.prompts[1]
    shown = {"prompt": agent.prompts[1], "events": json.dumps([[e.message, e.data] for e in seen]), "outcome": outcome.model_dump_json()}
    shown |= {f"reviewer {n}": "\n".join(str(message.content) for message in sent) for n, sent in enumerate(model.seen["reviewer"])}
    assert "ghp_...[MASKED]" in shown["reviewer 0"]
    folder = Path(outcome.run_dir)
    shown |= {str(path.relative_to(folder)): path.read_text(encoding="utf-8", errors="replace") for path in folder.rglob("*") if path.is_file()}
    assert "run.json" in shown and "trace.jsonl" in shown
    assert {name: _left(text) for name, text in shown.items() if _left(text)} == {}


async def test_the_scans_read_what_a_cut_would_leave_out(tmp_path: Path) -> None:
    (tmp_path / "a.js").write_text("one\n", encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    (tmp_path / "a.js").write_text(LEAK, encoding="utf-8")
    (tmp_path / "b.js").write_text(FILLER + LEAK, encoding="utf-8")
    diff = shadow.diff(before, shadow.snapshot("run/1"), max_chars=None)
    assert len(diff) > 200_000 and diff.count(TOKEN) == 2
    model = ScriptedChatModel(submit(notes=[]))
    found = await review(diff, tmp_path, model, run_project_commands=False, dependency_lookup=False, prove=False)
    assert [(n.file, n.line, n.severity) for n in found.notes if n.category == "security"] == [("a.js", 1, "high"), ("b.js", 14_001, "high")]
    [task] = [str(sent[-1].content) for sent in model.seen]
    assert len(task) < 40_000 and "left out to fit" in task and _left(task) == [] and _left(found.model_dump_json()) == []


def test_a_change_can_be_read_with_every_line_of_its_files(tmp_path: Path) -> None:
    lines = [f"line {n}" for n in range(2_000)]
    (tmp_path / "a.js").write_text("\n".join(lines), encoding="utf-8")
    (tmp_path / "b.js").write_text("nobody touched it\n", encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    (tmp_path / "a.js").write_text("\n".join([*lines[:1_000], "another", *lines[1_001:]]), encoding="utf-8")
    after = shadow.snapshot("run/1")
    [file] = changed_lines(shadow.diff(before, after, max_chars=None, whole=True))
    assert (file.path, file.old, file.removed, file.added) == ("a.js", "a.js", ["line 1000"], ["another"])
    assert file.now == [*lines[:1_000], "another", *lines[1_001:]]
    assert "line 900" not in shadow.diff(before, after, max_chars=None)


@pytest.mark.parametrize("unit", ["a1b2c3", "a1b2c-", "token-", "valid", "confirm "])
def test_a_very_long_line_is_scanned_in_little_time(unit: str) -> None:
    """The scans read files of any size now, and a bundle is one line. The pattern for an assigned secret took the square of its length."""
    line = unit * (200_000 // len(unit))
    diff = f"diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n@@ -1 +1 @@\n-{line}\n+{line} apiKey = 'q7Rk2ZpX9vLm4TnB8sWd3Yf6'\n"
    began = time.process_time()
    notes = prescan(diff)
    assert time.process_time() - began < 10  # it was minutes
    assert [n.explanation for n in notes if n.category == "security"][0].count("(`apiKey`)") == 1


@pytest.mark.parametrize(
    ("line", "named"),
    [
        ("const my_api_key = '%s'", "api_key"),
        ('"client.secret": "%s"', "secret"),
        ("stripe-key: '%s'", "stripe-key"),
        ("DB_PASSWORD_PROD=`%s`", "PASSWORD"),
        ("config.githubToken = '%s'", "Token"),
        ("monkey = '%s'", ""),
        ("title = '%s'", ""),
    ],
)
def test_what_is_named_like_a_secret_is_still_found(line: str, named: str) -> None:
    kind = secret_kind(line % "q7Rk2ZpX9vLm4TnB8sWd3Yf6")
    assert kind == (f"a value assigned to something named like a secret (`{named}`)" if named else "")
