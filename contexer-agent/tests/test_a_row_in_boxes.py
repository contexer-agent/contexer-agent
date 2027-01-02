"""A row under its heading whose cells touch in the page's code, while another list says the name too (#400).

Seen live: a row of today's medicines is a grid of a time, a name and two buttons. React writes no space between them, so the
row said "08:00q7k3v Cardolol 40 mg", the name began inside a word, and a right app failed with "1 elsewhere on the page".
Only what a person sees apart may be told apart: each wrong app and each unclear page here failed before, and still has to.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

DAY, NOW, NAME = "Today's medicines", "Current medicines", "q7k3v Cardolol"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


STYLE = """<style>
.grid { display: grid; grid-template-columns: 3.5rem 1fr auto }
.flex { display: flex; gap: 8px }
.tight { display: flex }
.back { display: flex; flex-direction: row-reverse; justify-content: flex-end }
.inline { display: inline-block }
.none { display: none }
</style>"""
# A press on "Taken" marks its own row, a moment later, as an app that asks its server does; the row is drawn anew.
TAKES = """<script>
document.addEventListener("click", (event) => {
  if (event.target.textContent !== "Taken") return;
  const row = event.target.closest("li");
  setTimeout(() => { const now = row.cloneNode(true); now.append(Object.assign(document.createElement("div"), {textContent: "Done"})); row.replaceWith(now); }, 200);
});
</script>"""


def dose(name: str, at: str = "08:00", more: str = "", how: str = "grid") -> str:
    return f'<li class="{how}"><span>{at}</span><span>{name}</span><span><button>Skip</button><button>Taken</button>{more}</span></li>'


CARDOLOL = f"<span>{NAME}</span> <span>40 mg</span>"
BISOPROLOL = "<span>Bisoprolol</span> <span>5 mg</span>"
# The other list has the name in words of its own.
OTHER = f"<li><p>{NAME} <span>40 mg</span></p> <button>Stop</button></li>"


def page(*rows: str, other: str = OTHER, tail: str = "") -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>x</title><link rel="icon" href="data:,">{STYLE}</head><body>'
        f"<section><div><div><h2>{DAY}</h2></div></div><ul>{''.join(rows)}</ul></section>"
        f"<h2>{NOW}</h2><ul>{other}<li><p>Ramipril</p> <button>Stop</button></li></ul>{tail}</body></html>"
    )


def item(name: str = NAME, under: str | None = DAY, role: str = "listitem") -> dict[str, Any]:
    return {"role": role, "name": name} | ({"under": under} if under else {})


def count(text: str, within: dict[str, Any] | None = None, **how: int) -> dict[str, Any]:
    return {"kind": "count", "target": {"text": text}, "within": within or item(), **how}


def press(name: str = "Taken", within: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, "within": within or item()}}


Asked = tuple[str, list[dict[str, Any]], list[dict[str, Any]]]


async def _run(site: Path, checks: dict[str, Asked]) -> dict[str, CheckResult]:
    (site / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    asked = []
    for i, (name, (body, steps, expect)) in enumerate(checks.items()):
        (site / f"p{i}.html").write_text(body, encoding="utf-8")
        asked.append((name, Check.model_validate({"steps": [{"action": "goto", "value": f"/p{i}.html"}, *steps], "expect": expect})))
    runner = CheckRunner(action_timeout=2.0, expect_timeout=1.0, replay_failed=False)
    with StaticAppServer(site) as server:
        results = await runner.run(server.url, asked)
    return {name: result for (name, _), result in zip(asked, results, strict=True)}


def _said(results: dict[str, CheckResult], *, passed: bool) -> dict[str, str]:
    """Those that did not end as they have to."""
    return {name: result.summary() for name, result in results.items() if result.passed != passed}


async def test_a_row_of_boxes_is_read_and_used_under_its_heading(tmp_path: Path) -> None:
    there = [count(NAME, min=1)]
    table = f"<table><tr><td>08:00</td><td>{NAME}</td><td>40 mg</td></tr><tr><td>09:00</td><td>Bisoprolol</td><td>5 mg</td></tr></table>"
    in_a_table = page(dose(BISOPROLOL)).replace(f"<ul>{dose(BISOPROLOL)}</ul>", table)
    rows = {
        "grid": dose(CARDOLOL),
        "flex": dose(CARDOLOL, how="flex"),
        "lines": f"<li><div>08:00</div><div>{NAME}</div><div>40 mg</div></li>",
        "a break": f"<li>08:00<br><b>{NAME}</b><br>40 mg</li>",
        "a button beside it": f"<li><span>{NAME}</span><button>Skip</button></li>",
    }
    results = await _run(tmp_path, {
        **{name: (page(row, dose(BISOPROLOL)), [], [count("Cardolol", min=1)]) for name, row in rows.items()},
        "cells": (in_a_table, [], [count(NAME, item(role="row"), min=1)]),
        "pressed in its row": (
            page(dose(BISOPROLOL, "07:00"), dose(CARDOLOL), tail=TAKES), [press()],
            [count("Done", min=1, max=1), count("Done", item("Bisoprolol"), max=0), count("Done", item(under=NOW), max=0)],
        ),
        "its name comes into another list later": (
            page(dose(CARDOLOL), other="", tail=TAKES + TAKES.replace("const now", f"document.querySelector('h2 + ul').insertAdjacentHTML('beforeend', '<li>{NAME} at 08:00</li>'); return; const now")),
            [press()], [count(NAME, item(under=NOW), min=1), count("Done", min=1, max=1)],
        ),
        "nothing is marked": (page(dose(CARDOLOL)), [], [*there, count("Done", max=0)]),
        "one called more beside it": (page(dose(f"{NAME} XR"), dose(CARDOLOL, more="<i>mine</i>")), [], [count("mine", min=1)]),
        "the one as written is taken first": (
            page(dose(CARDOLOL, more="<i>boxed</i>"), f"<li>08:00 <b>{NAME}</b> <i>as written</i></li>"), [], [count("as written", min=1)],
        ),
    })  # fmt: skip
    assert not _said(results, passed=True)


async def test_what_is_not_surely_the_row_is_not_taken_for_it(tmp_path: Path) -> None:
    room, other = "Room 1", "<li><b>Room 1</b> <button>Book</button></li>"
    booked = [count("Room", item(room), min=1)]

    def rooms(*rows: str) -> str:
        return page(*rows, other=other)

    results = await _run(tmp_path, {
        "another name": (page(dose(BISOPROLOL)), [], [count("Skip", min=1)]),
        "the row is gone and that is no proof": (page(dose(BISOPROLOL)), [], [count("Running low", max=0)]),
        "nor for a hidden": (page(dose(BISOPROLOL)), [], [{"kind": "hidden", "target": {"text": "Running low", "within": item()}}]),
        "one word": (rooms("<li><span>Room 1</span><span>2</span></li>"), [], booked),
        "one word in boxes": (rooms('<li><span class="inline">Room 1</span><span class="inline">2</span></li>'), [], booked),
        "one word in a flex row": (rooms('<li class="tight"><span>Room 1</span><span>2</span></li>'), [], booked),
        "one word the other way round": (rooms('<li class="back"><span>2</span><span>Room 1</span></li>'), [], booked),
        "one word around what is not drawn": (rooms('<li><span>Room 1</span><span class="none">x</span><span>2</span></li>'), [], booked),
        "a letter before it": (rooms('<li class="tight"><span>Bath</span><span>Room 1</span></li>'), [], booked),
        "a longer number": (rooms(dose("Room 12")), [], booked),
        "a longer name": (rooms(dose("Room 1 B")), [], booked),
        "both": (rooms(dose("Room 12"), dose("Room 1 B", "09:00")), [], booked),
        "the front of a longer line": (rooms(dose("Room <b>1</b> <i>closed</i>")), [], booked),
        "no element says just that": (rooms('<li class="flex"><span>08:00</span><span>Room</span><span>1</span><span>B</span></li>'), [], booked),
        "a part of a longer text": (rooms(dose("The Room 1")), [], booked),
        "two rows": (page(dose(CARDOLOL), dose(CARDOLOL, "20:00")), [press()], [count("Skip", min=1)]),
        "a row nobody sees": (page(dose(CARDOLOL, how="none"), dose(BISOPROLOL)), [], [count("Skip", min=1)]),
        "under another heading": (page(dose(CARDOLOL)), [], [count("Skip", item(under="Stopped medicines"), min=1)]),
        "only in the other list": (page(dose(CARDOLOL), other="<li>Ramipril 5 mg</li>"), [], [count("Skip", item(under=NOW), min=1)]),
        "a list in the row has it": (
            page(f'<li class="grid"><span>Morning</span><ul><li class="flex"><span>08:00</span><span>{NAME}</span></li></ul><button>Skip</button></li>'),
            [press("Skip")], [count(NAME, min=1)],
        ),
        "the mark is in the other row": (page(dose(CARDOLOL), dose(BISOPROLOL, more="<i>Low</i>")), [], [count("Low", min=1)]),
        "a mark that should be gone": (page(dose(CARDOLOL, more="<i>Low</i>")), [], [count("Low", max=0)]),
    })  # fmt: skip
    assert not _said(results, passed=False)
    assert 'matched 2 elements under "Today\'s medicines"; "within" has to name one' in results["two rows"].summary()
    for name in ("another name", "one word", "one word in a flex row", "a longer name", "the row is gone and that is no proof"):
        assert 'under the heading "Today\'s medicines" (' in results[name].summary(), name


async def test_the_pages_of_the_issue(tmp_path: Path) -> None:
    """Both kinds of item under two headings; and the wrong app that drops the row whose count was saved (#400, #489)."""
    name = "Atorvastatin 20 mg"
    now = f'<li><p>{name}</p><label>Tablets left <input type="number"></label><button>Save</button></li>'
    xr = '<li><p>Atorvastatin 20 mg XR <span>tablet</span></p><label>Tablets left <input type="number"></label><button>Save</button></li>'
    spaced = f"<li>08:00 {name} <button>Skip</button></li>"
    both, in_day, in_now = page(spaced, other=now), item(name), item(name, NOW)
    drops = "<script>document.addEventListener('click', (e) => { if (e.target.textContent === 'Save') e.target.closest('li').remove(); });</script>"
    saves = [{"action": "fill", "target": {"label": "Tablets left", "within": in_now}, "value": "20"}, press("Save", in_now)]
    right = await _run(tmp_path, {
        "the first": (both, [], [count("Skip", in_day, min=1)]),
        "the second": (both, [], [count("Save", in_now, min=1)]),
        "the count is typed in its own row": (both, saves[:1], [{"kind": "value", "target": {"label": "Tablets left", "within": in_now}, "equals": "20"}]),
    })  # fmt: skip
    assert not _said(right, passed=True)
    wrong = await _run(tmp_path, {
        "the row is dropped": (page(spaced, other=now + xr, tail=drops), saves, [count("Running low", in_now, max=0)]),
        "and no longer one is there": (page(spaced, other=now, tail=drops), saves, [count("Running low", in_now, max=0)]),
        "its time is in the same line": (
            page("<li>Monstera 40 cm <button>Water</button></li>", other="<li><span>Monstera 40 cm</span><span>08:00</span></li>"),
            [], [count("08:00", item("Monstera 40 cm", NOW), min=1)],
        ),
    })  # fmt: skip
    assert not _said(wrong, passed=False)


async def test_another_row_is_not_taken_once_the_first_is_gone(tmp_path: Path) -> None:
    """The step marks its row, the app drops it or calls it something else, and "no mark there" must not be read in the next best row."""
    drops = "<script>document.addEventListener('click', (e) => { const row = e.target.closest('li'); DOES });</script>"
    gone, longer = drops.replace("DOES", "row.remove();"), drops.replace("DOES", f"row.outerHTML = '<li>{NAME} XR 80 mg <button>Taken</button></li>';")
    written, plain = f"<li>08:00 <b>{NAME}</b> <button>Taken</button></li>", f"<li>08:00 {NAME} <button>Stop</button></li>"
    low = [count("Running low", max=0)]
    results = await _run(tmp_path, {
        "as written, then in boxes": (page(written, dose(CARDOLOL), tail=gone), [press()], low),
        "in boxes, then none": (page(dose(CARDOLOL), dose(BISOPROLOL), tail=gone), [press()], low),
        "in boxes, then a longer name as written": (page(dose(CARDOLOL), other=plain, tail=longer), [press()], low),
    })  # fmt: skip
    assert not _said(results, passed=False)
    assert "the one here now says more" in results["in boxes, then a longer name as written"].summary()


async def test_of_two_rows_the_one_that_is_left_is_not_taken(tmp_path: Path) -> None:
    """A step waits for its button, and one of two rows of the name goes meanwhile: nothing tells which was meant (#372)."""
    waits = dose(CARDOLOL).replace("<button>Taken", "<button disabled>Taken")
    goes = "<script>setTimeout(() => { document.querySelector('li').remove(); document.querySelectorAll('button').forEach((b) => { b.disabled = false; }); }, 900);</script>"
    results = await _run(tmp_path, {"one of two": (page(waits, waits.replace("08:00", "20:00"), tail=goes + TAKES), [press()], [count("Done", min=1)])})
    assert not _said(results, passed=False)


async def test_the_failure_is_said_of_the_row_under_the_heading(tmp_path: Path) -> None:
    """A mark too many is the app's fault, whatever the other list says; and of two rows the page does not tell, which is no fault."""
    name = "Pinned Al"
    boxed = page(dose(name, more="<i>Pinned</i>"), other=f"<li><b>{name}</b> x</li>", tail='<input aria-label="Name">')
    typed = [{"action": "fill", "target": {"label": "Name"}, "value": name}]
    results = await _run(tmp_path, {
        "a mark": (boxed, typed, [count("Pinned", item(name), max=0)]),
        "two": (page(dose(CARDOLOL), dose(CARDOLOL, "20:00")), [], [count("Skip", min=1)]),
    })  # fmt: skip
    assert not _said(results, passed=False)
    [mark], [two] = results["a mark"].outcomes, results["two"].outcomes
    assert (mark.by_own_name, mark.not_told, two.not_told) == (False, False, True)


async def test_a_plain_within_is_read_as_before(tmp_path: Path) -> None:
    """Without a heading, the one item that says the name as it is written is taken, and no other is told of."""
    results = await _run(tmp_path, {"the other list": (page(dose(CARDOLOL)), [], [count("Stop", item(under=None), min=1)])})
    assert not _said(results, passed=True)
