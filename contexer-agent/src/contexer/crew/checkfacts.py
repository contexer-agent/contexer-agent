"""What code can read from a check's own steps and from its siblings, before any model has an opinion (#250, #312).

Seen on three live runs: a drafted check turned a "... only" filter on and then pressed a button inside an
item the filter had just hidden, and a sibling check expected that same item hidden. No correct page passes
such a check. The Diagnoser was shown neither the sibling nor the contradiction, answered "the code", and its
leads had the product changed until the check passed.

Four facts, each read from the checks and nothing else:

* ``hidden_by_only``: a step acts inside an item right after a control whose name has the word "only" was
  turned on, and no earlier step did anything to that item;
* ``sibling_hidden``: another check of the same contract ends where that step begins and expects the item
  hidden (or none of its kind);
* ``contradicts``: another check has the same steps and expects the opposite of one element, as hidden what this one
  expects visible (``contract/filters.py: opposed``, which the approval asks too);
* ``own_name``: an expectation counts, inside an item, a text or a control that the item's own name holds, so the
  item's name is counted too (#321; the rule is ``contract/owndata.py``).

A fifth is read from a replay, not from the steps (``held_before``, #346): a name the check expects to be gone
is still held by an older element with a longer name, which no step acted on. "Save" was gone with its form, and
"Save profile and spending" was not; the coding agent renamed that button to make the check pass.

So is a sixth (``not_told``, #350): the check names an item ``under`` a heading, and the page has the heading and does
not tell which item is meant: another heading says the same, a text stands between them, or the item is hidden. A
page that is right can be like that, and a coding agent asked to repair it would rearrange it. An item that is nowhere
on the page, or told by the same rules to be under other headings, is not in doubt: the app did not move it, or lost
it, and that is repaired. The same fact is a text that should change and was not read on that page before the steps,
or was brought up by one of them and left alone by the others (#420): nobody can say that the app did what was asked.

And a seventh (``never_said``, #404): the check expects a value of a row none of its steps acts on, and the page has
always said another one there, before the change too (``graph/untouched_rows.py``). "Rate 0%" was expected of a loan that
says 6%, and a coding agent asked to repair that changes a loan nobody asked it to touch.

A fact is about the check as written. :func:`suspected` says when a failure the browser saw is that fact
(the step is the one that failed, and the page did not have the item): only then does a run stop repairing
for it (``graph/doubt.py``). Nothing here passes a check, fails one or drops one.

The draft-time rules for the same patterns are in ``contract/gaps.py``; the step comparison here is this
module's own and small, so the two can become one later.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from contexer.contract.filters import opposed
from contexer.contract.owndata import NO_APP_PASSES, held_by_own_name
from contexer.verification.checks import (
    NO_FIRST,
    NOTHING_BEFORE,
    SAME_AT_FIRST,
    SAME_SINCE,
    UNTOLD,
    Check,
    CheckResult,
    Expectation,
    Locator,
    Step,
)
from contexer.verification.under import same_kind

# Siblings shown for one failing check, the lines of each, and the length of a line.
MAX_SIBLINGS = 3
MAX_SIBLING_LINES = 14
MAX_LINE_CHARS = 200

_ONLY = re.compile(r"\bonly\b", re.IGNORECASE)
# What a control that filters a list is, when it has a role at all.
_CONTROL_ROLES = {"checkbox", "switch", "button", "radio", "tab", "menuitemcheckbox", "menuitemradio", "option", "link"}
_FAILED_STEP = re.compile(r"^step (\d+) '")
_OWN = "\N{WHITE SQUARE}"  # stands for a check's own id inside its names
# An id shorter than this is not taken out of a name: "a" or "add" is in too many words.
_MIN_ID_CHARS = 4

FactKind = Literal["hidden_by_only", "sibling_hidden", "contradicts", "own_name", "held_before", "not_told", "never_said", "several"]
# The facts a replay saw and no comparison of steps shows: an app that is wrong can look the same.
SEEN_IN_REPLAY: frozenset[FactKind] = frozenset({"held_before", "not_told", "never_said", "several"})

# What each fact says of every check it is true of, whatever the check is about: the facts below are written with it.
_NO_PAGE = "no page meets both."
_HIDES = 'a filter named "... only" would hide an item nothing was done to.'
_LONGER = "all that holds that name is an element with a longer one, which was there before the check's steps"
_WHICH = "the page has that heading and does not tell which item is meant"
_UNTOUCHED = "a value in a row that none of its steps acts on"
_SEVERAL = "an item the page has several times, and had before the change"
# The same in a few words, for one line over all the checks a fact is true of (``cli/ending.py``).
_IN_SHORT = {
    _NO_PAGE: "another check expects the opposite, and no page meets both",
    _HIDES: 'a step acts in an item that an "... only" filter has just hidden',
    NO_APP_PASSES: "the item's own name is counted too, and no correct app passes",
    _LONGER: "what still holds the name has a longer one, and was there before the steps",
    _WHICH: "the page may be right, and does not tell which item is meant",
    _UNTOUCHED: "the page said another value before the change too, in a row no step touches",
    _SEVERAL: "it acts in an item that was on the page several times before the change, and was not told which",
    NOTHING_BEFORE: "the page may be right: nothing to compare with was read before the steps",
    SAME_SINCE: "the page may be right: the steps changed nothing in what one of them brought up",
    SAME_AT_FIRST: "the page may be right: it said the same before the steps",
    NO_FIRST: "the page may be right: its columns do not tell which of the two items comes first",
}


@dataclass(frozen=True)
class CheckFact:
    """One thing code read from the checks. ``step`` is the step it is about (1 is the first); 0: an expectation."""

    kind: FactKind
    line: str
    step: int = 0
    # The item the step acts inside, as a failed replay names what it missed (``CheckResult.missing_target``, or
    # ``refused_item`` for one under a heading).
    item: str = ""
    # For ``contradicts`` and ``own_name``: the expectation of this check, as an outcome describes it.
    expectation: str = ""
    # What a lead would have to name to be about this fact: the item and the "... only" controls before the step.
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Sibling:
    """Another check of the same contract that begins with the same steps."""

    id: str
    shared: int
    lines: list[str]


def _said(text: str, own: str) -> str:
    """``text`` with the check's own id taken out, so two checks that differ only by the names of their data compare equal.

    The id and nothing else: another word two checks type differently ("q1" and "q2" into a search field, two
    dates) may be what they are about, and a real failure would be blamed on the check. The draft-time rule
    (``contract/filters.py: data_tag``) may guess more, because a person reads its flag.
    """
    return re.sub(rf"(?<![\w-]){re.escape(own)}(?![\w-])", _OWN, text) if len(own) >= _MIN_ID_CHARS else text


def _steps(check: Check, own: str) -> list[str]:
    return [_said(step.describe(), own) for step in check.steps]


def _item(locator: Locator) -> str:
    return locator.alone().removeprefix("any ")


def shared_steps(a: Sequence[str], b: Sequence[str]) -> int:
    """How many steps two checks begin with in common."""
    count = 0
    for one, other in zip(a, b, strict=False):
        if one != other:
            break
        count += 1
    return count


def siblings(check_id: str, check: Check, others: Mapping[str, Check]) -> list[Sibling]:
    """The checks that begin as ``check`` does, the longest shared beginning first: at most :data:`MAX_SIBLINGS`."""
    mine = _steps(check, check_id)
    found: list[Sibling] = []
    for other_id, other in others.items():
        if other_id == check_id:
            continue
        shared = shared_steps(mine, _steps(other, other_id))
        if shared:
            lines = [line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS].rstrip() + "..." for line in other.describe_lines()]
            left = len(lines) - MAX_SIBLING_LINES
            found.append(Sibling(other_id, shared, lines[:MAX_SIBLING_LINES] + ([f"(and {left} more lines)"] if left > 0 else [])))
    found.sort(key=lambda s: (-s.shared, s.id))
    return found[:MAX_SIBLINGS]


def _only_control(step: Step) -> str:
    """The control a step turns on or off, when its name has the word "only"; '' for any other step."""
    target = step.target
    if target is None or target.within is not None or step.action not in ("click", "check", "uncheck"):
        return ""
    if target.role is not None and target.role not in _CONTROL_ROLES:
        return ""
    name = target.name or target.label or target.text or ""
    return target.alone() if _ONLY.search(name) else ""


def _names(check: Check, n: int) -> tuple[str, ...]:
    """The name of the item step ``n`` acts inside, and of each "... only" control a step before it uses."""
    names: list[str] = []
    for step in check.steps[:n]:
        target = step.target
        if target is None:
            continue
        inside = target.within if step is check.steps[n - 1] else None
        if inside is not None:
            names.append(inside.name or inside.text or inside.label or "")
        if _only_control(step):
            names.append(target.name or target.label or target.text or "")
    return tuple(dict.fromkeys(name for name in names if name))


def _hidden_by_only(check: Check) -> list[CheckFact]:
    facts: list[CheckFact] = []
    on: dict[str, int] = {}  # the "... only" controls that are on -> the step that turned each on
    touched: set[str] = set()  # items a step already acted inside: one of them may be what the filter keeps
    for n, step in enumerate(check.steps, 1):
        if step.action == "goto":
            on.clear()  # a page that was loaded again may have the filter off: nothing is known
            continue
        control = _only_control(step)
        if control:
            if step.action == "uncheck" or (step.action == "click" and control in on):
                on.pop(control, None)
            else:
                on[control] = n
            continue
        if step.target is None or step.target.within is None:
            continue
        item = _item(step.target.within)
        if on and item not in touched:
            control, at = max(on.items(), key=lambda kv: kv[1])
            facts.append(
                CheckFact(
                    "hidden_by_only",
                    f"step {n} ({step.describe()}) acts inside {item} after step {at} turned on {control}, and no earlier "
                    f"step did anything to that item: {_HIDES}",
                    step=n,
                    item=item,
                    names=_names(check, n),
                )
            )
        touched.add(item)
    return facts


def _expects_gone(expectation: Expectation, item: Locator, own: str, other: str) -> bool:
    """Whether a sibling's expectation says ``item`` is not on the page: it is hidden, or there is none of its kind."""
    target = expectation.target
    if target is None or target.within is not None or expectation.within is not None:
        return False
    same = _said(target.alone(), other) == _said(item.bare().alone(), own)
    if expectation.kind == "hidden":
        return same
    of_its_kind = target.role is not None and target.name is None and same_kind(target.role, item.role)
    return expectation.kind == "count" and expectation.max == 0 and (same or of_its_kind)


