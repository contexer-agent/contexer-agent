"""The fields of a form the checks save, that no check changes: one check code makes to change them all (#446).

Seen live: the form an agent built to edit a loan had five fields. The page sent two of them under names the server does not
know, the server left them out and answered 200, and the page said "Loan updated successfully". Every check typed into "Loan
amount", so all passed, and the run ended with "Succeeded" on an app that loses two of its five fields.

A check that passed shows the way: it opens the form, types a value, saves, and sees the value (:func:`way_in`). The check made
from it (:func:`attempt`) goes the same way, changes the other fields as well, opens the page again and opens the form again.
The value the approved check types is the witness (:func:`judged`): it is there again, so the app has saved, and a field beside
it with the value it had before was lost. A save the app refuses loses the witness too, and nothing is said then. A field with a
third value is one the app changed (a rounded amount), and nothing is said of that either.

A number is also cleared once, when the others were kept (#510). Seen live: `Number(rate || 0)` saved a cleared rate of 6% as 0%,
and said "Loan updated". One that comes back as a number nobody typed is said (:func:`changed_itself`). A refusal, the old number
and an empty field are all fine, and so is an app that says what it makes of an empty one. No word is looked for, as an app may
speak any language: the form has that number in a hint, or the page says something after this save that it did not say after the
same save with a number in the field (:func:`says_more`).

What is typed is a small step from what is there (:func:`new_value`), as an app may refuse a value far from it. Nothing is typed
into a field of a kind this file does not know (an address of a person, a phone number, a file), and the caller hands in none of
a form with a password or a card.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, Field

from contexer.contract.gaps import STAYS_FILLED, opens_an_edit, saved_and_seen
from contexer.verification.checks import Check, Expectation, Locator, Step

# The name of a field says that it can be empty, or what 0 means there: "Monthly payment (0 if deferred)".
_MEANS_NONE = re.compile(r"(?<![\w.,])0(?![\w.,]*\d)|\b(?:zero|none|nothing|empty|blank|optional)\b", re.IGNORECASE)
_A_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE_ENDS = re.compile(r"(?<=[.!?;])\s+|\n+")
FieldKind = Literal["text", "number", "date", "select", "checkbox", "other"]
# How long the app has to store what was saved before the page is opened again. A person takes as long.
_STORES_MS = "1500"
_AHEAD = dt.timedelta(days=30)


class FormField(BaseModel):
    """A field of a form that is open in the browser, as a person finds it, and what is in it."""

    name: str
    by: Literal["label", "placeholder", ""] = "label"  # how a step finds it; '': it cannot
    kind: FieldKind = "text"
    value: str = ""  # of a select, what is shown of the choice; of a box, "true" or "false"
    options: list[str] = Field(default_factory=list)  # the other choices of a select
    least: str = ""
    most: str = ""
    step: str = ""
    longest: int = 0  # how many characters fit; 0: any number
    numbers: list[str] = Field(default_factory=list)  # those its label, its placeholder and the hints of its form have
    may_be_empty: bool = False  # one of those says so

    def target(self) -> Locator:
        return Locator(placeholder=self.name) if self.by == "placeholder" else Locator(label=self.name)


@dataclass(frozen=True)
class Way:
    """How an approved check opens the form, what it types there and how it saves."""

    check_id: str
    opens: list[Step]
    typed: Step
    saves: Step
    login: bool | None = None
    ends: bool = True  # nothing more is filled in after the save: it was the form's last step
    clears: bool = False  # a number is emptied on the way: what the page says then is compared


@dataclass(frozen=True)
class Lost:
    name: str
    typed: str
    back: str


@dataclass(frozen=True)
class Cleared:
    """A number that was emptied and saved, and that was ``after`` when the page was opened again."""

    name: str
    before: str
    after: str


@dataclass
class Judged:
    saved: bool = False  # the witness is there again: the app stored this save
    lost: list[Lost] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)


def way_in(goal: str, checks: Sequence[tuple[str, Check]]) -> Way | None:
    """The first of ``checks``, which have passed, that opens a form, saves a value in it and sees the value.

    One that types a number comes first: a row can be found by the name another one changes. Before the form is open a check
    may only go to the page, as a second time would make a second item, and in the form it may only fill in.
    """
    ways: list[Way] = []
    for check_id, check in checks:
        for typed, saves_at in saved_and_seen(goal, check):
            at = next(i for i, step in enumerate(check.steps) if step is typed)
            opened = max((i for i in range(at) if opens_an_edit(check.steps[i])), default=None)
            first = opened if opened is not None else next(i for i, step in enumerate(check.steps) if step.action not in ("goto", "wait"))
            before, inside = check.steps[:first], check.steps[first + 1 if opened is not None else first : saves_at]
            if not before or before[0].action != "goto" or any(step.action not in ("goto", "wait") for step in before):
                continue
            if any(step.action not in ("fill", "select", "check", "uncheck", "wait") for step in inside) or typed.action != "fill" or check.secrets():
                continue
            # A form that was there from the start is empty after a reload when it adds things: only one that shows what it saved.
            if opened is None and not any(e.kind == "value" and e.target == typed.target for e in check.expect):
                continue
            opens = check.steps[: first + 1] if opened is not None else before
            after = next((step for step in check.steps[saves_at + 1 :] if step.action != "wait"), None)
            ends = after is None or after.action == "goto" or opens_an_edit(after)
            ways.append(Way(check_id, opens, typed, check.steps[saves_at], check.login, ends))
    return next((way for way in ways if _number(way.typed.value or "") is not None), ways[0] if ways else None)


def look(way: Way) -> Check:
    """The check that opens the form and does nothing in it: the fields are read at its end."""
    return _until(way, way.opens)


def not_changed(way: Way, fields: Sequence[FormField], checks: Sequence[tuple[str, Check]], goal: str = "") -> list[FormField]:
    """Those of ``fields`` that no check saves a value in, as far as a check says which one it means. A search box saves nothing."""
    saved = [way.typed, *(typed for _id, check in checks for typed, _at in saved_and_seen(goal, check))]
    meant = {id(found) for step in saved if (found := _meant(step.target, fields)) is not None}
    return [one for one in fields if id(one) not in meant and not STAYS_FILLED.search(one.name)]


def attempt(way: Way, others: Sequence[FormField], today: dt.date) -> Check:
    """The check that changes ``others`` beside the witness, saves, and opens the form again after the page."""
    return _until(way, [*_filled(way, others, today), way.saves, Step(action="wait", value=_STORES_MS), *way.opens])


def to_clear(way: Way, before: Sequence[FormField], kept: Sequence[str], checks: Sequence[tuple[str, Check]]) -> FormField | None:
    """The first number field of ``kept`` that has a number other than 0 and that no check empties; None when there is none.

    Not one whose name or hint says that it may be empty, or what an empty one means ("0 if deferred").
    """
    emptied = {id(_meant(step.target, before)) for _id, check in checks for step in check.steps if step.action == "fill" and not (step.value or "").strip()}
    witness = _meant(way.typed.target, before)
    for one in before:
        if one.kind == "number" and one.by and one.name in kept and one is not witness and id(one) not in emptied:
            if _number(one.value) and not one.may_be_empty and not _MEANS_NONE.search(one.name):
                return one
    return None


def clearing(way: Way, others: Sequence[FormField], one: FormField, today: dt.date) -> Check:
    """The check that :func:`attempt` makes of ``others``, but with ``one`` of them emptied: all else that a page says is the same."""
    made = attempt(way, others, today)
    steps = [step.model_copy(update={"value": ""}) if step.action == "fill" and step.target == one.target() else step for step in made.steps]
    return made.model_copy(update={"steps": steps})


def changed_itself(
    way: Way, before: Sequence[FormField], one: FormField, back: Sequence[FormField], today: dt.date, goal: str = ""
) -> Cleared | None:
    """``one`` as it came back in ``back`` after it was emptied and saved, when that is a number nobody typed.

    None when the form has that number in a hint ("Leave empty for 0%"), or a sentence of ``goal`` that names the field has it.
    ``today`` is the day of the try before this one: the value typed then may still be there.
    """
    again = _again(one, back)
    now, typed = _number(again.value) if again is not None else None, new_value(one, today)
    if again is None or now is None or not judged(way, before, [], back, today).saved:
        return None
    if _same(again.value, one.value) or (typed is not None and _same(again.value, typed)):
        return None
    words = _words(one.name)
    said = [*one.numbers, *(number for sentence in _SENTENCE_ENDS.split(goal) if words & _words(sentence) for number in _A_NUMBER.findall(sentence))]
    return None if any(_same(number, again.value) for number in said) else Cleared(one.name, one.value, again.value)


def says_more(cleared: Sequence[str], saved: Sequence[str] | None) -> bool:
    """Whether the page says something else after a save with an empty field than after the same save with a number there (``saved``).

    Each has the page before the save, right after it, and before it is opened again, and its dialogs. Numbers do not count, as
    the field's own is one. A text that is there for a moment counts when it was at no time there with a number: the form may be
    open a little longer after one of the two. True when it is not known.
    """
    if saved is None or not len(saved) == len(cleared) == 4:
        return True
    now, then = [_lines(text) for text in cleared], [_lines(text) for text in saved]
    return now[2:] != then[2:] or bool(now[1] - set().union(*then))


def _lines(text: str) -> set[str]:
    return {_A_NUMBER.sub("0", " ".join(line.split())) for line in text.splitlines()} - {""}


def _words(text: str) -> set[str]:
    return {word.casefold() for word in re.findall(r"[^\W\d_]{3,}", text)}


def typed_only(way: Way, others: Sequence[FormField], today: dt.date) -> Check:
    """The same without the save: at its end the form shows whether the new values were in ``others`` at all (:func:`held`)."""
    return _until(way, _filled(way, others, today))


def held(others: Sequence[FormField], now: Sequence[FormField], today: dt.date) -> set[str]:
    """Those of ``others`` that have the new value in ``now``, read before the save.

    One that has not was never given it: the page refuses it as it is typed, or the step typed into a field of that name in
    another form. An app that keeps the old value there has lost nothing.
    """
    names: set[str] = set()
    for one in others:
        new, again = new_value(one, today), _again(one, now)
        if new is not None and again is not None and _same(again.value, new):
            names.add(one.name)
    return names


def _filled(way: Way, others: Sequence[FormField], today: dt.date) -> list[Step]:
    fills: list[Step] = []
    for one in others:
        value = new_value(one, today)
        if value is None:
            continue
        if one.kind == "checkbox":
            fills.append(Step(action="check" if value == "true" else "uncheck", target=one.target()))
        else:
            fills.append(Step(action="select" if one.kind == "select" else "fill", target=one.target(), value=value))
    return [*way.opens, way.typed, *fills]


def _until(way: Way, steps: list[Step]) -> Check:
    expect = way.saves.target if way.saves.action == "click" else way.typed.target
    return Check(steps=steps, expect=[Expectation(kind="visible", target=expect)], login=way.login)


def judged(way: Way, before: Sequence[FormField], others: Sequence[FormField], back: Sequence[FormField], today: dt.date) -> Judged:
    """What of ``others`` came back, when the witness did: ``before`` and ``back`` are the form's fields on both occasions."""
    typed, was, now = way.typed.value or "", _meant(way.typed.target, before), _meant(way.typed.target, back)
    if was is None or now is None or _same(was.value, typed) or not _same(now.value, typed):
        return Judged()
    found = Judged(saved=True)
    for one in others:
        new, again = new_value(one, today), _again(one, back)
        if new is None or again is None:
            continue
        if _same(again.value, new):
            found.kept.append(one.name)
        elif _same(again.value, one.value):
            found.lost.append(Lost(one.name, new, again.value))
    return found


