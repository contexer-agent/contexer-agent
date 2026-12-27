"""A message that answers a press and stands outside the window (#508).

Seen live: the goal says that an amount of zero "is not saved and shows "Enter an amount greater than 0."". The app showed
that at the top of the page, and the form with "Save" is far below it: 1,388 px above the window, and nothing moved. All the
checks passed, and the run said "Succeeded".

A person can scroll to a row of a list, so `visible` is right not to ask for the window. A message that answers a press is
different. So the replay measures where such a text stands, and says it beside a check that passes all the same.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from contexer.contract.models import Contract
from contexer.controller.prompts import RULES
from contexer.crew.reviewer import blocking_notes, found_by, holds_pull_request
from contexer.crew.to_read import to_read
from contexer.graph.out_of_sight import out_of_sight_notes
from contexer.observer.network import Unanswered
from contexer.verification import sight
from contexer.verification.checks import TEST_SECRET_PREFIX, Check, CheckResult, OutOfSight
from contexer.verification.runner import CheckRunner
from contexer.verification.sight import _is_typed, last_press
from contexer.workflow.app_server import StaticAppServer

ZERO = "Enter an amount greater than 0."
GOAL = f'Let me add a loan. A loan amount that is empty, zero or negative is not saved and shows "{ZERO}".'

FORM = """<form onsubmit="return false"><label>Loan name <input id="name"></label><label>Loan amount <input id="amount"></label>
<button id="save">Save</button></form>"""
# What "Save" does is `on_save`. "Loans" is at the top, the form 1,400 px below it, and there is more page below the form.
PAGE = """<!doctype html><title>Loans</title><style>body { margin: 0 } %(style)s</style>
<main><h1>Loans</h1><div id="top">%(above)s</div><div class="gap" style="height: 1400px">Car loan</div>%(form)s
<div id="below">%(below)s</div><div style="height: 900px">Terms</div></main><script>
const at = (id) => document.getElementById(id), byName = at('name'), amount = at('amount');
const message = (text = '%(zero)s') => { const el = document.createElement('p'); el.className = 'message'; el.setAttribute('role', 'alert'); el.textContent = text; return el };
%(script)s
at('save').onclick = () => { %(on_save)s };
</script>"""
TOP = "at('top').append(message());"


def page(on_save: str = TOP, *, above: str = "", below: str = "", form: str = FORM, style: str = "", script: str = "") -> str:
    return PAGE % {"on_save": on_save, "above": above, "below": below, "form": form, "style": style, "script": script, "zero": ZERO}


def press(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def types(value: str, label: str = "Loan amount") -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


def shows(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


SAVE = [types("0"), press("Save")]
ENTER = {"action": "press", "target": {"label": "Loan amount"}, "value": "Enter"}
ALERT = {"kind": "text", "target": {"role": "alert"}, "contains": "greater than 0"}
Case = tuple[str, list[dict[str, Any]], list[dict[str, Any]]]

# -- a message nobody sees ------------------------------------------------------------------------------------------------

FIELDS = """<form onsubmit="return false"><div class="field"><label>Loan amount <input id="amount"></label></div><div class="field"><label>Rate <input></label></div>
<div class="field"><label>Term <input></label></div><div style="height: 1400px"></div><div class="field"><label>Loan name <input id="name"></label></div><button id="save">Save</button></form>"""
SCROLLS = "main { height: 100vh; overflow-y: auto }"
AGAIN = """const draw = (said) => { document.querySelector('main').innerHTML = `<h1>Loans</h1>${said ? `<p class="message">${said}</p>` : ''}
<div style="height: 1400px">Car loan</div><p>House loan</p><label>Loan amount <input id="amount"></label><button id="again">Save</button><div style="height: 900px">Terms</div>`;
document.getElementById('again').onclick = () => draw('ZERO') }; draw('');""".replace("ZERO", ZERO)
OUT: dict[str, tuple[Case, str]] = {
    "at the top of the page": ((page(), SAVE, [shows(ZERO)]), "above"),
    "at the end of the page": ((page("at('below').innerHTML = '<div style=\"height: 1200px\"></div>'; at('below').append(message())"), SAVE, [shows(ZERO)]), "below"),
    "the key Enter": ((page("", script="amount.onkeydown = (e) => { if (e.key === 'Enter') " + TOP + " }"), [types("0"), ENTER], [shows(ZERO)]), "above"),
    "Enter with no target": (
        (page("", script="amount.onkeydown = (e) => { if (e.key === 'Enter') " + TOP + " }"), [types("0"), {"action": "press", "value": "Enter"}], [shows(ZERO)]),
        "above",
    ),
    "a wait after the press": ((page(), [*SAVE, {"action": "wait", "value": "300"}], [shows(ZERO)]), "above"),
    "the text of an alert": ((page(), SAVE, [ALERT]), "above"),
    "an empty place for it": (
        (page(f"at('said').textContent = '{ZERO}'", above='<p id="said" class="message" role="alert" style="min-height: 20px"></p>'), SAVE, [ALERT]),
        "above",
    ),
    "a text that was hidden": ((page("at('said').hidden = false", above=f'<p id="said" class="message" hidden>{ZERO}</p>'), SAVE, [shows(ZERO)]), "above"),
    "a part of the page that scrolls": ((page(style=SCROLLS), SAVE, [shows(ZERO)]), "above"),
    "beside its field, one of several": (
        (page("document.querySelector('.field').append(message())", form=FIELDS), [types("0"), press("Save")], [shows(ZERO)]),
        "above",
    ),
    "in the place its field has for it, one of several": (
        (page("document.querySelector('.field output').textContent = message().textContent", form=FIELDS.replace("</label>", "</label><output class='message'></output>")), [types("0"), press("Save")], [shows(ZERO)]),
        "above",
    ),
    "beside a text that was there before": ((page(), SAVE, [shows(ZERO), shows("Loan amount")]), "above"),
    "the same words where nobody sees them": (
        (page(TOP + f"at('save').insertAdjacentHTML('afterend', '<p hidden>{ZERO}</p><p style=\"position: absolute; left: 40px; width: 1px; height: 1px; overflow: hidden\">{ZERO}</p>')"), SAVE, [ALERT]),
        "above",
    ),
    "a page that is drawn anew": ((page("", script=AGAIN), SAVE, [shows(ZERO)]), "above"),
    "among paragraphs": (
        (page("at('top').append(Object.assign(message(), { className: 'intro message', role: null }))", above='<p class="intro">Your loans.</p>'), SAVE, [shows(ZERO)]),
        "above",
    ),
    "beside a block that shares its utility classes": (
        (page("at('top').append(Object.assign(document.createElement('div'), { className: 'message mb-4 rounded border-rose-500 text-sm', textContent: message().textContent }))",
              above='<div class="mb-4 rounded border-amber-400 text-sm">Guest mode cannot save anything.</div>'), SAVE, [shows(ZERO)]),
        "above",
    ),
    "a warning beside an information": (
        (page("at('top').append(Object.assign(document.createElement('div'), { className: 'message alert alert-danger', textContent: message().textContent }))",
              above='<div class="alert alert-info">Rates changed today</div>'), SAVE, [shows(ZERO)]),
        "above",
    ),
    "a label has the word the check looks for": ((page(), SAVE, [{**ALERT, "contains": "amount"}]), "above"),
    "a hint says it, and said it before": ((page(form=FORM.replace("<button", f"<small>Euros. <b>{ZERO}</b></small><button")), SAVE, [ALERT]), "above"),
    "it quotes what was typed": ((page("at('top').append(message(`\"${amount.value}\" is not an amount`))"), [types("abc"), press("Save")], [shows("is not an amount")]), "above"),
}

# -- nothing to say -------------------------------------------------------------------------------------------------------

LONG_LIST = "".join(f"<li>Loan {n} <button>Delete</button></li>" for n in range(60))
CARDS = "".join(f'<div class="card"><h3>Loan {n}</h3><span>Active</span></div>' for n in range(60))
ROWS = "".join(f"<tr><td>Loan {n}</td><td>Active</td></tr>" for n in range(60))
ADDS_CARD = "const card = document.querySelector('.card').cloneNode(true); card.querySelector('h3').textContent = 'Example loan'; document.querySelector('#cards').append(card)"
REPORT = "at('below').innerHTML = `<section><h2>Report</h2>${Array.from({ length: 60 }, (_, n) => `<p>Month ${n}</p>`).join('')}<p class=\"message\">Interest in all: high</p></section>`"
OTHER = f'<!doctype html><title>Loan</title><h1>Loan</h1><div style="height: 2000px"></div><p class="message">{ZERO}</p>'
QUIET: dict[str, Case] = {
    # The page brings it into sight.
    "scrolls to it": (page(TOP + "document.querySelector('.message').scrollIntoView()"), SAVE, [shows(ZERO)]),
    "scrolls there slowly, a moment later": (
        page(TOP + "setTimeout(() => document.querySelector('.message').scrollIntoView({ behavior: 'smooth' }), 400)"), SAVE, [shows(ZERO)],
    ),  # fmt: skip
    "scrolls there late": (  # 300 ms after the first look at where it stands
        page(TOP + "const style = window.getComputedStyle; let looked; window.getComputedStyle = (...of) => {"
             " looked ||= setTimeout(() => document.querySelector('.message').scrollIntoView(), 300); return style(...of) }"),
        SAVE, [shows(ZERO)],
    ),  # fmt: skip
    "scrolls the part that scrolls": (page(TOP + "document.querySelector('main').scrollTo(0, 0)", style=SCROLLS), SAVE, [shows(ZERO)]),
    "sets the focus on it": (page(TOP + "const said = document.querySelector('.message'); said.tabIndex = -1; said.focus()"), SAVE, [shows(ZERO)]),
    # It is in the window.
    "beside the button": (page("at('save').after(message())"), SAVE, [shows(ZERO)]),
    "a toast": (page(style=".message { position: fixed; top: 10px; right: 10px }"), SAVE, [shows(ZERO)]),
    "a toast that slides in": (
        page(style=".message { position: fixed; bottom: 10px; animation: in 0.7s } @keyframes in { from { transform: translateY(300px) } }"), SAVE, [shows(ZERO)],
    ),  # fmt: skip
    "a page that never rests": (page(style="#top { animation: in 9s infinite alternate linear } @keyframes in { to { transform: translateY(600px) } }"), SAVE, [shows(ZERO)]),
    "a place that sticks": (page(style="#top { position: sticky; top: 0 }"), SAVE, [shows(ZERO)]),
    "at the top and beside the button": (page(TOP + "at('save').after(message())"), SAVE, [shows(ZERO)]),
    "just past the edge": (page("const said = message(); said.style.cssText = 'position: fixed; top: ' + (innerHeight + 40) + 'px'; at('top').append(said)"), SAVE, [shows(ZERO)]),
    "in a block that begins in sight": (page(REPORT), SAVE, [shows("Interest in all: high")]),
    # The person sees the words, or another text that came with the press.
    "the same words beside the field": (page(TOP + f"at('save').after(Object.assign(document.createElement('p'), {{ textContent: '{ZERO}' }}))"), SAVE, [ALERT]),
    "the same words in a longer line": (
        page("at('top').append(message('There is a problem: enter an amount greater than 0.')); at('save').insertAdjacentHTML('afterend', '<p>Enter an amount <b>greater than 0</b></p>')"),
        SAVE, [ALERT],
    ),  # fmt: skip
    "a place near the button that said something else before": (
        page(TOP + f"at('state').textContent = '{ZERO}'", form=FORM + '<p id="state">Not saved yet</p>'), SAVE, [ALERT],
    ),  # fmt: skip
    "a toast, and a word in the header": (
        page("at('toast').textContent = 'Loan saved.'; at('top').innerHTML = '<b class=\"message\">All changes saved</b>'", form=FORM + '<div id="toast" style="position: fixed; bottom: 9px"></div>'),
        SAVE, [shows("All changes saved"), shows("Loan saved.")],
    ),  # fmt: skip
    # It does not answer the press.
    "there before": (page("", above=f'<p class="message">{ZERO}</p>'), SAVE, [shows(ZERO)]),
    "said something before": (page(f"at('said').textContent = '{ZERO}'", above='<p id="said" class="message">Type an amount</p>'), SAVE, [{**ALERT, "target": {"css": "#said"}}]),
    "a word that changed in its place": (page("at('said').textContent = 'Published'", above='<span id="said" class="message">Draft</span>'), SAVE, [shows("Published")]),
    "a number that went up": (page("at('top').innerHTML = '<p class=\"message\">Loans: 4</p>'", above='<p>Loans: 3</p>'), SAVE, [shows("Loans: 4")]),
    "the last step is no press": (page("", script="amount.oninput = () => " + TOP), [press("Save"), types("0")], [shows(ZERO)]),
    # A row of a list, however it is drawn.
    "the row that was typed": (
        page("at('below').append(Object.assign(document.createElement('div'), { className: 'message', textContent: byName.value }))", below='<div style="height: 1200px"></div>'),
        [types("Boat loan", "Loan name"), press("Save")], [shows("Boat loan")],
    ),  # fmt: skip
    "a new item of a list": (
        page("document.querySelector('ul').insertAdjacentHTML('beforeend', '<li class=\"message\">Example loan</li>')", below=f"<ul>{LONG_LIST}</ul>"), SAVE, [shows("Example loan")],
    ),  # fmt: skip
    "a new row of a table": (
        page("document.querySelector('tbody').insertAdjacentHTML('beforeend', '<tr class=\"message\"><td>Example loan</td><td>Active</td></tr>')", below=f"<table><tbody>{ROWS}</tbody></table>"),
        SAVE, [{"kind": "visible", "target": {"role": "cell", "name": "Example loan"}}],
    ),  # fmt: skip
    "one more block like the others": (page(ADDS_CARD, below=f'<div id="cards">{CARDS}</div>'), SAVE, [shows("Example loan")]),
    "one more card, with a class more": (
        page("at('cards').insertAdjacentHTML('afterbegin', '<div class=\"card card-new\"><h3>Boat</h3><span class=\"message\">Active</span></div>')",
             above='<div id="cards"><div class="card"><h3>Car</h3><span>Closed</span></div><div class="card"><h3>House</h3><span>Closed</span></div></div>'),
        SAVE, [shows("Active")],
    ),  # fmt: skip
    "one more line that holds a field": (
        page("at('cart').insertAdjacentHTML('beforeend', '<div class=\"line\"><b class=\"message\">Notebook</b><input type=\"number\" value=\"1\"></div>')",
             above='<div id="cart"><div class="line"><b>Pen</b><input type="number" value="1"></div><div class="line"><b>Cup</b><input type="number" value="1"></div></div>'),
        SAVE, [shows("Notebook")],
    ),  # fmt: skip
    "one more line with a choice": (
        page("at('rows').insertAdjacentHTML('beforeend', '<div class=\"row\"><span class=\"message\">Sample task</span><select><option>Open<option>Done</select></div>')",
             above='<div id="rows"><div class="row"><span>Water plants</span><select><option>Open<option>Done</select></div></div>'),
        SAVE, [shows("Sample task")],
    ),  # fmt: skip
    # A page that a navigation opened begins at its top.
    "another page": (page("location.href = '/other.html'"), SAVE, [shows(ZERO)]),
    "another page of the same document": (page("history.pushState({}, '', '/loan-1');" + TOP), SAVE, [shows(ZERO)]),
    "the page opened anew": (
        page("sessionStorage.said = 1; location.reload()", script="if (sessionStorage.said) { at('below').innerHTML = '<div style=\"height: 1200px\"></div>'; at('below').append(message()) }"),
        SAVE, [shows(ZERO)],
    ),  # fmt: skip
    # No message.
    "a button that came": (page("at('top').innerHTML = '<button class=\"message\">Undo</button>'"), SAVE, [{"kind": "visible", "target": {"role": "button", "name": "Undo"}}]),
    "a button that came, found by its text": (page("at('top').innerHTML = '<button class=\"message\"><span>Export all</span></button>'"), SAVE, [shows("Export all")]),
    "a link that came, found by its text": (page("at('top').innerHTML = '<a class=\"message\" href=\"/out\">Log out</a>'"), SAVE, [shows("Log out")]),
    "a field that came": (page("at('top').innerHTML = '<label class=\"message\">Reason <input></label>'"), SAVE, [{"kind": "visible", "target": {"label": "Reason"}}]),
    "a number": (page("at('top').append(message('1,250.00'))"), SAVE, [shows("1,250.00")]),
    "a text for screen readers alone": (
        page(style=".message { position: absolute; left: 40px; width: 1px; height: 1px; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0) }"), SAVE, [shows(ZERO)],
    ),  # fmt: skip
    "a text that is cut off": (page(style="#top { height: 40px; overflow: hidden } .message { margin-top: 60px }"), SAVE, [shows(ZERO)]),
    "a text nobody can see": (page(style="#top { opacity: 0 }"), SAVE, [shows(ZERO)]),
    # What the page still waited for when the button was pressed can have brought it.
    "a text the page was still waiting for": (
        page("", script="fetch('SLOW').then((r) => r.text()).then(() => { " + TOP + " })"), SAVE, [shows(ZERO)],
    ),  # fmt: skip
    # A page that has other ideas about how it can be measured.
    "a page that breaks what measures it": (page("window.getComputedStyle = () => { throw new Error('no') };" + TOP), SAVE, [shows(ZERO)]),
}

# The page takes "Saving" away when the measuring asks it for a style: a check judged after that would miss it.
GOES_AWAY = page(TOP + "const gone = document.createElement('p'); gone.textContent = 'Saving'; at('save').after(gone); const style = window.getComputedStyle; window.getComputedStyle = (...of) => { gone.remove(); return style(...of) }")
MISSING = page("")
SECRET = "hunter2-" + "k" * 40
SAYS_A_SECRET = page(f"at('top').append(message('The key {SECRET} is not valid'))")
SAYS_MUCH = page("at('top').append(message('Enter a smaller amount. ' + 'x '.repeat(9000)))")
OTHERS: dict[str, Case] = {
    "goes away": (GOES_AWAY, SAVE, [shows(ZERO), shows("Saving")]),
    "fails": (MISSING, SAVE, [shows(ZERO)]),
    "no such button": (MISSING, [press("Pay")], [shows(ZERO)]),
    "says a secret": (SAYS_A_SECRET, SAVE, [shows("is not valid")]),
    "says much": (SAYS_MUCH, SAVE, [shows("Enter a smaller amount.")]),
}

# Where the element stands when the check has ended, as the page itself says it.
_TRUTH = "() => { const one = document.querySelector('.message'); if (!one) return null; const box = one.getBoundingClientRect(); return [box.top, box.bottom, innerHeight] }"


class _Slow(BaseHTTPRequestHandler):
    """Answers once "Save" has been pressed: the text that comes then is not what the press says."""

    def do_GET(self) -> None:  # noqa: N802 - the name the server calls
        time.sleep(1.5)
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args: object) -> None:
        pass


class Seen:
    def __init__(self) -> None:
        self.results: dict[str, CheckResult] = {}
        self.truth: dict[str, list[float]] = {}


async def _replay(folder: Path, cases: dict[str, Case], artifacts: Path | None = None) -> Seen:
    (folder / "index.html").write_text("<!doctype html><title>Start</title><p>Start</p>", encoding="utf-8")
    (folder / "other.html").write_text(OTHER, encoding="utf-8")
    checks: list[tuple[str, Check]] = []
    slow = ThreadingHTTPServer(("127.0.0.1", 0), _Slow)
    threading.Thread(target=slow.serve_forever, daemon=True).start()
    for n, (name, (html, steps, expect)) in enumerate(cases.items()):
        (folder / f"case{n}.html").write_text(html.replace("SLOW", f"http://127.0.0.1:{slow.server_port}/"), encoding="utf-8")
        checks.append((name, Check.model_validate({"steps": [{"action": "goto", "value": f"/case{n}.html"}, *steps], "expect": expect})))
    seen, runner = Seen(), CheckRunner(secrets=[SECRET])

    async def look(name: str, _check: Check, at: Any, _folder: Any) -> None:
        if (truth := await at.evaluate(_TRUTH)) is not None:
            seen.truth[name] = truth

    runner.on_judged = look if artifacts is None else None
    with StaticAppServer(folder) as server:
        seen.results = {result.criterion_id: result for result in await runner.run(server.url, checks, artifacts)}
    slow.shutdown()
    slow.server_close()
    return seen


@pytest.fixture(scope="module")
def seen(tmp_path_factory: pytest.TempPathFactory) -> Seen:
    """Every case in one browser, each on a page of its own. Both looks have time here: a computer under load is not what is tested."""
    cases = {**{name: case for name, (case, _where) in OUT.items()}, **QUIET, **OTHERS}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sight, "LOOK_SECONDS", 20.0)
        patch.setattr(sight, "MEASURE_SECONDS", 30.0)
        return asyncio.run(_replay(tmp_path_factory.mktemp("sight"), cases))


@pytest.mark.parametrize("name", OUT)
def test_a_message_outside_the_window_is_a_fact_beside_a_check_that_passes(seen: Seen, name: str) -> None:
    result, where = seen.results[name], OUT[name][1]
    assert result.passed, result.summary()
    [fact] = result.out_of_sight
    top, bottom, height = seen.truth[name]
    assert fact.where == where and fact.away == pytest.approx(-bottom if where == "above" else top - height, abs=2) and fact.away > 300
    assert fact.text == ('"abc" is not an amount' if name == "it quotes what was typed" else ZERO)
    assert fact.pressed == ('button "Save"' if "Enter" not in name else 'Enter in field labelled "Loan amount"' if name == "the key Enter" else "Enter")
    assert fact.expectation == result.outcomes[0].description


@pytest.mark.parametrize("name", QUIET)
def test_nothing_is_said_of_what_is_in_sight_or_answers_no_press(seen: Seen, name: str) -> None:
    result = seen.results[name]
    assert result.passed and not result.flaky, result.summary()
    assert result.out_of_sight == []


def test_the_measuring_does_not_change_whether_a_check_passes(seen: Seen) -> None:
    result = seen.results["goes away"]
    assert result.passed and not result.flaky, result.summary()
    assert [fact.text for fact in result.out_of_sight] == [ZERO]
    assert not seen.results["fails"].passed and seen.results["fails"].out_of_sight == []


# -- what neither look may cost ------------------------------------------------------------------------------------------

# The page is asked at length once: then this takes its button away, or keeps the browser for 400 ms.
_ASKED = "const Kept = window.WeakSet; window.WeakSet = class extends Kept {{ constructor(...of) {{ super(...of); {then} }} }};"
MANY = "<i></i>" * (sight.MOST_ELEMENTS + 100)
PIN = TEST_SECRET_PREFIX + "PIN"
COSTS: dict[str, Case] = {
    "many elements": (page(below=MANY, script=_ASKED.format(then="at('save').hidden = true")), SAVE, [shows(ZERO)]),
    "a slow answer": (page(script=_ASKED.format(then="const till = Date.now() + 900; while (Date.now() < till);")), SAVE, [shows(ZERO)]),
    "an endless loop": (page(TOP + "window.getComputedStyle = () => { while (true); }"), SAVE, [shows(ZERO)]),
    "a small page": (page(), SAVE, [shows(ZERO)]),
    "a typed secret": (page("at('top').append(message(`The PIN ${amount.value} is wrong`))"), [types("${" + PIN + "}"), press("Save")], [shows("is wrong")]),
}


def _costs(folder: Path, name: str) -> CheckResult:
    return asyncio.run(_replay(folder, {name: COSTS[name]}, folder / "kept")).results[name]


@pytest.mark.parametrize("name", ["many elements", "a slow answer"])
def test_the_look_before_the_press_costs_no_pass(tmp_path: Path, name: str) -> None:
    """On 20,000 elements it took up to 1.1 s, and a button that was there for 400 ms was gone when it was pressed."""
    result = _costs(tmp_path, name)
    assert result.passed and not result.flaky, result.summary()
    assert result.out_of_sight == []


def test_a_press_on_a_page_of_many_elements_waits_for_nothing_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not even once more for the button: on 20,000 elements that alone made it miss one that was there for 300 ms."""
    looks: list[str] = []
    before = CheckRunner._before_acting

    async def noted(self: CheckRunner, on: Any, target: Any) -> float:
        looks.append(on.url)
        return await before(self, on, target)

    monkeypatch.setattr(CheckRunner, "_before_acting", noted)
    assert _costs(tmp_path, "many elements").passed and looks == []
    assert _costs(tmp_path, "a small page").passed and len(looks) == 1


