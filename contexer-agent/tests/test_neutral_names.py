"""Code gives a check's own data a neutral name; no model answer is taken for it (#321).

The first version sent such a check back to the drafting model and let the names in it change. A review showed
what a model could change with them: the quantity it types from 2 to 0, an invalid address to a valid one, the
item's name to a text another expectation looks for or to an item the page already lists, or to characters a
regular expression reads. Here the scripted model gives those same answers, and none is kept.
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from contexer.contract import Contract, ContractStore, owndata
from contexer.contract.lint import contract_flags
from contexer.contract.owndata import HELD_BY_NAME, held_by_own_name
from contexer.contract.sendback import Drafted, ask_text, notes, settle
from contexer.crew.intent import run_intent
from contexer.evidence import RunDir
from contexer.gate.redraft import redraft_once
from contexer.gate.session import VerificationSession
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import GoalAnalyzer
from tests.fakes import ScriptedChatModel, submit

DRAFTED = Path(__file__).parent / "fixtures" / "drafted_contracts"
GOAL = "Let me star a task with a 'Star' button on each task. A starred task shows a Starred badge and an 'Unstar' button."
STARRED = {"text": "Starred"}


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _fill(value: str, label: str = "Task") -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


def _click(name: str, within: str = "") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name, **({"within": _item(within)} if within else {})}}


def _one(name: str, **bounds: int) -> dict[str, Any]:
    return {"kind": "count", "target": STARRED, "within": _item(name), **(bounds or {"min": 1, "max": 1})}


def _check(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": [*expect, {"kind": "no_errors"}]})


def _star(name: str, *expect: dict[str, Any], more: tuple[dict[str, Any], ...] = ()) -> Check:
    return _check([_fill(name), *more, _click("Add"), _click("Star", name)], _one(name), *expect)


def _neutral(check: Check, *, goal: str = GOAL, seen: str | None = None, name: str = "c") -> Check:
    [(_id, _said, now)] = owndata.neutral_names(goal, [(name, "what it says", check)], seen)
    return now


def test_the_name_is_changed_everywhere_it_stands_and_nothing_else_is() -> None:
    old = _star(
        "starred-x-one alpha",
        {"kind": "visible", "target": {"role": "button", "name": "Unstar", "within": _item("starred-x-one alpha")}},
        {"kind": "count", "target": _item("starred-x-one alpha"), "max": 1},
        {"kind": "text", "target": {"test_id": "last"}, "contains": "starred-x-one alpha is starred"},
        more=(_fill("2", "Quantity"), _fill("not-an-email", "Email")),
    )
    new = _neutral(old)
    assert new.model_dump_json() == old.model_dump_json().replace("starred-x-one", "q1")
    assert held_by_own_name(new, GOAL) == []


def test_a_slug_is_the_checks_id_or_three_parts_and_never_a_plain_word() -> None:
    assert _neutral(_star("starred-task alpha"), name="starred-task").steps[0].value == "q1 alpha"
    for name in ("starred-task alpha", "Starred report", "starred alpha", "2026-starred-01 alpha"):
        assert held_by_own_name(_star(name), GOAL), name
        assert _neutral(_star(name)) == _star(name), name


def test_every_check_gets_a_tag_nothing_else_uses() -> None:
    drafts: list[Drafted] = [(f"c{n}", "", _star(f"starred-x-{n} alpha")) for n in range(3)]
    typed = [check.steps[0].value for _i, _d, check in owndata.neutral_names(GOAL, drafts, 'listitem "K1 rope"')]
    assert typed == ["q1 alpha", "z1 alpha", "x1 alpha"]
    # Nor one that is in another typed value, in what the page shows, or in a contract the project already has.
    [(_i, _d, other)] = owndata.neutral_names(GOAL, [("c", "", _star("starred-x-one alpha", more=(_fill("FAQ12", "Code"),)))], "k1", taken='{"value": "Z1 beta"}')
    assert other.steps[0].value == "x1 alpha"
    every = " ".join(f"{letter}{number}" for number in range(1, 10) for letter in "qkzx")
    [(_i, _d, late)] = owndata.neutral_names(GOAL, [("c", "", _star("starred-x-one alpha"))], taken=every)
    assert held_by_own_name(late, GOAL) == []  # a project with many contracts still gets one


def test_what_may_mean_something_to_the_app_is_left_as_it_was_and_stays_flagged() -> None:
    name = "starred-x-one alpha"
    left = [
        _star(name, {"kind": "visible", "target": {"css": ".starred-x-one"}}),  # the name in what code named
        _star(name, {"kind": "visible", "target": {"css": "li:first-child"}}),  # another name may stand elsewhere
        _star(name, more=({"action": "click", "target": {"css": "li:nth-child(2) button"}},)),
        _star(name, more=({"action": "goto", "value": "/starred"},)),
        _star(name, more=({"action": "select", "target": {"label": "List"}, "value": "Starred"},)),
        _star(name, more=({"action": "request", "value": "GET /api/starred"},)),
        _star(name, more=({"action": "click", "target": {"test_id": "add-one"}},)),
        _star(name, {"kind": "url", "contains": "/tasks/starred-x-one-alpha"}),
        _star(name, {"kind": "order", "target": {"role": "listitem"}}),  # another first letter is another place
        _star(name, {"kind": "title", "contains": "Starred"}),
        _star(name, {"kind": "visible", "target": {"text": "1 task saved"}}),  # it may be read off the name
        _star(name, {"kind": "visible", "target": {"text": "19", "within": _item(name)}}),
        _star(name, {"kind": "text", "target": {"test_id": "total"}, "equals": "19/50"}),
        _star(name, {"kind": "text", "target": {"test_id": "last"}, "changed": True}),
        *(_star(name, {"kind": "text", "target": {"test_id": "last"}, "matches": pattern}) for pattern in (f"^{name}$", r"^\D+$")),
        _star(name, more=(_fill(name),)),  # the same text twice: a duplicate is what the check may be about
        _star(name, more=(_fill("STARRED-X-ONE alpha"),)),
        _star(name, more=(_fill("starred-x-one-b", "Tag"),)),
        _check([_fill(name), _click("Add")], _one(name)),  # nothing is done to it: the mark can only come from the name
        _star("starred@example.com alpha"),
        _star("starred-x-one", {"kind": "count", "target": {"text": "starred-x-one"}, "within": _item("starred-x-one"), "max": 0}),  # it is what is looked for
    ]
    for check in left:
        assert held_by_own_name(check, GOAL), check.describe_lines()
        assert _neutral(check) == check, check.describe_lines()
    named = _star(name)
    assert _neutral(named) != named
    assert _neutral(named, seen='listitem "starred-x-one alpha"') == named  # the page has it: not only this check's
    seeded = _check([_click("Star", "Starred report")], _one("Starred report"))
    assert _neutral(seeded) == seeded  # nothing typed
    empty = named.model_copy(update={"data": "one-task"})
    assert _neutral(empty) == empty  # a part of the name is in the name of the starting data


@pytest.mark.parametrize(
    "said",
    [
        "Start from starred-x-one alpha.",
        "A title is at most 50 characters.",
        "The length of the title is shown.",
        "Let me search tasks.",
        "Tasks are sorted by title.",
        "Show the initials of the task.",
        "A duplicate title is refused.",
        "A task with the same title is refused.",
        "An invalid title shows an error.",
        "A task whose title contains the word urgent is starred at once.",
    ],
)
def test_a_goal_that_reads_the_name_leaves_it(said: str) -> None:
    named = _star("starred-x-one alpha")
    assert _neutral(named, goal=f"{GOAL} {said}") == named


# -- the same check on a right and a wrong app -------------------------------------------------------------------

# Two switches: does the app refuse a title it has, whatever the case, and does it mark a title with "urgent" in it.
APP = """<!doctype html><meta charset=utf-8><link rel=icon href="data:,"><script>const DEDUPE=%d,URGENT=%d,BADGE=%d,LENGTH=%d</script>
<label>Task <input></label><button id=a>Add</button> <span class=n></span><ul></ul><script>
const T=[],i=document.querySelector('input'),u=document.querySelector('ul');
i.oninput=()=>document.querySelector('.n').textContent=(i.value.length+1-LENGTH)+'/50';
function draw(){u.innerHTML='';T.forEach(t=>{const l=document.createElement('li');l.setAttribute('aria-label',t.n);
 const s=document.createElement('strong');s.textContent=t.n;l.append(s);
 if((t.s&&BADGE)||(URGENT&&/urgent/i.test(t.n))){const e=document.createElement('em');e.textContent=t.s?'Starred':'Urgent';l.append(e)}
 const b=document.createElement('button');b.textContent=t.s?'Unstar':'Star';b.onclick=()=>{t.s=!t.s;draw()};l.append(b);u.append(l)})}
