"""A scope named by its text is found when its words sit in neighbouring elements (#313).

Seen on two live runs: a guestbook entry is ``<li><strong>A</strong><span>First message</span><button>Pin</button></li>``.
The Intent agent read it as a list item saying "A First message" and scoped its steps to that. The page's own
text of the item is "AFirst messagePin": no space where one element ends and the next begins, so the name was
not whole words of it, "no listitem on the page to look in", and six of twelve checks could not be checked in
all three attempts. A coding agent in the other run was told to add an ``aria-label`` to every item.

A third run (#349): a medicine's row is "Atorvastatin", "20 mg", "08:00", ", every day". The pieces were read a
space apart, "08:00 , every day", so the name "Atorvastatin 20 mg 08:00, every day" was not in the row it is in.

In these tests a list of pieces has an empty one where the next stands apart (a cell, a block). Where there is none,
the two are in one run of text, with nothing between them on the page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner, _spelling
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


# -- a name that is split before a comma (#349) --------------------------------------------------------

# The row of the live run, as React writes it: a value beside fixed text is a text node of its own.
MEDICINE = ["Atorvastatin", " ", "20 mg", "08:00", ", ", "every day", ", since ", "Dec 1, 2026", "Mark stopped"]
AS_READ = ["Atorvastatin", "20 mg", "08:00", ", every day", ", since Dec 1, 2026"]


@pytest.mark.parametrize("pieces", [MEDICINE, AS_READ], ids=["as React writes it", "as the issue read it"])
@pytest.mark.parametrize(
    "name",
    [
        "Atorvastatin 20 mg 08:00, every day",
        "Atorvastatin 20 mg 08:00, every day, since Dec 1, 2026",
        "atorvastatin 20 mg",
        "20 mg 08:00 , every day",  # a space where the page has none is still a way to say it
    ],
)
def test_a_name_is_found_when_a_piece_begins_with_a_comma(pieces: list[str], name: str) -> None:
    spelled = _spelling(name, pieces)
    assert spelled is not None
    assert spelled.search("".join(pieces)), spelled.pattern


def test_a_name_in_brackets_of_three_pieces_is_found() -> None:
    pieces = ["Atorvastatin", "20 mg", " (", "tablet", ")", "Stopped"]
    spelled = _spelling("Atorvastatin 20 mg (tablet)", pieces)
    assert spelled is not None
    assert spelled.search("".join(pieces)), spelled.pattern


@pytest.mark.parametrize(
    ("name", "pieces"),
    [
        ("Item 1", ["Item", "10"]),
        ("Item 10", ["Item 1", "0", "left"]),  # two pieces are not one number
        ("Item 10", ["Item", "1", "0", "left"]),
        ("AFirst", ["A", "First", "message"]),  # nor one word
        ("Dose 1.5 mg", ["Dose", "1. ", "5 mg"]),  # the page has a space there, and the name has none
        ("08:00, every day", ["18:00", ", every day"]),
        ("08:00, every day", ["08:00", ", every days"]),
        ("08:00, every day", ["08:00", "twice", ", every day"]),
        ("Atorvastatin 20 mg", ["Atorvastatin", "120 mg"]),
        # Two cells are no single number: a row with no balance and 5 entries has no balance of -5.
        ("Balance -5", ["Balance", "", "-", "", "5"]),
        ("Balance -5", ["Balance", "-", "5"]),  # nor in one line, where the dash may be the mark of an empty value
        ("Result 3-1", ["Result", "", "3", "", "-1"]),
        ("Tax 5%", ["Tax", "", "5", "", "%"]),
        ("08:00, every day", ["08:00", "", ", every day"]),
        # A name that ends in a number does not stand for a longer one.
        ("Total $5", ["Total", "$", "5", "0"]),
        ("Total $5", ["Total", "$5", "0"]),
        ("Total $5", ["Total", "$", "5", "0", "", "left"]),
        ("Total $1", ["Total", "$", "1", ",200"]),
        ("Total $1", ["Total", "$", "1", ".50"]),
        ("Total $1", ["Total", "$1", ".", "50"]),
        ("Total $1", ["Total", "$1,200"]),
        ("Item 1", ["Item", "1.5"]),
        ("08:00, dose 1", ["08:00", ", dose 1", "0"]),
        # Nor does one that begins with a number.
        ("8:00 daily", ["1", "8", ":00", "daily"]),
        ("Dose 8:00", ["Dose 1", "8", ":00"]),
    ],
)
def test_pieces_that_do_not_say_the_name_are_not_read_as_it(name: str, pieces: list[str]) -> None:
    assert _spelling(name, pieces) is None


@pytest.mark.parametrize(
    ("name", "pieces"),
    [
        ("Balance -5", ["Balance", "", "-5"]),
        ("Tax 5%", ["Tax", "", "5", "%"]),
        ("Total $5", ["Total", "$", "5"]),  # as React writes ${price}
        ("Total $5.50", ["Total", "$", "5", ".50"]),
        ("Widget $5", ["Widget", "", "$5", "", "3"]),  # a price and, in the next cell, how many
        ("Item 1", ["Item", "1", "3"]),  # a badge: found as it was before (#313)
        ("Dose 1", ["Dose", "1", ", 5 left"]),
        ("08:00, every day", ["Aspirin", "", "08:00\u200b", ", every day"]),
        ("Aspirin 20 mg", ["As\u00adpirin", "20\u00a0mg"]),
        ("As\u00adpirin 20 mg", ["Aspirin", "20 mg"]),
    ],
)
def test_pieces_that_say_the_name_fit_the_text_they_are_from(name: str, pieces: list[str]) -> None:
    spelled = _spelling(name, pieces)
    assert spelled is not None
    assert spelled.search("".join(pieces)), spelled.pattern


@pytest.mark.parametrize(
    ("name", "pieces"),
    [
        # What stands before or after the name in the page's own text, with no space: a button's label, an icon, a badge.
        ("Milk 2 litres", ["Delete", "", "Milk", "2 litres"]),
        ("Item 1", ["Item", "1", "", "2 new"]),
        ("1 left", ["2", "", "1 left"]),
        ("First message", ["A", "First", "message", "", "Pin"]),
        ("Coffee $5", ["Coffee", "$5", "2 left"]),  # a price, and in one line with it how many there are
        ("Car loan $500", ["Car loan", "$500", "12 months"]),
    ],
)
def test_an_item_that_is_still_there_is_never_missed_for_what_stands_beside_its_name(name: str, pieces: list[str]) -> None:
    """`hidden` passes on what is not found: a pattern that did not fit the item it was made from passed a delete that did nothing."""
    spelled = _spelling(name, pieces)
    assert spelled is not None
    assert spelled.search("".join(pieces)), spelled.pattern


def test_a_word_of_its_own_piece_is_a_whole_word() -> None:
    spelled = _spelling("First", ["A", "First", "Pin"])
    assert spelled is not None
    assert spelled.search("AFirstPin")


@pytest.mark.parametrize(
    ("name", "pieces", "other"),
    [
        ("Item 1", ["Item", "1", "Pin"], "Item10Pin"),
        ("Item 1", ["Item", "1"], "Item10"),
        ("A First message", ["A", "First message", "Pin"], "BETAFirst messagePin"),
        ("1 left", ["1", "left"], "11left"),
        ("08:00, every day", ["08:00", ", every day"], "108:00, every day"),
        ("Total $1", ["Total", "$1"], "Total$1,200"),
        ("1 left", ["A", "1 left"], "A11 left"),
    ],
)
def test_the_spelling_of_one_item_does_not_fit_another(name: str, pieces: list[str], other: str) -> None:
    """The spelling is looked for in every item. One that also fits another made the item's name "2 elements", and the step was refused."""
    spelled = _spelling(name, pieces)
    assert spelled is not None
    assert spelled.search("".join(pieces)), spelled.pattern
    assert not spelled.search(other), spelled.pattern


