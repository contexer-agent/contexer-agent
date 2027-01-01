"""The reading of the goal the checks are for, when the goal's words can ask for more (#371).

"The borrower can correct the values of a saved loan" can mean all five values or only the amount. The model
that drafts the checks says, in a field of its answer, that the reading it took is the smaller one
(``crew/intent.py: Question.narrows``). No code reads that out of the words. What code does with the mark:

* it is kept in the contract (:class:`Narrowed`), so it is part of what is approved, and a draft that does not
  mention it again does not lose it. Only a person closes it: with an answer, or with an approval. A draft that says
  a correction settled it is a model's word too, so it is shown beside the checks and open until they approve, also
  when they had chosen it before;
* at a terminal the person is asked before the checks are shown (``graph/nodes.py: reading``);
* wherever checks are approved the reading stands beside them (:meth:`Narrowed.covers`): a person who approves
  them settles it, and the result says calmly what was covered;
* where nobody was asked (``--yes``, CI) it stays open (``contract/store.py: open_readings``), and a run whose
  checks passed says for which reading they passed (:func:`passed_line`), never "Succeeded" alone. The list of the
  runs says it again (:func:`said_of_run`), and so does a later replay of the checks (``contract/store.py``).

:func:`first_line` is the one order of what such a run says first, for every place that says it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, SerializerFunctionWrapHandler, field_validator, model_serializer

from contexer.oneline import drawn, one_line, shorten
from contexer.verification.checks import masked_first

READING_HEADING = "These checks are for one reading of the goal, in a model's words:"
CLOSED_HEADING = "The draft says your correction settled this, in a model's words:"
# What a run says first when its checks passed and nobody was asked which reading of the goal is meant.
PASSED_FOR = "Checks passed for a model's reading of the goal"
# And when its own review holds that a sentence of the goal is not met (``crew/reviewer.py: disputing_note``).
DISPUTED = "Checks passed; the review disputes"
NOBODY_ASKED = "Nobody was asked which is meant."
NOBODY_APPROVED = "No person has approved that."  # of one that a draft says a correction settled
MAX_NAMED = 2  # things the first line names: the reading of the goal is one of them. A longer line is not read
_FIRST_LINE = 100  # characters of the reading in that line; the whole of it is in the report
_HALF_A_ROW = 70  # and of each of two readings that share a row

_ASSUMED = " (assumed without asking"
_CHOSEN = " (your answer to: "
_NOBODY_SAID = re.compile(re.escape(_ASSUMED) + r"(?:; the other reading was: (?P<other>.*))?\)$", re.DOTALL)
# The words above say who decided, in the intent file. In a model's own text they would say it falsely.
_MARKS = re.compile(r"\((?=(?:your answer to|assumed without asking)\b)", re.IGNORECASE)


class Narrowed(BaseModel):
    """The reading of the goal that was taken, the wider one that was left out, and the question between them.

    Each is the drafting model's text, one line of it. ``left_out`` and ``question`` are empty when the model
    named no other reading: the choice is then shown and cannot be asked about.
    """

    model_config = ConfigDict(frozen=True)

    question: str = ""
    taken: str
    left_out: str = ""
    # A person was asked and took this reading.
    chosen: bool = False
    # A draft said that the person's correction settled it, and as what. No person did: open until one approves the
    # checks, whether it was ``chosen`` before or not.
    settled: str = ""

    @field_validator("question", "taken", "left_out", "settled")
    @classmethod
    def _one_line(cls, text: str) -> str:
        return one_line(text)

    @model_serializer(mode="wrap")
    def _what_there_is(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Without ``chosen`` and ``settled`` while neither is so: a key is written when there is something to say."""
        return {key: value for key, value in handler(self).items() if value or key not in ("chosen", "settled")}

    @property
    def can_be_asked(self) -> bool:
        return bool(self.question and self.left_out) and not self.chosen and not self.settled

    def assumption(self) -> str:
        """The line the intent file has while nobody was asked."""
        return f"{self.taken}{_ASSUMED}{f'; the other reading was: {self.left_out}' if self.left_out else ''})"

    def chosen_line(self) -> str:
        """The line it has once the person took this reading."""
        return f"{self.taken}{_CHOSEN}{self.question})"

    def answered(self, said: str) -> str:
        """The correction that ``said`` at the question is, or '' when it takes the first reading.

        ``1`` takes the first, and so does Enter, as the prompt says; ``2`` takes the other; anything else is
        the person's own words.
        """
        said = " ".join(said.split())
        return "" if said in ("", "1") else f"{self.question} {self.left_out if said == '2' else said}"

    def covers(self) -> list[str]:
        """What the checks are for and what they are not for, as they are shown beside them."""
        return [f"covers: {self.taken}", f"does not cover: {self.left_out or 'anything more the goal can ask for'}"]

    def closed_line(self) -> str:
        """What a draft said it was settled as, next to what was asked."""
        return f"{sentence(self.question or self.taken)} Settled as: {sentence(self.settled)}"

    @property
    def reads(self) -> str:
        """What the checks take the goal to mean: the reading that was taken, or what a draft says it was settled as."""
        return self.settled or self.taken

    def nobody(self) -> str:
        """What no person did, for a reading that is open at the end of a run."""
        return NOBODY_APPROVED if self.settled else NOBODY_ASKED

    def also_means(self) -> str:
        if self.settled:
            return f"A model says that a correction settled this: {sentence(self.question or self.taken)}"
        if not self.left_out:
            return "The goal can ask for more than that."
        return f"The goal can also mean: {sentence(self.left_out)}"

    def line(self) -> str:
        """Both readings in one line, for a list."""
        return f"{sentence(self.reads)} {self.also_means()}"

    def halves(self) -> tuple[str, str]:
        """What was covered and what was not, each as a sentence: for a reading a person settled."""
        return sentence(self.taken), sentence(self.left_out or "anything more the goal can ask for")

    def settled_how(self) -> str:
        """Whose words these are and who settled them, for the calm row of a result."""
        return f"a model's words, {'chosen by a person' if self.chosen else 'approved with the checks'}"

    def without(self) -> str:
        taken, left_out = self.halves()
        return f"{taken} Not: {left_out} ({self.settled_how()})"


