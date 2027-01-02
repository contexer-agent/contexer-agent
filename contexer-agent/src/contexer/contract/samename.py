"""An item a check acts in, and the page the draft was made from has several of that name (#604).

Seen live: the entries of earlier runs were still in a list, one of them nine times. All eleven drafted checks pressed a button in
one of these, and "within" has to name one, so none could run, whatever was built. Nothing was said at the approval, and a second
coding turn was paid for: the agent wrote rows with these names into the file the project's reset loads.

It is flagged, and goes back to the drafting model once: the check has to add an item of its own first. In a run such a check is in
doubt (``graph/untouched_rows.py``), because the items were there before the change.

Said only of what surely looks at the page of the draft: until a step presses something outside of such an item, the list is the one
that was read. An item called exactly that is taken before one that only holds the name, as in the replay (``runner.py: _scopes``).
Of an item named ``under`` a heading, those under it count (#611). Nothing is said where the goal is about what is there twice: then
the change is what leaves one. An outline does not say all that the replay sees, so the count is the least there surely are (``_of_that_name``).

When the name is in two lists with a heading each (``in_two_lists``, #577), what is asked is another thing: which list the check means. The
replay refuses such a check, or takes the one item of the two that it can see (#400), also where the other reads "08:00 Atorvastatin 20
mg". The markup alone does not say which is meant, so nothing is written by code. Said only where ``under`` would settle it, and not of an
item that says the name and more words: "Buy milk" is not "Buy milk and eggs".
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from itertools import product, takewhile

from contexer.contract.gone import Said, outline, page_after, under_heading
from contexer.contract.itself import says_gone_instead
from contexer.verification.checks import Check, Locator, Step, whole_words
from contexer.verification.under import ITEM, ITEM_ROLES, ITEMS

SEVERAL = "items of that name are on the page the draft read, and a step has to be told which one, so this cannot run as long as they are there"
ADD_ONE = (
    "The page has that item several times. Let the check add one of its own first, with the form or the button the page has for that, "
    'under a name no other item has (one that begins with a tag such as "q7k3v"), and act in that one, in every step and expectation '
    "that names the old one. Everything the check expects stays"
)
TWO_LISTS = "so it may act on or read the one in the other list"
SAY_WHICH_LIST = (
    'Say which list is meant: add "under", with the heading of that list as it is quoted above, to the "within" of this item in every step and '
    'expectation that looks inside it, as in {"within": {"role": "listitem", "name": "<the item>", "under": "<the heading>"}}, and change nothing else'
)
_HEADING = re.compile(r'^\s*- heading "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_BESIDE = re.compile(r"(?:[\W\d_]|\b[ap]\.?m\b)*", re.IGNORECASE)  # a time, a number or a mark that stands beside a name

# A goal about what is there more than once: "The list shows each entry twice", "Show every entry once".
_ABOUT_TWO = re.compile(r"\b(?:twice|duplicat\w*|(?:only|just|exactly) once|once\s*(?=[.,;!]|$)|more than once|several times|repeated)", re.IGNORECASE | re.MULTILINE)
_MAX_ITEMS = 4  # how many items of a check are compared by name: every way to call them is tried


def items_there_several_times(check: Check, seen: str | None, goal: str = "") -> dict[str, int]:
    """Each item ``check`` looks inside, as a failed replay names it -> how many of that name the page in ``seen`` has, when several."""
    if check.login is False or check.data is not None or not (seen or "").strip() or _ABOUT_TWO.search(goal):
        return {}
    found: dict[str, int] = {}
    for item, page in _looked_in(check, seen):
        if not (item.name or "").strip():
            continue
        if (n := _of_that_name(under_heading(page, item.under) if item.under else page, item.role or "", item.name or "")) > 1:
            found[item.alone()] = n
    return found


def several_flags(check: Check, seen: str | None, goal: str = "") -> list[str]:
    """A flag for each such item, but for one that only has to say which list it is in."""
    lists = in_two_lists(check, seen, goal)
    return [f"{item}: {n} {SEVERAL}" for item, n in items_there_several_times(check, seen, goal).items() if item not in lists]


def in_two_lists(check: Check, seen: str | None, goal: str = "") -> dict[str, list[str]]:
    """Each item ``check`` looks inside without saying in which list, when the page in ``seen`` has one of that name in several -> their headings."""
    if check.login is False or check.data is not None or not (seen or "").strip() or _ABOUT_TWO.search(goal):
        return {}
    typed = {_plain(step.value) for step in check.steps if step.action == "fill"}
    found: dict[str, list[str]] = {}
    for item, page in _looked_in(check, seen, counted=True):
        if item.under or item.role not in ITEM_ROLES or not _plain(item.name) or _plain(item.name) in typed:
            continue
        headings = list(dict.fromkeys(said.replace('\\"', '"') for said in _HEADING.findall(page)))
        there = {heading: sum(_is_called(one, item.name or "") for one in outline(under_heading(page, heading), item.role)) for heading in headings}
        named = [heading for heading, n in there.items() if n]
        if len(named) > 1 and all(there[heading] == 1 for heading in named):
            found[item.alone()] = named
    return found


def two_lists_flags(check: Check, seen: str | None, goal: str = "") -> list[str]:
    """A flag for each such item, with the headings."""
    return [
        f"{item} is on the page under {' and under '.join(json.dumps(one, ensure_ascii=False) for one in headings)}, and this check does not say which is meant, {TWO_LISTS}"
        for item, headings in in_two_lists(check, seen, goal).items()
    ]


def with_its_list(old: Check, answered: Check, seen: str | None, goal: str = "") -> Check:
    """``old`` with each such item ``under`` the heading that ``answered`` puts it under where it looks for the same in it; else ``old``.

    Nothing else of ``answered`` is taken here, and what else it changes does not matter: another line may ask for that. All or nothing:
    a step or an expectation that it leaves out, or puts under two headings, keeps the check as it was. Only what reads back a field that
    the check filled may be left out, as another line asks for that (``itself.py``): it is under the heading of that field.
    """
    lists = in_two_lists(old, seen, goal)
    if not lists:
        return old
    untold = False

    def place(target: Locator | None, within: Locator | None, said: Sequence[tuple[Locator | None, Locator | None]]) -> Locator | None:
        nonlocal untold
        if within is None or within.alone() not in lists:
            return within
        here = [one for heading in lists[within.alone()] if (_alone(target), one := within.model_copy(update={"under": heading})) in said]
        untold = untold or len(here) != 1
        return here[0] if len(here) == 1 else within

    def inside(target: Locator | None, said: Sequence[tuple[Locator | None, Locator | None]]) -> Locator | None:
        return target.model_copy(update={"within": place(target, target.within, said)}) if target is not None and target.within is not None else target

    acted = [[(_alone(step.target), step.target.within if step.target is not None else None)] for step in answered.steps]
    if len(acted) != len(old.steps):  # a step more or less: then wherever it does the same
        acted = [[pair for [pair], now in zip(acted, answered.steps, strict=True) if now.action == step.action] for step in old.steps]
    read = [(_alone(t), e.within or t.within) for e in answered.expect for t in (e.target, e.before) if t is not None]
    told = [target for target, _within in read]
    filled = [(_alone(step.target), step.target.within) for step in answered.steps if step.action in ("fill", "select") and step.target is not None]
    read += [pair for pair in filled if pair[0] not in told]
    steps = [step.model_copy(update={"target": inside(step.target, said)}) for step, said in zip(old.steps, acted, strict=True)]
    expect = [e.model_copy(update={"target": inside(e.target, read), "before": inside(e.before, read), "within": place(e.target, e.within, read)}) for e in old.expect]
    return old if untold else old.model_copy(update={"steps": steps, "expect": expect})


def _alone(target: Locator | None) -> Locator | None:
    return target.model_copy(update={"within": None}) if target is not None else None


def _is_called(item: Said, name: str) -> bool:
    """Whether ``item`` is called ``name``: by its own name, or by the first of its lines that has words, with nothing but a time, a number or a mark beside it."""
    first = next((line for line in item.lines if _BESIDE.fullmatch(line) is None), "")
    for said in (item.name, first):
        found = whole_words(name).search(said)
        if found is not None and re.search(r"(?:^|[\s(])$", said[: found.start()]) and re.match(r"$|[\s,:;)]", said[found.end() :]):
            if _BESIDE.fullmatch(said[: found.start()]) and _BESIDE.fullmatch(said[found.end() :]):
                return True
    return False


def acts_in_its_own(old: Check, new: Check, seen: str | None) -> bool:
    """Whether ``new`` is ``old`` with every such item of it called what ``new`` typed before: steps that add one, and then the same
    steps and expectations. True for an ``old`` that has none. Anything else could act in another old item, or read less."""
    crowded = items_there_several_times(old, seen)
    if not crowded:
        return True
    names = _item_names(old)[:_MAX_ITEMS]
    must = {item.name for item, _page in _looked_in(old, seen) if item.alone() in crowded}
    acting = [step for step in old.steps if step.action not in ("goto", "wait")]
    then = old.steps[old.steps.index(acting[0]) :] if acting else []
    added = new.steps[: len(new.steps) - len(then)]
    typed = _added_by(added)
    if not typed or (old.login, old.data) != (new.login, new.data):
        return False
    said = [text for e in old.expect for t in (e.target, e.before) if t is not None and (text := _plain(t.text or t.name))]
    own = [
        name for name in _item_names(new)
        if any(whole_words(value).search(name) for value in typed)
        and not _on_the_page(name, seen or "")
        and not any(text in _plain(name) and not any(text in _plain(one) for one in names) for text in said)  # it would hold by its name
    ][:_MAX_ITEMS]  # fmt: skip
    for called in product(*([*own] if name in must else [name, *own] for name in names)):
        if len({*called}) < len(called):
            continue
        renamed = dict(zip(names, called, strict=True))
        steps = [step.model_copy(update={"target": _renamed(step.target, renamed)}) for step in then]
        expect = [e.model_copy(update={k: _renamed(getattr(e, k), renamed) for k in ("target", "before", "within")}) for e in old.expect]
        its = old.model_copy(update={"expect": expect})
        if new.steps[len(added) :] == steps and all(e in new.expect or says_gone_instead(e, its, new) for e in expect):
            return True
    return False


def _added_by(steps: Sequence[Step]) -> list[str]:
    """What ``steps`` type and then send, with a press outside of any item."""
    sent = [at for at, step in enumerate(steps) if step.action == "press" or (step.action == "click" and step.target and not step.target.within)]
    return [_plain(step.value) for at, step in enumerate(steps) if step.action == "fill" and _plain(step.value) and sent and at < sent[-1]]


def _on_the_page(name: str, page: str) -> bool:
    """Whether any line of ``page`` says ``name``."""
    words = whole_words(name)
    return any(words.search(line) for line in page.split("\n"))


def _plain(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def _item_names(check: Check) -> list[str]:
    """What ``check`` calls the items of lists it names, each once."""
    targets = [step.target for step in check.steps] + [t for e in check.expect for t in (e.target, e.before, e.within)]
    targets += [t.within for t in targets if t is not None]
    return list(dict.fromkeys(t.name for t in targets if t is not None and t.role in ITEMS and t.name))


def _renamed(target: Locator | None, names: dict[str, str]) -> Locator | None:
    if target is None:
        return None
    name = names.get(target.name or "", target.name) if target.role in ITEMS else target.name
    text = names.get(target.text or "", target.text)  # the item, called by its text
    return target.model_copy(update={"name": name, "text": text, "within": _renamed(target.within, names)})


def _looked_in(check: Check, seen: str | None, *, counted: bool = False) -> Iterator[tuple[Locator, str]]:
    """Each list item a step or an expectation looks inside while the page is the one that was read, and that page.

    After one press outside of an item, still the items whose name the check typed: adding one more leaves those of that name.
    ``counted``: those a count is taken in too."""
    for at, step in enumerate(check.steps):
        item = step.target.within if step.target is not None else None
        of_a_list = item is not None and item.role in ITEMS
        if of_a_list and item is not None:
            yield item, page_after(check.steps[:at], seen)
        elif step.action not in ("goto", "wait", "hover"):  # a filter, a tab or a search: the list may be another one now
            rest = [one for one in check.steps[at:] if one.action not in ("goto", "wait", "hover")]
            typed = [_plain(one.value) for one in takewhile(lambda one: one.action == "fill", rest)]
            sent, then = rest[len(typed) : len(typed) + 1], rest[len(typed) + 1 : len(typed) + 2]
            item = then[0].target.within if then and then[0].target is not None else None
            if sent and sent[0].action in ("click", "press") and item is not None and item.role in ITEMS and _plain(item.name) in typed:
                yield item, page_after(check.steps[:at], seen)
            return
    page = page_after(check.steps, seen)
    for expectation in check.expect:
        for target in (expectation.target, expectation.before):
            if target is not None and target.within is not None and target.within.role in ITEMS:
                yield target.within, page
        if counted and expectation.within is not None and expectation.within.role in ITEMS:
            yield expectation.within, page


def _of_that_name(page: str, role: str, name: str) -> int:
    """How many items of ``role`` the replay surely finds by ``name``, in the order it looks: those called exactly that; else those
    whose name or text holds it as whole words; else those with a line of their own that says it, at the same place in each.

    The page's text has no space between two lines ("coldMark as resolved"), and the replay reads it so. An item with a control is
    not taken for one without: of the two only one may be called exactly that.
    """
    if role == ITEM:  # a list item that holds an article of that name is one item, so they are not added up
        return max(_of_that_name(page, one, name) for one in ITEM_ROLES)
    wanted, holds = _plain(name), whole_words(name)
    items = outline(page, role)
    exact = sum(_plain(item.name) == wanted or (not item.has_control and _plain("".join(item.lines)) == wanted) for item in items)
    beside_a_control = sum(_plain("".join(item.lines)) == wanted for item in items if item.has_control)
    if exact or beside_a_control:
        return exact or beside_a_control
    held = 0
    for item in items:
        beside = "x" if item.has_control else ""  # the words of a control may stand right beside
        held += any(holds.search(text) for text in (item.name, beside + "".join(item.lines) + beside))
    lines = Counter(at for item in items for at, line in enumerate(item.lines) if _plain(line) == wanted)
    return held or max(lines.values(), default=0)
