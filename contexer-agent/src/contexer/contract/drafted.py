"""What code does with a contract a model has just drafted, before anyone tries it or reads it."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from contexer.contract.gone import closed_before_a_reload
from contexer.contract.models import Contract
from contexer.contract.openform import apart_from_the_form
from contexer.contract.plainrow import as_items
from contexer.contract.sendback import Drafted
from contexer.contract.unused import find_unused
from contexer.verification.checks import Check, Expectation, Locator, whole_words
from contexer.verification.models import AcceptanceCriterion

# The goal says that it is a field for numbers, and not only what is typed there.
_ASKS_FOR_NUMBERS = re.compile(r"(?<!\w )\bnumber\s+(?:input|field|box)(?:e?s)?\b|\b(?:an?|the|as|is) number\s+(?:input|field|box)(?:e?s)?\b|\bnumeric(?:al)?\s+(?:input|field|box)(?:e?s)?\b|\bspin\s?(?:button|box)|type=.?number", re.IGNORECASE)

_TYPED_INTO = ("textbox", "searchbox", "spinbutton")  # what the role textbox finds
# What a label can be of, as an outline writes it, the line for a field's placeholder (observer/playwright.py), and a text beside a field.
_FIELD_LINE = re.compile(r"""^\s*- '?(textbox|searchbox|spinbutton|combobox|listbox|checkbox|radio|switch|slider) "((?:[^"\\]|\\.)*)["]""", re.MULTILINE)
_PLACEHOLDER_LINE = re.compile(r'^- placeholder="(.*)"$', re.MULTILINE)
_TEXT_LINE = re.compile(r"^\s*- '?text: (.*)$", re.MULTILINE)

_ABOUT_LABELS = re.compile(r"\blabel|\bcaption|\bplaceholder|\bblind\b|\bnvda\b|\bjaws\b|accessib|\ba11y\b|\bscreen[- ]?reader|\baria\b|\bassistive|\bwcag\b|\bvoice ?over\b|\baccessible name", re.IGNORECASE)
_ABOUT_A_CHOICE = re.compile(
    r"\bdrop[- ]?down|\bselect|\bchoice|\bchoos|\boptions?\b|\bsuggest|\bauto[- ]?complet|\btype[- ]?ahead|\bcombo ?box|\bdata ?list|\bpick|\blist of\b|\bpredefined\b"
    r"|\brecent|\b(?:while|as) (?:\w+ ){0,3}typ(?:e|es|ing)\b|\b(?:field|box|input)\b[^.!?\n]{0,30}\bcomplet|\bcompletions?\b",
    re.IGNORECASE,
)
# A selector that may find the field itself or its caption.
_OF_A_FIELD = re.compile(r"label|input|textarea|placeholder|aria|legend", re.IGNORECASE)


def mended(goal: str, drafts: Sequence[Drafted], seen: str | None, *, correction: str = "") -> list[list[Drafted]]:
    """What each of ``drafts`` becomes, so that a right app can pass it: a row is not asked for beside its open form
    (``openform.py``, #405). And that a form is closed is looked at before the page is opened again too (``gone.py``, #346).
    And what is looked for inside a list item that the page has as plain blocks is looked for in the ``item`` (``plainrow.py``, #437).
    And a field with no label is not looked for by one (``as_named_fields``, #254).

    ``correction`` is what a person said of the draft: who asks for a list item there gets one. ``seen`` is the page the draft was made from. The first of each is the draft itself, under its own id.
    """
    made = [(name, said, as_items(as_text_boxes(goal, as_named_fields(check, seen, f"{goal}\n{correction}\n{said}"), seen), seen, f"{goal}\n{correction}")) for name, said, check in drafts]
    apart = apart_from_the_form(goal, made, seen)
    beside = iter(closed_before_a_reload([draft for parts in apart for draft in parts], goal, seen))
    return [[made for _draft in parts for made in next(beside)] for parts in apart]


