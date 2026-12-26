"""The row a check means, "the row named X under the heading Y", is found on real shapes of pages or not told (#350, #351).

What matters is what is told and false: a neighbour's value read as the row's would prove a change that never
happened. So the pages carry the truth, every text and control of each is asked for, and nothing wrong may be told.
"""

from __future__ import annotations

import collections
import fnmatch
import random
import tomllib
from collections.abc import AsyncIterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from contexer.browser.launch import chromium
from contexer.verification import rows
from contexer.verification.checks import Check
from contexer.verification.rows import RowName, holds, inventory, resolve
from contexer.verification.runner import CheckRunner
from tests.row_attacks import ATTACKS, KNOWN
from tests.row_attacks import CAR as CAR_ROW
from tests.row_pages import ASK_ALL, CHANGE, CHANGES, GIVES, INSTEAD, OUTLINES, PUT, SHAPES, RandomPage, Shape, gives
from tests.row_steps import STEPS, THREE

pytestmark = pytest.mark.anyio
PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def page() -> AsyncIterator[Any]:
    async with chromium() as browser:
        yield await browser.new_page()


async def show(page: Any, body: str) -> None:
    await page.goto("about:blank")  # a page of its own: nothing the one before left behind
    await page.set_content(f"<!doctype html><html><body>{body}</body></html>")


async def ask_all(page: Any, asks: list[tuple[str, ...]]) -> list[dict[str, Any]]:
    return await page.evaluate(ASK_ALL, [rows.script(), [list(ask) for ask in asks]])


async def ask_shape(page: Any, shape: Shape) -> dict[str, dict[str, Any]]:
    """What is told of each name of the shape, after what the steps do to the page.

    A check asks for its rows before each step and after it, and says what it was told the last time it found them.
    """
    await show(page, shape.html)
    names = [*shape.names, *shape.gone, *shape.doubted]
    asks: list[tuple[str, ...]] = [(name, shape.under, "") for name in names]
    told = await ask_all(page, asks)
    for act in [shape.act] if isinstance(shape.act, str) else shape.act:
        if act:
            await page.evaluate(f"(() => {{ {act} }})()")
            asks = [(ask[0], shape.under, answer["seen"] or ask[-1]) for ask, answer in zip(asks, told)]
            told = await ask_all(page, asks)
    return dict(zip(names, told))


async def test_a_page_with_one_reading_is_answered(page: Any) -> None:
    less = []
    for shape in [shape for shape in SHAPES + ATTACKS + STEPS if shape.gives]:
        told = await ask_shape(page, shape)
        less += [f"{shape.what}: {n}: {told[n]}" for n in shape.names if GIVES.index(gives(told[n])) < GIVES.index(shape.gives)]
        less += [f"{shape.what}: {n} is not there: {told[n]}" for n in shape.gone if told[n]["state"] != "missing"]
    assert not less, "\n".join(less)


async def told_of(page: Any, shapes: list[Shape]) -> dict[str, tuple[str, dict[str, Any]]]:
    """Each row by the page and its name: how much of the truth its answer holds, and the answer."""
    told = {}
    for shape in shapes:
        there = dict.fromkeys(shape.names, True) | dict.fromkeys(shape.gone, False) | dict.fromkeys(shape.doubted)
        told |= {f"{shape.what}: {name}": (gives(answer, there[name]), answer) for name, answer in (await ask_shape(page, shape)).items()}
    return told


