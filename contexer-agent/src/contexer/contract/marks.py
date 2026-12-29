"""What a goal says in plain words of the mark a control gives an item: which items a filter keeps, and which come first.

"Pin" makes pinned entries. "Pinned entries are listed before the others" says where they go, and "Pinned only" what is left.
A flag that no correct app passes a check stands on such a sentence, and it makes the drafting model replace the check. So a
sentence is read only in the few forms below, word for word, and any other says nothing. Two versions that looked for the words
and listed the exceptions told right checks that they were wrong: "First add a 'Star' button", "for the first time", "Overdue
tasks come first" beside "Complete task", "the books I have not read" beside "Mark as read". What is lost is a flag on a wrong
check whose goal says it in other words; such a check fails in the replay, and a person sees why.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# "Mark as done", "Add to favourites", "Make urgent": the mark is what follows. Else it is the first word: "Pin entry".
_GIVES = frozenset("mark set make flag tag toggle add give put".split())
_BESIDE = frozenset("a an the as to my your is it this".split())
# A control with one of these takes something away, or moves an item, or has an opposite that a goal can mean instead.
_NO_MARK = frozenset(
    "not no never undo remove delete clear move show hide list view open edit save cancel close new out low lower less down up reopen restore vote".split()
)
_MARK = "§"  # stands before the word of a sentence that names the mark, and "§=" where that is the word itself

_WORD = re.compile(r"[a-z0-9]+(?:['’-][a-z0-9]+)*|[.!?;:,()\n]", re.IGNORECASE)
_ENDS = frozenset(".!?;:,()\n")


def mark_of(control: str) -> list[str]:
    """The words for what ``control`` makes of an item, by its name without the item's: "pin" for "Pin entry", "done" for "Mark
    as done". None where the name does not say it."""
    words = re.findall(r"[a-z]+", control.lower())
    if not words or _NO_MARK & set(words) or any(len(word) > 4 and word.startswith("un") for word in words):
        return []  # an item is "unread" as it comes
    if words[0] not in _GIVES:
        return words[:1] if len(words[0]) > 2 else []
    said = words[words.index("as") + 1 :] if "as" in words else words[1:]
    return [word for word in said if word not in _BESIDE and word != "list"]


def form_of(key: str, word: str) -> bool:
    """Whether ``word`` is ``key`` or a form of it: "pinned" and "pins" of "pin", "applied" of "apply", "favourites" of "favourite"."""
    stem = key[:-1] if key[-1] in "ey" and len(key) > 3 else key
    return re.fullmatch(rf"{re.escape(stem)}(?:{re.escape(stem[-1])}?(?:ed|ing)|i?e[ds]|e|y|s)?", word.lower()) is not None


def _read(text: str, mark: Sequence[str]) -> list[str]:
    """The words of ``text`` and its marks of punctuation, with one word and a sign for those side by side that name all of ``mark``."""
    found: list[str] = []
    words = [word.lower() for word in _WORD.findall(text)]
    at = 0
    while at < len(words):
        end = at
        while end < len(words) and any(form_of(key, words[end]) for key in mark):
            end += 1
        if end > at and all(any(form_of(key, word) for word in words[at:end]) for key in mark):
            found.append(f"{_MARK}{'=' if words[at:end] == list(mark) else ''}{words[end - 1]}")
            at = end
        else:
            found.append(words[at])
            at += 1
    return found


def _clauses(words: Sequence[str]) -> list[str]:
    """The parts between two marks of punctuation, each as its words with a space between."""
    found: list[list[str]] = [[]]
    for word in words:
        if word in _ENDS:
            found.append([])
        else:
            found[-1].append(word)
    return [" ".join(clause) for clause in found if clause]


# -- the forms in which a goal puts the marked items first ----------------------------------------------------------
# Each is compared with a part of a sentence from its beginning on: "pinned entries are shown at the top" and not "the number of
# pinned entries is shown at the top".

