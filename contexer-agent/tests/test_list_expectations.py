"""A list is in order, and something appears a number of times in each item (#279).

Seen on a live run: "sorted by company name" and "each card shows its date once" could not be written as
checks. The draft sent one to a model's judgment and invented attributes for the other. ``order`` and a
``within`` on ``count`` say both in the closed language, and the browser decides.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from contexer.contract.coverage import required_texts
from contexer.contract.keys import unknown_keys
from contexer.verification.checks import Check, Expectation, order_problem
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE

KEY = "sk-" + "a1B2" * 8

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Jobs</title><link rel="icon" href="data:,"></head>
<body>
  <ul id="sorted"><li>Acme Works</li><li>beta labs</li><li>Corp Nine</li><li>Corp Nine</li></ul>
  <!-- Sorted inside each group ("Remote", then "On site"), which is not sorted. -->
  <ul id="grouped"><li>Acme Works</li><li>Zeta Ltd</li><li>Beta Labs</li><li>Yoyo Inc</li></ul>
  <ul id="prices"><li>$9.50</li><li>$10.00</li><li>$1,200.00</li></ul>
  <ul id="mixed"><li>3 left</li><li>none</li><li>5 left</li></ul>
  <ul id="dates">
    <li><time datetime="2026-12-03">3 Dec 2026</time></li>
    <li><time datetime="2026-12-01">1 Dec 2026</time></li>
    <li><time datetime="2026-11-28">Nov 28, 2026</time></li>
  </ul>
  <ul id="one"><li>Only</li></ul>
  <ul id="hidden"><li>Alpha</li><li style="display:none">Zulu</li><li>Bravo</li></ul>
  <ul id="leaky"><li>Zeta __KEY__</li><li>Acme</li></ul>
  <ul id="late"><li>Zeta</li><li>Acme</li></ul>

  <section id="good">
    <article><h3>Frontend Developer</h3><span data-testid="posted">2026-12-01</span></article>
    <article><h3>Backend Developer</h3><span data-testid="posted">2026-12-02</span></article>
  </section>
  <section id="twice">
    <article><h3>Frontend Developer</h3><span data-testid="posted">2026-12-01</span></article>
    <article><h3>Backend Developer</h3><span data-testid="posted">2026-12-02</span> <span data-testid="posted">2026-12-02</span></article>
    <article><h3>Designer</h3></article>
  </section>
  <script>
    setTimeout(() => { document.getElementById("late").innerHTML = "<li>Acme</li><li>Zeta</li>"; }, 400);
  </script>
</body></html>
""".replace("__KEY__", KEY)


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0, replay_failed=False)


def order(css: str, **more: object) -> dict:
    return {"kind": "order", "target": {"css": css}, **more}


async def seen(runner: CheckRunner, url: str, *expect: dict):
    [result] = await runner.run(url, [("list", Check.model_validate({"expect": list(expect)}))])
    return result


# -- the language ---------------------------------------------------------------------------------


def test_an_order_names_a_target_a_direction_and_what_to_compare_by() -> None:
    plain = Expectation.model_validate(order("#sorted li"))
    assert (plain.by, plain.direction) == ("text", "ascending")
    assert plain.describe() == "css `#sorted li` in ascending order by text"
    dated = Expectation.model_validate(order("time", by="date", direction="desc", attribute="datetime"))
    assert dated.direction == "descending"
    assert dated.describe() == 'attribute "datetime" of css `time` in descending order by date'
    assert Expectation.model_validate(order("li", direction="ASC")).direction == "ascending"


@pytest.mark.parametrize(
    ("payload", "says"),
    [
        ({"kind": "order"}, "needs a target"),
        (order("li", by="length"), "by"),
        (order("li", direction="sideways"), "direction"),
        (order("li", contains="Acme"), "takes no equals, contains, matches or changed"),
        (order("li", min=2), "min and max belong to 'count'"),
        ({"kind": "text", "target": {"css": "li"}, "contains": "a", "by": "number"}, "belong to 'order'"),
        ({"kind": "visible", "target": {"css": "li"}, "direction": "descending"}, "belong to 'order'"),
        ({"kind": "url", "contains": "/", "within": {"css": "ul"}}, "'within' says where the target is"),
        ({"kind": "count", "target": {"css": "li"}, "within": {"css": "ul"}}, "needs min or max"),
        ({"kind": "count", "target": {"css": "li"}, "within": {"shape": "round"}, "min": 1}, '"shape" is not a key of a target'),
        ({"kind": "count", "target": {"css": "li"}, "within": {}, "min": 1}, "exactly one"),
    ],
)
def test_a_shape_outside_the_language_fails_validation(payload: dict, says: str) -> None:
    with pytest.raises(ValidationError, match=says):
        Expectation.model_validate(payload)