def test_the_spelling_still_fits_when_the_item_gets_another_button() -> None:
    spelled = _spelling("Item 1", ["Item", "1"])
    assert spelled is not None
    assert spelled.search("Item1Unpin")


MEDICINES = """<!doctype html>
<html><head><meta charset="utf-8"><title>Medicines</title><link rel="icon" href="data:,"></head>
<body>
  <ul id="all"></ul>
  <script>
    const row = (name, dose, time) => {
      const item = document.createElement("li");
      const line = document.createElement("p");
      const at = document.createElement("span");
      at.append(time);
      line.append(at, ", ", "every day", ", since ", "Dec 1, 2026");
      const called = document.createElement("p");
      const much = document.createElement("span");
      much.append(dose);
      called.append(name, " ", much);
      const stop = document.createElement("button");
      stop.append("Mark stopped");
      stop.addEventListener("click", () => { stop.textContent = "Resume"; });
      item.append(called, line, stop);
      document.getElementById("all").append(item);
    };
    row("Item", "10", "08:00");  // beside "Item 1": a name that fits both is refused as two elements
    row("Item", "1", "08:00");
    row("Atorvastatin", "20 mg", "18:00");
    row("Atorvastatin", "20 mg", "08:00");
  </script>
</body></html>
"""


@pytest.fixture(scope="module")
def medicines_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("medicines")
    (site / "index.html").write_text(MEDICINES, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


def button(name: str, inside: str) -> dict[str, Any]:
    return {"role": "button", "name": name, "within": entry(inside)}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("named", "beside"),
    [
        ("Atorvastatin 20 mg 08:00, every day", "Atorvastatin 20 mg 18:00, every day"),
        ("Item 1 08:00, every day", "Item 10 08:00, every day"),
    ],
)
async def test_a_step_presses_the_button_of_the_row_its_name_with_a_comma_says(
    runner: CheckRunner, medicines_url: str, named: str, beside: str
) -> None:
    result = await ran(
        runner,
        medicines_url,
        [{"action": "click", "target": button("Mark stopped", named)}],
        {"kind": "visible", "target": button("Resume", named)},
        {"kind": "visible", "target": button("Mark stopped", beside)},
    )
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_time_no_row_has_is_not_found_in_a_row_that_ends_like_it(runner: CheckRunner, medicines_url: str) -> None:
    gone = entry("Atorvastatin 20 mg 8:00, every day")
    result = await ran(runner, medicines_url, [], {"kind": "visible", "target": gone})
    assert not result.passed
    assert result.outcomes[0].actual.startswith("<no matching element>")