def _sibling_hidden(check_id: str, check: Check, others: Mapping[str, Check]) -> list[CheckFact]:
    mine = _steps(check, check_id)
    facts: list[CheckFact] = []
    for n, step in enumerate(check.steps, 1):
        if step.target is None or step.target.within is None or n == 1:
            continue
        for other_id, other in others.items():
            if other_id == check_id or _steps(other, other_id) != mine[: n - 1]:
                continue
            gone = [e for e in other.expect if _expects_gone(e, step.target.within, check_id, other_id)]
            if gone:
                item = _item(step.target.within)
                facts.append(
                    CheckFact(
                        "sibling_hidden",
                        f"check {other_id} expects {gone[0].describe()} after the same {n - 1} step(s) that come before step {n} "
                        f"here, and step {n} ({step.describe()}) acts inside {item}: {_NO_PAGE}",
                        step=n,
                        item=item,
                        names=_names(check, n),
                    )
                )
                break
    return facts


def _contradicts(check_id: str, check: Check, others: Mapping[str, Check]) -> list[CheckFact]:
    """Each expectation that another check says is not so, after the same steps from the same start (``contract/filters.py: opposed``)."""
    facts: dict[str, CheckFact] = {}
    for other_id, other in others.items():
        if other_id == check_id or not check.steps:
            continue
        for expectation, against in opposed(check_id, check, other_id, other):
            line = (
                f"check {other_id} expects {against.describe()} after the same steps, and this check expects "
                f"{expectation.describe()}: {_NO_PAGE}"
            )
            facts.setdefault(expectation.describe(), CheckFact("contradicts", line, expectation=expectation.describe()))
    return list(facts.values())