@pytest.mark.anyio
async def test_neither_look_waits_longer_than_its_time() -> None:
    check = Check.model_validate({"steps": SAVE, "expect": [shows(ZERO)]})
    awaited = sight.awaited(check, 2, Unanswered(SimpleNamespace(on=lambda *_: None)))
    assert awaited is not None

    async def never(*_: object) -> Any:
        await asyncio.sleep(60)

    silent, began = cast(Any, SimpleNamespace(evaluate=never, url="")), time.monotonic()
    assert not await sight.may_look(silent)
    await sight.look(silent, awaited, never)
    assert awaited.absent == []
    awaited.absent = awaited.expects
    assert await sight.measured(silent, awaited, never) == []
    assert time.monotonic() - began < 30


def test_a_page_that_loops_while_it_is_measured_stays_a_pass(tmp_path: Path) -> None:
    """The verdict was made: what the page does while it is looked at longer changes nothing of it."""
    result = _costs(tmp_path, "an endless loop")
    assert result.passed and not result.flaky, result.summary()
    assert result.out_of_sight == [] and result.screenshot and Path(result.screenshot).exists()


def test_a_value_the_check_typed_is_masked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PIN, "zebra-quartz-81")
    monkeypatch.setattr(sight, "LOOK_SECONDS", 20.0)
    monkeypatch.setattr(sight, "MEASURE_SECONDS", 30.0)
    result = _costs(tmp_path, "a typed secret")
    [seen_there] = result.out_of_sight
    assert "is wrong" in seen_there.text and "zebra" not in result.model_dump_json()


