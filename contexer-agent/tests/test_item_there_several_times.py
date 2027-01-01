"""A drafted check acts in an item that the page has several times (#604).

Seen live: a list kept the entries of earlier runs, one of them nine times. No check could run, and the run paid for a repair of
an app that was right.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from contexer.agents import ScriptedAgent
from contexer.contract.lint import check_flags
from contexer.contract.samename import SEVERAL, items_there_several_times
from contexer.contract.sendback import ask_text, notes, settle
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.verification import says
from contexer.verification.checks import Check, Locator
from contexer.verification.runner import _scopes
from tests.fakes import AgentScript, submit
from tests.loop_helpers import fast_runner

GOAL = 'Each entry gets a button "Mark as resolved". Pressed, the entry says "Resolved".'
SEEN = """- main:
  - textbox "Note"
  - button "Add"
  - list:
    - listitem:
      - paragraph: cold
      - button "Delete cold"
    - listitem:
      - paragraph: cold
      - button "Delete cold"
    - listitem: warm
    - listitem: warm hands
    - listitem: dry eyes
    - listitem: dry skin"""


def _item(name: str, role: str = "listitem") -> dict[str, Any]:
    return {"role": role, "name": name}


def _press(name: str, **within: Any) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": "Mark as resolved", "within": {**_item(name), **within}}}


def _marked(name: str) -> dict[str, Any]:
    return {"kind": "count", "target": {"text": "Resolved"}, "min": 1, "within": _item(name)}


def _check(name: str, *before: dict[str, Any], **more: Any) -> Check:
    return Check.model_validate({"steps": [*before, _press(name)], "expect": [_marked(name)], **more})


ADDS = [{"action": "fill", "target": {"label": "Note"}, "value": "q7k3v cold"}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def test_an_item_that_is_there_twice_is_flagged_with_the_number() -> None:
    assert items_there_several_times(_check("cold"), SEEN) == {'listitem "cold"': 2}
    again = [{**ADDS[0], "value": "cold"}, ADDS[1]]
    assert items_there_several_times(_check("cold", *again), SEEN) == {'listitem "cold"': 2}  # one more of that name does not help
    [flag] = [flag for flag in check_flags(_check("cold"), seen=SEEN, goal=GOAL) if SEVERAL in flag]
    assert flag.startswith('listitem "cold": 2 items')
    assert items_there_several_times(_check("dry"), SEEN) == {'listitem "dry"': 2}  # nothing is called exactly that, and two hold it


@pytest.mark.parametrize(
    "check",
    [
        _check("warm"),  # one is called exactly that
        _check("dry eyes"),
        _check("hot"),
        _check("q7k3v cold", *ADDS),
        _check("cold", {"action": "fill", "target": {"label": "Search"}, "value": "today"}),  # the list may be another one now
        _check("cold", login=False),
        _check("cold", {"action": "fill", "target": {"label": "Search"}, "value": "cold"}),
        Check.model_validate({"steps": [_press("cold", under="Today")], "expect": [{"kind": "no_errors"}]}),
        Check.model_validate({"steps": [], "expect": [{"kind": "visible", "target": _item("cold")}]}),
    ],
)
def test_nothing_is_said_where_one_is_meant_or_the_page_is_not_known(check: Check) -> None:
    assert items_there_several_times(check, SEEN) == {} and items_there_several_times(check, None) == {}


HEADED = """- main:
  - heading "Today" [level=2]
  - paragraph: 3 logged.
  - list:
    - listitem:
      - paragraph: cold
      - button "Delete cold"
    - listitem:
      - paragraph: cold
      - button "Delete cold"
  - heading "Earlier" [level=2]
  - list:
    - listitem:
      - paragraph: cold
    - listitem:
      - paragraph: flu"""


# Each list has the item once, and no heading says where the second begins.
BETWEEN = """- main:
  - heading "Today" [level=2]
  - list:
    - listitem:
      - paragraph: cold
  - LINE
  - list:
    - listitem:
      - paragraph: cold"""
# Two titles side by side, and then their two lists.
GRID = """- main:
  - heading "Today" [level=2]
  - heading "Later" [level=2]
  - list:
    - listitem:
      - paragraph: cold
  - list:
    - listitem:
      - paragraph: cold"""
FILTERED = HEADED.replace("  - paragraph: 3 logged.\n", '  - paragraph: 3 logged in the last 7 days.\n  - checkbox "Show only open"\n  - text: Show only open\n')


def test_a_filter_above_the_list_does_not_hide_that_the_item_is_there_twice() -> None:
    assert items_there_several_times(_under("cold", "Today"), FILTERED) == {'listitem "cold" under "Today"': 2}


def test_an_item_that_is_twice_under_the_heading_it_is_named_with_is_flagged() -> None:
    assert items_there_several_times(_under("cold", "Today"), HEADED) == {'listitem "cold" under "Today"': 2}
    for name, heading, page in (
        ("cold", "Earlier", HEADED),
        ("flu", "Today", HEADED),
        ("cold", "Tomorrow", HEADED),
        ("cold", "Today", HEADED.replace("Earlier", "Today")),  # two headings say it: that is another fault
        *(("cold", "Today", BETWEEN.replace("LINE", line)) for line in ("text: Stopped", 'button "Stopped"', "paragraph: Stopped", 'region "Stopped":', "separator")),
        ("cold", "Today", BETWEEN.replace("  - LINE\n", "")),  # the second list is in a section that an outline does not say
        ("cold", "Later", GRID),
        ("cold", "Later", GRID.replace("  - list:", "  - paragraph: 3 logged.\n  - list:", 1).replace('  - heading "Later"', '  - paragraph: 3 logged.\n  - heading "Later"')),
        ("cold", "Today", GRID),
        ("cold", "Today", HEADED.replace("3 logged.", "No entries yet.")),
        ("cold", "Earlier", HEADED.replace("  - list:\n    - listitem:\n      - paragraph: cold\n    - listitem:\n      - paragraph: flu", "")),
    ):
        assert items_there_several_times(_under(name, heading), page) == {}, (name, heading)


def _under(name: str, heading: str) -> Check:
    return Check.model_validate({"steps": [_press(name, under=heading)], "expect": [{"kind": "no_errors"}]})


def test_it_goes_back_once_and_only_a_check_with_an_item_of_its_own_is_taken() -> None:
    drafts = [("marks", "Pressing it marks the entry", _check("cold"))]
    [note] = [note for note in notes(GOAL, drafts, SEEN) if SEVERAL in note.flag]
    assert note.rewrite and "q7k3v" in ask_text([note], drafts, str)
    assert not [note for note in notes(GOAL, drafts, SEEN, corrected=True) if SEVERAL in note.flag]
    own = _check("q7k3v cold", *ADDS)
    assert settle(GOAL, drafts, [("marks", "", own)], SEEN)[0][2] == own
    late = Check.model_validate({"steps": [_press("q7k3v cold"), *ADDS], "expect": [_marked("q7k3v cold")]})
    less = Check.model_validate({"steps": [*ADDS, _press("q7k3v cold")], "expect": [{"kind": "visible", "target": _item("q7k3v cold")}]})
    for wrong in (_check("dry", *ADDS), _check("cold", *ADDS), late, less, Check.model_validate({"steps": ADDS, "expect": [{"kind": "no_errors"}]})):
        assert settle(GOAL, drafts, [("marks", "", wrong)], SEEN) == drafts


def test_a_text_that_is_the_items_name_is_called_as_the_item_of_its_own() -> None:
    def hides(name: str, **gone: Any) -> Check:
        return Check.model_validate({"steps": [*(ADDS if name != "cold" else []), _press(name)], "expect": [{"kind": "count", "target": {"text": name}, **gone}]})

    drafts = [("hides", "A resolved entry is hidden", hides("cold", min=0))]
    for right in (hides("q7k3v cold", max=0), hides("q7k3v cold", min=0)):
        assert settle(GOAL, drafts, [("hides", "", right)], SEEN)[0][2] == right
    other = hides("q7k3v cold", max=0).model_copy(update={"expect": hides("dry", max=0).expect})
    assert settle(GOAL, drafts, [("hides", "", other)], SEEN) == drafts


def test_an_answer_is_not_taken_for_another_old_item_or_a_name_that_says_the_result() -> None:
    drafts = [("marks", "Pressing it marks the entry", _check("cold"))]
    note, add = ADDS

    def typed(value: str) -> dict[str, Any]:
        return {**note, "value": value}

    for wrong in (
        _check("dry skin", typed("skin"), add),
        _check("dry eyes", typed("dry eyes"), add),
        _check("dry eyes", typed("e"), add),
        _check("cold", typed("cold"), add),
        _check("q7k3v cold", typed("q7k3v cold")),  # typed and never added
        _check("q7k3v Resolved", typed("q7k3v Resolved"), add),
    ):
        assert settle(GOAL, drafts, [("marks", "", wrong)], SEEN) == drafts


def test_a_goal_about_what_is_there_twice_is_not_flagged() -> None:
    for goal in ("The list shows each entry twice.", "Show every entry once.", "Remove the duplicate entries."):
        assert items_there_several_times(_check("cold"), SEEN, goal) == {}
    assert items_there_several_times(_check("cold"), SEEN, "Once an entry is resolved, it says so.")


PRESS = "<button>Mark as resolved</button>"
LISTS = {
    "a paragraph in each": f"<ul><li><p>cold</p>{PRESS}</li><li><p>cold</p>{PRESS}</li></ul>",
    "a day before the name": f"<ul><li><p>Today</p><p>cold</p>{PRESS}</li><li><p>Monday</p><p>cold</p>{PRESS}</li></ul>",
    "text only": "<ul><li>cold</li><li>cold</li></ul>",
    "rows": "<table><tr><td>cold</td><td>3</td></tr><tr><td>cold feet</td><td>3</td></tr></table>",
    "cards": "<article><h3>cold</h3><p>x</p></article><article><h3>cold</h3><p>y</p></article>",
    "a word in a sentence": "<ul><li>A <b>cold</b> day</li><li>One cold</li></ul>",
    "one named, another says it": f'<ul><li aria-label="cold"><p>x</p>{PRESS}</li><li aria-label="flu"><p>cold</p>{PRESS}</li></ul>',
    "a note under another name": f"<ul><li><h3>cold</h3>{PRESS}</li><li><h3>flu</h3><p>cold</p>{PRESS}</li></ul>",
    "a longer name": f"<ul><li><p>cold</p>{PRESS}</li><li><p>cold feet</p>{PRESS}</li></ul>",
    "a longer text": "<ul><li>cold</li><li>cold feet</li></ul>",
    "one with a button": f"<ul><li>cold</li><li>cold {PRESS}</li></ul>",
    "a button that names another": "<ul><li><p>flu</p><button>Delete cold</button></li><li><p>cold</p><button>Delete</button></li></ul>",
    "a list in an item": f"<ul><li>Work<ul><li>cold {PRESS}</li></ul></li></ul>",
}


@pytest.mark.anyio
async def test_what_is_flagged_is_several_for_the_replay_too() -> None:
    """The outline of a page says less than the page: the flag may miss some, and must not be wrong."""
    async with async_playwright() as playwright:
        await says.register(playwright)
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        flagged = []
        for name, body in LISTS.items():
            await page.set_content(body)
            role = "row" if "<table" in body else "article" if "<article" in body else "listitem"
            check = Check.model_validate({"steps": [{"action": "click", "target": {"role": "button", "name": "x", "within": _item("cold", role)}}], "expect": [{"kind": "no_errors"}]})
            said = items_there_several_times(check, await page.locator("body").aria_snapshot())
            found = len(await _scopes(page, Locator.model_validate(_item("cold", role))))
            assert not said or [*said.values()] == [found], name
            flagged += [name] if said else []
        await browser.close()
    assert flagged == list(LISTS)[:6]


PAGE = """<!doctype html><title>Log</title><link rel="icon" href="data:,"><h1>Log</h1><ul>__ITEMS__</ul><script>
for (const b of document.querySelectorAll("button")) b.onclick = () => { b.insertAdjacentHTML("beforebegin", " <b>Resolved</b>"); };
</script>"""
BUTTON = "<button>Mark as resolved</button>"


def _items(*names: str, button: str = BUTTON) -> str:
    return PAGE.replace("__ITEMS__", "".join(f"<li><p>{name}</p>{button}</li>" for name in names))


async def _run(root: Path, found: str, built: list[str], given: Check | None = None) -> tuple[Any, ScriptedAgent]:
    root.mkdir()
    (root / "index.html").write_text(found, encoding="utf-8")
    check = {"id": "marks", "description": "Pressing it marks the entry", "check": (given or _check("cold")).model_dump(exclude_none=True)}
    model = AgentScript(intent=[submit(behaviours=["An entry can be marked"], checks=[check])] * 4)
    agent = ScriptedAgent([{"index.html": page} for page in built])
    run = GraphController(root, agent, RunSettings(max_repair_rounds=2, review=False), runner=fast_runner(), model=model, ask=lambda _request: {"approve": True})
    return await run.run_goal(GOAL), agent


@pytest.mark.anyio
async def test_no_coding_turn_is_spent_on_items_that_were_there_before(tmp_path: Path) -> None:
    outcome, agent = await _run(tmp_path / "app", _items("cold", "cold", button=""), [_items("cold", "cold")] * 3)
    assert len(agent.prompts) == 1 and outcome.terminal == "needs_human", outcome.reason
    assert len(outcome.doubted_checks) == 1 and "several times, and had before the change" in outcome.reason
    assert outcome.final.decision.verified == 0


@pytest.mark.anyio
async def test_an_item_the_change_drew_twice_is_repaired(tmp_path: Path) -> None:
    outcome, agent = await _run(tmp_path / "app", _items("cold", button=""), [_items("cold", "cold"), _items("cold")])
    assert len(agent.prompts) == 2 and outcome.terminal == "succeeded", outcome.reason


@pytest.mark.anyio
async def test_a_fault_beside_such_an_item_is_repaired(tmp_path: Path) -> None:
    """The button in "flu" does nothing, and that is what fails. That "cold" is there twice is not all that is wrong."""
    check = Check.model_validate({"steps": [_press("flu")], "expect": [_marked("flu"), {"kind": "hidden", "target": {"text": "Resolved", "within": _item("cold")}}]})
    names = ("cold", "cold", "flu")
    dead = _items(*names).replace('b.insertAdjacentHTML("beforebegin", " <b>Resolved</b>");', "")
    _outcome, agent = await _run(tmp_path / "app", _items(*names, button=""), [dead, dead, dead], check)
    assert len(agent.prompts) > 1
