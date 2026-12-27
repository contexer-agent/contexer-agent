"""A list item that a draft names and the page does not have: its rows are plain blocks (#501).

Seen live: a page lists two loans, each a block of paragraphs and a button. A program reads such rows
(``verification/readfacts.py``) and the draft is told of them. 14 of 15 drafted checks pressed "Edit Car loan" and then typed
into ``spinbutton "Loan amount" in listitem "Car loan"``. No app that keeps its page passes that, and the coding agent is paid first.

So code writes two things as the drafting model is told to write them, before a person reads the check:

- a field or a button of the form that a step has opened for that row is named by itself. The replay takes the one in the form
  that came last (``verification/opened.py``);
- the button that opens it has the row's name in its own: ``button "Edit Car loan"``.

Only when the page tells it: the check is on a page that was read whole, one row of exactly that name is on it, and no element
of the role that the check names holds the words of that name. And only while the form is surely the last thing that was opened:
once something was pressed in it, it may be closed, and a name alone could be another row's. What the form holds is read by its
name only where the page did not say the same before. A place that is left in is one the replay does not find: the check then
fails on an app that may be right. One that is taken out wrongly passes an app that is not.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.gone import page_after, was_read_whole
from contexer.contract.openform import FIELD_ROLES, held_before, opens_to_edit, shuts_a_form
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words
from contexer.verification.under import ITEM_ROLES

# The role an element has on its line of the outline, which YAML quotes when a name has a colon in it.
_ROLE = re.compile(r"\s*- '?(\w+)")
_WORD = re.compile(r"\w+")


def named_alone(check: Check, seen: str | None) -> Check:
    """``check`` with nothing of a form looked for inside an item that ``seen``, the pages of the draft, shows as plain blocks."""
    opened = ""  # the name of the row whose form is open
    pressed: set[str] = set()  # and what was pressed in it since
    steps: list[Step] = []
    for step in check.steps:
        page = page_after(steps, seen)
        rows = rows_in(page) if was_read_whole(page) else []
        row = _plain_row(step.target, page, rows)
        if row is not None and step.target is not None:
            if row.name == opened and _of_its_form(step, step.target, row, pressed, page):
                step = _at(step, step.target.model_copy(update={"within": None}))
            else:
                step = _with_the_row(check, step, step.target, row, rows)
        steps.append(step)
        if step.action == "goto" or shuts_a_form(step):
            opened = ""
        elif step.action in ("click", "press"):
            now = {row.name for row in opens_to_edit(check, step, rows)}
            opened, pressed = (now.pop(), set()) if len(now) == 1 else (opened, {*pressed, _called(step.target)})
    expect = [*check.expect]
    if opened and not pressed:
        page = page_after(steps, seen)
        expect = [_read_alone(expectation, opened, page) for expectation in expect]
    return check if steps == check.steps and expect == check.expect else check.model_copy(update={"steps": steps, "expect": expect})


def _at(step: Step, target: Locator) -> Step:
    return step.model_copy(update={"target": target})


def _plain_row(target: Locator | None, page: str, rows: Sequence[PageRow]) -> PageRow | None:
    """The one row of ``rows`` that ``target`` is looked for in, when ``page`` shows it as plain blocks and as no such item."""
    item = target.within if target is not None else None
    if item is None or item.role not in ITEM_ROLES or not item.name:
        return None
    found = [row for row in rows if _folded(row.name) == _folded(item.name)]
    if len(found) != 1 or (item.under and _folded(item.under) != _folded(found[0].heading)) or _has_item(page, item.role, item.name):
        return None
    return found[0]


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

    After a press the form may be closed. Then only what closes a form, or what was pressed in it before, as "Save" is again
    after a value was refused; and not where the page has something of that name outside of the form.
    """
    if not (_is_field(target) or target.role == "button") or _has_already(target, row):
        return False
    called = _called(target)
    return not pressed or (bool(called) and (shuts_a_form(step) or called in pressed) and f'"{called}"' not in _folded(page))


def _with_the_row(check: Check, step: Step, target: Locator, row: PageRow, rows: Sequence[PageRow]) -> Step:
    """``step`` with the name of ``row`` in the name of its control, when it then opens that row to be changed; else ``step``."""
    if target.role not in ("button", "link") or not target.name or _has_already(target, row):
        return step
    name = target.name if whole_words(row.name).search(target.name) else f"{target.name} {row.name}"
    named = _at(step, target.model_copy(update={"within": None, "name": name}))
    return named if {opened.name for opened in opens_to_edit(check, named, rows)} == {row.name} else step


def _read_alone(expectation: Expectation, opened: str, page: str) -> Expectation:
    target = expectation.target
    row = _plain_row(target, page, rows_in(page))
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


def _called(target: Locator | None) -> str:
    return _folded((target.name or target.label or target.placeholder or target.text or "") if target is not None else "")


def _depth(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()