# -- pages where a wrong app would pass (#349, the review of the first version) ------------------------

WRONG = """<!doctype html>
<html><head><meta charset="utf-8"><title>Wrong</title><link rel="icon" href="data:,"></head>
<body>
  <table><tbody>
    <tr><td>Balance</td><td>-</td><td>5</td></tr>
    <tr><td>Widget</td><td>$5</td><td>3</td></tr>
  </tbody></table>
  <ul>
    <li><span>Total</span><span>$</span><span>5</span><span>0</span></li>
    <li><span>Paid</span><span>$</span><span>1</span><span>,200</span></li>
    <li><input type="submit" value="Remove"><strong>Milk</strong><span>2 litres</span></li>
    <li><b>A</b><style>.x { color: red }</style><strong>Eggs</strong><span>12 pieces</span></li>
    <li><x-icon></x-icon><strong>Bread</strong><span>1 loaf</span></li>
    <li><span>Coffee</span><span>$5</span><span>2 left</span></li>
    <li><strong>Ibuprofen</strong><span id="between"></span></li>
    <li><strong>Room</strong><span id="number"></span></li>
  </ul>
  <button>Clear</button>  <!-- does nothing: every item is still there -->
  <script>
    document.getElementById("between").append("08:00", "\u2013", document.createComment(""), "20:00", " ", "20", "mg");
    document.getElementById("number").append("1", "2");
    customElements.define("x-icon", class extends HTMLElement {
      connectedCallback() { this.attachShadow({ mode: "open" }).innerHTML = "<i>new</i>"; }
    });
  </script>
</body></html>
"""


@pytest.fixture(scope="module")
def wrong_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("wrong")
    (site / "index.html").write_text(WRONG, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("role", "name"),
    [("row", "Balance -5"), ("listitem", "Total $5"), ("listitem", "Paid $1"), ("listitem", "Room 1")],
    ids=["two cells are no number", "$50, a span for each digit", "$1,200, split at the comma", "12, in two text nodes"],
)
async def test_a_number_the_page_does_not_show_is_not_visible(runner: CheckRunner, wrong_url: str, role: str, name: str) -> None:
    result = await ran(runner, wrong_url, [], {"kind": "visible", "target": {"role": role, "name": name}})
    assert not result.passed, result.summary()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("role", "name"),
    [
        ("listitem", "Milk 2 litres"),
        ("listitem", "Eggs 12 pieces"),
        ("listitem", "Bread 1 loaf"),
        ("row", "Widget $5"),
        ("listitem", "Coffee $5"),
        ("listitem", "Ibuprofen 08:00\u201320:00 20mg"),
    ],
    ids=[
        "after the label of an input button", "after a style element", "after an icon's shadow root", "a price beside a number",
        "a price in one line with a number", "text nodes side by side",
    ],
)
async def test_an_item_that_stays_is_not_hidden(runner: CheckRunner, wrong_url: str, role: str, name: str) -> None:
    """The driver matches the text it reads, with the label of an `<input type=submit>` and what is in an open shadow root."""
    target = {"role": role, "name": name}
    clear = {"action": "click", "target": {"role": "button", "name": "Clear"}}
    result = await ran(runner, wrong_url, [clear], {"kind": "visible", "target": target}, {"kind": "hidden", "target": target})
    assert [o.passed for o in result.outcomes] == [True, False], result.summary()
