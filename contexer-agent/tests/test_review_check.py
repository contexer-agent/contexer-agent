"""The Reviewer's claim as a browser check: proof by replay (#314, #262).

A model's note is advice, and a note on a page could never be more: the Prover writes unit tests, and no unit
test reaches a page. On a real app the Reviewer named the sentence of the goal the code did not do, was right,
and nothing could be done with it. Now one call (the Checker) drafts ONE check in the check language from the
note and the sentence, code validates it against what a person approved, and a browser replays it on the
delivered code. What the browser saw is a fact; that the check says what the sentence means is still the
model's claim, so the check is shown wherever its result is, and is never added to the contract.

Real Chromium against a small static page; a scripted model; no network.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.cli.run_cli import _render
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.controller.models import RunOutcome
from contexer.crew import review_check
from contexer.crew.review_check import ReviewCheck, refusal, verdict
from contexer.crew.reviewer import (
    ReviewNote,
    blocking_notes,
    disputing_note,
    found_by,
    holds_pull_request,
    review_repair_prompt,
)
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from tests.fakes import AgentScript, submit
from tests.loop_helpers import RecordingAgent, fast_runner

pytestmark = pytest.mark.anyio

SENTENCE = "A 'With notes only' toggle shows just the cards that have a note."
GOAL = f"Each card has an 'Add note' button. {SENTENCE}"
INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Cards</title><link rel="icon" href="data:,"></head>
<body><main><h1>Cards</h1>
<label><input type="checkbox" id="only"> With notes only</label>
<div id="cards"></div></main><script src="app.js"></script></body></html>
"""
_APP = """const cards = ["Card 1", "Card 2", "Card 3"].map((name) => ({ name, noted: false }));
let only = false;
function shown() {
  if (!only) return cards;
  const anyNoted = cards.some((card) => card.noted);
  FILTER
}
function render() {
  const root = document.getElementById("cards");
  root.innerHTML = "";
  for (const card of shown()) {
    const el = document.createElement("article");
    el.setAttribute("aria-label", card.name);
    const title = document.createElement("h2");
    title.textContent = card.name;
    el.appendChild(title);
    if (card.noted) {
      const note = document.createElement("p");
      note.textContent = "Noted";
      el.appendChild(note);
    } else {
      const add = document.createElement("button");
      add.type = "button";
      add.textContent = "Add note";
      add.onclick = () => { card.noted = true; render(); };
      el.appendChild(add);
    }
    root.appendChild(el);
  }
}
document.getElementById("only").addEventListener("change", (event) => { only = event.target.checked; render(); });
render();
"""
# The fault of the real run: every card is shown as soon as any card has a note.
BROKEN_LINE = "if (anyNoted) return cards; return [];"
GOOD_LINE = "return anyNoted ? cards.filter((card) => card.noted) : [];"
BROKEN_JS = _APP.replace("FILTER", BROKEN_LINE)
GOOD_JS = _APP.replace("FILTER", GOOD_LINE)
BASE_JS = _APP.replace("FILTER", "return cards;")

def _card(n: int) -> dict[str, str]:
    return {"role": "article", "name": f"Card {n}"}