def without_marks(text: str) -> str:
    """A model's sentence that cannot say who decided it (the words :meth:`Narrowed.chosen_line` and ``assumption`` write)."""
    return _MARKS.sub("(it says: ", text)


def without_unanswered(assumptions: Iterable[str]) -> list[str]:
    """``assumptions`` without the ones taken because nobody was there to ask (the form :meth:`Narrowed.assumption` writes)."""
    return [line for line in assumptions if not _NOBODY_SAID.search(line)]


def says_who_decided(assumption: str) -> bool:
    """Whether ``assumption`` is a line :meth:`Narrowed.assumption` or ``chosen_line`` wrote: a choice between two readings of the goal."""
    return bool(_MARKS.search(assumption))


def taken_out_line(assumptions: Sequence[str]) -> str:
    """What a draft for a correction took out of the assumptions. All of them: a model chose them, and "3 more" would hide one."""
    named = "; ".join(f"«{one_line(masked_first(line))}»" for line in assumptions)
    return f"Of the assumptions, the new draft took out {len(assumptions)}: {named}"


def smaller_choices(assumptions: Iterable[str], narrowed: Sequence[Narrowed]) -> list[str]:
    """What was assumed and leaves nothing of the goal out: not the readings in ``narrowed``, nor what a person chose."""
    apart = {reading.assumption() for reading in narrowed}
    return [line for line in assumptions if line not in apart and _CHOSEN not in line]


