"""A name that is expected to be gone, and an older control whose longer name holds it (#346).

Seen on a live run: a profile page has a button "Save profile and spending" from the start. "Add loan" opens a
form with a button "Save", "Cancel" closes it, and the check expects ``button "Save" is hidden``. The form was
gone and the check failed, because "Save" is whole words of the longer name (#298). The coding agent was told
so, and renamed the profile's button, which nobody had asked for.

The verdict stays: a name that came and went does not say that the longer one is another control. "Delete Milk"
opens a dialog with "Delete"; the dialog closes, the milk stays, and "Delete Milk" is what says so. Code says two
things instead. The evidence names the element that holds the name, and that it was there before. And when no step
of the check acted on it, the failure is a check in doubt (``crew/checkfacts.py``): no coding turn is spent on it,
and a person decides.

A check can also say that it means the one called exactly that (``"exactly": true``). Then the older one is not in its way,
under the same conditions and no others.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.controller.prompts import repair_prompt
from contexer.crew.checkfacts import suspected
from contexer.graph.doubt import doubted_labels, only_doubted
from contexer.verification.checks import Check, CheckResult, Expectation, ExpectationOutcome
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from tests.test_repair_prompt import run_result, todo

# `on(name, act)`: what a click on the button called exactly that does. `dialog(yes, act)`: opens one with "Cancel".
PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>App</title><link rel="icon" href="data:,"></head>
<body>
  <div id="page">__BODY__</div>
  <div id="dialog"></div>
  <script>
    const at = (id) => document.getElementById(id);
    const acts = {};
    const on = (name, act) => { acts[name] = act; };
    const close = () => { at("dialog").innerHTML = ""; };
    const dialog = (yes, act, title) => {
      at("dialog").innerHTML = (title ? "<h2>" + title + "</h2>" : "") + "<button>" + yes + "</button><button>Cancel</button>";
      on(yes, () => { close(); if (act) act(); });
    };
    on("Cancel", close);
    document.addEventListener("click", (event) => { if (event.target.tagName === "BUTTON") acts[event.target.textContent]?.(); });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });
    __SCRIPT__
  </script>
</body></html>
"""
PROFILE = "<button>Save profile and spending</button><button>Add loan</button>"
LIST = "<ul><li>Milk <button>Delete Milk</button></li></ul>"
FILTER = '<button>Show stopped only</button><ul><li>Metformin 500 mg <button>Stop</button></li><li>Aspirin 20 mg</li></ul>'
ALL = "<button>Delete Milk</button><button>Delete Eggs</button><button>Delete all</button>"
PAGES = {
    "form": (PROFILE, "on('Add loan', () => dialog('Save'));"),
    "form-stays": (PROFILE, "on('Add loan', () => dialog('Save')); on('Cancel', () => {});"),
    "form-renamed": (PROFILE, "on('Add loan', () => dialog('Save')); on('Cancel', () => { at('dialog').innerHTML = '<button>Save loan</button>'; });"),
    "drawn-again": (PROFILE, "on('Add loan', () => dialog('Save')); on('Cancel', () => { close(); at('page').innerHTML = at('page').innerHTML; });"),
    "delete-does-nothing": (LIST, "on('Delete Milk', () => dialog('Delete'));"),
    "delete-draws-again": (LIST, "on('Delete Milk', () => dialog('Delete', () => { at('page').innerHTML = at('page').innerHTML; }));"),
    "delete": (LIST, "on('Delete Milk', () => dialog('Delete', () => { at('page').innerHTML = ''; }));"),
    "no-dialog": (LIST, ""),
    "delete-all": (ALL, "on('Delete all', () => dialog('Delete'));"),
    "clear": (LIST + "<button>Clear list</button>", "on('Clear list', () => dialog('Delete'));"),
    "clear-not-saved": (LIST + "<button>Clear list</button>", "on('Clear list', () => dialog('Delete', () => { document.querySelector('ul').innerHTML = ''; }));"),
    "toolbar": (
        "<button>Delete Milk</button><button>Delete Eggs</button><p><button>Delete selected</button></p>",
        "on('Delete selected', () => dialog('Delete', () => { document.querySelector('p').remove(); }));",
    ),
    "upgrade": ("<button>Upgrade to Pro</button>", "on('Upgrade to Pro', () => dialog('Upgrade'));"),
    "publish": ("<button>Publish post</button>", "on('Publish post', () => dialog('Publish'));"),
    "plans": ("<button>Upgrade to Pro</button><button>See plans</button>", "on('See plans', () => dialog('Upgrade'));"),
    "archive": ("<h3>Buy milk (due today)</h3><button>Archive</button>", "on('Archive', () => dialog('Yes', null, 'Buy milk'));"),
    "filter": (FILTER, ""),
}