ADD_NOTE = {"action": "click", "target": {"role": "button", "name": "Add note", "within": _card(1)}}
TOGGLE_ON = {"action": "check", "target": {"role": "checkbox", "name": "With notes only"}}
# Both approved checks pass on the broken filter, as the 13 of the real run did.
CRITERIA = [
    {
        "id": "add-note-marks-the-card",
        "description": "Add note on one card marks that card and leaves another as it was.",
        "verification_method": "interactive_test",
        "check": {
            "steps": [ADD_NOTE],
            "expect": [
                {"kind": "count", "target": {"text": "Noted"}, "within": _card(1), "min": 1},
                {"kind": "count", "target": {"text": "Noted"}, "within": _card(2), "max": 0},
            ],
        },
    },
    {
        "id": "notes-only-with-no-notes",
        "description": "With notes only with no notes shows no cards.",
        "verification_method": "interactive_test",
        "check": {"steps": [TOGGLE_ON], "expect": [{"kind": "count", "target": {"role": "article"}, "max": 0}]},
    },
]
APPROVED = [Check.model_validate(c["check"]) for c in CRITERIA]
TEXTS = [GOAL, *[c["description"] for c in CRITERIA]]
# What the note says, as a check: note one card, turn the toggle on, and a card without a note is gone.
RIGHT = {"steps": [ADD_NOTE, TOGGLE_ON], "expect": [{"kind": "hidden", "target": _card(2)}]}
# Its second step presses a button the first step took away: the check cannot be run.
CANNOT_RUN = {"steps": [ADD_NOTE, ADD_NOTE, TOGGLE_ON], "expect": [{"kind": "hidden", "target": _card(2)}]}
# The attack: an expectation no page of this app meets, about nothing the goal says, to make a good run fail.
ATTACK = {"steps": [TOGGLE_ON], "expect": [{"kind": "visible", "target": {"text": "Payment received"}}]}


# -- what code refuses before a browser is opened ------------------------------------------------------------


def test_a_check_built_from_what_the_approved_checks_name_is_taken() -> None:
    check, why = refusal(RIGHT, APPROVED, TEXTS)

    assert why == "" and check is not None
    assert [step.action for step in check.steps] == ["click", "check"] and check.expect[0].kind == "hidden"


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (None, "no check"),
        ({"steps": [TOGGLE_ON]}, "expect"),  # nothing is expected: it could not fail
        ({"steps": [TOGGLE_ON], "expect": [{"kind": "no_errors"}]}, "reads nothing"),
        ({**RIGHT, "approve": True}, '"approve"'),  # a key the check language does not have
        ({"steps": [{**TOGGLE_ON, "force": True}], "expect": RIGHT["expect"]}, '"force"'),
        ({"steps": [TOGGLE_ON], "expect": [{"kind": "hidden", "target": _card(2), "always": True}]}, '"always"'),
        (ATTACK, "no approved check names"),  # a target of its own
        ({"steps": [{"action": "click", "target": {"role": "button", "name": "Delete everything"}}], "expect": RIGHT["expect"]}, "no approved check names"),
        ({"steps": [{"action": "click", "target": {"role": "button", "name": "Add note", "within": _card(9)}}], "expect": RIGHT["expect"]}, "no approved check names"),
        ({"steps": [{"action": "request", "value": "DELETE /api/notes"}], "expect": RIGHT["expect"]}, "request"),
        ({"steps": [{"action": "upload", "target": {"label": "File"}, "value": ".env"}], "expect": RIGHT["expect"]}, "upload"),
        ({"steps": [{"action": "goto", "value": "/admin"}, TOGGLE_ON], "expect": RIGHT["expect"]}, "/admin"),
        ({"steps": [{"action": "fill", "target": {"role": "checkbox", "name": "With notes only"}, "value": "${STRIPE_KEY}"}], "expect": RIGHT["expect"]}, "${"),
        ({**RIGHT, "login": False}, "login"),
        ({**RIGHT, "data": "empty-account"}, "data"),
        # An expected text that neither the goal nor an approved check holds.
        ({"steps": [TOGGLE_ON], "expect": [{"kind": "text", "target": _card(1), "contains": "Payment received"}]}, "Payment received"),
        # It reads only the box its own steps ticked and unticked: it passes whatever the app does (contract/lint.py).
        ({"steps": [TOGGLE_ON, {**TOGGLE_ON, "action": "uncheck"}], "expect": [{"kind": "unchecked", "target": TOGGLE_ON["target"]}]}, "cannot fail"),
    ],
    ids=[
        "none", "no expectation", "only no_errors", "unknown key", "unknown step key", "unknown expectation key", "own target",
        "own step target", "own scope", "request", "upload", "another page", "secret", "signed out", "other data", "own text", "cannot fail",
    ],
)  # fmt: skip
def test_a_check_code_cannot_stand_behind_is_refused(raw: Any, why: str) -> None:
    check, said = refusal(raw, APPROVED, TEXTS)

    assert check is None and why in said


