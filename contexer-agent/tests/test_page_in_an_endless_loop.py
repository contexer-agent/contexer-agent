"""An app in an endless loop fails its check, and the run goes on (#471).

A page whose script does not give the browser back answers nothing, and Playwright waits for such an answer without a
limit: a check on it never ended. Even a screenshot with a limit of its own did not come back. The pages and the browser
here are real; only the time a page may stay silent is shorter.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar

import pytest

from contexer.browser import stuck
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner, SignInError
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio
T = TypeVar("T")

PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1><button onclick="edit()">Edit</button><label>Amount <input></label>
<button onclick="save()">Save</button><p role="status" id="said"></p><script>
const say = (text) => { said.textContent = text }, loop = () => { while (true); };
const busy = (ms) => { const until = performance.now() + ms; while (performance.now() < until); };
let edit = () => say('Editing'), save = () => say('Saved');
SCRIPT
</script>"""
PAGES = {
    "right": "",
    "after-a-click": "edit = () => { say('Editing'); setTimeout(loop, 200) };",
    "while-it-loads": "loop();",
    "busy": "edit = () => { say('Editing'); setTimeout(() => busy(3000), 100) };",
}
EDIT, SAVE = ({"action": "click", "target": {"role": "button", "name": name}} for name in ("Edit", "Save"))
A_MOMENT = {"action": "wait", "value": "600"}  # the loop has begun
FILL = {"action": "fill", "target": {"label": "Amount"}, "value": "5"}
SAVED = {"kind": "visible", "target": {"text": "Saved"}}


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    for name, script in PAGES.items():
        (site / f"{name}.html").write_text(PAGE.replace("SCRIPT", script), encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck, "ASKED_AFTER", 1.0)
    monkeypatch.setattr(stuck, "SILENT_FOR", 4.0)


def _check(page: str, *steps: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": [{"action": "goto", "value": f"/{page}.html"}, *steps], "expect": [SAVED]})


async def _ends(work: Awaitable[T], within: float = 90.0) -> T:
    """``work``, which must end: a wait that only cancelled it would wait for the page once more."""
    task = asyncio.ensure_future(work)
    done, _ = await asyncio.wait({task}, timeout=within)
    assert done, "it never ended"
    return task.result()


async def _run(app: str, *checks: Check, artifacts: Path | None = None) -> list[CheckResult]:
    runner = CheckRunner(replay_failed=False, navigation_timeout=3.0)
    return await _ends(runner.run(app, [(f"c{n}", check) for n, check in enumerate(checks)], artifacts))


async def test_a_loop_after_a_click_fails_the_check_and_the_next_one_runs(app: str, soon: None, tmp_path: Path) -> None:
    looped, right = await _run(app, _check("after-a-click", EDIT, A_MOMENT, FILL, SAVE), _check("right", EDIT, FILL, SAVE), artifacts=tmp_path)
    assert not looped.passed and not looped.blocked and not looped.outcomes
    # What waited, and the step that started the loop: a repair begins with the second.
    assert looped.summary().startswith("Could not perform step 4 'fill ") and "in an endless loop; before that came step 2 'click button \"Edit\"'" in looped.summary()
    assert not looped.in_doubt() and not looped.limited and not looped.missing_target and not looped.near
    assert right.passed and right.screenshot, right.summary()


async def test_a_loop_while_the_page_loads(app: str, soon: None) -> None:
    [looped] = await _run(app, _check("while-it-loads", EDIT))
    assert looped.summary().startswith("Could not perform step 1 ") and "the page stopped answering" in looped.summary(), looped.summary()


async def test_a_loop_that_starts_when_all_was_seen_is_no_pass(app: str, soon: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "Saved" was there, and nobody can use the page any more. It shows when its picture is taken."""
    capture, seen = CheckRunner._capture_evidence, list[bool]()

    async def loops_first(self: CheckRunner, context: Any, page: Any, result: CheckResult, *rest: Any) -> None:
        seen.append(result.passed)
        await page.evaluate("setTimeout(loop, 0)")
        await capture(self, context, page, result, *rest)

    monkeypatch.setattr(CheckRunner, "_capture_evidence", loops_first)
    [looped] = await _run(app, _check("right", SAVE), artifacts=tmp_path)
    assert seen == [True] and not looped.passed and not looped.outcomes and not looped.screenshot
    assert looped.summary().startswith("Could not perform what the page should show after the steps (the page stopped answering"), looped.summary()


async def test_a_page_that_is_busy_for_some_seconds_is_judged_as_before(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck, "ASKED_AFTER", 0.1)
    [result] = await _run(app, _check("busy", EDIT, {"action": "wait", "value": "1000"}, FILL, SAVE))
    assert result.passed, result.summary()


async def test_what_goes_wrong_beside_it_is_passed_on() -> None:
    with pytest.raises(ValueError, match="its own"):
        async with stuck.answering(SimpleNamespace(pages=[])):
            raise ValueError("its own")


async def test_the_sign_in_and_the_first_look_end_too(app: str, soon: None) -> None:
    async def sign_in() -> str:
        with pytest.raises(SignInError) as refused:
            await CheckRunner().sign_in(app, "/after-a-click.html", _check("after-a-click", EDIT, A_MOMENT, FILL, SAVE))
        return str(refused.value)

    began = time.monotonic()
    said, seen = await _ends(asyncio.gather(sign_in(), PlaywrightObserver().observe(f"{app}while-it-loads.html", timeout=3.0)))
    assert "the page stopped answering" in said
    assert not seen.success and (seen.error or "").startswith("the page stopped answering")
    assert time.monotonic() - began < 80
