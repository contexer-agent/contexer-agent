"""What a set of drafted checks leaves out is read by code, and so is a mark that is expected anywhere on the page (#299).

Twice, ten one-line bugs were seeded into a feature Contexer had built and its drafted checks replayed; both
times six were caught. The second goal is the one below. The bugs that passed every check: storage written
on hide and not on unhide, a toggle that could not be turned off, hiding a second card that showed the first
again, the filter with nothing that matched, and a "Hidden" badge taken off the card, which ``text "Hidden"
is visible`` did not see because the page says "Show hidden" and "Hidden and niche matches".

Code reads the draft for those shapes and prints each as a flag. ``tests/test_flags_sent_back.py`` is about
what happens to a flag before it is printed: it goes back to the drafting model once.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.gaps import (
    NEVER_OFF,
    NO_EMPTY_STATE,
    NOT_AFTER_RELOAD,
    NOT_CANCELLED,
    NOT_TWICE,
    coverage_gaps,
    gap_flags,
)
from contexer.contract.gone import ONLY_SAYS_GONE
from contexer.contract.lint import (
    HELD_BEFORE,
    HELD_ELSEWHERE,
    cannot_fail,
    check_flags,
    flagged_lines,
    named_targets,
)
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

# The goal of the second measurement, as it was typed.
GOAL = (
    "Hide button on each card; a hidden card disappears; a 'Show hidden' toggle brings the hidden ones back, "
    "marked as hidden, each with an Unhide button; hidden stay hidden after reload"
)
# The page the draft read, before the feature: two cards, and a heading that already says "Hidden".
PAGE = (
    '- heading "Matches" [level=1]\n- heading "Hidden and niche matches" [level=2]\n- list:\n'
    '  - listitem:\n    - text: Card A\n    - button "Save Card A"\n  - listitem:\n    - text: Card B\n    - button "Save Card B"'
)
NO_ERRORS = {"kind": "no_errors"}
TOGGLE = {"role": "button", "name": "Show hidden"}


def _press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def _sees(name: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"role": "button", "name": name}}


def _gone(name: str) -> dict[str, Any]:
    return {"kind": "hidden", "target": {"role": "button", "name": name}}


OPEN = {"action": "goto", "value": "/"}
BARE_MARK = {"kind": "visible", "target": {"text": "Hidden"}}
MARK_ON_A = {"kind": "count", "target": {"text": "Hidden"}, "within": {"role": "listitem", "name": "Card A"}, "min": 1}

# The four checks of the live draft, in their shapes: the way back, a neighbour in each, reload then the toggle.
LIVE: dict[str, dict[str, Any]] = {
    "hides": {"steps": [_press("Hide Card A")], "expect": [_gone("Hide Card A"), _sees("Hide Card B"), NO_ERRORS]},
    "shows-hidden": {"steps": [_press("Hide Card A"), {"action": "click", "target": TOGGLE}], "expect": [BARE_MARK, _sees("Unhide Card A"), _sees("Hide Card B")]},
    "unhides": {"steps": [_press("Hide Card A"), {"action": "click", "target": TOGGLE}, _press("Unhide Card A")], "expect": [_sees("Hide Card A"), _sees("Hide Card B")]},
    "stays-hidden": {"steps": [_press("Hide Card A"), OPEN, {"action": "click", "target": TOGGLE}], "expect": [_sees("Unhide Card A"), _sees("Hide Card B")]},
}
# What an honest model adds when it is told what is missing.
ADDED: dict[str, dict[str, Any]] = {
    "unhide-stays": {"steps": [*LIVE["unhides"]["steps"], OPEN], "expect": [_sees("Hide Card A"), _gone("Unhide Card A")]},
    "toggle-off": {"steps": [_press("Hide Card A"), {"action": "click", "target": TOGGLE}, {"action": "click", "target": TOGGLE}], "expect": [_gone("Unhide Card A"), _sees("Hide Card B")]},
    "hides-two": {"steps": [_press("Hide Card A"), _press("Hide Card B"), {"action": "click", "target": TOGGLE}], "expect": [_sees("Unhide Card A"), _sees("Unhide Card B")]},
    "nothing-hidden": {"steps": [{"action": "click", "target": TOGGLE}], "expect": [_gone("Unhide Card A"), _sees("Hide Card A")]},
}
SCOPED = {**LIVE["shows-hidden"], "expect": [MARK_ON_A, *LIVE["shows-hidden"]["expect"][1:]]}


def _checks(raw: dict[str, dict[str, Any]]) -> list[tuple[str, Check]]:
    return [(name, Check.model_validate(check)) for name, check in raw.items()]


def _kinds(raw: dict[str, dict[str, Any]], goal: str = GOAL, seen: str | None = PAGE) -> list[str]:
    found = gap_flags(goal, _checks(raw), seen)
    names = {NOT_AFTER_RELOAD: "reload", NEVER_OFF: "off", NOT_TWICE: "twice", NO_EMPTY_STATE: "empty"}
    return [short for flag in found for marker, short in names.items() if marker in flag]


def _contract(raw: dict[str, dict[str, Any]], goal: str = GOAL) -> Contract:
    criteria = [{"id": name, "description": f"What {name} says", "check": check} for name, check in raw.items()]
    return Contract.model_validate({"id": "hide", "goal": goal, "criteria": criteria, "source": "llm"})


# -- the four shapes, each read by code ------------------------------------------------------------------


def test_the_live_draft_has_all_four_gaps_and_each_names_what_it_is_about() -> None:
    assert _kinds(LIVE) == ["reload", "off", "twice", "empty"]
    reload, off, twice, empty = gap_flags(GOAL, _checks(LIVE), PAGE)
    assert '[unhides] presses button "Unhide Card A" after button "Hide Card A"' in reload
    assert 'turning button "Show hidden" off again' in off
    assert 'nothing does "hide" to two items' in twice
    assert 'every check that presses button "Show hidden" also presses button "Hide Card A"' in empty
    assert all(gap.ask.startswith("Add a check") for gap in coverage_gaps(GOAL, _checks(LIVE), PAGE))


def test_a_draft_that_covers_them_has_none() -> None:
    assert _kinds({**LIVE, **ADDED}) == []
    # Each added check closes its own gap and no other.
    for name, closes in (("unhide-stays", "reload"), ("toggle-off", "off"), ("hides-two", "twice"), ("nothing-hidden", "empty")):
        assert _kinds({**LIVE, name: ADDED[name]}) == [kind for kind in ("reload", "off", "twice", "empty") if kind != closes], name


def test_undo_then_reload_is_asked_for_only_where_the_goal_says_the_state_is_kept() -> None:
    assert "reload" not in _kinds(LIVE, goal="Hide button on each card; a 'Show hidden' toggle brings them back, each with an Unhide button")
    assert "reload" in _kinds(LIVE, goal="Cards can be hidden and unhidden with a 'Show hidden' toggle, and that is remembered")
    # No check undoes anything: there is no undone state to load again.
    assert "reload" not in _kinds({name: check for name, check in LIVE.items() if name != "unhides"})
    # Opening the page before the undo is not after it, and a check that reads nothing proves nothing.
    before = {"steps": [_press("Hide Card A"), OPEN, {"action": "click", "target": TOGGLE}, _press("Unhide Card A")], "expect": [_sees("Hide Card A")]}
    blind = {**ADDED["unhide-stays"], "expect": [NO_ERRORS]}
    assert "reload" in _kinds({**LIVE, "before": before}) and "reload" in _kinds({**LIVE, "blind": blind})
    # A box ticked and unticked is a way back too; add and remove of one item as well.
    box = {"role": "checkbox", "name": "Buy milk"}
    ticked = {"steps": [{"action": "check", "target": box}, {"action": "uncheck", "target": box}], "expect": [{"kind": "unchecked", "target": box}]}
    assert _kinds({"ticked": ticked}, goal="Completed tasks persist") == ["reload"]
    assert _kinds({"ticked": {**ticked, "steps": [*ticked["steps"], OPEN]}}, goal="Completed tasks persist") == []


def test_names_that_are_no_pair_are_not_an_undo() -> None:
    # "Show hidden" does not undo "Hide Card A": another item. Pressing Add twice adds two, it takes nothing back.
    twice = {"steps": [_press("Add"), _press("Add")], "expect": [{"kind": "text", "target": {"test_id": "count"}, "equals": "2"}]}
    other = {"steps": [_press("Hide Card A"), _press("Unhide Card B")], "expect": [_gone("Hide Card A")]}
    assert _kinds({"twice": twice, "other": other}, goal="Stays after a reload") == []


def test_a_toggle_is_one_by_its_role_its_name_or_the_goals_word_and_never_one_of_many() -> None:
    def pressed(target: dict[str, Any], goal: str) -> list[str]:
        return _kinds({"on": {"steps": [{"action": "click", "target": target}], "expect": [{"kind": "visible", "target": {"text": "Roles"}}]}}, goal, None)

    assert pressed({"role": "switch", "name": "Dark mode"}, "Add a dark mode") == ["off"]
    assert pressed({"role": "button", "name": "Saved only"}, "A filter for saved roles") == ["off"]
    assert pressed({"role": "button", "name": "Compact"}, 'A "Compact" toggle makes the rows smaller') == ["off"]
    # Not known to switch anything off: a button that loads more, a link, a reset.
    assert pressed({"role": "button", "name": "Show more"}, "A Show more button loads the next page") == []
    assert pressed({"role": "button", "name": "Clear filters"}, "Clear filters resets the filter") == []
    assert pressed({"role": "button", "name": "Save Card A"}, "A toggle saves a card") == []
    # One of several like-named controls changes an item: its way back is the other rules' business.
    many = {"steps": [_press("Only Card A")], "expect": [_sees("Only Card B")]}
    assert _kinds({"many": many}, "Cards", None) == []


def test_pressing_it_twice_counts_only_when_the_check_then_reads_something_else() -> None:
    twice = [{"action": "click", "target": TOGGLE}] * 2
    reads_itself = {"steps": [_press("Hide Card A"), *twice], "expect": [{"kind": "attribute", "target": TOGGLE, "attribute": "aria-pressed", "equals": "false"}]}
    assert "off" in _kinds({**LIVE, "reads-itself": reads_itself})
    assert "off" in _kinds({**LIVE, "blind": {"steps": [_press("Hide Card A"), *twice], "expect": [NO_ERRORS]}})
    assert "off" not in _kinds({**LIVE, "toggle-off": ADDED["toggle-off"]})


def test_two_items_are_asked_for_only_when_the_action_has_a_way_back_and_the_page_has_several() -> None:
    # A page with one card, and a draft that names one: nothing says there is a second.
    one_card = '- list:\n  - listitem:\n    - text: Card A\n    - button "Save Card A"'
    alone = {name: json.loads(json.dumps(check).replace("Card B", "Card A")) for name, check in LIVE.items()}
    assert "twice" not in _kinds(alone, seen=one_card) and "twice" not in _kinds(alone, seen=None)
    assert "twice" in _kinds(alone)  # the page the draft read lists a second card under another button
    # Delete has no way back among the names: deleting one of several is not this rule's.
    delete = {"steps": [_press("Delete Buy milk")], "expect": [{"kind": "hidden", "target": {"text": "Buy milk"}}, _sees("Delete Walk dog")]}
    assert _kinds({"delete": delete}, goal="Tasks can be deleted, and that is kept after a reload") == []
    # Both items in one check that reads nothing: not done.
    assert "twice" in _kinds({**LIVE, "blind": {**ADDED["hides-two"], "expect": [NO_ERRORS]}})


def test_the_empty_state_is_asked_for_only_when_every_check_makes_a_match_first() -> None:
    # A filter over the data the app starts with: no check makes a match, so nothing says a check lacks one.
    seeded = {"steps": [_press("Saved only")], "expect": [{"kind": "count", "target": {"role": "listitem"}, "min": 1}]}
    assert _kinds({"seeded": seeded}, goal="A Saved only filter") == ["off"]
    # The toggle with nothing done, other starting data, or an empty message: each reads the empty state.
    message = {"steps": [_press("Hide Card A"), {"action": "click", "target": TOGGLE}], "expect": [{"kind": "visible", "target": {"text": "Nothing hidden"}}]}
    data = {"data": "no-cards", "steps": [_press("Hide Card A"), {"action": "click", "target": TOGGLE}], "expect": [_sees("Unhide Card A")]}
    base = {name: check for name, check in LIVE.items() if name != "unhides"}
    assert "empty" in _kinds(base)
    for name, check in (("message", message), ("data", data), ("nothing-hidden", ADDED["nothing-hidden"])):
        assert "empty" not in _kinds({**base, name: check}), name
    assert "empty" in _kinds({**base, "blind": {**ADDED["nothing-hidden"], "expect": [NO_ERRORS, {"kind": "url", "contains": "/"}]}})
    assert "empty" in _kinds(LIVE)  # unhiding with the toggle on ends with nothing hidden, and reads the card, not the empty view


def _bench_contracts() -> list[Path]:
    return sorted((Path(__file__).resolve().parents[1] / "bench" / "fixtures").glob("*/**/.contexer/contracts/*.json"))


def test_the_contracts_a_person_approved_for_the_benchmark_apps_get_no_gap_and_no_new_flag() -> None:
    paths = _bench_contracts()
    assert len(paths) >= 7
    for path in paths:
        contract = Contract.model_validate(json.loads(path.read_text(encoding="utf-8")))
        assert gap_flags(contract.goal, [(c.id, c.check) for c in contract.criteria if c.check], None) == [], path
        assert [line for line in flagged_lines(contract) if HELD_ELSEWHERE in line] == [], path


# -- a mark on one item: a bare text passes wherever the word is --------------------------------------------


def test_a_bare_text_the_goal_names_that_another_control_holds_is_flagged_and_told_the_form_that_says_where() -> None:
    contract = _contract(LIVE)
    check = Check.model_validate(LIVE["shows-hidden"])
    # In the check that presses "Show hidden" the older flag already says it; said once.
    [flag] = check_flags(check, seen=PAGE, goal=GOAL, others=named_targets(contract))
    assert flag.startswith('"text "Hidden" is visible"') and HELD_BEFORE in flag
    # A check that never presses the toggle: only the names of the other checks, or the page, say it.
    quiet = Check.model_validate({"steps": [_press("Hide Card A"), OPEN], "expect": [BARE_MARK]})
    [by_name] = check_flags(quiet, goal=GOAL, others=named_targets(contract))
    assert 'button "Show hidden"' in by_name and HELD_ELSEWHERE in by_name and '"within"' in by_name
    [by_page] = check_flags(quiet, goal=GOAL, seen=PAGE)
    assert 'heading "Hidden and niche matches"' in by_page and HELD_ELSEWHERE in by_page
    assert [e.describe() for e, _flag in cannot_fail(quiet, goal=GOAL, seen=PAGE)] == ['text "Hidden" is visible']


def test_a_text_the_goal_does_not_name_or_that_is_scoped_is_not_flagged() -> None:
    contract = _contract(LIVE)
    others = named_targets(contract)
    # The neighbour that must stay: its name is in "Hide Card B", and expecting it to stay is the point.
    neighbour = Check.model_validate({"steps": [_press("Hide Card A")], "expect": [{"kind": "visible", "target": {"text": "Card B"}}]})
    scoped = Check.model_validate(SCOPED)
    gone = Check.model_validate({"steps": [_press("Hide Card A")], "expect": [{"kind": "hidden", "target": {"text": "Hidden"}}]})
    whole = Check.model_validate({"steps": [OPEN], "expect": [{"kind": "visible", "target": {"text": "Show hidden"}}]})
    for check in (neighbour, scoped, whole):
        assert check_flags(check, seen=PAGE, goal=GOAL, others=others) == [], check
    assert check_flags(gone, seen=PAGE, goal=GOAL, others=others) == [ONLY_SAYS_GONE]
    assert cannot_fail(scoped, goal=GOAL, seen=PAGE, others=others) == []


APP = """<!doctype html>
<html><head><meta charset="utf-8"><title>Matches</title><link rel="icon" href="data:,"></head>
<body>
  <h1>Matches</h1><h2>Hidden and niche matches</h2>
  <button id="toggle">Show hidden</button>
  <ul id="cards"></ul>
  <script>
    const BADGE = __BADGE__;
    const names = ["Card A", "Card B"];
    const hidden = new Set(JSON.parse(localStorage.getItem("hidden") || "[]"));
    let shown = false;
    function render() {
      const list = document.getElementById("cards");
      list.innerHTML = "";
      for (const name of names) {
        const is = hidden.has(name);
        if (is && !shown) continue;
        const li = document.createElement("li");
        li.innerHTML = "<span>" + name + "</span> " + (is && BADGE ? "<em>Hidden</em> " : "") + "<button>" + (is ? "Unhide " : "Hide ") + name + "</button>";
        li.querySelector("button").onclick = () => {
          if (is) hidden.delete(name); else hidden.add(name);
          localStorage.setItem("hidden", JSON.stringify([...hidden]));
          render();
        };
        list.appendChild(li);
      }
    }
    document.getElementById("toggle").onclick = () => { shown = !shown; render(); };
    render();
  </script>