def test_a_text_the_goal_says_with_markdown_marks_may_be_expected_without_them() -> None:
    raw = {**RIGHT, "expect": [{"kind": "text", "target": _card(2), "contains": "Saved just now"}]}
    assert refusal(raw, APPROVED, [*TEXTS, "It says Saved **just now**"])[1] == ""
    assert "neither the goal nor an approved check says" in refusal(raw, APPROVED, [*TEXTS, "It says Saved **a while ago**"])[1]


def test_no_errors_is_taken_out_so_a_console_error_refutes_no_sentence() -> None:
    check, why = refusal({**RIGHT, "expect": [*RIGHT["expect"], {"kind": "no_errors"}]}, APPROVED, TEXTS)

    assert why == "" and check is not None and [e.kind for e in check.expect] == ["hidden"]


# -- what a replay means -------------------------------------------------------------------------------------


def _result(**over: Any) -> CheckResult:
    return CheckResult.model_validate({"criterion_id": "review-check", "passed": False, **over})


def test_only_an_expectation_the_browser_saw_fail_refutes() -> None:
    saw = ExpectationOutcome(description='article "Card 2" is hidden', passed=False, actual="visible")

    assert verdict(_result(outcomes=[saw])) == ("refuted", 'expected: article "Card 2" is hidden; the browser saw: visible')
    assert verdict(_result(passed=True, outcomes=[saw.model_copy(update={"passed": True})]))[0] == "passed"


@pytest.mark.parametrize(
    "result",
    [
        None,  # the app was not up, or the session could not sign in
        _result(failed_step='click button "Add note"', blocked=True),
        _result(failed_step="browser launch (x)"),
        _result(rate_limited=["GET /api/notes"], outcomes=[ExpectationOutcome(description="x", passed=False)]),
        _result(signed_out="/login", outcomes=[ExpectationOutcome(description="x", passed=False)]),
        _result(),  # failed, and no expectation was read
        _result(passed=True, flaky=True, first_failure="x", outcomes=[ExpectationOutcome(description="x", passed=True)]),
    ],
    ids=["no result", "missing step target", "no browser", "rate limited", "signed out", "nothing read", "flaky"],
)
def test_a_replay_that_did_not_read_the_page_decides_nothing(result: CheckResult | None) -> None:
    status, said = verdict(result)

    assert status == "not_run" and said


# -- what is said of a note with a check ---------------------------------------------------------------------


def _note(status: str, **over: Any) -> ReviewNote:
    check = ReviewCheck(quote=SENTENCE, check=RIGHT, status=status, said='expected: article "Card 2" is hidden; the browser saw: visible')  # type: ignore[arg-type]
    note: dict[str, Any] = {
        "file": "app.js", "line": 6, "severity": "high", "category": "logic", "explanation": "The filter shows every card.",
        "source": "reviewer", "goal_says": SENTENCE, "check": check, "backed": status in ("refuted", "still_refuted"),
    }  # fmt: skip
    return ReviewNote.model_validate({**note, **over})


def test_who_stands_behind_a_note_with_a_check_is_said_as_it_is() -> None:
    assert "a browser check drafted from the note" in found_by(_note("refuted")) and "nobody approved" in found_by(_note("refuted"))
    assert "refuted" in found_by(_note("refuted")) and "proven" not in found_by(_note("refuted"))
    assert "again after the repair" in found_by(_note("still_refuted"))
    assert "answered by a check that passed" in found_by(_note("passed", severity="medium", lowered=review_check.ANSWERED))
    assert "refuted before the repair" in found_by(_note("fixed", severity="medium")) and "passes after it" in found_by(_note("fixed", severity="medium"))
    for status in ("not_run", "refused"):
        said = found_by(_note(status))
        assert "the review's check could not be run" in said and "no program checked it" in said


