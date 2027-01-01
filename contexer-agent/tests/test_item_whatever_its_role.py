"""An item that a check names whatever its role: ``{"role": "item", "name": "Car loan", "under": "Saved loans"}`` (#437).

Seen live: a page has its loans as plain blocks, and the goal adds a "Record payment" button to each. All 11 drafted checks looked
inside ``listitem "Car loan"``, the coding agent built a right app with blocks, and none of the checks could run.

The apps here do that work right and wrong. A wrong one may be found out or left to a person, and never passes; a right one passes
with blocks and with a list. A first version took any card of the name when there was no list item, and was refused: a list that
has not loaded has none either, and "the button is gone" held for the wrong reason.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from contexer.contract import Contract
from contexer.verification.checks import Check, CheckResult, Locator
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer


def item(name: str = "Car loan", under: str = "Saved loans") -> dict[str, Any]:
    return {"role": "item", "name": name, "under": under}


RECORD = {"role": "button", "name": "Record payment"}
GO = {"action": "goto", "value": "index.html"}
OPEN = {"action": "click", "target": {**RECORD, "within": item()}}
SAVE = {"action": "click", "target": {"role": "button", "name": "Save payment"}}


def pays(amount: str = "8000", **within: Any) -> list[dict[str, Any]]:
    return [GO, OPEN, {"action": "fill", "target": {"label": "Payment amount", **within}, "value": amount}, SAVE]


PAID = {"kind": "count", "target": {"text": "Paid off"}, "within": item(), "min": 1}
NO_BUTTON = {"kind": "count", "target": RECORD, "within": item(), "max": 0}
HIDDEN = {"kind": "hidden", "target": {**RECORD, "within": item()}}


def check(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": list(expect)})


# -- the language ---------------------------------------------------------------------------------


def test_the_line_a_person_reads() -> None:
    made = check(pays(), PAID, NO_BUTTON, HIDDEN)
    assert made.steps[1].describe() == 'click button "Record payment" in the item "Car loan" under "Saved loans"'
    assert [e.describe() for e in made.expect] == [
        'at least 1 × text "Paid off" in the item "Car loan" under "Saved loans"',
        'at most 0 × button "Record payment" in the item "Car loan" under "Saved loans"',
        'button "Record payment" in the item "Car loan" under "Saved loans" is hidden or absent',
    ]


@pytest.mark.parametrize("scope", [{"role": "item"}, {"role": "item", "name": "Car loan"}, {"role": "item", "under": "Saved loans"}])
def test_an_item_has_a_name_and_a_heading(scope: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="takes its 'name' and 'under'|'under' takes the text of a heading"):
        Locator.model_validate(scope)


def test_an_item_is_no_target_itself() -> None:
    for part in ({"steps": [{"action": "click", "target": item()}], "expect": [{"kind": "no_errors"}]}, {"expect": [{"kind": "hidden", "target": item()}]}):
        with pytest.raises(ValidationError, match="it goes in the 'within' of the target"):
            Check.model_validate(part)


def test_the_role_is_part_of_what_is_approved() -> None:
    def contract(scope: dict[str, Any]) -> Contract:
        made = check([GO, {"action": "click", "target": {**RECORD, "within": scope}}], {"kind": "no_errors"})
        return Contract(id="c", goal="g", criteria=[AcceptanceCriterion(id="a", description="d", verification_method="interactive_test", check=made)])

    assert contract(item()).content_hash() != contract({**item(), "role": "listitem"}).content_hash()
    # Approved before there was an `item`: computed on the commit before this one.
    assert contract({**item(), "role": "listitem"}).content_hash() == LISTITEM_HASH


LISTITEM_HASH = "2f25ae43e9d94ca6b85488c3ba40dd6b1513221877b53efcb461511878d80543"


# -- the app ----------------------------------------------------------------------------------------

LOANS = '[{n:"Car loan",b:8000,r:"4.5",t:"Monthly payment $150"},{n:"Student loan",b:20000,r:"6",t:"Deferred or grace period"}]'


def app(
    shape: str = "div", *, loans: str = LOANS, save: str = "loan.b -= amount", paid: str = "loan.b <= 0", button: str = "loan.b > 0",
    draw: str = "", plain: bool = False, before: str = "", form: str = "in",
) -> str:  # fmt: skip
    """The page of the live run with the work done: ``save`` is what a payment does, ``paid`` and ``button`` when those show.

    ``shape``: "div", "ul" or "table". ``plain``: no text has a class of its own. ``draw`` runs before the list is drawn and may return.
    ``form``: where the form opens, "in" the row or "below" the list.
    """
    row, listed = {"div": ("div", "div"), "ul": ("li", "ul"), "table": ("tr", "table")}[shape]
    cell = ("<td>", "</td>") if shape == "table" else ("", "")
    name, small = ("", "") if plain else ("class=name", "class=small")
    return f"""<!doctype html><html><head><title>Profile</title></head><body><main><h3>Profile</h3>