def _again(one: FormField, fields: Sequence[FormField]) -> FormField | None:
    """``one`` as it is in ``fields`` now; None when it is not there, or two are called so."""
    found = [other for other in fields if (other.name, other.by, other.kind) == (one.name, one.by, one.kind)]
    return found[0] if len(found) == 1 else None


def new_value(one: FormField, today: dt.date) -> str | None:
    """Another value ``one`` can take, near the one it has; None when there is none, or nothing is known of such a field."""
    if not one.by:
        return None
    if one.kind == "checkbox":
        return "false" if one.value == "true" else "true"
    if one.kind == "select":
        return next(iter(one.options), None)
    if one.kind == "number":
        return _next_number(one)
    if one.kind == "date":
        return _next_date(one, today)
    if one.kind == "text":
        if re.fullmatch(r"\d+", one.value):
            new = str(int(one.value) + 1).zfill(len(one.value))
        else:
            new = f"{one.value.rstrip()} 2" if one.value.strip() else "Two"
        return new if not one.longest or len(new) <= one.longest else None
    return None


def _next_number(one: FormField) -> str | None:
    least, most, step = _number(one.least), _number(one.most), _number(one.step) or Decimal(1)
    now = _number(one.value)
    if now is None:
        first = least if least is not None else step if step >= 1 else Decimal(1)
        return _plain(first) if most is None or first <= most else None
    by = step if step >= 1 else Decimal(1)
    if step < 1 and Decimal(1) % step != 0:
        by = step
    for new in (now + by, now - by):
        if (most is None or new <= most) and (least is None or new >= least):
            return _plain(new)
    return None


