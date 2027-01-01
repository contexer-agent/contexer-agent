"""A replay is told as it happens: which browser was launched, and each check as it starts and ends (#234).

"Proven in a real browser" is the claim. Until the verdict a run used to say one line for the whole replay,
and the word Chromium in it was a fixed string. The events here carry what the browser itself reports, and
every event says who acts: Contexer, the coding agent or the browser (#233).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


async def _run(project: Path, turns: list[dict[str, str]], rounds: int = 0) -> tuple[list[RunEvent], Path]:
    seen: list[RunEvent] = []
    settings = RunSettings(max_repair_rounds=rounds, review=False, plan=False)
    outcome = await GraphController(project, RecordingAgent(turns), settings, runner=fast_runner(), on_detail=seen.append).run(contract(project))
    return seen, Path(outcome.run_dir)


async def test_a_replay_says_its_browser_and_every_check_before_the_verdict(project: Path) -> None:
    seen, run_dir = await _run(project, [{"app.js": GOOD_JS + "// a\n"}])

    kinds = [e.kind for e in seen]
    proving = next(i for i, e in enumerate(seen) if e.kind == "phase" and e.data.get("proving"))
    during = seen[proving : kinds.index("verdict")]

    browser = next(e for e in during if e.kind == "browser").data
    assert browser["browser"] == "chromium" and browser["headless"] is True
    assert browser["version"][0].isdigit()  # what the browser reports about itself
    assert browser["url"].startswith("http://")

    ids = [c["id"] for c in next(e for e in seen if e.kind == "checks").data["checks"]]
    started = [e.data for e in during if e.kind == "check-start"]
    done = [e.data for e in during if e.kind == "check-done"]
    assert [s["id"] for s in started] == ids and [d["id"] for d in done] == ids
    assert all(d["contract"] == CONTRACT_ID and d["passed"] is True and d["seconds"] > 0 for d in done)
    # Each check starts before it ends, and ends before the next one starts.
    order = [(e.kind, e.data["id"]) for e in during if e.kind in ("check-start", "check-done")]
    assert order == [pair for check in ids for pair in (("check-start", check), ("check-done", check))]

    for event in seen:
        json.dumps(event.as_json())  # plain data, as `--json` and trace.jsonl write it

    saved = json.loads((run_dir / "attempt-1" / "run-result.json").read_text(encoding="utf-8"))
    assert saved["browser"]["name"] == "chromium" and saved["browser"]["version"] == browser["version"]
    assert saved["browser"]["headless"] is True


async def test_a_check_that_fails_is_told_as_failed_when_it_ends(project: Path) -> None:
    seen, _ = await _run(project, [{"app.js": COUNT_BUG_JS + "// a\n"}])
    done = {e.data["id"]: e.data for e in seen if e.kind == "check-done"}
    verdict = next(e for e in seen if e.kind == "verdict").data
    refuted = {c["id"] for c in verdict["checks"] if c["verdict"] == "refuted"}
    assert refuted and {check for check, data in done.items() if not data["passed"]} == refuted
    assert {check: data["verdict"] for check, data in done.items()} == {c["id"]: c["verdict"] for c in verdict["checks"]}


async def test_every_step_of_a_run_says_who_acts(project: Path) -> None:
    seen, _ = await _run(project, [{"app.js": GOOD_JS + "// a\n"}])
    start = next(e for e in seen if e.kind == "attempt-start").data
    assert start["actor"] == "coder" and start["agent"].startswith("scripted")
    proving = next(e for e in seen if e.kind == "phase" and e.data.get("proving")).data
    assert proving["actor"] == "chromium"
    assert all(e.data["actor"] == "chromium" for e in seen if e.kind in ("browser", "check-start", "check-done"))
