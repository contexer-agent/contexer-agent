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
# Found in review: rows a person sees that a first version did not find, so that `hidden` passed for them. As frameworks write
# them: a comment where a part may come, a control between two words, no space between two elements.
LAPTOP = "<tr><td>1</td><td>{inner}</td><td><button>Delete</button></td></tr>"
REVIEWED = {
    "a comment": "<ul><li>Rent <!--v-if--> 500 <button>Delete</button></li></ul>",
    "a comment of Lit": "<article><h3>Trip <!--?lit$1$--> Rome</h3></article>",
    "a box": '<ul><li>Milk <input type="checkbox"> 2 l</li><li>Desk <input type="number" value="1"> $99</li><li>Total <output>5</output> kg</li></ul>',
    "a choice between": f'<ul><li>Lunch {OFFERS.format(chosen=" selected", size="")} 12 May</li></ul>',
    "greek": "<ul><li><span>ΟΔΟΣ</span><button>Διαγραφή</button></li></ul>",
    "a closed tree": '<ul role="tree"><li role="treeitem" aria-expanded="false" onclick="kept.hidden=false"><span>Documents</span><span>3</span>'
    '<ul role="group" id="kept" hidden><li role="treeitem"><div>Old Documents</div></li></ul></li></ul>',
    "a card with a button": '<div role="button" tabindex="0" onclick="out.textContent=\'opened\'"><span>Task A</span><span>High</span>'
    '<button aria-label="Delete Task A" onclick="event.stopPropagation();out.textContent=\'deleted\'">x</button></div><p id="out">nothing</p>',
    "a thread": "<article><b>Ann</b><p>Nice post</p><button>Like</button><article><b>Bob</b><button>Like</button><p>Thanks Ann</p></article></article>",
    "a table in a row": "<table><tr><td>17</td><td>Acme</td><td><table><tr><td>Licence for Acme</td></tr></table></td><td>Paid</td></tr></table>",
    "a tree without spaces": '<ul role="tree"><li role="treeitem" aria-expanded="true"><div>Documents</div><div>3</div><ul role="group"><li role="treeitem">Old Documents</li></ul></li></ul>',
    "a table for layout": f'<table>{LAPTOP.format(inner="<table role=presentation><tr><td>Laptop</td></tr></table>")}</table>',
    "a list for layout": '<ul><li>Shop<ul role="none"><li>Rent</li></ul><button>Delete</button></li></ul>',
    "a list no reader reads": '<ul><li>Shop<ul aria-hidden="true"><li>Rent</li></ul><button>Delete</button></li></ul>',
    "a logo": '<article><img alt="Acme" src="data:,"><p>Berlin</p><article><button>Delete Acme</button></article></article>',
    "a card of fields": "<ul>\n<li>\n<ul>\n<li>Name: Laptop</li>\n<li>Price: $999</li>\n</ul>\n<button>Delete</button>\n</li>\n</ul>",
    "an icon": '<style>.tip{visibility:hidden}</style><button onclick="out.textContent=\'deleted\'"><b>×</b><span class="tip">Delete</span></button><p id="out">nothing</p>',
    "folded text": "<ul><li>Shop<details><summary>Lunch</summary>Rent</details></li></ul>",
    "folded until found": '<ul><li>Shop<div hidden="until-found">Rent</div></li></ul>',
}
# What a second review found: words in sight that were not read, a card left out, and buttons called by what stands beside them.
SAY = "document.getElementById('out').textContent=this.dataset.is"
OUT = '<p id="out">nothing</p>'
LATER = "<script>setTimeout(() => {{ document.getElementById('late').innerHTML = `{html}`; }}, 600);</script>"
AGAIN = {
    "floating words": "<ul>\n<li>\n<h3>Dairy</h3>\n<ul style=\"list-style: none\">\n<li><span style=\"float: left\">Milk</span></li>\n</ul>\n</li>\n</ul>",
    "until found, in a line": '<ul><li>Lunch <span hidden="until-found">Milk</span></li></ul>',
    "a fold that shows": "<style>details::details-content{content-visibility:visible;display:block}</style>\n<ul><li>Shop <details><summary>More</summary><p>Milk</p></details></li></ul>",
    "the other sign for micro": "<ul><li>Vitamin D 5 \u03bcg <button>Delete</button></li></ul>",
    "a grid in a cell": '<table>\n<tr>\n<td>\n<table role="grid">\n<tr>\n<td>Milk</td>\n</tr>\n</table>\n</td>\n<td>$9</td>\n</tr>\n</table>',
    "a card of fields alone": "<ul>\n<li>\n<ul>\n<li>Name: Laptop</li>\n<li>Price: $999</li>\n</ul>\n</li>\n</ul>",
    "a name in a field": f"""<ul><li><input value="Milk"> 2 l <button data-is="milk" onclick="{SAY}">Delete</button>
<ul><li>Skim milk <button data-is="skim" onclick="{SAY}">Delete</button></li></ul></li></ul>{OUT}""",
    "a group named by its button": '<ul>\n<li>\n<h3><button aria-expanded="true">Dairy</button></h3>\n<ul>\n<li>Milk</li>\n</ul>\n<button>Add</button>\n</li>\n</ul>',
    "a bell": f"""<style>.tip{{visibility:hidden}}</style><button data-is="opened" onclick="{SAY}"><svg width="9" height="9"></svg> <span class="tip">Notifications</span> <b>3</b></button>{OUT}""",
    "an icon font": f"""<style>.tip{{visibility:hidden}}</style><button data-is="removed" onclick="{SAY}"><i>delete_outline</i> <span class="tip">Remove</span></button>{OUT}""",
    "a button for all": """<ul><li>Milk</li></ul><button onclick="document.querySelector('ul').textContent=''"><span>Delete</span><span>all</span></button>""",
    "a longer word first": f"""<button data-is="the list" onclick="{SAY}">Saved</button> <button data-is="save" onclick="{SAY}"><span>Save</span><span>3</span></button>{OUT}""",
    "a longer item first": f"""<ul><li data-is="way" onclick="{SAY}">Milky way</li><li data-is="milk" onclick="{SAY}"><b>Milk</b><i>5</i></li></ul>{OUT}""",
    "a button to come": f"""<button data-is="draft" onclick="{SAY}"><span>Save</span><span>draft</span></button><div id="late"></div>{OUT}"""
    + LATER.format(html=f"""<button data-is='saved' onclick="{SAY}">Save</button>"""),
    "a dropdown to come": f"""<select data-is="sorted" onchange="{SAY}"><option>Date</option><option>Category</option><option>Food</option></select><div id="late"></div>{OUT}"""
    + LATER.format(html=f"""<label>Category <select data-is='chosen' onchange="{SAY}"><option>Rent</option><option>Food</option></select></label>"""),
}
PAGES |= REVIEWED | AGAIN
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
    return [(result.passed, result.outcomes[0].actual if result.outcomes else result.summary()) for result in await runner.run(url, checks)]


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


