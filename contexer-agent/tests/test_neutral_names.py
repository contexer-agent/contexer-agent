"""Code gives a check's own data a neutral name; no model answer is taken for it (#321).

The first version sent such a check back to the drafting model and let the names in it change. A review showed
what a model could change with them: the quantity it types from 2 to 0, an invalid address to a valid one, the
item's name to a text another expectation looks for or to an item the page already lists, or to characters a
regular expression reads. Here the scripted model gives those same answers, and none is kept.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract, owndata
from contexer.contract.lint import contract_flags
from contexer.contract.owndata import HELD_BY_NAME, held_by_own_name
from contexer.contract.sendback import Drafted, ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.evidence import RunDir
from contexer.gate.session import VerificationSession
from contexer.verification.checks import Check
from contexer.workflow.criteria import GoalAnalyzer
from tests.fakes import ScriptedChatModel, submit

DRAFTED = Path(__file__).parent / "fixtures" / "drafted_contracts"
GOAL = "Let me star a task with a 'Star' button on each task. A starred task shows a Starred badge and an 'Unstar' button."
STARRED = {"text": "Starred"}


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _fill(value: str, label: str = "Task") -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


def _click(name: str, within: str = "") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **({"within": _item(within)} if within else {})}}


def _one(name: str, **bounds: int) -> dict[str, Any]:
    return {"kind": "count", "target": STARRED, "within": _item(name), **(bounds or {"min": 1, "max": 1})}


def _check(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": [*expect, {"kind": "no_errors"}]})


def _star(name: str, *expect: dict[str, Any], more: tuple[dict[str, Any], ...] = ()) -> Check:
    return _check([_fill(name), *more, _click("Add"), _click("Star", name)], _one(name), *expect)


def _neutral(check: Check, *, goal: str = GOAL, seen: str | None = None, name: str = "c") -> Check:
    [(_id, _said, now)] = owndata.neutral_names(goal, [(name, "what it says", check)], seen)
    return now


def test_the_name_is_changed_everywhere_it_stands_and_nothing_else_is() -> None:
    old = _star(
        "starred-x-one alpha",
        {"kind": "visible", "target": {"text": "1 task saved"}},
        {"kind": "text", "target": {"test_id": "total"}, "equals": "2 items"},
        {"kind": "text", "target": {"test_id": "last"}, "contains": "starred-x-one alpha is starred"},
        more=(_fill("2", "Quantity"), _fill("not-an-email", "Email")),
    )
    new = _neutral(old)
    assert new.model_dump_json() == old.model_dump_json().replace("starred-x-one", "q1")
    assert held_by_own_name(new, GOAL) == []


def test_a_name_of_plain_words_keeps_the_others() -> None:
    new = _neutral(_star("Star the report", {"kind": "visible", "target": {"role": "button", "name": "Unstar", "within": _item("Star the report")}}), goal="Let me star a task.")
    assert new.steps[0].value == "Star the report"  # "Starred" is not in that name: nothing to mend
    star = {"kind": "hidden", "target": {"role": "button", "name": "Star", "within": _item("Star the report")}}
    new = _neutral(_check([_fill("Star the report"), _click("Add"), _click("Star", "Star the report")], star))
    assert new.steps[0].value == "q1 the report"
    assert new.steps[2].target is not None and new.steps[2].target.name == "Star"  # the app's word stays
    [gone, _quiet] = new.expect
    assert gone.target is not None and gone.target.within is not None
    assert (gone.target.name, gone.target.within.name) == ("Star", "q1 the report")


def test_every_check_gets_a_tag_nothing_else_uses() -> None:
    drafts: list[Drafted] = [(f"c{n}", "", _star(f"starred-x-{n} alpha")) for n in range(3)]
    typed = [check.steps[0].value for _i, _d, check in owndata.neutral_names(GOAL, drafts, 'listitem "K1 rope"')]
    assert typed == ["q1 alpha", "z1 alpha", "x1 alpha"]
    # Nor one that is in another typed value, in what the page shows, or in what an expectation looks for.
    taken = _star("starred-x-one alpha", {"kind": "visible", "target": {"text": "Z1"}}, more=(_fill("FAQ12", "Code"),))
    assert _neutral(taken, seen="k1").steps[0].value == "x1 alpha"
    one = _star("starred-x-one alpha", {"kind": "count", "target": {"text": "1"}, "max": 1})
    assert _neutral(one).steps[0].value == "q2 alpha"  # "1" would be found in "q1"


def test_a_pattern_is_changed_only_where_it_says_the_name() -> None:
    def matching(pattern: str) -> Check:
        return _star("starred-x-one alpha", {"kind": "text", "target": {"test_id": "last"}, "matches": pattern})

    assert _neutral(matching(r"^starred-x-one alpha \(new\)$")).expect[1].matches == r"^q1 alpha \(new\)$"
    escaped = _neutral(matching(re.escape("starred-x-one alpha"))).expect[1].matches or ""
    assert re.fullmatch(escaped, "q1 alpha")
    for pattern in ("^[a-z-]+ alpha$", r"^starred-x-on. alpha$", r"^\D+$", "(?i)STARRED-X-ONE"):
        assert _neutral(matching(pattern)) == matching(pattern), pattern


def test_what_cannot_be_changed_safely_is_left_as_it_was_and_stays_flagged() -> None:
    order = {"kind": "order", "target": {"role": "listitem"}}
    left = [
        _star("starred-x-one alpha", {"kind": "visible", "target": {"css": ".starred-x-one"}}),  # the name in what code named
        _star("starred-x-one alpha", {"kind": "url", "contains": "/tasks/starred-x-one-alpha"}),
        _star("starred-x-one alpha", order),  # another first letter is another place in the order
        _star("starred@example.com alpha"),  # an address: another word may not be one
        _star("Starred report", more=(_fill("Starred rep", "Search"),)),  # a part of the name typed elsewhere
        _star("Starred report", {"kind": "title", "contains": "Starred"}),
        _star("Starred", _one("Starred", max=0)),  # the name is the word that is looked for
    ]
    for check in left:
        assert held_by_own_name(check, GOAL), check.describe_lines()
        assert _neutral(check) == check, check.describe_lines()
    named = _star("starred-x-one alpha")
    assert _neutral(named, seen='listitem "starred-x-one alpha"') == named  # the page has it: not only this check's
    assert _neutral(named, goal=f"{GOAL} Start from starred-x-one alpha.") == named  # the goal says it
    seeded = _check([_click("Star", "Starred report")], _one("Starred report"))
    assert _neutral(seeded) == seeded  # nothing typed


def test_a_check_with_nothing_to_mend_and_one_that_is_kept_are_not_touched() -> None:
    fine, held = _star("q7 alpha"), _star("starred-x-one alpha")
    drafts: list[Drafted] = [("fine", "", fine), ("confirmed", "", held)]
    assert owndata.neutral_names(GOAL, drafts, None, keep={"confirmed"}) == drafts


def test_the_live_drafts_are_mended_by_code() -> None:
    for name, left in (("star-own-name", set()), ("pin-own-name", {"pinned-entries-come-first"})):  # that one reads an order
        contract = Contract.model_validate(json.loads((DRAFTED / f"{name}.json").read_text(encoding="utf-8")))
        drafts: list[Drafted] = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
        checks = {check_id: check for check_id, _d, check in owndata.neutral_names(contract.goal, drafts)}
        mended = contract.model_copy(update={"criteria": [c.model_copy(update={"check": checks.get(c.id, c.check)}) for c in contract.criteria]})
        flags = contract_flags(mended)
        assert {check_id for check_id, found in flags.items() if any(HELD_BY_NAME in f for f in found)} == left


@pytest.mark.anyio
async def test_both_drafters_name_the_data_before_anyone_sees_the_draft(tmp_path: Path, fake_llm: Any) -> None:
    raw = {"id": "starred-x-one", "description": "A starred task shows a badge", "check": _star("starred-x-one alpha").model_dump(mode="json", exclude_none=True)}
    model = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=[raw]), *(submit(checks=[]) for _ in range(3)))
    drafted = await run_intent("Let me star a task. A starred task is marked.", model, ui_snapshot='- textbox "Task"', run_dir=tmp_path)
    typed = [step.value for check in drafted.checks for step in check.check.steps if step.action == "fill"]
    assert typed == ["q1 alpha"]
    for told in model.seen[1:]:  # what goes back to the model, if anything does, has the new name
        assert "starred-x-one alpha" not in str(told[-1].content)

    analyzer = GoalAnalyzer(llm_provider=fake_llm(json.dumps({"summary": "star", "acceptance_criteria": [raw]})))
    contract = await VerificationSession(tmp_path, RunDir.create(tmp_path)).compile(GOAL, analyzer, "star", ui_snapshot='- textbox "Task"')
    [first] = [c.check for c in contract.criteria if c.id == "starred-x-one"]
    assert first is not None and first.steps[0].value == "q1 alpha" and held_by_own_name(first, GOAL) == []


# -- what a hostile drafter answers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "seen"),
    [
        (  # the name holds the text another expectation looks for
            _star("starred-x-one alpha", {"kind": "visible", "target": {"text": "1 task saved"}}),
            _star("1 task saved q7", {"kind": "visible", "target": {"text": "1 task saved"}}),
            None,
        ),
        (  # a quantity of 2 is 0
            _star("starred-x-one alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "2 items"}, more=(_fill("2", "Quantity"),)),
            _star("q7 alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "0 items"}, more=(_fill("0", "Quantity"),)),
            None,
        ),
        (  # an invalid address is a valid one
            _star("starred-x-one alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("not-an-email", "Email"),)),
            _star("q7 alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("a@b.co", "Email"),)),
            None,
        ),
        (_star("starred-x-one alpha"), _star("Buy milk"), '- listitem "Buy milk"\n- button "Add"'),  # the page has it already
        (  # a name a pattern reads as "or"
            _star("starred-x-one alpha", {"kind": "text", "target": {"test_id": "last"}, "matches": "^starred-x-one alpha is starred$"}),
            _star("q7|", {"kind": "text", "target": {"test_id": "last"}, "matches": "^q7| is starred$"}),
            None,
        ),
        (_star("starred-x-one alpha"), _star("q7 alpha"), None),  # and the plain answer: code does this
    ],
)
def test_no_answer_of_the_model_changes_what_a_check_types(old: Check, new: Check, seen: str | None) -> None:
    first: list[Drafted] = [("c", "what c says", old)]
    assert settle(GOAL, first, [("c", "what c says", new)], seen) == first
    assert not [note for note in notes(GOAL, first, seen) if HELD_BY_NAME in note.flag]
    # Nor when something else of the check goes back and the answer brings another name with it.
    read_back = {"kind": "value", "target": {"label": "Note"}, "equals": "hello"}
    also: list[Drafted] = [("c", "what c says", _check([*_steps(old), _fill("hello", "Note")], *_expects(old), read_back))]
    assert notes(GOAL, also, seen)
    answer = _check([*_steps(new), _fill("hello", "Note")], *_expects(new))
    assert settle(GOAL, also, [("c", "what c says", answer)], seen) == also


def _steps(check: Check) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json", exclude_none=True) for step in check.steps]


def _expects(check: Check) -> list[dict[str, Any]]:
    return [e.model_dump(mode="json", exclude_none=True) for e in check.expect if e.kind != "no_errors"]


def test_the_round_no_longer_speaks_of_names() -> None:
    held = _star("starred-x-one alpha", {"kind": "value", "target": {"label": "Task"}, "equals": "starred-x-one alpha"})
    drafts: list[Drafted] = [("c", "what c says", held)]
    asked = notes(GOAL, drafts)
    assert HELD_BY_NAME not in ask_text(asked, drafts) and "other names" not in ask_text(asked, drafts)