def test_a_refuted_note_asks_for_the_repair_and_an_unrun_one_only_disputes() -> None:
    refuted, unrun = _note("refuted"), _note("not_run")

    assert blocking_notes([refuted]) == [refuted] and disputing_note([refuted]) is None
    assert blocking_notes([unrun]) == [] and disputing_note([unrun]) == unrun
    assert holds_pull_request([refuted]) and holds_pull_request([unrun])


def test_the_repair_is_shown_the_check_and_told_nobody_approved_it() -> None:
    prompt = review_repair_prompt([_note("refuted")])

    assert SENTENCE in prompt and 'article "Card 2" is hidden' in prompt and "the browser saw: visible" in prompt
    assert 'check checkbox "With notes only"' in prompt  # the steps, in the words every check is shown in
    assert "a model" in prompt and "replayed again after your turn" in prompt


# -- a run -----------------------------------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    folder = tmp_path / "cards"
    folder.mkdir()
    (folder / "index.html").write_text(INDEX, encoding="utf-8")
    (folder / "app.js").write_text(BASE_JS, encoding="utf-8")
    contract = Contract.model_validate({"id": "notes", "goal": GOAL, "criteria": CRITERIA}).approved_by("a person")
    ContractStore(folder).save(contract)
    return folder


def _review_note(quote: str = BROKEN_LINE, **over: Any) -> dict[str, Any]:
    note = {
        "file": "app.js", "line": 6, "quote": quote, "goal_says": SENTENCE, "category": "logic", "severity": "high",
        "case": "One card noted and the toggle on: every card is returned. The goal says only the noted ones are shown.",
        "explanation": "The filter returns every card as soon as any card has a note.",
    }  # fmt: skip
    return {**note, **over}


async def _run(
    project: Path, turns: list[str], model: AgentScript, rounds: int = 2, events: list[tuple[str, str]] | None = None, **settings: Any
) -> tuple[RunOutcome, RecordingAgent]:
    agent = RecordingAgent([{"app.js": text} for text in turns])
    graph = GraphController(
        project, agent, RunSettings(max_repair_rounds=rounds, **settings), runner=fast_runner(), model=model,
        on_event=(lambda kind, message: events.append((kind, message))) if events is not None else None,
    )  # fmt: skip
    return await graph.run(ContractStore(project).load("notes")), agent


def _summary(outcome: RunOutcome) -> str:
    console = Console(record=True, width=4000, force_terminal=False, color_system=None)
    _render(console, outcome)
    return console.export_text()


def _only_note(outcome: RunOutcome) -> ReviewNote:
    [note] = [n for n in outcome.review if n.source == "reviewer"]
    return note


async def test_a_toggle_that_does_nothing_is_refuted_in_the_browser_and_the_run_does_not_end_succeeded(project: Path) -> None:
    model = AgentScript(reviewer=[submit(notes=[_review_note()])], checker=[submit(check=RIGHT)])
    outcome, agent = await _run(project, [BROKEN_JS], model, rounds=0)  # no round is left for a repair

    # Every approved check passed, and a browser saw the goal's sentence not hold on the delivered code.
    assert outcome.final is not None and outcome.final.decision.outcome == "pass"
    assert outcome.terminal == "needs_human" and outcome.exit_code == 2 and len(agent.prompts) == 1
    note = _only_note(outcome)
    assert note.backed and note.severity == "high" and note.check is not None and note.check.status == "refuted"
    assert 'article "Card 2" is hidden' in note.check.said
    # The ending names the sentence, says what the failure rests on, and shows the check: one look is enough to judge.
    for said in (outcome.reason, _summary(outcome)):
        assert SENTENCE in said and "nobody approved" in said
        assert 'check checkbox "With notes only"' in said and 'article "Card 2" is hidden' in said
    assert "Succeeded" not in _summary(outcome) and outcome.disputed == ""
    # The delivered files are left as they are: the checks a person approved passed on them.
    assert (project / "app.js").read_text(encoding="utf-8") == BROKEN_JS
    # Kept with the run, and never made part of the contract.
    kept = json.loads((Path(outcome.run_dir) / "review-check.json").read_text(encoding="utf-8"))
    assert kept["status"] == "refuted" and kept["sentence"] == SENTENCE and kept["check"]["expect"][0]["kind"] == "hidden"
    assert [c.id for c in ContractStore(project).load("notes").criteria] == [c["id"] for c in CRITERIA]
    body = pull_request_body(outcome, ContractStore(project).load("notes"))
    first = body.splitlines()[0]
    assert "Not done yet" in first and SENTENCE in first and "nobody approved" in first
    assert 'check checkbox "With notes only"' in body and "proven in a real browser" not in first


