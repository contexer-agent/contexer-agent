"""What a person has to read before merging a run whose checks passed: the few things its first line names (#355).

On a real project a check failed because its name also matched the page's own button, "Save profile and
spending". The repair turn renamed that button, every check passed, and the run said "Succeeded". Nothing said
that a text of the app was gone.

``taken_out`` finds such a text by code, from the failure a repair turn was given, the diffs and the source at
the end. It says only what it is sure of: where a text can still be there in another form, there is no note.
Whether the text may go is a person's to say, so the note is ``for_person``: it starts no repair and changes no
verdict. ``to_read`` puts it in one short list with what else belongs in a first line, facts first, and says of
a model's note that it is a model's reading. A medium opinion is not in it: most runs have one, and a warning
on every run is read by nobody.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

from contexer.crew.reviewer import ReviewNote, changed_blocks, contradicted, disputing_note
from contexer.crew.transcript import Masker
from contexer.gate.models import LookSummary, NoteRepair
from contexer.oneline import one_line
from contexer.verification.checks import ARIA_ROLES, masked_first
from contexer.verification.near import MAX_NAME_CHARS
from contexer.verification.under import ITEM

MAX_TAKEN_OUT = 3  # texts named for one run; more is a rewritten page, and the diff shows that
MAX_ITEM_CHARS = 90  # what is said of one note in the first line, after where it is
A_MODELS = "a model's reading"
A_PAGE_IS_BROKEN = "a page is broken"
_MIN_CHARS = 2
# An element as a failure names it: ``button "Save"``, ``a p with text "Total"``, ``field labelled "Rate"``. A quoted
# key, method or value has no such word before it.
_ELEMENT = re.compile(rf'\b(?:text|labelled|placeholder|{"|".join(sorted({*ARIA_ROLES, ITEM}))}) "([^"\n]+)"')
# An attribute's value, an id, a class, a number: "true", "task-list", "0.5". A text for a person has a capital
# letter, a space or a letter outside ASCII, or it cannot be told from code.
_CODE = re.compile(r"[a-z0-9_.:/#=()-]*")
# What stands on each side of a whole text in a source file: a quote, a tag, a brace, or the end of the change.
_BEFORE, _AFTER = r"(?:^|[\"'`>}])\s*", r"\s*(?=$|[\"'`<{])"
# Of one word, only what stands between tags or alone: 'Enter' and 'POST' in quotes are code as often as a text.
_BEFORE_WORD, _AFTER_WORD = r"(?:^|>)\s*", r"\s*(?=$|<)"
_SPACES = re.compile(r"\{\s*[\"'`]\s*[\"'`]\s*\}|<br\s*/?>|\\n", re.IGNORECASE)
_TEXTS = re.compile(r">([^<>{}]+)<|\"([^\"]+)\"|'([^']+)'|`([^`]+)`")
_IN_QUOTES = re.compile(r"\"[^\"]*\"|'[^']*'|`[^`$]*`")
# A value a source puts into a text: ``${x}``, ``{{ x }}``, ``<%= x %>``, ``{t(x)}`` between tags or as an attribute's value.
# Not ``style={{...}}``, nor the body of ``() => {...}``.
# Each part is bounded: the whole diff is read, and a built bundle in it is one very long line.
_PUT_IN = re.compile(
    r"\$\{[^{}]*\}|(?<!=)\{\{.{0,200}?\}\}|<%=.{0,200}?%>|(?<!=)>\s*\{[^{}]*\}|(?P<attribute>(?<![\w-])[\w-]+)=\{[^{}]*\}"
)
_WORD = re.compile(r"[^\W\d]\w*")


class RepairTurn(NamedTuple):
    """One repair turn: its attempt, the failure it was given (``controller/prompts.py: failure_report``), its own diff."""

    n: int
    failure: str
    diff: str


class _Block(NamedTuple):
    """Lines of one file that a change replaced together, each side as one line of source (``_source_text``)."""

    path: str
    removed: str
    added: str


class _Gone(NamedTuple):
    text: str
    at: int  # where in the removed side of ``block``
    block: _Block


def taken_out(
    turns: Sequence[RepairTurn],
    change: str,
    goal: Sequence[str],
    *,
    wanted_gone: Sequence[str] = (),
    final: Callable[[], Iterable[str]] | None = None,
    secrets: Sequence[str] = (),
) -> list[ReviewNote]:
    """A medium note for each text of the app that a repair took out after a failure that named it.

    ``change`` is the diff of the whole run, so the text was there before the run. ``final`` gives the source of the
    app as it is at the end, file by file; it is asked only when there is a text to look for, and without it the
    change alone is searched. ``goal`` is what the person asked for, in their words: a text it names is theirs to
    have changed, and so is one that was replaced by a text it names. ``wanted_gone`` are the names that checks a person
    approved expect to be hidden or absent: that such a text is gone was asked for too. ``secrets`` are masked in what
    is said: a name the failure cut is completed from the source, which nobody masked.
    """
    whole, asked = _blocks(change), _lines(goal)
    named = "\n".join((asked, _lines(wanted_gone)))
    after = " \n ".join(block.added for block in whole)
    found: list[tuple[int, _Gone]] = []
    seen: set[str] = set()
    for turn in turns:
        blocks = _blocks(turn.diff)
        for name in dict.fromkeys(_ELEMENT.findall(turn.failure)):
            pattern = _pattern(name)
            gone = _removed(pattern, whole) if pattern is not None else None
            if pattern is None or gone is None or gone.text in seen or _removed(pattern, blocks) is None:
                continue
            seen.add(gone.text)
            if not (_named(gone.text, named) or _holds(after, gone.text) or _asked_for_instead(gone, asked) or _put_in(gone)):
                found.append((turn.n, gone))
    if found and final is not None:
        still = set[str]()
        for source in final():
            text = _source_text(source)
            still |= {gone.text for _n, gone in found if gone.text not in still and _holds(text, gone.text)}
        found = [(n, gone) for n, gone in found if gone.text not in still]
    mask = Masker(list(secrets)).text
    return [
        ReviewNote(
            file=gone.block.path,
            severity="medium",
            category="other",
            explanation=(
                f'The text "{one_line(mask(gone.text), MAX_ITEM_CHARS)}" was taken out of {gone.block.path}. It was there before this run; the repair '
                f"turn of attempt {n} removed it after a failure that names it, and the goal does not name it."
            ),
            source="scan",
            backed=True,
            for_person=True,
        )
        for n, gone in found[:MAX_TAKEN_OUT]
    ]


def _lines(texts: Iterable[str]) -> str:
    """Each of ``texts`` on a line of its own, so that no name is found that begins in one and ends in the next."""
    return "\n".join(" ".join(text.split()) for text in texts)


def _blocks(diff: str) -> list[_Block]:
    return [_Block(path, _source_text(removed), _source_text(added)) for path, removed, added in changed_blocks(diff)]


def _source_text(source: str) -> str:
    """A piece of source on one line, with what a page draws as a space or a quote written as one."""
    text = html.unescape(_SPACES.sub(" ", source)).replace("\\'", "'").replace('\\"', '"')
    return " ".join(text.split())


def _pattern(name: str) -> re.Pattern[str] | None:
    """What finds ``name`` as a whole text in a line of source, or None when it is no text a person reads."""
    # A long name is cut where it is quoted (verification/near.py, runner.py): the rest is read from the source.
    name = html.unescape(name)
    cut = len(name) >= MAX_NAME_CHARS - 5
    words = name.rstrip("…").split() if cut else name.split()
    if len(" ".join(words)) < _MIN_CHARS or _CODE.fullmatch(name) or not re.search(r"[^\W\d_]", name):
        return None
    rest = r"[^\"'`<{}]*" if cut else ""
    before, after = (_BEFORE, _AFTER) if len(words) > 1 else (_BEFORE_WORD, _AFTER_WORD)
    return re.compile(before + "(" + r"\s+".join(re.escape(word) for word in words) + rest + ")" + after)


def _removed(whole: re.Pattern[str], blocks: Sequence[_Block]) -> _Gone | None:
    """The first text ``whole`` finds among what a change removed."""
    for block in blocks:
        found = whole.search(block.removed)
        if found is not None:
            return _Gone(found.group(1).strip(), found.start(1), block)
    return None


def _named(text: str, where: str) -> bool:
    """Whether ``where`` holds ``text`` as whole words, in any case: "Add" is not in "address"."""
    return re.search(rf"(?<!\w){re.escape(text.casefold())}(?!\w)", where.casefold()) is not None


def _holds(source: str, text: str) -> bool:
    """Whether ``text`` can still be in ``source``. One word counts only as it is spelt: "add" is in every program."""
    if " " in text:
        return _named(text, source)
    return re.search(rf"(?<!\w){re.escape(text)}(?!\w)", source) is not None


def _asked_for_instead(gone: _Gone, asked: str) -> bool:
    """Whether what stands in its place is a text the goal names: then the goal asked for the change."""
    folded = asked.casefold()
    for found in _TEXTS.finditer(gone.block.added):
        text = " ".join(next(part for part in found.groups() if part).split())
        if len(text) < _MIN_CHARS or text.casefold() not in folded:  # a bundle has thousands of texts, and each needs a pattern below
            continue
        if re.search(r"[^\W\d_]", text) and _holds(asked, text) and not _CODE.fullmatch(text):
            return True
    return False


def _put_in(gone: _Gone) -> bool:
    """Whether what stands in its place can bring the text back from somewhere else: a value the old lines did not use.

    A value given to another attribute than the one that held the text is not in its place.
    """
    held_by = re.search(r"([\w-]+)=\{?[\"'`]\s*$", gone.block.removed[max(gone.at - 100, 0) : gone.at])
    before = set(_WORD.findall(_IN_QUOTES.sub(" ", gone.block.removed)))
    for found in _PUT_IN.finditer(gone.block.added):
        if found["attribute"] and (held_by is None or found["attribute"] != held_by.group(1)):
            continue
        value = found.group().partition("=")[2] if found["attribute"] else found.group()
        if set(_WORD.findall(_IN_QUOTES.sub(" ", value))) - before:
            return True
    return False


def to_read(notes: Sequence[ReviewNote], look: LookSummary | None = None, repaired: NoteRepair | None = None) -> list[str]:
    """One short line for each note the first line of a run names, facts first; [] when there is none.

    What code saw, a serious opinion, and a part of the goal that a model says is not done and quotes. Not a note
    that is answered: its own test or browser check did not support it, or the repair fixed it. Not a project
    command that did not finish: the run's reason says that. Not the note the first line already disputes the
    success with. Not where a message stands (#508), and of how the pages look only what this change broke and the run
    leaves broken (``look``, #602): one item for all of it, right after the high facts. A look that is only generated, or
    new to the app, never stands in the place of "Succeeded" (decision 0006). The others stand in the Review rows, the
    looks in rows of their own, and all of them in the report. Last, a high note of a model's whose code was changed
    since (``repaired``, #262): nobody knows whether what it says is gone.
    """
    disputes = disputing_note(notes)
    standing = [n for n in notes if _for_the_first_line(n) and not _answered(n) and n is not disputes]
    standing.sort(key=lambda n: (_a_models(n), n.severity != "high"))
    first = sum(1 for n in standing if not _a_models(n) and n.severity == "high")
    said = [_said(note) for note in standing]
    again = {n.file for n in standing if _a_models(n) and n.severity == "high"}  # named already, by what the second reading says
    changed = [f"{'/'.join(note.where.split('/')[-2:])}, changed after {A_MODELS}, and no program confirmed it" for note in (repaired.unsettled if repaired is not None else []) if note.file not in again]
    return [*said[:first], *_broken(look), *said[first:], *changed]


def _broken(look: LookSummary | None) -> list[str]:
    """What is broken on the pages, as one item in Contexer's words. ``LookFound.seen`` is page text and is not in it."""
    found = [one for one in look.found if one.to_read] if look is not None else []
    if not found:
        return []
    rest = len(found) - 1
    more = f" (and {rest} more thing{'' if rest == 1 else 's'} broken on the pages)" if rest else ""
    return [f"{A_PAGE_IS_BROKEN}: {one_line(_first_sentence(found[0].said), MAX_ITEM_CHARS)}{more}"]


def _for_the_first_line(note: ReviewNote) -> bool:
    if note.severity == "low" or note.unfinished or note.source in ("browser", "sight"):
        return False
    return note.severity == "high" or not _a_models(note) or (note.for_person and bool(note.goal_says))


def _answered(note: ReviewNote) -> bool:
    """Something ran after the note was written, and nothing of it is left to read."""
    if contradicted(note) or (note.proof is not None and note.proof.status == "kept"):
        return True
    return note.check is not None and note.check.status in ("passed", "fixed")


def _a_models(note: ReviewNote) -> bool:
    """Whether the sentence is a model's. That its test failed when code ran it makes it worth reading, not code's own word."""
    return note.source == "reviewer"


def _said(note: ReviewNote) -> str:
    """Where ``note`` is, whose word it is, and what it says, on one line; the whole of it is in the report."""
    short = "/".join(note.file.split("/")[-2:])  # the whole path is in the note itself
    text = _first_sentence(" ".join(masked_first(note.explanation).replace("`", "").split()))
    if note.file and note.file in text:
        where, text = "", text.replace(note.file, short)
    else:
        where = f"{short}:{note.line}" if note.file and note.line else short
    said = one_line(text, MAX_ITEM_CHARS + (len(short) if not where else 0))
    head = ", ".join(part for part in (where, A_MODELS if _a_models(note) else "") if part)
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