def _next_date(one: FormField, today: dt.date) -> str | None:
    try:
        new = dt.date.fromisoformat(one.value) + dt.timedelta(days=1) if one.value else today + _AHEAD
        return new.isoformat() if not one.most or new <= dt.date.fromisoformat(one.most) else None
    except (ValueError, OverflowError):
        return None


def _meant(target: Locator | None, fields: Sequence[FormField]) -> FormField | None:
    """The one field ``target`` names: called exactly so, or else the only one whose name has it."""
    said = " ".join((target.label or target.name or target.placeholder or "").split()).casefold() if target is not None else ""
    if not said:
        return None
    exact = [one for one in fields if one.name.casefold() == said]
    found = exact or [one for one in fields if re.search(rf"(?<!\w){re.escape(said)}(?!\w)", one.name.casefold())]
    return found[0] if len(found) == 1 else None


def _number(text: str) -> Decimal | None:
    try:
        found = Decimal(text.strip().replace(",", ""))
    except InvalidOperation:
        return None
    return found if found.is_finite() else None


def _plain(number: Decimal) -> str:
    return format(number.normalize(), "f")


def _same(one: str, other: str) -> bool:
    a, b = _number(one), _number(other)
    return a == b if a is not None and b is not None else " ".join(one.split()) == " ".join(other.split())