# What an item is called here: a word for several, and none for a part of the page and no verb.
_THINGS = (
    r"(?!(?:tab|filter|button|label|heading|count|counter|total|number|box|checkbox|column|section|list|view|badge|icon|toggle|option|menu|form|field|statistic|stat)e?s\b"
    r"|(?:is|was|has|does|goes|gets|comes|puts|shows|lists|moves|always|stays|appears|needs|makes|keeps|opens|jumps|scrolls|sorts|this|its)\b)(?:[\w'-]*[^\Ws]s|people)"
)
_THING = r"(?!(?:form|copy|message|counter|count|number|page|view|dialog|banner|cursor|cart|total|tab|filter|list|heading|button|next|first|last|new|newest|other)\b)[\w'-]+"
_A = r"(?:(?:the|a|an|that|this|each|every|any|my) )?"
_LISTS = "show|shows|list|lists|display|displays|put|puts|keep|keeps|make|makes"
_ARE = r"(?:(?:are|be|to be|stay|remain|come|go|get|appear|should|must|will|shall|always|then|also|still|now|shown|listed|displayed|placed|kept|put|moved|move|jump|rise|float|sit|up|right) )"
_IS = r"(?:(?:is|be|stays|remains|comes|goes|gets|appears|should|must|will|shall|always|then|also|still|now|shown|listed|displayed|placed|kept|put|moved|moves|jumps|rises|floats|sits|up|right|show up|shows up) )"
_PLACE = (
    r"(?:(?:first|(?:at|to|on) (?:the )?(?:very )?top(?: of (?:the |my |its )?(?:list|page|table|screen))?)(?= (?:and|then|in|on|so|when|while|with|even|also|again|after|until|followed)\b|$)"
    r"|(?:before|above) (?:(?:the|all|any|every|of) )*(?:others?|rest|remaining|everything|un\w+)\b)"
)
_MARKED, _BARE = rf"{_MARK}(?!=)[\w'-]+", rf"{_MARK}=[\w'-]+"
_ALONE = rf"{_MARK}=?[\w'-]*(?:s|ed)"  # "favourites", "the pinned"
_LEAD = r"(?:(?:and|then|so|that|also|with|i|want|would|like|always|the|all|any|every|each|my) )*"
_FORMS = tuple(
    re.compile(form)
    for form in (
        # Pinned entries are listed first; urgent tasks are at the top; favourites come first.
        rf"{_LEAD}(?:(?:{_MARKED}|{_BARE}) {_THINGS}|{_ALONE}) {_ARE}+{_PLACE}",
        # Show the pinned ones first; pinned entries before the others.
        rf"{_LEAD}(?:{_LISTS}) {_LEAD}(?:(?:{_MARKED}|{_BARE}) {_THINGS}|{_ALONE}) {_PLACE}",
        rf"{_LEAD}(?:{_MARKED} {_THINGS}|{_ALONE}) {_PLACE}",
        # Entries that I pinned come first; tasks marked as urgent are at the top; notes with a star go first.
        rf"{_LEAD}(?:(?:{_LISTS}) {_LEAD})?{_THINGS} (?:(?:that|which|i|you|we|they|are|were|have|had|been|got|get|marked|as|with|a|an) )+{_MARK}=?[\w'-]+ {_ARE}+{_PLACE}",
        # First the pinned entries, then the rest.
        rf"(?:(?:{_LISTS}|and|then) )*first (?:(?:come|go|are|show|list) )?(?:(?:the|all|my) )*(?:{_MARKED} {_THINGS}|{_ALONE})(?= (?:and|then|in|on|so|when|while|with|followed)\b|$)",
        # 'Pin' moves the entry to the top; the "Pin" button puts it first; pinning an entry moves it to the top.
        rf"(?:(?:the|a|an|and|then|so|that|also|clicking|pressing|with|on|button) )*{_MARK}=?[\w'-]+ (?:button )?(?:move|moves) (?:it|them|{_A}{_THING}) (?:up )?{_PLACE}",
        rf"(?:(?:the|a|an|and|then|so|that|also|clicking|pressing|with|on|button) )*{_MARK}=?[\w'-]+ (?:button )?(?:put|puts|bring|brings|send|sends) (?:it|them|the {_THING}) (?:up )?{_PLACE}",
        rf"(?:(?:the|a|an|and|then|so|that|also|clicking|pressing) )*{_MARK}=?[\w'-]+ (?:on )?(?:(?:the|a|an|that|this|each|every|any|my) (?:[\w'-]+ )?{_THING}) (?:moves|puts|brings|sends) it (?:up )?{_PLACE}",
        # Add a "Pin" button that moves the entry to the top.
        rf"(?:[\w'-]+ )*{_BARE} button (?:that|which|to) moves? (?:it|them|{_A}{_THING}) (?:up )?{_PLACE}",
        # When I open the page the pinned entries come first.
        rf"(?:when|if|after|once) (?:[\w'-]+ )*the {_MARKED} {_THINGS} {_ARE}+{_PLACE}",
    )
)
# One item is marked, "pin an entry" or "an entry is pinned", and then "it": in the same part or in the next one.
_ONE_IS = rf"(?:with (?:a|the) {_BARE} button|{_MARK}=?[\w'-]+(?: (?:marks )?(?:it|{_A}{_THING}))?|{_A}{_THING} (?:is|gets|was|has been) {_MARK}=?[\w'-]+)"
_THEN_IT = rf"(?:(?:and|then|so|that|also) )*(?:it|they) {_IS}+{_PLACE}"
_ONE_IS_LAST, _THEN_IT_IS = re.compile(rf"(?:^|.* ){_ONE_IS}$"), re.compile(_THEN_IT)
_ONE_THEN_IT = re.compile(rf"(?:^|.*? ){_ONE_IS} {_THEN_IT}")
_TO_THE_TOP = re.compile(
    rf"(?:^|.*? )(?:{_BARE} (?:it|them|(?:the|a|an|that|this|each|every|any|my) {_THING})|(?:me|to|can) {_BARE} {_THINGS}) to (?:the )?(?:very )?top"
    r"(?: of (?:the |my |its )?(?:list|page|table|screen))?(?= (?:and|so|when|while|with)\b|$)"
)
_NEGATED = re.compile(r"\b(?:not|never|no|nothing|nobody|without|instead|rather|unless|except|cannot)\b|n['’]t\b")
# "... with a 'Pin' button and pinned entries come first": a sentence goes on after one of these. Not in "the number of open and done tasks".
_GOES_ON_WITH = re.compile(r" (?=(?:and|so|then|but|where|while) )")
_COUNTS = re.compile(r"\b(?:of|for|between|both|number|count|total|how)\b")