def test_a_count_within_says_what_is_counted_in_what() -> None:
    once = Expectation.model_validate(
        {"kind": "count", "target": {"test_id": "posted"}, "within": {"role": "article"}, "min": 1, "max": 1}
    )
    assert once.describe() == 'exactly 1 × [data-testid="posted"] in each article'
    some = Expectation.model_validate({"kind": "count", "target": {"text": "New"}, "within": {"css": ".card"}, "max": 2})
    assert some.describe() == 'at most 2 × text "New" in each css `.card`'
    check = Check.model_validate({"expect": [once.model_dump(exclude_none=True)]})
    assert check.describe_lines() == ['expect: exactly 1 × [data-testid="posted"] in each article']


def test_a_contract_file_may_use_both_forms_and_what_they_name_is_what_the_check_needs() -> None:
    raw = {
        "expect": [
            {"kind": "order", "target": {"role": "heading", "name": "Company"}, "by": "text", "direction": "descending"},
            {"kind": "count", "target": {"test_id": "posted"}, "within": {"text": "Posted on"}, "min": 1, "max": 1},
        ]
    }
    assert unknown_keys(raw, Check) == []
    assert required_texts(Check.model_validate(raw)) == ["Company", "Posted on"]
    again = Check.model_validate(Check.model_validate(raw).model_dump(exclude_none=True, by_alias=True))
    assert again == Check.model_validate(raw)


def test_the_drafting_model_is_told_both_forms() -> None:
    assert '"kind": "order"' in CHECK_DSL_GUIDE and '"by": "text" | "number" | "date"' in CHECK_DSL_GUIDE
    assert '"within":' in CHECK_DSL_GUIDE


def test_order_compares_text_numbers_and_dates() -> None:
    assert order_problem(["apple", "Banana", "  cherry  pie"], "text", "ascending") == ""
    assert order_problem(["b", "a"], "text", "descending") == ""
    assert order_problem(["a", "a"], "text", "ascending") == ""  # neighbours that are equal are in order
    assert order_problem(["$9.50", "10", "1,200 left"], "number", "ascending") == ""
    assert order_problem(["-3", "-10"], "number", "descending") == ""
    assert order_problem(["2026-12-01", "Dec 2, 2026", "3 December 2026", "2026-12-04T09:00:00Z"], "date", "ascending") == ""
    said = order_problem(["Acme", "Zeta", "Beta"], "text", "ascending")
    assert said == 'out of order at item 3 of 3: "Zeta" then "Beta"'
    assert order_problem(["1", "n/a"], "number", "ascending") == 'item 2 of 2 "n/a" is not a number'
    assert order_problem(["2026-12-01", "soon"], "date", "ascending") == 'item 2 of 2 "soon" is not a date this can read'
    assert order_problem(["2026-02-30", "2026-03-01"], "date", "ascending").endswith("is not a date this can read")


def test_a_long_item_is_cut_in_what_is_said() -> None:
    said = order_problem(["z" * 500, "a" * 500], "text", "ascending")
    assert len(said) < 250 and "…" in said


# -- in a browser ---------------------------------------------------------------------------------

@pytest.mark.anyio
async def test_a_sorted_list_is_in_order_whatever_the_case_of_its_letters(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, order("#sorted li"))
    assert result.passed and result.outcomes[0].actual == "4 in order"


@pytest.mark.anyio
async def test_a_list_sorted_only_inside_its_groups_fails_and_says_where(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, order("#grouped li", by="text"))
    assert not result.passed and not result.blocked
    assert result.outcomes[0].actual == 'out of order at item 3 of 4: "Zeta Ltd" then "Beta Labs"'
    assert "expected: css `#grouped li` in ascending order by text" in result.failure_report()


