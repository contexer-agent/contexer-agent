"""A drafted check acts in an item whose name is in two lists of the page, and does not say which (#577, #400)."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.async_api import async_playwright

from contexer.contract.lint import check_flags
from contexer.contract.samename import ADD_ONE, TWO_LISTS, in_two_lists
from contexer.contract.sendback import ask_text, notes, settle
from contexer.verification.checks import Check

GOAL = "Each medicine gets a Refill button that asks for a new pack"
NAME = "Atorvastatin 20 mg"
BOTH = ["Today's medicines", "Current medicines"]


def _page(today: str, current: str = f"<p>{NAME}</p><button>Refill</button>", *, between: str = "") -> str:
    return (
        f"<main><h1>Medicines</h1><h2>Today's medicines</h2><ul><li>{today}</li><li>Metformin</li></ul>"
        f"<h2>Current medicines</h2>{between}<ul><li>{current}</li><li><p>Ramipril 5 mg</p><button>Refill</button></li></ul></main>"
    )


def _item(name: str = NAME, **more: Any) -> dict[str, Any]:
    return {"role": "listitem", "name": name, **more}


def _check(item: dict[str, Any], *before: dict[str, Any], then: dict[str, Any] | None = None, **more: Any) -> Check:
    press = {"action": "click", "target": {"role": "button", "name": "Refill", "within": item}}
    asked = {"kind": "count", "target": {"text": "Asked for"}, "min": 1, "within": then or item}
    return Check.model_validate({"steps": [*before, press], "expect": [asked], **more})


ADDS = [{"action": "fill", "target": {"label": "Medicine"}, "value": "q7k3v pills"}, {"action": "click", "target": {"role": "button", "name": "Add"}}]
# Pages that have the name in both lists.
TWICE = {
    "the same": _page(f"<p>{NAME}</p><button>Skip</button>"),
    "a time before it": _page(f"08:00 {NAME} <button>Skip</button>"),
    "a time of its own": _page(f"<span>08:00 am</span><p>{NAME}</p><button>Skip</button>"),
    "no space before the next element": _page("08:00 <p>Atorvastatin <span>20 mg</span></p><button>Skip</button>"),
    "text only": _page(NAME, NAME),
    "a label beside it": _page(f"08:00 {NAME} <button>Skip</button>", f"<p>{NAME}</p><label>Tablets left <input></label>"),
    "a link": _page(f'<a href="/a">{NAME}</a>'),
}
# Ordinary right checks: a page and the check.
RIGHT = {
    "the heading is named": (TWICE["the same"], _check(_item(under="Current medicines"))),
    "in one list only": (TWICE["the same"], _check(_item("Ramipril 5 mg"))),
    "its own item": (TWICE["the same"], _check(_item("q7k3v pills"), *ADDS)),
    "adds that very name": (TWICE["the same"], _check(_item(), {**ADDS[0], "value": NAME}, ADDS[1])),
    "a longer name in the other": (_page(f"<p>{NAME} XR</p>"), _check(_item())),
    "a name that holds the number": (_page("<p>Room 12</p>", "<p>Room 1</p><button>Refill</button>"), _check(_item("Room 1"))),
    "a dose that ends the same": (_page("<p>2.5 mg</p>", "<p>5 mg</p><button>Refill</button>"), _check(_item("5 mg"))),
    "another thing said of it": (_page(f"<p>Taken: {NAME}</p>"), _check(_item())),
    "a note in another item": (_page(f"<p>Metoprolol</p><p>{NAME}</p>"), _check(_item())),
    "a button that names it": (_page(f"<p>Metoprolol</p><button>{NAME}</button>"), _check(_item())),
    "a person in an entry": (_page("<p>Buy milk and eggs</p>", "<p>Buy milk</p><button>Refill</button>"), _check(_item("Buy milk"))),
    "after a filter": (TWICE["the same"], _check(_item(), {"action": "click", "target": {"role": "button", "name": "Show current"}})),
    "signed out": (TWICE["the same"], _check(_item(), login=False)),
}


async def _outline(*bodies: str) -> list[str]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        found: list[str] = []
        for body in bodies:
            await page.set_content(body)
            found.append(await page.locator("body").aria_snapshot())
        await browser.close()
    return found


def _flags(check: Check, seen: str) -> list[str]:
    return [flag for flag in check_flags(check, seen=seen, goal=GOAL) if TWO_LISTS in flag]


@pytest.mark.anyio
async def test_a_name_in_two_lists_is_flagged_with_both_headings() -> None:
    for name, seen in zip(TWICE, await _outline(*TWICE.values()), strict=True):
        assert in_two_lists(_check(_item()), seen, GOAL) == {f'listitem "{NAME}"': BOTH}, (name, seen)
        [flag] = _flags(_check(_item()), seen)
        assert all(f'"{heading}"' in flag for heading in BOTH)
        assert not [note for note in notes(GOAL, [("refill", "", _check(_item()))], seen) if note.ask == ADD_ONE], name  # one thing is asked


@pytest.mark.anyio
async def test_right_checks_have_no_such_flag() -> None:
    flagged = {
        name: flags
        for (name, (_body, check)), seen in zip(RIGHT.items(), await _outline(*(body for body, _check in RIGHT.values())), strict=True)
        if (flags := _flags(check, seen))
    }
    assert flagged == {} and len(RIGHT) >= 10


@pytest.mark.anyio
async def test_nothing_is_asked_where_the_heading_would_not_settle_it() -> None:
    untitled = _page(f"<p>{NAME}</p>", between="<p>All you take</p>")
    twice = _page(f"<p>{NAME}</p></li><li><p>{NAME}</p>")
    for seen in await _outline(untitled, twice):
        assert _flags(_check(_item()), seen) == []


SEEN = f"""- main:
  - heading "Today's medicines" [level=2]
  - list:
    - listitem:
      - text: 08:00 {NAME}
      - button "Skip"
  - heading "Current medicines" [level=2]
  - list:
    - listitem:
      - paragraph: {NAME}
      - button "Refill"
