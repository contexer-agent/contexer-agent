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
chosen or added ("add my own tags"). "Private" counts of what a user writes or keeps, not of a room or a key. A
name in quotes is a label, but the word "private" alone in quotes is read. "Billed per user" is a price.
Its limit is the price: a claim in other words ("confidential", "each salesperson's leads") is not seen.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from contexer.contract.gaps import plain
from contexer.verification.checks import Check, Expectation, Step, whole_words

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
# What a user writes or keeps. "Private" before one of these is about who may see it; before a room, a lesson, a tour
# or a key it is another word, so only these count (silence when it is not sure).
_KEPT_THINGS = (
    r"(?:notes?|notebooks?|journals?|diar(?:y|ies)|entr(?:y|ies)|drafts?|messages?|chats?|comments?|posts?|lists?|tasks?|to-?dos?|bookmarks?"
    r"|favou?rites|documents?|docs?|files?|folders?|photos?|albums?|recipes?|wish\s?lists?|collections?|boards?|reminders?|records?|orders?"
    r"|invoices?|expenses?|budgets?|goals|bookings|appointments?|results|scores|grades?|history|data|logs?|memos?|highlights?|annotations?|playlists?|feedback)"
)
# "A badge on private posts" and "a filter for private notes" are about a mark or a view.
_MARK = r"(?:badges?|labels?|icons?|tags?|tabs?|filters?|toggles?|counts?|number|price|cost)"
# "See my own avatar" says whose it is, not that nobody else sees it.
_NOT_OURS_ALONE = r"(?!\s+(?:avatars?|profile|pictures?|photos?|names?|colou?rs?|pace|ways?|words|devices?)\b)"
_PRIVATE = re.compile(
    rf"(?<!not )(?<!no longer )(?<!non-)\bprivate\s+(?:(?!or\b|and\b)\w+\s+)?{_KEPT_THINGS}\b(?!\s+(?:{_MARK}|forms?|pages?)\b)"
    r"|\b(?:is|are|be|stays?|remains?|(?:keeps?|kept|makes?|marks?|marked)(?:\s+(?!not\b|no\b)[\w'’]+){0,4})\s+private(?:ly)?(?=\s*(?:$|[,.()!?-]|(?:to|and|so|from|for|by|until|unless)\b))"
    rf"|\b(?:only|just)\s+(?:to|for|by)\s+me\b|\bonly\s+me\b"
    rf"|\bonly\s+(?:I|the\s+(?:owner|author|creator|(?:user|person|member)\s+who\s+\w+(?:\s+\w+)?))\s+(?:can|may|should|could)\s+{_SEE}\b"
    rf"|\b(?:(?:no\s*body|no\s+one)\s+else|no\s+other\s+\w+)\s+(?:can|may|should|could)\s+{_SEE}\b"
    rf"|\b(?:no\s*body|no\s+one)\s+else\s+{_SEE}\b"
    r"|\b(?:visible|shown|available)\s+only\s+to\s+the\s+(?:owner|author|creator|(?:user|person|member)\s+who)\b"
    rf"|\b(?:{_OTHERS})\s+(?:can\s*not|can['’]?t|must\s+not|may\s+not|should\s+not|shouldn['’]?t|do\s+not|don['’]?t|never)\s+(?:be\s+able\s+to\s+)?{_SEE}\b"
    rf"|\b(?:hidden|kept|invisible)\s+(?:from|to)\s+(?:{_OTHERS})\b|\b(?:not|never)\s+(?:be\s+)?(?:visible|shown|accessible)\s+to\s+(?:{_OTHERS})\b"
    rf"|\b(?:can\s*not|can['’]?t|must\s+not|may\s+not|should\s+not|never)\s+{_SEE}\s+(?:another|other)\s+{_USERS}['’]"
    # "Only their own" says it of anybody: teachers, patients.
    rf"|\b{_SEE}\s+only\s+(?:their|his|her|my)\s+own\b{_NOT_OURS_ALONE}"
    rf"|\bonly\s+{_SEE}\s+(?:their|his|her|my)\s+own\b{_NOT_OURS_ALONE}"
    rf"|\bshow(?:s|n)?\s+(?:\w+\s+)?(?:only\s+their\s+own\b{_NOT_OURS_ALONE}|their\s+own\s+{_KEPT_THINGS}\s+only\b)"
    # Whose own: seen, listed or kept. "Add my own tags" is a choice of words, not of who sees them.
    rf"|\b(?:see|view|show|shows|list|lists|keep|keeps|have|has|only|just)\s+(?:(?:me|us)\s+)?(?:(?:only|just)\s+)?my\s+own\b{_NOT_OURS_ALONE}"
    rf"|\b{_USERS}\s+(?:(?:can|may|should|must|will|to)\s+)?(?:only\s+)?(?:see|sees|view|views|have|has|keep|keeps|get|gets)\s+(?:only\s+)?(?:their|his|her)\s+own\b{_NOT_OURS_ALONE}"
    r"|\b(?:kept|saved|stored|separate(?:ly)?|scoped)\s+(?:separately\s+)?(?:per|by|for\s+(?:each|every))[ -](?:user|account|member|person)\b"
    rf"|\b(?:{_KEPT_THINGS}|is|are)\s+per[ -](?:user|account)\b"
    rf"|\b(?:an?|own|separate)\s+per-(?:user|account)\s+(?!\w+\s+{_MARK}\b)(?:theme|settings?|{_KEPT_THINGS})\b",
    re.IGNORECASE,
)
# "Orders per user" beside one of these is a number, and "at most 5 per user" a limit.
_COUNTED = re.compile(r"\b(?:numbers?|counts?|totals?|sum|averages?|mean|limit\w*|max\w*|most|least|than|charts?|graph|reports?|statistics|usage|cost|price\w*|\d+)\b", re.IGNORECASE)
_NEAR = 25  # characters: "average session length per user"
_PER = re.compile(r"\bper[ -](?:user|account)\b", re.IGNORECASE)
# What stands before "private" when the clause is about a mark, a view, or words the page prints.
_ABOUT_A_MARK = re.compile(rf"\b{_MARK}\s+(?:\w+\s+){{0,2}}$", re.IGNORECASE)
_PRINTED = re.compile(r"\b(?:says?|saying|states?|stating|explains?|explaining|mentions?|promis\w+|tells?|reads)\b", re.IGNORECASE)


