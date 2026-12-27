"""The last look at an expectation is one that began when its time was over (#544).

A look asks the page several times, and the browser answers nothing while the next page is on its way. A page that arrives
between two of the questions was said to have the text and not to show it, and that was the verdict when the time had run out.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.verification import runner as runner_module
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio
PAGE = '<!doctype html><title>Loans</title><h1>Loans</h1><p role="status" id="said"></p>'
SAVED = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"text": "Saved"}}]})
TIME = 0.6


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def test_a_page_that_changes_in_the_middle_of_the_last_look_is_looked_at_again(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    shown, first_seen, asked, came = runner_module._shown, runner_module._first_seen, list[Any](), list[bool]()

    async def look(page: Any, loc: Any) -> Any:
        asked.clear()
        return await shown(page, loc)

    async def and_then_the_page_comes(loc: Any) -> Any:
        """Neither what is called so nor what holds the name is in sight. The time runs out, and "Saved" is there when the look
        asks whether there is one at all."""
        seen = await first_seen(loc)
        asked.append(loc)
        if len(asked) == 2 and not came:
            came.append(True)
            await asyncio.sleep(TIME + 0.2)
            await loc.page.evaluate("said.textContent = 'Saved'")
        return seen

    monkeypatch.setattr(runner_module, "_shown", look)
    monkeypatch.setattr(runner_module, "_first_seen", and_then_the_page_comes)
    [result] = await CheckRunner(replay_failed=False, expect_timeout=TIME).run(app, [("c0", SAVED)])
    assert came and result.passed, result.summary()


async def test_what_never_comes_fails_as_before(app: str) -> None:
    began = time.monotonic()
    [result] = await CheckRunner(replay_failed=False, expect_timeout=TIME).run(app, [("c0", SAVED)])
    assert not result.passed and "no matching element" in result.summary()
    assert result.duration_seconds >= TIME and time.monotonic() - began < 60