def button(name: str) -> dict[str, str]:
    return {"role": "button", "name": name}


def click(*names: str) -> list[dict[str, Any]]:
    return [{"action": "click", "target": button(name)} for name in names]


def hidden(name: str, role: str = "button") -> dict[str, Any]:
    return {"kind": "hidden", "target": {"role": role, "name": name}}


def exactly(name: str, role: str = "button") -> dict[str, Any]:
    return {**hidden(name, role), "exactly": True}


def none(name: str) -> dict[str, Any]:
    return {"kind": "count", "target": button(name), "max": 0}


KEY = {"action": "press", "value": "Tab"}, {"action": "press", "value": "Enter"}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    for name, (body, script) in PAGES.items():
        (site / f"{name}.html").write_text(PAGE.replace("__BODY__", body).replace("__SCRIPT__", script), encoding="utf-8")
    (site / "index.html").write_text("<title>Start</title>", encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=0.5, replay_failed=False)


async def ran(runner: CheckRunner, url: str, page: str, steps: list[dict[str, Any]], *expect: dict[str, Any]) -> CheckResult:
    there = {"action": "goto", "value": f"/{page}.html"}
    [result] = await runner.run(url, [("gone", Check.model_validate({"steps": [there, *steps], "expect": list(expect)}))])
    return result


# -- wrong apps: what the check is about is still there. Each fails, and goes to repair with nothing said of its age ----


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("page", "steps", "expected"),
    [
        ("delete-does-nothing", click("Delete Milk", "Delete"), hidden("Delete")),
        ("delete-does-nothing", click("Delete Milk", "Delete"), none("Delete")),
        ("delete-does-nothing", [*KEY, *click("Delete")], hidden("Delete")),  # the same with the keyboard
        ("delete-draws-again", click("Delete Milk", "Delete"), hidden("Delete")),  # another node, and the same button
        ("no-dialog", click("Delete Milk"), hidden("Delete")),
        ("delete-all", click("Delete all", "Delete"), none("Delete")),
        # A step pressed "Delete" itself, and the check counts what is left to delete: the rows that stayed say so.
        ("clear", click("Clear list", "Delete"), none("Delete")),
        ("clear", [*click("Clear list", "Delete")], hidden("Milk", "listitem")),
        ("toolbar", click("Delete selected", "Delete"), none("Delete")),
        ("form", click("Add loan", "Save"), none("Save")),  # a right app, and nothing tells it from the two above
        ("upgrade", click("Upgrade to Pro", "Upgrade"), hidden("Upgrade")),
        ("publish", click("Publish post", "Publish"), hidden("Publish")),
        ("form-stays", click("Add loan", "Cancel"), hidden("Save")),
        ("form-renamed", click("Add loan", "Cancel"), hidden("Save")),
        # A list that a filter should have shortened: an item's own text is always longer than the name of the check.
        ("filter", click("Show stopped only"), hidden("Metformin", "listitem")),
    ],
)
async def test_a_wrong_app_fails_and_goes_to_repair(
    runner: CheckRunner, app_url: str, page: str, steps: list[dict[str, Any]], expected: dict[str, Any]
) -> None:
    result = await ran(runner, app_url, page, steps, expected)
    [seen] = result.outcomes
    assert not seen.passed and not seen.held_before, result.summary()
    assert "before the check's steps" not in seen.actual
    assert suspected([], result) is None


@pytest.mark.anyio
async def test_a_delete_that_works_passes(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, "delete", click("Delete Milk", "Delete"), hidden("Delete"), none("Delete"))
    assert result.passed, result.summary()


# -- an older control no step acted on: the check fails as it did, and is doubted ------------------------------------

