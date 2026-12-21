"""A scope named by its text is found when its words sit in neighbouring elements (#313).

Seen on two live runs: a guestbook entry is ``<li><strong>A</strong><span>First message</span><button>Pin</button></li>``.
The Intent agent read it as a list item saying "A First message" and scoped its steps to that. The page's own
text of the item is "AFirst messagePin": no space where one element ends and the next begins, so the name was
not whole words of it, "no listitem on the page to look in", and six of twelve checks could not be checked in
all three attempts. A coding agent in the other run was told to add an ``aria-label`` to every item.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Guestbook</title><link rel="icon" href="data:,"></head>
<body>
  <ul aria-label="Entries">
    <li><strong>A</strong><span>First message</span><button>Pin</button><span data-testid="state">no</span></li>
    <li><strong>B</strong><span>Second message</span><button>Pin</button><span data-testid="state">no</span></li>
    <li><strong>Item</strong><span>10</span><button>Pin</button><span data-testid="state">no</span></li>
    <li><strong>Twin</strong><span>entry</span><button>Pin</button></li>
    <li><strong>Twin</strong><span>entry</span><button>Pin</button></li>
  </ul>
  <script>
    document.addEventListener("click", (event) => {
      if (event.target.tagName !== "BUTTON") return;
      const item = event.target.closest("li");
      const pinned = event.target.textContent === "Pin";
      setTimeout(() => {  // as an app that asks its server first: the item reads differently a moment later
        event.target.textContent = pinned ? "Unpin" : "Pin";
        const state = item.querySelector("[data-testid=state]");
        if (state) state.textContent = pinned ? "pinned" : "no";
      }, 300);
    });
  </script>
</body></html>
"""


def entry(name: str) -> dict[str, str]:
    return {"role": "listitem", "name": name}


def state(inside: str, says: str) -> dict[str, Any]:
    return {"kind": "text", "target": {"test_id": "state", "within": entry(inside)}, "equals": says}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0, replay_failed=False)


async def ran(runner: CheckRunner, url: str, steps: list[dict[str, Any]], *expect: dict[str, Any]):
    [result] = await runner.run(url, [("pieces", Check.model_validate({"steps": steps, "expect": list(expect)}))])
    return result


@pytest.mark.anyio
async def test_a_scope_whose_words_are_in_neighbouring_elements_is_found(runner: CheckRunner, app_url: str) -> None:
    pin = {"role": "button", "name": "Pin", "within": entry("B Second message")}
    result = await ran(
        runner,
        app_url,
        [{"action": "click", "target": pin}],
        state("B Second message", "pinned"),
        state("A First message", "no"),
    )
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_part_of_a_word_is_still_no_match(runner: CheckRunner, app_url: str) -> None:
    """ "Item 1" is not "Item 10" (#298), also when the pieces are in two elements."""
    pin = {"role": "button", "name": "Pin", "within": entry("Item 1")}
    result = await ran(runner, app_url, [{"action": "click", "target": pin}], state("A First message", "no"))
    assert not result.passed
    assert 'no listitem "Item 1" on the page to look in' in result.summary()


@pytest.mark.anyio
async def test_two_items_that_read_the_same_are_still_not_chosen_among(runner: CheckRunner, app_url: str) -> None:
    pin = {"role": "button", "name": "Pin", "within": entry("Twin entry")}
    result = await ran(runner, app_url, [{"action": "click", "target": pin}], state("A First message", "no"))
    assert not result.passed
    assert "matched 2 elements on the page" in result.summary()


@pytest.mark.anyio
async def test_an_expectation_about_such_an_item_and_a_count_in_it_find_it_too(
    runner: CheckRunner, app_url: str
) -> None:
    result = await ran(
        runner,
        app_url,
        [{"action": "click", "target": {"role": "button", "name": "Pin", "within": entry("A First message")}}],
        {"kind": "visible", "target": entry("A First message")},
        {"kind": "count", "target": {"text": "pinned"}, "within": entry("A First message"), "min": 1, "max": 1},
        {"kind": "count", "target": {"text": "pinned"}, "within": entry("B Second message"), "max": 0},
        {"kind": "hidden", "target": entry("Z No such entry")},
    )
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_the_item_is_still_found_when_its_text_changes_between_two_steps(
    runner: CheckRunner, app_url: str
) -> None:
    """Pin then Unpin in the same item with no step between: the item says "Pin" when the second step looks
    for it and "Unpin" a moment later. A scope frozen to the item's whole text waited for an item that was gone."""
    inside = entry("B Second message")
    result = await ran(
        runner,
        app_url,
        [
            {"action": "click", "target": {"role": "button", "name": "Pin", "within": inside}},
            {"action": "click", "target": {"role": "button", "name": "Unpin", "within": inside}},
        ],
        state("B Second message", "no"),
    )
    assert result.passed, result.summary()
