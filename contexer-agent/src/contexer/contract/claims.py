"""What a goal claims that its checks do not show, read by code from the words of the goal (#327).

Seen in a live run: "let me keep a private note on each opportunity" was delivered with every note under one
``localStorage`` key, so a second user of the same browser read the first one's notes. Every check passed and
the run ended Succeeded: each check runs as one user, and nothing said that this leaves "private" open.

A ``Kind`` is one sort of claim: the words that make it, of which things a check shows it, and why the others do not.
``unshown_claims`` returns each part of the goal that makes a claim no check shows. It is worked out whenever
the checks are read (``Contract.unchecked_lines``) and never stored: the goal and the checks an approval
covers say it already, so no hash changes, and a check added by hand takes the part off the list. It refuses
nothing, and it is no gap (``gaps.py``): a gap goes back to the drafting model, which has no second account
to write the check with, so the round would be paid for and close nothing. A kind the check language can
show should have a gap as well, beside its entry here.

A check shows a claim for the thing it saved and for no other (#379): "my documents are private" is not shown by a
check of a note. The thing is the noun the sentence says it of, and the noun in the name of the field the check typed
into, or of the button that saved it. Where either does not say it ("it is private", a field "Title" beside "Save"),
the sentence stays on the list: a line too many costs less than a part of the goal that nobody looked at.

"Tasks are kept on the server" is the second kind (#318): a check that opens the page again does so in the browser that
saved the task, so an app that writes to ``localStorage`` passes it. Only a ``request`` step reads past that browser. What
such a sentence says is read from a short list of plain forms it has to be in, not from exceptions to a loose one: what
is saved (or "the server" that saves it), the verb, and the place right after it; something seen on another device; or
what other people see of what somebody wrote. A condition ("when it is saved on the server, show...") and a "not" make no claim.

Words are read strictly, because a warning on a goal that does not need it teaches people to skip it. "my
list" is how people talk about any list. "my own" counts where it is seen, listed or kept, not where it is
chosen or added ("add my own tags"). "Private" counts of what a user writes or keeps, not of a room or a key, and
not of a secret of the app itself ("the API key must stay private"), which no second user would show. A
name in quotes is a label, but the word "private" alone in quotes is read. "Billed per user" is a price.
Its limit is the price: a claim in other words ("confidential", "each salesperson's leads") is not seen.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote_plus

from contexer.contract.gaps import plain
from contexer.verification.checks import Check, Expectation, Step, request_parts, whole_words

_MAX_PART = 160


@dataclass(frozen=True)
class Claim:
    """A part of the goal, in its own words, that no check shows, and why none does."""

    part: str
    why: str

    def line(self) -> str:
        return f'"{self.part}" ({self.why})'


@dataclass(frozen=True)
class Said:
    """Where a clause makes a claim, and of which things, each by its noun. None: the clause does not say of what."""

    at: re.Match[str]
    things: tuple[str, ...] = ()


@dataclass(frozen=True)
class Kind:
    """One sort of claim: where a clause of the goal makes it, and the things a check shows it of."""

    said: Callable[[str], Said | None]
    shows: Callable[[Check], set[str]]
    why: str


# -- the thing a phrase is about ------------------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
_JOINED = re.compile(r",|&|/|\b(?:and|or)\b", re.IGNORECASE)
# What follows one of these says more of the noun before it: "the salary of each employee", "a note on a deal".
_AFTER_THE_NOUN = frozenset("of in on for from to at by with about per as that which who whose what i we you they".split())
_NO_NOUN = frozenset(
    "a an the this that these those it its them my your our their his her own all any every each some both everything anything something one"
    " is are be been was were must should shall will would can could may has have need needs also always still then now only just".split()
)
# A word for what holds others. The word before it says of what: "the shopping list", "customer data".
_HOLDS_OTHERS = frozenset(("list", "collection", "history", "data", "record", "entry", "item", "log"))
_SAME = {"doc": "document", "file": "document", "attachment": "document", "picture": "photo", "image": "photo", "favourite": "favorite", "to-do": "todo"}


def _singular(word: str) -> str:
    word = word.lower()
    if len(word) > 4 and word.endswith("ies"):
        word = f"{word[:-3]}y"
    elif word.endswith(("sses", "shes", "ches", "xes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return _SAME.get(word, word)


def _nouns(phrase: str) -> list[str]:
    """The words of ``phrase`` up to what only describes its noun, without the small words: the last one is the noun."""
    found: list[str] = []
    for word in _WORD.findall(re.sub(r"['’]s?(?!\w)", "", phrase)):
        if word.lower() in _AFTER_THE_NOUN and found:
            break
        if word.lower() not in _NO_NOUN and word.lower() not in _AFTER_THE_NOUN:
            found.append(_singular(word))
    return found


def _thing(nouns: Sequence[str]) -> str:
    """The noun of what :func:`_nouns` found, or ''."""
    if not nouns:
        return ""
    return nouns[-2] if nouns[-1] in _HOLDS_OTHERS and len(nouns) > 1 else nouns[-1]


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
    r"|\b(?:is|are|be|stays?|remains?|(?:keeps?|kept|makes?|marks?|marked)(?P<kept>(?:\s+(?!not\b|no\b)[\w'’]+){0,4}))\s+private(?:ly)?(?=\s*(?:$|[,.()!?-]|(?:to|and|so|from|for|by|until|unless)\b))"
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


# What the app holds for itself: that it is private says nothing of who may see it. The address of a server is one, that of a
# person is not.
_SECRETS = frozenset(("key", "token", "secret", "password", "passphrase", "credential", "certificate"))
_ADDRESSES = frozenset(("address", "url", "endpoint", "port", "hostname"))
_MACHINES = frozenset(("server", "host", "api", "database", "db", "backend", "webhook", "service"))
# Before "is private", the words that say it: from the last comma, or the last word that begins another sentence.
_BEGINS = re.compile(r"[,()–—]|\b(?:where|that|which|so|because|when|while|if|but)\b", re.IGNORECASE)
_KEPT_THING = re.compile(rf"\b{_KEPT_THINGS}\b", re.IGNORECASE)
_WHOSE = re.compile(r"\b(?:my|their|his|her)\s+(?:own\s+)?([\w-]+)", re.IGNORECASE)


def _of_the_app(nouns: Sequence[str]) -> bool:
    return nouns[-1] in _SECRETS or (nouns[-1] in _ADDRESSES and not _MACHINES.isdisjoint(nouns))


def _said_private(clause: str, found: re.Match[str]) -> Said | None:
    """The claim with the things it is made of, or None when all of them are secrets of the app."""
    words = found.group().lower()
    if words.startswith("private"):
        return Said(found, (_thing(_nouns(found.group()[len("private") :])),))
    if "private" in words:
        about = found["kept"] or next((part for part in reversed(_BEGINS.split(clause[: found.start()])) if _nouns(part)), "")
        named = [nouns for nouns in map(_nouns, _JOINED.split(about)) if nouns]
        if named and all(map(_of_the_app, named)):
            return None
        return Said(found, tuple(map(_thing, named)))
    return Said(found, _kept_things(clause))


def _kept_things(clause: str) -> tuple[str, ...]:
    """The things ``clause`` names that a user writes or keeps, or else what it says is "my" or "their"."""
    kept = _KEPT_THING.findall(clause) or [whose for whose in _WHOSE.findall(clause) if whose.lower() not in _NO_NOUN]
    return tuple(dict.fromkeys(_thing(_nouns(one)) for one in kept))


def _says_private(clause: str) -> Said | None:
    for found in _PRIVATE.finditer(clause):
        before = clause[max(0, found.start() - 4 * _NEAR) : found.start()]
        per = _PER.search(clause, found.start(), found.end())
        if per is not None and _COUNTED.search(clause[max(0, per.start() - _NEAR) : per.start()]):
            continue
        if "private" in found.group().lower() and (_ABOUT_A_MARK.search(before) or _PRINTED.search(before)):
            continue
        if (said := _said_private(clause, found)) is not None:
            return said
    return None


_SIGNS_OUT = re.compile(r"\b(?:sign|log)\s*-?\s*(?:out|off)\b", re.IGNORECASE)
_SIGNS_IN = re.compile(r"\b(?:(?:sign|log)\s*-?\s*(?:in|up)|register|create\s+(?:an?\s+)?account)\b", re.IGNORECASE)
# Presses that keep a text, by name. Strict here: an unknown name leaves the line on the list, which costs nothing.
_SAVES = re.compile(r"\b(?:save|add|create|submit|post|send|done|ok|update|publish|store|keep|confirm|record|insert|finish)\b|^\W*\+", re.IGNORECASE)
_UPLOADS = re.compile(r"\bupload\b", re.IGNORECASE)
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


# In the name of a field or a button, what is no name of a thing: a part of one ("Note title"), or what is done with it.
_PART_OF_IT = frozenset("title name text content body description detail subject value label message here new".split())
_DONE_WITH_IT = frozenset(
    "save add create submit post send done ok update publish store keep confirm record insert finish upload choose select browse write type enter".split()
)


def _saved_thing(field: str, button: str) -> str:
    """What a check saved, by the name of the field it filled, and by the button when the field does not say it; or ''."""
    for name in (field, button):
        nouns = _nouns(name)
        while nouns and nouns[-1] in _PART_OF_IT:
            nouns.pop()
        if nouns and nouns[-1] not in _DONE_WITH_IT:
            return _thing(nouns)
    return ""


def _what_was_saved(steps: Sequence[Step]) -> list[tuple[str, str]]:
    """Each text ``steps`` type and then save, or name of a file they upload, folded, with what it is a text of."""
    found: list[tuple[str, str]] = []
    for at, step in enumerate(steps):
        if step.action not in ("fill", "upload"):
            continue
        by = next((later for later in steps[at + 1 :] if _keeps(later) or (step.action == "upload" and later.action == "click" and _UPLOADS.search(_named(later)))), None)
        if by is not None:
            value = PurePosixPath(step.value or "").name if step.action == "upload" else step.value
            found.append((_folded(value), _saved_thing(_named(step), _named(by))))
    return found


def _says(text: str, value: str) -> bool:
    """Whether ``text`` says ``value``: whole words of it, and long enough to be this text and no other. "1" is in "Error 401"."""
    return value == text or (len(value) > 2 and whole_words(value).search(text) is not None)


def _a_second_user_misses(check: Check) -> set[str]:
    """What ``check`` saves, signs out, signs in as somebody else and expects to be gone: the things, by name.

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
        return set()
    first = [one for one in entered if one[0] < out]
    if not first or entered[-1][0] < out or entered[-1][1] & first[-1][1]:
        return set()
    since = check.steps[first[-1][0] + 1 : out]
    if any(step.action == "click" and _TAKES_AWAY.search(_named(step)) for step in since):
        return set()  # it may be gone for the first user too
    gone = [_folded(e.target.text or e.target.name) for e in check.expect if e.target is not None and _gone(e)]
    return {thing for value, thing in _what_was_saved(since) if value and thing and any(_says(text, value) for text in gone)}


