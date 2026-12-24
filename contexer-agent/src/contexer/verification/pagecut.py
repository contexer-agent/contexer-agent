"""The part of a page that a failed check is about, within a limit (#376).

What the browser saw of a page is an outline (``observer/playwright.py: capture_ui_snapshot``): one line for each
element, indented under the one it is in. A coding agent, Triage and the Diagnoser were given its first lines, and
on a page with a menu and a header those are the menu and the header. Two live runs were repaired from them:
one was told of no Edit button on a page that had two, the other took a role away from a correct list.

``cut_page`` keeps the lines around what the check names: the heading above it, the row it is in, and what is
next to it, the nearest first. The start of the page is kept only when nothing the check names is there. Where
lines are left out, a line says how many. A cut can be cut again: the result of a check holds one of
``UI_SNAPSHOT_MAX_CHARS`` characters (``with_page_cut``), and a prompt a shorter one of that. Which of the names are
not on the page is found once, on the page itself, and kept with the result: a line that was shortened says less.

The outline is the app's own text. Nothing here reads it as anything but lines to keep or to leave out.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from contexer.verification.checks import CheckResult, Locator, whole_words

# How much of a page is looked through, up to the end of a line.
_MAX_READ_CHARS = 200_000
# Places of what the check names that are shown, for each name.
_MAX_PLACES = 3
# A line is one element and can hold a whole article.
_MAX_LINE_CHARS = 300
# How many lines of one place come before any line of the next, and what a row may hold to be shown as one.
_MAX_NAMED_LINES = 4
_MAX_ROW_LINES = 12
# Room for a line that says how much is left out.
_MAX_GAP_CHARS = 60

_GAP = re.compile(r"\s*- \.\.\. \((\d+) lines? left out\)")
_ROLE = re.compile(r"[a-z]+(?=[ :]|$)")
# Each part of it can match in one way only, so a long line of brackets is read once.
_ATTRIBUTES = re.compile(r"(?<!\])(?: \[[^\[\]]*\])+(?=:|$)")
# What the outline ends with, from the page's HTML: test ids, placeholders, names of data attributes.
_FROM_THE_HTML = ("[data-testid=", "placeholder=", "data attributes on the page:")
# The elements a person reads as one row, card or form.
_ROWS = frozenset({"listitem", "row", "article", "dialog", "alertdialog", "group", "form", "menuitem", "treeitem"})


@dataclass(frozen=True)
class PageCut:
    """What is kept of a page, a line for each stretch that is not, and which of the names are on it."""

    lines: list[str]
    found: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    whole: bool = True
    read_to: int = 0  # how many characters of the page were looked through, when it is longer than that

    def heading(self) -> str:
        """What the lines are, as a report introduces them: ``the page offered instead, around "Car loan":``."""
        said = "the page offered instead"
        if self.whole:
            return f"{said}:"
        where = f"in its first {self.read_to:,} characters" if self.read_to else "on it"
        absent = f"{_quoted(self.missing)} {'is' if len(self.missing) == 1 else 'are'} not {where}" if self.missing else ""
        if self.found:
            return f"{said}, around {_quoted(self.found)}{f' ({absent})' if absent else ''}:"
        return f"{said} ({absent}, so this is its start):" if absent else f"{said}:"


def names_in(target: Locator | None) -> dict[str, str]:
    """What a person could look for on the page to find ``target``: the element it is inside, then its own name.
    Each with its role, '' when the check gives none."""
    names: dict[str, str] = {}
    for loc in (target.within, target) if target is not None else ():
        said = (loc.name or loc.text or loc.label or loc.placeholder or loc.test_id or "") if loc is not None else ""
        if loc is not None and said.strip():
            names.setdefault(said, loc.role or "")
    return names


def with_page_cut(result: CheckResult, limit: int) -> CheckResult:
    """``result`` with its page at the length that is kept, and what of ``looked_for`` is not on the page.

    For a result that was masked: a cut comes after masking.
    """
    page, read_to = result.ui_at_failure, 0
    if len(page) > _MAX_READ_CHARS:
        start = page[:_MAX_READ_CHARS]
        start = start[: max(start.rfind("\n"), 0) or max(start.rfind(" "), 0)]
        page, read_to = f"{start}\n- ... ({page.count(chr(10), len(start)) or 1} lines left out)", _MAX_READ_CHARS
    cut = cut_page(page, result.looked_for, max_chars=limit, read_to=read_to)
    absent = [name for name in result.looked_for if not _Outline(page.splitlines()).places(name)] if cut.whole else cut.missing
    return result.model_copy(update={"ui_at_failure": "\n".join(cut.lines), "absent": absent, "read_to": read_to})


def cut_page(
    page: str,
    names: Mapping[str, str] | Iterable[str],
    *,
    max_lines: int | None = None,
    max_chars: int | None = None,
    absent: Sequence[str] | None = None,
    read_to: int = 0,
) -> PageCut:
    """``page`` within the limits, around the places where it says one of ``names`` (each with its role, if known).

    The lines that say how much was left out count towards ``max_lines``. ``absent`` and ``read_to`` are what was
    found out when ``page`` was cut before.
    """
    roles = dict(names) if isinstance(names, Mapping) else dict.fromkeys(names, "")
    names = list(roles)
    lines = page.splitlines()
    fits = (max_lines is None or len(lines) <= max_lines) and (max_chars is None or len(page) <= max_chars)
    outline = _Outline(lines)
    if fits and not any(outline.left_out):
        return PageCut(lines)
    places = {name: outline.places(name, role) for name, role in roles.items()}
    missing = [name for name in names if (not places[name] if absent is None else name in absent)]
    found = [name for name in names if name not in missing]
    if fits:
        return PageCut(lines, found, missing, whole=False, read_to=read_to)
    outline.lines = [_short(line, names) for line in lines]
    kept: set[int] = set()
    size = 0
    for number in _nearest_first(outline, [places[name] for name in names if places[name]]) if any(places.values()) else range(len(lines)):
        if number in kept or outline.left_out[number]:
            continue
        longer = size + len(outline.lines[number]) + 1
        if max_chars is not None and longer > max_chars - _MAX_GAP_CHARS * (_gaps(outline, kept | {number}) + 1):
            continue
        if max_lines is not None and len(kept) + 1 + _gaps(outline, kept | {number}) > max_lines:
            continue
        kept.add(number)
        size = longer
    return PageCut(_with_gaps(outline, kept, max_chars is None), found, missing, whole=False, read_to=read_to)


class _Outline:
    """The page's lines with how deep each is, what it says, and where a name stands in them."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        # How many lines of the page a line stands for that says so; 0 for a line of the page itself.
        self.left_out = [int(gap[1]) if (gap := _GAP.fullmatch(line)) else 0 for line in lines]
        self.depth = [len(line) - len(line.lstrip()) for line in lines]
        bare = [_unquoted(line.strip().removeprefix("- ")) for line in lines]
        self.role = [found[0] if (found := _ROLE.match(said)) else "" for said in bare]
        self.html = [said.startswith(_FROM_THE_HTML) for said in bare]
        self.says = ["" if gap else _said(said, role) for said, role, gap in zip(bare, self.role, self.left_out, strict=True)]

    def places(self, name: str, role: str = "") -> list[tuple[int, int, int]]:
        """The first and last line of each place that says ``name``: one line, or several that say it together
        (a row whose words are in separate elements). And how far it is from being what is called so: 0 for an
        element with exactly that name and ``role``, 1 with that name, 2 for one that holds it.

        What the HTML says counts when nothing a person reads does: a test id's line, and before it the element
        that reads as that line says.
        """
        said_so = self._places(name)
        if not said_so or not self.html[said_so[0][0]]:
            return [(start, end, self._distance(start, end, name, role)) for start, end in said_so]
        reads = [text for start, _end in said_so[:_MAX_PLACES] if (text := _reads_as(self.says[start]))]
        shown = [(at, end, self._distance(at, end, text, "")) for text in reads for at, end in self._places(text) if not self.html[at]]
        return [*shown, *((start, end, 1) for start, end in said_so)]  # after what reads exactly so

    def _distance(self, start: int, end: int, name: str, role: str) -> int:
        if start != end or " ".join(self.says[start].split()).casefold() != " ".join(name.replace('"', " ").split()).casefold():
            return 2
        return 0 if role in ("", self.role[start]) else 1

    def _places(self, name: str) -> list[tuple[int, int]]:
        wanted = whole_words(name.replace('"', " "))
        for from_html in (False, True):
            text, starts = "", []
            for says, html in zip(self.says, self.html, strict=True):
                starts.append(len(text))
                text += f"{says} " if html == from_html else ""
            found = [(_line_at(starts, hit.start()), _line_at(starts, hit.end() - 1)) for hit in wanted.finditer(text) if hit.end() > hit.start()]
            if found:
                return list(dict.fromkeys(found))
        return []

    def heading_above(self, number: int) -> int | None:
        """The heading a person reads ``number`` under: the nearest one before it that is no deeper than it."""
        return next((n for n in range(number - 1, -1, -1) if self.role[n] == "heading" and self.depth[n] <= self.depth[number]), None)

    def around(self, number: int) -> Iterator[int]:
        """The elements ``number`` is in, the nearest first."""
        depth = self.depth[number]
        for n in range(number - 1, -1, -1):
            if self.depth[n] < depth and not self.left_out[n]:
                depth = self.depth[n]
                yield n

    def inside(self, number: int) -> range:
        """``number`` and every line under it."""
        end = number + 1
        while end < len(self.lines) and self.depth[end] > self.depth[number]:
            end += 1
        return range(number, end)


