"""What is said of several elements of one name is true on a page that is slow to answer, too (#570).

A place had 0.3 s for the answer and a name 0.5 s. Without one the sentence said "the first under no heading" of an element
that stands under one, to the person and to the coding agent that repairs.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Locator, async_playwright

from contexer.verification import near
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult
from contexer.verification.near import placed, places
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

BUSY = "void setTimeout(() => { const until = performance.now() + 700; while (performance.now() < until); })"
PAGE = """<!doctype html><title>x</title><link rel="icon" href="data:,">
<h2>Loans</h2><button>Edit</button><h2>Savings</h2><button>Edit</button>
<ul><li>Lunch <select><option>Food</option><option>Rent</option></select></li></ul>"""
A, B, NONE = ("Loans", ""), ("Savings", ""), ("", "")


async def _judged(site: Path, monkeypatch: pytest.MonkeyPatch, *steps: dict[str, Any], expect: dict[str, Any]) -> CheckResult:
    """The page is busy for 0.7 s from each question for a name or a place on."""
    ask = Locator.evaluate

    async def asked(self: Locator, script: str, *args: Any, **options: Any) -> Any:
        if script in (near._PLACE_JS, runner_module._NAME_SCRIPT):
            await self.page.evaluate(BUSY)
        return await ask(self, script, *args, **options)

    monkeypatch.setattr(Locator, "evaluate", asked)
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": [expect]})
    with StaticAppServer(site) as server:
        [result] = await CheckRunner(replay_failed=False, expect_timeout=0.5).run(server.url, [("c0", check)])
    return result


async def test_the_places_of_several_elements_are_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    click = {"action": "click", "target": {"role": "button", "name": "Edit"}}
    result = await _judged(tmp_path, monkeypatch, click, expect={"kind": "visible", "target": {"text": "Loans"}})
    assert result.passed and 'the first under "Loans", the second under "Savings"' in result.ambiguous[0], result.ambiguous


async def test_the_name_of_the_item_that_only_offers_a_text_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = await _judged(tmp_path, monkeypatch, expect={"kind": "visible", "target": {"role": "listitem", "name": "Rent"}})
    assert not result.passed and 'an option of a closed dropdown in listitem "Lunch' in result.summary(), result.summary()


def test_nothing_is_said_of_a_place_that_was_not_read() -> None:
    assert placed([None, B], 2) == 'the second under "Savings", and 1 more'
    assert placed([A, None, NONE], 5) == 'the first under "Loans", the third under no heading, and 3 more'
    assert placed([A, None], 2) == 'the first under "Loans", and 1 more'  # not "all": of one of them it is not known
    assert placed([None, None], 2) == "" == placed([None, NONE], 2)


async def test_an_element_that_went_away_is_not_waited_for() -> None:
    async with async_playwright() as driver:
        browser = await driver.chromium.launch()
        page = await browser.new_page()
        await page.set_content(PAGE)
        began, edits = time.monotonic(), page.get_by_role("button", name="Edit")
        said = await places([edits.nth(0), edits.nth(7), page.locator("#gone")])
        took = time.monotonic() - began
        gone = await runner_module._called(page.locator("#gone"), Check.model_validate({"steps": [{"action": "click", "target": {"role": "button", "name": "Edit"}}], "expect": [{"kind": "no_errors"}]}).steps[0].target)  # type: ignore[arg-type]
        await browser.close()
    assert said == 'the first under "Loans", and 2 more' and gone == "button with another name" and took < 3.5, (said, gone, took)  # 4 s when both are waited for
