"""A draft looks for a field by a label, and all the field has is a placeholder (#254).

The outline a model reads calls such a field by its placeholder: ``textbox "Note title"``. ``get_by_label`` never finds it, so the
check failed at its first step whatever the app did.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from contexer.contract.drafted import mended
from contexer.observer.playwright import capture_ui_snapshot
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

GOAL = "A note can be saved with a title"
SAYS = "oninput='said.textContent = \"typed \" + this.value'"
# A page's field, and whether it has a label that a person sees.
WITHOUT = {
    "a placeholder": f'<input placeholder="Note title" {SAYS}>',
    "a text area": f'<textarea placeholder="Note title" {SAYS}></textarea>',
    "a search box": f'<input type="search" placeholder="Note title" {SAYS}>',
    "a number": f'<input type="number" placeholder="Note title" {SAYS}>',
    "a heading that says it": f'<h2>Note title</h2><input placeholder="Note title" {SAYS}>',
}
WITH = {
    "around it": f"<label>Note title <input {SAYS}></label>",
    "for it": f'<label for="t">Note title</label><input id="t" {SAYS}>',
    "and a placeholder that says the same": f'<label for="t">Note title</label><input id="t" placeholder="Note title" {SAYS}>',
    "an aria-label": f'<input aria-label="Note title" placeholder="e.g. Milk" {SAYS}>',
    "an aria-label alone": f'<input aria-label="Note title" {SAYS}>',
    "an aria-label that says the same": f'<input aria-label="Note title" placeholder="Note title" {SAYS}>',
    "two, and one has the label": f'<input aria-label="Note title" placeholder="Note title" {SAYS}><input placeholder="Note title">',
    "a longer label beside a placeholder": f'<input aria-label="Old note title" {SAYS}><input placeholder="Note title">',
    "by its id": f'<span id="l">Note title</span><input aria-labelledby="l" {SAYS}>',
    "with a mark": f'<label for="t">Note title *</label><input id="t" {SAYS}>',
    "in a form of two": f'<form><label>Note title <input {SAYS}></label><label>Body <textarea></textarea></label></form>',
}


def _page(body: str) -> str:
    return f"<!doctype html><title>Notes</title><link rel=icon href=data:,><main>{body}<p id=said></p></main>"


def _drafted(label: str = "Note title") -> Check:
    field = {"label": label}
    return Check.model_validate(
        {
            "steps": [{"action": "goto", "value": "/"}, {"action": "fill", "target": field, "value": "100"}],
            "expect": [{"kind": "value", "target": field, "equals": "100"}, {"kind": "visible", "target": {"text": "typed 100"}}],
        }
    )


def _made(check: Check, seen: str | None, goal: str = GOAL, said: str = "It is saved", correction: str = "") -> Check:
    [[(_id, _said, made)]] = mended(goal, [("saves", said, check)], seen, correction=correction)
    return made


async def _outlines(pages: dict[str, str]) -> dict[str, str]:
    """What a draft is given of each page."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        found: dict[str, str] = {}
        for name, body in pages.items():
            await page.set_content(_page(body))
            found[name] = await capture_ui_snapshot(page, None)
        await browser.close()
    return found


async def _passing(tmp_path: Path, checks: dict[str, tuple[str, Check]]) -> set[str]:
    """Which of ``checks`` pass, each on its own page."""
    passed: set[str] = set()
    for n, (name, (body, check)) in enumerate(checks.items()):
        site = tmp_path / str(n)
        site.mkdir()
        (site / "index.html").write_text(_page(body), encoding="utf-8")
        with StaticAppServer(site) as server:
            [result] = await CheckRunner(action_timeout=1.5, expect_timeout=1.0, replay_failed=False).run(server.url, [("c", check)])
        passed |= {name} if result.passed else set()
    return passed


@pytest.mark.anyio
async def test_a_field_with_no_label_is_found_by_its_role(tmp_path: Path) -> None:
    seen = await _outlines(WITHOUT)
    made = {name: _made(_drafted(), seen[name]) for name in WITHOUT}
    target = {"role": "textbox", "name": "Note title"}
    for name, check in made.items():
        for one in (check.steps[1].target, check.expect[0].target):
            assert one is not None and one.model_dump(exclude_none=True) == target, (name, seen[name])
    assert await _passing(tmp_path, {name: (WITHOUT[name], check) for name, check in made.items()}) == set(WITHOUT)


