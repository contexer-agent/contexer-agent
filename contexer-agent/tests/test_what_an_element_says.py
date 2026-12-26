"""An element says a name only by what a person sees of it, and a group is not one of its own items (#413, #414, #415).

The driver's `has_text` reads every text node: the options of a closed dropdown and the parts that are not drawn too. So the
row "Lunch" was "Rent" because its dropdown offers that, and a check that adds "Rent" passed on an app that adds nothing.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

OFFERS = """
<select{size}>
<option>Groceries</option>
<option{chosen}>Rent</option>
</select>"""


def _row(name: str, *, chosen: str = "", size: str = "", more: str = "") -> str:
    return f"<li>\n<span>{name}</span>{OFFERS.format(chosen=chosen, size=size)}{more}\n<button>Delete</button>\n</li>"


def _expenses(*rows: str) -> str:
    return f'<section aria-label="Expenses">\n<ul>\n{"".join(rows)}\n</ul>\n</section>'


GROUP = "<ul>\n<li>\n<h3>{title}</h3>\n<ul>\n{items}\n</ul>\n</li>\n</ul>"
MILK = "<li>Milk <button>Delete</button></li>\n"
UNSEEN = '<li>\n<span>Lunch</span>\n<span style="{style}">Rent</span>\n</li>'
PAGES = {
    "offered": _expenses(_row("Lunch")),
    "added": _expenses(_row("Lunch"), _row("Rent")),
    "chosen": _expenses(_row("Lunch", chosen=" selected")),
    "open list": _expenses(_row("Lunch", size=' size="2"')),
    "not drawn": _expenses(UNSEEN.format(style="display: none")),
    "invisible": _expenses(UNSEEN.format(style="visibility: hidden")),
    "for a screen reader": _expenses(UNSEEN.format(style="position: absolute; width: 1px; height: 1px; overflow: hidden")),
    "without a box": _expenses(UNSEEN.format(style="display: contents")),
    "folded": _expenses("<li>\n<span>Lunch</span>\n<details>\n<summary>More</summary>\n<p>Rent</p>\n</details>\n</li>"),
    "one in a group": GROUP.format(title="Dairy", items=MILK),
    "two in a group": GROUP.format(title="Dairy", items=MILK * 2),
    "a group of that name": GROUP.format(title="Milk", items=MILK),
    "a gone item of a group": GROUP.format(title="Dairy", items='<li style="display: none">Milk</li>\n<li>Butter</li>'),
    "a tree": '<ul role="tree">\n<li role="treeitem">Dairy\n<ul role="group">\n<li role="treeitem">Milk</li>\n</ul>\n</li>\n</ul>',
    "a labelled group": '<ul>\n<li aria-label="Milk products">\n<ul>\n<li>Milk</li>\n</ul>\n</li>\n</ul>',
    "articles": "<article>\n<h3>Dairy</h3>\n<article>\n<h4>Milk</h4>\n</article>\n</article>",
    "run together": '<section aria-label="Expenses"><ul><li><span>Rent</span><button>Delete</button></li></ul></section>',
    "run together, offered": f'<section aria-label="Expenses"><ul><li><span>Lunch</span>{OFFERS.format(chosen="", size="").replace(chr(10), "")}<button>Delete</button></li></ul></section>',
    "run together, in a group": "<ul><li><h3>Dairy</h3><ul><li><b>Milk</b><i>1 l</i><button>Delete</button></li></ul></li></ul>",
}
FILES = {name: f"{number}.html" for number, name in enumerate(PAGES)}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    for name, body in PAGES.items():
        head = '<!doctype html>\n<html><head><meta charset="utf-8"><title>x</title><link rel="icon" href="data:,"></head><body>\n'
        (site / FILES[name]).write_text(f"{head}{body}\n</body></html>", encoding="utf-8")
    (site / "index.html").write_text("<title>x</title>", encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def _asked(url: str, page: str, *expect: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> list[tuple[bool, str]]:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False, settle_ms=50)
    checks = [
        ("one", Check.model_validate({"steps": [{"action": "goto", "value": f"/{FILES[page]}"}, *(steps or [])], "expect": [each]})) for each in expect
    ]
    return [(result.passed, result.outcomes[0].actual if result.outcomes else result.error or "") for result in await runner.run(url, checks)]


def _item(name: str, role: str = "listitem", **more: Any) -> dict[str, Any]:
    return {"role": role, "name": name, **more}


def _shown(target: dict[str, Any], kind: str = "visible") -> dict[str, Any]:
    return {"kind": kind, "target": target}


def _count(target: dict[str, Any], number: int, **more: Any) -> dict[str, Any]:
    return {"kind": "count", "target": target, "min": number, "max": number, **more}


EXPENSES = {"role": "region", "name": "Expenses"}
DELETE = {"role": "button", "name": "Delete"}


# -- a closed dropdown (#413) ---------------------------------------------------------


async def test_a_row_is_not_what_its_closed_dropdown_offers(app_url: str) -> None:
    seen, gone, none, inside = await _asked(
        app_url, "offered", _shown(_item("Rent")), _shown(_item("Rent"), "hidden"), _count(_item("Rent"), 0), _shown({**DELETE, "within": _item("Rent")})
    )
    assert not seen[0] and 'only an option of a closed dropdown in listitem "Lunch' in seen[1]
    assert gone[0] and none[0]
    assert not inside[0]


async def test_the_row_that_was_added_is_found_beside_the_dropdowns(app_url: str) -> None:
    results = await _asked(app_url, "added", _shown(_item("Rent")), _count(_item("Rent"), 1), _shown({**DELETE, "within": _item("Rent")}))
    assert all(passed for passed, _said in results), results


@pytest.mark.parametrize("page", ["chosen", "open list", "for a screen reader", "without a box"])
async def test_what_a_person_can_see_or_hear_of_a_row_is_what_it_says(app_url: str, page: str) -> None:
    [seen] = await _asked(app_url, page, _shown(_item("Rent")))
    assert seen[0], seen


@pytest.mark.parametrize("page", ["not drawn", "invisible", "folded"])
async def test_a_part_that_is_not_drawn_says_nothing(app_url: str, page: str) -> None:
    seen, gone = await _asked(app_url, page, _shown(_item("Rent")), _shown(_item("Rent"), "hidden"))
    assert not seen[0] and "only a part of listitem" in seen[1] and "that is not in sight" in seen[1]
    assert gone[0]


async def test_a_dropdown_is_still_called_by_what_it_offers(app_url: str) -> None:
    """Many have no label, and a check names one by its first option. After another is chosen it is the same dropdown."""
    shown = await _asked(app_url, "offered", _shown({"role": "combobox", "name": "Rent"}), _count({"role": "option", "name": "Rent"}, 1))
    assert all(passed for passed, _said in shown), shown


async def test_choosing_an_option_works_as_before(app_url: str) -> None:
    """And then the row says it: the same check that failed before the step."""
    choose = [{"action": "select", "target": {"role": "combobox", "name": "Groceries"}, "value": "Rent"}]
    [chosen] = await _asked(app_url, "offered", _shown(_item("Rent")), steps=choose)
    assert chosen[0], chosen


async def test_the_text_of_a_row_is_not_what_its_dropdown_offers(app_url: str) -> None:
    says = {"kind": "text", "target": _item("Lunch"), "contains": "Rent"}
    [offered] = await _asked(app_url, "offered", says)
    [chosen] = await _asked(app_url, "chosen", says)
    [listed] = await _asked(app_url, "open list", says)
    assert not offered[0] and "Rent" not in offered[1].partition("(")[0], offered
    assert chosen[0] and listed[0]


async def test_the_text_of_a_row_changes_when_another_option_is_chosen(tmp_path: Path) -> None:
    """With every option in it the text was the same before the choice and after it (#455)."""
    changed = {"kind": "text", "target": _item("Lunch"), "changed": True}
    choose = [{"action": "select", "target": {"role": "combobox", "name": "Groceries"}, "value": "Rent"}]
    press = [{"action": "click", "target": {**DELETE, "within": _item("Lunch")}}]  # does nothing
    (tmp_path / "index.html").write_text(PAGES["offered"], encoding="utf-8")  # the first text is read before the steps
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False, settle_ms=50)
    checks = [(name, Check.model_validate({"steps": steps, "expect": [changed]})) for name, steps in (("chosen", choose), ("not", press))]
    with StaticAppServer(tmp_path) as server:
        chosen, not_chosen = await runner.run(server.url, checks)
    assert chosen.passed and not not_chosen.passed, (chosen.outcomes, not_chosen.outcomes)


