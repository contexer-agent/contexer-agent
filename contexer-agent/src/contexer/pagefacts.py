"""The rows of a page's lists and the fields of its forms, as lines of text a draft is given, and read back from it.

An outline is a line for each element. On a page of plain blocks nothing in it says where one row ends and the next
begins, or that a field has no name. Three rules on drafted checks need that: a value of a row nobody touches
(``contract/untouched.py``, #404), a row expected beside its open form (``contract/openform.py``, #405), and a field no check
uses (``contract/unused.py``, #409).

``verification/readfacts.py`` reads them from the page. A draft gets them after the outline (``fact_lines``), so the model
reads them too, and whoever has that text has the facts (``rows_in``, ``fields_in``). Every text of the page is written as
JSON on one line, so no page can write a line of its own, and they are read back only from right under ``HEADING``: a line
like them anywhere else is the page's. It is masked before (``observer/models.py: BrowserObservation.masked``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence

from pydantic import BaseModel, Field, ValidationError

HEADING = "What a program read of the lists and forms of this page. Each line is one row of a list, or the fields that stand together:"
# How much of it a draft is given of one page, and of one text.
MAX_FACT_CHARS = 4_000
_LEFT_OUT = re.compile(r"^\(\d+ more are not listed\)$", re.MULTILINE)
_MAX_TEXT_CHARS = 160

_NAME = r'"(?:[^"\\]|\\.)*"'
_ROW = re.compile(rf"- list under ({_NAME}), row ({_NAME}): (\[.*\])")
_FIELDS = re.compile(rf"- fields together under ({_NAME}): (\[.*)")
_ALSO = ", also found as "
_WORD = re.compile(r"\w+")
# Where a page's text was cut at its size limit (observer/playwright.py, gate/grounding.py).
_CUT_SHORT = re.compile(r"\(truncated\)|- \.\.\. \(\d+ lines? left out\)")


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
    # What else a check may find a field by, its placeholder or its test id: of those that have such a name.
    also: dict[str, list[str]] = Field(default_factory=dict)


def was_cut(page: str) -> bool:
    """Whether the text of a page was cut at its size limit: what is not in it may be on the page."""
    return _CUT_SHORT.search(page) is not None


def rows_left_out(page: str) -> bool:
    """Whether the facts of a page were cut at their limit: it may have rows that are not in them."""
    return _LEFT_OUT.search(page) is not None


def fact_lines(rows: Sequence[PageRow], fields: Sequence[PageFields], goal: str, limit: int = MAX_FACT_CHARS) -> list[str]:
    """The facts as lines of the text a draft is given, those the goal names first. Empty when the page has none.

    A line that is over the limit is left out whole and counted: half a row would say something else.
    """
    said = {word.casefold().rstrip("s") for word in _WORD.findall(goal) if len(word) > 2}

    def named(heading: str) -> int:
        words = {word.casefold().rstrip("s") for word in _WORD.findall(heading) if len(word) > 2}
        return -len(words & said)

    lines = [(named(row.heading), _row_line(row)) for row in rows]
    lines += [(named(group.heading), _fields_line(group)) for group in fields]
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


def _fields_line(group: PageFields) -> str:
    also = f"{_ALSO}{_json(group.also)}" if group.also else ""
    return f"- fields together under {_json(group.heading)}: {_json(group.names)}{also}"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def rows_in(text: str) -> list[PageRow]:
    """The rows that are written in ``text`` by :func:`fact_lines`."""
    return [fact for fact in _facts(text) if isinstance(fact, PageRow)]


def fields_in(text: str) -> list[PageFields]:
    """The groups of fields that are written in ``text`` by :func:`fact_lines`."""
    return [fact for fact in _facts(text) if isinstance(fact, PageFields)]


def _facts(text: str) -> Iterator[PageRow | PageFields]:
    """The facts under each ``HEADING``, up to the first line that is none."""
    is_under = False
    for line in text.split("\n"):
        if not is_under or line == HEADING:
            is_under = line == HEADING
            continue
        fact = _fact(line)
        is_under = fact is not None
        if fact is not None:
            yield fact


def _fact(line: str) -> PageRow | PageFields | None:
    row, group = _ROW.fullmatch(line), _FIELDS.fullmatch(line)
    try:
        if row is not None:
            texts, controls = json.loads(row[3])
            return PageRow(heading=json.loads(row[1]), name=json.loads(row[2]), texts=texts, controls=controls)
        if group is not None:
            names, end = json.JSONDecoder().raw_decode(group[2])
            also = group[2][end:]
            if not also or also.startswith(_ALSO):
                return PageFields(heading=json.loads(group[1]), names=names, also=json.loads(also.removeprefix(_ALSO)) if also else {})
    except (ValueError, TypeError, ValidationError):
        pass
    return None
