"""What a person has to read before merging a run whose checks passed: the few things its first line names (#355).

On a real project a check failed because its name also matched the page's own button, "Save profile and
spending". The repair turn renamed that button, every check passed, and the run said "Succeeded". Nothing said
that a text of the app was gone.

``taken_out`` finds such a text by code, from the failure a repair turn was given and the diffs. Whether the
text may go is a person's to say, so the note is ``for_person``: it starts no repair and changes no verdict.
``to_read`` puts it in one short list with the review's open notes, facts first, and says of a model's note
that it is a model's reading.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from contexer.crew.reviewer import ReviewNote, changed_lines, contradicted, disputing_note, is_test_path
from contexer.verification.near import MAX_NAME_CHARS

MAX_TAKEN_OUT = 3  # texts named for one run; more is a rewritten page, and the diff shows that
MAX_ITEM_CHARS = 90  # what is said of one note in the first line, after where it is
_MIN_CHARS = 2
_QUOTED = re.compile(r'"([^"\n]+)"')
# An attribute's value, an id, a class, a number: "true", "task-list", "0.5". A text for a person has a capital
# letter, a space or a letter outside ASCII, or it cannot be told from code.
_CODE = re.compile(r"[a-z0-9_.:/#=()-]*")
# What stands on each side of a whole text in a source file: a quote, a tag, a brace, or nothing on that line.
_BEFORE, _AFTER = r"(?:^|[\"'`>}])\s*", r"\s*(?=$|[\"'`<{])"


class RepairTurn(NamedTuple):
    """One repair turn: its attempt, the failure it was given (``controller/prompts.py: failure_report``), its own diff."""

    n: int
    failure: str
    diff: str


def taken_out(turns: Sequence[RepairTurn], change: str, goal: Sequence[str]) -> list[ReviewNote]:
    """A medium note for each text of the app that a repair took out after a failure that named it.

    ``change`` is the diff of the whole run, so the text was there before the run and is not there at the end;
    a text that only moved is not one. ``goal`` is what the person asked for, in their words: a text it names
    is theirs to have changed. A test file and Contexer's own files hold no text of the app.
    """
    asked = _flat(" ".join(goal))
    notes: list[ReviewNote] = []
    seen: set[str] = set()
    for turn in turns:
        for name in dict.fromkeys(_QUOTED.findall(turn.failure)):
            whole = _pattern(name)
            if whole is None or len(notes) >= MAX_TAKEN_OUT:
                continue
            text, file = _gone(whole, change)
            if not text or text in seen or _flat(text) in asked or not _gone(whole, turn.diff)[0]:
                continue
            seen.add(text)
            notes.append(
                ReviewNote(
                    file=file,
                    severity="medium",
                    category="other",
                    explanation=(
                        f'The text "{text}" was taken out of {file}. It was there before this run; the repair turn of attempt {turn.n} '
                        "removed it after a failure that names it, and the goal does not ask for that."
                    ),
                    source="scan",
                    backed=True,
                    for_person=True,
                )
            )
    return notes


def _pattern(name: str) -> re.Pattern[str] | None:
    """What finds ``name`` as a whole text in a line of source, or None when it is no text a person reads."""
    # A long name is cut where it is quoted (verification/near.py, runner.py): the rest is read from the source.
    cut = len(name) >= MAX_NAME_CHARS - 5
    words = name.rstrip("…").split() if cut else name.split()
    if len(" ".join(words)) < _MIN_CHARS or _CODE.fullmatch(name) or not re.search(r"[^\W\d_]", name):
        return None
    rest = r"[^\"'`<{}]*" if cut else ""
    return re.compile(_BEFORE + "(" + r"\s+".join(re.escape(word) for word in words) + rest + ")" + _AFTER)


def _gone(whole: re.Pattern[str], diff: str) -> tuple[str, str]:
    """(the text, the first file it left) when ``diff`` removes it more often than it adds it; ('', '') otherwise."""
    left, text, file = 0, "", ""
    for path, added, removed in changed_lines(diff):
        if is_test_path(path) or path.startswith(".contexer/"):
            continue
        out = [found.group(1) for line in removed for found in whole.finditer(line)]
        left += len(out) - sum(1 for line in added for _found in whole.finditer(line))
        if out and not text:
            text, file = " ".join(out[0].split()), path
    return (text, file) if left > 0 else ("", "")


def to_read(notes: Sequence[ReviewNote]) -> list[str]:
    """One short line for each note a person has to read before merging, facts first; [] when nothing is open.

    Medium and high notes. Not one that is answered: its own test or browser check did not support it, or the
    repair fixed it. Not a project command that did not finish: the run's reason says that. Not the note the
    first line already disputes the success with.
    """
    disputes = disputing_note(notes)
    standing = [n for n in notes if n.severity != "low" and not n.unfinished and not _answered(n) and n is not disputes]
    return [_said(note) for note in sorted(standing, key=lambda n: (_a_models(n), n.severity != "high"))]


def _answered(note: ReviewNote) -> bool:
    """Something ran after the note was written, and nothing of it is left to read."""
    if contradicted(note) or (note.proof is not None and note.proof.status == "kept"):
        return True
    return note.check is not None and note.check.status in ("passed", "fixed")


def _a_models(note: ReviewNote) -> bool:
    return note.source == "reviewer" and not note.backed


def _said(note: ReviewNote) -> str:
    short = "/".join(note.file.split("/")[-2:])  # the whole path is in the note itself
    text = _first_sentence(" ".join(note.explanation.replace("`", "").split()))
    if note.file and note.file in text:
        where, text = "", text.replace(note.file, short)
    else:
        where = f"{short}:{note.line}" if note.file and note.line else short
    said = shorten(text, MAX_ITEM_CHARS + (len(short) if not where else 0))
    head = ", ".join(part for part in (where, "a model's reading" if _a_models(note) else "") if part)
    return f"{head}: {said}" if head else said


def _first_sentence(text: str) -> str:
    """The first sentence of ``text`` without its full stop. A stop inside quotes ends nothing."""
    quoted = False
    for at, char in enumerate(text):
        if char == '"':
            quoted = not quoted
        elif char == "." and not quoted and text[at + 1 : at + 2] in ("", " "):
            return text[:at]
    return text


def shorten(text: str, limit: int) -> str:
    """Cut at a word boundary, so a line never ends mid-word."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…"


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()
