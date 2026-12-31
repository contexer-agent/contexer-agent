"""A drafted check acts in an item that the page has several times (#604).

Seen live: a list kept the entries of earlier runs, one of them nine times. No check could run, and the run paid for a repair of
an app that was right.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract.lint import check_flags
from contexer.contract.samename import SEVERAL, items_there_several_times
from contexer.contract.sendback import ask_text, notes, settle
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.verification.checks import Check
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
    - listitem "Entry":
      - paragraph: cold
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
        Check.model_validate({"steps": [_press("cold", under="Today")], "expect": [{"kind": "no_errors"}]}),
        Check.model_validate({"steps": [], "expect": [{"kind": "visible", "target": _item("cold")}]}),
    ],
)
def test_nothing_is_said_where_one_is_meant_or_the_page_is_not_known(check: Check) -> None:
    assert items_there_several_times(check, SEEN) == {} and items_there_several_times(check, None) == {}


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


PAGE = """<!doctype html><title>Log</title><link rel="icon" href="data:,"><h1>Log</h1><ul>__ITEMS__</ul><script>
for (const b of document.querySelectorAll("button")) b.onclick = () => { b.insertAdjacentHTML("beforebegin", " <b>Resolved</b>"); };
</script>"""
BUTTON = "<button>Mark as resolved</button>"


def _items(*names: str, button: str = BUTTON) -> str:
    return PAGE.replace("__ITEMS__", "".join(f"<li><p>{name}</p>{button}</li>" for name in names))


async def _run(root: Path, found: str, built: list[str]) -> tuple[Any, ScriptedAgent]:
    root.mkdir()
    (root / "index.html").write_text(found, encoding="utf-8")
    check = {"id": "marks", "description": "Pressing it marks the entry", "check": _check("cold").model_dump(exclude_none=True)}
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
