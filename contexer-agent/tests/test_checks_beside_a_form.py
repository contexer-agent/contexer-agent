"""A drafted check does not ask that a row is shown beside its own open form (#405).

Seen live: three checks pressed "Save" with a wrong amount and expected the error, and the old row beside the form. The app
showed the form in place of the row, as many do. It was repaired for that, and the repair broke the balance of the loan.

Code takes the row's own texts out of such a check and expects them where every layout shows them: after the form's own
"Cancel", and after the page was opened again. That a refused amount is not taken is seen there.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from contexer.contract import Contract
from contexer.contract.drafted import as_drafted
from contexer.contract.lint import check_flags
from contexer.contract.openform import apart_from_the_form, beside_the_form
from contexer.contract.sendback import notes
from contexer.crew.intent import run_intent
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import GoalAnalyzer
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, check, fill, shows

ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines], controls=[f'button "Delete {name}"']) for name, *lines in (CAR, STUDENT)]
SEEN = "\n".join(["- main", '  - heading "Saved loans"', '  - button "Save profile"', *fact_lines(ROWS, [], GOAL)])
GO = {"action": "goto", "value": "index.html"}
CANCEL = {"action": "click", "target": {"role": "button", "name": "Cancel"}}
MESSAGE = shows("Enter an amount greater than 0.")
STILL_OPEN = {"kind": "visible", "target": {"role": "button", "name": "Save"}}
CLEAN = {"kind": "no_errors"}
REFUSED = [GO, OPEN, fill("Loan amount", "0"), SAVE]
LIVE = ("crit-7", "Zero is refused", Check.model_validate({"steps": REFUSED, "expect": [MESSAGE, STILL_OPEN, shows(CAR[0]), shows(CAR[1]), CLEAN]}))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _said(check: Check) -> list[str]:
    return [line.strip() for line in check.describe_lines()]


def _click(name: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": name}}


def _drafted(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> tuple[str, str, Check]:
    return ("one", "One check", Check.model_validate({"steps": steps, "expect": list(expect)}))


# -- the rule ----------------------------------------------------------------------------------------


def _steps(*steps: dict[str, Any]) -> list[Any]:
    return Check.model_validate({"steps": list(steps), "expect": [CLEAN]}).steps


def test_the_rows_old_texts_are_expected_where_every_layout_shows_them() -> None:
    [[first, kept, reopened]] = apart_from_the_form(GOAL, [LIVE], SEEN)
    assert first[0] == "crit-7" and first[2].steps == LIVE[2].steps
    assert first[2].expect == [LIVE[2].expect[0], LIVE[2].expect[1], LIVE[2].expect[4]]
    assert kept[0] == "crit-7-kept" and kept[2].steps == [*LIVE[2].steps, *_steps(CANCEL)]
    assert reopened[0] == "crit-7-reopened" and reopened[2].steps == [*LIVE[2].steps, *_steps(GO)]
    assert kept[2].expect == reopened[2].expect == LIVE[2].expect[2:]
    assert kept[1].startswith('Zero is refused: after button "Cancel"') and CAR[1] in kept[1]
    assert reopened[1].startswith("Zero is refused: when the page is opened again") and CAR[1] in reopened[1]
    assert "While the form is open the list is not looked at." in kept[1]  # what no check sees any more is said
    made = [first, kept, reopened]
    assert apart_from_the_form(GOAL, made, SEEN) == [[one] for one in made]  # and once is enough
    for _id, description, part in made:  # and none is flagged for more than the draft was
        assert not any("a form is open" in flag for flag in check_flags(part, description, seen=SEEN, goal=GOAL))


def test_the_message_of_a_refusal_says_that_the_form_is_open() -> None:
    [[first, kept, _reopened]] = apart_from_the_form(GOAL, [_drafted(REFUSED, MESSAGE, shows(CAR[1]))], SEEN)
    assert len(first[2].expect) == 1 and [e.describe() for e in kept[2].expect] == [f'text "{CAR[1]}" is visible']


def test_the_other_rows_of_that_list_move_too() -> None:
    """The form may be a page of its own, and then none of the list is there."""
    [[first, kept, _reopened]] = apart_from_the_form(GOAL, [_drafted(REFUSED, MESSAGE, STILL_OPEN, shows(CAR[0]), shows(STUDENT[1]))], SEEN)
    assert len(first[2].expect) == 2 and [e.describe() for e in kept[2].expect] == [f'text "{text}" is visible' for text in (CAR[0], STUDENT[1])]


def test_the_name_of_the_row_is_kept_and_no_model_is_asked_to_say_it_otherwise() -> None:
    """The name is all that catches an app that takes the loan away, though "Edit Car loan" holds it too.

    Seen live: such a check was sent back because of that button, and the model put one nobody can pass in its place.
    """
    empty = [GO, OPEN, fill("Loan name", ""), SAVE]
    [made] = apart_from_the_form(GOAL, [_drafted(empty, MESSAGE, shows(CAR[0]))], SEEN)
    assert [name for name, _d, _c in made] == ["one", "one-kept", "one-reopened"]
    assert all([e.describe() for e in part.expect] == [f'text "{CAR[0]}" is visible'] for _n, _d, part in made[1:])
    goal = GOAL + " The Car loan is the first one."
    assert not [note for note in notes(goal, made, SEEN) if note.check_id]


def test_the_page_is_opened_again_only_when_that_leads_to_the_list() -> None:
    """A list behind a tab is not there after the page is opened, and nothing was saved when nothing was typed."""
    tab = {"action": "click", "target": {"role": "tab", "name": "Loans"}}
    for steps in ([GO, tab, *REFUSED[1:]], REFUSED[1:], [GO, OPEN]):
        [made] = apart_from_the_form(GOAL, [_drafted(steps, MESSAGE, STILL_OPEN, shows(CAR[1]))], SEEN)
        assert [name for name, _d, _c in made] == ["one", "one-kept"]


@pytest.mark.parametrize(
    ("address", "steps"),
    [("/#/loans", ["/", "/#/loans"]), ("app/index.html?tab=1#/loans", ["app/index.html?tab=1", "app/index.html?tab=1#/loans"]), ("#/loans", ["#/loans", "#/loans"])],
)
def test_an_address_with_a_fragment_is_opened_without_it_first(address: str, steps: list[str]) -> None:
    """A browser loads nothing when only the fragment is another one, and what the list says then is what was in memory."""
    there = {"action": "goto", "value": address}
    [[_first, _kept, reopened]] = apart_from_the_form(GOAL, [_drafted([there, *REFUSED[1:]], MESSAGE, shows(CAR[1]))], SEEN)
    assert [step.value for step in reopened[2].steps[-2:]] == steps


def test_with_nothing_that_closes_the_form_the_check_is_flagged_and_left() -> None:
    goal = GOAL.replace(' and "Cancel"', "").replace("Cancel closes the form and changes nothing. ", "")
    assert apart_from_the_form(goal, [LIVE], SEEN) == [[LIVE]]
    [flag] = [flag for flag in check_flags(LIVE[2], LIVE[1], seen=SEEN, goal=goal) if "a form is open when these steps end" in flag]
    assert CAR[1] in flag
    # Another check of the draft names it.
    cancels = ("cancel", "Cancel closes the form", Check.model_validate({"steps": [GO, OPEN, CANCEL], "expect": [shows(CAR[1])]}))
    assert [len(made) for made in apart_from_the_form(goal, [LIVE, cancels], SEEN)] == [3, 1]
    # One that ends something else does not, nor one that another control opens.
    for steps in ([GO, OPEN, _click("Cancel subscription")], [GO, _click("More Car loan"), CANCEL]):
        other = ("ends", "It ends", Check.model_validate({"steps": steps, "expect": [shows("Ended")]}))
        assert apart_from_the_form(goal, [LIVE, other], SEEN) == [[LIVE], [other]]
    # What closes the message is no way out of the form, and of two names none is picked.
    for said in ('a "Dismiss" button', 'a "Close" button, and "Discard changes"'):
        assert apart_from_the_form(f'{goal} The message has {said}.', [LIVE], SEEN) == [[LIVE]]
    [[_first, kept, _reopened]] = apart_from_the_form(f'{GOAL} The message has a "Close" button.', [LIVE], SEEN)
    assert kept[2].steps[-1].describe() == Check.model_validate({"steps": [CANCEL], "expect": [CLEAN]}).steps[0].describe()
    # A "Cancel" the page had before may cancel something else.
    assert apart_from_the_form(GOAL, [LIVE], f'- button "Cancel"\n{SEEN}') == [[LIVE]]


def test_a_button_alone_is_no_sign_of_a_form() -> None:
    """No form anywhere: "Start" puts a "Done" on the row, and the other rows have to stay in sight."""
    goal = 'Each loan has an "Edit Car loan" button. Pressing it shows a "Done" button on it and changes no other loan. "Close" ends the page.'
    draft = _drafted([GO, OPEN], {"kind": "visible", "target": {"role": "button", "name": "Done"}}, shows(STUDENT[1]))
    assert apart_from_the_form(goal, [draft], SEEN) == [[draft]] and not beside_the_form(goal, draft[2], SEEN)


def test_two_checks_of_one_id_stay_two() -> None:
    plain = Check.model_validate({"steps": REFUSED, "expect": [MESSAGE]})
    criteria = [{"id": i, "description": "d", "verification_method": "interactive_test", "check": c} for i, c in (("a", LIVE[2]), ("a", plain), ("b", plain))]
    made = as_drafted(Contract.model_validate({"id": "x", "goal": GOAL, "criteria": criteria}), SEEN)
    assert [c.id for c in made.criteria] == ["a", "a-kept", "a-reopened", "a", "b"]


@pytest.mark.parametrize(
    ("steps", "expect"),
    [
        # the form is closed again: the row is what a person sees
        ([GO, OPEN, fill("Loan amount", "9999"), {"action": "click", "target": {"role": "button", "name": "Cancel"}}], [shows(CAR[1])]),
        ([GO, OPEN, fill("Loan amount", "8123"), SAVE], [shows("Balance $8,123 | Rate 4.5%"), shows(CAR[0]), shows(STUDENT[1])]),
        # a control of the row itself is no form
        ([GO, OPEN, fill("Loan amount", "8123"), SAVE], [shows(CAR[0]), {"kind": "visible", "target": {"role": "button", "name": "Edit Car loan"}}]),
        # nothing was opened
        ([GO], [shows(CAR[1]), {"kind": "visible", "target": {"role": "button", "name": "Edit Car loan"}}]),
        # a button the page had before
        ([GO, OPEN], [shows(CAR[1]), {"kind": "visible", "target": {"role": "button", "name": "Save profile"}}]),
        # what the check itself typed is no old text
        ([GO, OPEN, fill("Loan name", "Student loan"), SAVE], [MESSAGE, STILL_OPEN, shows("Student loan")]),
    ],
)
def test_a_check_that_asks_for_no_layout_is_left_alone(steps: list[dict[str, Any]], expect: list[dict[str, Any]]) -> None:
    draft = _drafted(steps, *expect)
    assert apart_from_the_form(GOAL, [draft], SEEN) == [[draft]] and not beside_the_form(GOAL, draft[2], SEEN)


def test_a_goal_that_says_where_the_row_stays_is_obeyed() -> None:
    for said in ("The form opens below the loan.", "The saved values stay visible while the form is open.", "Show the form next to the row it is for."):
        assert apart_from_the_form(f"{GOAL} {said}", [LIVE], SEEN) == [[LIVE]]
    assert apart_from_the_form(GOAL, [LIVE], None) == [[LIVE]]  # no page was read: nothing is known
    # An amount "below 0" is no place on the page.
    for said in ("An amount below 0 is not saved.", "An amount under $1 is refused.", "A rate above the maximum is refused."):
        [made] = apart_from_the_form(f"{GOAL} {said}", [LIVE], SEEN)
        assert len(made) == 3


def test_the_form_of_another_row_or_another_button_says_nothing_of_how_this_one_closes() -> None:
    """Both checks open the tab first: what tells the forms apart is the button in the row."""
    goal = GOAL.replace(' and "Cancel"', "").replace("Cancel closes the form and changes nothing. ", "")
    tab, details = {"action": "click", "target": {"role": "tab", "name": "Loans"}}, _click("Details of Car loan")
    edits = _drafted([GO, tab, *REFUSED[1:]], MESSAGE, STILL_OPEN, shows(CAR[1]))
    closes = ("details", "Close closes the details", Check.model_validate({"steps": [GO, tab, details, _click("Close")], "expect": [shows(CAR[1])]}))
    assert apart_from_the_form(goal, [edits, closes], SEEN) == [[edits], [closes]]
    cancels = ("cancel", "Cancel closes the form", Check.model_validate({"steps": [GO, tab, OPEN, CANCEL], "expect": [shows(CAR[1])]}))
    assert [len(made) for made in apart_from_the_form(goal, [edits, cancels], SEEN)] == [2, 1]


def test_the_new_id_is_free() -> None:
    other = ("crit-7-kept", "Mine", Check.model_validate({"steps": [GO], "expect": [shows("Overview")]}))
    assert [[name for name, _d, _c in made] for made in apart_from_the_form(GOAL, [LIVE, other], SEEN)] == [
        ["crit-7", "crit-7-kept-2", "crit-7-reopened"],
        ["crit-7-kept"],
    ]


# -- both layouts pass, and an app that takes the refused amount fails in both -------------------------


_FORM = (
    "const list=document.querySelector('#loans'),car=list.children[0],line=car.querySelectorAll('p')[1];"
    "const kept=localStorage.getItem('amount');const say=(a)=>{line.textContent='Balance $'+Number(a).toLocaleString('en-US')+' | Rate 4.5%'};if(kept!==null)say(kept);"
    "const b=document.createElement('button');b.textContent='Edit Car loan';car.append(b);"
    "b.onclick=()=>{const f=document.createElement('div');f.innerHTML='<label>Loan amount <input id=a value=8000></label><p id=m></p><button id=s>Save</button><button id=c>Cancel</button>';"
    "car.after(f);if(IN_PLACE)car.style.display='none';const shut=()=>{f.remove();car.style.display=''};f.querySelector('#c').onclick=shut;"
    "f.querySelector('#s').onclick=()=>{const v=f.querySelector('#a').value;if(!(Number(v)>0)){f.querySelector('#m').textContent='Enter an amount greater than 0.';"
    "if(WRONG==='saved')localStorage.setItem('amount',v);if(WRONG==='shown')say(v);return}localStorage.setItem('amount',v);say(v);shut()}}"
)


async def _replay(root: Path, checks: list[tuple[str, Check]], **limits: float) -> list[CheckResult]:
    """Over http, as Contexer opens every app.

    Of a page opened as a file, Chromium loses what a click stored in the browser about once in 200 times, for good:
    no wait helps, and a test that expects a wrong app to fail was red for it (#460).
    """
    with StaticAppServer(root) as server:
        return await CheckRunner(action_timeout=5.0, **limits).run(server.url, checks)


@pytest.mark.anyio
@pytest.mark.parametrize("in_place", [True, False])
async def test_both_layouts_pass_and_a_refused_amount_that_is_taken_fails(tmp_path: Path, in_place: bool) -> None:
    drafts = [(name, made) for name, _d, made in apart_from_the_form(GOAL, [LIVE], SEEN)[0]]

    async def came(wrong: str) -> list[bool]:
        script = f"const IN_PLACE={json.dumps(in_place)},WRONG={json.dumps(wrong)};{_FORM}"
        root = loan_page.project(tmp_path / f"{in_place}-{wrong}", loan_page.page(script=script))
        found = await _replay(root, drafts, expect_timeout=3.0)
        return [r.passed for r in found]

    right, saved, shown = await asyncio.gather(came(""), came("saved"), came("shown"))
    assert right == [True, True, True]
    assert saved == [True, True, False]  # as an app that sends it to its server
    assert shown == [True, False, True]  # as one that has it in the page only


@pytest.mark.anyio
async def test_a_page_with_a_fragment_that_is_opened_again_is_loaded_again(tmp_path: Path) -> None:
    root = loan_page.project(tmp_path / "hash", loan_page.page(script=f"const IN_PLACE=true,WRONG='saved';{_FORM}"))
    there = {"action": "goto", "value": "index.html#/loans"}
    draft = _drafted([there, *REFUSED[1:]], MESSAGE, shows(CAR[1]))
    reopened = apart_from_the_form(GOAL, [draft], SEEN)[0][2]
    for script, passed in ((f"const IN_PLACE=true,WRONG='';{_FORM}", True), (f"const IN_PLACE=true,WRONG='saved';{_FORM}", False)):
        (root / "index.html").write_text(loan_page.page(script=script), encoding="utf-8")
        [result] = await _replay(root, [(reopened[0], reopened[2])], expect_timeout=1.0)
        assert result.passed is passed and not result.failed_step, result.summary()


@pytest.mark.anyio
@pytest.mark.parametrize(("address", "goes_to"), [("index.html#/", "#/loans"), ("index.html#/my loans", "")])
async def test_an_address_the_app_or_the_browser_writes_otherwise_is_loaded_again(tmp_path: Path, address: str, goes_to: str) -> None:
    """Found in review: "#/" becomes "#/loans" and a space "%20", so the address that is open is not the one of the step."""
    shows_old = "const kept=localStorage.getItem('amount');if(kept)document.querySelectorAll('#loans p')[1].textContent='Balance $'+kept;"
    root = loan_page.project(tmp_path / "hash", loan_page.page(script=shows_old + (f"location.hash='{goes_to}';" if goes_to else "")))
    (root / "index.html").write_text((root / "index.html").read_text(encoding="utf-8").replace(">Save profile<", " onclick=\"localStorage.setItem('amount','0')\">Save profile<"), encoding="utf-8")
    there, press = {"action": "goto", "value": address}, _click("Save profile")
    # As code writes such a check, and, where only the browser writes the address otherwise, as a model does.
    ways = [[there, press, {"action": "goto", "value": "index.html"}, there], *([] if goes_to else [[there, press, there]])]
    for steps in ways:
        check = Check.model_validate({"steps": steps, "expect": [shows(CAR[1])]})
        [result] = await _replay(root, [("again", check)], expect_timeout=1.0)
        assert not result.passed and not result.failed_step, steps


@pytest.mark.anyio
async def test_a_page_that_asks_before_it_is_left_can_be_opened_again(tmp_path: Path) -> None:
    script = f"const IN_PLACE=true,WRONG='';{_FORM};addEventListener('beforeunload',e=>{{if(document.querySelector('#a'))e.preventDefault()}})"
    root = loan_page.project(tmp_path / "asks", loan_page.page(script=script))
    reopened = apart_from_the_form(GOAL, [LIVE], SEEN)[0][2]
    [result] = await _replay(root, [(reopened[0], reopened[2])], expect_timeout=3.0, navigation_timeout=10.0)
    assert result.passed, result.failed_step


# -- both drafters -----------------------------------------------------------------------------------


WIRE = check("crit-7", "Zero is refused", REFUSED, [MESSAGE, STILL_OPEN, shows(CAR[0]), shows(CAR[1]), CLEAN])


@pytest.mark.anyio
async def test_the_intent_agents_draft_is_taken_apart() -> None:
    model = AgentScript(intent=[submit(behaviours=["Zero is refused"], checks=[WIRE])] * 3)
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)
    drafted = {c.id: c.check for c in result.checks}
    assert {"crit-7", "crit-7-kept", "crit-7-reopened"} <= drafted.keys()
    assert f'expect: text "{CAR[1]}" is visible' not in _said(drafted["crit-7"])


@pytest.mark.anyio
async def test_the_other_drafter_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.evidence.rundir import RunDir
    from contexer.gate.session import VerificationSession
    from contexer.workflow.criteria import GoalAnalysis

    analysis = GoalAnalysis.model_validate(
        {"goal": GOAL, "acceptance_criteria": [{**WIRE, "verification_method": "interactive_test"}, {"id": "look", "description": "Looks modern"}]}
    )

    async def analyze(self: GoalAnalyzer, *_args: Any, **_kwargs: Any) -> GoalAnalysis:
        return analysis

    monkeypatch.setattr(GoalAnalyzer, "analyze", analyze)
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    contract = await session.compile(GOAL, GoalAnalyzer(), "loans", ui_snapshot=SEEN)
    assert [c.id for c in contract.criteria] == ["crit-7", "crit-7-kept", "crit-7-reopened", "look"]
