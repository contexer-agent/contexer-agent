"""What is wrong with a contexer.toml that is no TOML, for the two mistakes a person makes who was told what to add to it.

TOML's own words for them are "Cannot declare ('app',) twice (at line 7, column 5)" and "Invalid value (at line 2,
column 9)": true, and no help to somebody who has not written TOML before.
"""

from __future__ import annotations

import re

_PLACE = re.compile(r"\(at line (\d+), column (\d+)\)$")
_TWICE = re.compile(r"Cannot declare \((.+?)\) twice")
_HEADER = re.compile(r"\s*\[([^\[\]]+)\]\s*(?:#.*)?")
_SETTING = re.compile(r"""\s*([\w-]+)\s*=\s*(?!(?:true|false)\s*(?:#|$))(?=[^\s\d"'\[{+-])""", re.IGNORECASE)


def explain(text: str, error: str) -> str:
    """``error``, as ``tomllib`` says it of ``text``, with the likely cause in its place where that is one of the two."""
    place = _PLACE.search(error)
    if place is None:
        return error
    line, column = int(place[1]), int(place[2])
    lines = text.replace("\r\n", "\n").split("\n")
    if twice := _TWICE.match(error):
        table = _name(twice[1].replace(",", "."))
        first = next((n for n, there in enumerate(lines[: line - 1], 1) if (h := _HEADER.fullmatch(there)) and _name(h[1]) == table), None)
        if first is not None:
            return f"[{table}] is there twice, in line {first} and in line {line}. Keep one, with the settings of both under it."
    elif error.startswith(("Invalid value", "Expected newline or end of document after a statement")) and line <= len(lines):
        # A value that starts where TOML stopped, or before it: `true-server` is a `true` with something behind it.
        setting = _SETTING.match(lines[line - 1])
        if setting is not None and (setting.end() == column - 1 or not error.startswith("Invalid value")):
            # The value itself is not repeated: it can be a password.
            return f'line {line}: the value of {setting[1]} is a text without quotes. Write it as {setting[1]} = "...", with straight quotes.'
    return error


def _name(dotted: str) -> str:
    """``'app', 'env'`` and ``app . "env"`` as ``app.env``."""
    return ".".join(part for part in (p.strip().strip("\"'") for p in dotted.split(".")) if part)
