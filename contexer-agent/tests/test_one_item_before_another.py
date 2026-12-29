"""One item stands before another, and the proof of "pinned ones come first" that needs no alphabet (issue 579).

The check language could say that a list is sorted, and not that one item comes before another. So for "pinned entries are
listed before the others" a drafting model borrowed the alphabet, and 8 of 8 such drafts failed a right app. ``{"kind":
"order", "target": A, "before": B}`` says it. Add three items, act on the one added in the middle and expect it before each
of the other two: a list that is not sorted never has it before both, whichever end new items go to.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from contexer.bench.draft_score import NEW_NAME, why_not
from contexer.config.project import AuthSettings
from contexer.contract import Contract
from contexer.contract.coverage import required_texts
from contexer.contract.gaps import _said_by
from contexer.contract.keys import unknown_keys
from contexer.contract.lint import check_flags, contract_flags, named_targets
from contexer.contract.owndata import ORDER_AGAINST_GOAL, ORDER_ALREADY, ORDER_UNSAID
from contexer.contract.plainrow import NOT_AN_ITEM, item_flags
from contexer.contract.sendback import ask_text, notes, settle
from contexer.crew.checkfacts import suspected
from contexer.crew.intent import intent_prompt
from contexer.crew.review_check import refusal
from contexer.gate.redraft import renames_only
from contexer.graph.facts import sign_in_files
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import DRAFTED, Check, CheckResult, Expectation, ExpectationOutcome
from contexer.verification.runner import CheckRunner, same_missing_target
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE
from tests.test_order_already_there import GOAL, SIGN, _keeps_its_rows, _press, _verdicts

Raw = dict[str, Any]


def _item(name: str, **more: Any) -> Raw:
    return {"role": "listitem", "name": name, **more}


def _before(one: str, other: str, **more: Any) -> Raw:
    return {"kind": "order", "target": _item(one), "before": _item(other), **more}


def _made(raw: Raw, **more: Any) -> Expectation:
    return Expectation.model_validate({**raw, **more})


# -- the language --------------------------------------------------------------------------------------------------------


def test_it_reads_as_one_item_before_another_and_is_written_back_as_it_was() -> None:
    said = _made(_before("q7 two", "q7 one"))
    assert said.describe() == 'listitem "q7 two" stands before listitem "q7 one"'  # as the evidence says it
    assert (said.by, said.direction, said.attribute) == (None, None, None)
    raw = {"expect": [_before("q7 two", "q7 one")]}
    check = Check.model_validate(raw, context=DRAFTED)
    assert check.model_dump(mode="json", by_alias=True, exclude_none=True)["expect"] == raw["expect"]
    assert check.describe_lines() == ['expect: listitem "q7 two" stands before listitem "q7 one"']
    assert unknown_keys(raw, Check) == []
    assert [found.key for found in unknown_keys({"expect": [{**raw["expect"][0], "before": {"role": "listitem", "nam": "x"}}]}, Check)] == ["nam"]
    assert not said.holds_on_a_blank_page()


@pytest.mark.parametrize(
    ("raw", "says"),
    [
        ({"kind": "order", "before": _item("b")}, "needs a target"),
        (_before("a", "b", by="text"), "'before' puts one item before another: it takes no 'by', 'direction' or 'attribute'"),
        (_before("a", "b", direction="ascending"), "it takes no 'by', 'direction' or 'attribute'"),
        (_before("a", "b", attribute="data-at"), "it takes no 'by', 'direction' or 'attribute'"),
        (_before("a", "b", contains="a"), "'order' takes no equals, contains, matches or changed"),
        (_before("a", "b", min=1), "min and max belong to 'count'"),
        (_before("a", "a"), "'before' names the target itself"),
        (_before("a", "b") | {"target": {"role": "listitem"}}, "a listitem with no name is every listitem"),
        (_before("a", "b") | {"before": {"role": "listitem"}}, "a listitem with no name is every listitem"),
        ({"kind": "visible", "target": _item("a"), "before": _item("b")}, "'before' belongs to 'order': a 'visible' expectation has no use for it"),
        ({"kind": "no_errors", "before": _item("b")}, "'before' belongs to 'order'"),
        (_before("a", "b") | {"before": _item("b", under="Pinned")}, "it goes in the 'within' of the target"),
        (_before("a", "b") | {"before": {"role": "listitem", "name": "b", "text": "b"}}, "exactly one"),
        (_before("a", "b") | {"before": _item("b", within={"role": "list"}), "within": {"role": "list"}}, "'within' is given twice"),
    ],
)
def test_a_shape_that_says_two_things_is_refused(raw: Raw, says: str) -> None:
    with pytest.raises(ValidationError) as refused:
        Expectation.model_validate(raw)
    assert says in str(refused.value)


def test_a_place_said_beside_the_target_is_the_place_of_both() -> None:
    both = _made(_before("a", "b", within={"role": "list", "name": "Entries"}))
    assert both.describe() == 'listitem "a" in list "Entries" stands before listitem "b" in list "Entries"'
    assert both.within is None


def test_a_role_alone_is_one_element_where_nothing_else_of_that_role_is_meant() -> None:
    assert _made({"kind": "order", "target": {"role": "table"}, "before": {"role": "form"}}).describe() == "any table stands before any form"
    first, rest = ({"role": "listitem", "within": {"role": "list", "name": name}} for name in ("Pinned", "Others"))
    assert _made({"kind": "order", "target": first, "before": rest}).before is not None


def test_a_contract_without_it_keeps_the_hash_it_was_approved_at() -> None:
    def contract(order: Raw) -> Contract:
        criteria = [{"id": "c", "description": "d", "check": {"expect": [order]}}]
        return Contract.model_validate({"id": "g", "goal": "Let me pin an entry.", "criteria": criteria})

    # As it was computed before the language had the word.
    old = contract({"kind": "order", "target": {"role": "listitem"}})
    assert old.content_hash() == "636cfe93907f00e162243444232f52fe1242507d84e65999ab33b5874820f8e1"
    hashes = {contract(raw).content_hash() for raw in (_before("a", "b"), _before("a", "c"), {"kind": "order", "target": _item("a")})}
    assert len(hashes) == 3  # what it is before is a part of what is approved


# -- on a page -----------------------------------------------------------------------------------------------------------

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Lists</title><link rel="icon" href="data:,">
<style>
  ul { list-style: none; margin: 0 0 12px; padding: 0 } li { padding: 2px }
  .flex { display: flex } .down { display: flex; flex-direction: column }
  #grid { display: grid; grid-template-columns: 100px 100px } #columns { columns: 2; width: 300px }
  #taller li:first-child { height: 60px }
  .scroller { height: 40px; overflow: auto; margin-bottom: 12px } .top { position: sticky; top: 0; background: white }
</style></head>
<body>
  <ul id="plain"><li>Row one</li><li>Row two</li><li>Row three</li></ul>
  <ul id="lifted" class="down"><li>Row one</li><li>Row two</li><li style="order: -1">Row three</li></ul>
  <ul id="upside" class="flex" style="flex-direction: column-reverse"><li>Row one</li><li>Row two</li></ul>
  <ul id="across" class="flex"><li>Row one</li><li>Row two</li></ul>
  <ul id="taller" class="flex" style="align-items: flex-start"><li>Row one</li><li>Row two</li></ul>
  <ul id="leftward" class="flex" dir="rtl"><li>Row one</li><li>Row two</li></ul>
  <ul id="grid"><li>Row one</li><li>Row two</li><li style="order: -1">Row three</li><li style="order: -1">Row four</li></ul>
  <ul id="bubbles" class="down"><li style="align-self: end">Row one</li><li style="align-self: start">Row two</li></ul>
  <ul id="shelves" class="down" style="flex-wrap: wrap; height: 50px"><li>Row one</li><li>Row two</li><li>Row three</li></ul>
  <ul id="columns"><li>Row one</li><li>Row two</li><li>Row three</li><li>Row four</li></ul>
  <div id="groups"><div style="display: contents"><p>Row one</p></div><div style="display: contents"><p>Row two</p></div></div>
  <ul id="twins"><li>Twin</li><li>Row one</li><li>Twin</li></ul>
  <ul id="longer"><li>Row</li><li>Row one more</li><li>Last row</li></ul>
  <ul id="nested"><li>Outer row<ul><li>Inner row</li></ul></li></ul>
  <ul id="hidden"><li>Row one</li><li style="display: none">Row two</li></ul>
  <h2>Group</h2><ul><li>Grouped <button>Edit</button></li></ul><h2>Group</h2>
  <ul id="late"><li>Row one</li><li>Row two</li></ul>
  <ul id="comes"><li>Row one</li></ul>
  <div id="stuck" class="scroller"><ul><li class="top">Row one</li><li>Row two</li><li>Row three</li><li>Row four</li><li>Row five</li></ul></div>
  <div id="kept" class="scroller"><ul class="top"><li>Row one</li></ul><ul><li>Row two</li><li>Row three</li><li>Row four</li><li>Row five</li></ul></div>
  <div id="labelled" class="flex"><div><p>Pinned</p><p>Row one</p><button>Unpin</button></div><div><p>Row two</p><button>Pin</button></div></div>
  <div id="twofold" class="flex">
    <div><div><b>Pinned</b><p>Row one</p></div><div><button>Unpin</button></div></div>
    <div><div><p>Row two</p></div><div><button>Pin</button></div></div>
  </div>
  <script>
    for (const box of document.querySelectorAll(".scroller")) box.scrollTop = 1000;
    setTimeout(() => {
      document.querySelector("#late").append(document.querySelector("#late li"));
      document.querySelector("#comes").insertAdjacentHTML("afterbegin", "<li>Row two</li>");
    }, 400);
  </script>
</body></html>
"""


