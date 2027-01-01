"""``textbox "Payment amount"`` and the ``<input type="number">`` that was built: a browser calls it a spinbutton (#619).

Seen live: a right app failed 8 of 10 checks for that word, and the repair changed its number field to a text field.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.drafted import mended
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

AMOUNT = {"role": "textbox", "name": "Payment amount"}
NUMBER = "<label>Payment amount <input type=number step=any oninput='said.textContent = \"typed \" + this.value'></label>"
SEARCH = NUMBER.replace("type=number step=any", "type=search")
TEXT = NUMBER.replace("type=number step=any", "type=text")
SLIDER = NUMBER.replace("type=number step=any", "type=range")
CHOICE = "<label>Payment amount <select><option>100</option></select></label>"


@pytest.fixture
def served(tmp_path: Path) -> Callable[[str], Path]:
    def write(body: str) -> Path:
        site = tmp_path / str(len(list(tmp_path.iterdir())))
        site.mkdir()
        page = f"<!doctype html><title>Pay</title><link rel=icon href=data:,><main>{body}<p id=said></p></main>"
        (site / "index.html").write_text(page, encoding="utf-8")
        return site

    return write


async def _passes(site: Path, *expect: dict[str, Any], fill: str = "", target: dict[str, Any] = AMOUNT) -> bool:
    steps = [{"action": "goto", "value": "/"}, *([{"action": "fill", "target": target, "value": fill}] if fill else [])]
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.7, replay_failed=False)
    with StaticAppServer(site) as server:
        [result] = await runner.run(server.url, [("c", Check.model_validate({"steps": steps, "expect": list(expect)}))])
    return result.passed


def _is(kind: str, target: dict[str, Any] = AMOUNT, **more: Any) -> dict[str, Any]:
    return {"kind": kind, "target": target, **more}


@pytest.mark.anyio
@pytest.mark.parametrize("field", [NUMBER, SEARCH, TEXT], ids=["number", "search", "text"])
async def test_a_text_box_is_any_field_one_types_into(served: Callable[[str], Path], field: str) -> None:
    site = served(field)
    typed = {"kind": "visible", "target": {"text": "typed 100.5"}}
    assert await _passes(site, typed, _is("visible"), _is("value", equals="100.5"), _is("count", min=1, max=1), fill="100.5")
    # It is there, so it is not gone.
    assert not await _passes(site, _is("hidden"))
    assert not await _passes(site, _is("count", max=0))


@pytest.mark.anyio
@pytest.mark.parametrize("field", [SLIDER, CHOICE, NUMBER.replace("Payment amount", "Monthly amount"), ""], ids=["slider", "choice", "another name", "none"])
async def test_what_is_no_such_field_is_not_found(served: Callable[[str], Path], field: str) -> None:
    site = served(field)
    assert not await _passes(site, _is("visible"))
    assert await _passes(site, _is("hidden"))


@pytest.mark.anyio
async def test_a_field_for_text_of_that_name_is_the_one_that_is_meant(served: Callable[[str], Path]) -> None:
    site = served(NUMBER.replace("typed", "number") + TEXT)
    assert await _passes(site, {"kind": "visible", "target": {"text": "typed 7"}}, fill="7")


@pytest.mark.anyio
async def test_other_words_mean_what_they_did(served: Callable[[str], Path]) -> None:
    site = served(NUMBER)
    assert not await _passes(site, _is("visible", {"role": "textbox"}))  # no name: fields of that kind are counted
    assert not await _passes(site, _is("visible", {"role": "searchbox", "name": "Payment amount"}))
    assert not await _passes(served(TEXT), _is("visible", {"role": "spinbutton", "name": "Payment amount"}))  # a person approved that


SPIN = {"role": "spinbutton", "name": "Payment amount"}
DRAFT = {"steps": [{"action": "goto", "value": "/"}, {"action": "fill", "target": SPIN, "value": "5"}], "expect": [_is("visible", SPIN)]}


def _drafted(goal: str, seen: str | None) -> Check:
    [[(_id, _description, check)]] = mended(goal, [("pays", "Pays.", Check.model_validate(DRAFT))], seen)
    return check


@pytest.mark.parametrize("seen", [None, '- main:\n  - spinbutton "Monthly amount"\n  - textbox "Payment amount"'])
def test_a_draft_does_not_say_which_kind_of_field_is_to_be_built(seen: str | None) -> None:
    check = _drafted('A "Payment amount" field takes the amount.', seen)
    assert [step.target.role for step in check.steps if step.target] == ["textbox"]
    assert [e.target.role for e in check.expect if e.target] == ["textbox"]


@pytest.mark.parametrize(
    ("goal", "seen"),
    [
        ('"Payment amount" is a number field.', None),
        ('"Payment amount" is a numeric input.', None),
        ('A "Payment amount" field takes the amount.', '- main:\n  - spinbutton "Payment amount": "3"'),
    ],
    ids=["asked for", "asked for otherwise", "on the page"],
)
def test_a_number_field_that_is_known_stays_one(goal: str, seen: str | None) -> None:
    assert _drafted(goal, seen) == Check.model_validate(DRAFT)


def _field(kind: str, name: str, value: str = "") -> str:
    return f"<p><label>{name} <input type={kind} value='{value}'></label></p>"


TITLE = {"role": "textbox", "name": "Title"}


@pytest.mark.anyio
async def test_beside_a_field_for_text_nothing_is_read_or_counted_otherwise(served: Callable[[str], Path]) -> None:
    """What was approved before #619 keeps its verdict: steps and expectations mean the same field."""
    both = served(_field("number", "Payment amount") + _field("text", "Payment amount"))
    assert await _passes(both, _is("value", equals="5"), _is("count", min=1, max=1), fill="5")
    holds = served(_field("number", "Payment amount", "5") + _field("text", "Payment amount"))
    assert not await _passes(holds, _is("value", equals="5"))
    row = served(f"<ul><li>Car loan {_field('number', 'Payment amount')}{_field('text', 'Payment amount')}</li></ul>")
    inside = {**AMOUNT, "within": {"role": "listitem", "name": "Car loan"}}
    assert await _passes(row, _is("value", inside, equals="5"), fill="5", target=inside)
    alone = served(f"<ul><li>Car loan {_field('number', 'Payment amount')}</li></ul>{_field('text', 'Payment amount')}")
    assert await _passes(alone, _is("value", inside, equals="5"), fill="5", target=inside)