<h4>Quick Add Loan</h4><p>Add student loans even if payments have not started yet.</p>
<input aria-label="Loan name"><input aria-label="Loan amount" type=number value=0><button>Add loan</button>
{before}<div><div><h5>Saved loans</h5><span>2 total</span></div><{listed} id=list></{listed}>{'<div id=below></div>' if form != "in" else ""}</div>
<button>Save profile</button></main><script>
const key = location.pathname;
let loans = JSON.parse(sessionStorage.getItem(key)) || {loans};
const keep = () => sessionStorage.setItem(key, JSON.stringify(loans));
let open = -1, error = "";
const list = document.getElementById("list");
const form = () => `<div class=form><div><label for=amount>Payment amount</label><input id=amount type=number placeholder="0.00"></div>`
  + (error ? `<p class=error>${{error}}</p>` : "") + `<div><button id=save>Save payment</button><button id=cancel>Cancel</button></div></div>`;
function draw() {{
  {draw}
  list.innerHTML = loans.map((loan, i) => `<{row} class=row>{cell[0]}<div class=top><div><p {name}>${{loan.n}}</p>`
    + `<p {small}>Balance $${{loan.b.toLocaleString("en-US")}} | Rate ${{loan.r}}%</p><p {small}>${{loan.t}}</p>`
    + ({paid} ? "<p class=ok>Paid off</p>" : "") + `</div><button aria-label="Delete ${{loan.n}}">x</button></div>`
    + (open === i && "{form}" === "in" ? form() : ({button}) ? `<button data-i=${{i}}>Record payment</button>` : "") + `{cell[1]}</{row}>`).join("");
  if ("{form}" !== "in") document.getElementById("below").innerHTML = open >= 0 ? form() : "";
  for (const b of document.querySelectorAll("[data-i]")) b.onclick = () => {{ open = +b.dataset.i; error = ""; draw(); }};
  const save = document.getElementById("save");
  if (!save) return;
  document.getElementById("cancel").onclick = () => {{ open = -1; draw(); }};
  save.onclick = () => {{
    const amount = Number(document.getElementById("amount").value), i = open;
    let loan = loans[i];
    if (!(amount > 0)) {{ error = "Enter an amount greater than 0."; return draw(); }}
    {save};
    keep(); open = -1; draw();
  }};
}}
draw();
</script></body></html>"""


async def replay(tmp_path: Path, html: str, made: Check) -> CheckResult:
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text(html, encoding="utf-8")
    runner = CheckRunner(action_timeout=1.5, expect_timeout=1.0, replay_failed=False)
    with StaticAppServer(site) as server:
        [result] = await runner.run(server.url, [("pays", made)])
    return result


def said(result: CheckResult) -> str:
    return f"{result.failed_step} {[(o.passed, o.description, o.actual) for o in result.outcomes]} doubt={result.in_doubt()!r}"


BALANCE = {"kind": "visible", "target": {"text": "Balance $0 | Rate 4.5%", "within": item()}}
LATE = 'if (!window.ready) { window.ready = 1; list.innerHTML = "<p>Loading...</p>"; setTimeout(draw, 300); return; }'
COUNTED = "document.querySelector('h5').textContent = `Saved loans (${loans.filter((loan) => loan.b > 0).length})`;"
CHECKS = {
    "right after the payment": check(pays(), PAID, NO_BUTTON, BALANCE),
    "after a reload": check([*pays(), GO], PAID, NO_BUTTON, BALANCE),
    "the field looked for in the item": check(pays(within=item()), PAID, HIDDEN),
    "the other loan is as it was": check(
        pays(),
        {"kind": "count", "target": RECORD, "within": item("Student loan"), "min": 1},
        {"kind": "count", "target": {"text": "Paid off"}, "within": item("Student loan"), "max": 0},
    ),
}
RIGHT = {
    "blocks": app(),
    "blocks with no class": app(plain=True),
    "a list": app("ul"),
    "a table": app("table"),
    "three loans": app(loans=LOANS.replace("]", ',{n:"Boat loan",b:300,r:"5",t:"Monthly payment $20"}]')),
    "the list comes late": app(draw=LATE),
    "the loan is the last of three": app(loans='[{n:"Boat loan",b:300,r:"5",t:"Monthly payment $20"},{n:"Student loan",b:20000,r:"6",t:"Deferred"},{n:"Car loan",b:8000,r:"4.5",t:"Monthly payment $150"}]').replace('<button aria-label="Delete ${loan.n}">x</button>', ""),
    "the heading counts the loans": app(draw=COUNTED),
    "a paid loan goes to the end": app(draw="loans.sort((a, b) => (a.b <= 0) - (b.b <= 0));"),
}


@pytest.mark.anyio
@pytest.mark.parametrize("which", CHECKS)
@pytest.mark.parametrize("name", RIGHT)
async def test_a_right_app_passes_whatever_its_rows_are(tmp_path: Path, name: str, which: str) -> None:
    result = await replay(tmp_path, RIGHT[name], CHECKS[which])
    if (name, which) == ("blocks with no class", "the other loan is as it was"):
        # All its lines are drawn alike, and "Deferred or grace period" could be the name of another thing: a person looks.
        assert not result.passed and result.in_doubt(), said(result)
    else:
        assert result.passed, said(result)


@pytest.mark.anyio
async def test_a_form_that_opens_below_the_list_is_used(tmp_path: Path) -> None:
    result = await replay(tmp_path, app(form="below"), CHECKS["right after the payment"])
    assert result.passed, said(result)


STAYS = "loan.b > 0 || true"
LOADS = 'if (sessionStorage.getItem(key)) { list.innerHTML = "<p>Loading...</p>"; return; }'
# Every one of these has what the check looks for somewhere, or nothing at all where it looks.
WRONG = {
    "the wrong loan is paid": app(save="loan = loans[1 - i]; loan.b = 0"),
    "the wrong loan is paid, in a list": app("ul", save="loan = loans[1 - i]; loan.b = 0"),
    "'Paid off' stands in the neighbour": app(paid="i === 1 && loans[0].b <= 0"),
    "the button is still there": app(button=STAYS),
    "the button is still there, in a list": app("ul", button=STAYS),
    "the button is still there, with no class on a text": app(plain=True, button=STAYS),
    "the button is still there, and the list comes late": app(draw=LATE, button=STAYS),
    "the row is gone": app(save="loans.splice(i, 1)"),
    "the row is gone, in a list": app("ul", save="loans.splice(i, 1)"),
    "all rows are gone": app(save="loans = []"),
    "the list does not load again": app(draw=LOADS),
    "the list does not load again, and was one": app("ul", draw=LOADS),
    "the list is empty": app(draw='if (sessionStorage.getItem(key)) { list.innerHTML = ""; return; }'),
    "it is there twice": app(save="loan.b = 0; loans.push({...loan, b: 8000})"),
    "it is there twice, in a list": app("ul", save="loan.b = 0; loans.push({...loan, b: 8000})"),
    "only the name is left of it": app(save="loan.b = 0; document.body.dataset.p = 1", draw='if (document.body.dataset.p || sessionStorage.getItem(key)) { list.innerHTML = "<p>Car loan</p><p>Paid off</p>"; return; }'),
    "nothing is kept": app(save="loan.b = 0; keep = () => {}".replace("keep = () => {}", "open = -1; return draw()")),
}
NO_BUTTON_LEFT = {"'Paid off' stands in the neighbour", "only the name is left of it"}  # so that it is gone is true
ONLY_SHOWN = {"nothing is kept"}  # right until the page is opened again


@pytest.mark.anyio
@pytest.mark.parametrize("name", WRONG)
async def test_a_wrong_app_never_passes(tmp_path: Path, name: str) -> None:
    for which, made in (
        ("the button is gone", check(pays(), NO_BUTTON, PAID)),
        ("only that", check(pays(), PAID) if name in NO_BUTTON_LEFT else check(pays(), NO_BUTTON)),
        ("hidden, after a reload", check([*pays(), GO], HIDDEN, PAID)),
    ):
        result = await replay(tmp_path, WRONG[name], made)
        if name in ONLY_SHOWN and "reload" not in which:
            continue
        assert not result.passed, f"{which}: {said(result)}"


@pytest.mark.anyio
async def test_what_plainly_is_the_apps_fault_is_repaired_and_what_is_not_told_is_left_to_a_person(tmp_path: Path) -> None:
    after = check(pays(), NO_BUTTON)
    for name, is_doubted in (
        ("the button is still there", False),
        ("the button is still there, in a list", False),
        ("the row is gone", False),
        ("the row is gone, in a list", False),
        ("the list does not load again", True),
        ("the list is empty", True),
        ("it is there twice", True),
    ):
        result = await replay(tmp_path, WRONG[name], after)
        assert bool(result.in_doubt()) is is_doubted, f"{name}: {said(result)}"
    # The feature is not there yet: that is the work, and no doubt.
    before = await replay(tmp_path, app(button="false"), after)
    assert not before.passed and "Record payment" in (before.failed_step or "") and not before.in_doubt(), said(before)


@pytest.mark.anyio
async def test_two_headings_of_that_text_are_no_answer(tmp_path: Path) -> None:
    for before in ("<h5>Saved loans</h5><p>None yet.</p>", "<h5>Saved loans</h5><div><div class=row><p>Car loan</p><button>Record payment</button></div></div>"):
        result = await replay(tmp_path, app(before=before), CHECKS["right after the payment"])
        assert not result.passed and result.in_doubt(), said(result)


SHOWN = {"kind": "visible", "target": {"text": "Paid off", "within": item()}}


def still(body: str) -> str:
    return f"<!doctype html><html><body><main>{body}</main></body></html>"


def block(name: str, more: str = "", button: str = "<button>Record payment</button>") -> str:
    return f"<div class=row><p class=name>{name}</p><p class=small>Balance $5</p>{more}{button}</div>"


NO_ANSWER = {
    "a card beside a list that is loading": still("<h5>Saved loans</h5><ul aria-busy=true></ul><div class=card><p>Car loan</p><a href=#>Read more</a></div>"),
    "the name is in another list item": still(f"<h5>Saved loans</h5><ul><li>Car loan payment due <b>Soon</b></li></ul><div>{block('Car loan')}{block('Student loan')}</div>"),
    "the name is a line of a list in the row": still("<h5>Saved loans</h5><div>" + "".join(f"<div class=row><ul><li>{n}</li><li>$5</li></ul><button>Record payment</button></div>" for n in ("Car loan", "Boat loan")) + "</div>"),
    "an item in an item": still("<h5>Saved loans</h5><ul>" + "".join(f"<li><article><p>{n}</p><p>$5</p></article><button>Record payment</button></li>" for n in ("Car loan", "Boat loan")) + "</ul>"),
    "once as a list item and once as a block": still(f"<h5>Saved loans</h5><ul><li><p>Car loan</p></li><li><p>Boat loan</p></li></ul><div>{block('Car loan')}{block('Student loan')}</div>"),
    "only a longer name": still("<h5>Saved loans</h5><ul><li>Car loan (closed) <i>x</i></li><li>Boat loan <i>x</i></li></ul>"),
    "a menu of the row at the end of the page": still(f"<h5>Saved loans</h5><div>{block('Car loan', button='<button>Edit</button>')}{block('Student loan', button='<button>Edit</button>')}</div><div><button>Record payment</button></div>"),
}


@pytest.mark.anyio
@pytest.mark.parametrize("name", NO_ANSWER)
async def test_a_button_is_not_gone_where_the_page_does_not_tell(tmp_path: Path, name: str) -> None:
    """Nothing here is pressed: what would pass is only that something is not in the item."""
    for gone in (NO_BUTTON, HIDDEN):
        result = await replay(tmp_path, NO_ANSWER[name], check([GO], gone, {"kind": "no_errors"}))
        assert not result.passed, said(result)


@pytest.mark.anyio
async def test_a_step_does_not_press_the_button_of_something_in_the_item(tmp_path: Path) -> None:
    html = still(
        "<h5>Saved loans</h5><div>" + "".join(
            f"<div class=row><p class=name>{n}</p><p class=small>$5</p><ul><li>May 1 <b>$1</b> <button onclick=\"document.title='no'\">Undo</button></li></ul><button>Edit</button></div>"
            for n in ("Car loan", "Boat loan")) + "</div>"
    )  # fmt: skip
    undo = {"action": "click", "target": {"role": "button", "name": "Undo", "within": item()}}
    result = await replay(tmp_path, html, check([GO, undo], {"kind": "title", "equals": "no"}))
    assert not result.passed and result.in_doubt(), said(result)


@pytest.mark.anyio
async def test_a_text_that_changes_in_the_item_is_compared_with_what_it_said(tmp_path: Path) -> None:
    changes = {"kind": "text", "target": {"text": "Balance", "within": item()}, "changed": True}
    assert (await replay(tmp_path, app(), check(pays("500"), changes))).passed
    wrong = await replay(tmp_path, app(save="loans[1].b -= amount"), check(pays("500"), changes))
    assert not wrong.passed, said(wrong)


# -- what an independent review found -------------------------------------------------------------------

MARK = {"role": "button", "name": "Mark paid"}


def with_slots(tag: str, mark: str) -> str:
    """Rows with a slot after each that "Details" fills. ``mark`` is what a press of "Mark paid" does."""
    row, slot, around = {
        "div": ("<div class=row><p class=name>${n}</p><p>Balance $5</p><button data-i=${i}>Details</button></div>", "<div class=collapse></div>", "div"),
        "tr": ("<tr class=row><td>${n}</td><td>$5</td><td><button data-i=${i}>Details</button></td></tr>", "<tr><td colspan=3 class=collapse></td></tr>", "table"),
    }[tag]
    return still(f"<h5>Saved loans</h5><{around} id=list></{around}>") + f"""<script>
