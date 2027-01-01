"""A list item that a draft names and the page does not have: its rows are plain blocks (#501).

Seen live: a page lists two loans, each a block of paragraphs and a button. A program reads such rows
(``verification/readfacts.py``) and the draft is told of them. 14 of 15 drafted checks pressed "Edit Car loan" and then typed
into ``spinbutton "Loan amount" in listitem "Car loan"``. No app that keeps its page passes that, and the coding agent is paid first.

So the check has a flag (``item_flags``), which goes back to the drafting model once and to the person if it is still there
(``contract/sendback.py``). Code names no field and no button otherwise by itself. It did in a first version, and a review found right apps that
failed then and wrong ones that passed: whether the rows stay as they are is for the goal to say, and code reads only the page.

What code does is to say what a correction may be (``as_on_the_page``), and only such a one is taken: a field or a button of the
form that a step has opened for that row is named by itself. The replay takes the one in the form that came last
(``verification/opened.py``), in a real list as in plain blocks. Two right apps with a real list fail then that pass the draft: one
that draws the whole page anew for "Edit", when the page has another field of that name, and one that calls its button "Save
changes" beside a "Save loan". An ordinary draft has the first limit too, and the coding task quotes the name of the button.

It is said only where the page tells it: it was read whole and every row of it is listed, the steps have not left it, one row of
exactly that name is on it, and no element of the role that the check names holds the words of that name. And only while the form
is surely the last thing that was opened: once something was pressed in it, it may be closed.

With an "Edit" that opens nothing, the check would type into another form of the page and send that one. So every press after
such a field is one that only the form of the row can have: nothing on the page is called that, and beside a longer name
("Save loan") the step says that it means the one called exactly that. With any other press, or a key, nothing is corrected.

It is all or nothing: a check that would still look inside such an item stays as it was drafted, with its flag. The button that
opens the row is one of these. Its name was put right too in a first version, and a right app with a real table failed: the live
model makes every correction it is asked for, whatever the goal says of it.

One thing code does write (``as_items``, #437): a check that looks inside such an item looks inside the ``item`` of that name under the
heading of its list. That is the same place whether the work keeps the blocks or makes a list of them, so a right app of either kind
passes, and the flag has nothing left to say. Not where the goal asks for a list or a table, which the role then proves.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from contexer.contract.gone import page_after, was_read_whole
from contexer.contract.openform import FIELD_ROLES, held_before, opens_to_edit, shuts_a_form
from contexer.pagefacts import PageRow, rows_in, rows_left_out
from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words
from contexer.verification.under import ITEM, ITEM_ROLES, ITEMS

NOT_AN_ITEM = "is not on the page, which shows the row of that name as plain blocks: what this check looks for inside one is there only when the work makes the row one"
SAY_WHERE_IT_IS = (
    "The rows of this page are no list items, so write the steps and expectations named here as they stand after the arrow. For a step on "
    'the one called exactly that, add "exactly": true to the step, beside "action"'
)
# A goal that says what the rows are to be: "as a table", "a semantic list", "use list items", "for screen readers". "A mailing list"
# is another thing, and "a loan list" the one that is there.
_TO_BE_ITEMS = re.compile(
    r"\b(?:as|into|a|an|use|uses|using)\s+(?:\w+\s+){0,2}(?:table|grid)s?\b|\b(?:as|into|use|uses|using)\s+(?:\w+\s+){0,2}lists?\b"
    r"|\ban?\s+(?:(?:\w*ordered|bulleted|numbered|html|plain|proper|real|simple)\s+)?list\b|\blist\s?(?:items?|entry|entries)\b"
    r"|\btable\s+rows?\b|\btabular\b|\b(?:an|as|into)\s+articles?\b|\b(?:li|tr|article)\s+(?:element|tag)s?\b|<\s*(?:ul|ol|li|table|tr|article)\b"
    r"|\bsemantic|\baccessib|\ba11y\b|\baria\b|\bscreen[- ]?readers?\b|\brole\s*=",
    re.IGNORECASE,
)
# The role an element has on its line of the outline, which YAML quotes when a name has a colon in it.
_ROLE = re.compile(r"\s*- '?(\w+)")
_WORD = re.compile(r"\w+")
# What a step does without the page becoming another one. With a form open, a field, a box or a list of it is of the form;
# without one, what is typed may be a search that draws the rows anew.
_STAYS = {"hover", "wait", "accept_dialog", "dismiss_dialog"}
_CHOOSES = {"fill", "check", "uncheck", "select", "upload"}


@dataclass
class _Read:
    """A check read step by step on the page it is on."""

    steps: list[Step] = field(default_factory=list)  # as the page has it
    items: list[Locator] = field(default_factory=list)  # the items that are named and are plain blocks there
    page: str = ""  # where the steps are; '' when that is not known
    pages: list[str] = field(default_factory=list)  # for each step, the page that was opened last as it was read
    opened: str = ""  # the name of the row whose form is open
    pressed: set[str] = field(default_factory=set)  # and what was pressed in it since
    alone: bool = False  # a field of that form was named by itself since the page was opened
    unsure: bool = False  # and a press after it may send another form


def as_items(check: Check, seen: str | None, goal: str) -> Check:
    """``check`` with every list item, table row or article it looks inside that the page has as plain blocks written as an ``item``.

    Whole or not at all: one that names such a row as a list item elsewhere too, or counts list items without a name, or whose rows
    have no heading of their own, stays as it was drafted, with its flag. What was told of a row holds on that page for the whole check, also after a press that
    may have drawn the list anew: an ``item`` is found in both.
    """
    read = _read(check, seen)
    if _TO_BE_ITEMS.search(goal):
        return check
    targets = [(step.target, page) for step, page in zip(check.steps, read.pages, strict=True)]
    last = _told(page_after(check.steps, seen)) if check.login is not False and check.data is None else ""
    ends = [(target, last) for e in check.expect for target in (e.target, e.before)]
    named = [(_within(target), page) for target, page in [*targets, *ends]] + [(e.within, last) for e in check.expect]
    if any(one is not None and one.role in ITEM_ROLES and not one.name for one, _page in [*targets, *ends, *named]):
        return check
    headings: dict[tuple[str, str], str] = {}
    for item, page in named:
        row = _plain_row(item, page, rows_in(page)) if item is not None and item.role in ITEM_ROLES else None
        if row is not None:
            headings[page, _folded(row.name)] = _without_count(row.heading, page)
    if not headings or any(not heading or len(_headings_saying(heading, page)) != 1 for (page, _name), heading in headings.items()):
        return check
    if any(target is not None and target.role in ITEM_ROLES and (page, _folded(target.name or "")) in headings for target, page in [*targets, *ends]):
        return check

    def found(was: Locator | None, page: str) -> Locator | None:
        heading = headings.get((page, _folded(was.name or ""))) if was is not None and was.role in ITEM_ROLES else None
        if was is None or heading is None or (was.under and not _is_same(was.under, heading, page)):
            return was
        return was.model_copy(update={"role": ITEM, "under": heading})

    def inside(target: Locator | None, page: str) -> Locator | None:
        return target.model_copy(update={"within": found(target.within, page)}) if target is not None and target.within is not None else target

    steps = [step.model_copy(update={"target": inside(step.target, page)}) for step, page in zip(check.steps, read.pages, strict=True)]
    expect = [
        e.model_copy(update={"target": inside(e.target, last), "before": inside(e.before, last), "within": found(e.within, last)}) for e in check.expect
    ]
    return check.model_copy(update={"steps": steps, "expect": expect})


def item_flags(check: Check, seen: str | None) -> list[str]:
    """A flag for each item that ``check`` looks inside and that ``seen``, the pages of the draft, shows as plain blocks."""
    return list(dict.fromkeys(f"{item.describe()} {NOT_AN_ITEM}" for item in _misplaced(check, seen)))


def _misplaced(check: Check, seen: str | None) -> list[Locator]:
    read = _read(check, seen)
    rows = rows_in(read.page)
    ends = [item for e in check.expect for item in (_within(e.target), _within(e.before), e.within)]
    found = [*read.items, *(item for item in ends if item is not None and _plain_row(item, read.page, rows) is not None)]
    return [item for item in found if item.role != ITEM]


def as_on_the_page(check: Check, seen: str | None) -> Check:
    """``check`` with nothing looked for inside such an item, when that is told for all of it; else ``check``."""
    read = _read(check, seen)
    expect = [*check.expect]
    if read.opened and not read.pressed:
        expect = [_read_alone(expectation, read.opened, read.page) for expectation in expect]
    right = check.model_copy(update={"steps": read.steps, "expect": expect})
    return check if read.unsure or _misplaced(right, seen) else right


def corrections(check: Check, seen: str | None) -> list[str]:
    """What ``as_on_the_page`` writes otherwise, one line for each: ``<as it was drafted> -> <as the page has it>``."""
    right = as_on_the_page(check, seen)
    both = [*zip(check.steps, right.steps, strict=True), *zip(check.expect, right.expect, strict=True)]
    return list(dict.fromkeys(f"{was.describe()} -> {now.describe()}" for was, now in both if was != now))


def with_what_was_corrected(old: Check, answered: Check, seen: str | None) -> Check:
    """``old`` as the page has it, when ``answered`` says all of that; else ``old``. Nothing else of ``answered`` is taken.

    Where a step means the one called exactly that and ``answered`` left the word out, it is there: that is only stricter.
    """
    right = as_on_the_page(old, seen)
    said = len(answered.steps) == len(right.steps) and all(
        step in (now, now.model_copy(update={"exactly": None})) for step, now in zip(answered.steps, right.steps, strict=True)
    )
    return right if said and all(now in answered.expect for was, now in zip(old.expect, right.expect, strict=True) if was != now) else old


def _read(check: Check, seen: str | None) -> _Read:
    """``check`` step by step. Nothing is known of the page for somebody signed out, or with other data than the draft was given."""
    read = _Read()
    if check.login is False or check.data is not None:
        read.steps, read.pages = [*check.steps], [""] * len(check.steps)
        return read
    opened = read.page = _told(page_after([], seen))
    for step in check.steps:
        rows = rows_in(read.page)
        item = _within(step.target)
        row = _plain_row(item, read.page, rows)
        if row is not None and item is not None and step.target is not None:
            read.items.append(item)
            if row.name == read.opened and _of_its_form(step, step.target, row, read.pressed, read.page):
                step = _at(step, step.target.model_copy(update={"within": None}), read.page)
                read.alone = read.alone or step.action != "click"
        elif read.alone and step.action in ("click", "press") and item is None:
            step = _only_in_the_form(read, step)
        read.steps.append(step)
        read.pages.append(opened)
        _go_on(read, check, step, rows, seen)
        opened = read.page if step.action == "goto" else opened
    return read


def _only_in_the_form(read: _Read, step: Step) -> Step:
    """``step``, a press after a field that is named alone, as only the form of the row can have it. ``unsure`` when another could."""
    target = step.target
    if step.action == "click" and target is not None and target.role and target.name and read.page and not _on_page(_called(target), read.page):
        return _at(step, target, read.page)
    read.unsure = read.unsure or step.action == "click" or not shuts_a_form(step)  # Escape sends nothing
    return step


def _go_on(read: _Read, check: Check, step: Step, rows: Sequence[PageRow], seen: str | None) -> None:
    """Where ``step`` leaves the check. A press that code cannot follow may have opened another page, or another view of this one."""
    if step.action == "goto":
        read.page, read.opened, read.pressed, read.alone = _told(page_after([step], seen)), "", set(), False
        return
    if step.action in _STAYS or (step.action in _CHOOSES and read.opened):
        return
    now = {row.name for row in opens_to_edit(check, step, rows)}
    if len(now) == 1:
        read.opened, read.pressed = now.pop(), set()
    elif read.opened and shuts_a_form(step):
        read.opened, read.pressed = "", set()
    elif read.opened and step.action == "click" and step.target is not None and step.target.role == "button" and not _on_page(_called(step.target), read.page):
        read.pressed = {*read.pressed, _called(step.target)}  # it came with the form
    else:
        read.page, read.opened, read.pressed = "", "", set()


def _told(page: str) -> str:
    """``page`` when all of its rows are known; else ''."""
    return page if was_read_whole(page) and not rows_left_out(page) else ""


def _at(step: Step, target: Locator, page: str) -> Step:
    """``step`` on ``target`` anywhere on the page: a button whose name a longer one of ``page`` holds is the one called exactly that."""
    held = step.action == "click" and any(
        (role := _ROLE.match(line)) is not None and role[1] == target.role and whole_words(target.name or "").search(line) for line in page.splitlines()
    )
    return step.model_copy(update={"target": target, "exactly": held or None})


def _within(target: Locator | None) -> Locator | None:
    return target.within if target is not None else None


def _plain_row(item: Locator | None, page: str, rows: Sequence[PageRow]) -> PageRow | None:
    """The one row of ``rows`` that ``item`` names, when ``page`` shows it as plain blocks and as no such item."""
    if item is None or item.role not in ITEMS or not item.name:
        return None
    found = [row for row in rows if _folded(row.name) == _folded(item.name)]
    if len(found) != 1 or (item.under and not _is_same(item.under, found[0].heading, page)):
        return None
    if any(_has_item(page, role, item.name) for role in (ITEM_ROLES if item.role == ITEM else (item.role,))):
        return None
    return found[0]


# A count in a heading, which the work changes: in brackets behind the words, or a number before or behind them.
_HEADING = re.compile(r'^\s*- heading "((?:[^"\\]|\\.)*)"')
_IN_BRACKETS = re.compile(r"\s*[(\[]\s?\d{1,3}(?:,\d{3})*\s?[)\]]$")
_NUMBER = re.compile(r"^(\d{1,3}) +|(?<=\S) +(\d{1,3})$")


def _without_count(heading: str, page: str) -> str:
    """``heading`` of a list of ``page`` without its count, as ``rows.js: headingSaying`` finds it again whatever the count is then.

    A number without brackets is one only when it is how many rows the list has: "Week 7" and "5 Main Street" are names. As it is
    when that leaves no word, or a text that another heading says too.
    """
    bare, number = _IN_BRACKETS.sub("", heading), _NUMBER.search(heading)
    if bare == heading and number is not None and int(number[1] or number[2]) == sum(row.heading == heading for row in rows_in(page)):
        bare = _NUMBER.sub("", heading, count=1)
    is_it = any(c.isalpha() for c in bare) and not bare[-1].isdigit() and len(_headings_saying(bare, page)) == 1
    return bare if is_it else heading


def _headings_saying(wanted: str, page: str) -> list[str]:
    """The headings of ``page`` that say ``wanted``, or that with a count."""
    said = [found[1].replace('\\"', '"') for line in page.splitlines() if (found := _HEADING.match(line)) is not None]
    return [one for one in said if _folded(wanted) in {_folded(text) for text in (one, _IN_BRACKETS.sub("", one), _NUMBER.sub("", one, count=1))}]


def _is_same(under: str, heading: str, page: str) -> bool:
    return _folded(under) in (_folded(heading), _folded(_without_count(heading, page)))


def _has_item(page: str, role: str, name: str) -> bool:
    """Whether an element of ``role`` has the words of ``name`` in its own line of the outline or in what stands under it."""
    wanted, lines = _words(name), page.splitlines()
    for at, line in enumerate(lines):
        found = _ROLE.match(line)
        if found is None or found[1] != role:
            continue
        said = _words(line)
        for below in lines[at + 1 :]:
            if below.strip() and _depth(below) <= _depth(line):
                break
            said |= _words(below)
        if wanted <= said:
            return True
    return False


def _of_its_form(step: Step, target: Locator, row: PageRow, pressed: set[str], page: str) -> bool:
    """Whether ``target`` is a field or a button of the open form of ``row``, and not one that the row has by itself.

    A button only where the page has none of that name outside of the form. After a press the form may be closed: then only
    what closes a form, or what was pressed in it before, as "Save" is again after a value was refused. A key keeps its place:
    Enter sends the form of the page that has a field of that name too.
    """
    if step.action == "press" or _has_already(target, row):
        return False
    called = _called(target)
    if target.role == "button":
        return bool(called) and not _on_page(called, page) and (not pressed or shuts_a_form(step) or called in pressed)
    return _is_field(target) and not pressed


def _read_alone(expectation: Expectation, opened: str, page: str) -> Expectation:
    target = expectation.target
    row = _plain_row(_within(target), page, rows_in(page))
    if expectation.kind != "value" or not expectation.equals or target is None or row is None or row.name != opened:
        return expectation
    if not _is_field(target) or held_before(_called(target), expectation.equals, page):
        return expectation
    return expectation.model_copy(update={"target": target.model_copy(update={"within": None})})


def _is_field(target: Locator) -> bool:
    return bool(target.label or target.placeholder or target.role in FIELD_ROLES)


def _has_already(target: Locator, row: PageRow) -> bool:
    called = _called(target)
    return bool(called) and any(whole_words(called).search(control) for control in row.controls)


def _on_page(called: str, page: str) -> bool:
    return f'"{called}"' in _folded(page)


def _called(target: Locator | None) -> str:
    return _folded((target.name or target.label or target.placeholder or target.text or "") if target is not None else "")


def _depth(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()
