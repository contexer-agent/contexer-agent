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
_STATE = "\0"  # stands for the word of a sentence that names the mark

_DETERMINERS = frozenset("a an the that this each every any one its my".split())
_BE = frozenset(
    "is are be stay stays remain remains come comes go goes appear appears get gets should must will shall always then also still now show shown "
    "listed displayed placed kept put moved move jump rise float sit sits up right all".split()
)
_MOVES = frozenset("move moves put puts bring brings send sends".split())
_LISTS = frozenset("show shows list lists display displays put puts keep keeps with".split())
_AGAIN = frozenset("it they them".split())
_NOT = frozenset("to left due not never no nothing nobody without instead rather unless except recently last latest newest oldest most least more fewest highest lowest".split())
_ON_THE_WAY = _DETERMINERS | _BE | _MOVES | _AGAIN | frozenset("button control so to which and with on in for clicking pressing can when i".split())
# What may follow "first" or "the top", where that is a place in the list: not "the first time", "the top of the 'Finished' list".
_AND_THEN = frozenset("and then in on so when while with even also again after until followed".split())
_WHOLE = frozenset("list page table screen".split())
_OTHERS = frozenset("others other rest remaining everything".split())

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
    """The words of ``text`` and its marks of punctuation, with one sign for a word, or words side by side, that name all of ``mark``."""
    found: list[str] = []
    words = [word.lower() for word in _WORD.findall(text)]
    at = 0
    while at < len(words):
        end = at
        while end < len(words) and any(form_of(key, words[end]) for key in mark):
            end += 1
        if end > at and all(any(form_of(key, word) for word in words[at:end]) for key in mark):
            found.append(_STATE + ("" if words[at:end] == list(mark) else "ed"))
            at = end
        else:
            found.append(words[at])
            at += 1
    return found


def _clauses(words: Sequence[str]) -> list[list[str]]:
    found: list[list[str]] = [[]]
    for word in words:
        if word in _ENDS:
            found.append([])
        else:
            found[-1].append(word)
    return [clause for clause in found if clause]


def _place(clause: Sequence[str], at: int) -> int:
    """How many words from ``at`` on say that something stands before the rest: "first", "at the top", "before the others". 0: none."""
    rest = list(clause[at:])
    if rest[0] == "first":
        return 1 if len(rest) == 1 or rest[1] in _AND_THEN else 0
    if rest[0] in ("before", "above"):
        others = next((n for n, word in enumerate(rest[1:], 1) if word not in ("the", "all", "any", "every", "of")), None)
        return others + 1 if others is not None and (rest[others] in _OTHERS or re.fullmatch(r"un\w+", rest[others])) else 0
    if rest[0] in ("at", "to", "on"):
        end = next((n for n, word in enumerate(rest[1:], 1) if word not in ("the", "very")), None)
        if end is None or rest[end] != "top":
            return 0
        after = rest[end + 1 :]
        if after[:1] == ["of"]:  # of all of the list, and not of a part of the page that has a name
            whole = [word for word in after[1:] if word not in ("the", "my", "its")]
            return end + 1 if whole and (whole[0] in _WHOLE or len(whole) == 1 or whole[1] in _AND_THEN) else 0
        return end + 1 if not after or after[0] in _AND_THEN else 0
    return 0


def _begins_with_the_marked(clause: Sequence[str], at: int) -> bool:
    """"First the pinned entries", "show first the pinned ones", with nothing after it."""
    if clause[at] != "first" or not all(word in _LISTS or word in _BE for word in clause[:at]):
        return False
    after = [word for word in clause[at + 1 :] if word not in _BE and word != "the"]
    return bool(after) and after[0] == f"{_STATE}ed" and (len(after) < 3 or after[1] in _AND_THEN or after[2] in _AND_THEN)


def _marked_ones_stand(clause: Sequence[str], at: int) -> bool:
    """"Pinned entries are listed", "entries that I pinned come", "show the pinned ones", right before the place at ``at``."""
    end = at
    while end and clause[end - 1] in _BE and at - end < 6:
        end -= 1
    for state in range(end - 1, max(end - 4, -1), -1):
        word = clause[state]
        if word.startswith(_STATE):
            before = clause[max(0, state - 2) : state]
            lists = clause[: state - 1] if clause[state - 1 : state] == ["the"] else clause[:state]
            # Not "star entries first", which says what to do first, nor "a counter of starred entries at the top".
            plain = end < at or (lists[-1] in _LISTS if lists else word != _STATE)
            return plain and not _NOT & set(before) and not any(b.endswith(("n't", "n’t")) for b in before)
        if word in _ON_THE_WAY or word in ("or", "but", "of", "than", "by", "who", "where"):
            return False
    return False