# -- kept on the server, for other devices or other people --------------------------------------------------------

_DATABASE = r"(?:databases?|db|sqlite3?|postgres(?:ql)?|mysql|mariadb|mongo(?:db)?|supabase|firebase|firestore|redis|dynamodb)"
_SERVER = rf"(?:servers?|back-?end|cloud|{_DATABASE})"
_WHICH = r"(?:(?:the|a|an|our|my|your|its|one|some|shared|central|real|remote|same|sql|relational|app['’]s|project['’]s|existing|sqlite|postgres(?:ql)?|mysql|supabase|firebase)\s+){0,4}"
# The place ends the thought there. "On the server log" and "the database page" are about something else.
_ENDS = r"(?=\s*(?:$|[,.()!?–—-]|(?:and|so|not|or|with|when|for|as|after|instead|rather|that|which|while|too|until|per|by|using|through|under|immediately|automatically)\b))"
_NOT_WORD = r"(?!(?:no|not|never|nothing|without|or|but)\b)"
_A_FEW = rf"(?:{_NOT_WORD}[\w'’/-]+,?\s+){{0,7}}?"
_KEPT = r"(?:kept|saved|stored|persisted|held|written|recorded|remembered|synced|synchroni[sz]ed)"
_KEEPS = r"(?:saves?|stores?|persists?|syncs?|synchroni[sz]es?)"
_MAY_BE = r"(?:(?:also|all|always|now|then|both|instead|automatically|safely|permanently)\s+)?"
_ON_IT = rf"(?:(?:on|in|into|to|by|with)\s+{_WHICH}{_SERVER}{_ENDS}|server-?side\b)"
# Who does it, or what begins the order to do it: the start of the clause, a comma, or one of these words.
_BEGINS_AN_ORDER = (
    r"(?:^(?:[-*+•#]\s+|\d{1,3}[.)]\s+)?(?:please\s+)?|,\s+|\b(?:and|but|then|must|should|will|can|lets?\s+(?:me|us|users?|people|them)|i|users?|people|please|app)\s+"
    r"|\bmakes?\s+(?:the|my|our|a|an)\s+(?:[\w'’-]+\s+){1,3}?|\b(?:button|form|want|wants|need|needs|has|have|me|able|way)\s+to\s+)" + _MAY_BE
)
_KEPT_ON_A_SERVER = re.compile(
    rf"\b(?:is|are|be|been|gets?|stays?|with(?:\s+[\w'’-]+){{1,3}}?)\s+{_MAY_BE}{_KEPT}\s+{_A_FEW}{_ON_IT}"
    rf"|{_BEGINS_AN_ORDER}(?:(?:save|store|persist|sync|synchroni[sz]e)\s+(?P<order>{_A_FEW}){_ON_IT}|keep\s+(?P<keep>{_A_FEW})(?:on|in)\s+{_WHICH}{_SERVER}{_ENDS})"
    rf"|\b(?:stores|saves|persists|syncs|writes)\s+(?P<does>{_A_FEW}){_ON_IT}"
    rf"|\b(?:server|back-?end|database)\s+(?:(?:must|should|will|also|always)\s+){{0,2}}(?:keeps?|remembers?|holds?|{_KEEPS})\s+(?P<holds>(?:{_NOT_WORD}[\w'’-]+\s*){{1,3}})"
    rf"|\b(?:use|using|with|backed\s+by|in)\s+{_WHICH}{_DATABASE}\s+to\s+(?:keep|save|store|persist)\s+(?P<use>(?:{_NOT_WORD}[\w'’-]+\s*){{1,3}})"
    rf"|\b(?:with|backed\s+by)\s+{_WHICH}{_DATABASE}(?=\s*(?:$|[,.]))",
    re.IGNORECASE,
)
_DEVICE = r"(?:devices?|computers?|browsers?|phones?|laptops?|tablets?|machines?|pcs?)"
_THERE = r"(?:see|sees|find|finds|read|continue|there|available|appears?|have|get|gets)"
_ELSEWHERE = re.compile(
    rf"\b{_THERE}\s+{_A_FEW}(?:on|from|in)\s+(?:my\s+other|another|a\s+(?:second|different)|any\s+other|other)\s+{_DEVICE}\b"
    rf"|\b(?:on|from)\s+(?:my\s+other|another|a\s+(?:second|different)|any\s+other)\s+{_DEVICE}(?:\s+(?:and|too)|\s*,)\s+(?:[\w'’-]+,?\s+){{0,5}}?{_THERE}\b"
    rf"|\b(?:sync\w*|synchroni[sz]\w*|saved|kept|stored|shared|the\s+same)\s+{_A_FEW}(?:across|between|on|to|with|from)\s+(?:(?:all|my|other|their|both|every|any|multiple|different|several|your)\s+){{0,2}}{_DEVICE}\b"
    rf"|\b{_THERE}\s+(?:my|their|his|her|our)\s+{_A_FEW}(?:on|from|across)\s+(?:any|all|every|both)\s+(?:(?:my|their|our|of|other)\s+){{0,2}}{_DEVICE}\b"
    rf"|\b{_THERE}\s+{_A_FEW}on\s+(?:my|the|a)\s+{_DEVICE}\s+and\s+(?:on\s+)?(?:(?:my|the|a)\s+)?{_DEVICE}\b"
    rf"|\b(?:my|their|our)\s+(?:[\w'’-]+\s+){{1,2}}(?:is|are)\s+(?:available|there|synced)\s+(?:on|from|across)\s+(?:any|all|every|both)\s+(?:(?:my|their|our|of)\s+){{0,2}}{_DEVICE}\b",
    re.IGNORECASE,
)
_PERSONS = r"(?:people|persons?|users?|visitors?|members?|customers?|players?|teammates?|colleagues?|accounts?)"
_ANYBODY = rf"(?:(?:another|other|all\s+(?:the\s+)?other|every\s+other)\s+{_PERSONS}|every(?:one|body)(?:\s+else)?|(?:my|the)\s+(?:whole\s+|entire\s+)?(?:team|family|class|teammates|colleagues|friends))"
# What they see is what somebody wrote, not what the app shows everybody: "my comment", "the notes I add", "the same list".
_WRITTEN = r"(?:my|what\s+I|it|them|each\s+other['’]s|the\s+(?:same|new)\s+\w+|(?:the|any|every)\s+\w+\s+(?:that\s+)?I)\b"
_FOR_OTHERS = re.compile(
    rf"\b{_ANYBODY}\s+(?:(?:can|will|should|must|may|also|then|immediately)\s+){{0,3}}(?:see|sees|read|reads|find|finds|view|views|get|gets)\s+{_WRITTEN}"
    rf"|\b(?:visible|shown|available)\s+(?:to|for)\s+(?:another|other|all\s+(?:the\s+)?other)\s+{_PERSONS}\b"
    rf"|\b(?:{_KEPT}\s+for|shared\s+(?:with|between|among|by))\s+(?:{_ANYBODY}|(?:all|the)\s+{_PERSONS})\b",
    re.IGNORECASE,
)
# Of what comes before the claim, in the same sentence part: a "not", or a word that makes it a condition of something else.
_STARTS_AGAIN = re.compile(r"[,()–—]|\b(?:but|so|and|then|where)\b", re.IGNORECASE)
_NEGATES = re.compile(r"\b(?:no|not|never|nothing|none|nobody|without|cannot|avoid|instead\s+of|stop|fail(?:s|ed)?|unable)\b|n['’]t\b", re.IGNORECASE)
_ON_CONDITION = re.compile(r"\b(?:when|if|once|until|after|before|while|unless|whether)\s+(?:(?:it|they|this|that)|(?!.*\b(?:it|they|this|that)\s*$)(?:[\w'’-]+\s+){0,3}[\w'’-]*)\s*$", re.IGNORECASE)


