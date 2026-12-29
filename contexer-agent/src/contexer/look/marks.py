"""What told one item of a list from another in the code, and does not any more.

``note.urgent ? "border-purple-500" : "border-slate-200"``: that edge is all that says which note is urgent. A new look takes
the edge, every text stays, and nobody can tell the notes apart. It is read from the change and not from the pages, because a
coding agent restyles pages that nobody opens.

A condition on a value of an item (``note.urgent``, ``tab.id === active``) that chose a class or a style in a line that went is
a mark. It is gone only when the value stands nowhere in the new code but where nobody sees it: it picks, orders or counts
items, is sent or switched, or decides what a press does. In doubt it is there still: a false alarm costs a coding turn and
holds back a good pull request.

What this does not see, on purpose: a mark that only a style sheet lost (of a menu's open item ``compare.py`` tells it); a
condition with no item in it (``urgent ? ...`` in a component of its own); ``this.urgent`` of Handlebars; a mark that a
helper or a component lost behind its name; which item is open, when the variable that said so went too. And it cannot know
that a text beside the mark says the same ("+20%" in green).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import islice

from contexer.look.change import FileLines, changed_lines, has_markup

MOST_MARKS = 5
_LONGEST = 80  # characters of the code that are kept of a condition, and of what it chose
# Nobody wrote more for one goal. With more code than this nothing is said, and with more places the rest counts as there still.
_MOST_READ, _MOST_CONDITIONS, _MOST_PLACES = 4_000_000, 500, 10_000  # the conditions are those of all files together
_LOOKED_BACK, _LOOKED_ON = 400, 240  # characters around a place

_NAME = r"[A-Za-z_$][\w$]*+"
_LITERAL = r"\"[^\"\n]{0,80}\"|'[^'\n]{0,80}'"
_IS = r"[!=]==?+"
_OR_MORE = rf"(?:{_IS}|[<>]=?+)"
_PATH = rf"(?<![\w$.?])(?P<path>{_NAME}(?:\??\.{_NAME})++)(?![\w$(])"
# `note.urgent`, `note.status === "late"`, `here === note.href`, `step.id <= at`, `message.from === user.id`
_ASKED = rf"(?:(?<![\w$.])(?P<first>{_NAME})\s*+{_IS}\s*+)?+{_PATH}(?:\s*+{_OR_MORE}\s*+(?P<other>{_LITERAL}|[\w$]++(?:\??\.[\w$]++)*+))?+"
_KEY = rf"(?:(?P<quoted>{_LITERAL})|(?<![\w$.\"'-])(?P<bare>[\w-]++))"
_CONDITIONS = tuple(
    re.compile(one)
    for one in (
        rf"{_ASKED}\s*+(?:\?(?![.?])|&&)",
        rf"{_KEY}\s*+:\s*+(?:!!)?{_ASKED}\s*+(?=[,}}])",  # `{ late: note.urgent }`: clsx, Vue
        rf"\bclass:(?P<bare>[\w-]++)=\{{\s*+{_ASKED}\s*+\}}",  # Svelte
        rf"(?:\{{%-?|<%-?|\{{\{{#)\s*+(?:el)?if\s*+(?:not\s++)?+\(?+\s*+{_ASKED}",  # Jinja, Liquid, EJS, ERB, Handlebars
        rf"(?P<quoted>{_LITERAL})\s++if\s++(?:not\s++)?+{_ASKED}\s++else\b",  # Jinja, in one line
        rf"\bclassList\.toggle\(\s*+(?P<quoted>{_LITERAL})\s*+,\s*+(?:!!)?{_ASKED}\s*+\)",
        rf"\bif\s*+\(\s*+{_ASKED}\s*+\)\s*+\{{?+\s*+[\w$.]{{1,60}}?\.classList\.add\(\s*+(?P<quoted>{_LITERAL})",
    )
)
_BY_ITS_KEY = _CONDITIONS[1]

_CHOSEN = re.compile(r"\"([^\"\n]{0,400})\"|'([^'\n]{0,400})'|`([^`\n]{0,400})`")
_STYLED = re.compile(
    r"\bclass(?:Name)?\s*+=(?!=)|\b(?:style|sx|variant|tone|color|intent|severity)\s*+=(?!=)|\bclass:[\w-]++=|\b(?:clsx|classnames|classNames|cn|cx|twMerge)(?=\()"
)
_ITS_STYLE = re.compile(r"\b(?:style|sx)\s*+=(?!=)")
_LIKE_A_STYLE = re.compile(r"(?:^|\s)[a-z]++(?:-[a-z0-9/\[\]#.%]++)++(?:\s|$)|^#[0-9a-fA-F]{3,8}$|^var\(--")
# Where a thing stands and how large it is, in the words of Tailwind. A wide card is not told by it.
_PLACED = re.compile(
    r"(?:[a-z0-9]++:)*+-?(?:(?:col|row|order|grid|flex|basis|gap|space|w|h|size|max|min|p[xytrblse]?|m[xytrblse]?|translate|rotate|scale|skew|top|left|right|bottom|inset"
    r"|z|delay|duration|animate|transition|justify|items|self|place|aspect)-\S++|text-(?:left|right|center|start|end|justify)|grid|flex|block|hidden|relative|absolute)"
)
_ON_AN_EVENT = re.compile(
    r"\bon[A-Z]\w*+=|\bon(?:click|change|input|submit|key\w++)\s*+=(?!=)|@[a-z][\w.:-]*+=|\bv-on:[\w.:-]++=|\bon:[\w|]++=|\baddEventListener(?=\()"
)
# A value of the page itself, of what a hand or the network is doing, or how many there are: none of it tells one item from another.
_NO_ITEM = frozenset(
    "window document navigator location router event e evt this state styles style theme config env process import snapshot provided query mutation".split()
)
_NO_MARK = frozenset(
    "length size open isOpen expanded isExpanded scrolled visible mounted loaded loading hovered pressed focused isLoading isFetching isPending isSubmitting "
    "isDragging isOver inView isInView isIntersecting x y wide large big tall span".split()
)
# `const reveal = useInView()`: that is the page's state, and no item. `const plan = plans[i]` is one.
_DECLARED = re.compile(
    rf"\b(?:const|let|var)\s++(?P<names>{_NAME}|[\[{{][^\[\]{{}}=]{{0,300}}+[\]}}])\s*+(?::[^=;\n]{{0,80}}+)?+=(?![=>])\s*+(?P<gives>[^\n;]{{0,40}}+)"
)
_OF_THE_PAGE = re.compile(r"use[A-Z]|create[A-Z]|(?:shallowR|r)(?:eactive|ef)\(|new\s|\$state|document\b|window\b")
# A place of the value that is of the page and not of an item: a field of its form, or a part of its address.
_ASKED_FOR = frozenset("request req query params route searchParams".split())
_WHOSE = re.compile(rf"(?<![\w$.])(?P<head>{_NAME})(?:\??\.[\w$]++)*+$")
_IN_AN_ADDRESS = re.compile(r"[?&][\w-]{1,60}=(?:\$\{|\{\{)[\s\w$.?]{0,80}+$")
_A_RULE = re.compile(r"(?:[.:][\w-]++)*+\s*+\{")  # `li.urgent {` in a style sheet
_ONLY_WHEN = re.compile(r"!\s*+[\w$.]{1,60}+\s*+\|\|\s*+[\w$]{1,60}+\??\.$")  # `!onlyUrgent || note.urgent` picks
_ONE_MORE = re.compile(r"\s*+\?\s*+1\s*+:\s*+0\b")  # and this counts
_NO_VARIABLE = frozenset("true false null undefined True False None none nil".split())

_LISTS = re.compile(r"\.(filter|sort|toSorted|some|every|find|findIndex|findLast|reduce|map|flatMap|forEach)(?=\()")
_ONLY_PICKS = frozenset({"sort", "toSorted", "some", "every", "find", "findIndex", "findLast"})
# `notes.filter((note) => note.urgent)` and nothing else: a list of their own. Not one that a switch of the page picks, or that is counted.
_ONLY_THAT = re.compile(r"\(\s*+[\w$\s,:({})]{0,80}?=>\s*+!?+\s*+[\w$]++\??\.")
_NO_MORE = re.compile(rf"\s*+(?:{_IS}\s*+[\w$.\"'-]++\s*+)?+\)(?!\s*+\.length\b)")
_PICKED_BY_THE_PAGE = re.compile(r"(?:\?|:|&&|\|\||\breturn|\bset[A-Z]\w{0,40}\()\s*+[\w$.]{1,60}+$")
_TAG = re.compile(r"<[A-Za-z][\w.:-]*+(?:\s[^<>]*+)?+$")
_ARROW = re.compile(r"\s*+(?:async\s++)?+(?:[\w$]++|\([^()]*+\))\s*+=>\s*+")
_A_KEY = re.compile(r"\bkey=(?:\{|\")[^{}\"]*+$")
_SET = re.compile(r"\s*+=(?![=>])")
_GIVEN_ON = re.compile(rf"(?P<new>\b(?:const|let|var)\s++)?+(?<![\w$])(?P<name>{_NAME})\s*+[:=]\s*+!?+!?+[\w$.?]{{1,80}}+$")  # `urgent: !note.urgent`
# `({ text, urgent }) =>`, `const { urgent } =`, `({ urgent }: Note, i) =>`, `{ note: { urgent } }`, `for (const { urgent } of`
_TAKEN_APART = re.compile(
    r"(?=\s*+[,}:=])[^{}()]*+\}(?:[\s,\w$]*+\})*+\s*+(?:(?:in|of)\s|(?::\s*+(?:\{[^{}]{0,200}+\}|[^(){}=;]{0,100}+)\s*+)?+"
    r"(?:=(?![=>])|(?:,[^(){}=;]{0,100}+)?+\)\s*+(?:=>|\{|:|(?:in|of)\b)))"
)
_EACH_AS = re.compile(r"\bas\s*+\{$")  # Svelte
# What an item is called by: compared with a variable it says which one is open, and nothing of the item.
_CALLED = frozenset("id key slug name title label value href to url path date".split())
# What marks the open one by itself.
_SAYS_ITSELF = re.compile(r"\baria-(?:current|selected|pressed|checked)|<details\b|\b(?:NavLink|RouterLink)\b|<router-link")
_COMPARED_ON = re.compile(rf"(?:\??\.[\w$]++)*+\s*+{_OR_MORE}\s*+(?P<other>[\"'`]|[\w$(]++)")
_COMPARED_BEFORE = re.compile(
    rf"(?P<other>[\"'`]|(?<![\w$)\]])[\w$)\]]{{1,60}}+)\s*+(?:{_IS}|(?<!=)[<>]=?+)\s*+(?:[\w$]{{1,60}}+\??\.){{0,4}}+$"
)
_ASKS_OF_A_TEXT = re.compile(r"\??\.(?:startsWith|endsWith|includes|has|indexOf|match)\(")

_PUT_IN = re.compile(r"(?:=\{\s*+|[\s{]\{\s*+|\{\s*+\.\.\.)$")  # `note={note}`, `{note}`, `{...note}`
_BOUND = re.compile(r"(?:\s:[\w.-]++|\bv-bind|\bx-[\w:.-]++)=[\"']\s*+$")  # `:note="note"`: Vue, Alpine
_A_CALL = re.compile(r"(?<![\w$.])(?P<named>[\w$.]{1,80}+)\((?:[^()]{0,120},)?\s*+$")
_ITS_PARAMETERS = re.compile(r"[^()]{0,120}+\)\s*+(?:=>|\{)")
# What a call that stands there gives is used: `const tone = toneOf(note)`, `${edge(note)}`, `(note) => row(note)`.
_IS_USED = re.compile(r"(?:(?<![=!<>])=|\breturn|[?+(\[,:]|&&|\|\||[\w$)]\s*+=>|\{)\s*+$")
_A_STATEMENT = re.compile(r"[^()]{0,80}+\)\s*+;")  # `{ ring(note); }`
_DOES = re.compile(
    r"(?:^|\.)(?:function|set[A-Z]\w*+|(?:toggle|remove|delete|save|send|post|put|patch|update|add|push|unshift|select|open|edit|finish|complete|archive|includes|indexOf"
    r"|stringify|log)(?:[A-Z]\w*+)?+)$"
)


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
    if sum(len(line) for file in files for lines in (file.context, file.added, file.removed) for line in lines) > _MOST_READ:
        return []
    asked: list[tuple[FileLines, dict[_Condition, tuple[str, ...]]]] = []
    left = _MOST_CONDITIONS
    for file in files:
        if left > 0 and (found := _conditions(file)):
            asked.append((file, dict(islice(found.items(), left))))
            left -= len(found)
    code = _Code(files, (condition for _, found in asked for condition in found))
    gone: dict[str, Mark] = {}
    for file, found in asked:
        for condition, chose in found.items():
            if condition.says not in gone and not code.shows(file, condition):
                gone[condition.says] = Mark(file.path if has_markup(file.path) else file.old, condition.says, chose)
                if len(gone) == MOST_MARKS:
                    return list(gone.values())
    return list(gone.values())


# -- what the old code asked ------------------------------------------------------------------------------------------


def _conditions(file: FileLines) -> dict[_Condition, tuple[str, ...]]:
    """The conditions that chose how an item looks, in the order of the code, each with what it chose where it stands first."""
    text = "\n".join(file.removed)
    matches = sorted((match for way in _CONDITIONS for match in islice(way.finditer(text), _MOST_CONDITIONS)), key=lambda match: match.start())
    if not matches:
        return {}
    of_the_page = _names_of_the_page("\n".join((*file.context, *file.removed)))
    found: dict[_Condition, tuple[str, ...]] = {}
    for match in matches:
        *item, value = re.split(r"\??\.", match["path"])
        if value in _NO_MARK or item[0] in _NO_ITEM or item[0] in of_the_page or item[-1].casefold().endswith("ref"):
            continue
        named = match.groupdict()
        given = [one for one in (named.get("quoted"), named.get("bare")) if one]
        chose = tuple(one.strip("\"'") for one in given) or _chosen(text[match.end() : match.end() + _LOOKED_ON])
        before = text[max(0, match.start() - _LOOKED_BACK) : match.start()]
        if not _styles(before, match[0], chose) or (match.re is _BY_ITS_KEY and _inside(_ITS_STYLE, before)):  # `{ color: tones.muted }` asks nothing
            continue
        against = _a_variable(named["first"] or named["other"] or "")
        found.setdefault(_Condition(".".join(item), value, against), tuple(one[:_LONGEST] for one in chose))
    return found


def _names_of_the_page(text: str) -> set[str]:
    return {name for match in _DECLARED.finditer(text) if _OF_THE_PAGE.match(match["gives"]) for name in re.findall(r"[\w$]+", match["names"])}


def _a_variable(other: str) -> str:
    """``active``, ``user.id``; and '' for a literal, or for one of a set that has a name: ``Status.Paid``."""
    other = other.replace("?.", ".")
    known = re.fullmatch(rf"{_NAME}(?:\.{_NAME})*+", other) is None or other in _NO_VARIABLE or other[:1].isupper()
    return "" if known else other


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
    return "classList." in condition or condition.startswith("class:") or any(map(_LIKE_A_STYLE.search, chose)) or _inside(_STYLED, before)


# -- where a place stands ---------------------------------------------------------------------------------------------


def _goes_on(value: str) -> bool:
    """Whether the value that begins at the start of ``value``, in quotes or brackets, is still open at its end."""
    if (arrow := _ARROW.match(value)) is not None:  # `li.onclick = () => pick(note)`
        value = value[arrow.end() :]
        if not value.startswith("{"):
            return re.search(r"[;\n]", value) is None
    value = value.lstrip()
    opens = value[:1]
    if opens and opens in "\"'`":
        return opens not in value[1:]
    if (closes := {"{": "}", "(": ")"}.get(opens)) is None:
        return ";" not in value
    depth = 0
    for letter in value:
        depth += (letter == opens) - (letter == closes)
        if depth == 0:
            return False
    return True


def _inside(what: re.Pattern[str], before: str) -> bool:
    *_, last = [None, *what.finditer(before)]
    return last is not None and _goes_on(before[last.end() :])


def _in_a_tag(before: str) -> bool:
    return _TAG.search(before.replace("=>", "")) is not None


def _is_drawn(before: str) -> bool:
    """In a tag, or in what gives a thing its class."""
    return _in_a_tag(before) or _inside(_STYLED, before)


class _Code:
    """The new code, with every place of the names that are asked for: one pass over it, for all conditions together."""

    def __init__(self, files: Sequence[FileLines], conditions: Iterable[_Condition]) -> None:
        paths = {path for one in conditions for path in (one.value, one.item, one.against)}
        self._names = {name.lstrip("$") for path in paths for name in path.split(".")}
        self._files = files
        self._left = _MOST_PLACES
        self._read: dict[tuple[int, str], _Text] = {}
        self._given: dict[tuple[int, str], bool] = {}

    def shows(self, file: FileLines, condition: _Condition) -> bool:
        """Whether anything in the file as it is now, or in what was added to another, may show it to a person."""
        texts = [self._text(file, "now"), *(self._text(other, "added") for other in self._files if other is not file)]
        which = self._shows_which(texts, condition) if condition.against else self._any(texts, condition.value, _Text.shows_at)
        return which or self._gives_it_away(file, texts, condition.item.rpartition(".")[2])

    def _text(self, file: FileLines, part: str) -> _Text:
        if (id(file), part) not in self._read:
            self._read[id(file), part] = _Text("\n".join(file.now if part == "now" else file.added), self._names)
        return self._read[id(file), part]

    def _any(self, texts: Sequence[_Text], name: str, asked: Callable[[_Text, int, int], bool]) -> bool:
        """Whether it is so at any place of the name. When too many were looked at it is: nobody read the rest."""
        for text in texts:
            for start, end in text.at.get(name.lstrip("$"), ()):
                self._left -= 1
                if self._left < 0 or asked(text, start, end):
                    return True
        return False

    def _gives_it_away(self, file: FileLines, texts: Sequence[_Text], item: str) -> bool:
        """The whole item, given to a function or a component that may read the value. Not what a press does with it."""
        if (id(file), item) not in self._given:
            self._given[id(file), item] = self._any(texts, item, _Text.given_at)
        return self._given[id(file), item]

    def _shows_which(self, texts: Sequence[_Text], condition: _Condition) -> bool:
        """``tab.id`` is in every key and link: only a question about ``active`` tells which one is open.

        When ``active`` is nowhere any more the page is built in another way, and that may say it by itself. Who wrote a message
        (``message.from === me``) no page says by itself.
        """
        if any(text.says_itself for text in texts):
            return True
        of, _, against = condition.against.rpartition(".")
        stands = self._any(texts, against, lambda text, start, _end: text.is_of(start, of))
        if self._any(texts, against, lambda text, start, end: text.is_of(start, of) and text.asks_at(start, end)):
            return True
        if not of:
            return not stands and condition.value in _CALLED
        # `message.from === user.id`: either of the two may be asked, and be called something else on the other side
        still = self._any(texts, condition.value, lambda text, start, _end: text.has_dot(start))
        return (not (stands or still) and condition.value in _CALLED) or self._any(texts, condition.value, lambda text, start, end: text.has_dot(start) and text.asks_at(start, end))


class _Text:
    def __init__(self, text: str, names: set[str]) -> None:
        self._text = text
        self.at: dict[str, list[tuple[int, int]]] = {}
        for match in re.finditer(_NAME, text) if text else ():
            if (name := match[0].lstrip("$")) in names:
                self.at.setdefault(name, []).append(match.span())

    @cached_property
    def says_itself(self) -> bool:
        return _SAYS_ITSELF.search(self._text) is not None

    @cached_property
    def _of_the_page(self) -> set[str]:
        return _names_of_the_page(self._text) | _ASKED_FOR

    def _before(self, start: int) -> str:
        return self._text[max(0, start - _LOOKED_BACK) : start]

    def has_dot(self, start: int) -> bool:
        return self._text[start - 1 : start] == "." and self._text[max(0, start - 3) : start] != "..."

    def is_of(self, start: int, of: str) -> bool:
        """``active`` by itself, or the ``id`` of ``user``."""
        return self._text[max(0, start - len(of) - 2) : start].replace("?.", ".").endswith(f"{of}.") if of else not self.has_dot(start)

    def shows_at(self, start: int, end: int) -> bool:
        """The value of an item: ``note.urgent``, or ``urgent`` where an item is taken apart."""
        before = self._before(start)
        if not self.has_dot(start) and not before.endswith(('["', "['")):
            return self._taken_apart(before, end)
        owner = before.rstrip("[\"'").rstrip(".?")  # `note`, `rows[i]`, `row(id)`; and nothing before a rule of a style sheet
        whose = _WHOSE.search(owner)
        if (whose is None and owner[-1:] not in (")", "]")) or (whose is not None and whose["head"] in self._of_the_page) or _A_RULE.match(self._text, end):
            return False
        if _inside(_ON_AN_EVENT, before) or _A_KEY.search(before) or _IN_AN_ADDRESS.search(before):
            return False
        if _is_drawn(before) or before.endswith(".dataset."):
            return True
        if _ONLY_WHEN.search(before) or _ONE_MORE.match(self._text, end):
            return False
        on = _GIVEN_ON.search(before)
        if on is not None and before[: on.start("name")].endswith(".dataset."):  # `li.dataset.urgent = note.urgent`
            return True
        if _SET.match(self._text, end) or (on is not None and not on["new"] and on["name"] == self._text[start:end]):
            return False  # `note.urgent = ...`, `urgent: !note.urgent`; and not `const urgent = note.urgent`
        return self._in_a_list(before, end)

    def _in_a_list(self, before: str, end: int) -> bool:
        for call in reversed(list(_LISTS.finditer(before))):
            if not _goes_on(inside := before[call.end() :]):
                continue
            if call[1] == "filter":
                alone = _ONLY_THAT.fullmatch(inside) is not None and _NO_MORE.match(self._text, end, end + _LOOKED_ON) is not None
                return alone and not _PICKED_BY_THE_PAGE.search(before[: call.start()])
            return call[1] not in _ONLY_PICKS
        return True

    def _taken_apart(self, before: str, end: int) -> bool:
        if before.rstrip()[-1:] not in ("{", ","):  # a word of a sentence
            return False
        opened = before[: len(before) - len(re.split(r"[{}()]", before)[-1])]
        return opened.endswith("{") and not opened.endswith("${") and (_EACH_AS.search(opened) or _TAKEN_APART.match(self._text, end, end + 2 * _LOOKED_ON)) is not None

    def given_at(self, start: int, end: int) -> bool:
        before, after = self._before(start), self._text[end : end + _LOOKED_ON]
        if self.has_dot(start) or _inside(_ON_AN_EVENT, before) or _A_KEY.search(before):
            return False
        if _PUT_IN.search(before) and re.match(r"\s*+\}", after) and _in_a_tag(before):
            return True
        if _BOUND.search(before) and re.match(r"\s*+[\"']", after):
            return True
        if (called := _A_CALL.search(before)) is None or not re.match(r"\s*+[,)]", after) or _ITS_PARAMETERS.match(after) or _DOES.search(called["named"]):
            return False
        front = before[: called.start()]
        if front.rstrip().endswith("{") and _A_STATEMENT.match(after):
            return False
        return _is_drawn(before) or _IS_USED.search(front) is not None

    def asks_at(self, start: int, end: int) -> bool:
        """The variable that says which item is open, where the code asks it about an item or hands it on."""
        before = self._before(start)
        picks = any(call[1] in _ONLY_PICKS | {"filter"} and _goes_on(before[call.end() :]) for call in _LISTS.finditer(before))
        if picks or _inside(_ON_AN_EVENT, before):
            return False
        if _ASKS_OF_A_TEXT.match(self._text, end, end + _LOOKED_ON):
            return True
        compared = _COMPARED_ON.match(self._text, end, end + _LOOKED_ON) or _COMPARED_BEFORE.search(before[-_LOOKED_ON:])
        if compared is not None:  # `active === "all" && <Panel />` opens a panel, and marks nothing
            fixed = compared["other"][:1] in "\"'`" or compared["other"].isdigit()
            return not fixed or _is_drawn(before)
        return self.given_at(start, end)