def _only_on_the_way(words: Sequence[str]) -> bool:
    """Whether ``words``, after the one for the mark, name one item and nothing that could be what comes first instead."""
    free = 1  # "pin entries so they ..."; after "a" or "the" two words: "on an active task"
    for word in words:
        if word in _DETERMINERS:
            free = 2
        elif word.startswith(_STATE) or word in _ON_THE_WAY:
            free = 0 if word in _ON_THE_WAY else free
        elif free:
            free -= 1
        else:
            return False
    return True


def _is_moved(clause: Sequence[str], at: int, before: Sequence[str]) -> bool:
    """"'Pin' moves the entry", "pin an entry so that it is listed", "pin an entry" right before "to the top" at ``at``; ``before``
    is the part of the goal before this one, for "When I pin an entry, it goes to the top"."""
    start = next((n for n in range(at - 1, -1, -1) if clause[n].startswith(_STATE)), None)
    way = list(clause[start + 1 : at]) if start is not None else list(clause[:at])
    if start is None:
        while way and way[0] in ("and", "then", "so", "that"):
            del way[0]
        last = next((n for n in range(len(before) - 1, -1, -1) if before[n].startswith(_STATE)), None)
        if last is None or not way or way[0] not in _AGAIN or not _only_on_the_way(before[last + 1 :]):
            return False
    if _NOT & set(way) or not _only_on_the_way(way):
        return False
    verb = next((n for n in range(len(way) - 1, -1, -1) if way[n] in _MOVES), None)
    if verb is not None:
        moved = [word for word in way[verb + 1 :] if word != "up"]
        if not moved:  # "it moves", "it is moved"
            return bool(verb) and way[verb - 1] in (*_AGAIN, "is", "are", "gets")
        return moved[0] in _AGAIN or len(moved) == 1 or (len(moved) == 2 and moved[0] in _DETERMINERS)  # not "the open tasks"
    end = len(way)
    while end and way[end - 1] in _BE:
        end -= 1
    if end < len(way) and end and way[end - 1] in _AGAIN:
        return True
    return start is not None and clause[start] == _STATE and clause[at] == "to" and not _ON_THE_WAY - _DETERMINERS & set(way)


def _first_said(goal: str, control: str) -> tuple[bool, list[list[str]]]:
    """Whether a part of ``goal`` puts what ``control`` marks before the rest, and the other parts."""
    mark = mark_of(control)
    if not mark:
        return False, []
    clauses = _clauses(_read(goal, mark))
    said = [
        any(
            _begins_with_the_marked(clause, at) or (_place(clause, at) and (_marked_ones_stand(clause, at) or _is_moved(clause, at, clauses[n - 1] if n else [])))
            for at in range(len(clause))
        )
        for n, clause in enumerate(clauses)
    ]
    return any(said), [clause for clause, puts in zip(clauses, said, strict=True) if not puts]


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
    return said and _SORTED_BY.search(goal) is None and not any(_ANY_PLACE & set(clause) for clause in others)


_ONLY = frozenset("only just show shows the all my those".split())
_LINKS = frozenset("that which who are is were was have has had been i you we they with a an the my marked as got get having".split())
_GOES_ON = frozenset("and when while if in on until so after once as from".split())


def keeps_marked(kept: str, control: str) -> bool:
    """Whether ``kept``, the name of a filter or what the goal says it shows, is what ``control`` makes of an item: "Starred only",
    "with notes", "the tasks that are done". Not "the books I have not read", "left to complete" or "waiting for approval"."""
    mark = mark_of(control)
    words = [word for word in _read(kept, mark) if word not in _ENDS] if mark else []
    while words and words[0] in _ONLY:
        del words[0]
    words = [word for word in words if word != "only"]
    state = next((n for n, word in enumerate(words) if word.startswith(_STATE)), None)
    if state is None:
        return False
    links = words[:state] if words[0] in _LINKS else words[1:state]  # after a word for the items: "tasks that are"
    if (state and not links) or (_NOT | {"still", "yet"}) & set(words[: state and 1]):
        return False
    if not all(word in _LINKS or (word == "to" and links[n - 1 : n] == ["added"]) or word == "added" for n, word in enumerate(links)):
        return False
    after = words[state + 1 :]
    return not after or after[0] in _GOES_ON or len(after) == 1 or after[1] in _GOES_ON