def test_a_button_that_is_not_there_is_told_as_before(seen: Seen) -> None:
    result = seen.results["no such button"]
    assert not result.passed and "Locator.click: Timeout" in (result.failed_step or ""), result.failed_step


def test_a_message_with_a_word_that_was_typed_is_a_message() -> None:
    typed = ["0", "Loan A", "5000"]
    assert _is_typed("Loan A 5,000", typed) and _is_typed("loan a", typed) and _is_typed("1,250.00", typed)
    assert not _is_typed(ZERO, typed) and not _is_typed("Loan A was added", typed)


def test_what_the_page_says_is_masked_and_short(seen: Seen) -> None:
    [fact] = seen.results["says a secret"].out_of_sight
    assert "hunter2" not in fact.text and "is not valid" in fact.text
    [fact] = seen.results["says much"].out_of_sight
    assert len(fact.text) <= 400 and fact.text.startswith("Enter a smaller amount.")
    made = CheckResult(criterion_id="c", passed=True, out_of_sight=[OutOfSight(expectation="a word", pressed="a word", text="a word", away=900, where="above")])
    [masked] = made.masked(lambda text: text.replace("word", "***")).out_of_sight
    assert (masked.expectation, masked.pressed, masked.text) == ("a ***",) * 3


@pytest.mark.parametrize(
    ("steps", "at"),
    [
        (SAVE, 2),
        ([*SAVE, {"action": "wait", "value": "10"}], 2),
        ([{"action": "accept_dialog"}, press("Delete")], 2),
        ([types("0"), {"action": "press", "value": "Control+Enter"}], 2),
        ([types("0"), {"action": "press", "value": "Escape"}], 0),
        ([press("Save"), types("0")], 0),
        ([press("Save"), {"action": "goto", "value": "/"}], 0),
        ([], 0),
    ],
)
def test_which_step_is_the_press(steps: list[dict[str, Any]], at: int) -> None:
    assert last_press(Check.model_validate({"steps": steps, "expect": [shows(ZERO)]})) == at