def _nearest_first(outline: _Outline, places: list[list[tuple[int, int, int]]]) -> list[int]:
    """The page's lines in the order they are kept, around the first places of each name.

    An element that is called exactly so comes before one that only holds the name, as a step takes them (#298).
    Then the places of the first name (what the target is inside) come in the page's order, and of the others the
    ones nearest to those. A line's cost is what it is to its place: the place itself, its heading, its row, then what
    is beside it by distance, where what follows a line says more of it than what stands before. One place of every
    name comes before a second of any: a name whose places were all left out would be said not to be on the page.
    """
    chosen: dict[tuple[int, int], int] = {}  # a place -> how many places of its name come before it
    for of_name in places:
        first = list(chosen)[:_MAX_PLACES]
        near = sorted(of_name, key=lambda place: (place[2], min((abs(place[0] - at[0]) for at in first), default=0)))
        for nth, (start, end, _distance) in enumerate(near[:_MAX_PLACES]):
            chosen[start, end] = min(nth, chosen.get((start, end), nth))
    cost: dict[int, float] = {}

    def put(number: int, at: float) -> None:
        cost[number] = min(at, cost.get(number, at))

    for rank, ((start, end), nth) in enumerate(chosen.items()):
        late = rank / 100  # of two lines that are as near, the one of the earlier place
        for number in range(start, min(end, start + _MAX_NAMED_LINES - 1) + 1):
            put(number, (0.5 if nth else 0) + late)
        heading = outline.heading_above(start)
        if heading is not None:
            put(heading, 1 + late)
        for above in outline.around(start):
            row = outline.inside(above)
            if outline.role[above] in _ROWS and len(row) <= _MAX_ROW_LINES:
                for number in row:
                    put(number, 2 + abs(number - start) / 10 + late)
                break
        for number in range(len(outline.lines)):
            put(number, 4 + (number - end if number > end else 1.5 * (start - number)) + late)
    return sorted(cost, key=lambda number: (cost[number], number))


