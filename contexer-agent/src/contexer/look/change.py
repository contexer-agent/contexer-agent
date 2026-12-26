"""What a change names: the ids, the words and the classes of its own that a diff adds.

``compare.py`` asks it about an element nobody had measured before the change. A line that was only moved, and a file
that is not the app's source (locked versions, built files, tests, documents), names nothing.

A diff may be megabytes that somebody else wrote. Every pattern here looks at a character a fixed number of times, and
what is read has an end.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from contexer.look.classes import of_a_framework, says_which
from contexer.look.colour import RGB
from contexer.look.models import Element
from contexer.look.values import colours_in

# Not the app's own source: locked versions, built files, snapshots, tests, documents, what Contexer keeps.
_NOT_SOURCE = re.compile(
    r"(?:^|/)(?:\.contexer|node_modules|dist|build|vendor|__snapshots__|__tests__|tests?|specs?|e2e|cypress)/"
    r"|(?:^|/)(?:package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|bun\.lockb|go\.sum)$"
    r"|\.(?:min\.\w+|bundle\.js|lock|map|snap|md|rst|svg)$|[._-](?:test|spec|stories)\.\w+$",
    re.IGNORECASE,
)
_SHEET = re.compile(r"\.(?:css|s[ac]ss|less|html?|vue|svelte|astro)$", re.IGNORECASE)
_LONGEST_LINE = 2_000  # a longer one is built, not written
# Characters of added lines that are read, and quoted texts in them. Nobody wrote more than this for one goal.
MOST_ADDED = 3_000_000
_MOST_QUOTED = 150_000
_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")

_QUOTED = re.compile(r"\"([^\"\n]{1,300})\"|'([^'\n]{1,300})'|`([^`\n]{1,300})`")
# Whose quoted text nobody reads on the page: type="submit", key: "Enter".
_KEPT_FROM_VIEW = frozenset(
    "type class classname id key for htmlfor href src rel role method variant size style target lang action color theme path kind mode testid".split()
)
_NAMES_AN_ELEMENT = frozenset({"id", "testid", "data-testid"})
_LOADS = re.compile(r"(?:^|[^\w-])(?:from|import|case|require\()$")
_LOOKED_BACK = 80  # characters before a quoted text
_WORD = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
_LIKE_AN_ID = re.compile(r"[a-z][A-Z]|\w[-_]\w")  # export-panel, exportPanel; "title" is as likely a key

_PUT_IN = re.compile(r"(?<!\{)\$?\{{1,3}(?!\{)[^{}<>\"'`]*\}{1,3}")  # {count}, ${title}, {{ user }}
_TEXT_NODE = re.compile(r"(?<!=)>([^<>]{1,500})(?=<)")
_NO_TEXT = re.compile(r"[{}=;]|\w\(")
_NO_LINE_OF_TEXT = re.compile(r"[<>{}=;()\[\]\"`]")
_LETTER = re.compile(r"[^\W\d_]")
_COMMENT = re.compile(r"\s*(?://|/?\*)")
_MARKUP = re.compile(r"\.(?:[cm]?[jt]sx?|vue|svelte|astro|html?|ejs|hbs|erb|php|jinja2?|j2|liquid|mdx)$", re.IGNORECASE)
_CLASS_SELECTOR = re.compile(r"(?:^|[\s,>+~(}])((?:\.[A-Za-z_][\w-]*+)++)(?![\w(-])")
_ID_SELECTOR = re.compile(r"(?:^|[\s,>+~(}])#(?![0-9a-fA-F]{3,8}\b)([A-Za-z_][\w-]++)(?=[\s.:,>+~{\[]|$)")
_TAG_SELECTOR = re.compile(r"(?<![\w.#:\-])[a-z][a-z0-9]*(?![\w-])")
_UNQUOTED_ID = re.compile(r"\b(?:id|data-testid)=([\w-]+)")
_TOKEN = re.compile(r"[\w-]{3,}")

# An element with neither a name nor a class of its own is known by all of its classes together, when they are this many:
# "flex mt-4 text-sm" is on every page, the four classes of a hero with a gradient are not.
_ENOUGH_CLASSES = 4
_CLASSES_KEPT = 8  # by `measure.py`
_MANY = 100  # texts with the same two words; with more, one search through all the text is less work


class Change:
    """What a unified diff adds, as an element of the page could be known by it. Read once, and only when it is asked."""

    def __init__(self, diff: str) -> None:
        self._diff = diff
        self.known = bool(diff.strip())
        self._said: dict[str, bool] = {}

    def names(self, element: Element) -> bool:
        """Whether an added line has the element's id, the words a person reads on it, or a class of its own."""
        if not self.known:
            return False
        words = self._words
        if element.id and element.id in words.ids and element.id not in words.not_new:
            return True
        if any(self._own_class(name) for name in element.classes):
            return True
        if not element.name:
            classes = frozenset(element.classes)
            return bool(classes) and classes in words.boxes and classes not in words.old_boxes and not any(map(says_which, classes))
        if element.name not in self._said:
            self._said[element.name] = self._says(element.name)
        return self._said[element.name]

    def may_have_made(self, element: Element, colours: Collection[RGB] = ()) -> bool:
        """Whether something ``element`` has on the page may be from here. In doubt it may.

        ``names`` asks whether the element itself is new. An added line can give something to an old one as well: by its class, its
        tag, all of its classes in one text, or with all the ``colours`` of the thing, whichever element that says.
        """
        words = self._words
        if not self.known or words.unread:
            return True
        by_class = any(name in words.selectors or (name in words.quoted and says_which(name) and not of_a_framework(name)) for name in element.classes)
        together = bool(element.classes) and frozenset(element.classes) in words.boxes
        painted = bool(colours) and words.colours.issuperset(colours)
        return by_class or element.tag in words.tags or together or painted or self.names(element)

    def _says(self, name: str) -> bool:
        texts, plain = self._words, _plain(name)
        if len(plain) < 3:
            return False
        if " " not in plain:  # "Add" is in half of all code, so it has to be a whole text, and written like it
            return plain in texts.texts or (plain.isupper() and plain.capitalize() in texts.texts)
        words = plain.casefold().split(" ")
        if len(name) >= 60 and len(words) > 2:  # it was cut, maybe inside a word
            words.pop()
        if any(" ".join(words[:n]) in texts.folded for n in range(2, len(words) + 1)):
            return True
        folded, near = f" {' '.join(words)} ", texts.by_pair.get((words[0], words[1]), ())
        return folded in texts.all_folded if len(near) > _MANY else any(folded in f" {text} " for text in near)

    def _own_class(self, name: str) -> bool:
        if of_a_framework(name) or name in self._words.not_new:
            return False
        return name in self._words.selectors or (name in self._words.quoted and says_which(name))

    @cached_property
    def _words(self) -> _Words:
        return _Words.of(self._diff)


