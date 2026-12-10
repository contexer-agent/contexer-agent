"""What a model's review note has to show, and when it may keep a pull request a draft (#248).

Five real reviews are on record (2026-12-02 to -04): the model handed in 16 notes and code confirmed none.
Three stayed ``high``, and each of them held its pull request on a model's word: two were wrong and one was
never checked. One said a function returns 61 for an input the file returns null for; one asked for a rule
the goal does not state. So a note now carries what code can check, and a ``high`` note holds a pull
request only while nothing a program ran contradicts it.
"""

from __future__ import annotations

from typing import Any

import pytest

from contexer.crew.reviewer import ReviewNote, contradicted, found_by, holding_notes, holds_pull_request

pytestmark = pytest.mark.anyio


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
