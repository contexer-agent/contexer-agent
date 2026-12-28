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
from contexer.contract.lint import check_flags, named_targets
from contexer.contract.plainrow import NOT_AN_ITEM, item_flags
from contexer.crew.review_check import refusal
from contexer.gate.redraft import renames_only
from contexer.graph.facts import sign_in_files
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import DRAFTED, Check, CheckResult, Expectation, ExpectationOutcome
from contexer.verification.runner import CheckRunner, same_missing_target
from contexer.workflow.app_server import StaticAppServer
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
    assert said.describe() == 'listitem "q7 two" before listitem "q7 one"'
    assert (said.by, said.direction, said.attribute) == (None, None, None)
    raw = {"expect": [_before("q7 two", "q7 one")]}
    check = Check.model_validate(raw, context=DRAFTED)
    assert check.model_dump(mode="json", by_alias=True, exclude_none=True)["expect"] == raw["expect"]
    assert check.describe_lines() == ['expect: listitem "q7 two" before listitem "q7 one"']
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
    assert both.describe() == 'listitem "a" in list "Entries" before listitem "b" in list "Entries"'
    assert both.within is None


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
  <script>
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