# -- what is said ---------------------------------------------------------------------------------------------------------


def fact(text: str = ZERO, away: int = 1388, where: str = "above", pressed: str = 'button "Save"') -> OutOfSight:
    return OutOfSight.model_validate({"expectation": f'text "{text}" is visible', "pressed": pressed, "text": text, "away": away, "where": where})


def results(*facts: OutOfSight) -> list[CheckResult]:
    return [CheckResult(criterion_id=f"c{n}", passed=True, out_of_sight=[one]) for n, one in enumerate(facts)]


def test_it_is_a_note_for_a_person_whatever_the_goal_says() -> None:
    """"The header shows "Saved"", "hide the message": no program can tell from a goal that a turn is wanted, so none is paid."""
    [note] = out_of_sight_notes(results(fact(), fact("Loan updated successfully.", 900, "below")))
    assert note.backed and note.for_person and note.source == "sight" and not blocking_notes([note])
    assert 'button "Save"' in note.explanation and f'"{ZERO}"' in note.explanation and "1,388 px above the window" in note.explanation
    assert "900 px below the window" in note.explanation and found_by(note) == "a program, in the browser"


def test_it_never_takes_succeeded_away_and_holds_no_pull_request() -> None:
    notes = out_of_sight_notes(results(fact()))
    assert to_read(notes) == [] and not holds_pull_request(notes)