def between_two(assumed: Iterable[str]) -> tuple[list[str], int]:
    """(each choice of ``assumed`` that was between two readings, both in one short line; how many others there are).

    The model did not mark these as leaving something out. It may have: a person who reads both sees that, and
    one who reads "3 smaller choices" does not.
    """
    named: list[str] = []
    others = 0
    for line in assumed:
        found = _NOBODY_SAID.search(line)
        if found is None or not found["other"]:
            others += 1
            continue
        taken, other = (shorten(masked_first(text).rstrip(" ."), _HALF_A_ROW) for text in (line[: found.start()], found["other"]))
        named.append(f"{taken}. Not: {other}.")
    return named, others


def is_answered(question: str, said: Iterable[str]) -> bool:
    """Whether a person answered ``question``: a correction or an assumption line in ``said`` holds it, as :class:`Narrowed` writes them."""
    asked = same_words(question)
    return bool(asked) and any(asked in same_words(text) for text in said)


def passed_line(narrowed: Sequence[Narrowed], read_first: Sequence[str] = ()) -> str:
    """What a run whose checks all passed says in place of "Succeeded"; '' when there is nothing a person has to know first.

    ``narrowed`` are the readings no person settled, and ``read_first`` is what a person has to read before
    merging (``crew/to_read.py``), the most important first.
    """
    line = ""
    if narrowed:
        more = f" (and {len(narrowed) - 1} more)" if len(narrowed) > 1 else ""
        line = f"{PASSED_FOR}: {shorten(masked_first(narrowed[0].reads).rstrip(' .'), _FIRST_LINE)}{more}"
    if not read_first:
        return line
    return f"{line or 'Checks passed'} · {read_words(read_first)}: {first_of(read_first, MAX_NAMED - bool(narrowed))}"


def disputed_line(sentence_of_the_goal: str) -> str:
    """``Checks passed; the review disputes: «the sentence»``; '' for no sentence."""
    return f"{DISPUTED}: «{sentence_of_the_goal}»" if sentence_of_the_goal else ""


def first_line(narrowed: Sequence[Narrowed], read_first: Sequence[str] = (), disputed: str = "") -> str:
    """What a run whose checks all passed says in place of "Succeeded", the most serious first; '' when it says "Succeeded"."""
    return disputed_line(disputed) or passed_line(narrowed, read_first)


def left_open_lines(narrowed: Sequence[Narrowed], first: str) -> list[str]:
    """One line for each reading no person settled, under ``first``: the one that line names is not said twice."""
    return [reading.also_means() if n == 0 and first.startswith(PASSED_FOR) else reading.line() for n, reading in enumerate(narrowed)]


def said_of_run(run: Mapping[str, Any]) -> str:
    """What the last screen of a run said in place of "Succeeded", from its ``run.json``; '' when it said that or did not pass.

    The file is in the project, so anything can be in it. What is no reading of a goal says nothing here.
    """
    narrowed, read_first, disputed = run.get("narrowed"), run.get("read_first"), run.get("disputed")
    if run.get("terminal") != "succeeded":
        return ""
    to_read = [one_line(str(item)) for item in read_first] if isinstance(read_first, list) else []
    try:
        readings = [Narrowed.model_validate(reading) for reading in narrowed] if isinstance(narrowed, list) else []
    except ValueError:
        readings, to_read = [], []
    return first_line(readings, to_read, " ".join(drawn(disputed).split()) if isinstance(disputed, str) else "")


def read_words(read_first: Sequence[str]) -> str:
    return f"read {len(read_first)} thing{'' if len(read_first) == 1 else 's'} before merging"


def first_of(items: Sequence[str], most: int = MAX_NAMED) -> str:
    """The first ``most`` of ``items`` in one line, and how many more there are."""
    more = len(items) - most
    return "; ".join(items[:most]) + (f" and {more} more" if more > 0 else "")


def same_words(text: str) -> str:
    """``text`` as it is compared: a full stop more or less is no other reading."""
    return " ".join(text.split()).casefold().rstrip(" .")


def sentence(text: str) -> str:
    """``text`` with a full stop, unless it ends in a mark of its own."""
    return text if text.endswith((".", "!", "?", "…")) else f"{text}."
