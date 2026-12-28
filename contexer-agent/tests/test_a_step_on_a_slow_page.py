"""A step on a page that needs longer than half a second for each answer does what it does on a quick one (#556).

What a row says, whether a box is ticked and whether a button can be used were each asked with half a second for the answer,
and no answer was read as one: a right app failed with "the action did not complete" or "no listitem under the heading".
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import ElementHandle, Locator

from contexer.verification import grown
from contexer.verification import runner as runner_module
from contexer.verification.checks import Check, CheckResult
from contexer.verification.drawn import LONGEST_READ_MS, READ_MS, Patience
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.test_a_row_that_says_more import NOT_LOW, RIGHT, app, row, save, says

pytestmark = pytest.mark.anyio

BUSY = "void setTimeout(() => { const until = performance.now() + 700; while (performance.now() < until); })"
PAGE = """<!doctype html><title>Loans</title><ul>
<li aria-label="Car loan">Car loan <button id="edit" ATTRS>Edit</button> <label><input type="checkbox" BOX> Paid</label></li>
<li aria-label="Car loan (closed)">Car loan (closed) <button onclick="say('the closed one')">Edit</button> <label><input type="checkbox"> Paid</label></li></ul>
<label><input type="checkbox" BOX> Late</label><p role="status">nothing yet</p>
<script>const say = (text) => { document.querySelector("p").textContent = text; }; SCRIPT</script>"""
EDITS = """onclick="say('Car loan is open')\""""
IN_THE_ROW = {"within": {"role": "listitem", "name": "Car loan"}}
EDIT = {"action": "click", "target": {"role": "button", "name": "Edit", **IN_THE_ROW}}
OPEN = {"kind": "text", "target": {"role": "status"}, "contains": "Car loan is open"}