@pytest.mark.anyio
async def test_prices_are_in_order_as_numbers_and_not_as_text(runner: CheckRunner, app_url: str) -> None:
    assert (await seen(runner, app_url, order("#prices li", by="number"))).passed
    as_text = await seen(runner, app_url, order("#prices li"))
    assert not as_text.passed and "at item 2 of 3" in as_text.outcomes[0].actual
    not_numbers = await seen(runner, app_url, order("#mixed li", by="number"))
    assert not_numbers.outcomes[0].actual == 'item 2 of 3 "none" is not a number'


@pytest.mark.anyio
async def test_dates_are_read_from_an_attribute_or_from_the_text(runner: CheckRunner, app_url: str) -> None:
    newest_first = order("#dates time", by="date", direction="descending", attribute="datetime")
    assert (await seen(runner, app_url, newest_first)).passed
    assert (await seen(runner, app_url, order("#dates time", by="date", direction="descending"))).passed
    oldest_first = await seen(runner, app_url, order("#dates time", by="date", attribute="datetime"))
    assert oldest_first.outcomes[0].actual == 'out of order at item 2 of 3: "2026-12-03" then "2026-12-01"'
    no_such = await seen(runner, app_url, order("#dates time", by="date", attribute="data-when"))
    assert no_such.outcomes[0].actual == 'item 1 of 3 has no attribute "data-when"'


@pytest.mark.anyio
async def test_an_order_of_fewer_than_two_items_proves_nothing_and_fails(runner: CheckRunner, app_url: str) -> None:
    one = await seen(runner, app_url, order("#one li"))
    assert not one.passed and one.outcomes[0].actual == "only 1 matching: an order needs at least 2"
    none = await seen(runner, app_url, order("#nowhere li"))
    assert not none.passed and none.outcomes[0].actual == "<no matching element>"
    assert none.missing_target == "css `#nowhere li`"


@pytest.mark.anyio
async def test_an_item_nobody_can_see_is_not_part_of_the_order(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, order("#hidden li"))
    assert result.passed and result.outcomes[0].actual == "2 in order"


@pytest.mark.anyio
async def test_an_order_waits_for_a_list_that_is_sorted_a_moment_later(runner: CheckRunner, app_url: str) -> None:
    assert (await seen(runner, app_url, order("#late li"))).passed


@pytest.mark.anyio
async def test_what_an_order_saw_is_masked(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, order("#leaky li"))
    assert not result.passed and "Acme" in result.outcomes[0].actual
    assert KEY not in result.model_dump_json()


def within(section: str, **bounds: int) -> dict:
    return {"kind": "count", "target": {"test_id": "posted"}, "within": {"css": f"{section} article"}, **bounds}


@pytest.mark.anyio
async def test_each_card_shows_its_date_once(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, within("#good", min=1, max=1))
    assert result.passed and result.outcomes[0].actual == "1 in each of 2"
    # The page has five of them, so the count is of each card and not of the page.
    assert not (await seen(runner, app_url, {"kind": "count", "target": {"test_id": "posted"}, "min": 1, "max": 1})).passed


@pytest.mark.anyio
async def test_a_card_with_two_fails_and_says_which_card(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, within("#twice", min=1, max=1))
    assert not result.passed and not result.blocked
    assert result.outcomes[0].actual == (
        'item 2 of 3 has 2: span "2026-12-02", span "2026-12-02" ("Backend Developer 2026-12-02 2026-12-02"); item 3 of 3 has 0 ("Designer")'
    )
    at_most = await seen(runner, app_url, within("#twice", max=1))
    assert at_most.outcomes[0].actual == 'item 2 of 3 has 2: span "2026-12-02", span "2026-12-02" ("Backend Developer 2026-12-02 2026-12-02")'


@pytest.mark.anyio
async def test_a_count_within_nothing_does_not_pass(runner: CheckRunner, app_url: str) -> None:
    for bounds in ({"min": 1}, {"max": 0}, {"min": 0}):
        result = await seen(runner, app_url, within("#nowhere", **bounds))
        assert not result.passed and result.outcomes[0].actual == "<no matching element> to count in"