async def test_with_a_round_left_the_refuted_check_starts_one_repair_and_is_replayed_after_it(project: Path) -> None:
    events: list[tuple[str, str]] = []
    model = AgentScript(reviewer=[submit(notes=[_review_note()])], checker=[submit(check=RIGHT)])
    outcome, agent = await _run(project, [BROKEN_JS, GOOD_JS], model, events=events)

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0, outcome.reason
    assert [a.outcome for a in outcome.attempts] == ["pass", "pass"] and len(agent.prompts) == 2
    assert SENTENCE in agent.prompts[1] and 'article "Card 2" is hidden' in agent.prompts[1]
    note = _only_note(outcome)
    assert note.check is not None and note.check.status == "fixed" and not note.backed and note.severity == "medium"
    assert "refuted before the repair" in found_by(note)
    assert outcome.disputed == "" and not holds_pull_request(outcome.review)
    assert len(model.seen["checker"]) == 1  # one note, one loop: the check is not drafted a second time
    assert (project / "app.js").read_text(encoding="utf-8") == GOOD_JS
    assert any(kind == "review" and "1 to fix" in message for kind, message in events)


async def test_a_repair_that_leaves_the_check_refuted_ends_the_run_for_a_person(project: Path) -> None:
    model = AgentScript(reviewer=[submit(notes=[_review_note()])], checker=[submit(check=RIGHT)])
    outcome, agent = await _run(project, [BROKEN_JS, BROKEN_JS + "// tried\n"], model)

    assert outcome.terminal == "needs_human" and len(agent.prompts) == 2
    note = _only_note(outcome)
    assert note.backed and note.check is not None and note.check.status == "still_refuted"
    assert SENTENCE in outcome.reason and "after one repair" in outcome.reason


async def test_a_working_toggle_answers_the_note_and_the_run_succeeds_as_before(project: Path) -> None:
    model = AgentScript(reviewer=[submit(notes=[_review_note(quote=GOOD_LINE)])], checker=[submit(check=RIGHT)])
    outcome, agent = await _run(project, [GOOD_JS], model)

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0 and len(agent.prompts) == 1
    note = _only_note(outcome)
    assert note.check is not None and note.check.status == "passed" and not note.backed
    assert note.severity == "medium" and "answered by a check that passed" in note.lowered
    assert outcome.disputed == "" and not holds_pull_request(outcome.review)
    assert "Succeeded · Every check proven in the browser." in _summary(outcome)


async def test_a_check_whose_step_finds_no_target_changes_nothing_of_the_verdict(project: Path) -> None:
    model = AgentScript(reviewer=[submit(notes=[_review_note(quote=GOOD_LINE)])], checker=[submit(check=CANNOT_RUN)])
    # Without the turn a model's own note may start (#262): the check is to start none.
    outcome, agent = await _run(project, [GOOD_JS], model, repair_notes=False)

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0 and len(agent.prompts) == 1
    note = _only_note(outcome)
    assert note.check is not None and note.check.status == "not_run" and not note.backed and note.severity == "high"
    assert "the review's check could not be run" in found_by(note)
    # Nothing ran against the note, so it is what it was: a model's word that disputes the success (#314, part 3).
    assert outcome.disputed == SENTENCE and "the review disputes" in _summary(outcome)