@pytest.mark.anyio
async def test_the_label_as_it_was_drafted_finds_no_placeholder(tmp_path: Path) -> None:
    assert await _passing(tmp_path, {"a placeholder": (WITHOUT["a placeholder"], _drafted())}) == set()


@pytest.mark.anyio
async def test_a_label_that_is_there_stays_as_it_was_drafted(tmp_path: Path) -> None:
    seen = await _outlines(WITH)
    for name in WITH:
        assert _made(_drafted(), seen[name]) == _drafted(), (name, seen[name])
    assert await _passing(tmp_path, {name: (body, _drafted()) for name, body in WITH.items()}) == set(WITH)


@pytest.mark.parametrize(
    "seen",
    [
        None,
        "",
        '- main:\n  - button "Add"',  # the work may bring the field
        '- main:\n  - textbox "Old note title"',
        '- main:\n  - combobox "Note title"\n- placeholder="Note title"',  # a field with a list, which is no text box
        '- main:\n  - checkbox "Note title"\n- placeholder="Note title"',
        '- main:\n  - textbox "Note title"',  # nothing says that it is a placeholder
    ],
)
def test_a_label_the_page_has_no_field_for_stays(seen: str | None) -> None:
    assert _made(_drafted(), seen) == _drafted()


def test_where_it_is_looked_for_is_kept() -> None:
    step: dict[str, Any] = {"action": "fill", "target": {"label": "note title", "within": {"role": "article", "name": "Milk"}}, "value": "1"}
    check = Check.model_validate({"steps": [step], "expect": [{"kind": "visible", "target": {"text": "typed 1"}}]})
    target = _made(check, '- main:\n  - textbox "Note title"\n- placeholder="Note title"').steps[0].target
    assert target is not None and target.describe() == 'textbox "note title" in article "Milk"'


FIELD = '- main:\n  - textbox "Category"\n- placeholder="Category"'


@pytest.mark.parametrize(
    "words",
    [
        "Give the Category field a real label for screen readers",
        "Make the form accessible",
        "Every input gets an aria-label",
        "Fix the a11y of the note form",
        "Turn Category into a dropdown",
        "Category is a choice of three",
        "Typing in Category shows suggestions",
        "Category gets an autocomplete",
        "The user selects a category",
        "Every field has its name visible above it, not only as a placeholder",
        "Blind users can tell what the Category field is for",
        "Put a caption on the Category field",
        "The form works with NVDA and JAWS",
        "Recent searches appear below the search field",
        "The city field completes the name",
        "Names are shown while the user types",
        "Matches are listed as you type",
    ],
)
def test_a_label_the_work_is_about_stays(words: str) -> None:
    """The label is what has to be built, or the field becomes a list: the role would pass the app as it is, or fail the right one."""
    check = _drafted("Category")
    assert _made(check, FIELD) != check  # with no such word
    assert _made(check, FIELD, goal=words) == _made(check, FIELD, said=words) == _made(check, FIELD, correction=words) == check


def test_a_check_that_selects_keeps_its_label() -> None:
    target = {"label": "Category"}
    steps = [{"action": "select", "target": target, "value": "Work"}]
    check = Check.model_validate({"steps": steps, "expect": [{"kind": "value", "target": target, "equals": "work"}]})
    assert _made(check, FIELD) == check


def test_a_name_two_fields_have_stays() -> None:
    for more in ('  - textbox "Category"\n', '  - combobox "Category filter"\n'):
        seen = FIELD.replace("- placeholder", f"{more}- placeholder")
        assert _made(_drafted("Category"), seen) == _drafted("Category"), more
    assert _made(_drafted("Category"), FIELD + '\n- placeholder="Category"') == _drafted("Category")


