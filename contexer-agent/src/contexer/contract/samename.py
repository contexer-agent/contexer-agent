"""An item a check acts in, and the page the draft was made from has several of that name (#604).

Seen live: the entries of earlier runs were still in a list, one of them nine times. All eleven drafted checks pressed a button in
one of these, and "within" has to name one, so none could run, whatever was built. Nothing was said at the approval, and a second
coding turn was paid for: the agent wrote rows with these names into the file the project's reset loads.

It is flagged, and goes back to the drafting model once: the check has to add an item of its own first. In a run such a check is in
doubt (``graph/untouched_rows.py``), because the items were there before the change.

Said only of what surely looks at the page of the draft: until a step presses something outside of such an item, the list is the one
that was read. An item called exactly that is taken before one that only holds the name, as in the replay (``runner.py: _scopes``).
Not of an item that a heading tells apart (``under``), nor one that the check itself types.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import product

from contexer.contract.gone import outline, page_after
from contexer.verification.checks import Check, Locator, whole_words
from contexer.verification.under import ITEM_ROLES

SEVERAL = "items of that name are on the page the draft read, and a step has to be told which one, so this cannot run whatever is built"
ADD_ONE = (
    "The page has that item several times. Let the check add one of its own first, with the form or the button the page has for that, "
    'under a name no other item has (one that begins with a tag such as "q7k3v"), and act in that one, in every step and expectation '
    "that names the old one. Everything the check expects stays"
)

_MAX_ITEMS = 4  # how many items of a check are compared by name: every way to call them is tried


def items_there_several_times(check: Check, seen: str | None) -> dict[str, int]:
    """Each item ``check`` looks inside, as a failed replay names it -> how many of that name the page in ``seen`` has, when several."""
    if check.login is False or check.data is not None or not (seen or "").strip():
        return {}
    found: dict[str, int] = {}
    typed = [" ".join((step.value or "").split()).casefold() for step in check.steps if step.action == "fill"]
    for item, page in _looked_in(check, seen):
        name = " ".join((item.name or "").split()).casefold()
        if item.under or not name or any(value and value in name for value in typed):
            continue
        if (n := _of_that_name(page, item.role or "", item.name or "")) > 1:
            found[item.alone()] = n
    return found


def several_flags(check: Check, seen: str | None) -> list[str]:
    """A flag for each such item."""
    return [f"{item}: {n} {SEVERAL}" for item, n in items_there_several_times(check, seen).items()]


def acts_in_its_own(old: Check, new: Check, seen: str | None) -> bool:
    """Whether ``new`` is ``old`` with every such item of it called what ``new`` typed before: steps that add one, and then the same
    steps and expectations. True for an ``old`` that has none. Anything else could act in another old item, or read less."""
    crowded = items_there_several_times(old, seen)
    if not crowded:
        return True
    typed = [_plain(step.value) for step in new.steps if step.action == "fill" and _plain(step.value)]
    own = [name for name in _item_names(new) if any(value in _plain(name) for value in typed)][:_MAX_ITEMS]
    names = _item_names(old)[:_MAX_ITEMS]
    must = {item.name for item, _page in _looked_in(old, seen) if item.alone() in crowded}
    acting = [step for step in old.steps if step.action not in ("goto", "wait")]
    then = old.steps[old.steps.index(acting[0]) :] if acting else []
    added = new.steps[: len(new.steps) - len(then)]
    if not added or (old.login, old.data) != (new.login, new.data):
        return False
    for called in product(*([*own] if name in must else [name, *own] for name in names)):
        if len({*called}) < len(called):
            continue
        renamed = dict(zip(names, called, strict=True))
        steps = [step.model_copy(update={"target": _renamed(step.target, renamed)}) for step in then]
        expect = [e.model_copy(update={k: _renamed(getattr(e, k), renamed) for k in ("target", "before", "within")}) for e in old.expect]
        before = [_plain(step.value) for step in added if step.action == "fill" and _plain(step.value)]
        if new.steps[len(added) :] == steps and all(e in new.expect for e in expect) and all(
            any(value in _plain(renamed[name]) for value in before) for name in names if name in must
        ):
            return True
    return False


def _plain(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def _item_names(check: Check) -> list[str]:
    """What ``check`` calls the items of lists it names, each once."""
    targets = [step.target for step in check.steps] + [t for e in check.expect for t in (e.target, e.before, e.within)]
    targets += [t.within for t in targets if t is not None]
    return list(dict.fromkeys(t.name for t in targets if t is not None and t.role in ITEM_ROLES and t.name))


def _renamed(target: Locator | None, names: dict[str, str]) -> Locator | None:
    if target is None:
        return None
    name = names.get(target.name or "", target.name) if target.role in ITEM_ROLES else target.name
    return target.model_copy(update={"name": name, "within": _renamed(target.within, names)})


def _looked_in(check: Check, seen: str | None) -> Iterator[tuple[Locator, str]]:
    """Each list item a step or an expectation looks inside while the page is the one that was read, and that page."""
    for at, step in enumerate(check.steps):
        item = step.target.within if step.target is not None else None
        of_a_list = item is not None and item.role in ITEM_ROLES
        if of_a_list and item is not None:
            yield item, page_after(check.steps[:at], seen)
        elif step.action not in ("goto", "wait", "hover"):
            return  # a filter, a tab or a search: the list may be another one now
    page = page_after(check.steps, seen)
    for expectation in check.expect:
        for target in (expectation.target, expectation.before):
            if target is not None and target.within is not None and target.within.role in ITEM_ROLES:
                yield target.within, page


def _of_that_name(page: str, role: str, name: str) -> int:
    """How many items of ``role`` are called exactly ``name``; when none is, how many hold it."""
    wanted, holds = " ".join(name.split()).casefold(), whole_words(name)
    exact = held = 0
    for lines in outline(page, role):
        said = [" ".join(line.split()) for line in lines]
        exact += wanted in (line.casefold() for line in said)
        held += any(holds.search(line) for line in said) or holds.search(" ".join(said)) is not None
    return exact or held