def _own_name(check: Check, goal: str) -> list[CheckFact]:
    """Each expectation with an upper limit that the name of its own item can break (#321)."""
    return [
        CheckFact("own_name", held.flag, expectation=held.expectation.describe())
        for held in held_by_own_name(check, goal)
        if held.impossible
    ]


def in_short(fact: str) -> str:
    """The few words for the kind of ``fact``, a line made here; '' for a line that is not (a run of another version)."""
    return next((short for words, short in _IN_SHORT.items() if words in fact), "")


def check_facts(check_id: str, check: Check, others: Mapping[str, Check], *, goal: str = "") -> list[CheckFact]:
    """What ``check`` and the other checks of its contract (``others``, by id) say, under ``goal``. Often nothing."""
    return [*_sibling_hidden(check_id, check, others), *_hidden_by_only(check), *_contradicts(check_id, check, others), *_own_name(check, goal)]


def suspected(facts: Sequence[CheckFact], result: CheckResult) -> CheckFact | None:
    """The fact that IS the failure the browser saw, or None.

    A step fact: the replay stopped at that step because the page did not have the item the step acts inside
    (``missing_target``, ``refused_item``), and for ``hidden_by_only`` the item's name is nowhere in what the page
    offered, so it is gone and not merely unnamed. ``contradicts``: that expectation is the one that did not hold. ``own_name``:
    the replay found that the item's name alone broke it (``ExpectationOutcome.by_own_name``), and everything
    else the check expects held, so there is nothing in it for the code to mend. A check
    that fails anywhere else, or whose item is on the page, is repaired as before.

    ``held_before`` needs no fact from the steps: the runner saw it (``ExpectationOutcome.held_before``). Only
    when nothing else of the check failed, because anything else is the code's to repair first. Its line has no
    text of the page: it goes into a prompt outside what is quoted.

    ``several`` and ``never_said`` are settled before this is asked (``CheckResult.several_as_found``, ``page_said_as_found``), the last for all that failed.

    ``not_told`` is seen by the runner too (``CheckResult.not_told``, ``ExpectationOutcome.not_told``), and one is
    enough whatever else failed: nothing of such a check is shown to the coding agent. Of what only a ``changed`` or an
    ``order`` cannot tell (``UNTOLD``), nothing else may have failed (``CheckResult.in_doubt``).
    """
    if result.several_as_found:
        return CheckFact(
            "several",
            f"it looks inside {_SEVERAL}. It has to be told which one, so nothing was seen of the app: let the check add an item of its own, or "
            "take away the ones that are there twice.",
        )
    failed = [o for o in result.outcomes if not o.passed]
    why = result.in_doubt()
    not_told = next((f"it expects {o.description}" for o in failed if o.not_told and (why in UNTOLD or not o.actual.endswith(UNTOLD))), "")
    if why in UNTOLD:
        return CheckFact("not_told", f"{not_told}, and {why}. The page may be right: let the check say what it has to show.")
    if result.not_told:
        not_told = "one of its steps acts in an item under a heading"
    if not_told:
        return CheckFact(
            "not_told",
            f"{not_told}, and {_WHICH} (the evidence of the check says why). The page may be right and laid out in another way.",
        )
    if failed and not result.failed_step and all(o.held_before for o in failed):
        return CheckFact(
            "held_before",
            f"it expects {failed[0].description}, and {_LONGER}, and no step of the check acted on it. "
            "What the check is about may be gone. When it means only "
            'the one called exactly that, `"exactly": true` on that expectation says so.',
            expectation=failed[0].description,
        )
    if failed and not result.failed_step and result.page_said_as_found:
        return CheckFact(
            "never_said",
            f"it expects {failed[0].description}, {_UNTOUCHED}. The page has another value there, "
            "and said the same before the change (the evidence of the check has both texts).",
            expectation=failed[0].description,
        )
    at = _FAILED_STEP.match(result.failed_step or "")
    failed_at = int(at.group(1)) if at else 0
    missed = {o.description for o in result.outcomes if not o.passed}
    only_names = bool(missed) and all(o.by_own_name for o in result.outcomes if not o.passed)
    for fact in facts:
        if fact.kind == "own_name":
            if not failed_at and only_names and fact.expectation in missed:
                return fact
            continue
        if fact.kind == "contradicts":
            if not failed_at and fact.expectation in missed:
                return fact
            continue
        if failed_at != fact.step or not result.blocked or fact.item not in (result.missing_target, result.refused_item):
            continue
        if fact.kind == "sibling_hidden":
            return fact
        name = re.search(r'"(.+?)"(?= under "|$)', fact.item)
        offered = result.ui_at_failure
        if name and offered.strip() and name.group(1).lower() not in offered.lower():
            return fact
    return None
