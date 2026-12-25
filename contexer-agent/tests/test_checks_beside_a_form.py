"""A drafted check does not ask that a row is shown beside its own open form (#405).

Seen live: three checks pressed "Save" with a wrong amount and expected the error, and the old row beside the form. The app
showed the form in place of the row, as many do. It was repaired for that, and the repair broke the balance of the loan.

Code takes the row's own texts out of such a check and expects them in a second one, after the page was opened again:
that a refused amount is not saved is seen there, in every layout.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.contract.openform import apart_from_the_form
from contexer.crew.intent import run_intent
from contexer.pagefacts import PageRow, fact_lines
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import GoalAnalyzer
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import CAR, GOAL, OPEN, SAVE, STUDENT, check, fill, shows

ROWS = [PageRow(heading="Saved loans", name=name, texts=[name, *lines], controls=[f'button "Delete {name}"']) for name, *lines in (CAR, STUDENT)]
SEEN = "\n".join(["- main", '  - heading "Saved loans"', '  - button "Save profile"', *fact_lines(ROWS, [], GOAL)])
GO = {"action": "goto", "value": "index.html"}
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


def _drafted(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> tuple[str, str, Check]:
    return ("one", "One check", Check.model_validate({"steps": steps, "expect": list(expect)}))


# -- the rule ----------------------------------------------------------------------------------------


def test_the_rows_old_texts_are_expected_after_the_page_was_opened_again() -> None:
    [first, second] = apart_from_the_form(GOAL, [LIVE], SEEN)
    assert first[0] == "crit-7" and first[2].steps == LIVE[2].steps
    assert first[2].expect == [LIVE[2].expect[0], LIVE[2].expect[1], LIVE[2].expect[4]]
    assert second[0] == "crit-7-kept" and second[2].steps == [*LIVE[2].steps, Check.model_validate({"steps": [GO], "expect": [CLEAN]}).steps[0]]
    assert second[2].expect == LIVE[2].expect[2:]
    assert second[1].startswith("Zero is refused: ") and "opened again" in second[1] and CAR[1] in second[1]
    assert apart_from_the_form(GOAL, [first, second], SEEN) == [first, second]  # and once is enough


def test_the_message_of_a_refusal_says_that_the_form_is_open() -> None:
    [first, second] = apart_from_the_form(GOAL, [_drafted(REFUSED, MESSAGE, shows(CAR[1]))], SEEN)
    assert len(first[2].expect) == 1 and [e.describe() for e in second[2].expect] == [f'text "{CAR[1]}" is visible']


def test_the_other_rows_of_that_list_move_too() -> None:
    """The form may be a page of its own, and then none of the list is there."""
    [first, second] = apart_from_the_form(GOAL, [_drafted(REFUSED, MESSAGE, STILL_OPEN, shows(CAR[0]), shows(STUDENT[1]))], SEEN)
    assert len(first[2].expect) == 2 and len(second[2].expect) == 2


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
    draft = [_drafted(steps, *expect)]
    assert apart_from_the_form(GOAL, draft, SEEN) == draft


def test_a_goal_that_says_where_the_row_stays_is_obeyed() -> None:
    for said in ("The form opens below the loan.", "The saved values stay visible while the form is open.", "Show the form next to the row it is for."):
        assert apart_from_the_form(f"{GOAL} {said}", [LIVE], SEEN) == [LIVE]
    assert apart_from_the_form(GOAL, [LIVE], None) == [LIVE]  # no page was read: nothing is known


def test_the_new_id_is_free() -> None:
    other = ("crit-7-kept", "Mine", Check.model_validate({"steps": [GO], "expect": [shows("Overview")]}))
    assert [name for name, _d, _c in apart_from_the_form(GOAL, [LIVE, other], SEEN)] == ["crit-7", "crit-7-kept-2", "crit-7-kept"]


# -- both layouts pass, and an app that saves the refused amount fails in both -------------------------


_FORM = (
    "const list=document.querySelector('#loans'),car=list.children[0],line=car.querySelectorAll('p')[1];"
    "const kept=localStorage.getItem('amount');const say=(a)=>{line.textContent='Balance $'+Number(a).toLocaleString('en-US')+' | Rate 4.5%'};if(kept!==null)say(kept);"
    "const b=document.createElement('button');b.textContent='Edit Car loan';car.append(b);"
    "b.onclick=()=>{const f=document.createElement('div');f.innerHTML='<label>Loan amount <input id=a value=8000></label><p id=m></p><button id=s>Save</button><button id=c>Cancel</button>';"
    "car.after(f);if(IN_PLACE)car.style.display='none';const shut=()=>{f.remove();car.style.display=''};f.querySelector('#c').onclick=shut;"
    "f.querySelector('#s').onclick=()=>{const v=f.querySelector('#a').value;if(!(Number(v)>0)){f.querySelector('#m').textContent='Enter an amount greater than 0.';"
    "if(SAVES)localStorage.setItem('amount',v);return}localStorage.setItem('amount',v);say(v);shut()}}"
)


@pytest.mark.anyio
@pytest.mark.parametrize("in_place", [True, False])
async def test_both_layouts_pass_and_a_refused_amount_that_is_saved_fails(tmp_path: Path, in_place: bool) -> None:
    drafts = [(name, made) for name, _d, made in apart_from_the_form(GOAL, [LIVE], SEEN)]

    async def came(saves: bool) -> list[bool]:
        script = f"const IN_PLACE={json.dumps(in_place)},SAVES={json.dumps(saves)};{_FORM}"
        root = loan_page.project(tmp_path / f"{in_place}-{saves}", loan_page.page(script=script))
        found = await CheckRunner(expect_timeout=1.0, action_timeout=1.0).run((root / "index.html").as_uri(), drafts)
        return [r.passed for r in found]

    assert await came(saves=False) == [True, True]
    assert await came(saves=True) == [True, False]


# -- both drafters -----------------------------------------------------------------------------------


WIRE = check("crit-7", "Zero is refused", REFUSED, [MESSAGE, STILL_OPEN, shows(CAR[0]), shows(CAR[1]), CLEAN])


@pytest.mark.anyio
async def test_the_intent_agents_draft_is_taken_apart() -> None:
    model = AgentScript(intent=[submit(behaviours=["Zero is refused"], checks=[WIRE])] * 3)
    result = await run_intent(GOAL, model, ui_snapshot=SEEN, assume=True)
    drafted = {c.id: c.check for c in result.checks}
    assert {"crit-7", "crit-7-kept"} <= drafted.keys()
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
    assert [c.id for c in contract.criteria] == ["crit-7", "crit-7-kept", "look"]