def _gaps(outline: _Outline, kept: set[int]) -> int:
    """How many lines it takes to say what is left out between, before and after the lines that are kept."""
    edges = [-1, *sorted(kept), len(outline.lines)]
    return sum(1 for here, there in zip(edges, edges[1:], strict=False) if there - here > 1)


def _with_gaps(outline: _Outline, kept: set[int], roomy: bool) -> list[str]:
    """The kept lines, and one for each stretch between them that says how many are not. ``roomy``: only lines are counted."""
    out: list[str] = []
    edges = [*sorted(kept), len(outline.lines)]
    here = -1
    for there in edges:
        count = sum(outline.left_out[n] or 1 for n in range(here + 1, there))
        if there - here == 2 and not outline.left_out[here + 1] and (roomy or len(outline.lines[here + 1]) <= _MAX_GAP_CHARS):
            out.append(outline.lines[here + 1])  # one line takes no more room than to say that it is not there
        elif count:
            beside = outline.depth[there] if there < len(outline.lines) else 0
            out.append(f"{' ' * beside}- ... ({count} line{'' if count == 1 else 's'} left out)")
        if there < len(outline.lines):
            out.append(outline.lines[there])
        here = there
    return out


def _short(line: str, names: Sequence[str]) -> str:
    """A long line as it is shown: its start, or the part of it that says a name."""
    if len(line) <= _MAX_LINE_CHARS:
        return line
    start = next((hit.start() for name in names if (hit := whole_words(name).search(line))), 0)
    if start < _MAX_LINE_CHARS // 2:
        return f"{line[:_MAX_LINE_CHARS].rstrip()}…"
    begins = line[: len(line) - len(line.lstrip()) + 20]  # how deep it is, and what kind of element
    return f"{begins}… {line[start - 40 : start - 40 + _MAX_LINE_CHARS].strip()}…"


def _line_at(starts: list[int], offset: int) -> int:
    """The line that holds the character at ``offset`` of the text, given where each line's part of it starts."""
    return bisect_right(starts, offset) - 1


def _unquoted(said: str) -> str:
    """A line that YAML had to quote (``'img "Fri: 0 of 2"'``) as it reads without."""
    return re.sub(r"^'(.*)'(:?)$", lambda found: found[1].replace("''", "'") + found[2], said)


def _said(line: str, role: str) -> str:
    """What a person reads of an element: its name and its text, without the role, the attributes and an address."""
    if line.startswith("/"):
        return line.partition(": ")[2] if line.startswith("/placeholder:") else ""
    if line.startswith(_FROM_THE_HTML):
        return line
    said = _ATTRIBUTES.sub("", line[len(role) :], count=1).strip().removeprefix(":").removesuffix(":")
    return said.replace('\\"', " ").replace('"', " ").strip()


def _reads_as(line: str) -> str:
    """What the element of a test id's line reads as (``[data-testid="pay"] text="Order"``), as far as the line says it."""
    _test_id, said, text = line.rpartition('] text="')
    return text.removesuffix('"').removesuffix("…") if said else ""


def _quoted(names: Sequence[str]) -> str:
    said = [f'"{" ".join(name.split())[:80]}"' for name in names]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"
