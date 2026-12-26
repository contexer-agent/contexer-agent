"""What a model's review note has to show, and when it may keep a pull request a draft (#248).

Five real reviews are on record (2026-12-02 to -04): the model handed in 16 notes and code confirmed none.
Three stayed ``high``, and each of them held its pull request on a model's word: two were wrong and one was
never checked. One said a function returns 61 for an input the file returns null for; one asked for a rule
the goal does not state. So a note now carries what code can check, and a ``high`` note holds a pull
request only while nothing a program ran contradicts it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.crew.quotes import NEAR_LINES
from contexer.crew.reviewer import (
    MAX_CASE_CHARS,
    MAX_EXPLANATION_CHARS,
    Review,
    ReviewNote,
    ReviewResult,
    ask_for_tests,
    contradicted,
    found_by,
    holding_notes,
    holds_pull_request,
    provable,
    review,
    reviewer_prompt,
)
from tests.fakes import ScriptedChatModel, submit

pytestmark = pytest.mark.anyio

GOAL = "A value written with a comma, like 6,1 (H), gives no sign. A plain number gives its sign."
GUARD = '  if (text.includes(",")) return null;'
REMOVED = "  if (!isSignedIn(user)) return null;"
SIGNS = [
    "export function numericValue(raw, user) {",
    "  const text = String(raw).trim();",
    GUARD,
    "  const parsed = Number.parseFloat(text);",
    "  return Number.isNaN(parsed) ? null : parsed;",
    "}",
    *[f"// line {n}" for n in range(7, 40)],
    "export const UNIT = 'mmol/L per litre';",
]
DIFF = "\n".join(
    [
        "diff --git a/src/signs.js b/src/signs.js",
        "--- a/src/signs.js",
        "+++ b/src/signs.js",
        "@@ -1,5 +1,5 @@",
        f" {SIGNS[0]}",
        f" {SIGNS[1]}",
        f"-{REMOVED}",
        f"+{GUARD}",
        f" {SIGNS[3]}",
        f" {SIGNS[4]}",
        "",
    ]
)


def _project(folder: Path) -> Path:
    (folder / "src").mkdir(parents=True, exist_ok=True)
    (folder / "src" / "signs.js").write_text("\n".join(SIGNS) + "\n", encoding="utf-8")
    return folder


def _handed_in(**over: Any) -> dict[str, Any]:
    note = {
        "file": "src/signs.js",
        "line": 3,
        "quote": GUARD.strip(),
        "case": 'numericValue("6,1 (H)") returns null at the comma guard; the goal says such a value gives no sign.',
        "goal_says": "A plain number gives its sign.",
        "explanation": "A value with a thousands comma, like 1,200, is a plain number and gives no sign.",
        "category": "logic",
        "severity": "high",
    }
    return {**note, **over}


async def _reviewed(project: Path, *notes: dict[str, Any], checks: tuple[str, ...] = (), diff: str = DIFF) -> ReviewResult:
    return await review(diff, project, ScriptedChatModel(submit(notes=list(notes))), intent=GOAL, checks=checks, run_project_commands=False, lookup=None)


def _high(status: str | None = None, **over: Any) -> ReviewNote:
    proof = {"file": "src/total.proof.test.js", "code": "c", "quote": "q", "status": status} if status else None
    note: dict[str, Any] = {
        "file": "src/total.js", "line": 1, "severity": "high", "category": "logic", "explanation": "x",
        "source": "reviewer", "backed": status in ("failed", "still_fails"), "proof": proof,
    }  # fmt: skip
    return ReviewNote.model_validate({**note, **over})


# -- which high note holds a pull request ---------------------------------------------------------------


@pytest.mark.parametrize("status", ["passed", "set_aside"])
def test_a_high_note_whose_own_test_did_not_support_it_does_not_hold_the_pull_request(status: str) -> None:
    note = _high(status)

    assert contradicted(note)
    assert holding_notes([note]) == [] and not holds_pull_request([note])
    # It is still shown as what the model handed in: code changed what it does, not what it says.
    assert note.severity == "high"


@pytest.mark.parametrize("status", [None, "unrun", "refused", "broken"])
def test_a_high_note_no_program_checked_still_holds(status: str | None) -> None:
    note = _high(status)

    assert not contradicted(note)
    assert holding_notes([note]) == [note] and holds_pull_request([note])


@pytest.mark.parametrize("status", ["failed", "still_fails"])
def test_a_high_note_whose_test_a_program_saw_fail_holds(status: str) -> None:
    note = _high(status)

    assert not contradicted(note) and holds_pull_request([note])


@pytest.mark.parametrize("source", ["scan", "command"])
def test_a_programs_high_note_holds_whatever_is_put_on_it(source: str) -> None:
    # Only a model's note has a test of its own. A proof on a note code wrote (a secret in the diff, a suite
    # that did not finish) is not something the review makes, and a passed one there releases nothing.
    note = _high("passed", source=source, backed=True, category="security")

    assert not contradicted(note) and holds_pull_request([note])


def test_one_note_that_holds_is_enough() -> None:
    notes = [_high("passed"), _high("set_aside"), _high(None, file="src/other.js")]

    assert [n.file for n in holding_notes(notes)] == ["src/other.js"] and holds_pull_request(notes)
    assert not holds_pull_request([*notes[:2], _high(None, severity="medium")])  # medium never held one


# -- what a person reads beside it -----------------------------------------------------------------------


def test_a_high_note_says_what_became_of_it_in_each_state() -> None:
    confirmed, passed, set_aside = found_by(_high("failed")), found_by(_high("passed")), found_by(_high("set_aside"))
    unchecked, proved_nothing = found_by(_high(None)), found_by(_high("broken"))

    assert "a program ran and saw fail" in confirmed
    assert "passed" in passed and "does not hold the pull request" in passed
    assert "second reading" in set_aside and "does not hold the pull request" in set_aside
    for said in (unchecked, proved_nothing, found_by(_high("refused"))):
        assert "no program checked it" in said and "a person reads it before merging" in said
    assert "proved nothing" in proved_nothing
    # Every one of them is a model's, and none is said to be proven.
    for said in (confirmed, passed, set_aside, unchecked, proved_nothing):
        assert said.startswith("a model") and "proven" not in said


def test_a_note_below_high_is_said_as_before() -> None:
    assert found_by(ReviewNote(explanation="x")) == "a model (advice)"
    assert found_by(_high("passed", severity="medium")) == "a model (advice; the test it wrote passed, so nothing backs it)"
    assert found_by(_high(None, source="scan", backed=True)) == "a program"


# -- the line a note quotes -------------------------------------------------------------------------------


def test_the_answer_asks_for_the_evidence_before_the_claim() -> None:
    # A model writes the fields in the order they are asked for: the line and the case before what it makes
    # of them, and how serious it is last.
    asked = list(Review.model_json_schema()["$defs"]["_Note"]["properties"])

    assert asked.index("file") < asked.index("line") < asked.index("quote") < asked.index("case") < asked.index("explanation")
    assert asked.index("goal_says") < asked.index("explanation") < asked.index("category") < asked.index("severity")
    assert asked[-1] == "severity"


async def test_a_note_whose_quote_is_at_its_line_keeps_its_severity_and_carries_the_line(tmp_path: Path) -> None:
    found = await _reviewed(_project(tmp_path), _handed_in(line=5))  # two lines off, as a model counting a hunk is

    [note] = found.notes
    assert (note.severity, note.category, note.lowered) == ("high", "logic", "")
    assert note.line == 3  # where code found the quoted line, not where the model said it was
    assert note.quote == GUARD.strip() and not note.quote_removed  # the line as the file has it
    assert note.case.startswith('numericValue("6,1 (H)") returns null')
    assert not note.backed and found.blocking == []  # evidence that the code is there, not that the claim is right
    assert found.handed_in == 1


@pytest.mark.parametrize(
    ("quote", "line"),
    [
        ('if (text.includes(",")) return 61;', 3),  # the line the model says is there is not
        ("", 3),  # no line shown at all
        ("}", 6),  # a brace: anyone could quote it anywhere
        ("export const UNIT = 'mmol/L per litre';", 3),  # in the file, 37 lines from where the note says
        ("SECRET=keep-me-out-of-a-note", 1),  # a line of another file
    ],
    ids=["made up", "none", "too short", "elsewhere in the file", "another file"],
)
@pytest.mark.parametrize("category", ["logic", "security", "tests", "other"])
async def test_a_note_above_low_whose_quote_code_does_not_find_is_low(tmp_path: Path, quote: str, line: int, category: str) -> None:
    project = _project(tmp_path)
    (project / ".env").write_text("SECRET=keep-me-out-of-a-note\n", encoding="utf-8")
    found = await _reviewed(project, _handed_in(quote=quote, line=line, category=category))

    [note] = found.notes
    assert note.severity == "low" and note.quote == ""
    assert "handed in as high" in note.lowered and "src/signs.js" in note.lowered
    assert not found.holds_pull_request and provable(found.notes) == []  # it holds nothing and no test is asked for
    assert note.lowered in found_by(note) and found_by(note).startswith("a model (advice; ")
    assert "keep-me-out" not in note.model_dump_json()


async def test_a_file_the_read_tools_never_open_is_not_read_for_a_quote(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / ".env").write_text("SERVICE_PASSWORD=keep-me-out-of-a-note\n", encoding="utf-8")
    diff = "diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n@@ -1,0 +1,1 @@\n+SERVICE_PASSWORD=keep-me-out-of-a-note\n"
    found = await _reviewed(project, _handed_in(file=".env", line=1, quote="SERVICE_PASSWORD=keep-me-out", category="security"), diff=diff)

    [note] = [n for n in found.notes if n.source == "reviewer"]
    assert note.severity == "low" and note.quote == ""  # the line is there, and code did not open the file to see


async def test_a_line_the_change_removed_can_be_quoted(tmp_path: Path) -> None:
    said = _handed_in(quote=REMOVED.strip(), category="security", goal_says="", explanation="The check for who is signed in was removed.")
    found = await _reviewed(_project(tmp_path), said)

    [note] = found.notes
    assert note.severity == "high" and note.lowered == ""
    assert note.quote == REMOVED.strip() and note.quote_removed and note.line == 3


async def test_a_low_note_needs_no_quote(tmp_path: Path) -> None:
    found = await _reviewed(_project(tmp_path), _handed_in(quote="", severity="low", category="other"))

    [note] = found.notes
    assert note.severity == "low" and note.lowered == "" and found_by(note) == "a model (advice)"


# -- behaviour the goal does not state ----------------------------------------------------------------------


@pytest.mark.parametrize("goal_says", ["", "An eGFR value in another unit gives no sign.", "gives"], ids=["none", "not in the goal", "a word of it"])
@pytest.mark.parametrize("category", ["logic", "other"])
async def test_a_high_note_about_behaviour_neither_the_goal_nor_a_check_states_is_medium(tmp_path: Path, goal_says: str, category: str) -> None:
    found = await _reviewed(_project(tmp_path), _handed_in(goal_says=goal_says, category=category))

    [note] = found.notes
    assert note.severity == "medium" and note.quote == GUARD.strip()
    assert "handed in as high" in note.lowered and "neither the goal nor a check states" in note.lowered
    assert not found.holds_pull_request
    assert note.lowered in found_by(note)


async def test_the_sentence_may_be_one_of_an_approved_check(tmp_path: Path) -> None:
    check = "comma-value: a value written with a decimal comma shows no early sign"
    found = await _reviewed(_project(tmp_path), _handed_in(goal_says="a value written with a decimal comma shows no early sign"), checks=(check,))

    [note] = found.notes
    assert note.severity == "high" and note.lowered == "" and found.holds_pull_request


@pytest.mark.parametrize("category", ["security", "tests"])
async def test_a_note_about_security_or_a_weakened_test_needs_no_sentence_of_the_goal(tmp_path: Path, category: str) -> None:
    # No goal says "do not build a query from user text". These stand on the quoted line alone.
    found = await _reviewed(_project(tmp_path), _handed_in(goal_says="", category=category))

    [note] = found.notes
    assert note.severity == "high" and note.lowered == ""


async def test_a_medium_note_is_not_asked_for_a_sentence_of_the_goal(tmp_path: Path) -> None:
    found = await _reviewed(_project(tmp_path), _handed_in(goal_says="", severity="medium"))

    [note] = found.notes
    assert note.severity == "medium" and note.lowered == ""


# -- a note that is too long is sent back, not cut ---------------------------------------------------------------

LONG = ("The comma guard returns before the number is read, " + "and that matters for every lab value a clinic types " * 11).strip()


def _what_the_model_is_asked_for(model: ScriptedChatModel) -> dict[str, Any]:
    """Each field of a note as `submit` describes it to the model, in the schema that is sent."""
    submit_tool = next(tool for tool in model.bound_schemas if tool["function"]["name"] == "submit")
    notes = submit_tool["function"]["parameters"]["properties"]["notes"]
    listed = next(option for option in notes.get("anyOf", [notes]) if "items" in option)  # the list, where null is allowed too
    return listed["items"]["properties"]


async def test_the_model_is_told_the_limit_of_each_text_where_it_writes_it(tmp_path: Path) -> None:
    # 3 of 13 kept notes were cut at 500 characters in real reviews, and nothing had told the model of a limit.
    model = ScriptedChatModel(submit(notes=[]))
    await review(DIFF, _project(tmp_path), model, intent=GOAL, run_project_commands=False, lookup=None)
    asked = _what_the_model_is_asked_for(model)

    assert f"At most {MAX_EXPLANATION_CHARS} characters" in asked["explanation"]["description"]
    assert f"At most {MAX_CASE_CHARS} characters" in asked["case"]["description"]
    # What code does with an empty one, said as code does it: high is kept as medium, except for security and tests.
    goal_says = asked["goal_says"]["description"]
    assert "kept as medium" in goal_says and "security" in goal_says and "test" in goal_says


async def test_an_explanation_over_the_limit_is_sent_back_and_the_shorter_one_is_kept_whole(tmp_path: Path) -> None:
    assert len(LONG) > 600
    model = ScriptedChatModel(submit(notes=[_handed_in(explanation=LONG)]), submit(notes=[_handed_in()]))
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, run_project_commands=False, lookup=None)

    sent_back = str(model.seen[1][-1].content)
    assert "not accepted" in sent_back and "notes.0.explanation" in sent_back
    assert f"{len(LONG)} characters" in sent_back and f"at most {MAX_EXPLANATION_CHARS}" in sent_back
    [note] = found.notes
    assert found.status == "ok" and found.steps == 2
    assert note.explanation == _handed_in()["explanation"] and not note.explanation.endswith("...")


async def test_a_case_over_its_limit_is_sent_back_too(tmp_path: Path) -> None:
    model = ScriptedChatModel(submit(notes=[_handed_in(case="x " * 200)]), submit(notes=[_handed_in()]))
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, run_project_commands=False, lookup=None)

    assert "notes.0.case" in str(model.seen[1][-1].content) and f"at most {MAX_CASE_CHARS}" in str(model.seen[1][-1].content)
    assert [n.case for n in found.notes] == [_handed_in()["case"]]


async def test_a_long_note_handed_in_on_the_last_step_is_cut_and_the_review_is_not_lost(tmp_path: Path) -> None:
    # One real review reached its last step and still handed in. Sending that answer back would throw away
    # every note in it: with no step left to shorten it in, the text is cut, as it was before #248.
    model = ScriptedChatModel(submit(notes=[_handed_in(explanation=LONG), _handed_in(line=40, quote="export const UNIT = 'mmol/L per litre';", severity="low")]))
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, run_project_commands=False, lookup=None, max_steps=1)

    assert found.status == "ok" and found.error == "" and found.handed_in == 2
    cut, short = found.notes
    assert len(cut.explanation) <= MAX_EXPLANATION_CHARS and cut.explanation.endswith("...") and cut.severity == "high"
    assert short.line == 40


async def test_a_model_that_never_shortens_its_note_still_leaves_its_review(tmp_path: Path) -> None:
    model = ScriptedChatModel(*[submit(notes=[_handed_in(explanation=LONG)])] * 3)
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, run_project_commands=False, lookup=None)

    assert len(model.seen) == 3  # sent back twice (crew/base.py: MAX_CORRECTIONS), and the third is taken as it is
    [note] = found.notes
    assert found.status == "ok" and note.explanation.endswith("...") and len(note.explanation) <= MAX_EXPLANATION_CHARS


async def test_an_answer_that_is_wrong_in_another_way_is_not_taken_at_the_end(tmp_path: Path) -> None:
    # Only the length is forgiven. An answer that does not fit the schema is no answer, as before.
    bad = submit(notes=[{**_handed_in(explanation=LONG), "severity": "catastrophic"}])
    found = await review(DIFF, _project(tmp_path), ScriptedChatModel(bad), intent=GOAL, run_project_commands=False, lookup=None, max_steps=1)

    assert found.status != "ok" and found.notes == [] and found.handed_in == 0


# -- what the Prover is given -------------------------------------------------------------------------------


async def test_the_prover_is_shown_the_case_and_the_quoted_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.no_test_runner", lambda _project: "")
    project = _project(tmp_path)
    found = await _reviewed(project, _handed_in())
    model = ScriptedChatModel(submit(tests=[]))
    await ask_for_tests(found.notes, project, model, intent=GOAL)

    task = str(model.seen[0][-1].content)
    assert "1. `src/signs.js:3` (high, logic): A value with a thousands comma" in task
    assert 'Its case: numericValue("6,1 (H)") returns null' in task
    # The line is the project's text, written by a coding agent: it goes in as data.
    assert f'The line it quotes:\n<untrusted source="code">\n{GUARD.strip()}\n</untrusted>' in task


# -- what the Reviewer is told ------------------------------------------------------------------------------


def test_the_prompt_states_the_numbers_code_holds_a_note_to() -> None:
    # The prompt is not the guardrail (the tests above are). It must not tell the model a different rule.
    said = " ".join(reviewer_prompt().split())

    assert f"A program looks for it within {NEAR_LINES} lines of `line`" in said
    assert f"At most {MAX_CASE_CHARS} characters" in said and f"At most {MAX_EXPLANATION_CHARS} characters" in said
    assert "a note above low whose quote it does not find is kept as low" in said
    assert "a `high` note is then kept as `medium`, unless it is about security or a weakened test" in said


def test_the_prompt_names_the_fields_in_the_order_the_answer_takes_them() -> None:
    said = reviewer_prompt()
    hand_in = said[said.index("## What you hand in") :]
    order = [hand_in.index(f"- `{name}`") for name in ("file", "quote", "case", "goal_says", "explanation", "convention", "category", "severity")]

    assert order == sorted(order)
    assert [name for name in Review.model_json_schema()["$defs"]["_Note"]["properties"]] == [
        "file", "line", "quote", "case", "goal_says", "explanation", "convention", "category", "severity",
    ]  # fmt: skip


def test_the_prompt_shows_one_note_worth_writing_and_what_is_not_one() -> None:
    said = " ".join(reviewer_prompt().split())

    assert "Trace the input through the code before you say what a function returns" in said
    assert "If you cannot, leave the note out." in said
    assert "A note worth writing." in said and "- `quote`: `if (total > 100) return 0;`" in said
    assert "Not a note:" in said and "Not a note either:" in said
    assert "A rule the goal and the checks do not state." in said
