"""Text a model or a page wrote, as one line that does nothing: what a result, a pull request and a comment show of it.

A model's sentence can be a page long, and it can hold characters that draw nothing and change what is around
them: a terminal obeys ESC, and a direction override shows the rest of a line backwards. Both are taken out
here, for every place that shows such text and is no terminal (``cli/term.py: inert`` shows a terminal's).
What the text itself is written with stays: a pair of isolates around a Hebrew name turns only that name.
"""

from __future__ import annotations

import re
import unicodedata

ONE_LINE = 160  # characters: what is read at a glance

# C0, DEL and C1 but tab, newline and U+0085 (a next line), and the characters that turn the direction of what follows.
# Not the joiners: an emoji or a Persian word is made with those.
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x84\x86-\x9f\u202a-\u202e]")
_ISOLATES = re.compile(r"[\u2066-\u2069]")
_CLOSES = "\u2069"
_JOINER = "\u200d"


def drawn(text: str) -> str:
    """``text`` without its control characters, direction overrides and isolates that are not closed. Its lines stay lines."""
    text = _UNSEEN.sub("", text.replace("\r\n", "\n").replace("\r", "\n").replace("\x85", " "))
    return "\n".join(_closed(line) for line in text.split("\n"))


def _closed(line: str) -> str:
    """``line`` without each isolate that it opens and does not close, or closes and did not open."""
    opened: list[int] = []
    alone: set[int] = set()
    for found in _ISOLATES.finditer(line):
        if found.group() != _CLOSES:
            opened.append(found.start())
        elif opened:
            opened.pop()
        else:
            alone.add(found.start())
    alone.update(opened)
    return "".join(char for at, char in enumerate(line) if at not in alone) if alone else line


def shorten(text: str, limit: int) -> str:
    """At most ``limit`` characters: cut at a word where that keeps most of them, and never through one drawn character."""
    if len(text) <= limit:
        return text
    at = max(limit - 1, 0)
    while at > 0 and _goes_on(text, at):
        at -= 1
    cut = text[:at]
    words = cut.rsplit(" ", 1)[0]
    if 2 * len(words) > len(cut):  # else one long word would take nearly all of it away
        cut = words
    return f"{_closed(cut.rstrip(' ,;:-'))}…"


def _goes_on(text: str, at: int) -> bool:
    """Whether the character at ``at`` is drawn as a part of the one before it: a joined emoji, a skin tone, an accent."""
    char = text[at]
    return _JOINER in (char, text[at - 1]) or unicodedata.category(char).startswith("M") or "\U0001f3fb" <= char <= "\U0001f3ff"


def one_line(text: str, limit: int = ONE_LINE) -> str:
    """``text`` as one line of at most ``limit`` characters. Mask it first: a secret that is cut is not found."""
    return shorten(" ".join(drawn(text).split()), limit)
