"""A note that quotes a behaviour drafted from the goal keeps its level (#314).

Seen on a real app (2026-12-21): the goal said "A 'With notes only' toggle shows just the opportunities that
have a note", the delivered filter showed every card as soon as one had a note, and the Reviewer said so. Its
note was handed in as high and lowered to medium, "neither the goal nor a check states what it asks for":
the sentence it quoted was a behaviour the Intent agent had drafted from the goal, which the Reviewer is
shown, and code looked only in the goal as typed and in the checks' descriptions.

The note, the goal, the checks and the behaviours below are that run's (20261221-201532-7432), copied.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.crew.reviewer import ReviewNote, holds_pull_request, review
from tests.fakes import ScriptedChatModel, submit

pytestmark = pytest.mark.anyio

# -- the real run, copied from its run folder and its contract (20261221-201532-7432) -------------------------

GOAL = (
    "On the opportunities page, let me keep a private note on an opportunity. Each result card has an 'Add note' "
    "button that opens a text box with 'Save note' and 'Cancel'. A card with a saved note shows the note text with "
    "'Edit note' and 'Delete note' buttons instead of 'Add note'. A 'With notes only' toggle shows just the "
    "opportunities that have a note. Notes are still there after the page is reloaded."
)
CHECKS = (
    "Clicking Add note on a card opens note editing controls on that card, and Cancel closes them without saving.",
    "Saving a note on one card shows the note with Edit note and Delete note on that card and leaves another card unchanged.",
    "Editing a saved note updates the note text on that card.",
    "Deleting saved notes from two cards restores Add note on those cards and leaves an untouched noted card unchanged.",
    "With notes only shows only noted cards, updates when a note is added while on, and turning it off shows unnoted cards again.",
    "With notes only with no saved notes shows no opportunity cards.",
    "Saved notes persist after reload, and a deleted note stays deleted after reload.",
    "Turning With notes only on and back off leaves the full opportunities list shown after reloading the page.",
)
BEHAVIOURS = (
    "On the Opportunities page, each opportunity card has an Add note button.",
    "Clicking Add note on an opportunity card opens a text box with Save note and Cancel on that card.",
    "Turning on With notes only shows only opportunity cards that have a saved note.",
    "Turning off With notes only shows opportunity cards without notes again.",
    "When With notes only is on and no opportunity has a saved note, no opportunity cards are shown.",
)
SENTENCE = "Turning on With notes only shows only opportunity cards that have a saved note."
PAGE = "app/dashboard/opportunities/page.tsx"
NOTE = {
    "file": PAGE,
    "line": 486,
    "quote": "    if (hasAnyNote) return groupedResults",
    "case": (
        "With notes only on and one card noted: hasAnyNote becomes true, so filteredGroupedResults returns every group "
        "unchanged and unnoted cards stay visible. The goal says the toggle should show only opportunities that have a note."
    ),
    "goal_says": SENTENCE,
    "explanation": (
        "The filter in filteredGroupedResults is inverted. As soon as any visible opportunity has a note, the memo returns "
        "the unfiltered groupedResults, so the toggle fails in the common case where there is at least one saved note."
    ),
    "category": "logic",
    "severity": "high",
}
DIFF = f"--- a/{PAGE}\n+++ b/{PAGE}\n@@ -485,1 +485,3 @@\n   const filteredGroupedResults = useMemo(() => {{\n+    if (hasAnyNote) return groupedResults\n+    return []\n"


def _page(folder: Path) -> Path:
    lines = [f"// line {n}" for n in range(1, 491)]
    lines[485] = "    if (hasAnyNote) return groupedResults"
    (folder / PAGE).parent.mkdir(parents=True, exist_ok=True)
    (folder / PAGE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


async def _reviewed(project: Path, **more: Any) -> ReviewNote:
    model = ScriptedChatModel(submit(notes=[NOTE]))
    found = await review(DIFF, project, model, intent=GOAL, checks=CHECKS, run_project_commands=False, lookup=None, **more)
    [note] = found.notes
    return note


# -- 1: a note that quotes a drafted behaviour keeps its level --------------------------------------------------


async def test_the_real_note_is_not_lowered_when_the_sentence_it_quotes_is_a_drafted_behaviour(tmp_path: Path) -> None:
    note = await _reviewed(_page(tmp_path), behaviours=BEHAVIOURS)

    assert (note.severity, note.lowered) == ("high", "")
    assert note.goal_says == SENTENCE  # the sentence as code found it, kept for what is said at the end
    assert note.line == 486 and not note.backed  # found, and still a model's word
    assert holds_pull_request([note])


async def test_the_same_note_is_lowered_when_no_text_it_was_shown_states_the_sentence(tmp_path: Path) -> None:
    note = await _reviewed(_page(tmp_path))  # no behaviours: the goal and the checks alone do not say it word for word

    assert note.severity == "medium" and "neither the goal nor a check states" in note.lowered
    assert note.goal_says == ""


async def test_a_sentence_the_goal_itself_states_is_kept_as_before(tmp_path: Path) -> None:
    said = "A 'With notes only' toggle shows just the opportunities that have a note."
    model = ScriptedChatModel(submit(notes=[{**NOTE, "goal_says": said}]))
    found = await review(DIFF, _page(tmp_path), model, intent=GOAL, checks=CHECKS, run_project_commands=False, lookup=None)

    assert (found.notes[0].severity, found.notes[0].goal_says) == ("high", said)