def as_named_fields(check: Check, seen: str | None, said: str) -> Check:
    """``check`` with ``textbox "Note title"`` for ``label "Note title"``, where the only name ``seen`` has for that field is its placeholder (#254).

    An outline calls a field by its placeholder when it has nothing else, and a model takes that for a label, which no such field
    has. The role finds it by either, also once it is a field for numbers or a search box. A field with a real label stays
    as it was drafted, also when its placeholder says the same: the line of the placeholder tells of one, and so does a text beside it.

    Only a field that the check uses on the way to another result (``_leads_on``). Where all it expects is about the field, its name may be what
    has to be built, in whatever words the goal asks for it, and by its placeholder the app as it is would pass.

    Left alone is also what a wrong app could pass then, or a right one fail: where ``said`` (the goal, a person's correction and what the check
    is said to prove) is about labels or a screen reader, the label is what has to be built. Where it is about something to choose from, or
    the check selects, the field may become a list, which the label finds and the role does not. And with a second field whose name holds
    that one, the label may be the other's.
    """
    if _ABOUT_LABELS.search(said) or _ABOUT_A_CHOICE.search(said):
        return check
    fields = [(role, _folded(name.replace('\\"', '"'))) for role, name in _FIELD_LINE.findall(seen or "")]
    placeholders = [_folded(name) for name in _PLACEHOLDER_LINE.findall(seen or "")]
    chosen = {_folded(step.target.label) for step in check.steps if step.action == "select" and step.target is not None and step.target.label}
    texts = _TEXT_LINE.findall(seen or "")

    def named(target: Locator | None) -> Locator | None:
        label = target.label if target is not None else None
        if target is None or not label or _folded(label) in chosen or placeholders.count(_folded(label)) != 1:
            return target
        holding = [(role, name) for role, name in fields if _folded(label) in name]
        if len(holding) != 1 or holding[0][0] not in _TYPED_INTO or holding[0][1] != _folded(label) or any(whole_words(label).search(text) for text in texts):
            return target
        return target.model_copy(update={"label": None, "role": "textbox", "name": label}) if _leads_on(check, label, seen or "") else target

    return _with_targets(check, named)


def _leads_on(check: Check, label: str, seen: str) -> bool:
    """Whether ``check`` types into the field ``label`` and expects something that is not about it, and that the page in ``seen`` does not meet already."""
    filled = [step for step in check.steps if step.action == "fill" and step.target is not None]
    if not any(step.target is not None and _folded(step.target.label or "") == _folded(label) for step in filled):
        return False
    typed = [step.value for step in filled if step.value and step.value.strip()]

    def says_typed(text: str) -> bool:
        return any(whole_words(value).search(text) for value in typed)

    def is_a_result(e: Expectation) -> bool:
        target = e.target
        if e.kind == "no_errors" or (e.kind == "value" and any(step.target == target for step in filled)):
            return False
        if target is None:
            return True
        if (target.role in _TYPED_INTO and not target.name) or _OF_A_FIELD.search(target.css or ""):
            return False
        names = [name for name in (target.label, target.placeholder, target.text, target.name, target.test_id, target.css) if name]
        if any(whole_words(_in_words(label)).search(_in_words(name)) and not says_typed(name) for name in names):
            return False
        there = any(whole_words(name).search(seen) for name in names)
        if e.kind == "visible" or (e.kind == "count" and e.min and e.max is None):
            return bool(names) and not target.css and not there
        if e.kind == "hidden":
            return there or any(says_typed(name) for name in names)
        said = e.equals or e.contains
        return not (e.kind == "text" and said and whole_words(said).search(seen))

    return any(is_a_result(e) for e in check.expect)


def _in_words(name: str) -> str:
    """``category-caption`` and ``Category:`` as the words they have."""
    return " ".join(re.sub(r"[\W_]+", " ", name).split())


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def _with_targets(check: Check, named: Callable[[Locator | None], Locator | None]) -> Check:
    """``check`` with what ``named`` makes of each target; the very same one when that changes none."""
    steps = [step.model_copy(update={"target": named(step.target)}) for step in check.steps]
    expect = [e.model_copy(update={"target": named(e.target), "before": named(e.before)}) for e in check.expect]
    return check if steps == check.steps and expect == check.expect else check.model_copy(update={"steps": steps, "expect": expect})


def as_text_boxes(goal: str, check: Check, seen: str | None) -> Check:
    """``check`` with ``textbox`` for each ``spinbutton`` that ``seen`` does not have: which kind of field will be built, nobody knows (#619).

    The replay finds a field for numbers by that word too. Not when the goal asks for one.
    """
    if _ASKS_FOR_NUMBERS.search(goal):
        return check

    def named(target: Locator | None) -> Locator | None:
        if target is None or target.role != "spinbutton" or not target.name or f'spinbutton "{target.name}"'.casefold() in (seen or "").casefold():
            return target
        return target.model_copy(update={"role": "textbox"})

    return _with_targets(check, named)


def as_drafted(contract: Contract, seen: str | None) -> Contract:
    """``contract`` with its checks mended, and with the fields of the page's forms that none of them changes (``unused.py``, #409)."""
    made = _with_mended_checks(contract, seen)
    checks = [c.check for c in made.criteria if c.check is not None]
    return made.model_copy(update={"unused_fields": find_unused(checks, seen, contract.goal)})


def _with_mended_checks(contract: Contract, seen: str | None) -> Contract:
    """What a criterion is made into stands where it stood."""
    parts = iter(mended(contract.goal, [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None], seen))
    made: list[AcceptanceCriterion] = []
    for criterion in contract.criteria:
        if criterion.check is None:
            made.append(criterion)
            continue
        made += [criterion.model_copy(update={"id": i, "description": d, "check": check}) for i, d, check in next(parts)]
    return contract.model_copy(update={"criteria": made})
