"""A page that needs longer than half a second for each answer is judged by what it shows (#549).

Its script keeps the page busy over and over, as a chart does on a slow computer. Every look at a text or a box had half a
second, so none of them got an answer, and a right app failed with "Timeout 500ms exceeded". ``visible`` passed there.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.verification import runner as runner_module
from contexer.verification.checks import EXPECT_TIMEOUT, Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio
PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1><p role="status" id="said" style="color: rgb(1, 2, 3)">3 loans</p>
<label><input type="checkbox" checked> Paid</label><button onclick="said.textContent = '4 loans'">Add</button><button>Help</button>
<script>
const busy = (ms) => { const until = performance.now() + ms; while (performance.now() < until); };
DRAWS
</script>"""
ALL_THE_TIME = "(function draw() { busy(700); setTimeout(draw, 0) })();"
STATUS = {"target": {"role": "status"}}
PAID = {"target": {"role": "checkbox", "name": "Paid"}}


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE.replace("DRAWS", ALL_THE_TIME), encoding="utf-8")
    (site / "quiet.html").write_text(PAGE.replace("DRAWS", ""), encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def busy_when_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whenever an element is about to be read, the page is busy for 1.2 s from that moment: a limit of half a second never holds.

    On a page that is busy in turns, whether a question comes early or late in one is luck.
    """
    find = runner_module._expected

    async def and_then_it_is_busy(page: Any, loc: Any, **options: Any) -> Any:
        found = await find(page, loc, **options)
        await found.page.evaluate("void setTimeout(() => busy(1200))")
        return found

    monkeypatch.setattr(runner_module, "_expected", and_then_it_is_busy)


async def _judged(app: str, expect: dict[str, Any], *press: str, page: str = "/", expect_timeout: float = EXPECT_TIMEOUT) -> CheckResult:
    steps = [{"action": "goto", "value": page}, *({"action": "click", "target": {"role": "button", "name": name}} for name in press)]
    [result] = await CheckRunner(replay_failed=False, action_timeout=30.0, expect_timeout=expect_timeout).run(app, [("c0", Check.model_validate({"steps": steps, "expect": [expect]}))])
    return result


CHANGED = {"kind": "text", **STATUS, "changed": True}


@pytest.mark.parametrize(
    ("expect", "press"),
    [
        ({"kind": "text", **STATUS, "contains": "3 loans"}, ()),
        ({"kind": "checked", **PAID}, ()),
        ({"kind": "css", **STATUS, "css_property": "color", "equals": "rgb(1, 2, 3)"}, ()),
        ({"kind": "attribute", **STATUS, "attribute": "id", "equals": "said"}, ()),
        (CHANGED, ("Add",)),
    ],
    ids=["a text", "a box", "a style", "an attribute", "a text that changed"],
)
async def test_what_is_read_late_is_read(app: str, busy_when_read: None, expect: dict[str, Any], press: tuple[str, ...]) -> None:
    result = await _judged(app, expect, *press, page="/quiet.html")
    assert result.passed, result.summary()


@pytest.mark.parametrize(
    ("expect", "press", "shows"),
    [({"kind": "text", **STATUS, "contains": "5 loans"}, (), "3 loans"), ({"kind": "unchecked", **PAID}, (), "got checked"), (CHANGED, ("Help",), "3 loans")],
    ids=["another text", "a ticked box", "no change"],
)
async def test_a_wrong_app_fails_by_what_it_shows(
    app: str, busy_when_read: None, expect: dict[str, Any], press: tuple[str, ...], shows: str
) -> None:
    result = await _judged(app, expect, *press, page="/quiet.html")
    assert not result.passed and shows in result.summary() and "Timeout" not in result.summary(), result.summary()


@pytest.mark.parametrize(
    ("contains", "passes"), [("3 loans", True), ("5 loans", False)], ids=["the text", "another text"]
)
async def test_a_look_that_got_no_answer_does_not_end_the_wait(app: str, busy_when_read: None, contains: str, passes: bool) -> None:
    """The second look begins when the time is over, waits one second and gets none either: the third one reads it."""
    result = await _judged(app, {"kind": "text", **STATUS, "contains": contains}, page="/quiet.html", expect_timeout=0.1)
    assert result.passed is passes and (passes or "3 loans" in result.summary()), result.summary()


@pytest.mark.parametrize(
    ("expect", "press"), [({"kind": "text", **STATUS, "contains": "3 loans"}, ()), (CHANGED, ("Add",))], ids=["a text", "a text that changed"]
)
async def test_a_page_that_is_busy_all_the_time(app: str, expect: dict[str, Any], press: tuple[str, ...]) -> None:
    """One look asks it several things, and takes all of the time that the expectation has."""
    result = await _judged(app, expect, *press)
    assert result.passed, result.summary()