def _said_in(clause: str, before: str) -> str | None:
    """What is left of ``clause`` without the words that put the marked items first; None when it does not. ``before`` is the
    part of the goal before it, for "When I pin an entry, it goes to the top"."""
    starts = [0] + [found.end() for found in _GOES_ON_WITH.finditer(clause) if not _COUNTS.search(clause[: found.start()])]
    for start in starts:
        for form in _FORMS:
            if found := form.match(clause, start):
                return clause[:start] + clause[found.end() :]
    if found := _THEN_IT_IS.match(clause):
        return clause[found.end() :] if _ONE_IS_LAST.match(before) and not _NEGATED.search(before) else None
    if (found := _ONE_THEN_IT.match(clause) or _TO_THE_TOP.match(clause)) and not _NEGATED.search(found[0]):
        return clause[found.end() :]
    return None


# A goal that puts the marked ones at the other end somewhere, or anything but "the others", is not read as one that puts them first.
_OTHER_END = re.compile(r"\b(?:last|bottom|end|below|under|beneath|underneath|foot|lowest)\b")
_THE_OTHERS = re.compile(r"\b(?:others?|rest|remaining|un\w+)\b")


def _first_said(goal: str, control: str) -> tuple[bool, list[str]]:
    """Whether a part of ``goal`` puts what ``control`` marks before the rest, and what else it says."""
    mark = mark_of(control)
    if not mark:
        return False, []
    clauses = _clauses(_read(goal, mark))
    said = [_said_in(clause, clauses[n - 1] if n else "") for n, clause in enumerate(clauses)]
    others = [clause if left is None else left for clause, left in zip(clauses, said, strict=True)]
    if any(_OTHER_END.search(clause) and not _THE_OTHERS.search(clause) for clause in others):
        return False, others
    return any(left is not None for left in said), others


