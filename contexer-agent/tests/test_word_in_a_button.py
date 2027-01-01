"""A word that is expected to be gone, and the button that has it in its name (#603).

Seen live: "Reopen" takes "Resolved" off an entry and brings "Mark as resolved" back. A text is found as a part of any text,
so the check that expects both failed the right app, and a coding turn was paid for it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

PAGE = """<!doctype html><title>App</title><link rel="icon" href="data:,">
<ul><li aria-label="Headache"><p>headache, severity 3<b></b></p><button>Mark as resolved</button></li></ul><script>
const li = document.querySelector("li"), button = li.querySelector("button"), badge = li.querySelector("b");
button.onclick = () => {
  if (button.textContent === "Mark as resolved") { badge.textContent = "Resolved"; button.textContent = "Reopen"; return; }
  __REOPEN__
};
</script>"""
RIGHT = 'badge.textContent = ""; button.textContent = "Mark as resolved";'
ITEM = {"role": "listitem", "name": "Headache"}


def _button(name: str) -> dict[str, Any]:
    return {"role": "button", "name": name, "within": ITEM}


GONE = {"kind": "hidden", "target": {"text": "Resolved", "within": ITEM}}
BACK = {"kind": "visible", "target": _button("Mark as resolved")}


async def _passes(folder: Path, expect: list[dict[str, Any]], reopen: str = RIGHT, page: str = PAGE) -> list[bool]:
    (folder / "index.html").write_text(page.replace("__REOPEN__", reopen), encoding="utf-8")
    steps = [{"action": "click", "target": _button(name)} for name in ("Mark as resolved", "Reopen")]
    with StaticAppServer(folder) as server:
        runner = CheckRunner(expect_timeout=0.5, replay_failed=False)
        [result] = await runner.run(server.url, [("c", Check.model_validate({"steps": steps, "expect": expect}))])
    assert not result.failed_step, result.failed_step
    return [outcome.passed for outcome in result.outcomes]


@pytest.mark.anyio
@pytest.mark.parametrize("gone", [GONE, {"kind": "count", "target": {"text": "Resolved"}, "max": 0, "within": ITEM}], ids=["hidden", "count"])
async def test_a_button_that_comes_back_is_not_the_word_in_its_name(tmp_path: Path, gone: dict[str, Any]) -> None:
    assert await _passes(tmp_path, [gone, BACK]) == [True, True]


WRONG = {
    "the badge stays": 'button.textContent = "Mark as resolved";',
    "the badge stays as text beside the button": 'badge.remove(); li.append("Resolved"); button.textContent = "Mark as resolved";',
    "in one element with the button": 'badge.textContent = ""; button.textContent = "Mark as resolved"; const p = document.createElement("p"); li.append(p); p.append("Resolved ", button);',
    "in a shadow root": 'badge.innerHTML = "<span></span>"; badge.firstChild.attachShadow({mode: "open"}).innerHTML = "<i>Resolved</i>"; button.textContent = "Mark as resolved";',
    "as another button": 'badge.innerHTML = "<input type=button value=Resolved>"; button.textContent = "Mark as resolved";',
    "a letter each": 'badge.style.display = "flex"; badge.innerHTML = [..."Resolved"].map((c) => `<i>${c}</i>`).join(""); button.textContent = "Mark as resolved";',
    "as the same words in a sentence": 'badge.textContent = "You did mark as resolved this one"; button.textContent = "Mark as resolved";',
    "in other letters": 'badge.textContent = "RESOLVED"; button.textContent = "Mark as resolved";',
}


@pytest.mark.anyio
@pytest.mark.parametrize("reopen", WRONG.values(), ids=WRONG)
async def test_a_mark_that_stays_beside_the_button_fails(tmp_path: Path, reopen: str) -> None:
    assert await _passes(tmp_path, [GONE, BACK], reopen) == [False, True]


@pytest.mark.anyio
async def test_only_a_button_the_check_expects_to_see_is_left_out(tmp_path: Path) -> None:
    assert await _passes(tmp_path, [GONE]) == [False]
    assert await _passes(tmp_path, [GONE, {**BACK, "kind": "hidden"}]) == [False, False]
    # Of another place it says nothing.
    assert await _passes(tmp_path, [GONE, {"kind": "visible", "target": {"role": "button", "name": "Mark as resolved"}}]) == [False, True]
    # The button never came back: the word is gone, and the button is missing.
    assert await _passes(tmp_path, [GONE, BACK], 'badge.textContent = "";') == [True, False]