async def test_nothing_false_is_told(page: Any) -> None:
    """The number that counts: a row whose told answer is false is worse than one that is refused.

    Over every shape, every page that once fooled the rule, what steps do to a list, and random pages with seeds the
    rule was not changed for: as they are, after a step, and with one row in another state.
    What is refused or told in part is printed (`pytest -s`) and may not become an assertion: a refusal turned into a
    guess would make that number better and the checks worse.
    """
    told = await told_of(page, SHAPES + ATTACKS + STEPS)
    for seed in range(90_000, 90_040):
        made = RandomPage(seed)
        await show(page, made.html)
        first = dict(zip(made.asks, await ask_all(page, made.asks)))
        told |= {f"seed {seed}: {ask}": (gives(answer), answer) for ask, answer in first.items()}
        choose = random.Random(seed)
        ask, instead, change = choose.choice(made.asks), choose.choice(INSTEAD), choose.choice(CHANGES)
        there = dict.fromkeys(CHANGES, True) | {"delete": False, "next page": None}
        for step in (change, "next page") if first[ask]["state"] == "one" else ():  # else no check on it is approved
            await page.evaluate(CHANGE, [list(ask), step])
            [answer] = await ask_all(page, [(*ask, first[ask]["seen"])])
            told[f"seed {seed}: {ask} after {step}"] = (gives(answer, there[step]), answer)
            await show(page, made.html)
        await page.evaluate(PUT, [list(ask), instead])
        [answer] = await ask_all(page, [ask])
        told[f"seed {seed}: {ask} as {instead}"] = (gives(answer), answer)
    false = {row: answer for row, (given, answer) in told.items() if given == "false"}
    taken = {row: answer["taken"] for row, answer in false.items() if answer["taken"]}
    counts = dict(collections.Counter(given for given, _ in told.values()))
    print(f"\n{len(told)} rows: {len(false)} told falsely, {len(taken)} given another row's text or control; {counts}")
    assert not taken, taken
    assert not false, false


async def test_what_is_told_falsely_is_known_by_name(page: Any) -> None:
    told = await told_of(page, KNOWN)
    taken = [row for row, (_, answer) in told.items() if answer["taken"]]
    print(f"\nknown to be told falsely: {len(told)} rows, {len(taken)} of them given another row's text or control: {taken}")
    assert not {row: answer for row, (given, answer) in told.items() if given != "false"}, "no longer false: move it to the other pages"


# -- what was told before ----------------------------------------------------------------------------------

CAR = RowName("Car loan", "Saved loans")
DELETE = "document.querySelector('.row').remove()"


async def test_a_row_is_asked_again_with_what_was_told_of_it(page: Any) -> None:
    """The button behind the list could bring more rows. That the others are still there tells that the row is gone."""
    await show(page, THREE)
    found = await resolve(page, CAR)
    await page.evaluate(DELETE)
    assert (await resolve(page, CAR)).state == "untold"
    again = await resolve(page, CAR.after(found))
    assert again.state == "missing"
    assert CAR.after(found).after(again) == CAR.after(found), "an answer that finds no row takes nothing away"


async def test_what_was_told_outlives_a_reload(page: Any) -> None:
    """An app that takes the row away and does not save it: only a reload shows that."""
    await show(page, THREE)
    car = CAR.after(await resolve(page, CAR))
    await show(page, THREE.replace(CAR_ROW, ""))
    assert (await resolve(page, car)).state == "missing"
    await show(page, THREE)
    assert (await resolve(page, car)).state == "one"


async def test_a_step_acts_in_the_form_that_stands_where_the_row_stood(page: Any) -> None:
    await show(page, THREE)
    car = CAR.after(await resolve(page, CAR))
    await page.evaluate("document.querySelector('.row').innerHTML = '<label>Balance <input value=8000></label><button>Save</button>'")
    assert await page.locator(CAR.selector()).count() == 0
    car = car.after(await resolve(page, car))
    await page.locator(car.selector()).get_by_label("Balance").fill("700", timeout=2_000)
    assert (await holds(car, page.get_by_label("Balance"))).says == "yes", "still its form, with a new value in it"


# -- one item in two lists -------------------------------------------------------------------------------

NOW, DAY, NAME = "Current medicines", "Today's medicines", "Atorvastatin 20 mg"
H = f"<h2>{NOW}</h2>"