# A goal that speaks of an order of its own in any way ("in order of name", "keep the order they had", "listed by name", "A–Z")
# may want what the check wants: nothing is said then.
_SORTED_BY = re.compile(
    r"\balphabet\w*|\b(?:ascending|descending)\b|\ba\s*(?:-|–|—|to)\s*z\b|\b(?:sort|order|arrang|rank)\w*"
    r"|\bby\s+(?:\w+\s+){0,2}(?:name|title|author|date|time|day|age|priority|number|size|price|rating)s?\b",
    re.IGNORECASE,
)


def puts_first(goal: str, control: str) -> bool:
    """Whether ``goal`` says that what ``control`` was pressed on comes before the rest: "Pinned entries are listed first"."""
    return _SORTED_BY.search(goal) is None and _first_said(goal, control)[0]


# Where a new item goes, or which is the newest, decides the order of two that have no mark.
_ANY_PLACE = frozenset(
    "first last top bottom end start beginning below under above beneath before after order new newer newest latest recent recently old older oldest added created "
    "soonest sooner highest lowest cheapest served".split()
)


def says_no_other_place(goal: str, control: str) -> bool:
    """Whether ``goal`` puts what ``control`` marks first and says nothing else of where an item stands."""
    said, others = _first_said(goal, control)
    return said and _SORTED_BY.search(goal) is None and not any(_ANY_PLACE & set(clause.split()) for clause in others)


_ONLY = frozenset("only just show shows the all my those".split())
_LINKS = frozenset("that which who are is were was have has had been i you we they with a an the my marked as got get having".split())
_NOT = frozenset("to left due not never no nothing nobody without instead rather unless except recently last latest newest oldest most least more fewest highest lowest".split())
_GOES_ON = frozenset("and when while if in on until so after once as from".split())


def keeps_marked(kept: str, control: str) -> bool:
    """Whether ``kept``, the name of a filter or what the goal says it shows, is what ``control`` makes of an item: "Starred only",
    "with notes", "the tasks that are done". Not "the books I have not read", "left to complete" or "waiting for approval"."""
    mark = mark_of(control)
    words = [word for word in _read(kept, mark) if word not in _ENDS] if mark else []
    while words and words[0] in _ONLY:
        del words[0]
    words = [word for word in words if word != "only"]
    state = next((n for n, word in enumerate(words) if word.startswith(_MARK)), None)
    if state is None:
        return False
    links = words[:state] if words[0] in _LINKS else words[1:state]  # after a word for the items: "tasks that are"
    if (state and not links) or (_NOT | {"still", "yet"}) & set(words[: state and 1]):
        return False
    if not all(word in _LINKS or (word == "to" and links[n - 1 : n] == ["added"]) or word == "added" for n, word in enumerate(links)):
        return False
    after = words[state + 1 :]
    if not after or after[0] in _GOES_ON:
        return True
    if words[state].startswith(f"{_MARK}=") and mark != ["done"] and control.lower().split()[0] not in _GIVES:
        return False  # "review comments" beside "Review", "order items" beside "Order": what the control does, and no state
    return re.fullmatch(_THINGS, after[0]) is not None and (len(after) == 1 or after[1] in _GOES_ON)  # not "the star rating"
