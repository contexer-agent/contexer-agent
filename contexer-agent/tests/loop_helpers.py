"""What the tests of the run loop share: the todo fixture, its seeded bug, and scripted coding agents."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.contract.store import CONTEXER_DIR
from contexer.controller import RunOutcome
from contexer.evidence.rundir import RUNS_DIR, TRACE_FILE
from contexer.verification.runner import CheckRunner

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo"
GOOD_JS = (FIXTURE / "app" / "app.js").read_text(encoding="utf-8")
COUNT_BUG_JS = (FIXTURE / "bugs" / "count-ignores-done" / "app.js").read_text(encoding="utf-8")
BROKEN_JS = "throw new Error('half-finished refactor');\n"
CONTRACT_ID = "todo-basics"
GOAL = "A todo list: add tasks, complete them, delete them, and see how many are left"


def copy_todo(tmp_path: Path, name: str = "todo") -> Path:
    target = tmp_path / name
    shutil.copytree(FIXTURE / "app", target, ignore=shutil.ignore_patterns("runs"))
    (target / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    return target


def fast_runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.5, expect_timeout=1.0)


def contract(project: Path) -> Contract:
    return ContractStore(project).load(CONTRACT_ID)


def contract_checks() -> list[dict[str, Any]]:
    """The fixture's checks, in the shape the Intent agent submits them."""
    data = json.loads((FIXTURE / "app" / ".contexer" / "contracts" / f"{CONTRACT_ID}.json").read_text(encoding="utf-8"))
    return [{"id": c["id"], "description": c["description"], "check": c["check"]} for c in data["criteria"]]


# A wait for a point in a run is there to catch a hang: it ends as soon as the run does, so its limit costs nothing
# until something hangs. A run reaches its second turn after 20 to 45 s on a laptop, nearly all of it Chromium, whose first
# page alone took 17 s once while the machine did other work: with 60 s a test failed now and then.
HANGS_AFTER = 300.0


async def wait_in_run(reached: asyncio.Event, run: asyncio.Task[Any], project: Path, timeout: float = HANGS_AFTER) -> None:
    """Wait until ``run`` has set ``reached``, or has ended without it.

    The error it ended with is raised here. With ``--no-browser`` that is the skip of the browser it asked for.
    Whatever is raised says what the run had done in ``project`` by then (:func:`what_a_run_did`).
    """
    waiting = asyncio.create_task(reached.wait())
    try:
        await asyncio.wait({waiting, run}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiting.cancel()
    if reached.is_set():
        return
    did = what_a_run_did(project)
    if not run.done():
        raise TimeoutError(f"the run did not reach the point this test waits for within {timeout:g} s, and is still going. {did}")
    try:
        ended = run.result()
    except BaseException as exc:
        exc.add_note(did)
        raise
    how = f"{ended.terminal}: {ended.reason}" if isinstance(ended, RunOutcome) else repr(ended)
    raise AssertionError(f"the run ended before the point this test waits for ({how}). {did}")


def what_a_run_did(project: Path, last: int = 15) -> str:
    """The last events of the newest run in ``project``, each with its second, from the trace a run writes as it works."""
    traces = sorted((project / CONTEXER_DIR / RUNS_DIR).glob(f"*/{TRACE_FILE}"), key=lambda path: path.stat().st_mtime)
    said: list[str] = []
    for line in traces[-1].read_text(encoding="utf-8").splitlines() if traces else []:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # the run is writing it now
        if isinstance(event.get("at"), (int, float)):  # not the first line, which is about the file
            said.append(f"{event['at']:.2f} s {event['event']}" + (f": {event['message']}" if event.get("message") else ""))
    if not said:
        return f"It wrote no event in {project}."
    return f"Its last events, in seconds since it began ({traces[-1]}):\n  " + "\n  ".join(said[-last:])


class RecordingAgent(ScriptedAgent):
    """A scripted agent that also notes what ``app.js`` held when each turn began."""

    def __init__(self, turns: list[dict[str, str | None]], **kwargs: Any) -> None:
        super().__init__(turns, **kwargs)
        self.found: list[str] = []

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.found.append((Path(workdir) / "app.js").read_text(encoding="utf-8"))
        return await super().run_turn(workdir, prompt, **kwargs)
