"""What a goal claims that its checks do not show, read by code from the words of the goal (#327).

Seen in a live run: "let me keep a private note on each opportunity" was delivered with every note under one
``localStorage`` key, so a second user of the same browser read the first one's notes. Every check passed and
the run ended Succeeded: each check runs as one user, and nothing said that this leaves "private" open.

A ``Kind`` is one sort of claim: the words that make it, whether a check shows it, and why the others do not.
``unshown_claims`` returns each part of the goal that makes a claim no check shows. It is worked out whenever
the checks are read (``Contract.unchecked_lines``) and never stored: the goal and the checks an approval
covers say it already, so no hash changes, and a check added by hand takes the part off the list. It refuses
nothing, and it is no gap (``gaps.py``): a gap goes back to the drafting model, which has no second account
to write the check with, so the round would be paid for and close nothing. A kind the check language can
show should have a gap as well, beside its entry here.

Words are read strictly, because a warning on a goal that does not need it teaches people to skip it. "my
list" is how people talk about any list. "my own" counts where it is seen, listed or kept, not where it is
chosen or added ("add my own tags"). A name in quotes is a label. "Per user" beside a number is a statistic.
Its limit is the price: a claim in other words ("confidential", "each salesperson's leads") is not seen.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from contexer.verification.checks import Check, Expectation

_MAX_PART = 160


@dataclass(frozen=True)
class Claim:
    """A part of the goal, in its own words, that no check shows, and why none does."""

    part: str
    why: str

    def line(self) -> str:
        return f'"{self.part}" ({self.why})'


@dataclass(frozen=True)
class Kind:
    """One sort of claim: where a clause of the goal makes it, and whether a check shows that it holds."""

    said: Callable[[str], re.Match[str] | None]
    shown: Callable[[Check], bool]
    why: str


# -- private to one user ----------------------------------------------------------------------------------------

_SEE = r"(?:see|sees|view|views|read|reads|open|opens|access|find|finds)"
_OTHERS = r"(?:other|another|different)\s+(?:users?|people|persons?|members?|customers?|accounts?|visitors?)|others|(?:any|every)(?:one|body)\s+else"
_USERS = r"(?:users?|members?|customers?|people|person|visitors?|shoppers?|patients?|students?|(?:every|any)(?:one|body))"
# What "private" is said of in code and in tools. None of these is a thing a user keeps from another user.
_CODE_NOUNS = (
    r"(?:keys?|methods?|functions?|class(?:es)?|fields?|propert(?:y|ies)|members?|variables?|constants?|constructors?|modules?|packages?"
    r"|registr(?:y|ies)|repo(?:s|sitory|sitories)?|branch(?:es)?|apis?|endpoints?|networks?|subnets?|ips?|beta|equity|browsing|windows?)"
)
# "See my own avatar" says whose it is, not that nobody else sees it.
_NOT_OURS_ALONE = r"(?!\s+(?:avatars?|profile|pictures?|photos?|names?|colou?rs?|pace|ways?|words|devices?)\b)"
_PRIVATE = re.compile(
    rf"(?<!not )(?<!not be )(?<!no longer )(?<!non-)(?<!n't )(?<!n’t )\bprivate(?:ly)?\b(?!\s+{_CODE_NOUNS}\b)"
    rf"|\b(?:only|just)\s+(?:to|for|by)\s+me\b|\bonly\s+me\b"
    rf"|\bonly\s+(?:I|the\s+(?:owner|author|creator|(?:user|person|member)\s+who\s+\w+(?:\s+\w+)?))\s+(?:can|may|should|could)\s+{_SEE}\b"
    rf"|\b(?:(?:no\s*body|no\s+one)\s+else|no\s+other\s+\w+)\s+(?:can|may|should|could)\s+{_SEE}\b"
    rf"|\b(?:{_OTHERS})\s+(?:can\s*not|can['’]?t|must\s+not|may\s+not|should\s+not|shouldn['’]?t|do\s+not|don['’]?t|never)\s+(?:be\s+able\s+to\s+)?{_SEE}\b"
    rf"|\b(?:hidden|kept|invisible)\s+(?:from|to)\s+(?:{_OTHERS})\b|\bnot\s+(?:visible|shown)\s+to\s+(?:{_OTHERS})\b"
    # Whose own: seen, listed or kept. "Add my own tags" is a choice of words, not of who sees them.
    rf"|\b(?:see|view|show|shows|list|lists|keep|keeps|have|has|only|just)\s+(?:(?:me|us)\s+)?(?:(?:only|just)\s+)?my\s+own\b{_NOT_OURS_ALONE}"
    rf"|\b{_USERS}\s+(?:(?:can|may|should|must|will|to)\s+)?(?:only\s+)?(?:see|sees|view|views|have|has|keep|keeps|get|gets)\s+(?:only\s+)?(?:their|his|her)\s+own\b{_NOT_OURS_ALONE}"
    r"|\b(?:kept|saved|stored|separate(?:ly)?|scoped)\s+(?:separately\s+)?(?:per|by|for\s+(?:each|every))[ -](?:user|account|member|person)\b"
    r"|\bper[ -](?:user|account)\b",
    re.IGNORECASE,
)
# "Orders per user" beside one of these is a number, and "at most 5 per user" a limit.
_COUNTED = re.compile(r"\b(?:numbers?|counts?|totals?|sum|averages?|mean|limit\w*|max\w*|most|least|than|charts?|graph|reports?|statistics|usage|cost|price\w*|\d+)\b", re.IGNORECASE)
_NEAR = 25  # characters: "average session length per user"
_PER = re.compile(r"per[ -](?:user|account)", re.IGNORECASE)


def _says_private(clause: str) -> re.Match[str] | None:
    for found in _PRIVATE.finditer(clause):
        if _PER.fullmatch(found.group()) and _COUNTED.search(clause[max(0, found.start() - _NEAR) : found.start()]):
            continue
        return found
    return None


_SIGNS_OUT = re.compile(r"\b(?:sign|log)\s*-?\s*(?:out|off)\b", re.IGNORECASE)
_SIGNS_IN = re.compile(r"\b(?:sign|log)\s*-?\s*in\b", re.IGNORECASE)


def _gone(expectation: Expectation) -> bool:
    return expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)


def _second_user_misses_it(check: Check) -> bool:
    """Whether ``check`` types something, signs out, signs in again and expects what it typed to be gone.

    Signed in again as the same user a correct app still shows it, so such a check can only pass as another.
    """
    names = [
        " ".join(str(v) for v in (step.target.name, step.target.text, step.target.label) if v) if step.target is not None and step.action == "click" else ""
        for step in check.steps
    ]
    out = next((at for at, name in enumerate(names) if _SIGNS_OUT.search(name)), None)
    if out is None or not any(_SIGNS_IN.search(name) for name in names[out + 1 :]):
        return False
    typed = [" ".join(step.value.lower().split()) for step in check.steps[:out] if step.action == "fill" and (step.value or "").strip() and step.value]
    gone = [" ".join((e.target.text or e.target.name or "").lower().split()) for e in check.expect if e.target is not None and _gone(e)]
    return any(value in text for value in typed for text in gone)


KINDS = (
    Kind(_says_private, _second_user_misses_it, "every check runs as one user, so none shows what another user of the app can see"),
)

# -- the parts of a goal -------------------------------------------------------------------------------------------

_CLAUSE_ENDS = re.compile(r"(?<=[.!?])\s+|[;:]\s+|\n+")
_IN_QUOTES = re.compile(r"""(?<!\w)["'`“‘][^"'`“”‘’\n]{1,60}["'`”’](?!\w)""")


def _part(clause: str, found: re.Match[str]) -> str:
    """The clause, or as much of it around the words that make the claim as fits on a line."""
    if len(clause) <= _MAX_PART:
        return clause
    start = max(0, min(found.start() - _MAX_PART // 3, len(clause) - _MAX_PART + 6))
    if start:
        start = clause.find(" ", start, found.start() + 1) + 1 or found.start()
    cut = clause[start : start + _MAX_PART - 6]
    if start + len(cut) < len(clause):
        cut = f"{cut.rsplit(' ', 1)[0]}..."
    return f"...{cut}" if start else cut


def unshown_claims(goal: str, checks: Iterable[Check | None]) -> list[Claim]:
    """Each part of ``goal`` that claims something of ``KINDS`` no check of ``checks`` shows, in order, each once."""
    held: Sequence[Check] = [check for check in checks if check is not None]
    found: list[Claim] = []
    for kind in KINDS:
        if any(kind.shown(check) for check in held):
            continue
        for clause in _CLAUSE_ENDS.split(goal):
            clause = " ".join(clause.split()).rstrip(".!?;:, ")
            # A name in quotes is a label the page shows. Blanked, not cut, so a match keeps its place.
            match = kind.said(_IN_QUOTES.sub(lambda quoted: " " * len(quoted.group()), clause))
            claim = Claim(_part(clause, match), kind.why) if match is not None else None
            if claim is not None and claim not in found:
                found.append(claim)
    return found