def med(mark: str, name: str = NAME) -> str:
    return f"<li><span>{name}</span> <b id={mark}>x</b> <button>Stop</button></li>"


HERE, OTHER, THIRD = med("here"), med("other", "Bisoprolol 5 mg"), med("third", "Metformin 500 mg")
DOSES = f"<section><div><h2>{DAY}</h2><p>Tuesday</p></div><ul>{med('dose')}</ul></section>"
CURRENT = f"<section><div>{H}<label><input type=checkbox> Show stopped</label></div><ul>{HERE}{OTHER}</ul></section>"
TITLED = "<section>" + H + "<table>{}<tr><td>" + NAME + "</td><td><b id=here>x</b></td></tr></table></section>"

# (the page, the heading asked for, what is said, the mark that is then in the row)
HEADED: dict[str, tuple[str, str, str, str]] = {
    "the page of the issue": (DOSES + CURRENT, NOW, "one", "here"),
    "its other list": (DOSES + CURRENT, DAY, "one", "dose"),
    "lists and headings side by side": (f"<div><h2>{DAY}</h2><ul>{med('dose')}</ul>{H}<ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a heading by its role": (f"<div><div role=heading aria-level=2>{NOW}</div><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a heading in two pieces": (f"<div><h2><b>Current</b><i>medicines</i></h2><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a card that is an article": (f"<article><h2>{DAY}</h2><ul>{med('dose')}</ul></article><article>{H}<ul>{HERE}</ul></article>", NOW, "one", "here"),
    "items with headings of their own": (f"{H}<ul><li><h3>Bisoprolol 5 mg</h3><i>x</i></li><li><h3>{NAME}</h3><b id=here>x</b></li></ul>", NOW, "one", "here"),
    "a description in the heading's block": (f"<div><div>{H}<p>What you take now</p></div><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a description below the heading": (f"<div>{H}<p>These are what you take now.</p><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a status between them": (f"<div>{H}<p role=status>Saved</p><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a longer name beside it": (f"<section>{H}<ul>{HERE}{med('xr', NAME + ' XR')}</ul></section>", NOW, "one", "here"),
    "a no-break space in the heading": (f"<section><h2>Current&nbsp;medicines</h2><ul>{HERE}</ul></section>", NOW, "one", "here"),
    "a level skipped, asked under the nearer heading": (f"<section>{H}<h4>As needed</h4><ul>{HERE}</ul></section>", "As needed", "one", "here"),
    "a count behind the heading": (f"<div><h2>{NOW} (2)</h2><ul>{HERE}</ul></div>", NOW, "one", "here"),
    "a header row": (TITLED.format("<tr><th>Name</th><th>Dose</th></tr>"), NOW, "one", "here"),
    # The page says that there is no such row.
    "the item in the other list only": (f"{DOSES}<section>{H}<ul>{OTHER}{THIRD}</ul></section>", NOW, "missing", ""),
    "the same, and 'Show stopped' in the heading's line may bring more": (DOSES + CURRENT.replace(HERE, THIRD), NOW, "untold", ""),
    "the same on one flat page": (f"<main><h2>{DAY}</h2><ul>{med('dose')}</ul>{H}<ul>{OTHER}{THIRD}</ul></main>", NOW, "missing", ""),
    "a title that is no heading": (f"<section><div>{NOW}</div><ul>{HERE}</ul></section>", NOW, "untold", ""),
    "a heading in a hidden part": (f"<div hidden>{CURRENT}</div>{DOSES}", NOW, "untold", ""),
    "a heading in a closed part": (f"<details><summary>More</summary>{CURRENT}</details>{DOSES}", NOW, "untold", ""),
    "the item hidden under a heading in sight": (f"<section>{H}<ul hidden>{HERE}</ul></section>{DOSES}", NOW, "untold", ""),
    "another item here that mentions it": (DOSES + f"<section>{H}<ul>{med('y', 'Bisoprolol 5 mg, not with ' + NAME)}</ul></section>", NOW, "untold", ""),
    "the heading below the list": (f"<div><ul>{HERE}</ul>{H}</div>", NOW, "untold", ""),
    # The page does not tell.
    "two headings of the same text": (CURRENT + CURRENT.replace("here", "again"), NOW, "several", ""),
    "two of the item under the heading": (f"<section>{H}<ul>{HERE}{med('twice')}</ul></section>", NOW, "several", ""),
    "the heading inside the row": (f"<ul><li>{H}{NAME} <b id=here>x</b><button>Stop</button></li></ul>", NOW, "untold", ""),
    "a heading level skipped": (f"<section>{H}<h4>As needed</h4><ul>{HERE}</ul></section>", NOW, "untold", ""),
    "a hidden heading between": (f"<section>{H}<h4 hidden>As needed</h4><ul>{HERE}</ul></section>", NOW, "untold", ""),
    "a longer heading": (f"<div><h2>{NOW} (stopped)</h2><ul>{HERE}</ul></div>", NOW, "untold", ""),
    "a heading that goes on with a number": (f"<div><h2>{NOW} 2019 to 2024</h2><ul>{HERE}</ul></div>", NOW, "untold", ""),
    "the list not drawn, the next titled in a div": (f"<div><div>{H}<p>None</p></div><div><div>Stopped</div><ul>{HERE}</ul></div></div>", NOW, "untold", ""),
    "side by side, the next title no heading": (f"<div>{H}<ul>{OTHER}</ul><div>Stopped</div><ul>{HERE}</ul></div>", NOW, "untold", ""),
    "the next title a button": (f"<div>{H}<ul>{OTHER}</ul><button>Stopped</button><ul>{HERE}</ul></div>", NOW, "untold", ""),
    "both lists in one live region": (f"<main aria-live=polite><div>{H}<p>None</p></div><div><div>Stopped</div><ul>{HERE}</ul></div></main>", NOW, "untold", ""),
    "a row of headings over two columns": (f"<div><div><h2>{DAY}</h2>{H}</div><div><ul>{HERE}</ul><ul>{OTHER}</ul></div></div>", NOW, "untold", ""),
    "a title row": (TITLED.format("<tr><th colspan=2>Stopped</th></tr>"), NOW, "untold", ""),
    "a title row in a body of its own": (TITLED.format("<tbody><tr><td colspan=2>Stopped</td></tr></tbody>"), NOW, "untold", ""),
}


async def test_the_row_told_is_the_one_under_the_heading(page: Any) -> None:
    wrong = []
    for what, (body, under, said, mark) in HEADED.items():
        await show(page, body)
        found = await resolve(page, RowName(NAME, under))
        marks = [m for m in ("here", "other", "dose", "xr", "y", "twice", "again") if await page.locator(f"#{m}").count()]
        inside = [m for m in marks if (await holds(RowName(NAME, under), page.locator(f"#{m}").first)).says == "yes"]
        if found.state != said or inside != [mark] * bool(mark):
            wrong.append(f"{what}: {found}, with {inside} in it")
    assert not wrong, "\n".join(wrong)


async def test_an_item_inside_an_item_is_not_told_to_be_the_outer_one_s(page: Any) -> None:
    await show(page, f"<section>{H}<ul><li>{NAME}<ul><li>Note <b id=x>x</b><button>Stop</button></li></ul></li></ul></section>")
    assert (await holds(RowName(NAME, NOW), page.locator("#x"))).says == "untold"


# -- the Python side -------------------------------------------------------------------------------------

LOANS = "<h2>Saved loans</h2><div>" + "".join(f"<div><div><p>{n}</p><p>${a}</p></div><button>Edit</button></div>" for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>"


async def test_a_step_acts_in_the_row_through_playwright_s_own_locators(page: Any) -> None:
    await show(page, LOANS + "<button>Edit</button>")
    row = page.locator(RowName("Boat loan", "Saved loans").selector())
    await row.get_by_role("button", name="Edit").evaluate("(el) => { el.textContent = 'Editing'; }")
    assert await page.locator("button").all_inner_texts() == ["Edit", "Editing", "Edit"]
    assert await page.locator(RowName("Boat", "Saved loans").selector()).count() == 0


async def test_the_reason_is_a_line_a_person_can_act_on(page: Any) -> None:
    await show(page, LOANS)
    assert await resolve(page, RowName("Boat loan", "Loans")) == rows.Resolved("untold", 'no heading says only "Loans", and one says "Saved loans"')
    van = RowName("Van loan", "Saved loans")
    assert await resolve(page, van) == rows.Resolved("missing", 'no row is called "Van loan"')
    assert await holds(van, page.locator("button").first) == rows.Held("untold", 'no row is called "Van loan"')


FIRST = '"Monstera 40 cm Water" under "Plants"'
SECOND = '"Monstera 40 cm 08:00" under "Due today"'


@pytest.mark.parametrize("tag", ["li", "div"])
@pytest.mark.parametrize("others", [True, False])
async def test_an_item_in_two_lists_that_spell_it_differently_is_refused_and_both_are_named(page: Any, tag: str, others: bool) -> None:
    """The text of the second row reads "Monstera 40 cm08:00", and a search for whole words finds only the first."""
    plants = "".join(f"<{tag}>{n} <button>Water</button></{tag}>" for n in ("Monstera 40 cm", "Ficus 20 cm")[: 1 + others])
    due = "".join(f"<{tag}><span>{n}</span><span>08:00</span></{tag}>" for n in ("Monstera 40 cm", "Basil 10 cm")[: 1 + others])
    listed = "ul" if tag == "li" else "div"
    await show(page, f"<h2>Plants</h2><{listed}>{plants}</{listed}><h2>Due today</h2><{listed} id=due>{due}</{listed}>")
    monstera = RowName("Monstera 40 cm")
    for act in ("0", "document.querySelector('#due').hidden = true", "document.querySelector('#due').remove()"):
        await page.evaluate(act)
        found, is_lone_block = await resolve(page, monstera), tag == "div" and not others
        if act == "0":
            assert found.state in ("several", "untold") and FIRST in found.why and SECOND in found.why, found
        elif not is_lone_block:  # a plain block with nothing like it beside it is a row only right below its heading
            assert found.state == "one", found
        assert await page.locator(RowName("Monstera 40 cm", "Plants").selector()).inner_text() == "Monstera 40 cm Water"


async def test_a_name_is_text_and_never_a_selector(page: Any) -> None:
    for name in ('6" pipe >> css=button', "back\\slash \\\" >> x", "it's `5` + {}", "Größe 牛乳 ☕"):
        await page.goto("about:blank")
        await page.evaluate("(names) => { document.body.innerHTML = '<ul></ul>'; for (const n of names) { const li = document.createElement('li'); li.append(n); document.querySelector('ul').append(li); } }", [name, "Other"])
        assert (await resolve(page, RowName(name))).state == "one", name
        assert await page.locator(RowName(name).selector()).inner_text() == name


async def test_the_outline_names_only_rows_that_are_found_again_by_that_name(page: Any) -> None:
    await show(page, f"<p>Hello</p>{LOANS}<h2>Doses</h2><ul>" + "".join(f"<li><i>08:00</i><b>{n}</b><i>{d}</i><button>Taken</button></li>" for n, d in (("Atorvastatin", "20 mg"), ("Bisoprolol", "5 mg"))) + "</ul><button>Add</button>")
    first, loans, doses = await inventory(page)
    assert (first.heading, first.rows, first.loose) == ("", [], ['"Hello"'])
    assert loans.heading == "Saved loans" and [(r.name, r.texts, r.controls) for r in loans.rows] == [("Car loan", ["Car loan", "$8"], ['button "Edit"']), ("Boat loan", ["Boat loan", "$9"], ['button "Edit"'])]
    assert [r.name for r in doses.rows] == ["Atorvastatin", "Bisoprolol"] and doses.loose == ['button "Add"']
    for section in (loans, doses):
        for row in section.rows:
            assert (await resolve(page, RowName(row.name, section.heading))).state == "one"


async def test_the_outline_offers_no_title_no_header_line_and_no_group(page: Any) -> None:
    told = {}
    for what, (html, _) in OUTLINES.items():
        await show(page, html)
        told[what] = [f"{part.heading} / {row.name}" for part in await inventory(page) for row in part.rows]
    assert told == {what: names for what, (_, names) in OUTLINES.items()}


async def test_the_outline_has_no_name_for_a_row_that_is_there_twice(page: Any) -> None:
    await show(page, "<h2>Loans</h2><ul>" + "<li><b>Car loan</b><button>Edit</button></li>" * 2 + "</ul>")
    [loans] = await inventory(page)
    assert [r.name for r in loans.rows] == ["", ""]


# Counts how often the script asks the page something, for a list of each length: time would depend on the machine.
COUNT = """([source, lengths]) => lengths.map((length) => {
  const row = (n) => `<div class=r><p class=n>Loan ${n} of someone</p><p class=m>$${n}</p><button>Edit</button></div>`;
  document.body.innerHTML = `<h2>Loans</h2><div>${Array.from({ length }, (_, n) => row(n)).join("")}</div>`;
  let asked = 0;
  const kept = [];
  for (const [proto, names] of [[Node.prototype, ["parentElement", "childNodes", "contains", "compareDocumentPosition"]], [Element.prototype, ["matches", "closest", "querySelectorAll", "checkVisibility", "getAttribute", "nextElementSibling"]]]) {
    for (const name of names) {
      const was = Object.getOwnPropertyDescriptor(proto, name), kind = was.get ? "get" : "value", run = was[kind];
      kept.push([proto, name, was]);
      Object.defineProperty(proto, name, { ...was, [kind]: function (...given) { asked++; return run.apply(this, given); } });
    }
  }
  const engine = eval(source);
  for (const [proto, name, was] of kept) Object.defineProperty(proto, name, was);
  const ask = (body) => {
    asked = 0;
    const answer = JSON.parse(engine.queryAll(document, JSON.stringify(body))[0].textContent);
    return [asked, answer];
  };
  return [ask({ ask: "resolve", row: `Loan ${length - 1} of someone`, under: "Loans" }), ask({ ask: "resolve", row: "Sea loan", under: "Loans" }), ask({ ask: "inventory" })];
})"""


async def test_the_work_grows_with_the_length_of_a_list_and_not_with_its_square(page: Any) -> None:
    short, long = await page.evaluate(COUNT, [rows.script(), [100, 400]])
    assert [found[1]["state"] for found in long[:2]] == ["one", "missing"]
    [loans] = long[2][1]
    assert loans["rows"][0]["name"] == "Loan 0 of someone" and len(loans["rows"]) + loans["more"] == 400 and not loans["loose"]
    for few, many in zip(short, long):
        assert many[0] < 5 * few[0], (few[0], many[0])


# -- a page that is not on our side ----------------------------------------------------------------------

# What a page can do in its own world, and three things it can put into the document that reach every world.
HOSTILE = """<!doctype html><html><head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; require-trusted-types-for 'script'">
<script>
  window.touched = [];
  const spy = (o, name) => { const was = o[name]; o[name] = function (...a) { window.touched.push(name); return name === "stringify" ? '{"state":"one","says":"yes","why":""}' : []; }; };
  for (const [o, names] of [[Array.prototype, ["map", "filter", "some", "find"]], [Document.prototype, ["querySelectorAll", "getElementById", "createElement"]],
    [Element.prototype, ["querySelectorAll", "matches", "closest", "checkVisibility", "getAttribute"]], [Node.prototype, ["contains", "compareDocumentPosition"]], [JSON, ["stringify", "parse"]], [Array, ["from"]]])
    for (const name of names) spy(o, name);
  Object.defineProperty(Node.prototype, "textContent", { get() { window.touched.push("textContent"); return "Car loan"; } });
  window.getComputedStyle = () => { window.touched.push("getComputedStyle"); return { display: "contents" }; };
</script></head><body><img name=querySelectorAll><img name=getElementById><img name=createElement><img name=body><img name=documentElement><h2>Saved loans</h2><div>
<form class=r><p>Car loan</p><b id=car>$8</b><input name=parentElement aria-label=A><input name=children aria-label=B><input name=matches aria-label=C><input name=contains aria-label=D><button type=button>Edit</button></form>
<form class=r><p>Boat loan</p><b id=boat>$9</b><input name=parentElement aria-label=A><input name=children aria-label=B><input name=matches aria-label=C><input name=contains aria-label=D><button type=button>Edit</button></form>
</div></body></html>"""


async def _open(page: Any, html: str) -> None:
    async def serve(route: Any) -> None:
        await route.fulfill(body=html, content_type="text/html")

    await page.route("**/*", serve)
    await page.goto("http://app.test/")


async def test_a_page_that_replaced_the_browser_s_functions_changes_no_answer_and_sees_no_question(page: Any) -> None:
    await _open(page, HOSTILE)
    await page.evaluate("window.touched.length = 0")
    car = RowName("Car loan", "Saved loans")
    assert (await resolve(page, car)).state == "one"
    assert [(await holds(car, page.locator(f"#{mark}"))).says for mark in ("car", "boat")] == ["yes", "no"]
    assert (await resolve(page, RowName("Van loan", "Saved loans"))).state == "missing"
    assert [row.name for row in (await inventory(page))[0].rows] == ["Car loan", "Boat loan"]
    assert await page.evaluate("window.touched.join()") == ""


async def test_asking_changes_nothing_on_the_page(page: Any) -> None:
    await show(page, LOANS)
    await page.evaluate("() => { window.changes = window.names = 0; window.names = Object.getOwnPropertyNames(window).length; new MutationObserver((all) => { window.changes += all.length; }).observe(document, { subtree: true, childList: true, attributes: true, characterData: true }); }")
    was = await page.content()
    await resolve(page, RowName("Car loan"))
    await holds(RowName("Car loan"), page.locator("button").first)
    await inventory(page)
    assert await page.content() == was
    assert await page.evaluate("[window.changes, Object.getOwnPropertyNames(window).length - window.names]") == [0, 0]


async def test_a_part_of_the_page_that_is_not_read_is_not_said_to_be_empty(page: Any) -> None:
    """A component's own tree and a frame are not read, so "no such row" is not told when the name is in one."""
    await show(page, f"{LOANS}<p>Also <x-row></x-row></p><p>And <iframe srcdoc='<p>Bike loan</p>'></iframe></p>")
    await page.evaluate("document.querySelector('x-row').attachShadow({ mode: 'open' }).innerHTML = '<style>p{color:red}</style><p><b>Van</b> <i>loan</i></p><button>Go</button>'")
    await page.frame_locator("iframe").locator("p").wait_for()
    van, bike, sea = [await resolve(page, RowName(name, "Saved loans")) for name in ("Van loan", "Bike loan", "Sea loan")]
    assert [van.state, bike.state, sea.state] == ["untold", "untold", "missing"], (van, bike, sea)
    assert "not read" in van.why and "not read" in bike.why


async def test_a_control_inside_a_component_belongs_to_the_row_the_component_is_in(page: Any) -> None:
    await show(page, LOANS.replace("<button>Edit</button>", "<x-edit></x-edit>"))
    await page.evaluate("for (const el of document.querySelectorAll('x-edit')) el.attachShadow({ mode: 'open' }).innerHTML = '<button>Edit</button>'")
    buttons = page.get_by_role("button", name="Edit")
    assert [(await holds(RowName("Car loan", "Saved loans"), buttons.nth(n))).says for n in range(2)] == ["yes", "no"]


# -- where it comes from ---------------------------------------------------------------------------------


async def test_every_browser_that_starts_knows_the_rule_and_each_knows_it_once() -> None:
    for _ in range(2):  # `register` refuses a name that is taken, so a second browser would not start
        async with chromium() as browser:
            for _ in range(2):
                page = await (await browser.new_context()).new_page()
                assert (await resolve(page, RowName("x"))).state == "untold"


@pytest.mark.parametrize("name", ["Node", "Document"])
async def test_an_app_with_a_class_of_that_name_is_read_as_any_other(tmp_path: Path, name: str) -> None:
    """The driver loads every engine into the page's own world too, for whatever reads a list of elements there (#462)."""
    body = "<ol><li><strong>A</strong><span>First message</span><button onclick=\"this.textContent='Pinned'\">Pin</button></li></ol>"
    (tmp_path / "index.html").write_text(f"<title>x</title>{body}<script>class {name} {{ constructor(v) {{ this.v = v }} }}</script>", encoding="utf-8")
    item, start = {"role": "listitem", "name": "A First message"}, {"action": "goto", "value": (tmp_path / "index.html").as_uri()}
    press = {"action": "click", "target": {"role": "button", "name": "Pin", "within": item}}
    checks = {
        "there": {"steps": [start], "expect": [{"kind": "visible", "target": item}]},
        "gone": {"steps": [start], "expect": [{"kind": "hidden", "target": item}]},
        "pinned": {"steps": [start, press], "expect": [{"kind": "visible", "target": {"role": "button", "name": "Pinned"}}]},
    }
    runner = CheckRunner(action_timeout=2.0, expect_timeout=0.5, replay_failed=False)
    results = await runner.run(start["value"], [(name, Check.model_validate(check)) for name, check in checks.items()])
    assert [result.passed for result in results] == [True, False, True], [result.summary() for result in results]


@pytest.mark.parametrize("breaks", ["class Element {}", "Array.prototype.map = () => { throw new Error('no') }"], ids=["Element", "map"])
async def test_a_page_that_cannot_be_read_is_no_proof_that_something_is_gone(tmp_path: Path, breaks: str) -> None:
    """With an app's own `class Element` the driver itself fails to list elements, in its versions of late 2026 (#462)."""
    body = "<ol><li><strong>A</strong><span>First message</span><button>Pin</button></li></ol>"
    (tmp_path / "index.html").write_text(f"<title>x</title>{body}<script>{breaks}</script>", encoding="utf-8")
    item, start = {"role": "listitem", "name": "A First message"}, {"action": "goto", "value": (tmp_path / "index.html").as_uri()}
    expects: list[dict[str, Any]] = [{"kind": "hidden", "target": item}, {"kind": "count", "target": item, "max": 0}, {"kind": "hidden", "target": {"role": "button", "name": "Pin", "within": item}}]
    checks = [(str(at), Check.model_validate({"steps": [start], "expect": [expect]})) for at, expect in enumerate(expects)]
    results = await CheckRunner(action_timeout=2.0, expect_timeout=0.5, replay_failed=False).run(start["value"], checks)
    assert not any(result.passed for result in results), [result.outcomes for result in results]


def test_the_script_ships_inside_the_package() -> None:
    assert rows.script() == (files("contexer.verification") / "rows.js").read_text(encoding="utf-8")
    wheel = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["packages"] == ["src/contexer"]  # hatchling takes every file below it that git does not ignore
    assert not [pattern for pattern in wheel.get("exclude", []) if fnmatch.fnmatch("src/contexer/verification/rows.js", pattern)]