@pytest.fixture(scope="module")
def lists(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("lists")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def _judged(url: str, *expect: Raw, seconds: float = 0.4) -> CheckResult:
    runner = CheckRunner(action_timeout=1.5, expect_timeout=seconds, replay_failed=False)
    [result] = await runner.run(url, [("one", Check.model_validate({"expect": list(expect)}))])
    return result


def _in(place: str, one: str, other: str) -> Raw:
    return _before(one, other, within={"css": f"#{place}"})


@pytest.mark.anyio
async def test_the_first_on_the_screen_stands_before_the_other(lists: str) -> None:
    """As a person reads the page: what css puts first is first, wherever it is in the document."""
    first = [
        ("plain", "Row one", "Row three"),
        ("plain", "Row two", "Row three"),
        ("lifted", "Row three", "Row one"),  # a pinned one, lifted by css
        ("lifted", "Row one", "Row two"),
        ("upside", "Row two", "Row one"),
        ("across", "Row one", "Row two"),
        ("taller", "Row one", "Row two"),
        ("leftward", "Row one", "Row two"),
        ("grid", "Row three", "Row one"),
        ("grid", "Row four", "Row one"),  # right of it and above it: a grid is read row by row
        ("bubbles", "Row one", "Row two"),  # above it and right of it, as in a chat
        ("shelves", "Row two", "Row three"),  # below it and left of it: a list that fills one column after the other
        ("columns", "Row two", "Row three"),  # below it and left of it: columns are read one after the other
    ]
    right = await _judged(lists, *(_in(*pair) for pair in first))
    assert right.passed, right.summary()
    assert right.outcomes[0].actual == 'listitem "Row one" in css `#plain` stands before listitem "Row three" in css `#plain`'

    wrong = await _judged(lists, *(_in(place, other, one) for place, one, other in first), seconds=0.1)
    assert [outcome.passed for outcome in wrong.outcomes] == [False] * len(first), wrong.summary()
    said = [outcome.actual for outcome in wrong.outcomes]
    assert said[0] == 'listitem "Row three" in css `#plain` stands after listitem "Row one" in css `#plain`'
    assert said[2].endswith("on the screen; in the document it comes before it")
    assert not any("document" in one for one, (place, *_names) in zip(said, first, strict=True) if place in ("plain", "across", "leftward", "bubbles", "shelves", "columns"))


@pytest.mark.anyio
async def test_what_is_drawn_without_a_box_of_its_own_is_compared_by_what_is_in_it(lists: str) -> None:
    said = {"kind": "order", "target": {"text": "Row one"}, "before": {"text": "Row two"}, "within": {"css": "#groups"}}
    assert (await _judged(lists, said)).passed
    assert not (await _judged(lists, {**said, "target": said["before"], "before": said["target"]})).passed


@pytest.mark.anyio
async def test_each_of_the_two_has_to_be_one_element_that_a_person_sees(lists: str) -> None:
    result = await _judged(
        lists,
        _in("twins", "Twin", "Row one"),
        _in("twins", "Row one", "Twin"),
        _in("nested", "Outer row", "Inner row"),
        _in("nested", "Inner row", "Outer row"),
        {"kind": "order", "target": {"text": "Last row"}, "before": {"css": "li:last-child"}, "within": {"css": "#longer"}},
        {"kind": "order", "target": {"text": "Row one"}, "before": {"text": "Row two"}, "within": {"css": "#hidden"}},
        _in("plain", "Row one", "Row nine"),
        _in("plain", "Row nine", "Row one"),
        _in("nowhere", "Row one", "Row two"),
        _in("longer", "Row", "Last row"),
    )
    several = 'listitem "Twin" in css `#twins` matched 2 elements on the page; each side of "before" has to name one'
    said = [outcome.actual for outcome in result.outcomes]
    assert said[:2] == [several, several]
    assert said[2] == 'listitem "Inner row" in css `#nested` is inside listitem "Outer row" in css `#nested`: neither stands before the other'
    assert said[3] == said[2]
    assert said[4] == 'text "Last row" in css `#longer` and css `li:last-child` in css `#longer` are the same element'
    assert said[5].startswith('present but not visible: text "Row two" in css `#hidden` (it is not displayed')
    assert said[6] == said[7] == '<no matching element>: no listitem "Row nine" in css `#plain` on the page'
    assert said[8] == "<no matching element>: no css `#nowhere` on the page to look in"
    # The one called exactly that is meant, as everywhere, and not the longer names that hold it.
    assert [outcome.passed for outcome in result.outcomes] == [False] * 9 + [True]


@pytest.mark.anyio
async def test_a_failure_names_the_one_of_the_two_that_is_missing(lists: str) -> None:
    result = await _judged(lists, _in("plain", "Row one", "Row nine"))
    assert result.missing_target == 'listitem "Row nine" in css `#plain`' and "Row" in (result.near or "")
    result = await _judged(lists, _in("plain", "Row nine", "Row one"))
    assert result.missing_target == 'listitem "Row nine" in css `#plain`'


@pytest.mark.anyio
async def test_a_place_that_is_not_one_is_said_of_the_second_item_as_of_the_first(lists: str) -> None:
    first = {"kind": "order", "target": {"text": "Row one", "within": {"css": "#plain"}}}
    result = await _judged(lists, {**first, "before": {"text": "Twin", "within": _item("Twin")}})
    assert result.outcomes[0].actual == 'listitem "Twin" matched 2 elements on the page; "within" has to name one' and result.several
    result = await _judged(lists, {**first, "before": {"role": "button", "name": "Edit", "within": _item("Grouped", under="Group")}})
    assert result.outcomes[0].actual.startswith('2 headings on the page say "Group"') and result.outcomes[0].not_told


@pytest.mark.anyio
async def test_it_waits_for_a_list_that_is_sorted_or_filled_later(lists: str) -> None:
    result = await _judged(lists, _in("late", "Row two", "Row one"), _in("comes", "Row two", "Row one"), seconds=10)
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_row_that_stays_in_sight_stands_where_the_document_has_it(lists: str) -> None:
    """``position: sticky``: the list is scrolled to its end, so the rows that come after the pinned one are above it."""
    right = await _judged(lists, _in("stuck", "Row one", "Row two"), _in("kept", "Row one", "Row two"))
    assert right.passed, right.summary()
    wrong = await _judged(lists, _in("stuck", "Row two", "Row one"), _in("kept", "Row two", "Row one"), seconds=0.1)
    assert [outcome.passed for outcome in wrong.outcomes] == [False, False]


@pytest.mark.anyio
async def test_a_label_above_the_name_moves_no_card_of_a_row(lists: str) -> None:
    """The names themselves are not on one height. A card is no column of cards, also when it has two parts that are alike."""
    pairs = [{"kind": "order", "target": {"text": "Row one"}, "before": {"text": "Row two"}, "within": {"css": f"#{place}"}} for place in ("labelled", "twofold")]
    result = await _judged(lists, *pairs)
    assert result.passed, result.summary()


# -- what the app says about an item --------------------------------------------------------------------------------------

MESSAGES = """<!doctype html>
<html><head><meta charset="utf-8"><title>Messages</title><link rel="icon" href="data:,"></head>
<body>
  <section aria-live="polite"><ol><li>Pinned Ann</li></ol></section>
  <div role="alert"><p>Cat</p></div>
  <div role="status"><ol><li>Pinned Eve</li></ol></div>
  <ul aria-live="polite"><li>Hal <button>Unpin</button></li></ul><ul aria-live="polite"><li>Ida <button>Pin</button></li></ul>
  <ul><li>Ann <button>Unpin</button></li><li>Ben <button>Pin</button></li></ul>
  <ul><li>Dan <button>Pin</button></li><li>Cat <button>Pin</button></li></ul>
  <div aria-live="off"><ul><li>Joy, once</li></ul></div><ul><li>Joy, twice</li><li>Kim</li></ul>
  <div role="log"><ul><li>Fay came in</li><li>Gus came in</li><li>Lou came in</li><li>Lou left</li></ul></div>
</body></html>
"""


@pytest.fixture(scope="module")
def messages(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("messages")
    (site / "index.html").write_text(MESSAGES, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.mark.anyio
async def test_a_message_about_an_item_is_not_the_item(messages: str) -> None:
    """A message drawn as a list item made a right app fail (matched 2 elements), and stood first for a wrong one."""

    def texts(one: str, other: str) -> Raw:
        return {"kind": "order", "target": {"text": one}, "before": {"text": other}}

    right = await _judged(messages, _before("Ann", "Ben"), texts("Dan", "Cat"))
    assert right.passed, right.summary()

    wrong = await _judged(messages, _before("Ben", "Ann"), texts("Cat", "Dan"), _before("Eve", "Dan"), _before("Dan", "Eve"))
    said = [outcome.actual for outcome in wrong.outcomes]
    assert [outcome.passed for outcome in wrong.outcomes] == [False] * 4, said
    assert said[1] == 'text "Cat" stands after text "Dan"'  # "Cat" is what the message says to the letter, and it is on top
    only = "is only in a message on the page (a live region), which is not the item itself"
    assert said[2:] == [f'listitem "Eve" {only}', f'listitem "Eve" {only}']


@pytest.mark.anyio
async def test_a_list_that_is_read_out_as_it_grows_is_a_list(messages: str) -> None:
    result = await _judged(messages, _before("Fay", "Gus"), _before("Gus", "Fay"), _before("Hal", "Ida"), _before("Fay", "Lou"), _before("Joy", "Kim"))
    assert [outcome.passed for outcome in result.outcomes] == [True, False, True, False, False]
    several = 'matched 2 elements on the page; each side of "before" has to name one'
    assert [outcome.actual for outcome in result.outcomes[3:]] == [f'listitem "Lou" {several}', f'listitem "Joy" {several}']


# -- the proof ----------------------------------------------------------------------------------------------------------


def _pins(*added: str, pinned: str | tuple[str, ...] = "", before: tuple[tuple[str, str], ...] = (), control: str = "Pin") -> Check:
    steps: list[Raw] = []
    for name in added:
        steps += [{"action": "fill", "target": {"label": "Name"}, "value": name}, SIGN]
    steps += [_press(control, name) for name in ((pinned,) if isinstance(pinned, str) else pinned) if name]
    return Check.model_validate({"steps": steps, "expect": [*(_before(*pair) for pair in before), {"kind": "no_errors"}]})


def _middle(tag: str) -> Check:
    one, two, three = (f"{tag} {word}" for word in ("one", "two", "three"))
    return _pins(one, two, three, pinned=two, before=((two, one), (two, three)))


@pytest.mark.anyio
@pytest.mark.parametrize("newest_first", [True, False], ids=["the newest first", "the newest last"])
async def test_the_middle_one_of_three_tells_a_right_app_from_one_that_does_not_sort(newest_first: bool) -> None:
    """The app keeps its rows and nothing puts them back, so the second check finds those of the first beside its own."""
    with _keeps_its_rows(newest_first=newest_first, sorts=True) as url:
        assert await _verdicts(url, q7=_middle("q7")) == {"q7": True}
        assert await _verdicts(url, q8=_middle("q8")) == {"q8": True}
    with _keeps_its_rows(newest_first=newest_first, sorts=False) as url:
        assert await _verdicts(url, q7=_middle("q7")) == {"q7": False}
        assert await _verdicts(url, q8=_middle("q8")) == {"q8": False}


# Draws the cards of an app in one of several ways, with the pin that sorts (`sorts`) or not. `tall`: the heights of the cards
# that were there before, `was`: how many of them are pinned.
BOARDS = """<!doctype html>
<html><head><meta charset="utf-8"><title>Board</title><link rel="icon" href="data:,">
<style>
  ul { list-style: none; margin: 0; padding: 0 } h2, p { margin: 0 } .flex { display: flex; width: 420px } .flex > * { flex: 1 }
  .card { box-sizing: border-box; height: 36px; margin-bottom: 4px; border: 1px solid } .placed { position: relative; height: 900px }
  .placed > .card { position: absolute; width: 200px; margin: 0 } .message { position: fixed; top: 0; right: 0 }
</style></head>
<body>
  <label>Name <input id="name"></label><button id="sign">Sign</button><main></main>
  <script>
    const said = new URLSearchParams(location.search), way = said.get("way"), sorts = said.has("sorts");
    const cards = (said.get("tall") || "").split("-").filter(Boolean).map((tall, i) => ({ name: "Old " + (i + 1), tall, pinned: i < said.get("was") }));
    const made = (tag, name, ...inside) => { const el = document.createElement(tag); el.className = name; el.append(...inside); return el; };
    const card = (one) => {
      const pin = made("button", "", one.pinned ? "Unpin" : "Pin"), tag = { articles: "article", list: "li" }[way] || "div";
      pin.onclick = () => {
        one.pinned = !one.pinned;
        show();
        const message = made("ol", "message", made("li", "", "Pinned " + one.name));  // it stays
        message.setAttribute("aria-live", "polite");
        document.body.append(message);
      };
      const el = made(tag, "card", ...(one.pinned ? [made("p", "", "Pinned")] : []), made("span", "", one.name), pin);
      if (tag === "article") el.setAttribute("aria-label", one.name);
      if (one.tall) el.style.height = one.tall + "px";
      return el;
    };
    const show = () => {
      const added = said.has("newest") ? [...cards].reverse() : [...cards];
      const sorted = sorts ? [...added].sort((a, b) => b.pinned - a.pinned) : added;
      const columns = [made("div", ""), made("div", "")], high = [0, 0];
      const next = (one) => { const at = high[0] <= high[1] ? 0 : 1, top = high[at]; high[at] += Number(one.tall || 36) + 4; return [at, top]; };
      const board = {
        list: () => made("ul", "", ...sorted.map(card)),
        dealt: () => { sorted.forEach((one, i) => columns[i % 2].append(card(one))); return made("div", "flex", ...columns); },
        shortest: () => { for (const one of sorted) columns[next(one)[0]].append(card(one)); return made("div", "flex", ...columns); },
        placed: () => {  // `moved`: the page has them as they were added, and only the places are sorted
          const at = new Map(sorted.map((one) => [one, next(one)]));
          return made("div", "placed", ...(said.has("moved") ? added : sorted).map((one) => {
            const el = card(one), [column, top] = at.get(one);
            el.style.left = column * 206 + "px";
            el.style.top = top + "px";
            return el;
          }));
        },
        beside: () => {  // the pinned ones in a column on the left, under a title in one of three ways, or a part of the page by itself
          const [title, part] = [["h2", "div"], ["div", "div"], ["", "ul"], ["", "aside"]][said.get("title")];
          const column = (name, some) => {
            const each = some.map((one) => (part === "ul" ? made("li", "", card(one)) : card(one)));
            return title ? made("div", "", made(title, "", name), ...each) : made(part, "", ...each);
          };
          return made("div", "flex", column("Pinned", sorts ? sorted.filter((one) => one.pinned) : []), column("Others", sorts ? sorted.filter((one) => !one.pinned) : added));
        },
      };
      document.querySelector("main").replaceChildren((board[way] || board.dealt)());
    };
    document.querySelector("#sign").onclick = () => { cards.push({ name: document.querySelector("#name").value, pinned: false }); show(); };
    show();
  </script>
</body></html>
"""


@pytest.fixture(scope="module")
def boards(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("boards")
    (site / "index.html").write_text(BOARDS, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


async def _played(url: str, *drawn: str, item: str = "text", seconds: float = 0.4) -> dict[str, CheckResult]:
    """The three-item check on the board drawn in each of these ways, new cards last and first."""

    def named(name: str) -> Raw:
        return {"text": name} if item == "text" else {"role": item, "name": name}

    one, two, three = "q7 one", "q7 two", "q7 three"
    steps = _pins(one, two, three).steps
    pin = {"action": "click", "target": {"css": f'.card:has-text("{two}") button'}}
    expect = [{"kind": "order", "target": named(two), "before": named(other)} for other in (one, three)]
    checks = [
        (way, Check.model_validate({"steps": [{"action": "goto", "value": f"/?way={way}"}, *steps, pin], "expect": expect}))
        for way in (f"{one_way}{end}" for one_way in drawn for end in ("", "&newest"))
    ]
    runner = CheckRunner(action_timeout=2, expect_timeout=seconds, replay_failed=False)
    results = dict(zip((way for way, _check in checks), await runner.run(url, checks), strict=True))
    assert not [f"{way}: {result.failed_step}" for way, result in results.items() if result.failed_step]
    return results


def _held(results: dict[str, CheckResult]) -> dict[str, bool]:
    return {way: result.passed for way, result in results.items()}


# Cards of one height, and some that are taller: how many are there before decides the column that a new one goes to.
_FILLED = ("&tall=36", "&tall=36-36", "&tall=36-36-36", "&tall=60-36", "&tall=36-60-36")


@pytest.mark.anyio
@pytest.mark.parametrize("way", ["dealt", "shortest", "placed", "articles"])
async def test_cards_dealt_out_to_columns_are_read_by_rows(boards: str, way: str) -> None:
    """One list in columns side by side, as elements or placed by script. All of the left column is left of all of the right
    one, so an app that sorts nothing passed, and a right one with a pinned card before failed."""
    item = "article" if way == "articles" else "text"
    right = await _played(boards, *(f"{way}&sorts{filled}{was}" for filled, was in zip(_FILLED, ("", "&was=1", "", "&was=1", ""), strict=True)), item=item, seconds=2)
    assert all(_held(right).values()), _held(right)
    wrong = await _played(boards, *(f"{way}{filled}" for filled in _FILLED), item=item, seconds=0.1)
    assert not any(_held(wrong).values()), _held(wrong)


@pytest.mark.anyio
async def test_a_board_that_does_not_tell_which_card_is_first_is_left_to_a_person(boards: str) -> None:
    """A card in the second row of its column that starts higher than one in the second row of the column on its left."""
    tail = "stand in columns side by side, and the screen does not tell which of them comes first"
    results = await _played(boards, "dealt&sorts&tall=60-36&was=2", "dealt&tall=60-36", "placed&moved&sorts&tall=36&was=1", seconds=0.1)
    for way in ("dealt&sorts&tall=60-36&was=2", "dealt&tall=60-36", "placed&moved&sorts&tall=36&was=1"):
        result = results[way]
        failed = [outcome for outcome in result.outcomes if not outcome.passed]
        assert failed and all(outcome.actual.endswith(tail) and outcome.not_told for outcome in failed), (way, result.summary())
        assert result.in_doubt() == "the screen does not tell which of them comes first"
        fact = suspected([], result)
        assert fact is not None and fact.kind == "not_told" and "The page may be right" in fact.line


@pytest.mark.anyio
async def test_a_board_whose_places_alone_are_sorted_is_right(boards: str) -> None:
    results = await _played(boards, "placed&moved&sorts&tall=36", "placed&moved&sorts&tall=60-36", seconds=2)
    assert all(_held(results).values()), _held(results)


@pytest.mark.anyio
async def test_a_column_with_a_title_or_a_list_of_its_own_is_read_as_a_whole(boards: str) -> None:
    """The pinned ones on the left, two of them older, so the new one is lower than any of the others."""
    ways = [f"beside&title={title}&tall=36-36&was=2" for title in range(4)]
    right = await _played(boards, *(f"{way}&sorts" for way in ways), seconds=2)
    assert all(_held(right).values()), _held(right)
    wrong = await _played(boards, *ways, seconds=0.1)
    assert not any(_held(wrong).values()), _held(wrong)


@pytest.mark.anyio
async def test_a_message_that_is_a_list_item_leaves_the_proof_as_it_is(boards: str) -> None:
    """The board says "Pinned q7 two" in a list item on top of the page, and it stays there."""
    right = await _played(boards, "list&sorts", item="listitem", seconds=2)
    assert all(_held(right).values()), {way: result.summary() for way, result in right.items()}
    wrong = await _played(boards, "list", item="listitem", seconds=0.1)
    assert [outcome.actual for outcome in wrong["list"].outcomes] == [
        'listitem "q7 two" stands after listitem "q7 one"',
        'listitem "q7 two" stands before listitem "q7 three"',
    ]
    assert not any(_held(wrong).values())


# -- the flags at approval -----------------------------------------------------------------------------------------------


def _said(check: Check, about: str, goal: str = GOAL) -> list[str]:
    return [flag for flag in check_flags(check, goal=goal) if about in flag]


def test_the_middle_one_of_three_has_no_flag() -> None:
    criteria = [{"id": "first", "description": "Pinned entries come first", "check": _middle("q7").model_dump(exclude_none=True)}]
    contract = Contract.model_validate({"id": "g", "goal": GOAL, "criteria": criteria})
    assert contract_flags(contract) == {}
    assert notes(GOAL, [("first", "Pinned entries come first", _middle("q7"))]) == []


def test_two_items_or_one_added_at_an_end_are_flagged_for_the_list_that_has_them_so_already() -> None:
    settles = "add a third item, act on the one added in the middle, and expect it before each of the other two"
    [last] = _said(_pins("q7 one", "q7 two", pinned="q7 one", before=(("q7 one", "q7 two"),)), ORDER_ALREADY)
    assert last.startswith('"listitem "q7 one" stands before listitem "q7 two"": ')
    assert '"q7 one" is added before "q7 two", so where new items go last this passes even if "pin" moves nothing' in last and settles in last
    [first] = _said(_pins("q7 one", "q7 two", pinned="q7 two", before=(("q7 two", "q7 one"),)), ORDER_ALREADY)
    assert '"q7 two" is added after "q7 one", so where new items go first this passes even if "pin" moves nothing' in first and settles in first
    # Three items, and the one acted on is not the one in the middle, or is expected before one of the two only.
    three = ("q7 one", "q7 two", "q7 three")
    [end] = _said(_pins(*three, pinned="q7 three", before=(("q7 three", "q7 one"), ("q7 three", "q7 two"))), ORDER_ALREADY)
    assert "where new items go first" in end and settles in end
    [half] = _said(_pins(*three, pinned="q7 two", before=(("q7 two", "q7 one"),)), ORDER_ALREADY)
    assert "where new items go first" in half


def test_two_acted_on_at_both_ends_of_one_left_alone_are_proof_too() -> None:
    """No unsorted list has the first and the third before the second."""
    three = ("q7 one", "q7 two", "q7 three")
    both = _pins(*three, pinned=("q7 one", "q7 three"), before=(("q7 one", "q7 two"), ("q7 three", "q7 two")))
    assert _said(both, ORDER_ALREADY) == []


def test_an_item_that_was_there_before_the_check_is_older_than_those_it_adds() -> None:
    [flag] = _said(_pins("q7 one", pinned="q7 one", before=(("q7 one", "Welcome"),)), ORDER_ALREADY)
    assert '"q7 one" is added after "Welcome", so where new items go first' in flag
    assert _said(_pins("q7 one", "q7 two", pinned="q7 one", before=(("q7 one", "Welcome"), ("q7 one", "q7 two"))), ORDER_ALREADY) == []


def test_nothing_is_said_where_code_cannot_tell() -> None:
    pinned = _pins("q7 one", "q7 two", pinned="q7 one", before=(("q7 one", "q7 two"),))
    assert _said(pinned, ORDER_ALREADY, "Let me pin an entry.") == []  # the goal puts nothing first
    assert _said(pinned, ORDER_ALREADY, "Pinned entries come first. The rest is sorted by name.") == []
    assert _said(_pins("q7 one", "q7 two", before=(("q7 one", "q7 two"),)), "the goal puts") == []  # nothing is acted on
    assert _said(_pins("q7 one", "q7 two", pinned=("q7 one", "q7 two"), before=(("q7 one", "q7 two"),)), ORDER_ALREADY) == []  # nothing is left alone
    assert _said(_pins(pinned="Buy milk", before=(("Buy milk", "Welcome"),)), ORDER_ALREADY) == []  # it adds neither
    heading = {"kind": "order", "target": _item("q7 one"), "before": {"role": "heading", "name": "The others"}}
    said = Check.model_validate({"steps": pinned.steps, "expect": [heading, _before("q7 one", "q7 two")]})
    assert _said(said, ORDER_ALREADY) == []  # above a heading is a place that no other item has by itself


def test_the_one_left_alone_before_the_one_the_goal_puts_first_is_flagged_and_goes_back() -> None:
    wrong = _pins("q7 one", "q7 two", pinned="q7 two", before=(("q7 one", "q7 two"),))
    [flag] = _said(wrong, ORDER_AGAINST_GOAL)
    assert 'wants "q7 one" before "q7 two", but the steps act on the second and leave the first alone' in flag
    assert _said(wrong, ORDER_ALREADY) == [] and _said(wrong, ORDER_AGAINST_GOAL, "Pinned entries go last, not first.") == []

    draft = [("first", "Pinned entries come first", wrong)]
    [note] = [note for note in notes(GOAL, draft) if ORDER_AGAINST_GOAL in note.flag]
    asked = " ".join(ask_text([note], draft, lambda text: text).split())
    assert note.rewrite and "act on the one added second" in asked and '"before"' in asked and "alphabet" not in asked

    def answers(check: Check) -> bool:
        return settle(GOAL, draft, [("first", "Pinned entries come first", check)])[0][2] == check

    assert answers(_middle("q7"))
    three = ("q7 one", "q7 two", "q7 three")
    assert not answers(_pins(*three, pinned="q7 two", before=()))  # nothing reads the order
    assert not answers(_pins(*three, before=(("q7 two", "q7 one"), ("q7 two", "q7 three"))))  # nothing is pinned
    assert not answers(_pins(*three, pinned="q7 two", before=(("q7 one", "q7 three"),)))  # of two that nothing was done to
    assert not answers(_pins(*three, pinned="q7 two", before=(("q7 two", "q7 one"),), control="Delete"))
    assert not answers(_pins(*three, pinned=three, before=(("q7 two", "q7 one"),)))  # nothing is left alone
    assert not answers(_pins("q7 two", pinned="q7 two", before=(("q7 two", "q7 one"),)))  # the other one may not be on the page


def _taken_back(*pressed: tuple[str, str], before: tuple[str, str], also: tuple[Raw, ...] = ()) -> Check:
    steps = [*_pins("q7 one", "q7 two").model_dump(exclude_none=True)["steps"], *(_press(control, name) for control, name in pressed), *also]
    return Check.model_validate({"steps": steps, "expect": [_before(*before), {"kind": "no_errors"}]})


BACK = (("Pin", "q7 one"), ("Unpin", "q7 one"))


def test_an_order_after_the_mark_was_taken_back_is_said_to_be_where_new_items_go() -> None:
    """All of three drafts expected the entry that was unpinned after the other, and an app that puts new ones last has it first."""
    [flag] = _said(_taken_back(*BACK, before=("q7 two", "q7 one")), ORDER_UNSAID)
    assert flag.startswith('"listitem "q7 two" stands before listitem "q7 one"": "unpin" takes back what was done to "q7 one"')
    assert "a right app that puts new items last fails" in flag
    [flag] = _said(_taken_back(*BACK, before=("q7 one", "q7 two")), ORDER_UNSAID)
    assert "a right app that puts new items first fails" in flag
    named = (("Pin q7 one", "q7 one"), ("Unpin q7 one", "q7 one"))
    both = (("Pin", "q7 two"), ("Unpin", "q7 two"))
    assert _said(_taken_back(*named, before=("q7 two", "q7 one")), ORDER_UNSAID) and _said(_taken_back(*BACK, *both, before=("q7 two", "q7 one")), ORDER_UNSAID)


def test_an_order_that_the_goal_or_another_mark_decides_is_not() -> None:
    wrong = _taken_back(*BACK, before=("q7 two", "q7 one"))
    for goal in ("Pinned entries come first. The rest is sorted by name.", "Pinned entries come first, then the newest.", "Pinned ones first, new entries below them."):
        assert _said(wrong, ORDER_UNSAID, goal) == []
    assert _said(_taken_back(("Pin", "q7 two"), *BACK, before=("q7 two", "q7 one")), ORDER_UNSAID) == []  # the other one is pinned
    assert _said(_taken_back(BACK[0], before=("q7 two", "q7 one")), ORDER_UNSAID) == []  # it still is
    on_the_page = {"action": "click", "target": {"role": "button", "name": "Pin q7 two"}}
    assert _said(_taken_back(*BACK, before=("q7 two", "q7 one"), also=(on_the_page,)), ORDER_UNSAID) == []  # something was done to the other one
    assert _said(_taken_back(*BACK, before=("Archive", "q7 one")), ORDER_UNSAID) == []  # no step adds it: it may have a place of its own
    heading = {"kind": "order", "target": {"role": "heading", "name": "Pinned"}, "before": _item("q7 one")}
    assert _said(wrong.model_copy(update={"expect": [_made(heading)]}), ORDER_UNSAID) == []


def test_such_an_order_goes_back_and_may_be_left_out_for_what_says_it_was_taken_back() -> None:
    wrong = _taken_back(*BACK, before=("q7 two", "q7 one"))
    draft = [("back", "Unpinning takes the pin off", wrong)]
    [note] = [note for note in notes(GOAL, draft) if ORDER_UNSAID in note.flag]
    asked = " ".join(ask_text([note], draft, lambda text: text).split())
    assert not note.rewrite and "Orders the goal does not decide" in asked and "the same steps" in asked and "Leave this order out" in asked

    def after(*expect: Raw, steps: list[Any] | None = None) -> Check:
        answer = Check.model_validate({"steps": steps or wrong.steps, "expect": [*expect, {"kind": "no_errors"}]})
        return settle(GOAL, draft, [("back", "Unpinning takes the pin off", answer)])[0][2]

    gone = {"kind": "count", "target": {"role": "button", "name": "Unpin"}, "max": 0, "within": _item("q7 one")}
    assert after(gone).expect[0] == _made(gone)
    assert after() == wrong  # nothing is read then
    assert after(gone, steps=wrong.steps[:-1]) == wrong  # other steps
    kept = _taken_back(*BACK, before=("q7 two", "q7 one"), also=()).model_copy(update={"expect": [_made(gone), *wrong.expect]})
    draft = [("back", "Unpinning takes the pin off", kept)]
    assert after({"kind": "visible", "target": {"role": "heading", "name": "Guestbook"}}) == kept  # what could fail is still wanted


TWICE = (("Pin", "q7 one"), ("Pin", "q7 one"))


def test_an_order_after_the_same_button_was_pressed_twice_is_not_decided_either() -> None:
    """Seen in a draft: a "Pin" that stays "Pin". Either the mark is off, or it still holds and the goal puts that entry first."""
    [flag] = _said(_taken_back(*TWICE, before=("q7 two", "q7 one")), ORDER_UNSAID)
    assert '"pin" pressed again may take back what was done to "q7 one"' in flag and "puts new items last fails" in flag
    [flag] = _said(_named_with_it(ONE, TWO, pressed=(("Pin", TWO), ("Pin", TWO)), before=((ONE, TWO),)), ORDER_UNSAID)
    assert "puts new items first fails" in flag
    third = _pins(ONE, TWO, THREE).model_dump(exclude_none=True)["steps"] + [_press("Pin", TWO), _press("Pin", TWO)]
    assert len(_said(Check.model_validate({"steps": third, "expect": [_before(ONE, TWO), _before(TWO, THREE)]}), ORDER_UNSAID)) == 2


def test_an_item_pressed_twice_that_is_expected_first_is_left_alone() -> None:
    """A "Like" adds one with each press, and "Pin" may do nothing the second time: only the check says that the mark is off."""
    liked = _pins(ONE, TWO, THREE).model_dump(exclude_none=True)["steps"] + [_press("Like", TWO), _press("Like", TWO)]
    right = Check.model_validate({"steps": liked, "expect": [_before(TWO, ONE), _before(TWO, THREE)]})
    assert _said(right, ORDER_UNSAID, "Each press of 'Like' adds one like. Liked entries are listed before the others.") == []
    assert _said(_taken_back(*TWICE, before=("q7 one", "q7 two")), ORDER_UNSAID) == []
    # Nor where the one before it was pressed too, which may be why it is there.
    both = _taken_back(*TWICE, ("Pin", "q7 two"), ("Pin", "q7 two"), before=("q7 two", "q7 one"))
    assert _said(both, ORDER_UNSAID) == []


def test_nothing_is_said_of_a_button_pressed_twice_where_something_else_counts() -> None:
    wrong = _taken_back(*TWICE, before=("q7 two", "q7 one"))
    assert _said(wrong, "", "Pinned entries come first. The rest is sorted by name.") == []
    assert _said(wrong, "", "A 'Pin' button marks an entry.") == []  # no word of an order
    for more in (("Pin", "q7 one"), ("Star", "q7 one"), ("Pin", "q7 two")):  # pinned the third time, starred, or the other one is
        assert _said(_taken_back(*TWICE, more, before=("q7 two", "q7 one")), ORDER_UNSAID) == [], more
    typed = {"action": "fill", "target": {"label": "Note", "within": _item("q7 one")}, "value": "call back"}
    assert _said(_taken_back(*TWICE, before=("q7 two", "q7 one"), also=(typed,)), ORDER_UNSAID) == []


def test_such_an_order_may_be_left_out_only_for_what_the_second_press_can_change() -> None:
    wrong = _taken_back(*TWICE, before=("q7 two", "q7 one"))
    draft = [("back", "Pressing it again takes the pin off", wrong)]
    [note] = [note for note in notes(GOAL, draft) if ORDER_UNSAID in note.flag]
    assert "Leave this order out" in note.ask and "aria-pressed" in note.ask and "to be in the item again" not in note.ask

    def after(*expect: Raw) -> Check:
        answer = Check.model_validate({"steps": wrong.steps, "expect": [*expect, {"kind": "no_errors"}]})
        return settle(GOAL, draft, [("back", "Pressing it again takes the pin off", answer)])[0][2]

    pin = {"role": "button", "name": "Pin", "within": _item("q7 one")}
    state = {"kind": "attribute", "target": pin, "attribute": "aria-pressed", "equals": "false"}
    still = {"kind": "visible", "target": _item("q7 one")}
    assert after(still, state).expect[1] == _made(state) and after(still, {"kind": "unchecked", "target": pin}).expect[1].kind == "unchecked"
    assert after(state) == wrong  # a button that does nothing shows that too, and nothing else is read
    there = {"kind": "count", "target": {"role": "button", "name": "Pin"}, "min": 1, "within": _item("q7 one")}
    on = {**state, "equals": "true"}
    others = {**state, "target": {"role": "button", "name": "Star", "within": _item("q7 one")}}
    plain = {"kind": "attribute", "target": pin, "attribute": "type", "equals": "button"}
    shown = {"kind": "css", "target": pin, "property": "display", "equals": "block"}
    no_word = {"kind": "count", "target": {"text": "Zebra"}, "max": 0, "within": _item("q7 one")}
    for nothing in (there, {"kind": "visible", "target": pin}, on, others, plain, shown, no_word):
        assert after(still, nothing) == wrong, nothing


def _by_name(control: str, name: str) -> Raw:
    return {"action": "click", "target": {"role": "button", "name": f"{control} {name}"}}


def _named_with_it(*added: str, pressed: tuple[tuple[str, str], ...], before: tuple[tuple[str, str], ...], more: tuple[Raw, ...] = ()) -> Check:
    steps = [*_pins(*added).model_dump(exclude_none=True)["steps"], *(_by_name(control, name) for control, name in pressed), *more]
    return Check.model_validate({"steps": steps, "expect": [*(_before(*pair) for pair in before), {"kind": "no_errors"}]})


ONE, TWO, THREE = "q7 one", "q7 two", "q7 three"


def test_a_button_named_with_its_item_is_read_as_pressed_in_it() -> None:
    """Two of three drafts press "Pin q7k3v hotel", and no flag about an order was said of them."""
    two = _named_with_it(ONE, TWO, pressed=(("Pin", TWO),), before=((TWO, ONE),))
    [flag] = _said(two, ORDER_ALREADY)
    assert 'even if "pin" moves nothing' in flag and "where new items go first" in flag
    assert _said(_named_with_it(ONE, TWO, THREE, pressed=(("Pin", TWO),), before=((TWO, ONE), (TWO, THREE))), ORDER_ALREADY) == []
    [flag] = _said(_named_with_it(ONE, TWO, pressed=(("Pin", TWO),), before=((ONE, TWO),)), ORDER_AGAINST_GOAL)
    assert "steps act on the second" in flag
    [flag] = _said(_named_with_it(ONE, TWO, pressed=(("Pin", TWO), ("Unpin", TWO)), before=((ONE, TWO),)), ORDER_UNSAID)
    assert '"unpin" takes back what was done to "q7 two"' in flag
    alphabet = {"kind": "order", "target": {"role": "listitem"}}
    by_text = two.model_dump(exclude_none=True) | {"expect": [alphabet, {"kind": "no_errors"}]}
    assert _said(Check.model_validate(by_text), ORDER_AGAINST_GOAL)


def test_the_name_of_an_item_says_nothing_of_what_a_button_does() -> None:
    """An entry called "q7 first" is not what the goal puts first because "Pin q7 first" has that word."""
    stars = "Let me star an entry with a 'Star' button. Urgent entries are listed first."
    for pressed in (_by_name("Star", "q7 urgent"), _press("Star q7 urgent", "q7 urgent")):
        steps = [*_pins("q7 plain", "q7 urgent").model_dump(exclude_none=True)["steps"], pressed]
        assert _said(Check.model_validate({"steps": steps, "expect": [_before("q7 plain", "q7 urgent")]}), ORDER_AGAINST_GOAL, stars) == []


def test_an_order_of_two_that_nothing_was_done_to_is_where_new_items_go() -> None:
    """Seen in two of three drafts: "the other two stay in their order", juliet before lima. The newest first is right too."""
    pinned = _named_with_it(ONE, TWO, THREE, pressed=(("Pin", TWO),), before=((TWO, ONE), (ONE, THREE)))
    [flag] = _said(pinned, ORDER_UNSAID)
    assert flag.startswith('"listitem "q7 one" stands before listitem "q7 three"": nothing is done to either') and "puts new items first fails" in flag
    [flag] = _said(_pins(ONE, TWO, THREE, pinned=TWO, before=((THREE, ONE),)), ORDER_UNSAID)
    assert "puts new items last fails" in flag
    assert _said(pinned, ORDER_UNSAID, "Pinned entries come first. The others keep the order they had.") == []
    # Something else was pressed after they were there: it may have moved them.
    turned = _pins(ONE, TWO).model_dump(exclude_none=True)["steps"] + [{"action": "click", "target": {"role": "button", "name": "Turn round"}}]
    assert _said(Check.model_validate({"steps": turned, "expect": [_before(TWO, ONE)]}), ORDER_UNSAID, "A 'Turn round' button turns the list round.") == []
    reopened = pinned.model_dump(exclude_none=True)["steps"] + [{"action": "goto", "value": "/"}]
    assert _said(Check.model_validate({"steps": reopened, "expect": [_before(ONE, THREE)]}), ORDER_UNSAID)


def test_the_order_of_the_others_goes_back_and_may_be_left_out() -> None:
    wrong = _named_with_it(ONE, TWO, THREE, pressed=(("Pin", TWO),), before=((TWO, ONE), (ONE, THREE)))
    draft = [("others", "The others stay as they were", wrong)]
    [note] = [note for note in notes(GOAL, draft) if ORDER_UNSAID in note.flag]
    assert "Leave this order out" in note.ask and "before each of the two" in note.ask and not note.rewrite

    def after(*pairs: tuple[str, str]) -> Check:
        answer = _named_with_it(ONE, TWO, THREE, pressed=(("Pin", TWO),), before=pairs)
        return settle(GOAL, draft, [("others", "The others stay as they were", answer)])[0][2]

    better = _named_with_it(ONE, TWO, THREE, pressed=(("Pin", TWO),), before=((TWO, ONE), (TWO, THREE)))
    assert after((TWO, ONE), (TWO, THREE)) == better
    assert after((TWO, THREE)) == wrong  # what was right is gone


def test_an_alphabetical_order_against_the_goal_may_come_back_as_the_three_items() -> None:
    steps = _pins("q7 alpha", "q7 beta", pinned="q7 beta").steps
    wrong = Check.model_validate({"steps": steps, "expect": [{"kind": "order", "target": _item("q7")}, {"kind": "no_errors"}]})
    draft = [("first", "Pinned entries come first", wrong)]
    assert _said(wrong, ORDER_AGAINST_GOAL)
    assert settle(GOAL, draft, [("first", "Pinned entries come first", _middle("q7"))])[0][2] == _middle("q7")


def test_an_alphabetical_order_beside_the_three_items_is_not_called_unproven() -> None:
    """The same check says it for both kinds of list, whatever its other order may hold by itself."""
    first = _pins("q7 b", "q7 a", "q7 c", pinned="q7 a", before=(("q7 a", "q7 b"), ("q7 a", "q7 c")))
    both = first.model_copy(update={"expect": [*first.expect, _made({"kind": "order", "target": _item("q7")})]})
    assert _said(both, ORDER_ALREADY) == []


# -- who else reads what an expectation names ---------------------------------------------------------------------------


def test_both_items_are_what_the_check_needs_and_names() -> None:
    check = Check.model_validate({"expect": [_before("q7 two", "q7 one", within={"role": "list", "name": "Entries"})]})
    assert required_texts(check) == ["q7 two", "Entries", "q7 one", "Entries"]
    assert _said_by(check.expect[0]) == ["q7 two", "q7 one"]
    contract = Contract.model_validate({"id": "g", "goal": "g", "criteria": [{"id": "c", "description": "d", "check": check.model_dump(exclude_none=True)}]})
    assert [target.name for target in named_targets(contract)] == ["q7 two", "q7 one", "Entries", "Entries"]


def test_a_name_that_is_whole_words_of_another_is_flagged_on_either_side() -> None:
    said = "whole words of"
    for pair in (("q7 one", "q7 two"), ("q7 two", "q7 one")):
        check = Check.model_validate({"expect": [_before(*pair), {"kind": "visible", "target": _item("q7 one more")}]})
        assert [flag for flag in check_flags(check) if said in flag and flag.startswith('listitem "q7 one" ')], pair
    # A list in order is over every item that holds the name, on purpose.
    many = Check.model_validate({"expect": [{"kind": "order", "target": _item("q7")}, {"kind": "visible", "target": _item("q7 one more")}]})
    assert not [flag for flag in check_flags(many) if said in flag]


def test_an_item_named_by_its_text_is_no_order_over_one_element() -> None:
    by_text = Check.model_validate({"expect": [{"kind": "order", "target": {"text": "q7 two"}, "before": {"text": "q7 one"}}]})
    assert check_flags(by_text) == []


def test_an_item_the_page_does_not_have_as_one_is_flagged_where_the_second_is_looked_for() -> None:
    seen = "\n".join(fact_lines([PageRow(heading="Saved loans", name="Car loan", texts=["Car loan", "8000"])], [], ""))
    raw = {"kind": "order", "target": {"text": "9000"}, "before": {"text": "8000", "within": _item("Car loan")}}
    assert [flag for flag in item_flags(Check.model_validate({"expect": [raw]}), seen) if NOT_AN_ITEM in flag]


def test_a_check_drafted_for_a_review_may_name_no_second_element_that_no_approved_check_names() -> None:
    """The attack: an item no page of this app has, named where nobody looked, to make a good run fail."""
    approved = [Check.model_validate({"expect": [{"kind": "visible", "target": _item(name)} for name in ("Card 1", "Card 2")]})]
    texts = ["Pinned cards come first: Card 1, Card 2, Card 9"]
    check, why = refusal({"expect": [_before("Card 2", "Card 1")]}, approved, texts)
    assert check is not None and why == ""
    check, why = refusal({"expect": [_before("Card 2", "Card 9")]}, approved, texts)
    assert check is None and "Card 9" in why


def test_a_redraft_may_rename_the_second_item_only_as_a_step_was_renamed() -> None:
    def check(name: str, before: str) -> Check:
        return Check.model_validate({"steps": [{"action": "click", "target": _item(name)}], "expect": [_before("q7 two", before)]})

    assert renames_only(check("Row", "Row"), check("Entry", "Entry"))
    assert not renames_only(check("Row", "Row"), check("Entry", "Row"))
    assert not renames_only(check("Row", "q7 one"), check("Entry", "q7 three"))


def test_a_sign_in_that_names_a_second_item_is_touched_by_a_change_of_it() -> None:
    raw = {"url": "/enter", "steps": [{"action": "press", "value": "Enter"}], "expect": [{"kind": "order", "target": {"text": "Inbox"}, "before": {"text": "Archive box"}}]}
    diff = "diff --git a/nav.tsx b/nav.tsx\n--- a/nav.tsx\n+++ b/nav.tsx\n@@ -1 +1 @@\n+<li>Archive box</li>\n"
    assert sign_in_files(["nav.tsx"], diff, AuthSettings.model_validate(raw)) == ["nav.tsx"]


def test_a_second_replay_is_owed_when_a_check_that_passed_saw_the_missing_item() -> None:
    missed = 'listitem "q7 one"'
    failed = Check.model_validate({"expect": [{"kind": "visible", "target": _item("q7 one")}]})
    checks = [("a", failed), ("b", failed), ("c", Check.model_validate({"expect": [_before("q7 two", "q7 one")]}))]
    results = [CheckResult(criterion_id=name, passed=name == "c", missing_target="" if name == "c" else missed) for name, _check in checks]
    assert same_missing_target(checks, results) == ""
    assert same_missing_target(checks[:2], results[:2]) == missed


def test_the_draft_bench_scores_the_one_of_the_two_that_was_not_found() -> None:
    check = Check.model_validate({"expect": [{"kind": "order", "target": {"text": "q7 two"}, "before": {"test_id": "rest"}}]})
    actual = '<no matching element>: no [data-testid="rest"] on the page'
    outcome = ExpectationOutcome(description=check.expect[0].describe(), passed=False, actual=actual)
    after = CheckResult(criterion_id="c", passed=False, outcomes=[outcome], missing_target='[data-testid="rest"]')
    assert why_not(check, after, CheckResult(criterion_id="c", passed=False), GOAL)[0] == NEW_NAME


# -- what the drafting model reads --------------------------------------------------------------------------------------


def test_the_guide_teaches_one_item_before_another_and_the_middle_of_three() -> None:
    """Help for an honest model. What code can read from a check is flagged above, whatever the model does."""
    for told in (CHECK_DSL_GUIDE, intent_prompt()):
        flat = " ".join(told.split())
        assert '{"kind": "order", "target": L, "before": L2}' in flat
        # "make X", not "act on": what puts an item first may be a value it is added with, such as a date that has passed.
        assert "add three items, make only the one added second X" in flat and 'expect it "before" each of the other two' in flat
        assert "sorts first in the alphabet" not in flat and "add two items" not in flat