"""


def test_it_goes_back_once_and_only_the_heading_is_taken() -> None:
    drafts = [("refill", "A pack is asked for", _check(_item()))]
    [note] = [note for note in notes(GOAL, drafts, SEEN) if TWO_LISTS in note.flag]
    asked = ask_text([note], drafts, lambda text: f"<data>{text}</data>")
    assert '<data>listitem "Atorvastatin 20 mg" is on the page under' in asked and '"under"' in asked
    assert not [note for note in notes(GOAL, drafts, SEEN, corrected=True) if TWO_LISTS in note.flag]

    current, today = _item(under="Current medicines"), _item(under="Today's medicines")
    for right in (_check(current), _check(today), _check(today, then=current)):
        assert settle(GOAL, drafts, [("refill", "", right)], SEEN)[0][2] == right
    # What else it changes is not taken with it.
    assert settle(GOAL, drafts, [("refill", "", _check(current, *ADDS))], SEEN)[0][2] == _check(current)
    wrong = {
        "one place only": _check(current, then=_item()),
        "no heading of the page": _check(_item(under="Medicines")),
        "another item": _check(_item("Ramipril 5 mg", under="Current medicines")),
        "as it was": _check(_item()),
        "less expected": Check.model_validate({**_check(current).model_dump(exclude_none=True), "expect": [{"kind": "no_errors"}]}),
    }
    for name, check in wrong.items():
        assert settle(GOAL, drafts, [("refill", "", check)], SEEN) == drafts, name


def test_what_is_expected_in_such_an_item_is_flagged_too() -> None:
    steps = [{"action": "goto", "value": "/"}]
    for expect in (
        {"kind": "visible", "target": {"role": "button", "name": "Refill", "within": _item()}},
        {"kind": "count", "target": {"role": "button", "name": "Refill"}, "min": 1, "within": _item()},
    ):
        assert len(_flags(Check.model_validate({"steps": steps, "expect": [expect]}), SEEN)) == 1


HERE = _item(under="Current medicines")
PRESS = {"action": "click", "target": {"role": "button", "name": "Refill"}}
HEADING = {"kind": "visible", "target": {"role": "heading", "name": "Current medicines"}}


def _with(item: dict[str, Any], *expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    """A check whose steps and expectations look inside ``item``."""
    placed = [{**step, "target": {**step["target"], "within": item}} if "target" in step else step for step in ([PRESS] if steps is None else steps)]
    return Check.model_validate({"steps": placed, "expect": [{**e, "within": item} if e is not HEADING else e for e in expect]})


DOSE = {"action": "fill", "target": {"label": "Dose"}, "value": "40"}
ASKED = {"kind": "visible", "target": {"text": "Asked for"}}
NONE_LEFT = {"kind": "count", "target": {"role": "button", "name": "Refill"}}
GONE = {"kind": "hidden", "target": {"role": "button", "name": "Refill"}}
COLOUR = {"kind": "css", "target": {"text": "Atorvastatin"}, "property": "color"}
OPENS = [{"action": "goto", "value": "/"}]
# What is wrong beside it, the check as it was drafted, and as it may come back.
PAIRS = {
    "a count that any number meets": (_with(_item(), ASKED, {**NONE_LEFT, "min": 0}), _with(HERE, ASKED, {**NONE_LEFT, "max": 0})),
    "the same, and it says that it is gone": (_with(_item(), ASKED, {**NONE_LEFT, "min": 0}), _with(HERE, ASKED, GONE)),
    "a value it typed itself": (
        _with(_item(), ASKED, {"kind": "value", "target": {"label": "Dose"}, "equals": "40"}, steps=[DOSE, PRESS]),
        _with(HERE, ASKED, steps=[DOSE, PRESS]),
    ),
    "a change that nothing makes": (_with(_item(), {**COLOUR, "changed": True}, steps=OPENS), _with(HERE, {**COLOUR, "equals": "rgb(200, 0, 0)"}, steps=OPENS)),
}


@pytest.mark.parametrize("name", PAIRS)
def test_with_another_fault_beside_it_both_are_put_right(name: str) -> None:
    draft, right = PAIRS[name]
    goal = "Each medicine is asked for anew when its pack is empty"
    drafts = [("refill", "A pack is asked for", draft)]
    asked = notes(goal, drafts, SEEN)
    assert len([note for note in asked if note.check_id]) == 2, [note.flag for note in asked]
    assert settle(goal, drafts, [("refill", "", right)], SEEN)[0][2] == right


def test_what_is_gone_from_an_item_under_its_heading_is_enough() -> None:
    """An empty page has no such item under no such heading, and fails it."""
    drafts = [("refill", "A pack is asked for", _with(_item(), GONE))]
    answer = [("refill", "", _with(HERE, GONE, HEADING))]
    assert settle("A pack is asked for anew", drafts, answer, SEEN)[0][2] == _with(HERE, GONE)


SAVES = 'Each medicine has an "Edit" button that opens its values in a form with "Save". Save updates that medicine.'


def test_a_new_check_that_closes_a_gap_is_kept_with_the_flag() -> None:
    """There is no second round in which it could say the heading, and without it nothing would look at what is saved."""
    edit = {"action": "click", "target": {"role": "button", "name": "Edit", "within": _item()}}
    save = {"role": "button", "name": "Save"}
    opens = Check.model_validate({"steps": [*OPENS, edit], "expect": [{"kind": "visible", "target": save}]})
    says = [{"kind": kind, "target": {"text": text, "within": _item()}} for kind, text in (("visible", "40 tablets"), ("hidden", "20 tablets"))]
    seen = SEEN.replace('      - button "Refill"\n', '      - textbox "Dose"\n      - button "Refill"\n')
    saves = Check.model_validate({"steps": [*OPENS, edit, {**DOSE, "value": "40"}, {"action": "click", "target": save}], "expect": says})
    assert seen != SEEN and _flags(saves, seen)
    kept = settle(SAVES, [("opens", "Edit opens the form", opens)], [("saves", "Saving keeps the dose", saves)], seen)
    assert [check_id for check_id, _said, _check in kept] == ["opens", "saves"]