def _says_private(clause: str) -> re.Match[str] | None:
    for found in _PRIVATE.finditer(clause):
        before = clause[max(0, found.start() - 4 * _NEAR) : found.start()]
        per = _PER.search(clause, found.start(), found.end())
        if per is not None and _COUNTED.search(clause[max(0, per.start() - _NEAR) : per.start()]):
            continue
        if "private" in found.group().lower() and (_ABOUT_A_MARK.search(before) or _PRINTED.search(before)):
            continue
        return found
    return None


_SIGNS_OUT = re.compile(r"\b(?:sign|log)\s*-?\s*(?:out|off)\b", re.IGNORECASE)
_SIGNS_IN = re.compile(r"\b(?:(?:sign|log)\s*-?\s*(?:in|up)|register|create\s+(?:an?\s+)?account)\b", re.IGNORECASE)
# Presses that keep a text, by name. Strict here: an unknown name leaves the line on the list, which costs nothing.
_SAVES = re.compile(r"\b(?:save|add|create|submit|post|send|done|ok|update|publish|store|keep|confirm|record|insert|finish)\b|^\W*\+", re.IGNORECASE)
_TAKES_AWAY = re.compile(r"\b(?:delete|remove|clear|discard|erase|undo|archive|trash|cancel)\b", re.IGNORECASE)
_SECRET = re.compile(r"\b(?:password|passcode|pin|code)\b", re.IGNORECASE)


def _gone(expectation: Expectation) -> bool:
    return expectation.kind == "hidden" or (expectation.kind == "count" and expectation.max == 0)


def _folded(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _named(step: Step) -> str:
    return " ".join(str(v) for v in (step.target.name, step.target.text, step.target.label, step.target.placeholder) if v) if step.target is not None else ""


def _keeps(step: Step) -> bool:
    return (step.action == "press" and _folded(step.value) == "enter") or (step.action == "click" and _SAVES.search(_named(step)) is not None)


def _second_user_misses_it(check: Check) -> bool:
    """Whether ``check`` signs in, saves something, signs out, signs in as somebody else and expects what it saved to be gone.

    Both names have to be typed by the check and differ. For the same user a correct app still shows it, and who
    the first user was is not known here when the check starts signed in, so neither shows anything about another user.
    """
    entered: list[tuple[int, frozenset[str]]] = []  # each sign-in: its place, and what was typed for it but the password
    typed: list[str] = []
    out: int | None = None
    for at, step in enumerate(check.steps):
        name = _named(step)
        if step.action == "fill" and _folded(step.value) and not _SECRET.search(name):
            typed.append(_folded(step.value))
        elif step.action == "click" and _SIGNS_OUT.search(name):
            out, typed = (at if entered else out), []
        elif step.action == "click" and _SIGNS_IN.search(name) and typed:
            entered.append((at, frozenset(typed)))
            typed = []
    if out is None or len(entered) < 2:
        return False
    first = [one for one in entered if one[0] < out]
    if not first or entered[-1][0] < out or entered[-1][1] & first[-1][1]:
        return False
    since = check.steps[first[-1][0] + 1 : out]
    if any(step.action == "click" and _TAKES_AWAY.search(_named(step)) for step in since):
        return False  # it may be gone for the first user too
    saved = [_folded(s.value) for at, s in enumerate(since) if s.action == "fill" and any(_keeps(later) for later in since[at + 1 :])]
    gone = [_folded(e.target.text or e.target.name) for e in check.expect if e.target is not None and _gone(e)]
    # Whole words of the text, and long enough to be this text and no other: "1" is in "Error 401".
    return any(value == text or (len(value) > 2 and whole_words(value).search(text)) for value in saved if value for text in gone)


KINDS = (
    Kind(_says_private, _second_user_misses_it, "every check runs as one user, so none shows what another user of the app can see"),
)

# -- the parts of a goal -------------------------------------------------------------------------------------------

# A line break alone does not end a clause: an issue wraps its lines. A blank line, a list mark or a capital after it does.
_CLAUSE_ENDS = re.compile(r"(?<=[.!?])\s+|[;:]\s+|\n(?=[ \t]{0,20}(?:\n|[-*+•#]|\d{1,3}[.)]|[A-Z][a-z]))")
_QUOTED_PRIVATE = re.compile(r"""["'`“‘](private)["'`”’]""", re.IGNORECASE)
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
        for clause in _CLAUSE_ENDS.split(plain(goal).replace("\r\n", "\n")):
            clause = " ".join(clause.split()).rstrip(".!?;:, ")
            # A name in quotes is a label the page shows. Blanked, not cut, so a match keeps its place. The word "private"
            # alone in quotes is read as the word: what stands around it says whether it is a label.
            bare = _QUOTED_PRIVATE.sub(lambda quoted: f"{quoted.group(1)}  ", clause)
            match = kind.said(_IN_QUOTES.sub(lambda quoted: " " * len(quoted.group()), bare))
            claim = Claim(_part(clause, match), kind.why) if match is not None else None
            if claim is not None and claim not in found:
                found.append(claim)
    return found
