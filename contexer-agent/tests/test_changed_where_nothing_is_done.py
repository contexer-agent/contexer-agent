"""A check expects something to have changed on a page where nothing is done (#607).

Seen live: three of four drafted checks opened the start page and expected its letters to change their weight. They had the right one,
``changed`` compared it with itself, and the run sent the code back until its attempts were used up.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.itself import NEVER_CHANGES
from contexer.contract.kinds import cannot_pass, in_short, none_can_pass
from contexer.contract.lint import check_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.verification.checks import Check
from tests import test_checks_no_app_can_pass as runs
from tests.test_checks_no_app_can_pass import project as project  # noqa: PLC0414 - the fixture

GOAL = "The start page shows our web address in bold letters 72 pixels high, as one word on a single line"
OPEN = {"action": "goto", "value": "/"}
WAIT = {"action": "wait", "value": "500"}
PRESS = {"action": "click", "target": {"role": "button", "name": "Dark mode"}}
ADDRESS = {"text": "contexer.dev"}
WEIGHT = {"kind": "css", "target": ADDRESS, "property": "font-weight"}
SEEN = {"kind": "visible", "target": ADDRESS}


def _check(*steps: dict[str, Any], expect: list[dict[str, Any]]) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": expect})


BOLD = _check(OPEN, expect=[{**WEIGHT, "changed": True}, SEEN])


def _flagged(check: Check, goal: str = GOAL, description: str = "") -> bool:
    return any(NEVER_CHANGES in flag for flag in check_flags(check, description, goal=goal))


def _contract(check: Check, goal: str = GOAL) -> Contract:
    return Contract.model_validate({"id": "x", "goal": goal, "criteria": [{"id": "bold", "description": "The address is bold", "check": check}]})


@pytest.mark.parametrize(
    "expectation",
    [
        {**WEIGHT, "changed": True},
        {**WEIGHT, "changed": True, "equals": "700"},
        {"kind": "text", "target": {"test_id": "left"}, "changed": True},
        {"kind": "value", "target": {"label": "Name"}, "changed": True},
    ],
)
@pytest.mark.parametrize("steps", [[], [OPEN], [OPEN, {"action": "goto", "value": "/about"}], [OPEN, WAIT]])
def test_a_change_that_nothing_makes_is_flagged(expectation: dict[str, Any], steps: list[dict[str, Any]]) -> None:
    check = _check(*steps, expect=[expectation])
    assert _flagged(check)
    assert bool(cannot_pass(_contract(check))) == (WAIT not in steps)  # what it waits for may come by itself


RIGHT = {
    "a press": (_check(OPEN, PRESS, expect=[{**WEIGHT, "changed": True}]), GOAL),
    "a press and a text": (_check(PRESS, expect=[{"kind": "text", "target": {"test_id": "left"}, "changed": True}]), GOAL),
    "a hover": (_check({"action": "hover", "target": ADDRESS}, expect=[{**WEIGHT, "changed": True}]), GOAL),
    "a key": (_check({"action": "press", "value": "d"}, expect=[{**WEIGHT, "changed": True}]), GOAL),
    "typing": (_check({"action": "fill", "target": {"label": "Name"}, "value": "Jo"}, expect=[{"kind": "text", "target": {"test_id": "hi"}, "changed": True}]), GOAL),
    "a choice": (_check({"action": "select", "target": {"label": "Unit"}, "value": "kg"}, expect=[{"kind": "value", "target": {"label": "Amount"}, "changed": True}]), GOAL),
    "a request": (_check({"action": "request", "value": "POST /api/add"}, expect=[{"kind": "text", "target": {"test_id": "n"}, "changed": True}]), GOAL),
    "the value itself": (_check(OPEN, expect=[{**WEIGHT, "equals": "700"}]), GOAL),
    "it stays the same": (_check(OPEN, expect=[{**WEIGHT, "changed": False}]), GOAL),
    "a clock": (_check(OPEN, expect=[{"kind": "text", "target": {"role": "timer"}, "changed": True}]), "A clock in the header shows the time"),
    "a countdown": (_check(OPEN, WAIT, expect=[{"kind": "text", "target": {"test_id": "t"}, "changed": True}]), "The page counts down to the launch"),
    "every second": (_check(OPEN, expect=[{"kind": "text", "target": {"test_id": "t"}, "changed": True}]), "The price is fetched anew every 5 seconds"),
    "an animation": (_check(OPEN, expect=[{"kind": "css", "target": ADDRESS, "property": "opacity", "changed": True}]), "The headline fades in"),
    "a carousel": (_check(OPEN, WAIT, expect=[{"kind": "text", "target": {"test_id": "slide"}, "changed": True}]), "A carousel of quotes on the start page"),
}


@pytest.mark.parametrize("name", RIGHT)
def test_a_right_check_has_no_such_flag(name: str) -> None:
    check, goal = RIGHT[name]
    assert not _flagged(check, goal) and not cannot_pass(_contract(check, goal))


def test_the_check_may_say_itself_that_it_goes_on_alone() -> None:
    check = _check(OPEN, expect=[{"kind": "text", "target": {"test_id": "t"}, "changed": True}])
    assert not _flagged(check, "Show the time", "The clock ticks")


def test_a_page_that_loads_does_not_go_on_by_itself() -> None:
    assert _flagged(BOLD, GOAL, "The page loads with the address in bold")


def test_it_is_counted_once_and_named_alone() -> None:
    found = in_short(_contract(BOLD))
    assert [one.checks for one in found.cannot_pass] == [["bold"]] and (found.others, found.together) == (0, 0)
    assert none_can_pass(found.cannot_pass) == "no correct app can pass [bold] as it is written, as far as code can tell"


def test_it_goes_back_once_and_only_the_value_itself_is_taken() -> None:
    drafts = [("bold", "The address is bold", BOLD)]
    [note] = [note for note in notes(GOAL, drafts) if NEVER_CHANGES in note.flag]
    asked = ask_text([note], drafts, str)
    assert '"equals": "72px"' in asked and "the same steps" in asked

    def answer(*expect: dict[str, Any], steps: tuple[dict[str, Any], ...] = (OPEN,)) -> Check:
        return _check(*steps, expect=list(expect))

    for right in (answer({**WEIGHT, "matches": "^([6-9]00|bold)$"}, SEEN), answer(SEEN, {**WEIGHT, "equals": "700"})):
        assert settle(GOAL, drafts, [("bold", "", right)])[0][2] == right
    for wrong in (
        answer(SEEN),  # left out
        answer({**WEIGHT, "equals": "700"}),  # and the other one lost
        answer({**WEIGHT, "matches": ".*"}, SEEN),
        answer({**WEIGHT, "property": "color", "equals": "red"}, SEEN),
        answer({**WEIGHT, "target": {"text": "Home"}, "equals": "700"}, SEEN),
        answer({**WEIGHT, "equals": "700"}, SEEN, steps=(OPEN, PRESS)),
    ):
        assert settle(GOAL, drafts, [("bold", "", wrong)]) == drafts


def test_yes_stops_before_the_coding_turn_when_the_model_keeps_it(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    title = {"kind": "css", "target": {"role": "heading", "name": "Todo"}, "property": "font-weight", "changed": True}
    model = runs._drafter(monkeypatch, {"bold-title": {"steps": [OPEN], "expect": [title]}})
    result = runs._run(project, "The title of the todo list is bold", "--yes")
    out = runs._plain(result.output)
    assert len(model.seen["intent"]) >= 2, out
    assert result.exit_code == 2 and not runs._coded(project), out
    said = out[out.index("Not approved") :]
    assert "no correct app can pass [bold-title] as it is written" in said and "--approve-anyway" in said
