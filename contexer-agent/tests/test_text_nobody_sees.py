"""A text that is in the page and not drawn is not read as one that a person sees (#565).

The browser gives all the words of an element that is not drawn as its text. An app that has "Saved" in its page and never
shows it passed a check for that text, and one that shows it failed a check that the text changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Locator

from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

PAGE = """<!doctype html><title>x</title><link rel="icon" href="data:,"><style>.off { display: none }</style>
<button onclick="PRESSED">Save</button><main>BODY</main>"""
NOTE: dict[str, Any] = {"css": ".note"}
SAVED = {"kind": "text", "target": NOTE, "contains": "Saved"}
CHANGED = {"kind": "text", "target": NOTE, "changed": True}
SAVE = {"action": "click", "target": {"role": "button", "name": "Save"}}
UNSEEN = '<p class="note" hidden>Saved at 9</p>'


async def _judged(site: Path, body: str, expect: dict[str, Any], *steps: dict[str, Any], pressed: str = "") -> CheckResult:
    (site / "index.html").write_text(PAGE.replace("BODY", body).replace("PRESSED", pressed), encoding="utf-8")
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": [expect]})
    with StaticAppServer(site) as server:
        [result] = await CheckRunner(replay_failed=False, expect_timeout=1.0).run(server.url, [("c0", check)])
    return result


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (UNSEEN, "it has the hidden attribute"),
        ('<p class="note off">Saved at 9</p>', "it is not displayed"),
        ('<div id="done" hidden><p class="note">Saved at 9</p></div>', 'it is inside <div id="done">, which has the hidden attribute'),
        ('<dialog id="ask"><p class="note">Saved at 9</p></dialog>', 'it is inside <dialog id="ask">, which is not displayed'),
        ('<div class="note" hidden>Saved at 9<select><option></option></select></div>', "it has the hidden attribute"),
    ],
    ids=["hidden", "by a class", "in a hidden parent", "in a closed dialog", "with a dropdown in it"],
)
@pytest.mark.parametrize("says", [{"contains": "Saved"}, {"equals": "Saved at 9"}, {"matches": r"at \d"}], ids=lambda says: next(iter(says)))
async def test_a_text_that_is_not_drawn_is_not_there(tmp_path: Path, body: str, why: str, says: dict[str, Any]) -> None:
    result = await _judged(tmp_path, body, {"kind": "text", "target": NOTE, **says})
    assert not result.passed and "present but not visible" in result.summary() and why in result.summary(), result.summary()


@pytest.mark.parametrize(
    "body",
    [
        '<p class="note">Saved at 9</p>',
        '<p class="note" style="position: absolute; width: 1px; height: 1px; overflow: hidden">Saved at 9</p>',
        '<div class="note" style="display: contents">Saved at 9</div>',
        '<div class="note" style="height: 0"><span style="position: absolute">Saved at 9</span></div>',
        '<select><option class="note">Saved at 9</option></select>',
        '<p class="note" hidden>Not yet</p><p class="note">Saved at 9</p>',
    ],
    ids=["drawn", "for a screen reader", "no box of its own", "no height", "an option", "beside a hidden one"],
)
async def test_a_text_that_is_there_is_read(tmp_path: Path, body: str) -> None:
    result = await _judged(tmp_path, body, SAVED)
    assert result.passed, result.summary()


async def test_an_empty_text_that_is_not_drawn_is_empty(tmp_path: Path) -> None:
    result = await _judged(tmp_path, '<p class="note" hidden></p>', {"kind": "text", "target": NOTE, "equals": ""})
    assert result.passed, result.summary()


SHOWS = "document.querySelector('.note').hidden = false"


@pytest.mark.parametrize(
    ("pressed", "passes"), [(SHOWS, True), (f"setTimeout(() => {{ {SHOWS} }}, 400)", True), ("", False)], ids=["shows it", "a moment later", "dead button"]
)
@pytest.mark.parametrize("expect", [SAVED, CHANGED], ids=["says", "changed"])
async def test_a_message_that_the_click_shows(tmp_path: Path, expect: dict[str, Any], pressed: str, passes: bool) -> None:
    result = await _judged(tmp_path, UNSEEN, expect, SAVE, pressed=pressed)
    assert result.passed is passes, result.summary()


async def test_a_message_that_the_page_shows_by_itself_is_no_answer_to_the_click(tmp_path: Path) -> None:
    """It is hidden until the page has loaded its data; the button does nothing."""
    result = await _judged(tmp_path, f"{UNSEEN}<script>setTimeout(() => {{ {SHOWS} }}, 800)</script>", CHANGED, SAVE)
    assert not result.passed and "Saved at 9" in result.summary(), result.summary()


async def test_a_text_that_the_browser_has_no_words_for_is_said_to_be_one(tmp_path: Path) -> None:
    result = await _judged(tmp_path, '<svg width="99" height="20"><text class="note" y="15">Saved at 9</text></svg>', SAVED)
    assert not result.passed and "Node is not an HTMLElement" in result.summary(), result.summary()


@pytest.mark.parametrize(
    ("pressed", "passes"),
    [("NOTE.hidden = true", True), ("", False), ("NOTE.hidden = true; setTimeout(() => { NOTE.hidden = false }, 300)", False)],
    ids=["closes it", "dead button", "only for a moment"],
)
async def test_a_message_that_the_click_takes_away_has_changed(tmp_path: Path, pressed: str, passes: bool) -> None:
    body = '<p class="note">Draft</p>'
    result = await _judged(tmp_path, body, CHANGED, SAVE, pressed=pressed.replace("NOTE", "document.querySelector('.note')"))
    assert result.passed is passes, result.summary()


@pytest.mark.parametrize(("contains", "times", "passes"), [("Saved", 99, False), ("Draft", 1, True)], ids=["only hidden", "drawn"])
async def test_a_list_that_is_drawn_anew_between_the_choice_and_the_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contains: str, times: int, passes: bool
) -> None:
    """The first one in sight is chosen by its place, and the hidden one stands there when it is read."""
    drawn = '<p class="note">Draft</p>'
    asked_for = 0
    draw = "(html) => { document.querySelector('main').innerHTML = html }"

    def draws_first(name: str) -> None:
        ask = getattr(Locator, name)

        async def asked(self: Locator, *args: Any, **options: Any) -> Any:
            nonlocal asked_for
            asked_for += 1
            await self.page.evaluate(draw, UNSEEN + drawn if asked_for <= times else drawn + UNSEEN)
            try:
                return await ask(self, *args, **options)
            finally:
                await self.page.evaluate(draw, drawn + UNSEEN)

        monkeypatch.setattr(Locator, name, asked)

    draws_first("evaluate")
    draws_first("inner_text")
    result = await _judged(tmp_path, drawn + UNSEEN, {**SAVED, "contains": contains})
    assert result.passed is passes, result.summary()