async def test_a_first_text_is_read_where_the_text_after_the_steps_is(tmp_path: Path) -> None:
    """Inside a `within`, of a name that runs together. As nothing was found there, every text after the steps was a change (#420)."""
    row = '<li onclick="{does}"><b>Milk</b><i id="n">2 left</i></li>'
    pages = {"dead": "", "works": "n.textContent=\'1 left\'"}
    for name, does in pages.items():
        (tmp_path / f"{name}.html").write_text(f'<title>x</title><section aria-label="Stock"><ul>{row.format(does=does)}</ul></section>', encoding="utf-8")
    (tmp_path / "index.html").write_text("<title>x</title>", encoding="utf-8")
    milk = _item("Milk", within={"role": "region", "name": "Stock"})
    changed = {"kind": "text", "target": milk, "changed": True}
    checks = [
        (name, Check.model_validate({"steps": [{"action": "goto", "value": f"/{name}.html"}, {"action": "click", "target": target}], "expect": [changed]}))
        for name in pages
        for target in (milk, _item("Milk"))
    ]
    runner = CheckRunner(action_timeout=2.0, expect_timeout=0.3, replay_failed=False, settle_ms=50)
    with StaticAppServer(tmp_path) as server:
        results = await runner.run(server.url, checks)
    assert [(result.criterion_id, result.passed) for result in results] == [("dead", False)] * 2 + [("works", True)] * 2, [result.summary() for result in results]
    assert not any(result.failed_step for result in results), [result.failed_step for result in results]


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


