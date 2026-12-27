"""What told one item of a list from another in the code, and does not any more.

``note.urgent ? "border-purple-500" : "border-slate-200"``: that edge is all that says which note is urgent. A new look takes
the edge, every text stays, and nobody can tell the notes apart. It is read from the change and not from the pages, because a
coding agent restyles pages that nobody opens.

A condition on a value of an item (``note.urgent``, ``item.status === "late"``) that chose a class or a style in a line that
went is a mark. It is gone when no line of the file, and none that was added to another, shows that value in any way: as
another class, a word, an attribute, or by giving it (or the whole item) to a function or a component. Filtering, sorting,
sending and switching the value show nothing. In doubt it is there still: a false alarm costs a coding turn.

What this does not see: a mark that only a style sheet lost, with the class still in the markup; a condition with no item in
it (``urgent ? ...`` in a component of its own); a value worked out before (``const late = isLate(note)``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import islice

from contexer.look.change import FileLines, changed_lines, has_markup

MOST_MARKS = 5
_LONGEST = 80  # characters of the code that are kept of a condition, and of what it chose
# Nobody wrote more for one goal: conditions of a file that are looked at, and places where one value stands.
_MOST_CONDITIONS, _MOST_PLACES = 500, 1_000
_LOOKED_BACK, _LOOKED_ON = 160, 240  # characters around a place

_NAME = r"[A-Za-z_$][\w$]*+"
_PATH = rf"(?<![\w$.?])(?P<path>{_NAME}(?:\??\.{_NAME})++)(?![\w$(])"
_LITERAL = r"\"[^\"\n]{0,80}\"|'[^'\n]{0,80}'"
_IS = r"[!=]==?+"
_CONDITIONS = (
    # `note.urgent ?`, `note.status === "late" ?`, `here === note.href &&`
    re.compile(
        rf"(?:(?<![\w$.])(?P<first>{_NAME})\s*+{_IS}\s*+)?+{_PATH}\s*+(?:(?:{_IS}|[<>]=?+)\s*+(?P<other>{_LITERAL}|[\w$]++)\s*+)?+(?:\?(?![.?])|&&)"
    ),
    re.compile(rf"(?:(?P<quoted>{_LITERAL})|(?<![\w$.\"'])(?P<bare>[\w-]++))\s*+:\s*+(?:!!)?{_PATH}\s*+(?=[,}}])"),  # `{ late: note.urgent }`: clsx, Vue
    re.compile(rf"\bclass:(?P<bare>[\w-]++)=\{{\s*+{_PATH}\s*+\}}"),  # Svelte
    re.compile(rf"(?:\{{%-?|<%-?|\{{\{{#)\s*+if\s++{_PATH}"),  # Jinja, Liquid, EJS, ERB, Handlebars
)

_CHOSEN = re.compile(r"\"([^\"\n]{0,400})\"|'([^'\n]{0,400})'|`([^`\n]{0,400})`")
_STYLED = re.compile(r"\bclass(?:Name)?\s*+=|\bstyle\s*+=|\bclass:[\w-]++=|\b(?:clsx|classnames|classNames|cn|cx|twMerge)\(")
_LIKE_A_STYLE = re.compile(r"(?:^|\s)[a-z]++(?:-[a-z0-9/\[\]#.%]++)++(?:\s|$)|^#[0-9a-fA-F]{3,8}$|^var\(--")
# Where a thing stands and how large it is, in the words of Tailwind. A wide card is not told by it.
_PLACED = re.compile(
    r"(?:[a-z0-9]++:)*+-?(?:(?:col|row|order|grid|flex|basis|gap|space|w|h|size|max|min|p[xytrblse]?|m[xytrblse]?|translate|rotate|scale|skew|top|left|right|bottom|inset"
    r"|z|delay|duration|animate|transition|justify|items|self|place|aspect)-\S++|grid|flex|block|hidden|relative|absolute)"
)
_ON_AN_EVENT = re.compile(r"\bon[A-Z]\w*=|@[a-z]+=|\bv-on:")
_TAG_IS_OVER = re.compile(r"[\"'}]\s*+/?>")
# A value of the page itself, or how many there are: none of it tells one item from another.
_NO_ITEM = frozenset("window document navigator location router event e evt this state styles style theme config env process import".split())
_NO_MARK = frozenset("length size current open isOpen scrolled visible mounted loaded loading hovered".split())
_LISTS = re.compile(r"\.(filter|sort|toSorted|some|every|find|findIndex|findLast|reduce|map|flatMap|forEach)\(")
_SHOWN_IN = frozenset({"map", "flatMap", "forEach"})
_TAKEN_APART = re.compile(r"[^{}()]*+\}\s*+(?:\)\s*+(?:=>|\{)|=(?![=>]))")  # `({ text, urgent }) =>`, `const { urgent } =`
_IN_A_TAG = re.compile(r"<[A-Za-z][^<>]*+$|\{\s*+[\w$.]*+$")


@dataclass(frozen=True)
class Mark:
    file: str
    says: str  # the value, as the code has it: `note.urgent`
    chose: tuple[str, ...] = ()  # what the condition chose, as far as it is written there


@dataclass(frozen=True)
class _Condition:
    item: str
    value: str  # the last name of the path
    against: str = ""  # the variable it is compared with. It says which item is open, and not what an item is

    @property
    def says(self) -> str:
        return f"{self.item}.{self.value}"[:_LONGEST]


def marks_gone(diff: str) -> list[Mark]:
    """The marks a unified diff takes away, each value once. ``diff`` has whole files: a line that is not in it is not known."""
    files = [file for file in changed_lines(diff) if has_markup(file.path) or has_markup(file.old)]
    gone: dict[str, Mark] = {}
    for file in files:
        found = _conditions("\n".join(file.removed))
        texts = ["\n".join(file.now), *("\n".join(other.added) for other in files if other is not file)] if found else []
        for condition, chose in found.items():
            if condition.says not in gone and not any(_shows(text, condition) for text in texts):
                gone[condition.says] = Mark(_named(file), condition.says, chose)
    return list(gone.values())[:MOST_MARKS]


def _named(file: FileLines) -> str:
    return file.path if has_markup(file.path) else file.old


def _conditions(text: str) -> dict[_Condition, tuple[str, ...]]:
    """The conditions that choose how an item looks, in the order of the code, each with what it chose where it stands first."""
    matches = sorted((match for way in _CONDITIONS for match in islice(way.finditer(text), _MOST_CONDITIONS)), key=lambda match: match.start())
    found: dict[_Condition, tuple[str, ...]] = {}
    for match in matches:
        *item, value = re.split(r"\??\.", match["path"])
        if value in _NO_MARK or (len(item) == 1 and item[0] in _NO_ITEM):
            continue
        named = match.groupdict()
        given = [one for one in (named.get("quoted"), named.get("bare")) if one]
        chose = tuple(one.strip("\"'") for one in given) or _chosen(text[match.end() : match.end() + _LOOKED_ON])
        if not _styles(text[max(0, match.start() - _LOOKED_BACK) : match.start()], match[0], chose):
            continue
        other = named.get("first") or named.get("other") or ""
        against = other if re.fullmatch(_NAME, other) and other not in ("true", "false", "null", "undefined") else ""
        found.setdefault(_Condition(".".join(item), value, against), tuple(one[:_LONGEST] for one in chose))
    return found


def _chosen(after: str) -> tuple[str, ...]:
    """The two values of ``? "a" : "b"``, or the one of ``&& "a"``, when they are written there."""
    after = after.lstrip()
    if (first := _CHOSEN.match(after)) is None:
        return ()
    rest = after[first.end() :].lstrip()
    second = _CHOSEN.match(rest[1:].lstrip()) if rest[:1] == ":" else None
    return tuple(next(filter(None, one.groups()), "") for one in (first, second) if one is not None)


def _styles(before: str, condition: str, chose: Sequence[str]) -> bool:
    """Whether what a condition chose is a class or a style that a person could tell an item by."""
    classes = " ".join(chose).split()
    if classes and all(_PLACED.fullmatch(one) for one in classes):
        return False
    if any(map(_LIKE_A_STYLE.search, chose)):
        return True
    *_, last = [None, *_STYLED.finditer(before + condition)]
    if last is None:
        return False
    between = before[last.end() :]
    return not _ON_AN_EVENT.search(between) and not _TAG_IS_OVER.search(between)


def _shows(text: str, condition: _Condition) -> bool:
    """Whether anything in ``text`` may show the value of an item to a person."""
    value = re.escape(condition.value)
    if condition.against:  # `item.href` is in every link: only the same question tells which one is open
        against = re.escape(condition.against)
        asked = re.compile(rf"\.{value}\s*+{_IS}\s*+{against}(?![\w$])|(?<![\w$.]){against}\s*+{_IS}\s*+[\w$.?]{{1,80}}?\.{value}(?![\w$])")
        return any(_for_a_person(text, match, condition.value) for match in islice(asked.finditer(text), _MOST_PLACES))
    places = list(islice(re.finditer(rf"(?<![\w$]){value}(?![\w$])", text), _MOST_PLACES))
    for match in places:
        if text[match.start() - 1 : match.start()] == ".":
            if _for_a_person(text, match, condition.value):
                return True
        elif _taken_apart(text, match):
            return True
    if len(places) == _MOST_PLACES:  # nobody read the rest
        return True
    # The whole item, given to a function or a component that may read it. Not what a press does with it.
    given = re.compile(rf"(?:[(,]\s*+|=\{{\s*+|\{{\s*+\.\.\.){re.escape(condition.item.rpartition('.')[2])}\s*+(?=[),}}])(?!\)\s*+=>)")
    return any(_in_markup(text, match.start()) for match in islice(given.finditer(text), _MOST_PLACES))


def _taken_apart(text: str, place: re.Match[str]) -> bool:
    before = text[max(0, place.start() - _LOOKED_BACK) : place.start()]
    inside = re.split(r"[{}()]", before)
    return len(inside) > 1 and before[-len(inside[-1]) - 1 :][:1] == "{" and _TAKEN_APART.match(text, place.end(), place.end() + _LOOKED_ON) is not None


def _for_a_person(text: str, place: re.Match[str], value: str) -> bool:
    """Not where the value only picks or orders items, is sent or switched, or decides what a press does."""
    start = place.start()
    before = text[max(0, start - _LOOKED_BACK) : start]
    if _ON_AN_EVENT.search(before.rpartition("\n")[2]):
        return False
    if re.search(rf"(?<![\w$.]){re.escape(value)}\s*+[:=]\s*+!?[\w$.?]{{1,80}}$", before):
        return False  # `urgent: !note.urgent`
    *_, last = [None, *_LISTS.finditer(before)]
    return last is None or last[1] in _SHOWN_IN or not _still_in(before[last.end() :])


def _still_in(between: str) -> bool:
    """Whether the bracket that was opened before ``between`` is open at its end."""
    depth = 1
    for letter in between:
        depth += (letter == "(") - (letter == ")")
        if depth == 0:
            return False
    return True


def _in_markup(text: str, start: int) -> bool:
    """In a tag or between two, and not in what an event calls: ``className={edge(note)}``, ``<Row note={note} />``."""
    before = text[max(0, start - _LOOKED_BACK) : start]
    line = before.rpartition("\n")[2]
    return not _ON_AN_EVENT.search(line) and _IN_A_TAG.search(before) is not None and "=>" not in line[-40:]