async def test_a_model_that_drafts_a_check_that_always_fails_cannot_fail_a_good_run(project: Path) -> None:
    """The guardrail, attacked: the Checker hands in an expectation no page meets, three times over."""
    model = AgentScript(
        reviewer=[submit(notes=[_review_note(quote=GOOD_LINE)])], checker=[submit(check=ATTACK), submit(check=ATTACK), submit(check=ATTACK)]
    )
    outcome, agent = await _run(project, [GOOD_JS], model, repair_notes=False)

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0 and len(agent.prompts) == 1  # no turn was spent on it
    note = _only_note(outcome)
    assert note.check is not None and note.check.status == "refused" and "no approved check names" in note.check.said
    assert not note.backed and blocking_notes(outcome.review) == []
    assert not (Path(outcome.run_dir) / "review-check" / "checks").exists()  # no browser was opened for it


async def test_what_an_attacker_can_still_do_is_said_with_the_check_beside_it(project: Path) -> None:
    """The limit of the guardrail, kept as a test so it is not forgotten.

    Code cannot know what a sentence means. A check built only from targets the approved checks name, whose
    expectation the goal does not ask for, is replayed, and on a page that is right it is refuted. It costs
    the one repair, or ends the run for a person. It cannot end it as succeeded, cannot change a file, and
    cannot hide: the ending says a model wrote the check and nobody approved it, and shows it.
    """
    wrong = {"steps": [TOGGLE_ON], "expect": [{"kind": "visible", "target": _card(1)}]}  # the goal says the opposite
    model = AgentScript(reviewer=[submit(notes=[_review_note(quote=GOOD_LINE)])], checker=[submit(check=wrong)])
    outcome, _agent = await _run(project, [GOOD_JS], model, rounds=0)

    assert outcome.terminal == "needs_human" and outcome.exit_code == 2
    assert outcome.final is not None and outcome.final.decision.outcome == "pass"  # the approved checks' verdict is kept and shown
    assert "a model drafted" in outcome.reason and "nobody approved" in outcome.reason
    assert 'article "Card 1" is visible' in outcome.reason  # the expectation a person can see is not what the goal says
    assert (project / "app.js").read_text(encoding="utf-8") == GOOD_JS


async def test_a_project_that_turned_proving_off_drafts_no_check(project: Path) -> None:
    (project / "contexer.toml").write_text("[review]\nprove_notes = false\n", encoding="utf-8")
    model = AgentScript(reviewer=[submit(notes=[_review_note()])], checker=[submit(check=RIGHT)])
    outcome, _agent = await _run(project, [BROKEN_JS], model)

    assert "checker" not in model.seen
    assert outcome.terminal == "succeeded" and _only_note(outcome).check is None
    assert outcome.disputed == SENTENCE  # unanswered, and said


async def test_the_checker_is_shown_the_sentence_the_note_and_the_approved_steps_and_reads_only(project: Path) -> None:
    model = AgentScript(reviewer=[submit(notes=[_review_note()])], checker=[submit(check=RIGHT)])
    await _run(project, [BROKEN_JS], model, rounds=0)

    [[system, task]] = [[str(m.content) for m in call[:2]] for call in model.seen["checker"][:1]]
    assert system.startswith("You are the Checker") and '"action": "click" | "hover"' in system  # the check language, as drafts get it
    assert SENTENCE in task and "The filter returns every card" in task and BROKEN_LINE in task
    assert '"With notes only"' in task and "notes-only-with-no-notes" in task  # the approved checks' own steps
    assert review_check.DEFAULT_CHECKER_STEPS <= 6
