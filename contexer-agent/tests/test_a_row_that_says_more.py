"""A row under a heading that says more after a step, while another list still says its name alone (#489).

Seen live: the medicine in "Current medicines" said "Atorvastatin 20 mg 20 left" once the count was saved, the row in
"Today's medicines" still said "Atorvastatin 20 mg", and five right checks of five failed on a right app. Each wrong app
here is one a check must not pass on because a longer name was taken for the row.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

NOW, STOPPED, NAME = "Current medicines", "Stopped medicines", "Atorvastatin 20 mg"
REFUSED = "another item on the page says exactly that, and the one here more"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# `kept` is what the app stores: per medicine its name, its dose and what stands after them. GAP is what stands between two
# elements in the page's code: nothing, as React writes them, or a space.
APP = """<!doctype html><html><head><meta charset="utf-8"><title>x</title><link rel="icon" href="data:,"></head><body>
<h2>Today's medicines</h2><ul><li>08:00 <p>Atorvastatin <span>20 mg</span></p>GAP<button>Skip</button></li></ul>
<h2>Current medicines</h2><ul id="now"></ul>
<h2>Stopped medicines</h2><ul id="stopped"></ul>
<script>
const first = {now: START, stopped: STOPPED_ONES};
const kept = JSON.parse(localStorage.getItem(location.pathname) || "null") || first;
const line = (one) => `<p>${one.name} <span>${one.dose}</span>${one.left === undefined ? "" : `GAP<span class="gap">${one.left} left</span>`}${one.low ? "GAP<b>Running low</b>" : ""}</p>`;
const draw = () => {
  for (const list of ["now", "stopped"]) document.getElementById(list).innerHTML = kept[list].map((one, i) => one.message ? `<li>${one.message}</li>`
    : `<li>${line(one)}GAP<p>every day, since Dec 1</p>GAP<label>Tablets left <input type="number"></label><button data-i="${i}">Save</button><button data-stop="${i}">Stop</button></li>`).join("");
};
document.addEventListener("click", (event) => {
  const i = event.target.dataset.i ?? event.target.dataset.stop;
  if (i === undefined) return;
  const rows = kept.now, row = rows[i], value = Number(event.target.closest("li").querySelector("input").value);
  if (event.target.dataset.i !== undefined) { SAVES } else { STOPS }
  localStorage.setItem(location.pathname, JSON.stringify(kept));
  draw();
});
draw();
</script><style>.gap { margin-left: 8px }</style></body></html>"""
ONE: dict[str, Any] = {"name": "Atorvastatin", "dose": "20 mg"}
TWO = {"name": "Bisoprolol", "dose": "5 mg"}
XR = {"name": "Atorvastatin 20 mg XR", "dose": "tablet"}


def app(saves: str, *rows: dict[str, Any], stops: str = "", stopped: list[dict[str, Any]] | None = None, gap: str = " ") -> str:
    return (
        APP.replace("START", json.dumps(list(rows) or [ONE, TWO]))
        .replace("STOPPED_ONES", json.dumps(stopped or []))
        .replace("SAVES", saves)
        .replace("STOPS", stops)
        .replace("GAP", gap)
    )


def row(target: dict[str, Any], heading: str = NOW) -> dict[str, Any]:
    return {**target, "within": {"role": "listitem", "name": NAME, "under": heading}}


def save(value: str) -> list[dict[str, Any]]:
    return [
        {"action": "fill", "target": row({"label": "Tablets left"}), "value": value},
        {"action": "click", "target": row({"role": "button", "name": "Save"})},
    ]


def says(text: str, heading: str = NOW) -> dict[str, Any]:
    return {"kind": "visible", "target": row({"text": text}, heading)}


NOT_LOW = {"kind": "count", "target": {"text": "Running low"}, "within": {"role": "listitem", "name": NAME, "under": NOW}, "max": 0}
RIGHT = "row.left = value; row.low = value <= 7;"


async def _run(site: Path, pages: dict[str, str], checks: dict[str, tuple[str, list[dict[str, Any]], list[dict[str, Any]]]]) -> dict[str, CheckResult]:
    (site / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    for name, body in pages.items():
        (site / f"{name}.html").write_text(body, encoding="utf-8")
    runner = CheckRunner(action_timeout=8.0, expect_timeout=1.0, replay_failed=False)
    asked = [
        (name, Check.model_validate({"steps": [{"action": "goto", "value": f"/{page}.html"}, *steps], "expect": expect}))
        for name, (page, steps, expect) in checks.items()
    ]
    with StaticAppServer(site) as server:
        results = await runner.run(server.url, asked)
    return {name: result for (name, _), result in zip(asked, results, strict=True)}


@pytest.mark.parametrize("gap", ["", " "], ids=["nothing between", "spaces between"])
async def test_the_row_that_a_step_used_is_found_when_it_says_more(tmp_path: Path, gap: str) -> None:
    """The checks as they were drafted, on the app as it was built."""
    again = {"action": "goto", "value": "/app.html"}
    checks = {
        "says it": ("app", save("20"), [says("20 left"), NOT_LOW]),
        "low at 7": ("app", save("7"), [says("7 left"), says("Running low")]),
        "kept": ("app", [*save("5"), again], [says("5 left"), says("Running low")]),
        # The second save works in the row that says more by then, and it says something else after it.
        "saved twice": ("app", [*save("20"), *save("5")], [says("5 left"), says("Running low")]),
        "saved twice, and opened again": ("app", [*save("5"), again, *save("20")], [says("20 left"), NOT_LOW]),
    }
    results = await _run(tmp_path, {"app": app(RIGHT, gap=gap)}, checks)
    assert {name: result.summary() for name, result in results.items() if not result.passed} == {}


@pytest.mark.parametrize("gap", ["", " "], ids=["nothing between", "spaces between"])
async def test_the_same_app_done_wrong_does_not_pass(tmp_path: Path, gap: str) -> None:
    beside = "kept.now[1 - i].left = value;"
    does = {
        "nothing happens": "",
        "the other row shows it": beside,
        "it never says low": "row.left = value;",
    }
    pages = {f"p{n}": app(saves, gap=gap) for n, saves in enumerate(does.values())}
    checks = {name: (f"p{n}", save("7"), [says("7 left"), says("Running low")]) for n, name in enumerate(does)}
    assert [name for name, result in (await _run(tmp_path, pages, checks)).items() if result.passed] == []


async def test_what_is_not_surely_that_row_is_refused(tmp_path: Path) -> None:
    """Each page has one item, or two, that has the name in it when the row that was used is gone. ``max 0`` holds in every one.

    With nothing between the elements the row of the other list is not seen beside a longer name, and two of these pass (#400).
    """
    gone = "rows.splice(i, 1);"
    pages = {
        "one with a longer name stood beside it": app(gone, ONE, XR),
        "two say it now": app(f"{RIGHT} rows.push({{...row}});"),
        "a message in its place": app("rows[i] = {message: 'Atorvastatin 20 mg removed'};"),
        "another in its place": app("rows[i] = {message: '<p>Bisoprolol 5 mg, not with Atorvastatin 20 mg</p> <button>Save</button>'};"),
    }
    checks = {name: (f"p{n}", save("20"), [NOT_LOW]) for n, name in enumerate(pages)}
    results = await _run(tmp_path, {f"p{n}": body for n, body in enumerate(pages.values())}, checks)
    assert [name for name, result in results.items() if result.passed] == []
    said = {name: REFUSED in result.summary() or "matched 2 elements" in result.summary() for name, result in results.items()}
    assert said == dict.fromkeys(pages, True), {name: result.summary() for name, result in results.items()}


async def test_an_item_never_seen_under_that_heading_is_not_a_longer_name_there(tmp_path: Path) -> None:
    """A dead "Stop": the medicine did not move, and an earlier one in another form stands in the list it should have gone to."""
    earlier = [{**ONE, "left": 0}]
    stop = [{"action": "click", "target": row({"role": "button", "name": "Stop"})}]
    pages = {"dead": app("", stopped=earlier), "moves": app("", stops="kept.stopped = [row]; rows.splice(i, 1);", stopped=earlier)}
    checks = {name: (name, stop, [says("every day", STOPPED)]) for name in pages}
    results = await _run(tmp_path, pages, checks)
    assert {name: result.passed for name, result in results.items()} == {"dead": False, "moves": True}
    assert REFUSED in results["dead"].summary()