def _says_kept_on_a_server(clause: str) -> Said | None:
    for form in (_KEPT_ON_A_SERVER, _ELSEWHERE, _FOR_OTHERS):
        at = 0
        while (found := form.search(clause, at)) is not None:
            at = found.start() + 1  # one inside it may hold: "when I save a note, store it on the server"
            before = clause[max(0, found.start() - 4 * _NEAR) : found.start()]
            # A claim that begins at a comma or a "but" is not under what stands before it: "not in the browser but ...".
            part = "" if found.group().lower().startswith((",", "but ")) else _STARTS_AGAIN.split(before)[-1]
            if _NEGATES.search(part) or _NEGATES.search(found.group()) or (form is not _ELSEWHERE and _ON_CONDITION.search(part)):
                continue
            about = next(filter(None, found.groupdict().values()), "") if form is _KEPT_ON_A_SERVER else ""
            if not about and form is _KEPT_ON_A_SERVER:
                with_it = re.match(r"with\s+(.+?)\s+" + _KEPT, found.group(), re.IGNORECASE)
                about = with_it.group(1) if with_it else next((one for one in reversed(_BEGINS.split(before)) if _nouns(one)), "")
            if about:
                return Said(found, tuple(filter(None, (_thing(_nouns(one)) for one in _JOINED.split(about)))))
            return Said(found, _kept_things(clause))
    return None


