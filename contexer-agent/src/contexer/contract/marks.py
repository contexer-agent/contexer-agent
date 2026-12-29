"""What a goal says in plain words of the mark a control gives an item: which items a filter keeps, and which come first.

"Pin" makes pinned entries. "Pinned entries are listed before the others" says where they go, and "Pinned only" what is left.
A flag that no correct app passes a check stands on such a sentence, and it makes the drafting model replace the check. So one
that is read wrongly costs a right check, and one that is not read costs a hint: the check fails in the replay, and a person sees
why. Of an order only this is read: a sentence of its own, with no condition, that says of all marked items that they come first.
What happens to one item ("when I pin an entry, it goes to the top") is how people report a fault too, so it says nothing, and a
goal that speaks of a fault or of staying in place says nothing at all. Four reviews found right checks that were called
impossible by versions that read more.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# "Mark as done", "Add to favourites", "Make urgent": the mark is what follows. Else it is the first word: "Pin entry".
_GIVES = frozenset("mark set make flag tag toggle add give put".split())
_BESIDE = frozenset("a an the as to my your is it this".split())
# A control with one of these takes something away, or moves an item, or has an opposite that a goal can mean instead.
_NO_MARK = frozenset(
    "select attach assign expand collapse skip next check uncheck not no never undo remove delete clear move show hide list view open edit save cancel close new out low lower less down up reopen restore vote".split()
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


# -- how a goal puts the marked items first --------------------------------------------------------------------------

# What an item is called here: a word for several, and none for a part of the page and no verb.
_THINGS = (
    r"(?!(?:tab|filter|button|label|heading|count|counter|total|number|box|checkbox|column|section|list|view|badge|icon|toggle|option|menu|form|field|statistic|stat|step)e?s\b"
    r"|(?:is|was|has|does|goes|gets|comes|puts|shows|lists|moves|always|stays|appears|needs|makes|keeps|opens|jumps|scrolls|sorts|this|its)\b)(?:[\w'-]*[^\Ws]s|people)"
)
_LISTS = "show|shows|list|lists|display|displays|put|puts|keep|keeps"
_ARE = r"(?:(?:are|be|to be|stay|come|go|get|appear|should|must|will|shall|always|also|still|shown|listed|displayed|placed|kept|put|moved|move|up|right) )"
# To the end of the part, or on with what is no other place, time or condition: not "first in the sidebar" or "at the top when it is on".
_PLACE = (
    r"(?:first|(?:at|to|on) (?:the )?(?:very )?top(?: of (?:the |my |its )?(?:list|page|table|screen))?"
    r"|(?:before|above) (?:(?:the|all|any|every|of) )*(?:others?|rest|remaining|everything(?: else)?|un\w+)(?: (?:ones|\w+s))?)(?= (?:and|with|so|even|also|again|followed)\b|$)"
)
# "Pinned" and "favourites" say what an item is, and so does "fragile" where the goal has "mark it as fragile". "Comments" and "order
# items" are other things than what was commented on or ordered.
_STATES = frozenset("done urgent important favourite favorite favourites favorites".split())
_MARKED = rf"{_MARK}(?!=)[\w'-]+ed"
_LEAD = r"(?:(?:and|so|that|also|i|want|would|like|always|the|all|any|every|each|my) )*"


def _forms(bare: bool) -> tuple[re.Pattern[str], ...]:
    """Each is compared with a part of a sentence from its beginning on. ``bare``: whether the mark's own word is a state too."""
    marked = rf"(?:{_MARKED}|{_MARK}=[\w'-]+)" if bare else rf"(?:{_MARKED}|{_MARK}=[\w'-]+ed)"
    those = rf"(?:{marked} {_THINGS}|{_MARK}=?(?:[\w'-]*ed|favou?rites))"
    return tuple(
        re.compile(form)
        for form in (
            # Pinned entries are listed first; urgent tasks are at the top; favourites come first.
            rf"{_LEAD}{those} {_ARE}+{_PLACE}",
            # Show the pinned ones first; put pinned entries before the others.
            rf"{_LEAD}(?:{_LISTS}) {_LEAD}{those} {_PLACE}",
            # Entries that I pinned come first; tasks marked as urgent are at the top; tasks with a note are shown first.
            rf"{_LEAD}{_THINGS} (?:(?:that|which|i|you|we|they|are|were|have|had|been|got|get|marked|as|with|a|an) )+{_MARK}=?[\w'-]+ {_ARE}+{_PLACE}",
            # First the pinned entries, then the rest.
            rf"(?:(?:{_LISTS}|and) )*first (?:(?:come|go|are|show|list) )?(?:(?:the|all|my) )*{those}(?= (?:and|with|followed)\b|$)",
        )
    )