async def test_the_text_of_a_dropdown_itself_is_what_it_offers(app_url: str) -> None:
    [offered] = await _asked(app_url, "offered", {"kind": "text", "target": {"role": "combobox"}, "contains": "Rent"})
    assert offered[0], offered


# -- a group (#414) -------------------------------------------------------------------


async def test_a_group_is_not_one_of_its_own_items(app_url: str) -> None:
    one, two, inside = await _asked(
        app_url, "one in a group", _count(_item("Milk"), 1), _count(_item("Milk"), 2), _shown({**DELETE, "within": _item("Milk")})
    )
    assert one[0] and inside[0], (one, inside)
    assert not two[0]


async def test_two_items_in_a_group_are_two(app_url: str) -> None:
    [two] = await _asked(app_url, "two in a group", _count(_item("Milk"), 2))
    assert two[0], two


async def test_a_group_that_says_the_name_itself_counts(app_url: str) -> None:
    [named] = await _asked(app_url, "a group of that name", _count(_item("Milk"), 2))
    [labelled] = await _asked(app_url, "a labelled group", _count(_item("Milk"), 2))
    [group] = await _asked(app_url, "one in a group", _shown({"role": "button", "name": "Delete", "within": _item("Dairy")}))
    assert named[0] and labelled[0] and group[0], (named, labelled, group)


