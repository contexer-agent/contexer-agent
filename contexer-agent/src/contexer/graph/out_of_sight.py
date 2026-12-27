"""A message that answers a press and stands outside the window, as a note beside a run that passed (#508).

The replay measures it (``verification/sight.py``) and no model has a part in it, so it is a fact. It is no failure: the text
is on the page, and what a check says decides. The coding agent is asked for it in the one repair a review has when the goal
quotes the text and says that it is shown. Any other text is a note for a person, as the app may show all of them there.
After the repair it is a note at most, and it never stands in the place of "Succeeded".
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.coverage import MIN_WORDS, normalised
from contexer.crew.reviewer import ReviewNote
from contexer.verification.checks import CheckResult, OutOfSight

_MOST_NAMED = 2
_MOST_LISTED = 6
_QUOTED = re.compile(r'(?<!\w)"(?=\S)([^"\n]{2,400})(?<=\S)"(?!\w)')
# What says of a quoted text that it is shown: before it ("shows", "with the message"), or after it ("is shown", "appears").
_SHOWS = re.compile(
    r"\b(?:show(?:s|n|ing)?|say(?:s|ing)?|said|tell(?:s|ing)?|told|display(?:s|ed|ing)?|see(?:s|n)?|read(?:s|ing)?|appear(?:s|ed|ing)?"
    r"|warn(?:s|ed|ing)?|explain(?:s|ed|ing)?|answer(?:s|ed|ing)?|messages?|errors?|warnings?|notices?|toast|confirmation)\b",
    re.IGNORECASE,
)
_IS_SHOWN = re.compile(
    r"^\W*(?:then\s+)?(?:(?:is|are|gets?|be|must\s+be|should\s+be)\s+(?:then\s+)?(?:shown|displayed|visible|seen|said)|appears?\b|(?:shows?|comes?|pops?)\s+up\b)",
    re.IGNORECASE,
)
# What takes either back: "does not show", "instead of the message", "is no longer shown", "goes away".
_NOT_SHOWS = re.compile(
    r"\b(?:no|not|never|no\s+longer|without|cannot|\w+n['’]t|instead\s+of|rather\s+than|stops?|removes?)\s+(?:\w+\s+)?$", re.IGNORECASE
)
_IS_NOT_SHOWN = re.compile(
    r"^\W*(?:then\s+)?(?:(?:is|are|was|must|should|may|can|will|does|be)\s+){0,2}"
    r"(?:not|never|no\s+longer|\w+n['’]t|gone|hidden|removed|disappears?|goes?\s+away)\b",
    re.IGNORECASE,
)
# Where what is said of one text ends. Not a colon: `it says why: "..."`.
_PART = re.compile(r"[.!?;]\s|,|\n|\b(?:and|but|then)\b", re.IGNORECASE)


def out_of_sight_notes(goal: str, results: Sequence[CheckResult], *, repair_left: bool = True) -> list[ReviewNote]:
    """What the replays of ``results`` measured, each text once: a note a repair is asked for, and one for a person."""
    facts: dict[tuple[str, str], OutOfSight] = {}
    for fact in (one for result in results if result.passed for one in result.out_of_sight):
        known = facts.get((fact.pressed, fact.text))
        if known is None or fact.away > known.away:
            facts[fact.pressed, fact.text] = fact
    asked = [fact for fact in facts.values() if says_it_is_shown(goal, fact.text)]
    others = [fact for fact in facts.values() if fact not in asked]
    return [_note(some, asked=some is asked, for_person=some is others or not repair_left) for some in (asked, others) if some]


def says_it_is_shown(goal: str, text: str) -> bool:
    """Whether ``goal`` quotes ``text``, or a part of it that is a sentence, and says of the quote that it is shown."""
    said, goal = _bare(text), "\n".join(normalised(line) for line in goal.splitlines())
    shown, end = False, 0
    for quoted in _QUOTED.finditer(goal):
        before, after = goal[end : quoted.start()], goal[quoted.end() :].partition('"')[0]
        listed = end > 0 and re.fullmatch(r"\s*(?:,|,?\s*(?:or|and))\s*", before) is not None  # `says "A" or "B"`
        part = _PART.split(before)[-1]
        says = any(_NOT_SHOWS.search(part[: verb.start()]) is None for verb in _SHOWS.finditer(part))
        shown = _IS_NOT_SHOWN.match(after) is None and ((listed and shown) or says or _IS_SHOWN.match(after) is not None)
        end, words = quoted.end(), _bare(quoted.group(1))
        if shown and words and (words == said or (len(words.split()) >= MIN_WORDS and f" {words} " in f" {said} ")):
            return True
    return False


def _bare(text: str) -> str:
    """The words of ``text``, however it is written: its case and its signs left out."""
    return " ".join(re.findall(r"[\w'’%€$£-]+", normalised(text).casefold()))


def _note(facts: Sequence[OutOfSight], *, asked: bool, for_person: bool) -> ReviewNote:
    lines = [fact.line() for fact in facts]
    named = "; ".join([lines[0], *(line.replace("When", "when", 1) for line in lines[1:_MOST_NAMED])])
    more = f"; and {len(facts) - _MOST_NAMED} more" if len(facts) > _MOST_NAMED else ""
    goal = " The goal says that it is shown." if asked else ""
    return ReviewNote(
        severity="medium",
        category="other",
        source="sight",
        backed=True,
        for_person=for_person,
        explanation=f"{named}{more}. Whoever pressed it does not see it there. The checks pass, as it is on the page.{goal}",
        evidence="\n".join([*lines[:_MOST_LISTED], *([f"and {len(lines) - _MOST_LISTED} more"] if len(lines) > _MOST_LISTED else [])]),
    )