SAVES = 'button "Save profile and spending" holds that name, and it was there before the check\'s steps'
ESCAPE = {"action": "press", "value": "Escape"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("page", "steps", "expected", "says"),
    [
        ("form", click("Add loan", "Cancel"), hidden("Save"), f"visible: {SAVES}"),
        ("form", click("Add loan", "Cancel"), none("Save"), f"1 matching: {SAVES}"),
        ("form", click("Add loan", "Save"), hidden("Save"), f"visible: {SAVES}"),
        ("form", [*click("Add loan"), ESCAPE], hidden("Save"), f"visible: {SAVES}"),
        ("drawn-again", click("Add loan", "Cancel"), hidden("Save"), f"visible: {SAVES}"),
        # Wrong apps too, and code cannot tell them from the form above: a person decides, and nothing passed.
        ("plans", click("See plans", "Upgrade"), hidden("Upgrade"), 'button "Upgrade to Pro" holds that name'),
        ("archive", click("Archive", "Yes"), hidden("Buy milk", "heading"), 'heading "Buy milk (due today)" holds that name'),
    ],
)
async def test_an_older_control_no_step_acted_on_puts_the_check_in_doubt(
    runner: CheckRunner, app_url: str, page: str, steps: list[dict[str, Any]], expected: dict[str, Any], says: str
) -> None:
    result = await ran(runner, app_url, page, steps, expected)
    [seen] = result.outcomes
    assert not result.passed and seen.held_before, result.summary()
    assert says in seen.actual
    assert (fact := suspected([], result)) is not None and fact.kind == "held_before"


@pytest.mark.anyio
async def test_another_page_forgets_what_was_there_before_and_the_same_one_does_not(runner: CheckRunner, app_url: str) -> None:
    """Seen live: "Save", then the page opened again to see that the value is kept. The other button was there all the time."""
    for address, held in (("/form.html", True), ("/form-stays.html", False)):
        again = {"action": "goto", "value": address}
        result = await ran(runner, app_url, "form", [*click("Add loan", "Cancel"), again], hidden("Save"))
        assert not result.passed and result.outcomes[0].held_before is held, result.summary()


@pytest.mark.anyio
async def test_what_was_gone_and_is_back_when_the_page_is_opened_again_is_repaired(runner: CheckRunner, app_url: str) -> None:
    """The list was cleared in the page and never saved. "Delete Milk" is not the one that was there all the time."""
    again = {"action": "goto", "value": "/clear-not-saved.html"}
    result = await ran(runner, app_url, "clear-not-saved", [*click("Clear list", "Delete"), again], hidden("Delete"))
    assert not result.passed and not result.outcomes[0].held_before, result.summary()
    assert suspected([], result) is None


@pytest.mark.anyio
async def test_a_target_that_is_not_there_is_waited_for_once(app_url: str) -> None:
    runner = CheckRunner(action_timeout=3.0, expect_timeout=0.5, replay_failed=False)
    result = await ran(runner, app_url, "form", click("No such button"), hidden("Save"))
    assert result.blocked and result.duration_seconds < 5.8, result.duration_seconds


# -- a check that says it means the one called exactly that --------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("page", "steps"),
    [
        ("form", click("Add loan", "Cancel")),
        ("form", click("Add loan", "Save")),
        ("form", [*click("Add loan"), ESCAPE]),
        ("drawn-again", click("Add loan", "Cancel")),
        ("form", [*click("Add loan", "Cancel"), {"action": "goto", "value": "/form.html"}]),
    ],
)
async def test_the_one_called_exactly_that_is_gone(runner: CheckRunner, app_url: str, page: str, steps: list[dict[str, Any]]) -> None:
    result = await ran(runner, app_url, page, steps, exactly("Save"))
    [seen] = result.outcomes
    assert result.passed and not seen.held_before, result.summary()
    assert "nothing is called exactly that any more" in seen.actual and SAVES in seen.actual  # never a silent pass


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("page", "steps", "expected"),
    [
        ("form-stays", click("Add loan", "Cancel"), exactly("Save")),
        ("form-renamed", click("Add loan", "Cancel"), exactly("Save")),  # the form is open, and its button has another name
        ("form", click("Add loan")[:0], exactly("Save")),  # nothing was ever called that
        ("delete-does-nothing", click("Delete Milk", "Delete"), exactly("Delete")),
        ("delete-does-nothing", [*KEY, *click("Delete")], exactly("Delete")),
        ("delete-draws-again", click("Delete Milk", "Delete"), exactly("Delete")),
        ("no-dialog", click("Delete Milk"), exactly("Delete")),
        ("upgrade", click("Upgrade to Pro", "Upgrade"), exactly("Upgrade")),
        ("filter", click("Show stopped only"), exactly("Metformin", "listitem")),
    ],
)
async def test_it_does_not_pass_a_wrong_app(
    runner: CheckRunner, app_url: str, page: str, steps: list[dict[str, Any]], expected: dict[str, Any]
) -> None:
    result = await ran(runner, app_url, page, steps, expected)
    assert not result.passed and not result.outcomes[0].held_before, result.summary()