_FORMS = {bare: _forms(bare) for bare in (True, False)}
# "... with a 'Pin' button and pinned entries come first": a sentence goes on after one of these. Not in "the number of open and done tasks".
_GOES_ON_WITH = re.compile(r" (?=(?:and|so) )")
_COUNTS = re.compile(r"\b(?:of|for|between|both|number|count|total|how)\b")
# In the same sentence: it does not hold always, or not of all, or it is not so.
_NOT_ALWAYS = re.compile(
    r"\b(?:when|if|while|until|till|unless|once|after|only|except|without|not|never|no|nothing|cannot|instead|rather|otherwise|whether|sometimes|wrong|wrongly)\b|n['’]t\b"
)
# Anywhere in the goal: what is said to be so may be what is wrong, or where an item stands is said in another way too.
_A_FAULT = re.compile(
    r"\b(?:bugs?|fix(?:es|ed)?|wrong|wrongly|annoying|confusing|actual|expected|currently|at the moment|right now|for now|stops?|stay(?:s|ed)?|remains?|leaves?|jumps?"
    r"|(?:keep|keeps|kept) (?:it|its|them|their|the)|places?|positions?|where (?:it|they|the)|problem|issue|mistake|unwanted|no longer|any ?more"
    r"|(?:remove|undo|change|revert|drop|fix) (?:that|this|it)|(?:it|they|this|that|these) (?:should|must|may|do|does|can|is|are|was|were)(?: not|n['’]t))\b",
    re.IGNORECASE,
)


def _said_in(clause: str, bare: bool) -> str | None:
    """What is left of ``clause`` without the words that put the marked items first; None when it does not."""
    starts = [0] + [found.end() for found in _GOES_ON_WITH.finditer(clause) if not _COUNTS.search(clause[: found.start()])]
    for start in starts:
        for form in _FORMS[bare]:
            if found := form.match(clause, start):
                return clause[:start] + clause[found.end() :]
    return None


# A goal that puts the marked ones at the other end somewhere, or anything but "the others", is not read as one that puts them first.
_OTHER_END = re.compile(r"\b(?:last|bottom|end|below|under|beneath|underneath|foot|lowest)\b")
_THE_OTHERS = re.compile(r"\b(?:others?|rest|remaining|un\w+)\b")


def _first_said(goal: str, control: str) -> tuple[bool, list[str]]:
    """Whether a sentence of ``goal`` puts what ``control`` marks before the rest, and what else the goal says."""
    mark = mark_of(control)
    if not mark:
        return False, []
    text = " ".join(_read(goal, mark))
    bare = control.lower().split()[0] in _GIVES or _STATES.issuperset(mark) or re.search(rf"\b(?:as|is|are) (?:an? )?{_MARK}=", text) is not None
    found, others = False, list[str]()
    for sentence in re.split(r"[.!?;\n]", text):
        clauses = _clauses(sentence.split())
        said = [_said_in(clause, bare) for clause in clauses]
        left = [clause if rest is None else rest for clause, rest in zip(clauses, said, strict=True)]
        others += left
        if all(rest is None for rest in said) or any(_NOT_ALWAYS.search(clause) for clause in left):
            continue
        # "Then the rest", and not "attached files are shown first, then the message".
        found = found or all(_THE_OTHERS.search(clause) for clause in left if re.match(r"(?:and )?then\b", clause))
    if any(_OTHER_END.search(clause) and not _THE_OTHERS.search(clause) for clause in others) or _A_FAULT.search(" ".join(others)):
        return False, others
    return found, others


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
_GOES_ON = frozenset("and when while if so".split())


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
    word = words[state].lstrip(f"{_MARK}=")
    if word.endswith("s") and word not in _STATES and not {"with", "have", "has", "had", "got", "having"} & set(links):
        return False  # "only the comments": what "Comment" writes, and not what it was pressed in
    if not after or after[0] in _GOES_ON:
        return True
    if words[state].startswith(f"{_MARK}=") and mark != ["done"] and control.lower().split()[0] not in _GIVES:
        return False  # "review comments" beside "Review", "order items" beside "Order": what the control does, and no state
    return re.fullmatch(_THINGS, after[0]) is not None and (len(after) == 1 or after[1] in _GOES_ON)  # not "the star rating"