@dataclass
class _Words:
    ids: set[str] = field(default_factory=set)
    texts: set[str] = field(default_factory=set)  # what a person reads, as written
    quoted: set[str] = field(default_factory=set)  # single words of quoted text: classes are among them
    boxes: set[frozenset[str]] = field(default_factory=set)  # the words of one quoted text, when they are several
    selectors: set[str] = field(default_factory=set)  # classes a style sheet defines
    tags: set[str] = field(default_factory=set)  # and the tags it has rules for
    colours: set[RGB] = field(default_factory=set)
    unread: bool = False  # what a page may show is in added lines that were not read
    not_new: set[str] = field(default_factory=set)  # words of the lines that were there
    old_boxes: set[frozenset[str]] = field(default_factory=set)
    read: int = 0  # quoted texts

    @classmethod
    def of(cls, diff: str) -> _Words:
        words = cls()
        files = changed_lines(diff)
        gone = Counter(_flat(line) for file in files for line in file.removed)
        for file in files:
            added = []
            for line in file.added:
                if gone[_flat(line)] > 0:  # only moved, or put one level deeper
                    gone[_flat(line)] -= 1
                    file.context.append(line)
                else:
                    added.append(line)
            for line in (*file.removed, *file.context):
                words.not_new.update(_TOKEN.findall(line))
                words.old_boxes.update(_box(match.group(match.lastindex or 0)) for match in _QUOTED.finditer(line))
            words._read(added, _MARKUP.search(file.path) is not None)
            words.unread |= file.unread
            for line in added:
                words.colours.update(colours_in(line))
                if _SHEET.search(file.path) and ("{" in line or line.rstrip().endswith(",")):
                    before, brace, _ = line.rpartition("{")
                    words.tags.update(_TAG_SELECTOR.findall(before if brace else line))
        return words

    @cached_property
    def folded(self) -> set[str]:
        return {text.casefold() for text in self.texts}

    @cached_property
    def all_folded(self) -> str:
        return "\n".join(f" {text} " for text in self.folded)

    @cached_property
    def by_pair(self) -> dict[tuple[str, str], list[str]]:
        """The texts by every two words that follow each other in them."""
        found: dict[tuple[str, str], list[str]] = {}
        for text in self.folded:
            words = text.split(" ")
            for pair in set(zip(words, words[1:])):
                found.setdefault(pair, []).append(text)
        return found

    def _read(self, added: Sequence[str], markup: bool) -> None:
        for line in added:
            self.ids.update(_ID_SELECTOR.findall(line))
            self.ids.update(_UNQUOTED_ID.findall(line))
            for selector in _CLASS_SELECTOR.findall(line):
                self.selectors.update(selector.strip(".").split("."))
            for match in _QUOTED.finditer(line) if self.read < _MOST_QUOTED else ():
                if match.end() - match.start() < 5:  # under three characters between the quotes say nothing
                    continue
                self.read += 1
                text = match.group(match.lastindex or 0)
                self.quoted.update(_TOKEN.findall(text))
                self.boxes.add(_box(text))
                of, kept = _belongs_to(line[max(0, match.start() - _LOOKED_BACK) : match.start()])
                if of in _NAMES_AN_ELEMENT or (not kept and _LIKE_AN_ID.search(text)):
                    self.ids.add(text)
                if not kept:
                    self._add_text(_PUT_IN.sub(" ", text))
            if markup and not _COMMENT.match(line):
                line = html.unescape(_PUT_IN.sub(" ", line))
                if not _NO_LINE_OF_TEXT.search(line) and _LETTER.search(line):
                    self._add_text(line)
        if markup:
            for text in map(html.unescape, _TEXT_NODE.findall(_PUT_IN.sub(" ", "\n".join(added)))):
                if not _NO_TEXT.search(text):
                    self._add_text(text)

    def _add_text(self, text: str) -> None:
        plain = _plain(html.unescape(text))
        if len(plain) >= 3:
            self.texts.add(plain)


