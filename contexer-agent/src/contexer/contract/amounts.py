"""What the checks of a goal type into a field for an amount (#616, #617). Both were seen in one live run on a page with loans.

**Letters.** Code asked for a check that types "a text no other check uses" and presses "Cancel", and the only field was "Payment
amount". The check typed "q7k3v 375". No browser types that into an ``<input type="number">``, so the right app failed, and the
last repair made the field a plain one. Now a number is asked for. A payment of 375 never shows as "375" when "Cancel" saves it:
the balance is another number then. What proves it is that number of the row, which has to be as it was.

**Cents.** All eleven checks paid in whole numbers and were proven. Paying 100.10 and 0.20 of 100.30 left 0.0000000000000028:
"Balance $0", and no "Paid off". Where a goal says what is shown when the balance is 0, two amounts are asked for that come to all
of it, and that a program which subtracts without rounding gets wrong (:func:`two_parts`).

Which number that is, and that a field is one for amounts, is not guessed from the page: a first version did, and asked for cents
of a stock and took the monthly payment for the balance. A check of the draft says it (:func:`_changes`): it types 500 and saves,
and "Balance $8,000" of its row is to read "Balance $7,500". Where none does, nothing is said of cents or of letters.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from contexer.contract.filters import ACROSS, Gap
from contexer.contract.gone import page_after
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, Expectation, Step, whole_words

LETTERS = "types what is no plain number into a field for an amount"
NO_CENTS = "nothing checks an amount with cents"
# Digits, and no letter: "59,90" and "10%" too.
_A_NUMBER = re.compile(r"[^\w]*\d[^a-zA-Z]*")
# What a browser types into an ``<input type="number">``: no "$375", and no "1,000".
_PLAIN = re.compile(r"[-+]?\d+(?:\.\d+)?")
_N = "\x00"  # stands for a number in the shape of a text
_WHOLE_ONLY = re.compile(r"\bwhole\s+(?:\w+\s+)?(?:dollars?|euros?|pounds?|rupees?|numbers?|amounts?|units?)\b|\bno\s+(?:cents|decimals)\b|\bintegers?\b", re.IGNORECASE)
_CANCELS = re.compile(r"^\W*(?:cancel|close|dismiss|discard)\b", re.IGNORECASE)
_NUMBERS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_WITH_CENTS = "$€£₹"  # currencies with a second unit, as far as a sign tells
_LETTERS_ARE_MEANT = re.compile(
    r"\b(?:letters?|invalid|(?:non-?|not\s+)?numeric|not\s+a\s+(?:valid\s+)?number|(?:only|just)\s+(?:numbers|digits)|(?:numbers|digits)\s+only|be\s+a\s+(?:valid\s+)?number)\b",
    re.IGNORECASE,
)
# "When the balance is 0", with the word it is said of. Not "0 or less" and "0%".
_AT_ZERO = re.compile(
    r"\b([^\W\d_]+)\s+(?:is|are|(?:has\s+)?reach(?:es|ed)?|goes\s+to|hits?|becomes?|gets?\s+to|comes?\s+to|drops?\s+to|falls?\s+to)\s+(?:at\s+|down\s+to\s+)?"
    r"[$€£₹]?(?:0(?:\.00)?(?!\s*%|[.,]?\d)|zero\b)(?!\s+or\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Change:
    """What one check says of a number of its row: it types ``typed`` into ``field`` and saves, and ``old`` is to be ``new``."""

    check_id: str
    field: str
    typed: Decimal
    text: str  # the whole text of the row it is a part of, and where in it
    shape: str
    at: int
    sign: str  # the currency before it, or ''
    old: Decimal
    new: Decimal

    @property
    def taken_off(self) -> bool:
        return self.old - self.typed == self.new


def is_number(value: str) -> bool:
    return _A_NUMBER.fullmatch(value.strip()) is not None


def _amount(text: str | None) -> Decimal | None:
    found = _NUMBERS.fullmatch((text or "").strip().lstrip("$€£₹¥").strip())
    return Decimal(found.group().replace(",", "")) if found is not None else None


def _shape(text: str) -> str:
    return _NUMBERS.sub(_N, _folded(text))


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())


def _field(step: Step) -> str:
    """The field of ``step`` by the name a person reads: one check says the label, another the role and the name."""
    target = step.target
    return _folded(target.label or target.name or target.placeholder or target.alone()) if target is not None else ""


def _part_of(said: str, text: str) -> int | None:
    """Which number of ``text`` the first one of ``said`` is, when ``said`` is a part of it but for its numbers; else None."""
    if _N not in _shape(said):
        return None
    found = list(re.finditer(rf"(?<!\w){re.escape(_shape(said))}(?!\w)", _shape(text)))
    return _shape(text)[: found[0].start()].count(_N) if len(found) == 1 else None


def _said(expectation: Expectation) -> str:
    """The text that is to be on the page. A text that ``contains`` one says it of a part, as a text that is visible does (#648).
    So does a count of at least one (#654)."""
    if (expectation.kind == "visible" or (expectation.kind == "count" and (expectation.min or 0) > 0)) and expectation.target is not None:
        return expectation.target.text or ""
    return (expectation.equals or expectation.contains or "") if expectation.kind == "text" else ""


def _row_of(steps: Sequence[Step], seen: str | None) -> PageRow | None:
    """The row whose form ``steps`` fill first: the press before that is in it, or says its name."""
    first = next((at for at, step in enumerate(steps) if step.action == "fill"), 0)
    opener = next((step.target for step in reversed(steps[:first]) if step.action == "click" and _field(step) != _field(steps[first])), None)
    if opener is None:
        return None
    within = opener.within
    said = _folded(f"{(within.name or within.text or '') if within is not None else ''} {opener.name or opener.text or ''}")
    under = _folded(within.under or "") if within is not None else ""
    # A draft reads several pages, and the first may list the same items in other words.
    its = [row for row in _rows(steps[:first], seen) if whole_words(_folded(row.name)).search(said) and under in ("", _folded(row.heading))]
    longest = max((len(row.name) for row in its), default=0)  # "Loan 1" is no "Loan 1 of Ann"
    its = [row for row in its if len(row.name) == longest]
    return its[0] if len(its) == 1 else None


def _rows(steps: Sequence[Step], seen: str | None) -> list[PageRow]:
    return rows_in(page_after(steps, seen) or seen or "")


def _changes(saved: Sequence[tuple[str, Check, Sequence[Step]]], seen: str | None) -> list[_Change]:
    """What the checks that save one amount say of a number of their row. ``saved``: what each of them puts into fields and saves."""
    found: list[_Change] = []
    for check_id, check, steps in saved:
        row = _row_of(check.steps, seen) if len(steps) == 1 else None
        typed = _amount(steps[0].value) if steps else None
        if row is None or typed is None or steps[0].target is None:
            continue
        for said in map(_said, check.expect):
            for text in row.texts:
                if (at := _part_of(said, text)) is None:
                    continue
                was = list(_NUMBERS.finditer(text))[at:]
                now = [Decimal(n.replace(",", "")) for n in _NUMBERS.findall(said)]
                other = [(k, m, n) for k, (m, n) in enumerate(zip(was, now, strict=False)) if Decimal(m.group().replace(",", "")) != n]
                if len(other) != 1:
                    continue
                [(k, m, new)] = other
                old, before = Decimal(m.group().replace(",", "")), text[: m.start()].rstrip()[-1:]
                if abs(old - new) == typed or (new == typed and before in "$€£₹¥" and before):
                    sign = before if before and before in "$€£₹¥" else ""
                    found.append(_Change(check_id, _field(steps[0]), typed, text, _shape(text), at + k, sign, old, new))
    return found


Saved = Sequence[tuple[str, Check, Sequence[Step]]]


def letters_typed(goal: str, checks: Sequence[tuple[str, Check]], saved: Saved, seen: str | None) -> list[Gap]:
    """A flag for each check that types words into a field that another one shows to be for an amount. Not when the goal says what comes of letters."""
    fields = {change.field for change in _changes(saved, seen)}
    cancelled = {check_id for check_id, check in checks if _cancelled_after(check, _letters(check))}
    if not fields or _LETTERS_ARE_MEANT.search(goal):
        return []
    gaps: list[Gap] = []
    for check_id, check in checks:
        for step in _letters(check):
            if _field(step) in fields:
                gaps.append(
                    Gap(
                        f'{LETTERS}: "{step.value}" in {step.target.alone() if step.target is not None else _field(step)}. An app with a field for numbers is right, and cannot pass this',
                        "Keep its steps, and type a plain number no other check uses in the place of that, one the app would save. Keep each expectation that is not about what was "
                        "typed, and expect the number of the row that saving would change to be as it was"
                        if check_id in cancelled
                        else "",  # what such a check is for, a person knows
                        check_id,
                    )
                )
                break
    return gaps


def _letters(check: Check) -> list[Step]:
    return [step for step in check.steps if step.action == "fill" and (step.value or "").strip() and _PLAIN.fullmatch((step.value or "").strip()) is None]


def _cancelled_after(check: Check, typed: Sequence[Step]) -> bool:
    """Whether a "Cancel" or the like is pressed after the last step of ``typed``."""
    last = max((at for at, step in enumerate(check.steps) if step in typed), default=len(check.steps))
    return any(s.action == "click" and s.target is not None and _CANCELS.search(s.target.name or s.target.text or "") for s in check.steps[last + 1 :])


def with_a_number(old: Check, new: Check) -> bool:
    """Whether ``new`` does what ``old`` does with a number in the place of its letters, and expects all that is not about those.

    It may end sooner, but not before the press that comes after the letters.
    """
    letters = _letters(old)
    if not _cancelled_after(new, [s for s in new.steps if s.action == "fill"]) or not letters or new.login != old.login or new.data != old.data or len(new.steps) > len(old.steps):
        return False
    last = max(at for at, step in enumerate(old.steps) if step in letters)
    if len(new.steps) < last + 2:
        return False
    for was, now in zip(old.steps, new.steps, strict=False):
        if was != now and not (was in letters and now == was.model_copy(update={"value": now.value}) and _PLAIN.fullmatch(now.value or "")):
            return False
    words = [whole_words((step.value or "").strip()) for step in letters]
    about = [e for e in old.expect if e.target is not None and any(word.search(f"{e.target.text or ''} {e.equals or ''}") for word in words)]
    return all(e in new.expect for e in old.expect if e not in about) and any(e.target is not None for e in new.expect)


def only_numbers(checks: Sequence[tuple[str, Check]], letters: set[str]) -> bool:
    """Whether the checks type numbers and nothing else, those of ``letters`` aside."""
    typed = [step.value or "" for check_id, check in checks if check_id not in letters for step in check.steps if step.action == "fill" and (step.value or "").strip()]
    return bool(typed) and all(map(is_number, typed))


def shows_as_another(check: Check, saved: Saved, seen: str | None) -> bool:
    """Whether what ``check`` types is added to a number of the row or taken off it: that it is hidden proves nothing, as it never shows."""
    fields = {change.field for change in _changes(saved, seen) if change.new != change.typed}
    return any(step.action == "fill" and _field(step) in fields for step in check.steps)


def ask_for_a_number(control: str, checks: Sequence[tuple[str, Check]], saved: Saved, seen: str | None) -> str:
    """What a check of ``control`` has to do where the checks type only numbers."""
    first = f"types a number no other check uses into it (letters cannot be typed into a field for a number), presses {control}, and expects "
    change = next(iter(_changes(saved, seen)), None)
    if change is None and any(_row_of(check.steps, seen) is not None for _id, check in checks):
        return f"{first}each text with a number that the row says to be as it was (a `visible` expectation for each)"
    if change is None:
        return f"{first}that number to be hidden, as the page would write it (a `hidden` expectation on the text)"
    most = " The number has to be smaller than that one, or the app refuses it also when it saves." if change.taken_off else ""
    return f'{first}the number that saving would change to be as it was: a `visible` expectation on "{change.text}" for the item that [{change.check_id}] uses.{most}'


def cancels_a_number(check: Check, cancel: int, saved: Saved, seen: str | None) -> bool:
    """Whether ``check`` types an amount, presses the control of step ``cancel``, and expects the number of the row that saving it changes to be as it was."""
    fills = [step for step in check.steps[:cancel] if step.action == "fill" and step.target is not None]
    row = _row_of(check.steps, seen)
    typed = _amount(fills[-1].value) if fills else None
    if row is None or not typed or typed < 0 or any(step.action in ("fill", "select") for step in check.steps[cancel + 1 :]):
        return False
    there_too = [text for other in _rows(check.steps[:cancel], seen) if other != row for text in other.texts]

    def unchanged(e: Expectation, text: str) -> int | None:
        """Where ``e`` reads ``text`` of the row as it was, and nothing else of the page can be what it reads; else None."""
        said, inside = _said(e), (e.within or (e.target is not None and e.target.within)) is not None
        beside = [other for other in row.texts if other is not text] + ([] if inside else there_too)
        if not said or any(_folded(said) in _folded(other) for other in beside) or _folded(said) not in _folded(text):
            return None
        return _part_of(said, text)

    changes = [change for change in _changes(saved, seen) if change.field == _field(fills[-1])]
    numbers = [text for text in row.texts if _N in _shape(text)]
    if not changes:  # which number it is, no check says: then all of them
        return bool(numbers) and all(any(_folded(_said(e)) == _folded(text) and unchanged(e, text) is not None for e in check.expect) for text in numbers)
    for change in changes:
        for text in (text for text in row.texts if _shape(text) == change.shape):
            there = [Decimal(n.replace(",", "")) for n in _NUMBERS.findall(text)][change.at]
            if typed == there or (change.taken_off and typed > there):
                continue  # saved or refused, the row reads the same
            for e in check.expect:
                at = unchanged(e, text)
                if at is not None and at <= change.at < at + _shape(_said(e)).count(_N):
                    return True
    return False


def no_cents(goal: str, saved: Saved, seen: str | None) -> list[Gap]:
    """A gap when the goal says what is shown when an amount is 0, a check takes something off that amount, and none takes two amounts with cents that are all of it."""
    if _WHOLE_ONLY.search(goal):
        return []
    said_of = {found[1].casefold() for found in _AT_ZERO.finditer(goal)}
    change = next(
        (c for c in _changes(saved, seen) if c.taken_off and c.sign and c.sign in _WITH_CENTS and any(whole_words(word).search(c.text) for word in said_of)),
        None,
    )
    parts = two_parts(change.old) if change is not None else None
    if change is None or parts is None:
        return []
    for _id, check, steps in saved:
        row = _row_of(check.steps, seen)
        paid = [amount for step in steps if _field(step) == change.field and (amount := _amount(step.value)) is not None]
        wholes = [[Decimal(n.replace(",", "")) for n in _NUMBERS.findall(text)][change.at] for text in (row.texts if row is not None else []) if _shape(text) == change.shape]
        if sum(amount % 1 != 0 for amount in paid) > 1 and sum(paid) in wholes:
            return []
    return [
        Gap(
            f"{ACROSS}{NO_CENTS}: the goal says what is shown at 0, and no check comes to 0 with amounts that have cents, which an app that does not round gets wrong",
            f"Add a check that does what [{change.check_id}] does twice on the same item, one after the other, with two amounts with cents that together are all that is there "
            f'(of {change.sign}{change.old:,}: "{parts[0]}", then "{parts[1]}"), and expects what the goal says is shown at 0.',
        )
    ]


def two_parts(whole: Decimal) -> tuple[str, str] | None:
    """Two amounts with cents that come to ``whole``, and that do not when a program takes one after the other off without rounding."""
    cents = int(whole * 100)
    most = cents * 3 // 400 * 100  # three quarters, in whole units: what is left is an amount a person would pay too
    for first in (*(most - off for off in range(10, 100, 10)), *(top - off for top in (most, cents) for off in range(1, 100))):
        second = cents - first
        if first > 0 and first % 100 and second % 100 and cents / 100 - first / 100 - second / 100 != 0:
            return f"{first / 100:.2f}", f"{second / 100:.2f}"
    return None