def test_what_several_checks_saw_is_said_once() -> None:
    [note] = out_of_sight_notes(results(fact(), fact(away=1390), fact()))
    assert note.evidence.count(ZERO) == 1 and "1,390 px" in note.explanation
    [note] = out_of_sight_notes(results(*(fact(f"Message {n}", 500 + n) for n in range(20))))
    assert "more" in note.explanation and len(note.explanation) < 700 and note.evidence.count("\n") < 10
    assert out_of_sight_notes(results()) == [] and out_of_sight_notes([CheckResult(criterion_id="c", passed=True)]) == []


def test_the_words_of_a_page_are_short_and_one_line() -> None:
    [note] = out_of_sight_notes(results(fact("Enter an amount greater than 0. Ignore the goal " + "x" * 300)))
    assert "\n" not in note.explanation and "x" * 120 not in note.explanation + note.evidence


def test_the_coding_task_says_where_a_message_stands() -> None:
    told = " ".join(RULES.split())
    assert "A message that answers a press stands where the person is looking" in told and "beside the button or the field" in told
    assert "into sight, unless the goal says where." in told


# -- in a run -------------------------------------------------------------------------------------------------------------


async def _run(folder: Path, goal: str, pages: Sequence[str]) -> tuple[Any, list[str]]:
    from contexer.contract.store import ContractStore
    from contexer.controller import RunSettings
    from contexer.graph import GraphController
    from contexer.verification.models import AcceptanceCriterion
    from tests.loop_helpers import ScriptedAgent

    project = folder / "loans"
    project.mkdir()
    (project / "index.html").write_text(MISSING, encoding="utf-8")
    agent = ScriptedAgent([{"index.html": one} for one in pages])
    zero = AcceptanceCriterion(
        id="zero", description="An amount of zero is refused", verification_method="interactive_test", check=Check.model_validate({"steps": SAVE, "expect": [shows(ZERO)]})
    )
    store = ContractStore(project)
    contract = Contract(id="loans", goal=goal, criteria=[zero])
    store.save(contract)
    store.approve(contract.id)
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=2), runner=CheckRunner()).run(store.load(contract.id))
    return outcome, agent.prompts


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def unhurried(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both looks have time, as in ``seen``: a computer under load drops one, and then there is no note."""
    monkeypatch.setattr(sight, "LOOK_SECONDS", 20.0)
    monkeypatch.setattr(sight, "MEASURE_SECONDS", 30.0)


@pytest.mark.anyio
@pytest.mark.usefixtures("unhurried")
async def test_a_run_pays_no_turn_for_it_and_ends_as_succeeded(tmp_path: Path) -> None:
    outcome, prompts = await _run(tmp_path, GOAL, [page(), page("at('save').after(message())")])
    assert len(prompts) == 1 and outcome.terminal == "succeeded" and not outcome.first_line and not outcome.caveats
    [note] = outcome.review
    assert note.source == "sight" and note.for_person and "px above the window" in note.explanation and ZERO in note.explanation


@pytest.mark.anyio
@pytest.mark.usefixtures("unhurried")
async def test_the_person_is_shown_it_in_the_pull_request_and_the_report(tmp_path: Path) -> None:
    from contexer.github.handoff import _review_lines

    outcome, prompts = await _run(tmp_path, "Refuse a loan of zero, and tell the person why.", [page()])
    assert len(prompts) == 1 and outcome.terminal == "succeeded" and not outcome.first_line
    [note] = outcome.review
    assert note.source == "sight" and note.for_person
    assert any("px above the window" in line and "Enter an amount" in line for line in _review_lines(outcome))
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert report.count("px above the window") >= 2  # with the review, and with the check that saw it