async def test_an_item_that_is_not_in_sight_does_not_stand_for_its_group(app_url: str) -> None:
    [gone] = await _asked(app_url, "a gone item of a group", _shown(_item("Milk"), "hidden"))
    assert gone[0], gone


@pytest.mark.parametrize(("page", "role"), [("a tree", "treeitem"), ("articles", "article")])
async def test_other_roles_that_hold_their_own_kind(app_url: str, page: str, role: str) -> None:
    one, group = await _asked(app_url, page, _count(_item("Milk", role), 1), _count(_item("Dairy", role), 1))
    assert one[0] and group[0], (one, group)


async def test_the_words_of_an_item_in_a_group_may_run_together(app_url: str) -> None:
    one, inside = await _asked(app_url, "run together, in a group", _count(_item("Milk 1 l"), 1), _shown({**DELETE, "within": _item("Milk 1 l")}))
    assert one[0] and inside[0], (one, inside)


# -- inside a `within` (#415) ---------------------------------------------------------


async def test_words_that_run_together_are_read_inside_a_scope_too(app_url: str) -> None:
    there = _item("Rent", within=EXPENSES)
    results = await _asked(app_url, "run together", _shown(there), _count(_item("Rent"), 1, within=EXPENSES), {"kind": "text", "target": there, "contains": "Rent"})
    assert all(passed for passed, _said in results), results
    [gone] = await _asked(app_url, "run together", _shown(there, "hidden"))
    assert not gone[0], gone  # it is there


async def test_a_dropdown_does_not_stand_in_for_the_row_inside_a_scope(app_url: str) -> None:
    there = _item("Rent", within=EXPENSES)
    seen, gone, counted = await _asked(
        app_url, "run together, offered", _shown(there), _shown(there, "hidden"), _count(_item("Rent"), 1, within=EXPENSES)
    )
    assert not seen[0] and gone[0] and not counted[0], (seen, gone, counted)


def test_a_name_with_quotes_and_signs_reaches_the_page_as_it_is(tmp_path: Path) -> None:
    from contexer.verification.says import ENGINE, selector

    name = 'He said "go" >> `now` \\ it\'s $5'
    asked = selector("listitem", name)
    assert asked.startswith(f"{ENGINE}=") and json.loads(asked.removeprefix(f"{ENGINE}="))["words"] == name