</body></html>
"""


def _site(folder: Path, *, badge: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(APP.replace("__BADGE__", "true" if badge else "false"), encoding="utf-8")
    return folder


@pytest.mark.anyio
async def test_in_a_browser_the_scoped_mark_fails_without_the_badge_and_the_bare_text_does_not(tmp_path: Path) -> None:
    """The bug of the measurement: the badge taken off the card. Only the count inside the card sees it."""
    runner = CheckRunner(action_timeout=1.5, expect_timeout=1.0, replay_failed=False)
    bare = Check.model_validate({**LIVE["shows-hidden"], "expect": [BARE_MARK]})
    scoped = Check.model_validate({**LIVE["shows-hidden"], "expect": [MARK_ON_A]})
    other = Check.model_validate({**LIVE["shows-hidden"], "expect": [{**MARK_ON_A, "within": {"role": "listitem", "name": "Card B"}, "min": None, "max": 0}]})
    with StaticAppServer(_site(tmp_path / "good")) as good, StaticAppServer(_site(tmp_path / "bug", badge=False)) as bug:
        with_badge = await runner.run(good.url, [("bare", bare), ("scoped", scoped), ("other", other)])
        without = await runner.run(bug.url, [("bare", bare), ("scoped", scoped)])
    assert [r.passed for r in with_badge] == [True, True, True], [r.summary() for r in with_badge]
    assert [r.passed for r in without] == [True, False], [r.summary() for r in without]  # the bare text is the heading's


# -- a cancel that answers a question, and one control pressed for two items (#477) ------------------------------
#
# Both notes were made for this draft, and both were wrong. The model then typed into the form for a new note, pressed "Delete"
# and "Cancel", and expected what it had typed to be hidden: that holds on every app.

NOTES_GOAL = (
    'Each note gets a "Delete" button. It opens a dialog that asks "Delete this note?"; "Delete note" removes the note for good, also '
    'after the page is loaded again, and "Cancel" closes the dialog and keeps the note.'
)
NOTES_PAGE = '- main:\n  - heading "Notes" [level=1]\n  - textbox "Note title"\n  - textbox "Write something…"\n  - button "Save note"\n  - region "Notes"'


def _saves(title: str, body: str = "a body") -> list[dict[str, Any]]:
    fields = (("Note title", title), ("Write something…", body))
    return [*({"action": "fill", "target": {"placeholder": name}, "value": text} for name, text in fields), _press("Save note")]


def _delete(title: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": "Delete", "within": {"role": "article", "name": title}}}


def _note(title: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"role": "article", "name": title}}


NOTES: dict[str, dict[str, Any]] = {
    "asks": {"steps": [*_saves("q1 alpha"), _delete("q1 alpha")], "expect": [_sees("Delete note"), _sees("Cancel")]},
    "deletes": {"steps": [*_saves("q2 alpha"), *_saves("q2 beta"), _delete("q2 beta"), _press("Delete note")], "expect": [_note("q2 alpha")]},
    "cancels": {"steps": [*_saves("q4 alpha"), _delete("q4 alpha"), _press("Cancel")], "expect": [_note("q4 alpha")]},
    "keeps": {"steps": [*_saves("q6 alpha"), _delete("q6 alpha"), {"action": "wait", "value": "200"}, _press("Cancel"), OPEN], "expect": [_note("q6 alpha")]},
}


def _asked(raw: dict[str, dict[str, Any]], goal: str = NOTES_GOAL) -> list[str]:
    found = gap_flags(goal, _checks(raw), NOTES_PAGE)
    return [short for marker, short in ((NOT_TWICE, "twice"), (NOT_CANCELLED, "typed")) if any(marker in flag for flag in found)]


def test_a_question_that_is_cancelled_and_two_notes_that_are_saved_are_not_asked_for() -> None:
    assert _asked(NOTES) == []


def test_a_cancel_is_asked_for_where_one_check_presses_it_after_anything_else() -> None:
    """The seeded bug: "Cancel" of an open text box saved what was typed, and a check that pressed it with nothing typed was green."""
    typed = {"action": "fill", "target": {"label": "Why"}, "value": "too old"}
    for before in ([_press("Add note")], [_press("Edit q4 alpha")], [_delete("q4 alpha"), typed], [_delete("q4 alpha"), _press("Add a reason")], []):
        other = {"steps": [*_saves("q4 alpha"), *before, _press("Cancel")], "expect": [_note("q4 alpha")]}
        assert _asked({**NOTES, "other": other}) == ["typed"], before
    # No check presses it: what it cancels is not known.
    assert _asked({name: check for name, check in NOTES.items() if name in ("asks", "deletes")}) == ["typed"]


def test_one_control_is_pressed_for_two_items_only_with_another_text_before_each_press() -> None:
    def saved(*steps: dict[str, Any], expect: list[dict[str, Any]] | None = None) -> list[str]:
        return _asked({**{name: check for name, check in NOTES.items() if name != "deletes"}, "x": {"steps": list(steps), "expect": expect or [_note("q2 alpha")]}})

    one, two, new = _saves("q2 alpha"), _saves("q2 beta"), _press("New note")
    assert saved(*one, _delete("q2 alpha"), _press("Delete note")) == ["twice"]  # one note in each check
    assert saved(*one, *two) == [] and saved(new, *one, new, *two) == []
    assert saved(*one, *one) == ["twice"] and saved(*one, _press("Save note")) == ["twice"]
    assert saved(*one, _press("Edit"), *two) == ["twice"] and saved(_press("Edit"), *one, _press("Edit"), *two) == ["twice"]  # one note, changed
    assert saved(*one, _delete("q2 alpha"), _press("Delete note"), *two) == ["twice"]  # the first is gone by then
    assert saved(*one, *two, expect=[NO_ERRORS]) == ["twice"]