# -- what a first version left out ----------------------------------------------------


@pytest.mark.parametrize(
    ("page", "name", "role"),
    [
        ("a comment", "Rent 500", "listitem"),
        ("a comment of Lit", "Trip Rome", "article"),
        ("a box", "Milk 2 l", "listitem"),
        ("a box", "Desk $99", "listitem"),
        ("a box", "Total 5 kg", "listitem"),
        ("a choice between", "Lunch Rent 12 May", "listitem"),
        ("greek", "ΟΔΟΣ", "listitem"),
        ("a table for layout", "Laptop", "row"),
        ("a list for layout", "Rent", "listitem"),
        ("a list no reader reads", "Rent", "listitem"),
    ],
)
async def test_a_row_that_is_in_sight_is_there(app_url: str, page: str, name: str, role: str) -> None:
    """A check that expects it to be gone must fail: nothing was deleted."""
    seen, gone, none, one = await _asked(
        app_url, page, _shown(_item(name, role)), _shown(_item(name, role), "hidden"), _count(_item(name, role), 0), _count(_item(name, role), 1)
    )
    assert seen[0] and one[0], (seen, one)
    assert not gone[0] and not none[0], (gone, none)


@pytest.mark.parametrize("page", ["folded text", "folded until found"])
async def test_the_text_of_a_folded_part_is_not_in_sight(app_url: str, page: str) -> None:
    seen, gone = await _asked(app_url, page, _shown(_item("Rent")), _shown(_item("Rent"), "hidden"))
    assert not seen[0] and gone[0], (seen, gone)


async def test_a_card_that_is_pressed_is_not_the_button_in_it(app_url: str) -> None:
    """The click opened the card, and in a first version it deleted it."""
    press = [{"action": "click", "target": {"role": "button", "name": "Task A"}}]
    [came] = await _asked(app_url, "a card with a button", {"kind": "text", "target": {"css": "#out"}, "equals": "opened"}, steps=press)
    assert came[0], came


async def test_a_step_reads_a_name_as_an_expectation_does(app_url: str) -> None:
    """The item says "Documents3", and what it holds unseen has the word: a step found it by that, and by nothing else."""
    there = _item("Documents", "treeitem")
    [seen] = await _asked(app_url, "a closed tree", _shown(there))
    [opened] = await _asked(app_url, "a closed tree", _shown(_item("Old Documents", "treeitem")), steps=[{"action": "click", "target": there}])
    assert seen[0] and opened[0], (seen, opened)


async def test_an_icon_is_pressed_by_the_words_it_only_holds(app_url: str) -> None:
    press = [{"action": "click", "target": DELETE}]
    [came] = await _asked(app_url, "an icon", {"kind": "text", "target": {"css": "#out"}, "equals": "deleted"}, steps=press)
    assert came[0], came


async def test_the_words_of_a_group_are_its_own_without_spaces_between_them(app_url: str) -> None:
    ann = _item("Ann", "article")
    [says, two] = await _asked(app_url, "a thread", {"kind": "text", "target": ann, "contains": "Nice post"}, _count(ann, 2))
    assert says[0] and two[0], (says, two)
    [refused] = await _asked(app_url, "a thread", _shown(ann), steps=[{"action": "click", "target": {"role": "button", "name": "Like", "within": ann}}])
    assert not refused[0], refused  # both are called so: nothing says whose post is meant
    [row] = await _asked(app_url, "a table in a row", {"kind": "text", "target": _item("Acme", "row"), "contains": "Paid"})
    [tree] = await _asked(app_url, "a tree without spaces", {"kind": "attribute", "target": _item("Documents", "treeitem"), "attribute": "aria-expanded", "equals": "true"})
    [logo] = await _asked(app_url, "a logo", {"kind": "text", "target": _item("Acme", "article"), "contains": "Berlin"})
    [card] = await _asked(app_url, "a card of fields", {"kind": "text", "target": _item("Laptop"), "contains": "$999"})
    assert row[0] and tree[0] and logo[0] and card[0], (row, tree, logo, card)