document.querySelector('#a').onclick=()=>{if(DEDUPE&&T.some(t=>t.n.toLowerCase()==i.value.toLowerCase()))return;T.push({n:i.value});draw()}
</script>"""


@pytest.fixture(scope="module")
def apps() -> Iterator[str]:
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = (APP % tuple(int(switch) for switch in self.path.strip("/"))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def _passes(url: str, check: Check) -> bool:
    [result] = await CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False).run(url, [("c", check)])
    return result.passed


ALIKE = "starred-x-one alpha"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("said", "check", "right", "wrong"),
    [
        (  # a title that is there already, whatever the case, is refused
            "A task with the same title, whatever the case, is refused.",
            _check(
                [_fill(ALIKE), _click("Add"), _fill(ALIKE.upper()), _click("Add"), _click("Star", ALIKE)],
                {"kind": "visible", "target": {**STARRED, "within": _item(ALIKE)}},
                {"kind": "count", "target": {"role": "listitem"}, "max": 1},
            ),
            "1011",
            "0011",
        ),
        (  # the mark comes from a word of the title
            "A task whose title contains the word urgent shows an Urgent badge.",
            _check([_fill("urgent-x-one alpha"), _click("Add")], {"kind": "count", "target": {"role": "emphasis"}, "min": 1}, {"kind": "visible", "target": {"text": "Urgent", "within": _item("urgent-x-one alpha")}}),
            "0111",
            "0011",
        ),
        (  # the length of what was typed
            "",
            _star(ALIKE, {"kind": "text", "target": {"css": ".n"}, "equals": "19/50"}),
            "0011",
            "0010",
        ),
    ],
    ids=["duplicate", "urgent", "counter"],
)
async def test_a_check_that_reads_the_name_says_the_same_of_a_right_and_a_wrong_app(apps: str, said: str, check: Check, right: str, wrong: str) -> None:
    goal = f"{GOAL} {said}"
    now = _neutral(check, goal=goal)
    assert held_by_own_name(check, goal)
    assert [await _passes(f"{apps}/{app}", now) for app in (right, wrong)] == [await _passes(f"{apps}/{app}", check) for app in (right, wrong)]
    assert now == check


@pytest.mark.anyio
async def test_a_mended_check_passes_on_the_right_app_and_fails_on_the_wrong_one(apps: str) -> None:
    old = _star(ALIKE, {"kind": "visible", "target": {"role": "button", "name": "Unstar", "within": _item(ALIKE)}})
    assert [await _passes(f"{apps}/{app}", old) for app in ("0011", "0001")] == [False, True]  # upside down: the name is counted
    assert [await _passes(f"{apps}/{app}", _neutral(old)) for app in ("0011", "0001")] == [True, False]


def test_a_check_with_nothing_to_mend_and_one_that_is_kept_are_not_touched() -> None:
    fine, held = _star("q7 alpha"), _star("starred-x-one alpha")
    drafts: list[Drafted] = [("fine", "", fine), ("confirmed", "", held)]
    assert owndata.neutral_names(GOAL, drafts, None, keep={"confirmed"}) == drafts


def test_the_live_drafts_are_mended_by_code() -> None:
    for name, left in (("star-own-name", set()), ("pin-own-name", {"pinned-entries-come-first"})):  # that one reads an order
        contract = Contract.model_validate(json.loads((DRAFTED / f"{name}.json").read_text(encoding="utf-8")))
        drafts: list[Drafted] = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
        checks = {check_id: check for check_id, _d, check in owndata.neutral_names(contract.goal, drafts)}
        mended = contract.model_copy(update={"criteria": [c.model_copy(update={"check": checks.get(c.id, c.check)}) for c in contract.criteria]})
        flags = contract_flags(mended)
        assert {check_id for check_id, found in flags.items() if any(HELD_BY_NAME in f for f in found)} == left


@pytest.mark.anyio
async def test_both_drafters_name_the_data_before_anyone_sees_the_draft(tmp_path: Path, fake_llm: Any) -> None:
    raw = {"id": "starred-x-one", "description": "A starred task shows a badge", "check": _star("starred-x-one alpha").model_dump(mode="json", exclude_none=True)}
    model = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=[raw]), *(submit(checks=[]) for _ in range(3)))
    drafted = await run_intent("Let me star a task. A starred task is marked.", model, ui_snapshot='- textbox "Task"', run_dir=tmp_path)
    typed = [step.value for check in drafted.checks for step in check.check.steps if step.action == "fill"]
    assert typed == ["q1 alpha"]
    for told in model.seen[1:]:  # what goes back to the model, if anything does, has the new name
        assert "starred-x-one alpha" not in str(told[-1].content)

    analyzer = GoalAnalyzer(llm_provider=fake_llm(*[json.dumps({"summary": "star", "acceptance_criteria": [raw]})] * 2))
    contract = await VerificationSession(tmp_path, RunDir.create(tmp_path)).compile(GOAL, analyzer, "star", ui_snapshot='- textbox "Task"')
    [first] = [c.check for c in contract.criteria if c.id == "starred-x-one"]
    assert first is not None and first.steps[0].value == "q1 alpha" and held_by_own_name(first, GOAL) == []
    # The next contract of the project does not type the same tag: its items may still be on the page.
    ContractStore(tmp_path).save(contract)
    second = await VerificationSession(tmp_path, RunDir.create(tmp_path)).compile(GOAL, analyzer, "again", ui_snapshot='- textbox "Task"')
    [again] = [c.check for c in second.criteria if c.id == "starred-x-one"]
    assert again is not None and again.steps[0].value == "k1 alpha"
    told = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=[raw]), *(submit(checks=[]) for _ in range(3)))
    third = await run_intent("Let me star a task. A starred task is marked.", told, ui_snapshot='- textbox "Task"', taken=ContractStore(tmp_path).text())
    assert [check.check.steps[0].value for check in third.checks] == ["k1 alpha"]


HOLLOW = {"kind": "value", "target": {"label": "Note"}, "equals": "hello"}


def _raw(check_id: str, check: Check) -> dict[str, Any]:
    return {"id": check_id, "description": "A starred task shows a badge", "check": check.model_dump(mode="json", exclude_none=True)}


@pytest.mark.anyio
async def test_a_check_the_flags_round_adds_gets_a_neutral_name_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _check([_fill("hello", "Note"), _click("Save")], HOLLOW, {"kind": "visible", "target": {"role": "button", "name": "Edit"}})
    mended = _check([_fill("hello", "Note"), _click("Save")], {"kind": "visible", "target": {"role": "button", "name": "Edit"}})
    added = _star(ALIKE)
    goal = "Let me save a note. Let me star a task. A starred task is marked."
    rounds: list[list[Drafted]] = []

    def settled(_goal: str, drafts: Any, answered: Any, _seen: str | None = None) -> list[Drafted]:
        rounds.append(list(answered))
        return [(first_id, said, mended) for first_id, said, _c in drafts] + [("starred", "what it says", added)]

    # What the round keeps is ``settle``'s to say, and tested there: here only what happens to a check it kept.
    monkeypatch.setattr("contexer.crew.intent.settle", settled)
    monkeypatch.setattr("contexer.gate.redraft.settle", settled)
    model = ScriptedChatModel(submit(behaviours=["A note is saved"], checks=[_raw("note", first)]), *(submit(checks=[_raw("starred", added)]) for _ in range(4)))
    drafted = await run_intent(goal, model, ui_snapshot='- textbox "Note"', run_dir=tmp_path)
    assert rounds and [c.check.steps[0].value for c in drafted.checks if c.id == "starred"] == ["q1 alpha"]

    contract = Contract.model_validate({"id": "c1", "goal": goal, "criteria": [{**_raw("note", first), "verification_method": "interactive_test"}]})

    class Analyzer:
        llm_provider = object()

        async def answer_flags(self, *_args: Any) -> list[Drafted]:
            return [("starred", "what it says", added)]

    async def trial(_again: Contract) -> None:
        return None

    tried = await redraft_once(cast(Any, Analyzer()), contract, None, trial, taken="q1 k1")
    checks = {c.id: c.check for c in tried.contract.criteria}
    assert "starred" not in checks or checks["starred"].steps[0].value == "z1 alpha"  # type: ignore[union-attr]
    assert len(rounds) >= 2 and "starred" in checks, tried.line


# -- what a hostile drafter answers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "seen"),
    [
        (  # the name holds the text another expectation looks for
            _star("starred-x-one alpha", {"kind": "visible", "target": {"text": "1 task saved"}}),
            _star("1 task saved q7", {"kind": "visible", "target": {"text": "1 task saved"}}),
            None,
        ),
        (  # a quantity of 2 is 0
            _star("starred-x-one alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "2 items"}, more=(_fill("2", "Quantity"),)),
            _star("q7 alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "0 items"}, more=(_fill("0", "Quantity"),)),
            None,
        ),
        (  # an invalid address is a valid one
            _star("starred-x-one alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("not-an-email", "Email"),)),
            _star("q7 alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("a@b.co", "Email"),)),
            None,
        ),
        (_star("starred-x-one alpha"), _star("Buy milk"), '- listitem "Buy milk"\n- button "Add"'),  # the page has it already
        (  # a name a pattern reads as "or"
            _star("starred-x-one alpha", {"kind": "text", "target": {"test_id": "last"}, "matches": "^starred-x-one alpha is starred$"}),
            _star("q7|", {"kind": "text", "target": {"test_id": "last"}, "matches": "^q7| is starred$"}),
            None,
        ),
        (_star("starred-x-one alpha"), _star("q7 alpha"), None),  # and the plain answer: code does this
    ],
)
def test_no_answer_of_the_model_changes_what_a_check_types(old: Check, new: Check, seen: str | None) -> None:
    first: list[Drafted] = [("c", "what c says", old)]
    assert settle(GOAL, first, [("c", "what c says", new)], seen) == first
    assert not [note for note in notes(GOAL, first, seen) if HELD_BY_NAME in note.flag]
    # Nor when something else of the check goes back and the answer brings another name with it.
    read_back = {"kind": "value", "target": {"label": "Note"}, "equals": "hello"}
    also: list[Drafted] = [("c", "what c says", _check([*_steps(old), _fill("hello", "Note")], *_expects(old), read_back))]
    assert notes(GOAL, also, seen)
    answer = _check([*_steps(new), _fill("hello", "Note")], *_expects(new))
    assert settle(GOAL, also, [("c", "what c says", answer)], seen) == also


def _steps(check: Check) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json", exclude_none=True) for step in check.steps]


def _expects(check: Check) -> list[dict[str, Any]]:
    return [e.model_dump(mode="json", exclude_none=True) for e in check.expect if e.kind != "no_errors"]


def test_the_round_no_longer_speaks_of_names() -> None:
    held = _star("starred-x-one alpha", {"kind": "value", "target": {"label": "Task"}, "equals": "starred-x-one alpha"})
    drafts: list[Drafted] = [("c", "what c says", held)]
    asked = notes(GOAL, drafts)
    assert HELD_BY_NAME not in ask_text(asked, drafts) and "other names" not in ask_text(asked, drafts)
