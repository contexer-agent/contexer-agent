"""The reading of the goal the checks are for, when the goal's words can ask for more (#371).

"The borrower can correct the values of a saved loan" can mean all five values or only the amount. The model
that drafts the checks says, in a field of its answer, that the reading it took is the smaller one
(``crew/intent.py: Question.narrows``). No code reads that out of the words. What code does with the mark:

* it is kept in the contract until a person says which reading is meant (:class:`Narrowed`), and is part of what
  is approved, so a later run of the same checks says it too;
* at a terminal the person is asked before the checks are shown (``graph/nodes.py: reading``);
* while nobody has answered, a run whose checks passed says for which reading they passed (:func:`passed_line`),
  and never "Succeeded" alone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from pydantic import BaseModel

READING_HEADING = "These checks are for one reading of the goal:"
# What a run says first when its checks passed and nobody said which reading of the goal is meant.
PASSED_FOR = "Checks passed for this reading of the goal"
IF_THE_OTHER = "If you meant that, say so in the goal and run it again."
MAX_NAMED = 2  # things the first line names: the reading of the goal is one of them. A longer line is not read

_ASSUMED = " (assumed without asking"
_CHOSEN = " (your answer to: "
_NOBODY_SAID = re.compile(re.escape(_ASSUMED) + r"(?:; the other reading was: .*)?\)$", re.DOTALL)


class Narrowed(BaseModel):
    """The reading of the goal that was taken, the wider one that was left out, and the question between them.

    Each is the drafting model's text. ``left_out`` and ``question`` are empty when the model named no other
    reading: the choice is then said and cannot be asked about.
    """

    question: str = ""
    taken: str
    left_out: str = ""

    @property
    def can_be_asked(self) -> bool:
        return bool(self.question and self.left_out)

    def assumption(self) -> str:
        """The line the intent file has while nobody answered."""
        return f"{self.taken}{_ASSUMED}{f'; the other reading was: {self.left_out}' if self.left_out else ''})"

    def chosen(self) -> str:
        """The line it has once the person chose this reading."""
        return f"{self.taken}{_CHOSEN}{self.question})"

    def answered(self, said: str) -> tuple[str, str]:
        """What ``said`` at the question means: (a correction, "") or ("", the assumption line that stands now).

        ``1`` chooses the reading that was taken, ``2`` the other; anything else is the person's own words. An
        empty answer decides nothing, so the reading stays an assumption.
        """
        said = " ".join(said.split())
        if not said:
            return "", self.assumption()
        if said == "1":
            return "", self.chosen()
        return f"{self.question} {self.left_out if said == '2' else said}", ""

    def also_means(self) -> str:
        if not self.left_out:
            return "The goal can ask for more than that."
        return f"The goal can also mean: {_sentence(self.left_out)}"

    def line(self) -> str:
        """Both readings in one line, for a list."""
        return f"{_sentence(self.taken)} {self.also_means()}"


def without_unanswered(assumptions: Iterable[str]) -> list[str]:
    """``assumptions`` without the ones taken because nobody was there to ask (the form :meth:`Narrowed.assumption` writes)."""
    return [line for line in assumptions if not _NOBODY_SAID.search(line)]


def smaller_choices(assumptions: Iterable[str], narrowed: Sequence[Narrowed]) -> list[str]:
    """What was assumed and leaves nothing of the goal out: not the readings in ``narrowed``, nor what a person chose."""
    apart = {reading.assumption() for reading in narrowed}
    return [line for line in assumptions if line not in apart and _CHOSEN not in line]


def is_answered(question: str, said: Iterable[str]) -> bool:
    """Whether a person answered ``question``: a correction or an assumption line in ``said`` holds it, as ``answered`` writes them."""
    asked = _same(question)
    return bool(asked) and any(asked in _same(text) for text in said)


def passed_line(narrowed: Sequence[Narrowed], read_first: Sequence[str] = ()) -> str:
    """What a run whose checks all passed says in place of "Succeeded"; '' when there is nothing a person has to know first.

    ``read_first`` is what they have to read before merging (``crew/to_read.py``), the most important first.
    """
    line = ""
    if narrowed:
        more = f" (and {len(narrowed) - 1} more)" if len(narrowed) > 1 else ""
        line = f"{PASSED_FOR}: {narrowed[0].taken.rstrip(' .')}{more}"
    if not read_first:
        return line
    return f"{line or 'Checks passed'} · {read_words(read_first)}: {first_of(read_first, MAX_NAMED - bool(narrowed))}"


def read_words(read_first: Sequence[str]) -> str:
    return f"read {len(read_first)} thing{'' if len(read_first) == 1 else 's'} before merging"


def first_of(items: Sequence[str], most: int = MAX_NAMED) -> str:
    """The first ``most`` of ``items`` in one line, and how many more there are."""
    more = len(items) - most
    return "; ".join(items[:most]) + (f" and {more} more" if more > 0 else "")


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _same(text: str) -> str:
    return " ".join(text.split()).casefold()
