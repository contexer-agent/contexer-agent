"""The names of what a check adds, made anew for each replay in an app that keeps its data (#585).

Nothing takes away what an earlier replay added. A check that adds an item and presses the button in its row found two of that
name the next time and failed a right app, and one that expects the item in the list passed on the old one when adding was
broken. The guide has a draft begin such names with a tag, "q7k3v alpha". Before a replay code puts other signs in the place
of its last three, in all the check types and looks for, and what the result says has the approved tag again. The contract is
not touched.

The tag has a shape that is no word of an app: "a4 poster", "b12 complex" and "q3 report" were taken for one when it was only
a letter and a digit, and a right app failed. The name stays as long as it is, since an app may count its letters or cut it
off, and begins as it did, since the list may be sorted by it.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Collection, Sequence
from typing import TypeVar

from pydantic import BaseModel

from contexer.verification.checks import Check, CheckResult, Locator

_TAG = re.compile(r"(?<![a-z0-9])[a-z]\d[a-z]\d[a-z](?![a-z0-9])", re.IGNORECASE)
_STAYS = 2  # the first signs of a tag, which are the same in each replay
_LETTERS = "bcdfghjkmnpqrstvwxz"
# A selector that says where an item stands: with an older one beside it, a name that sorts elsewhere is another answer.
_A_PLACE = re.compile(r":(?:first|last|nth|only)|\bnth=")
_Model = TypeVar("_Model", bound=BaseModel)


def without_tags(text: str) -> str:
    """``text`` with only the lasting part of each tag, to compare what two replays saw."""
    return _TAG.sub(lambda found: found[0][:_STAYS], text)


def _changed(model: _Model, change: Callable[[str], str]) -> _Model:
    """A copy of ``model`` with ``change`` made to every text in it."""

    def of(value: object) -> object:
        if isinstance(value, str):
            return change(value)
        if isinstance(value, BaseModel):
            return _changed(value, change)
        return [of(one) for one in value] if isinstance(value, list) else value

    return model.model_copy(update={field: of(value) for field, value in model})


def _swap(names: dict[str, str]) -> Callable[[str], str]:
    """What puts each of ``names`` in the place of another in a text, in small letters or large, all in one go."""
    any_of = re.compile("|".join(map(re.escape, names)), re.IGNORECASE)

    def one(found: re.Match[str]) -> str:
        rest = names[found[0].lower()][_STAYS:]
        return found[0][:_STAYS] + (rest.upper() if found[0][_STAYS:].isupper() else rest)

    return lambda text: any_of.sub(one, text)


def _says_a_place(target: Locator | None) -> bool:
    return target is not None and (bool(_A_PLACE.search(target.css or "")) or _says_a_place(target.within))


def own_names(check: Check, beside: Sequence[Check], *, stubs: str = "", taken: Collection[str] = ()) -> tuple[Check, dict[str, str]]:
    """``check`` as it is played in one replay, and the tags that were changed: the approved one -> the one of this replay.

    ``beside``: the checks played with it. ``stubs``: what requests are answered with from files. A tag that one of them has
    too stays: it may be looked for there. ``taken``: tags of earlier replays.
    """
    typed = " ".join(step.value for step in check.steps if step.action == "fill" and step.value)
    others = " ".join([stubs, *(other.model_dump_json() for other in beside if other is not check)]).lower()
    tags = sorted({tag for tag in _TAG.findall(typed) if tag.islower() and tag not in others})
    named = [*(step.target for step in check.steps), *(one for e in check.expect for one in (e.target, e.before))]
    if check.data is not None or not tags or any(map(_says_a_place, named)):
        return check, {}
    made: set[str] = set()
    while len(made) < len(tags):
        one = f"{tags[len(made)][:_STAYS]}{random.choice(_LETTERS)}{random.randrange(10)}{random.choice(_LETTERS)}"
        if one not in taken and one not in tags:
            made.add(one)
    names = dict(zip(tags, sorted(made), strict=True))  # two of one check sort as they did
    return _changed(check, _swap(names)), names


def put_back(result: CheckResult, names: dict[str, str]) -> CheckResult:
    """``result`` with the names the contract has. ``own_names`` keeps those that are in the app's data."""
    if not names:
        return result
    return result.masked(_swap({own: tag for tag, own in names.items()})).model_copy(update={"own_names": names})