@pytest.fixture
def slow(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Whenever one of these questions is asked, the page is busy for 0.7 s from that moment."""

    def and_busy(owner: Any, name: str, only: tuple[str, ...] = ()) -> None:
        ask = getattr(owner, name)

        async def asked(self: Any, *args: Any, **options: Any) -> Any:
            if not only or args[0] in only:
                frame = self.page if isinstance(self, Locator) else await self.owner_frame()
                await frame.evaluate(BUSY)
            return await ask(self, *args, **options)

        monkeypatch.setattr(owner, name, asked)

    and_busy(Locator, "evaluate", (runner_module._SAYS_JS, grown._SAYS))
    and_busy(Locator, "is_enabled")
    and_busy(Locator, "is_checked")
    and_busy(ElementHandle, "is_checked")
    yield


async def _judged(site: Path, page: str, *steps: dict[str, Any], expect: dict[str, Any], action_timeout: float = 8.0) -> CheckResult:
    (site / "index.html").write_text(page, encoding="utf-8")
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": [expect]})
    with StaticAppServer(site) as server:
        [result] = await CheckRunner(replay_failed=False, action_timeout=action_timeout, expect_timeout=2.0).run(server.url, [("c0", check)])
    return result


def _page(attrs: str = EDITS, box: str = "", script: str = "") -> str:
    return PAGE.replace("ATTRS", attrs).replace("BOX", box).replace("SCRIPT", script)


async def test_the_button_of_a_row_is_pressed(tmp_path: Path, slow: None) -> None:
    result = await _judged(tmp_path, _page(), EDIT, expect=OPEN)
    assert result.passed, result.summary()


async def test_a_button_that_does_nothing_fails_by_what_the_page_shows(tmp_path: Path, slow: None) -> None:
    result = await _judged(tmp_path, _page(attrs=""), EDIT, expect=OPEN)
    assert not result.passed and "nothing yet" in result.summary() and "Timeout" not in result.summary(), result.summary()


async def test_a_button_that_stays_locked_is_said_to_be(tmp_path: Path, slow: None) -> None:
    result = await _judged(tmp_path, _page(attrs="disabled"), EDIT, expect=OPEN, action_timeout=3.0)
    assert not result.passed and "the element is disabled" in result.summary(), result.summary()


async def test_the_other_row_is_not_taken_for_one_that_went_away(tmp_path: Path, slow: None) -> None:
    goes = "setTimeout(() => document.querySelector('li').remove(), 2500);"
    result = await _judged(tmp_path, _page(attrs="disabled", script=goes), EDIT, expect=OPEN, action_timeout=6.0)
    assert not result.passed and "the closed one" not in result.summary() and 'no listitem "Car loan"' in result.summary(), result.summary()


@pytest.mark.parametrize("target", [{"label": "Late"}, {"label": "Paid", **IN_THE_ROW}], ids=["alone", "in a row"])
async def test_a_box_is_ticked_and_one_that_cannot_be_is_said_to_stay(tmp_path: Path, slow: None, target: dict[str, Any]) -> None:
    tick, ticked = {"action": "check", "target": target}, {"kind": "checked", "target": target}
    result = await _judged(tmp_path, _page(), tick, expect=ticked)
    assert result.passed, result.summary()
    result = await _judged(tmp_path, _page(box='onclick="return false"'), tick, expect=ticked, action_timeout=4.0)
    assert not result.passed and "it stayed unchecked" in result.summary(), result.summary()


@pytest.mark.parametrize("ticks", [True, False], ids=["ticked", "stays"])
async def test_what_came_of_the_click_is_read_when_the_time_is_over(tmp_path: Path, ticks: bool) -> None:
    """The box is ticked a moment after the click, and the page is busy then until the step's time is over."""
    later = f"setTimeout(() => {{ const until = performance.now() + 2000; while (performance.now() < until); this.checked = {str(ticks).lower()}; }}, 150)"
    page = _page(box=f'onclick="{later}; return false"')
    tick, ticked = ({**about, "target": {"label": "Late"}} for about in ({"action": "check"}, {"kind": "checked"}))
    result = await _judged(tmp_path, page, tick, expect=ticked, action_timeout=1.5)
    assert result.passed is ticks and (ticks or "it stayed unchecked" in result.summary()), result.summary()


@pytest.mark.parametrize("expect", [says("20 left"), NOT_LOW], ids=["a text in it", "a count in it"])
async def test_a_row_that_says_more_is_found(tmp_path: Path, slow: None, expect: dict[str, Any]) -> None:
    """Each look here takes about 2.5 s, and a step needs two of them."""
    result = await _judged(tmp_path, app(RIGHT), *save("20"), expect=expect, action_timeout=20.0)
    assert result.passed, result.summary()


async def test_a_row_that_does_not_say_more_fails_by_what_it_says(tmp_path: Path, slow: None) -> None:
    result = await _judged(tmp_path, app(""), *save("20"), expect=says("20 left"), action_timeout=20.0)
    assert not result.passed and not result.failed_step, result.summary()
    assert "Timeout" not in result.summary() and "did not complete" not in result.summary(), result.summary()


@pytest.mark.parametrize("again", [True, False], ids=["right", "saves once"])
async def test_what_a_row_said_between_two_steps_is_read(tmp_path: Path, slow: None, again: bool) -> None:
    changed = {"kind": "text", "target": row({"css": ".gap"}), "changed": True}
    saves = RIGHT if again else f"if (row.left === undefined) {{ {RIGHT} }}"
    result = await _judged(tmp_path, app(saves), *save("20"), *save("30"), expect=changed, action_timeout=20.0)
    assert result.passed is again and not result.failed_step, result.summary()
    assert ("20 left" if not again else "30 left") in str(result.outcomes[-1].actual), result.summary()


def test_a_look_waits_longer_only_after_no_answer_and_not_without_end() -> None:
    patience = Patience()
    assert not patience.grows_after("error: the element went away") and patience.ms == READ_MS
    waits = [patience.ms for _ in range(9) if patience.grows_after("Locator.evaluate: Timeout 500ms exceeded.")]
    assert waits == [1000, 2000, 4000] and patience.ms == LONGEST_READ_MS