def _box(text: str) -> frozenset[str]:
    classes = text.split()
    return frozenset(classes[:_CLASSES_KEPT] if len(classes) >= _ENOUGH_CLASSES else ())


def _belongs_to(before: str) -> tuple[str, bool]:
    """The attribute or key a quoted text is the value of, and whether nobody reads that value on the page."""
    before = before.rstrip()
    if _LOADS.search(before[-12:]) or before.endswith(("==", "!=")):
        return "", True
    before = before.removesuffix("{").rstrip()
    if before[-1:] not in ("=", ":"):
        return "", False
    named = before[:-1].rstrip().rstrip("\"'")
    name = named[len(named.rstrip(_WORD)) :].lower()
    return name, name in _KEPT_FROM_VIEW or name.startswith(("data-", "on")) or (name == "name" and before.endswith("="))


def _plain(text: str) -> str:
    """The words of a text without its numbers and signs: "3 notes left!" is "notes left"."""
    return " ".join(word for word in re.findall(r"[^\W_]+(?:['’][^\W_]+)*", text) if not word.isdigit())


def _flat(line: str) -> str:
    return " ".join(line.split())


@dataclass
class FileLines:
    path: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)
    unread: bool = False  # it is a style sheet, and an added line of it is in none of these


def changed_lines(diff: str) -> list[FileLines]:
    """The lines of a unified diff by file, the app's own source only, up to ``MOST_ADDED`` of what is added.

    The counts of each hunk say what is a line of it: a removed "-- x" looks like a header.
    """
    file: FileLines | None = None
    old = new = read = 0
    files: list[FileLines] = []
    for line in _lines(diff):
        if file is not None and (old > 0 or new > 0) and line[:1] in ("+", "-", " ", "\\", ""):
            sign, text = line[:1], line[1:]
            old -= sign in ("-", " ", "")
            new -= sign in ("+", " ", "")
            if sign == "\\" or len(text) > _LONGEST_LINE or _NOT_SOURCE.search(file.path):
                file.unread |= sign == "+" and _SHEET.search(file.path) is not None
                continue
            if sign == "+":
                read += len(text)
                if read <= MOST_ADDED:
                    file.added.append(text)
                else:
                    file.unread = True
            else:
                (file.removed if sign == "-" else file.context).append(text)
        elif line.startswith("+++ "):
            path = line[4:].split("\t")[0].strip().strip('"')
            file = FileLines(path[2:] if path.startswith("b/") else path)
            files.append(file)
        elif match := _HUNK.match(line):
            old, new = (int(count) if count is not None else 1 for count in match.groups())
        elif line.startswith("diff --git "):
            file, old, new = None, 0, 0
    return files


def _lines(text: str) -> Iterator[str]:
    return (line.rstrip("\r") for line in text.split("\n"))
