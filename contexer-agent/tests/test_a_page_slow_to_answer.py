"""A page that needs longer than half a second for each answer is judged by what it shows (#549).

Its script keeps the page busy over and over, as a chart does on a slow computer. Every look at a text or a box had half a
second, so none of them got an answer, and a right app failed with "Timeout 500ms exceeded". ``visible`` passed there.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio
PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1><p role="status" id="said" style="color: rgb(1, 2, 3)">3 loans</p>
<label><input type="checkbox" checked> Paid</label><button onclick="said.textContent = '4 loans'">Add</button><button>Help</button>
<script>
const busy = (ms) => { const until = performance.now() + ms; while (performance.now() < until); };
(function draw() { busy(700); setTimeout(draw, 0) })();
</script>"""
STATUS = {"target": {"role": "status"}}


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def _judged(app: str, expect: dict[str, Any], *press: str) -> CheckResult:
    steps = [{"action": "goto", "value": "/"}, *({"action": "click", "target": {"role": "button", "name": name}} for name in press)]
    [result] = await CheckRunner(replay_failed=False, action_timeout=30.0).run(app, [("c0", Check.model_validate({"steps": steps, "expect": [expect]}))])
    return result


@pytest.mark.parametrize(
    ("expect", "press"),
    [
        ({"kind": "text", **STATUS, "contains": "3 loans"}, ()),
        ({"kind": "checked", "target": {"role": "checkbox", "name": "Paid"}}, ()),
        ({"kind": "css", **STATUS, "css_property": "color", "equals": "rgb(1, 2, 3)"}, ()),
        ({"kind": "text", **STATUS, "changed": True}, ("Add",)),
    ],
    ids=["a text", "a box", "a style", "a text that changed"],
)
async def test_a_right_app_passes(app: str, expect: dict[str, Any], press: tuple[str, ...]) -> None:
    result = await _judged(app, expect, *press)
    assert result.passed, result.summary()


@pytest.mark.parametrize(
    ("expect", "press"),
    [({"kind": "text", **STATUS, "contains": "5 loans"}, ()), ({"kind": "text", **STATUS, "changed": True}, ("Help",))], ids=["another text", "no change"]
)
async def test_a_wrong_app_fails_by_what_it_shows(app: str, expect: dict[str, Any], press: tuple[str, ...]) -> None:
    result = await _judged(app, expect, *press)
    assert not result.passed and "3 loans" in result.summary() and "Timeout" not in result.summary(), result.summary()
