"""The rows of a page's lists and the fields of its forms, as lines of text a draft is given, and read back from it.

An outline is a line for each element. On a page of plain blocks nothing in it says where one row ends and the next
begins, or that a field has no name. Three rules on drafted checks need that: a value of a row nobody touches
(``contract/untouched.py``, #404), a row expected beside its open form (``contract/openform.py``, #405), and a field no check
uses (``contract/unused.py``, #409).

``verification/readfacts.py`` reads them from the page. A draft gets them after the outline (``fact_lines``), so the model
reads them too, and whoever has that text has the facts (``rows_in``, ``fields_in``). Every text of the page is written as
JSON on one line, so no page can write a line of its own. It is masked before (``observer/models.py:
BrowserObservation.masked``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

HEADING = "What a program read of the lists and forms of this page. Each line is one row of a list, or the fields that stand together:"
# How much of it a draft is given of one page, and of one text.
MAX_FACT_CHARS = 4_000
_MAX_TEXT_CHARS = 160

_NAME = r'"(?:[^"\\]|\\.)*"'
_ROW = re.compile(rf"^- list under ({_NAME}), row ({_NAME}): (\[.*\])$", re.MULTILINE)
_FIELDS = re.compile(rf"^- fields together under ({_NAME}): (\[.*\])$", re.MULTILINE)
_WORD = re.compile(r"\w+")


class PageRow(BaseModel):
    """One row of a list on a page, as ``verification/rows.js`` tells it: the heading it is under, its name, all it says."""

    heading: str
    name: str
    texts: list[str] = Field(default_factory=list)
    controls: list[str] = Field(default_factory=list)


class PageFields(BaseModel):
    """The fields of one form under one heading, each by the name a person reads."""

    heading: str
    names: list[str] = Field(default_factory=list)


def fact_lines(rows: Sequence[PageRow], fields: Sequence[PageFields], goal: str, limit: int = MAX_FACT_CHARS) -> list[str]:
    """The facts as lines of the text a draft is given, those the goal names first. Empty when the page has none.

    A line that is over the limit is left out whole and counted: half a row would say something else.
    """
    said = {word.casefold().rstrip("s") for word in _WORD.findall(goal) if len(word) > 2}

    def named(heading: str) -> int:
        words = {word.casefold().rstrip("s") for word in _WORD.findall(heading) if len(word) > 2}
        return -len(words & said)

    lines = [(named(row.heading), _row_line(row)) for row in rows]
    lines += [(named(group.heading), f"- fields together under {_json(group.heading)}: {_json(group.names)}") for group in fields]
    if not lines:
        return []
    kept, size, left = [HEADING], len(HEADING), 0
    for _rank, line in sorted(lines, key=lambda ranked: ranked[0]):  # stable: otherwise as the page has them
        if size + len(line) + 1 > limit:
            left += 1
            continue
        kept.append(line)
        size += len(line) + 1
    return [*kept, f"({left} more are not listed)"] if left else kept


def _row_line(row: PageRow) -> str:
    # A text that was shortened ends in "…" and is compared with nothing (``untouched.py``).
    said = [text if len(text) <= _MAX_TEXT_CHARS else f"{text[:_MAX_TEXT_CHARS]}…" for text in row.texts]
    return f"- list under {_json(row.heading)}, row {_json(row.name)}: {_json([said, row.controls])}"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def rows_in(text: str) -> list[PageRow]:
    """The rows that are written in ``text`` by :func:`fact_lines`."""
    found: list[PageRow] = []
    for heading, name, said in _ROW.findall(text):
        texts, controls = json.loads(said)
        found.append(PageRow(heading=json.loads(heading), name=json.loads(name), texts=texts, controls=controls))
    return found


def fields_in(text: str) -> list[PageFields]:
    """The groups of fields that are written in ``text`` by :func:`fact_lines`."""
    return [PageFields(heading=json.loads(heading), names=json.loads(names)) for heading, names in _FIELDS.findall(text)]
