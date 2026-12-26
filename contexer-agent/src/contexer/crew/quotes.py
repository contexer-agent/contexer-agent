"""Where a line a model quoted is in a file.

A review note is a model's claim about a line of code. In five real reviews (2026-12-02 to -04) sixteen
such claims were handed in and code confirmed none; one said a function returns 61 for an input that
the file, at the line named, returns null for. Nothing asked the model to show the line. Now a note
carries the line word for word, and code looks for it here before the claim counts (#248).

Code does not judge the claim. It finds the quoted text on a line of the file, near the line the note
names, or it does not: a note that quotes code that is not there is not about this change.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# A quote shorter than this is a brace, a keyword or a name that any file has near any line.
MIN_QUOTE_CHARS = 8
# How far from the line a note names its quote may be. A model counts lines from a hunk header and is
# often a few off; further than this is another place in the file.
NEAR_LINES = 5
# What a copy puts in front of a line: the + or - of a diff, the `37: ` of a numbered read.
_COPIED = (re.compile(r"^[+-]\s*"), re.compile(r"^\d+:\s*"))


def flat(text: str) -> str:
    """``text`` on one line with single spaces, and with straight quotes: how two copies of a line are compared."""
    return " ".join(text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').split())


def _forms(quote: str) -> list[str]:
    """The quote as it may be in the file: as written, and without what a copy put in front of it.

    Of several quoted lines the first that is long enough decides: it is the line the note points at.
    """
    for line in quote.splitlines():
        written = flat(line).strip("`").strip()
        forms = [written, *(flat(pattern.sub("", written, count=1)) for pattern in _COPIED if pattern.match(written))]
        forms = [form for form in dict.fromkeys(forms) if len(form) >= MIN_QUOTE_CHARS]
        if forms:
            return forms
    return []


def found_at(quote: str, lines: Sequence[str], near: int = 0, within: int = NEAR_LINES) -> int:
    """The number (from 1) of the line of ``lines`` that holds ``quote`` word for word, or 0.

    Spaces aside, and letters as they are written: code is not found by its lower case. With ``near``
    only the lines within ``within`` of it count, and the closest wins. With no ``near`` (a note about
    a whole file) it is the first line that holds the quote.
    """
    forms = _forms(quote)
    if not forms:
        return 0
    first = max(1, near - within) if near > 0 else 1
    last = min(len(lines), near + within) if near > 0 else len(lines)
    at = [number for number in range(first, last + 1) if any(form in flat(lines[number - 1]) for form in forms)]
    if not at:
        return 0
    return min(at, key=lambda number: abs(number - near)) if near > 0 else at[0]