async def test_the_buttons_of_a_row_with_a_table_for_layout_are_its_own(app_url: str) -> None:
    [inside] = await _asked(app_url, "a table for layout", _shown({**DELETE, "within": _item("Laptop", "row")}))
    assert inside[0], inside


@pytest.mark.parametrize(
    ("page", "name", "role"),
    [
        ("floating words", "Milk", "listitem"),
        ("until found, in a line", "Milk", "listitem"),
        ("a fold that shows", "Milk", "listitem"),
        ("the other sign for micro", "Vitamin D 5 \u00b5g", "listitem"),
        ("a grid in a cell", "Milk", "cell"),
        ("a card of fields alone", "Laptop", "listitem"),
    ],
)
async def test_words_in_sight_are_read_wherever_they_stand(app_url: str, page: str, name: str, role: str) -> None:
    seen, gone, none = await _asked(app_url, page, _shown(_item(name, role)), _shown(_item(name, role), "hidden"), {"kind": "count", "target": _item(name, role), "max": 0})
    assert (seen[0], gone[0], none[0]) == (True, False, False), (seen, gone, none)


async def test_a_card_whose_fields_are_items_is_the_item(app_url: str) -> None:
    assert await _asked(app_url, "a card of fields alone", {"kind": "text", "target": _item("Laptop"), "contains": "$999"}) == [(True, '"Name: Laptop Price: $999"')]


async def test_a_button_in_the_heading_names_the_group(app_url: str) -> None:
    one, dairy = await _asked(app_url, "a group named by its button", _count(_item("Milk"), 1), _count(_item("Dairy"), 1))
    assert one[0] and dairy[0], (one, dairy)


def _says(text: str) -> dict[str, Any]:
    return {"kind": "text", "target": {"css": "#out"}, "equals": text}


async def test_a_name_that_stands_in_a_field_is_not_the_item_inside(app_url: str) -> None:
    pressed = {"action": "click", "target": {**DELETE, "within": _item("Milk")}}
    [(passed, said)] = await _asked(app_url, "a name in a field", _says("skim"), steps=[pressed])
    assert not passed and "2 elements" in said, said


@pytest.mark.parametrize(("page", "name", "says"), [("a bell", "Notifications", "opened"), ("an icon font", "Remove", "removed")])
async def test_a_button_is_pressed_by_its_tooltip(app_url: str, page: str, name: str, says: str) -> None:
    assert (await _asked(app_url, page, _says(says), steps=[{"action": "click", "target": {"role": "button", "name": name}}]))[0][0]


async def test_a_step_presses_no_button_that_says_more(app_url: str) -> None:
    """"Delete" is not the "Delete", "all" that empties the list, and "Save" is not "Saved" because a "Save", "3" is there."""
    [(gone, said)] = await _asked(app_url, "a button for all", _shown(_item("Milk"), "hidden"), steps=[{"action": "click", "target": DELETE}])
    [(saved, why)] = await _asked(app_url, "a longer word first", _says("the list"), steps=[{"action": "click", "target": {"role": "button", "name": "Save"}}])
    assert not gone and "Could not perform step 2" in said, said
    assert not saved and "Could not perform step 2" in why, why


async def test_a_step_takes_the_item_that_says_the_name(app_url: str) -> None:
    assert (await _asked(app_url, "a longer item first", _says("milk"), steps=[{"action": "click", "target": _item("Milk")}]))[0][0]


@pytest.mark.parametrize(
    ("page", "step", "says"),
    [
        ("a button to come", {"action": "click", "target": {"role": "button", "name": "Save"}}, "saved"),
        ("a dropdown to come", {"action": "select", "target": {"role": "combobox", "name": "Category"}, "value": "Food"}, "chosen"),
    ],
)
async def test_a_step_waits_for_the_control_of_that_name(tmp_path: Path, page: str, step: dict[str, Any], says: str) -> None:
    (tmp_path / "index.html").write_text(f"<title>x</title>{AGAIN[page]}", encoding="utf-8")
    runner = CheckRunner(action_timeout=8.0, expect_timeout=0.5, replay_failed=False, settle_ms=0)
    with StaticAppServer(tmp_path) as server:
        [result] = await runner.run(server.url, [("one", Check.model_validate({"steps": [step], "expect": [_says(says)]}))])
    assert result.passed, result.summary()


