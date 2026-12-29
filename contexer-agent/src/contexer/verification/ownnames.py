"""The names of what a check adds, made anew for each replay in an app that keeps its data (#585).

Nothing takes away what an earlier replay added. A check that adds "q8 alpha" and presses the button in its row found two of
that name the next time and failed a right app, and one that expects the item in the list passed on the old one when adding was
broken. The guide has a draft begin such names with a neutral tag, "q8". Before a replay code makes "q8k3v" of it, in what the
check types and in what it looks for, and what the result says has the approved one again. The contract is not touched.

Only where the tag can be nothing else: it begins a text the check types, in small letters, with a word after it, and all that
the check says of it is text a person reads. In an address, a selector, a test id or a pattern it may be a part of the app,
and so may a button or a field that is called just that.
"""

from __future__ import annotations

import random
import re
from collections.abc import Collection, Iterator, Sequence
from typing import TypeVar

from pydantic import BaseModel

from contexer.verification.checks import Check, CheckResult, Expectation, Locator, Step

_TAGGED = re.compile(r"\s*([a-z]\d{1,2})[\s@._-]+[A-Za-z]")
_CONTROLS = {"button", "checkbox", "combobox", "link", "menuitem", "option", "radio", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox"}
_TYPES = ("fill", "select")
_READ = ("text", "value", "title", "attribute", "body")  # the kinds of expectation that compare a text, and no address
_LONG = 30  # a text of this length may be there for a limit of the app
_LETTERS = "bcdfghjkmnpqrstvwxz"  # no vowel: what is made of them and a digit is no word
_Model = TypeVar("_Model", bound=BaseModel)


def _word(tag: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(tag)}(?!\d)", re.IGNORECASE)


def _of_a_target(target: Locator) -> Iterator[tuple[str, bool]]:
    """Each text of ``target``, and whether it can only be one a person reads and an item is called by."""
    for text, control in ((target.name, target.role in _CONTROLS), (target.text, False), (target.label, True), (target.placeholder, True), (target.under, False)):
        if text:
            yield text, not (control and len(text.split()) == 1)
    for text in (target.css, target.test_id):
        if text:
            yield text, False
    if target.within is not None:
        yield from _of_a_target(target.within)


def _of_an_expectation(expectation: Expectation) -> Iterator[tuple[str, bool]]:
    for _field, value in expectation:
        if isinstance(value, Locator):
            yield from _of_a_target(value)
    for text in (expectation.equals, expectation.contains):
        if text:
            yield text, expectation.kind in _READ
    if expectation.matches:
        yield expectation.matches, False


def _of_a_step(step: Step) -> Iterator[tuple[str, bool]]:
    if step.target is not None:
        yield from _of_a_target(step.target)
    if step.value:
        yield step.value, step.action in _TYPES


def _texts(check: Check) -> Iterator[tuple[str, bool]]:
    for step in check.steps:
        yield from _of_a_step(step)
    for expectation in check.expect:
        yield from _of_an_expectation(expectation)


def _typed(check: Check) -> list[str]:
    return [step.value for step in check.steps if step.action == "fill" and step.value]


def _tags(check: Check) -> list[str]:
    """What the texts ``check`` types begin with, each once: "q8" of "q8 alpha"."""
    return list(dict.fromkeys(found.group(1) for text in _typed(check) if (found := _TAGGED.match(text))))


def _is_its_own(tag: str, check: Check, beside: Sequence[Check], stubs: str) -> bool:
    word = _word(tag)
    for text, plain in _texts(check):
        if any(found.group() != tag or not plain for found in word.finditer(text)):
            return False
    if word.search(stubs):
        return False
    # A check that speaks of the tag and types none of it looks at what this one adds.
    return not any(tag not in _tags(other) and any(word.search(text) for text, _plain in _texts(other)) for other in beside if other is not check)


def _length_may_count(tag: str, check: Check) -> bool:
    """Whether the app may count the letters of what is typed: "8 characters", "92 left", or a text at a limit."""
    typed = _typed(check)
    if any(len(text) >= _LONG and _word(tag).search(text) for text in typed):
        return True
    for expectation in check.expect:
        for text, _plain in _of_an_expectation(expectation):
            for name in sorted(typed, key=len, reverse=True):
                text = text.replace(name, "")
            if re.search(r"\d", _word(tag).sub("", text)):
                return True
    return False


def _others(tags: Sequence[str], same_length: bool, taken: Collection[str]) -> dict[str, str]:
    """Each of ``tags`` with the one this replay has for it: none is in ``taken``, and they sort as those of the contract do.

    A longer one begins with the approved one, so a list that is sorted by name has it where the check expects it. Where the
    length has to stay only the order among themselves does.
    """
    made: set[str] = set()
    for _ in range(100):
        if same_length:
            one = random.choice(_LETTERS) + "".join(random.choice("0123456789") for _ in tags[len(made)][1:])
        else:
            one = f"{tags[len(made)]}{random.choice(_LETTERS)}{random.randrange(10)}{random.choice(_LETTERS)}"
        if one not in taken:
            made.add(one)
        if len(made) == len(tags):
            return dict(zip(sorted(tags), sorted(made), strict=True))
    return {}


def _with(model: _Model, names: dict[str, str]) -> _Model:
    """A copy of ``model`` with each tag replaced in every text it holds."""

    def changed(value: object) -> object:
        if isinstance(value, str):
            for tag, own in names.items():
                value = _word(tag).sub(own, value)
            return value
        if isinstance(value, BaseModel):
            return _with(value, names)
        return [changed(one) for one in value] if isinstance(value, list) else value

    return model.model_copy(update={field: changed(value) for field, value in model})


def own_names(
    check: Check, beside: Sequence[Check], *, stubs: str = "", taken: Collection[str] = (), short: bool = False
) -> tuple[Check, dict[str, str]]:
    """``check`` as it is played in one replay, and the tags that were changed: the approved one -> the one of this replay.

    ``beside``: the checks played with it. ``stubs``: what requests are answered with from files. ``taken``: tags of earlier
    replays. ``short``: the names stay as long as they are, for a check whose replay with longer ones failed: a field may have
    cut them off.
    """
    if check.data is not None:
        return check, {}
    tags = [tag for tag in _tags(check) if _is_its_own(tag, check, beside, stubs)]
    known = {*taken, *(tag for other in [check, *beside] for tag in _tags(other))}
    names = _others(tags, short or any(_length_may_count(tag, check) for tag in tags), known) if tags else {}
    return (_with(check, names), names) if names else (check, {})


def put_back(result: CheckResult, names: dict[str, str]) -> CheckResult:
    """``result`` with the names the contract has. ``own_names`` keeps those that are in the app's data."""
    if not names:
        return result

    def told(text: str) -> str:
        for tag, own in names.items():
            text = _word(own).sub(lambda found, tag=tag: tag.upper() if found.group().isupper() else tag, text)
        return text

    return result.masked(told).model_copy(update={"own_names": names})
