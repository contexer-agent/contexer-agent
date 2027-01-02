"""A draft looks for a field by a label, and all the field has is a placeholder (#254).

The outline a model reads calls such a field by its placeholder: ``textbox "Note title"``. ``get_by_label`` never finds it, so the
check failed at its first step whatever the app did.
"""

from __future__ import annotations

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
    "a longer one beside it": f'<input placeholder="Note title" {SAYS}><input placeholder="Old note title">',
    "a heading that says it": f'<h2>Note title</h2><input placeholder="Note title" {SAYS}>',
}
WITH = {
    "around it": f"<label>Note title <input {SAYS}></label>",
    "for it": f'<label for="t">Note title</label><input id="t" {SAYS}>',
    "and a placeholder that says the same": f'<label for="t">Note title</label><input id="t" placeholder="Note title" {SAYS}>',
    "an aria-label": f'<input aria-label="Note title" placeholder="e.g. Milk" {SAYS}>',
    "an aria-label alone": f'<input aria-label="Note title" {SAYS}>',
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


def _made(check: Check, seen: str | None) -> Check:
    [[(_id, _said, made)]] = mended(GOAL, [("saves", "It is saved", check)], seen)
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
        '- main:\n  - combobox "Note title"',
        '- main:\n  - checkbox "Note title"\n- placeholder="Note title"',
        '- main:\n  - textbox "Note title"',  # nothing says that it is a placeholder
    ],
)
def test_a_label_the_page_has_no_field_for_stays(seen: str | None) -> None:
    assert _made(_drafted(), seen) == _drafted()


def test_where_it_is_looked_for_is_kept() -> None:
    step: dict[str, Any] = {"action": "fill", "target": {"label": "note title", "within": {"role": "article", "name": "Milk"}}, "value": "1"}
    check = Check.model_validate({"steps": [step], "expect": [{"kind": "no_errors"}]})
    target = _made(check, '- main:\n  - textbox "Note title"\n- placeholder="Note title"').steps[0].target
    assert target is not None and target.describe() == 'textbox "note title" in article "Milk"'