const list = document.getElementById("list");
list.innerHTML = ["Car loan", "Student loan"].map((n, i) => `{row}{slot}`).join("");
list.onclick = (event) => {{
  const slot = document.querySelectorAll(".collapse")[event.target.dataset.i];
  if (slot) slot.innerHTML = "<p>Rate 4%</p><button>Mark paid</button>";
  if (event.target.textContent === "Mark paid") {{ const slot = event.target.parentElement, row = document.querySelector(".row"); {mark} }}
}};
</script>"""


@pytest.mark.anyio
@pytest.mark.parametrize("tag", ["div", "tr"])
async def test_a_button_in_a_slot_after_the_row_is_not_gone(tmp_path: Path, tag: str) -> None:
    steps = [GO, {"action": "click", "target": {"role": "button", "name": "Details", "within": item()}}, {"action": "click", "target": MARK}]
    for gone in ({"kind": "count", "target": MARK, "within": item(), "max": 0}, {"kind": "hidden", "target": {**MARK, "within": item()}}):
        wrong = await replay(tmp_path, with_slots(tag, 'slot.firstElementChild.textContent = "Paid";'), check(steps, gone))
        assert not wrong.passed and not wrong.failed_step and wrong.in_doubt(), said(wrong)
        right = await replay(tmp_path, with_slots(tag, 'slot.innerHTML = "";'), check(steps, gone))
        assert right.passed, said(right)


def hidden_rows(shape: str, button: str, main: str = "", name: str = "") -> str:
    row, around = {"div": ("div", "div"), "ul": ("li", "ul"), "table": ("tr", "table")}[shape]
    cell = ("<td>", "</td>") if shape == "table" else ("", "")
    made = "".join(
        f"<{row} class=row>{cell[0]}<p {name}>{n}</p><p class=small>Balance $5</p><button>Edit</button>{b}{cell[1]}</{row}>"
        for n, b in (("Car loan", button), ("Student loan", "<button>Record payment</button>"))
    )
    dialog = "<div role=dialog aria-modal=true aria-label=Payment style='position: fixed; bottom: 0'><p>Payment failed</p><button>Close</button></div>"
    return f"<!doctype html><html><body><main {main}><h5>Saved loans</h5><{around}>{made}</{around}></main>{dialog}</body></html>"


@pytest.mark.anyio
@pytest.mark.parametrize("main", ["aria-hidden=true", "inert"])
@pytest.mark.parametrize("shape", ["div", "ul", "table"])
async def test_what_roles_do_not_see_behind_an_open_dialog_is_not_gone(tmp_path: Path, shape: str, main: str) -> None:
    """A library hides the page from screen readers while its dialog is open, and a person still sees the button behind it."""
    for gone in (NO_BUTTON, HIDDEN):
        wrong = await replay(tmp_path, hidden_rows(shape, "<button>Record payment</button>", main, "class=name"), check([GO], gone))
        assert not wrong.passed, said(wrong)
        assert wrong.in_doubt() or main == "inert", said(wrong)  # the driver may find what is inert: then it plainly is there
        right = await replay(tmp_path, hidden_rows(shape, "<p class=ok>Paid off</p>", main, "class=name"), check([GO], gone))
        assert right.passed or right.in_doubt(), said(right)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["text", "number", "search"])
async def test_a_field_of_any_kind_behind_an_open_dialog_is_not_gone(tmp_path: Path, kind: str) -> None:
    """A number field stands in for the text box a check names (#619), and is no less there than one."""
    field = {"role": "textbox", "name": "Payment amount"}
    for gone in ({"kind": "count", "target": field, "within": item(), "max": 0}, {"kind": "hidden", "target": {**field, "within": item()}}):
        wrong = await replay(tmp_path, hidden_rows("div", f"<input type={kind} aria-label='Payment amount'>", "aria-hidden=true", "class=name"), check([GO], gone))
        assert not wrong.passed and wrong.in_doubt(), said(wrong)


@pytest.mark.anyio
async def test_a_row_that_is_not_told_is_left_to_a_person_whatever_its_heading_counts_now(tmp_path: Path) -> None:
    rows = "<div>" + "".join(block(name) for name in ("Car loan", "Car loan", "Student loan")) + "</div>"
    for under in ("Saved loans", "Saved loans (2)", "Saved loans (3)"):
        result = await replay(tmp_path, still(f"<h5>Saved loans (3)</h5>{rows}"), check([GO], {**HIDDEN, "target": {**RECORD, "within": item(under=under)}}))
        assert not result.passed and result.in_doubt(), said(result)


@pytest.mark.anyio
@pytest.mark.parametrize("shape", ["div", "ul", "table"])
async def test_a_button_that_only_roles_do_not_see_is_not_gone(tmp_path: Path, shape: str) -> None:
    for gone in (NO_BUTTON, HIDDEN):
        result = await replay(tmp_path, hidden_rows(shape, "<button aria-hidden=true>Record payment</button>", "", "class=name"), check([GO], gone))
        assert not result.passed and result.in_doubt(), said(result)
        unseen = await replay(tmp_path, hidden_rows(shape, "<button aria-hidden=true style='display: none'>Record payment</button>", "", "class=name"), check([GO], gone))
        assert unseen.passed, said(unseen)


@pytest.mark.anyio
async def test_the_goals_of_the_other_side_are_not_those_of_the_item(tmp_path: Path) -> None:
    def sides(*goals: int) -> str:
        pairs = (("Lions", goals[0], "Tigers", goals[1]), ("Bears", 2, "Wolves", 3))
        return still("<h5>Fixtures</h5><div>" + "".join(f"<div class=row><p>{a}</p><p>{x} goals</p><p>{b}</p><p>{y} goals</p><button>Goal for {a}</button></div>" for a, x, b, y in pairs) + "</div>")

    one = {"kind": "visible", "target": {"text": "1 goals", "within": item("Lions", "Fixtures")}}
    result = await replay(tmp_path, sides(0, 1), check([GO], one))
    assert not result.passed, said(result)


@pytest.mark.anyio
async def test_the_count_in_the_heading_that_a_check_names_may_be_another_one_now(tmp_path: Path) -> None:
    scope = item(under="Saved loans (2)")
    steps = [GO, {**OPEN, "target": {**RECORD, "within": scope}}, *pays()[2:]]
    gone = {**NO_BUTTON, "within": scope}
    right = await replay(tmp_path, app(draw=COUNTED), check(steps, gone))
    assert right.passed, said(right)
    wrong = await replay(tmp_path, app(draw=COUNTED, button=STAYS), check(steps, gone))
    assert not wrong.passed, said(wrong)


MANY = "[" + ",".join(f'{{n:"{n}",b:{b},r:"4.5",t:"Monthly payment $150"}}' for n, b in [("Car loan", 8000), *((f"Loan {i} x", 900 + i) for i in range(79))]) + "]"


@pytest.mark.anyio
@pytest.mark.parametrize("shape", ["div", "ul"])
async def test_a_long_list_is_told_too(tmp_path: Path, shape: str) -> None:
    for gone in (NO_BUTTON, HIDDEN):
        right = await replay(tmp_path, app(shape, loans=MANY), check(pays(), gone, PAID))
        assert right.passed, said(right)
        wrong = await replay(tmp_path, app(shape, loans=MANY, button=STAYS), check(pays(), gone, PAID))
        assert not wrong.passed and not wrong.in_doubt(), said(wrong)