@pytest.mark.anyio
@pytest.mark.parametrize("other", [_field("search", "Search by title"), _field("number", "Max title length")], ids=["search", "number"])
async def test_a_field_with_a_longer_name_is_another_one(served: Callable[[str], Path], other: str) -> None:
    site = served(other)
    assert await _passes(site, _is("hidden", TITLE), _is("count", TITLE, max=0))
    assert not await _passes(site, _is("visible", TITLE))
    beside = served(other + _field("text", "Title of the book"))
    assert await _passes(beside, _is("value", {"role": "textbox", "name": "Title of the book"}, equals="Emma"), fill="Emma", target=TITLE)


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["Payment amount (USD)", "Payment amount ($)", "Payment amount *", "Payment amount:"])
async def test_a_unit_or_a_mark_after_the_name_is_no_other_name(served: Callable[[str], Path], name: str) -> None:
    site = served(_field("number", name))
    assert await _passes(site, _is("value", equals="5"), fill="5")
    assert not await _passes(site, _is("hidden"))


@pytest.mark.parametrize("goal", ["Add a phone number field and an Amount field.", "A card number input and the amount.", "A house number box.", "The checkout stepper stays."])
def test_a_number_that_is_no_amount_asks_for_no_number_field(goal: str) -> None:
    assert [step.target.role for step in _drafted(goal, None).steps if step.target] == ["textbox"]