CATEGORY = {"label": "Category"}
OPEN = {"action": "goto", "value": "/"}
FILL = {"action": "fill", "target": CATEGORY, "value": "Work"}
OTHER = {"action": "fill", "target": {"label": "Title"}, "value": "Milk"}
SHOWN = FIELD.replace("- placeholder", '  - heading "Notes" [level=1]\n  - button "Add"\n- placeholder')
THERE = {"kind": "visible", "target": CATEGORY}
ONLY_THE_FIELD: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {
    "it is there": ([OPEN], [THERE]),
    "it is there after typing": ([OPEN, FILL], [THERE]),
    "it holds what was typed": ([OPEN, FILL], [{"kind": "value", "target": CATEGORY, "equals": "Work"}]),
    "its state": ([OPEN, FILL], [{"kind": "attribute", "target": CATEGORY, "attribute": "required", "equals": ""}]),
    "the field by its placeholder": ([OPEN, FILL], [{"kind": "visible", "target": {"placeholder": "Category"}}]),
    "its caption": ([OPEN, FILL], [{"kind": "visible", "target": {"text": "Category:"}}]),
    "its caption by a selector": ([OPEN, FILL], [{"kind": "text", "target": {"css": "label[for=c]"}, "changed": True}]),
    "its caption by a test id": ([OPEN, FILL], [{"kind": "visible", "target": {"test_id": "category-caption"}}]),
    "and no errors": ([OPEN, FILL], [THERE, {"kind": "no_errors"}]),
    "and what the page shows already": ([OPEN, FILL], [THERE, {"kind": "visible", "target": {"role": "heading", "name": "Notes"}}]),
    "and a text that is there already": ([OPEN, FILL], [THERE, {"kind": "text", "target": {"role": "heading"}, "contains": "Notes"}]),
    "and what was never there": ([OPEN, FILL], [THERE, {"kind": "hidden", "target": {"text": "Error"}}]),
    "and another field it typed into": ([OPEN, FILL, OTHER], [THERE, {"kind": "value", "target": {"label": "Title"}, "equals": "Milk"}]),
    "and a result it does not use the field for": ([OPEN, OTHER], [THERE, {"kind": "visible", "target": {"text": "Milk"}}]),
}


@pytest.mark.parametrize("name", ONLY_THE_FIELD)
def test_a_check_that_is_about_the_field_keeps_its_label(name: str) -> None:
    """Whatever words the goal has for it: found by its placeholder, the check passes on the app as it is."""
    steps, expect = ONLY_THE_FIELD[name]
    check = Check.model_validate({"steps": steps, "expect": expect})
    assert _made(check, SHOWN, goal="People can tell what each box is for") == check


RESULTS: list[dict[str, Any]] = [
    {"kind": "visible", "target": {"text": "Work"}},
    {"kind": "visible", "target": {"text": "Category: Work"}},  # it says what was typed, which no caption does
    {"kind": "count", "target": {"role": "listitem"}, "min": 1, "max": 1},
    {"kind": "hidden", "target": {"role": "heading", "name": "Notes"}},
    {"kind": "hidden", "target": {"text": "Work"}},
    {"kind": "text", "target": {"test_id": "total"}, "equals": "1 note"},
    {"kind": "url", "contains": "/notes/1"},
]


@pytest.mark.parametrize("result", RESULTS)
def test_a_field_on_the_way_to_a_result_is_found_by_its_role(result: dict[str, Any]) -> None:
    add = {"action": "click", "target": {"role": "button", "name": "Add"}}
    made = _made(Check.model_validate({"steps": [OPEN, FILL, add], "expect": [result, THERE]}), SHOWN)
    for target in (made.steps[1].target, made.expect[1].target):
        assert target is not None and target.describe() == 'textbox "Category"'


def test_a_goal_about_done_tasks_is_not_taken_for_one_about_suggestions() -> None:
    for goal in ("A todo can be completed", "Complete a task and it moves to the end"):
        assert _made(_drafted("Category"), FIELD, goal=goal) != _drafted("Category")


@pytest.mark.anyio
async def test_what_the_outline_says_of_a_label_is_no_word_of_the_page() -> None:
    """A check for a field called "label" or "name" was told that the page has it."""
    page = {"one": '<input aria-label="Colour" placeholder="Colour">'}
    line = (await _outlines(page))["one"].splitlines()[-1]
    assert line.startswith('- placeholder="Colour" ') and not re.search(r"\w", line.removeprefix('- placeholder="Colour"'))
