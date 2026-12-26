"""A check that says what is gone and not what must still be there passes on an empty page (#381).

"Let me delete a task": add one, press its Delete, expect the row ``hidden``. A page that shows nothing after the press passes
that as well as one that deleted the task. Code says so where the check is read, and asks the model that drafted it once for
what must still be there. It never adds that itself: what has to stay is a part of what the person approves.

The hard part is the answer. A heading was there before the steps, and an expectation that held before proves nothing in every
other check. Here that it is still there is the point.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.gone import ONLY_SAYS_GONE
from contexer.contract.lint import HELD_BEFORE, approval_flags, check_flags, contract_flags, flag_summary
from contexer.contract.sendback import SAY_WHAT_STAYS, ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.fakes import ScriptedChatModel, submit

GOAL = "Let me delete a task"
SEEN = '- main:\n  - heading "Tasks" [level=1]\n  - textbox "New task"\n  - button "Add"\n  - list'
FIELD = {"label": "New task"}
ROW = {"role": "listitem", "name": "q7 milk"}
AGAIN = {"action": "goto", "value": "/"}
NO_ERRORS = {"kind": "no_errors"}


def _types(value: str) -> dict[str, Any]:
    return {"action": "fill", "target": FIELD, "value": value}


def _press(name: str, **where: Any) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **where}}


def _hidden(**target: Any) -> dict[str, Any]:
    return {"kind": "hidden", "target": target}


def _shown(**target: Any) -> dict[str, Any]:
    return {"kind": "visible", "target": target}


ADD = _press("Add")
DELETE = _press("Delete", within=ROW)
STEPS = [_types("q7 milk"), ADD, DELETE]
GONE, NONE = _hidden(text="q7 milk"), {"kind": "count", "target": {"text": "q7 milk"}, "max": 0}
HEADING = _shown(role="heading", name="Tasks")


def _check(*expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> Check:
    return Check.model_validate({"steps": STEPS if steps is None else steps, "expect": list(expect)})


def _flagged(check: Check, seen: str | None = SEEN, goal: str = GOAL) -> bool:
    return ONLY_SAYS_GONE in check_flags(check, "A deleted task is gone", seen=seen, goal=goal)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# -- the flag --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seen", [SEEN, None])
def test_the_four_checks_of_the_issue_are_flagged_and_the_fifth_is_not(seen: str | None) -> None:
    for check in (_check(GONE), _check(GONE, NO_ERRORS), _check(NONE), _check(GONE, NO_ERRORS, steps=[*STEPS, AGAIN])):
        assert check_flags(check, "A deleted task is gone", seen=seen, goal=GOAL) == [ONLY_SAYS_GONE], check
    assert check_flags(_check(GONE, _shown(text="q7 bread")), "A deleted task is gone", seen=seen, goal=GOAL) == []


def test_a_dialog_that_closes_is_flagged_only_where_the_page_behind_it_is_not_looked_at() -> None:
    dialog = _hidden(role="dialog", name="New task")
    steps = [_press("Open"), _press("Cancel")]
    assert not _flagged(_check(dialog, HEADING, steps=steps))
    assert _flagged(_check(dialog, steps=steps)) and _flagged(_check(dialog, _hidden(role="button", name="Cancel"), steps=steps))


@pytest.mark.parametrize(
    "beside",
    [
        HEADING,
        _shown(text="q7 bread"),
        {"kind": "count", "target": {"role": "listitem"}, "min": 1},
        {"kind": "text", "target": {"test_id": "left"}, "equals": "1 left"},
        {"kind": "value", "target": FIELD, "equals": ""},
        {"kind": "checked", "target": {"role": "checkbox", "name": "q7 bread"}},
        {"kind": "url", "contains": "/tasks"},
        {"kind": "status", "equals": "200"},
        # None of these holds where the item it looks in is not there (verification/runner.py).
        {"kind": "count", "target": {"text": "Pinned"}, "within": {"role": "listitem", "name": "q7 bread"}, "max": 0},
        _hidden(text="Pinned", within={"role": "listitem", "name": "q7 bread", "under": "Open"}),
        # What an empty page has for a background, nobody knows.
        {"kind": "css", "target": {"css": "body"}, "property": "background-color", "changed": True},
    ],
)
def test_nothing_is_said_when_the_check_needs_something_else(beside: dict[str, Any]) -> None:
    assert not _flagged(_check(GONE, beside)) and not _flagged(_check(NONE, NO_ERRORS, beside))


@pytest.mark.parametrize(
    "beside",
    [
        # Each of these holds on an empty page too, so it does not say that anything is there.
        {"kind": "text", "target": {"test_id": "left"}, "changed": True},
        {"kind": "count", "target": {"role": "listitem"}, "max": 3},
        _hidden(text="Pinned", within={"role": "listitem", "name": "q7 bread"}),
        _shown(css="body"),
        _shown(role="document"),
    ],
)
def test_what_an_empty_page_or_any_page_has_is_nothing_that_stays(beside: dict[str, Any]) -> None:
    assert _flagged(_check(GONE, beside))


def test_a_check_that_expects_nothing_to_be_gone_is_not_what_this_is_about() -> None:
    assert not _flagged(_check({"kind": "text", "target": {"test_id": "left"}, "changed": True}))
    assert not _flagged(_check(NO_ERRORS)) and not _flagged(_check(HEADING))


@pytest.mark.parametrize(
    ("after", "flagged"),
    [
        ([_types("q7 bread"), ADD], False),  # both were used before the row was deleted: the page was there again
        ([AGAIN, _types("q7 bread")], False),
        ([AGAIN], True),  # an address opens whatever the page shows
        ([_press("Yes")], True),  # this may be what deletes it
        ([_press("All")], True),
        ([{"action": "press", "value": "Enter"}], True),
        ([{"action": "wait", "value": "300"}], True),
    ],
)
def test_a_step_after_it_counts_only_when_it_uses_what_the_check_had_used_before(after: list[dict[str, Any]], flagged: bool) -> None:
    assert _flagged(_check(GONE, steps=[*STEPS, *after])) is flagged


def test_which_step_took_it_away_has_to_be_plain() -> None:
    """Else a later step may be the one: a search, a filter, a switch that is pressed again."""
    search, star = {"action": "fill", "target": FIELD, "value": "zzz"}, _press("Star", within=ROW)
    assert _flagged(_check(GONE, steps=[_types("q7 milk"), ADD, star, search]))
    show = _press("Show hidden")
    assert _flagged(_check(_hidden(role="button", name="Unhide q7 milk"), steps=[_press("Hide q7 milk"), show, show]))
    # Two are deleted and the last press may be what answers the second question.
    both = [_press("Delete q7 milk"), _press("Yes"), _press("Delete q7 bread"), _press("Yes")]
    assert _flagged(_check(GONE, _hidden(text="q7 bread"), steps=both))
    # Nothing says which row the count is about.
    assert _flagged(_check({"kind": "count", "target": {"role": "listitem"}, "max": 0}, steps=[*STEPS, _types("q7 bread")]))


def _contract(**checks: Check) -> Contract:
    criteria = [{"id": name, "description": f"What {name} says", "check": check.model_dump(exclude_none=True)} for name, check in checks.items()]
    return Contract.model_validate({"id": "delete", "goal": GOAL, "criteria": criteria})


def test_the_person_reads_what_is_missing_and_nothing_is_refused() -> None:
    contract = _contract(deletes=_check(GONE), keeps=_check(GONE, HEADING))
    assert contract_flags(contract, SEEN) == {"deletes": [ONLY_SAYS_GONE]}
    assert approval_flags(contract, SEEN) == [f"[deletes] {ONLY_SAYS_GONE}"]
    assert flag_summary(1).startswith("1 check is flagged above: it may prove less than it says.")
    assert "empty page" in ONLY_SAYS_GONE and "another row or the heading of the list" in ONLY_SAYS_GONE
    assert "cannot pass" not in ONLY_SAYS_GONE and "no correct app" not in ONLY_SAYS_GONE  # a right app passes it


# -- what goes back to the model, and what may come back --------------------------------------------------------


def _draft(check: Check, name: str = "deletes") -> tuple[str, str, Check]:
    return (name, "A deleted task is gone", check)


def _settled(old: Check, new: Check, goal: str = GOAL, seen: str | None = SEEN) -> bool:
    kept = settle(goal, [_draft(old)], [_draft(new)], seen)
    assert kept in ([_draft(old)], [_draft(new)])
    return kept == [_draft(new)]


def test_it_goes_back_once_with_what_to_add() -> None:
    drafts = [_draft(_check(GONE, NO_ERRORS))]
    [note] = notes(GOAL, drafts, SEEN)
    assert (note.check_id, note.flag, note.ask) == ("deletes", ONLY_SAYS_GONE, SAY_WHAT_STAYS)
    asked = ask_text([note], drafts, lambda text: f"<data>{text}</data>")
    assert ONLY_SAYS_GONE in asked and SAY_WHAT_STAYS in asked and "every expectation as it is, and one more" in asked
    assert "cannot fail" not in asked and '"text":"q7 milk"' in asked
    assert notes(GOAL, [_draft(_check(GONE, HEADING))], SEEN) == []


def test_a_check_that_has_to_come_back_with_other_steps_gets_that_note_alone() -> None:
    """ "The same steps" and "other steps" for one check are two orders that cannot both be followed."""
    goal = 'Tasks can be starred. "Starred only" shows only starred tasks.'
    only = {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}
    drafts = [_draft(_check(GONE, steps=[_types("q7 milk"), ADD, only, _press("Star", within=ROW)]))]
    assert [note.rewrite for note in notes(goal, drafts, SEEN) if note.check_id] == [True]


def test_an_answer_that_adds_what_stays_is_taken_though_it_was_there_before() -> None:
    old = _check(GONE, NO_ERRORS)
    left = {"kind": "text", "target": {"test_id": "left"}, "equals": "1 left"}
    for added in (HEADING, _shown(role="button", name="Add"), {"kind": "count", "target": {"role": "listitem"}, "min": 1}):
        assert _settled(old, _check(GONE, NO_ERRORS, added)), added
        assert check_flags(_check(GONE, NO_ERRORS, added), "x", seen=SEEN, goal=GOAL) == []
    assert _settled(old, _check(GONE, NO_ERRORS, left), seen=SEEN + '\n  - paragraph [data-testid="left"]: 2 left')
    assert _settled(_check(GONE), _check(GONE, HEADING, NO_ERRORS))
    # Where no page was read, nobody can say that the heading is not there.
    assert _settled(old, _check(GONE, NO_ERRORS, _shown(role="heading", name="My list")), seen=None)


def test_another_row_is_still_there_also_when_a_step_or_the_goal_names_it() -> None:
    """Each was flagged as held before, or as held by a button, and the good answer was refused for it."""
    steps = [_types("q7 milk"), ADD, _types("q7 bread"), ADD, {"action": "check", "target": {"role": "checkbox", "name": "q7 bread"}}, DELETE]
    bread = _shown(text="q7 bread")
    assert _settled(_check(GONE, steps=steps), _check(GONE, bread, steps=steps))
    assert check_flags(_check(GONE, bread, steps=steps), "x", seen=SEEN, goal=GOAL) == []

    from contexer.pagefacts import PageRow, fact_lines

    goal = "Each loan can be deleted. Deleting the Car loan leaves the Student loan."
    rows = [PageRow(heading="Loans", name=name, texts=[name], controls=[f'button "Delete {name}"']) for name in ("Car loan", "Student loan")]
    seen = "\n".join(['- main:\n  - button "Delete Car loan"\n  - button "Delete Student loan"', *fact_lines(rows, [], goal)])
    press, gone = [_press("Delete Car loan")], _hidden(text="Car loan")
    student = _shown(text="Student loan")
    assert _settled(_check(gone, steps=press), _check(gone, student, steps=press), goal, seen)
    assert check_flags(_check(gone, student, steps=press), "x", seen=seen, goal=goal) == []


def test_a_mark_and_the_row_that_was_pressed_are_still_flagged() -> None:
    """What held before is the point only of another row. Of the row that is acted on, or of a mark, it still says nothing."""
    steps = [_types("q7 milk"), ADD, _press("Save q7 milk")]
    [flag] = check_flags(_check(_hidden(role="button", name="Save q7 milk"), _shown(text="q7 milk"), steps=steps), "x", seen=SEEN, goal=GOAL)
    assert HELD_BEFORE in flag
    [mark] = check_flags(_check(_hidden(text="q7 bread"), _shown(text="Save"), steps=steps), "x", seen=SEEN, goal=GOAL)
    assert HELD_BEFORE in mark


@pytest.mark.parametrize(
    "answer",
    [
        _check(HEADING, NO_ERRORS),  # the row may stay now
        _check(GONE, HEADING),  # it no longer looks for errors
        _check(_hidden(text="q9 other"), NO_ERRORS, HEADING),
        _check(GONE, NO_ERRORS, HEADING, steps=[_types("q7 milk"), ADD]),
        _check(GONE, NO_ERRORS, _hidden(text="q9 other")),
        # An empty page, an error page or a sign-in page has these too.
        _check(GONE, NO_ERRORS, {"kind": "url", "contains": "/"}),
        _check(GONE, NO_ERRORS, {"kind": "title", "matches": ".*"}),
        _check(GONE, NO_ERRORS, _shown(css="body")),
        _check(GONE, NO_ERRORS, _shown(role="heading")),
        _check(GONE, NO_ERRORS, {"kind": "count", "target": {"role": "main"}, "min": 1}),
        _check(GONE, NO_ERRORS, {"kind": "text", "target": {"css": "body"}, "matches": ".*"}),
        _check(GONE, NO_ERRORS, {"kind": "css", "target": {"css": "body"}, "property": "display", "equals": "block"}),
        # It is in the name of what the steps press, and goes with the row.
        _check(GONE, NO_ERRORS, _shown(text="Delete")),
        # No right app passes these: it is what has to be gone, or nobody ever said that the page has it.
        _check(GONE, NO_ERRORS, _shown(text="q7 milk")),
        _check(GONE, NO_ERRORS, _shown(role="button", name="Delete q7 milk")),
        _check(GONE, NO_ERRORS, _shown(role="heading", name="Shopping")),
        _check(GONE, NO_ERRORS, HEADING, _shown(text="Nothing to do yet")),
    ],
)
def test_an_answer_that_is_weaker_or_that_a_right_app_fails_is_not_taken(answer: Check) -> None:
    assert not _settled(_check(GONE, NO_ERRORS), answer)


def test_one_that_says_which_control_it_means_is_still_taken_without_more() -> None:
    """The other note about such a check (#346) can be followed alone, and both at once."""
    seen = SEEN + '\n  - button "Save profile"'
    steps = [_press("Open"), _press("Cancel")]
    save, exactly = _hidden(role="button", name="Save"), {**_hidden(role="button", name="Save"), "exactly": True}
    old = _check(save, steps=steps)
    assert len(notes(GOAL, [_draft(old)], seen)) == 2
    assert _settled(old, _check(exactly, steps=steps), seen=seen) and _settled(old, _check(exactly, HEADING, steps=steps), seen=seen)
    assert _settled(old, _check(save, HEADING, steps=steps), seen=seen)


def test_nothing_is_said_twice_where_the_check_is_told_to_expect_what_the_page_then_shows() -> None:
    exactly = {**_hidden(role="button", name="Save"), "exactly": True}
    check = _check(exactly, steps=[_press("Open"), _types("8111"), _press("Save")])
    [flag] = check_flags(check, "x", seen=SEEN + '\n  - button "Save profile"', goal=GOAL)
    assert "expect what the page then shows" in flag


def test_a_new_check_that_closes_a_gap_is_kept_with_its_flag() -> None:
    """It sees a switch that cannot be turned off. Dropped for the flag, nothing would."""
    show = {"role": "button", "name": "Show hidden"}
    hides, sees = _press("Hide Card A"), _shown(role="button", name="Unhide Card A")
    first = [_draft(Check.model_validate({"steps": [hides, {"action": "click", "target": show}], "expect": [sees]}), "shows")]
    off = {"steps": [hides, *[{"action": "click", "target": show}] * 2], "expect": [_hidden(role="button", name="Unhide Card A")]}
    goal = "A card can be hidden. A 'Show hidden' toggle shows them."
    kept = settle(goal, first, [_draft(Check.model_validate(off), "off")], SEEN)
    assert [name for name, _d, _c in kept] == ["shows", "off"]
    assert check_flags(kept[1][2], "x", seen=SEEN, goal=goal) == [ONLY_SAYS_GONE]


def test_the_drafting_models_are_told_before_they_write() -> None:
    from contexer.crew.intent import intent_prompt
    from contexer.workflow.criteria import CHECK_DSL_GUIDE

    for told in (intent_prompt(), CHECK_DSL_GUIDE):
        plain = " ".join(told.split())
        assert "what must still be there" in plain and "an empty page passes" in plain


# -- the seeded bug: Delete leads to an empty page ---------------------------------------------------------------

APP = """<!doctype html>
<html><head><meta charset="utf-8"><title>Tasks</title><link rel="icon" href="data:,"></head>
<body>
  <main><h1>Tasks</h1><label>New task <input id="new"></label><button id="add">Add</button><ul id="list"></ul></main>
  <script>
    document.getElementById("add").onclick = () => {
      const li = document.createElement("li");
      li.innerHTML = "<span></span> <button>Delete</button>";
      li.querySelector("span").textContent = document.getElementById("new").value;
      li.querySelector("button").onclick = () => { __DELETE__ };
      document.getElementById("list").append(li);
    };
  </script>
</body></html>
"""


def _site(folder: Path, delete: str) -> Path:
    folder.mkdir()
    (folder / "index.html").write_text(APP.replace("__DELETE__", delete), encoding="utf-8")
    return folder


@pytest.mark.anyio
async def test_the_check_that_is_drafted_after_the_flag_sees_a_delete_that_empties_the_page(tmp_path: Path) -> None:
    first, better = _check(GONE, NO_ERRORS), _check(GONE, NO_ERRORS, HEADING)

    def drafted(check: Check) -> dict[str, Any]:
        return {"id": "deletes", "description": "A deleted task is gone", "check": check.model_dump(exclude_none=True)}

    model = ScriptedChatModel(submit(behaviours=["A task can be deleted"], checks=[drafted(first)]), submit(checks=[drafted(better)]))
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, run_dir=tmp_path)
    [made] = result.checks
    assert made.check == better and len(model.seen) == 2 and SAY_WHAT_STAYS in str(model.seen[1][1].content)

    runner = CheckRunner(action_timeout=20.0, expect_timeout=3.0, replay_failed=False)
    with StaticAppServer(_site(tmp_path / "good", "li.remove();")) as good, StaticAppServer(_site(tmp_path / "bug", 'document.body.innerHTML = "";')) as bug:
        right = await runner.run(good.url, [("first", first), ("deletes", made.check)])
        wrong = await runner.run(bug.url, [("first", first), ("deletes", made.check)])
    assert [r.passed for r in right] == [True, True], [r.summary() for r in right]
    assert [r.passed for r in wrong] == [True, False], [r.summary() for r in wrong]