TAKEN = "<script>class Node {}; class Map {}; function Element() {}; Array.from = () => ['mine'];</script>"
TEXTS = {
    "names of its own": (TAKEN + _expenses(_row("Lunch")), "listitem", "Lunch Groceries Delete"),
    "cells": (f"<table><tr><td>Lunch</td><td>$5</td><td>{OFFERS.format(chosen='', size='')}</td><td>Paid</td></tr></table>", "row", r"Lunch\t\$5\tGroceries\tPaid"),
    "capitals": (f'<ul><li style="text-transform: capitalize">lunch in progress {OFFERS.format(chosen="", size="")}</li></ul>', "listitem", "Lunch In Progress Groceries"),
    "blocks": (f"<ul><li><div>Lunch</div><div>{OFFERS.format(chosen='', size='')}</div><p>Paid</p></li></ul>", "listitem", r"Lunch\nGroceries\nPaid"),
}


@pytest.mark.parametrize("name", TEXTS)
async def test_the_text_of_a_row_with_a_dropdown_is_as_a_page_shows_it(tmp_path: Path, name: str) -> None:
    body, role, said = TEXTS[name]
    (tmp_path / "index.html").write_text(f"<!doctype html><meta charset=utf-8><title>x</title>{body}", encoding="utf-8")
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False, settle_ms=50)
    check = Check.model_validate({"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "text", "target": _item("Lunch", role), "matches": f"^{said}$"}]})
    with StaticAppServer(tmp_path) as server:
        [result] = await runner.run(server.url, [("one", check)])
    assert result.passed, result.outcomes


async def test_an_icon_or_a_dropdown_that_is_not_in_sight_adds_nothing_to_the_text(tmp_path: Path) -> None:
    unseen = OFFERS.format(chosen=" selected", size=' style="visibility: hidden"')
    (tmp_path / "index.html").write_text(f"<title>x</title><ul><li>Lunch <svg width=9 height=9><title>Paid</title></svg>{OFFERS.format(chosen='', size='')}{unseen}</li></ul>", encoding="utf-8")
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False, settle_ms=50)
    steps = [{"action": "goto", "value": "/"}]
    checks = [(word, Check.model_validate({"steps": steps, "expect": [{"kind": "text", "target": _item("Lunch"), "contains": word}]})) for word in ("Groceries", "Paid", "Rent")]
    with StaticAppServer(tmp_path) as server:
        chosen, *not_seen = await runner.run(server.url, checks)
    assert chosen.passed and not any(result.passed for result in not_seen), (chosen.outcomes, [result.outcomes for result in not_seen])


async def test_the_reason_is_said_where_the_words_run_together(app_url: str) -> None:
    [seen] = await _asked(app_url, "run together, offered", _shown(_item("Rent")))
    assert not seen[0] and "an option of a closed dropdown in listitem" in seen[1], seen
    assert "Rent" not in seen[1].partition("listitem")[2], seen  # a row is called by what it shows, so a model can use the name


async def test_what_is_counted_in_each_item_is_read_there(app_url: str) -> None:
    """In pieces, and only when the page has something that says it so."""
    in_each = {"kind": "count", "target": _item("Rent"), "within": EXPENSES, "min": 1}
    [there] = await _asked(app_url, "run together", in_each)
    [none] = await _asked(app_url, "run together, offered", in_each)
    assert there[0] and not none[0], (there, none)


def test_a_name_with_quotes_and_signs_reaches_the_page_as_it_is(tmp_path: Path) -> None:
    from contexer.verification.says import ENGINE, selector

    name = 'He said "go" >> `now` \\ it\'s $5'
    asked = selector("listitem", name)
    assert asked.startswith(f"{ENGINE}=") and json.loads(asked.removeprefix(f"{ENGINE}="))["words"] == name
