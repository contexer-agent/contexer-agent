"""Text a model or a page wrote, as one line that does nothing: what a result, a pull request and a comment show of it.

A model's sentence can be a page long, and it can hold characters that draw nothing and change what is around
them: a terminal obeys ESC, and a direction override shows the rest of a line backwards. Both are taken out
here, for every place that shows such text and is no terminal (``cli/term.py: inert`` shows a terminal's).
"""

from __future__ import annotations

import re

ONE_LINE = 160  # characters: what is read at a glance

# C0, DEL and C1 but tab and newline, and the characters that turn or isolate the direction of what follows.
# Not the joiners: an emoji or a Persian word is made with those.
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def drawn(text: str) -> str:
    """``text`` without its control characters and direction overrides. Its lines stay lines."""
    return _UNSEEN.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def shorten(text: str, limit: int) -> str:
    """Cut at a word boundary, so a line never ends mid-word."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…"


def one_line(text: str, limit: int = ONE_LINE) -> str:
    """``text`` as one line of at most ``limit`` characters. Mask it first: a secret that is cut is not found."""
    return shorten(" ".join(drawn(text).split()), limit)