def _read_past_the_browser(check: Check) -> set[str]:
    """What ``check`` saves on a page and then finds in the answer to a GET: the things, by name. The answer came from the app's server.

    The text has to be one the check typed and saved before it asked, and not one it sent in the address, which an
    answer may repeat. ``status`` says only that the app answered.
    """
    asked = next((at for at in range(len(check.steps) - 1, -1, -1) if check.steps[at].action == "request"), None)
    if asked is None:
        return set()
    method, path = request_parts(check.steps[asked].value or "")
    if method != "GET":
        return set()
    sent = _folded(unquote_plus(path))
    texts = [_folded(text) for e in check.expect if e.kind == "body" for text in (e.equals, e.contains) if text]
    saved = _what_was_saved(check.steps[:asked])
    return {thing for value, thing in saved if value and thing and value not in sent and any(_says(text, value) for text in texts)}


KINDS = (
    Kind(_says_private, _a_second_user_misses, "every check runs as one user, so none shows what another user of the app can see"),
    Kind(_says_kept_on_a_server, _read_past_the_browser, "no check reads it outside the browser that saved it, so an app that keeps it only in that browser passes too"),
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
    """Each part of ``goal`` that claims something of ``KINDS`` no check of ``checks`` shows, in order, each once.

    A part is shown when it says of what it claims that, and the checks show it of each of those things. One that
    claims two things is one line with both reasons.
    """
    held: Sequence[Check] = [check for check in checks if check is not None]
    shown = [{thing for check in held for thing in kind.shows(check)} for kind in KINDS]
    found: dict[str, Claim] = {}
    for clause in _CLAUSE_ENDS.split(plain(goal).replace("\r\n", "\n")):
        clause = " ".join(clause.split()).rstrip(".!?;:, ")
        # A name in quotes is a label the page shows. Blanked, not cut, so a match keeps its place. The word "private"
        # alone in quotes is read as the word: what stands around it says whether it is a label.
        bare = _QUOTED_PRIVATE.sub(lambda quoted: f"{quoted.group(1)}  ", clause)
        bare = _IN_QUOTES.sub(lambda quoted: " " * len(quoted.group()), bare)
        open_still: list[tuple[Said, str]] = []
        for kind, things in zip(KINDS, shown):
            said = kind.said(bare)
            if said is not None and not (said.things and things.issuperset(said.things)):
                open_still.append((said, kind.why))
        if open_still:
            found.setdefault(clause, Claim(_part(clause, open_still[0][0].at), "; ".join(why for _said, why in open_still)))
    return list(found.values())