@pytest.mark.anyio
async def test_it_is_no_way_around_a_name_that_came_back(runner: CheckRunner, app_url: str) -> None:
    again = {"action": "goto", "value": "/clear-not-saved.html"}
    result = await ran(runner, app_url, "clear-not-saved", [*click("Clear list", "Delete"), again], exactly("Delete"))
    assert not result.passed, result.summary()


def test_who_approves_it_reads_that() -> None:
    assert Expectation.model_validate(exactly("Save")).describe() == 'button "Save" is hidden or absent (the one called exactly that)'


def test_a_check_without_it_is_the_check_it_was() -> None:
    """The key is not in what an approval covers unless it is set, so no approved contract changes."""
    for said in (hidden("Save"), {**hidden("Save"), "exactly": False}, {**hidden("Save"), "exactly": None}):
        assert "exactly" not in Expectation.model_validate(said).model_dump(exclude_none=True)
    assert Expectation.model_validate(exactly("Save")).model_dump(exclude_none=True)["exactly"] is True


@pytest.mark.parametrize(
    "expected",
    [
        {**none("Save"), "exactly": True},
        {"kind": "visible", "target": button("Save"), "exactly": True},
        {"kind": "hidden", "target": {"text": "Save"}, "exactly": True},
        {"kind": "hidden", "target": button("Save"), "within": {"role": "dialog"}, "exactly": True},
    ],
)
def test_it_is_for_a_role_and_a_name_that_are_gone_from_the_page(expected: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="'exactly' belongs to"):
        Expectation.model_validate(expected)


# -- with no browser ---------------------------------------------------------------------------------------------------


def failed(*outcomes: ExpectationOutcome, **more: Any) -> CheckResult:
    return CheckResult(criterion_id="complete-decrements", passed=False, outcomes=list(outcomes), **more)


HELD = ExpectationOutcome(description='button "Save" is hidden or absent', passed=False, actual=f"visible: {SAVES}", held_before=True)


def test_the_run_ends_for_a_person_and_no_repair_is_asked_for() -> None:
    result = run_result({"complete-decrements": failed(HELD)})
    [(label, fact)] = doubted_labels(result).items()
    assert HELD.description in fact and "no step of the check acted on it" in fact
    reason = only_doubted(result)
    assert reason.startswith("the check may be one no correct page can pass, or the app did not do it.") and fact in reason and "contexer contract approve" in reason
    prompt = repair_prompt(todo(), result, doubted={label: fact}, repeated=[], reverted_from=None)
    assert "Save profile and spending" not in prompt  # the coding agent is not shown what it would rename


def test_the_field_decides_and_never_a_text_of_the_page() -> None:
    said = ExpectationOutcome(description='text of css "main" contains "Deleted"', passed=False, actual=f'"{SAVES}"')
    assert suspected([], failed(said)) is None
    assert doubted_labels(run_result({"complete-decrements": failed(said)})) == {}


def test_a_check_with_something_else_to_repair_is_repaired() -> None:
    other = ExpectationOutcome(description='text "You are on Pro" is visible', passed=False, actual="<no matching element>")
    assert suspected([], failed(HELD, other)) is None
    assert suspected([], failed(failed_step="step 2 'click button \"Save\"'", blocked=True)) is None


def test_a_person_is_told_how_the_check_can_say_which_one_it_means() -> None:
    [(_label, fact)] = doubted_labels(run_result({"complete-decrements": failed(HELD)})).items()
    assert '"exactly": true' in fact


def test_the_fact_holds_no_text_of_the_page() -> None:
    """It goes into the Diagnoser's prompt outside what is quoted from the page."""
    fact = suspected([], failed(HELD))
    assert fact is not None and "profile" not in fact.line
