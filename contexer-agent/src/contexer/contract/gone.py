"""What a check expects to be gone: a control whose name another one on the page holds all the time (#346), and nothing else (#381).

Seen live twice: a form has "Save" and "Cancel", and the page has always had a button "Save profile and spending". Four
checks of two drafts pressed "Cancel" or "Save" and expected ``button "Save" is hidden``. Where nothing is called exactly
"Save" the longer name is used in its place (``verification/runner.py``, #298), so no app could pass. One run renamed the
other button for it. The other spent its last coding turn on it and ended as failed, with everything else proven.

The draft knows it from the page it was made from, and tells the person who approves the check. The expectation is not taken
out, and no other is put in its place: with "Archive" and "Archive all" the page looks the same, and there it is all that
catches an app that archives nothing. In a run the check is doubted when that is all that failed in it
(``crew/checkfacts.py: held_before``), and a person decides.

But the check can say which one it means: ``"exactly": true`` (``Expectation.exactly``). The model that wrote it is asked once
(``sendback.py``), and nothing but that key is taken from its answer. Not asked, and flagged, where that would let a wrong app
pass: "See plans" and "Upgrade" close their dialog also when nobody was upgraded, and "Upgrade to Pro" in the header is what
says so. So the steps have to end with "Cancel" or the like, or the check has to see something the page did not have before.

And once the page is opened again every form is closed, whatever "Cancel" does. A third of the drafts looked only then. Such a
check gets another one beside it that looks right after the press (``closed_before_a_reload``).

Nothing is said when a step of the check acts on the longer name, or the goal says it: "Delete Milk" that is still there is
what such a check is about, and a goal may take the longer one away. Nor of a count of none: "no Delete button is left"
means those of the rows too.

The second is a check that says what is gone and nothing that must still be there: a page that is empty after "Delete" passes
it as well as one that deleted the row (``only_says_gone``). It is flagged, and the model that wrote it is asked once for one
expectation more. Code adds none: what has to stay is a part of what the person approves. Steps are no proof of the page,
because what is expected is read after the last one, and that may be the one that emptied it: "Yes" after "Delete", a search, a
switch pressed again, a link to the same page.

What the model adds is taken only where code can tell that a right app still shows it (``still_there``). An expectation that a
right app may fail is worse than a weak check whose flag a person reads: so where code cannot tell, the flag stays.

And what such a check has to say, "the other row is still there", held before the steps like all that stays. ``lint.py`` flags
a text that held before, so it asks here whether the text names an item (``another_stays``).

The third says that a list is visible when nothing is left in it (``empty_lists``, #476). A right app fails that.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from contexer.contract.coverage import names_of, needs_its_target
from contexer.contract.filters import ends_filtered, is_gone
from contexer.contract.openform import free_id, shuts_a_form
from contexer.pagefacts import rows_in, was_cut
from contexer.verification.checks import Check, Expectation, Locator, Step, holds, whole_words
from contexer.verification.under import ITEM_ROLES

# A drafted check: its id, what it is said to prove, and the check (``sendback.py: Drafted``).
_Drafted = tuple[str, str, Check]

HOLDS_ITS_NAME = (
    "and where nothing is called exactly the shorter name the longer one is used in its place, so this cannot hold while that is on the "
    "page. To say that a form is closed, expect one of the form's fields to be gone"
)
ONLY_GONE = (
    "which is not looked at. The one called exactly that goes with its form whatever the app did, and nothing in it says that pressing "
    "it did anything: expect what the page then shows"
)
ONLY_SAYS_GONE = (
    "everything it expects holds on an empty page too: it says what is gone, and not what must still be there, such as another row or the "
    "heading of the list"
)
EMPTY_LIST = (
    "on the page the draft read this list has nothing in it, and these steps leave nothing in it. An empty list takes no space, so it is "
    "not visible, and a right app fails this unless the list has a height of its own"
)
_NAMED = re.compile(r'^\s*- (\w+) "((?:[^"\\]|\\.)*)"', re.MULTILINE)
# A line of a page's outline: how deep it lies, its role, its name, and what it says after a colon.
_LINE = re.compile(r"""^(?P<pad>\s*)- '?(?P<role>\w+)(?: "(?P<name>(?:[^"\\]|\\.)*)")?(?: \[[^\]]*\])*'?(?::(?: (?P<says>.*))?)?$""")
# The lines inside an item that say what it is called: what a button in it is called is no name of the item.
_SAYS_THE_ITEM = ("text", "paragraph", "heading", "link", "cell", "strong")
# What is pressed or filled: whether its name is seen beside the item's, or is a label of an icon, an outline does not say.
_CONTROLS = frozenset({"button", "checkbox", "combobox", "menuitem", "option", "radio", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox"})
_QUOTED = re.compile(r"""["'`“‘]([^"'`“”‘’]{2,80})["'`”’]""")
_SAYS_EMPTY = re.compile(r"\b(?:no|nothing|none|empty)\b", re.IGNORECASE)
_TICKED = ("checkbox", "switch", "radio")
# What an outline may have between a heading and the items of its list: what holds them, what filters them, and how many there are.
_HOLDS_ITEMS = ("list", "table", "rowgroup", "feed", "generic")
_LISTS = ("list", "table", "feed")
_FILTERS = ("checkbox", "switch", "textbox", "searchbox", "combobox")
_COUNTS = re.compile(r"(?!.*\b(?:no|none|nothing|not|empty|yet)\b)[1-9][\d,.]* .*[.!?]$")
# What is seen wherever it is, whatever else is on the page. A list, a table or a region only holds others: empty it takes no
# space, and what takes no space is not visible. An option is not visible while its list is closed.
_SHOWS_ITSELF = (
    *("heading", "button", "link", "tab", "cell", "columnheader", "rowheader"),
    *("textbox", "searchbox", "combobox", "spinbutton", "slider", "checkbox", "radio", "switch"),
)
# How each page that a draft read is introduced (gate/grounding.py, gate/session.py): its address, and the one that led to it.
_PAGE_AT = re.compile(
    r"^(?:Page address: (\S+) \(where the app (?:sent the browser when it opened (\S+);)?.*"
    r"|The page at (\S+?)(?:, .*)?:|The app answered (\S+) with the page at (\S+?)(?:, .*)?:)$",
    re.MULTILINE,
)
_STILL_LOADING = "was still loading when it was read"


def held_all_the_time(check: Check, seen: str | None, goal: str) -> list[tuple[Expectation, str]]:
    """The expectations of ``check`` that a control is gone whose name a longer one on the page holds, each with its flag."""
    found: list[tuple[Expectation, str]] = []
    page = [(role, " ".join(name.replace('\\"', '"').split())) for role, name in _NAMED.findall(seen or "")]
    acted = [_folded(step.target.name) for step in check.steps if step.target is not None and step.target.name]
    for expectation in check.expect if page else ():
        target = expectation.target
        if expectation.kind != "hidden" or target is None or not (target.role and target.name) or target.within or expectation.within:
            continue
        short, wanted = _folded(target.name), whole_words(target.name)
        for role, name in page:
            if role != target.role or _folded(name) == short or not wanted.search(name):
                continue
            if _folded(name) in _folded(goal) or any(said != short and whole_words(said).search(name) for said in acted):
                continue
            if not expectation.exactly:
                found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {HOLDS_ITS_NAME}'))
            elif not may_say_exactly(check, seen):
                found.append((expectation, f'"{expectation.describe()}": the page has {role} "{name}", {ONLY_GONE}'))
            break
    return found


def may_say_exactly(check: Check, seen: str | None) -> bool:
    """Whether ``check`` proves something when only the one called exactly that has to be gone.

    It does when its last step closes the form without saving: then that it is closed is all there is to see. Else it has
    to see a text or a value that the page did not have before. A control does not count: "Edit" is there either way.
    """
    acting = [step for step in check.steps if step.action not in ("goto", "wait")]
    if acting and shuts_a_form(acting[-1]):
        return True
    page = _folded((seen or "").replace('\\"', '"'))
    for expectation in check.expect:
        target = expectation.target
        if expectation.kind in ("hidden", "no_errors") or expectation.max == 0:
            continue
        shown = target.text if target is not None else None
        if any(_folded(said) not in page for said in (shown, expectation.equals, expectation.contains) if said):
            return True
    return False


def closed_before_a_reload(drafts: Sequence[_Drafted], goal: str = "", seen: str | None = None) -> list[list[_Drafted]]:
    """Each of ``drafts``, and beside one that opens the page again after it closed a form a check that does not.

    Only for what is expected to be gone as the one called exactly that. The draft itself stays as it is. Nothing is added
    when a check of ``drafts`` looks there already. What the draft says is still there is said in the added check too, where
    the draft opens the same page again and code can tell that a right app shows it before that (``still_there``).
    """
    found = [[draft] for draft in drafts]
    taken = {check_id for check_id, _d, _c in drafts}
    for at, (check_id, description, check) in enumerate(drafts):
        gone = [expectation for expectation in check.expect if expectation.exactly]
        pressed = max((n for n, step in enumerate(check.steps) if shuts_a_form(step)), default=None)
        if not gone or pressed is None or "goto" not in {step.action for step in check.steps[pressed + 1 :]}:
            continue
        steps = check.steps[: pressed + 1]
        if any(other.steps == steps and all(e in other.expect for e in gone) for _i, _d, other in drafts):
            continue
        name = free_id(f"{check_id}-closed", taken)
        taken.add(name)
        said = f"{description.strip().rstrip('.')}: right after {steps[-1].describe()}, before the page is opened again."
        early = check.model_copy(update={"steps": steps, "expect": [*gone, *(e for e in check.expect if e.kind == "no_errors")]})
        here = page_at_the_end(early, seen)
        stays = [e for e in check.expect if _opens_the_same_page(check.steps, pressed) and still_there(early, e, goal, here)]
        found[at].append((name, said, early.model_copy(update={"expect": [*gone, *stays, *early.expect[len(gone) :]]})))
    return found


def _opens_the_same_page(steps: Sequence[Step], pressed: int) -> bool:
    """Whether all that ``steps`` do after the one at ``pressed`` is to open the page again that they were on. A link may lead anywhere."""
    opened = [_path(step.value) for step in steps[:pressed] if step.action == "goto"]
    if any(step.target is not None and step.target.role == "link" for step in steps[:pressed]):
        return False
    here = opened[-1] if opened else "/"  # where a check starts
    return all(step.action == "wait" or (step.action == "goto" and _path(step.value) == here) for step in steps[pressed + 1 :])


def only_says_gone(check: Check) -> bool:
    """Whether ``check`` expects something to be gone, and an empty page passes all else that it expects (#381)."""
    reads = [expectation for expectation in check.expect if expectation.kind != "no_errors"]
    return any(is_gone(expectation) for expectation in reads) and all(_holds_on_an_empty_page(expectation) for expectation in reads)


def _holds_on_an_empty_page(expectation: Expectation) -> bool:
    """Whether ``expectation`` holds where the app shows nothing. False when that is not known: an address, a title, a style."""
    target = expectation.target
    if target is None or expectation.kind == "css":
        return False
    if _is_any_page(target) and expectation.kind in ("visible", "count"):
        return True
    if expectation.within is not None or (target.within is not None and target.within.under):
        return False  # it fails where the item it looks in is not there (verification/runner.py)
    return not needs_its_target(expectation)


def _is_any_page(target: Locator) -> bool:
    """Whether ``target`` is the page itself, which an error page has too."""
    return target.role == "document" or (target.css or "").strip().lower() in ("body", "html", ":root", "*")


def another_stays(check: Check, expectation: Expectation, seen: str | None) -> bool:
    """Whether the text ``expectation`` looks for is the name of an item, in a ``check`` that expects something else to be gone.

    An item is a row of the page, also one that the steps act on: "Car loan" is still there after "Mark Car loan paid" took
    its badge away. Or it is what the check typed into the field in which it typed the thing that is gone. That it held before
    the steps is then the point: an app that takes away too much fails it. A tag or a status typed into another field is a
    mark, and what holds it may be the button that was pressed.
    """
    said = _folded(expectation.target.text if expectation.target is not None else "")
    gone = _names_gone(check)
    if not said or not gone or any(said in _folded(name) for name in gone):
        return False
    return said in {_folded(name) for name in [*_typed_beside(check), *(row.name for row in rows_in(seen or ""))]}


def empty_lists(check: Check, goal: str, seen: str | None) -> list[tuple[Expectation, str]]:
    """Each list that ``check`` expects to be visible though it is empty then, with its flag (#476).

    Only where code can tell. The page the draft read has the list with nothing in it. All that the steps type is expected to be
    gone, or no item at all is left, or they do nothing but open the page. Not when the goal has a word such as "no", "nothing"
    or "empty", nor when the check expects a text or an item that the page did not have: what is said then may stand in the list.
    """
    page = page_at_the_end(check, seen)
    if not was_read_whole(page) or check.data is not None or check.login is False or _SAYS_EMPTY.search(goal):
        return []
    named = [(e, e.target) for e in check.expect if e.target is not None and e.target.within is None and e.within is None]
    items = [(e, target) for e, target in named if target.text or target.role in ITEM_ROLES]
    gone = [target for e, target in items if is_gone(e)]
    typed = [step.value or "" for step in check.steps if step.action == "fill" and (step.value or "").strip()]
    is_empty = any(target.role and not target.name for target in gone) or (
        all(any(holds(target, value) for target in gone) for value in typed) if typed else not _acting(check)
    )
    if not is_empty or any(needs_its_target(e) and not _has(page, "", target.text or target.name or "an item") for e, target in items):
        return []
    lists = [(e, target) for e, target in named if e.kind == "visible" and target.role == "list"]
    return [(e, f'"{e.describe()}": {EMPTY_LIST}') for e, target in lists if _stands_empty(page, target)]


def _stands_empty(page: str, target: Locator) -> bool:
    """Whether ``page`` has the list that ``target`` finds, and nothing in it."""
    lines, found = page.split("\n"), False
    for text, after in zip(lines, [*lines[1:], ""], strict=True):
        line = _LINE.match(text)
        if line is None or line["role"] != target.role or (target.name and not holds(target, line["name"] or "")):
            continue
        if line["says"] is not None or len(after) - len(after.lstrip()) > len(line["pad"]):
            return False
        found = True
    return found


def page_at_the_end(check: Check, seen: str | None) -> str:
    """The page of ``seen`` on which the steps of ``check`` end. Empty when code cannot tell."""
    return page_after(check.steps, seen)


def page_after(steps: Sequence[Step], seen: str | None) -> str:
    """The page of ``seen`` a check is on after ``steps``. Empty when code cannot tell: a link may lead anywhere."""
    at = "/"
    for step in steps:
        if step.action == "goto":
            at = _path(step.value)
        elif step.target is not None and step.target.role == "link":
            at = ""
    text = seen or ""
    heads = list(_PAGE_AT.finditer(text))
    pages = {"/": text[: heads[0].start()] if heads else text}
    for n, head in enumerate(heads):
        page = text[head.start() : heads[n + 1].start() if n + 1 < len(heads) else len(text)]
        pages.update({_path(address): page for address in head.groups() if address})
    return pages.get(at, "")


def _path(address: str | None) -> str:
    return re.sub(r"^\w+://[^/?#]*", "", (address or "").strip()).rstrip("/") or "/"


def still_there(check: Check, expectation: Expectation, goal: str, seen: str | None) -> bool:
    """Whether ``expectation`` says that something stays which a right app still shows after the steps of ``check``.

    ``seen`` is the page on which they end, as the draft read it (``page_at_the_end``). No, wherever code cannot tell. It says
    that one element is there, by its role and its whole name, and nothing more of it. The page has that very element, or the
    goal quotes the name where the page is not known. It is no list or region, which only holds others. It does not go with
    what goes, and an item has to be left when another one is taken away (``_is_left``).

    Two are found by their text: another item that the check typed, and the message of a list that ends empty.
    """
    target = expectation.target
    one = expectation.kind == "visible" or (expectation.kind == "count" and expectation.min == 1 and expectation.max is None)
    if target is None or not one or target.within is not None or expectation.within is not None or check.login is False:
        return False
    name = " ".join(((target.name if target.role else target.text) or "").split())
    if not name or (target.role and target.role not in (*_SHOWS_ITSELF, *ITEM_ROLES)):
        return False
    if _SAYS_EMPTY.search(name):
        return _ends_empty(check, target.role or "", name, goal, seen)
    if _folded(name) in {_folded(said) for said in _typed_beside(check)}:
        return (not target.role or target.role in _roles_of_what_was_typed(check)) and _is_left(check, name, goal, seen, typed=True)
    if not target.role:
        return False
    on_page = _has(seen, target.role, name)
    if not on_page and (was_read_whole(seen) or _folded(name) not in {_folded(said) for said in _QUOTED.findall(goal)}):
        return False
    for other in (e.target for e in check.expect if is_gone(e)):
        if other is None or not (holds(other, name) or any(whole_words(said).search(name) for said in (other.label, other.placeholder) if said)):
            continue
        if not on_page or _was_there(other, check, seen) is not False:
            return False  # "Delete Milk" goes with "Milk". The button "New task" stays when the dialog "New task" is closed
    pressed = [step for step in _acting(check) if step.target is not None and _same(step.target, target)]
    if any(step is _acting(check)[-1] or (step.target is not None and step.target.within is not None) for step in pressed):
        return False  # it goes with the item it is in, or is called something else now: "Show less"
    item = name if target.role in ITEM_ROLES else next((row.name for row in rows_in(seen or "") if whole_words(row.name).search(name)), "")
    if item:
        return check.data is None and _is_left(check, item, goal, seen, typed=False)
    return re.search(r"\d", name) is None  # "Tasks (3)" counts the items


def _is_left(check: Check, name: str, goal: str, seen: str | None, *, typed: bool) -> bool:
    """Whether the item ``name`` is still listed when what ``check`` expects to be gone is. ``typed``: the check made it.

    Yes when something was done to it and not to the other one: it has what a filter keeps. Else what took the other one away
    has to be plain, and this one was not pressed and not ticked like it. A filter or a search may hide both.
    """
    mine, its = _done_to(check, [name]), _done_to(check, _names_gone(check))
    was_there = [_was_there(e.target, check, seen) for e in check.expect if is_gone(e)]
    if mine and not its and all(was_there):
        return True
    last = next(iter(reversed([step for step in _acting(check) if (step.action, _folded(step.value)) != ("press", "enter")])), None)
    if last is None or ends_filtered(check, goal) or (last.action in ("fill", "select") and not whole_words(name).search(last.value or "")):
        return False
    is_plain = bool(its) or all(there is False for there in was_there) or (not typed and shuts_a_form(last))
    return is_plain and "press" not in mine and not mine & its


def _ends_empty(check: Check, role: str, message: str, goal: str, seen: str | None) -> bool:
    """Whether ``message`` is what the page or the goal says of an empty list, and the list is empty after the steps of ``check``.

    The check made the one item there is and took it away again. The page had the message when it was read, or it had no item
    then and the goal quotes this message and no other one. With a ``role`` only where the page has it by that role.
    """
    gone = [e for e in check.expect if is_gone(e) and e.target is not None]
    names = _names_gone(check)
    if not was_read_whole(seen) or check.data is not None or any(e.target is not None and e.target.within for e in gone) or _typed_beside(check):
        return False
    if not _done_to(check, names) or not any(_typed_as(names, step) for step in check.steps) or not _is_left(check, message, goal, seen, typed=True):
        return False
    if role or _has(seen, "", message):
        return _has(seen, role, message)
    quoted = {_folded(said) for said in _QUOTED.findall(goal) if _SAYS_EMPTY.search(said)}
    lines = [found for line in (seen or "").split("\n") if (found := _LINE.match(line))]
    return quoted == {_folded(message)} and not rows_in(seen or "") and not any(line["role"] in ITEM_ROLES for line in lines)


def _names_gone(check: Check) -> list[str]:
    return [name for e in check.expect if is_gone(e) for part in (e.target, e.within) for name in names_of(part)]


def _typed_as(names: Sequence[str], step: Step) -> bool:
    """Whether ``step`` types one of ``names``, or what one of them is made of: "Delete q7 milk" of "q7 milk"."""
    said = " ".join((step.value or "").split())
    return step.action == "fill" and bool(said) and any(whole_words(said).search(name) or whole_words(name).search(said) for name in names)


def _typed_beside(check: Check) -> list[str]:
    """What ``check`` typed into the field in which it typed what is gone: other items of the same list. A number is shown otherwise."""
    names = _names_gone(check)
    fields = [_field(step.target) for step in check.steps if _typed_as(names, step)]
    typed = [step for step in check.steps if step.action == "fill" and step.value and _field(step.target) in fields and not _typed_as(names, step)]
    return [step.value or "" for step in typed if re.search(r"[^\W\d_]", step.value or "")]


def _field(target: Locator | None) -> object:
    """A field by its name: ``label "New task"`` and ``textbox "New task"`` are one."""
    return [_folded(name) for name in names_of(target)] or target


def _roles_of_what_was_typed(check: Check) -> set[str]:
    """The roles by which ``check`` finds what it typed: how the app writes such an item, as the draft has it."""
    found = [part for step in check.steps if step.target is not None for part in (step.target, step.target.within)]
    found += [e.target for e in check.expect if is_gone(e)]
    typed = {_folded(step.value) for step in check.steps if step.action == "fill"}
    return {part.role for part in found if part is not None and part.role and _folded(part.name) in typed}


def _acting(check: Check) -> list[Step]:
    return [step for step in check.steps if step.action not in ("goto", "wait", "accept_dialog", "dismiss_dialog")]


def _done_to(check: Check, names: Sequence[str]) -> set[str]:
    """What the steps do to the item called one of ``names``, to it or inside it: "tick", "press", or both."""
    done: set[str] = set()
    for step in _acting(check):
        if step.target is not None and any(whole_words(name).search(said) for name in names for said in names_of(step.target)):
            done.add("tick" if step.action in ("check", "uncheck") or step.target.role in _TICKED else "press")
    return done


def was_read_whole(seen: str | None) -> bool:
    """Whether the whole page was read, so that what is not in ``seen`` was not on it."""
    return bool((seen or "").strip()) and not was_cut(seen or "") and _STILL_LOADING not in (seen or "")


class Said(NamedTuple):
    """What an element says in the outline of a page: its own name, the lines in it, and whether it has a control or a field in it."""

    name: str
    lines: list[str]
    has_control: bool


def outline(page: str, role: str) -> list[Said]:
    """Each element of ``role`` in the outline ``page``. What stands in one that is inside another belongs to the inner one."""
    found: list[tuple[int, int]] = []
    said: list[Said] = []
    for text in page.split("\n"):
        line = _LINE.match(text)
        if line is None:
            continue
        depth = len(line["pad"])
        while found and found[-1][0] >= depth:
            found.pop()
        name, says = ((part or "").replace('\\"', '"').strip("\"'") for part in (line["name"], line["says"]))
        if line["role"] == role:
            said.append(Said(name, [says] if says else [], False))
            found.append((depth, len(said) - 1))
        elif found and line["role"] in _CONTROLS:
            said[found[-1][1]] = said[found[-1][1]]._replace(has_control=True)
        elif found:
            said[found[-1][1]].lines.extend(part for part in (name, says) if part)
    return said


def under_heading(page: str, heading: str) -> str:
    """The list the outline ``page`` has under ``heading``, up to the first line that is in none of its items. '' when not exactly
    one heading says it, when another stands right beside it (two titles, and then their two lists), and when something stands
    before the list that may be the title of another.

    Never more than the replay finds there (``verification/under.py``), and fewer where an outline does not tell.
    """
    lines = [(text, line, len(line["pad"]) if line is not None else -1) for text in page.split("\n") for line in [_LINE.match(text)]]
    called = [n for n, (_text, line, _depth) in enumerate(lines) if line is not None and line["role"] == "heading" and _folded(_name_of(line)) == _folded(heading)]
    if len(called) != 1:
        return ""
    [start] = called
    title, _line, depth = lines[start]
    above = next(((text, its) for text, its, _depth in reversed(lines[:start]) if its is not None and not _let_pass(its)), None)
    if above is not None and above[1]["role"] == "heading" and _level(above[0]) == _level(title):
        return ""
    found, inside, fields = list[str](), -1, set[str]()
    for text, line, at in lines[start + 1 :]:
        if line is None or (0 <= inside < at):
            found.append(text)
            continue
        inside, role, said = -1, line["role"], _folded(line["says"] or "")
        if at < depth or not (
            role in ITEM_ROLES
            or (role in _HOLDS_ITEMS and not line["name"] and not (found and role in _LISTS))
            or (not found and role in _FILTERS)
            or (not found and (_let_pass(line) or (role == "text" and said in fields)))
        ):
            break
        if role in ITEM_ROLES:
            found.append(text)
            inside = at
        elif role in _FILTERS:
            fields.add(_folded(_name_of(line)))
    return "\n".join(found)


def _let_pass(line: re.Match[str]) -> bool:
    """Whether the line says how many there are, and is no title."""
    return line["role"] == "paragraph" and bool(_COUNTS.match(_folded(line["says"] or "")))


def _name_of(line: re.Match[str]) -> str:
    return (line["name"] or "").replace('\\"', '"')


def _level(text: str) -> str:
    return "".join(re.findall(r"\[level=\d+\]", text)[:1])


def _has(seen: str | None, role: str, name: str) -> bool:
    """Whether the page has an element of that very role and that very name: ``heading "Tasks"``, ``listitem: Buy milk``.

    An item is called too what a line inside it says. With no ``role``: whether any line says it.
    """
    wanted, inside = _folded(name), -1
    for line in (seen or "").split("\n"):
        found = _LINE.match(line)
        if found is None:
            continue
        depth, its = len(found["pad"]), found["role"]
        inside = -1 if depth <= inside else inside
        said = found["name"].replace('\\"', '"') if found["name"] is not None else (found["says"] or "").strip("\"'")
        if _folded(said) == wanted and (not role or its == role or (inside >= 0 and its in _SAYS_THE_ITEM)):
            return True
        if inside < 0 and its == role and role in ITEM_ROLES:
            inside = depth
    return False


def _was_there(target: Locator | None, check: Check, seen: str | None) -> bool | None:
    """Whether what ``target`` finds was there before the steps, or was typed by them. False: the check opened it. None: not known."""
    name = (target.name if target.role else target.text or target.label or target.placeholder) if target is not None else None
    if target is None or not name:
        return None
    if any(_typed_as([name], step) for step in check.steps):
        return True
    exactly = any(e.exactly for e in check.expect if e.target == target)
    for line in (seen or "").split("\n"):
        found = _LINE.match(line)
        if target.role and target.role not in ITEM_ROLES and (found is None or found["role"] != target.role):
            continue
        said = line.replace('\\"', '"')
        if whole_words(name).search(said) and not (exactly and found is not None and _folded((found["name"] or "").replace('\\"', '"')) != _folded(name)):
            return True
    return False if was_read_whole(seen) else None


def _same(one: Locator, other: Locator) -> bool:
    return bool(one.role) and one.role == other.role and _folded(one.name) == _folded(other.name)


def _folded(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()
