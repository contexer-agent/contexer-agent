"""What the checks of a goal type into a field for an amount (#616, #617). Both were seen in one live run on a page with loans.

**Letters.** Code asked for a check that types "a text no other check uses" and presses "Cancel", and the only field was "Payment
amount". The check typed "q7k3v 375". No browser types that into an ``<input type="number">``, so the right app failed, and the
last repair made the field a plain one. So where the checks type only numbers, a number is asked for. A payment of 375 never shows
as "375" when "Cancel" saves it: the balance is another number then. What proves it is the row, which reads as it did
(:func:`cancels_a_number`). It is read with the form closed, as an app may show the form in the place of the row.

**Cents.** All eleven checks paid in whole numbers and were proven. Paying 100.10 and 0.20 of 100.30 left 0.0000000000000028:
"Balance $0", and no "Paid off". Where a goal says what is shown at 0 and the page shows money, two amounts are asked for that come
to the whole of it, and that a program which subtracts without rounding gets wrong (:func:`two_parts`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.filters import ACROSS, Gap
from contexer.contract.gone import page_after
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step

LETTERS = "types letters into a field"
NO_CENTS = "nothing checks an amount with cents"
TYPE_A_NUMBER = (
    "types a number no other check uses into it (letters cannot be typed into a field for a number), presses {control}, and expects the text of "
    "the row that saving would change to be as it was: a `visible` text with its number{such_as}"
)
_A_NUMBER = re.compile(r"[-+]?[$€£₹¥]?\s?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?")
_MONEY = re.compile(r"[$€£₹¥]\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{2})?(?![\d.,]*\d)")
_LETTERS_ARE_MEANT = re.compile(r"\b(?:letters?|non-?numeric|not\s+a\s+(?:valid\s+)?number|only\s+(?:numbers|digits))\b", re.IGNORECASE)
# What a goal shows when nothing is left: "when the balance is 0". Not "greater than 0", which is a value that is refused.
_AT_ZERO = re.compile(
    r"\b(?:when|once|if|as\s+soon\s+as|until)\b[^.;:\n]{0,60}?\b(?:is|are|reach(?:es)?|hits?|becomes?|gets?\s+to|comes?\s+to|drops?\s+to|falls?\s+to|down\s+to|at)"
    r"\s+[$€£₹¥]?(?:0(?![.,]?\d)|zero\b)",
    re.IGNORECASE,
)


def is_number(value: str) -> bool:
    text = value.strip()
    return any(c.isdigit() for c in text) and _A_NUMBER.fullmatch(text) is not None


def _typed_into(checks: Sequence[tuple[str, Check]]) -> dict[str, list[tuple[str, str]]]:
    """What is typed into each field, with the check that does it. Items are left out: each row opens the same form."""
    found: dict[str, list[tuple[str, str]]] = {}
    for check_id, check in checks:
        for step in check.steps:
            if step.action == "fill" and step.target is not None and (step.value or "").strip():
                found.setdefault(step.target.alone(), []).append((check_id, step.value or ""))
    return found


def letters_typed(goal: str, checks: Sequence[tuple[str, Check]]) -> list[Gap]:
    """A flag for each check that types words where every other check types a number. Not when the goal says what comes of letters."""
    if _LETTERS_ARE_MEANT.search(goal):
        return []
    gaps: list[Gap] = []
    for field, typed in _typed_into(checks).items():
        words = {check_id: value for check_id, value in typed if not is_number(value)}
        if len(words) == 1 and any(check_id not in words for check_id, _value in typed):
            [(check_id, value)] = words.items()
            gaps.append(
                Gap(
                    f'{LETTERS} that gets only numbers from the other checks: "{value}" in {field}. An app with a field for numbers is right, and cannot pass this',
                    "Type a number no other check uses. Where the check is about \"Cancel\" or the like, end it there, expect the text of the row that saving "
                    "would change to be as it was, and keep the expectations that are not about the letters",
                    check_id,
                )
            )
    return gaps


def about_the_letters(check: Check) -> int:
    """How many expectations of ``check`` are about words it typed: with a number in their place, they have nothing to read."""
    words = [_folded(step.value or "") for step in check.steps if step.action == "fill" and (step.value or "").strip() and not is_number(step.value or "")]
    return sum(1 for e in check.expect if e.target is not None and any(word in _folded(f"{e.target.text or ''} {e.equals or ''}") for word in words))


def only_numbers(checks: Sequence[tuple[str, Check]]) -> bool:
    """Whether no field gets words from the checks, but for one that :func:`letters_typed` is about."""
    typed = list(_typed_into(checks).values())
    return bool(typed) and all(any(is_number(value) for _id, value in of_field) and sum(not is_number(value) for _id, value in of_field) <= 1 for of_field in typed)


def _rows(steps: Sequence[Step], seen: str | None) -> list[PageRow]:
    """The rows of the page ``steps`` are on: a draft reads several, and the first may list the same items in other words."""
    return rows_in(page_after(steps, seen) or seen or "")


def ask_for_a_number(control: str, checks: Sequence[tuple[str, Check]], seen: str | None) -> str:
    steps = next((check.steps for _id, check in checks if any(step.action == "fill" for step in check.steps)), [])
    number = next((text for row in _rows(steps, seen) for text in row.texts if any(c.isdigit() for c in text)), "")
    return TYPE_A_NUMBER.format(control=control, such_as=f', such as "{number}"' if number else "")


def cancels_a_number(check: Check, cancel: int, seen: str | None) -> bool:
    """Whether ``check`` types numbers, presses the control of step ``cancel``, and expects the row it is about to read as before.

    The form may be open again then, with nothing typed into it: what the row says is no less true.
    """
    fills = [at for at, step in enumerate(check.steps[:cancel]) if step.action == "fill" and is_number(step.value or "")]
    opener = next((step.target for step in reversed(check.steps[: fills[0]]) if step.action == "click"), None) if fills else None
    if opener is None or any(step.action in ("fill", "select") for step in check.steps[cancel + 1 :]):
        return False
    return any(_as_the_row_was(e, opener, _rows(check.steps[:cancel], seen), [check.steps[at] for at in fills]) for e in check.expect)


def _as_the_row_was(expectation: Expectation, opener: Locator, rows: Sequence[PageRow], filled: Sequence[Step]) -> bool:
    """Whether it expects a whole text of the row that ``opener`` stands in, one with a number. Without rows, any text with another number."""
    said = (expectation.target.text if expectation.kind == "visible" and expectation.target is not None else expectation.equals if expectation.kind == "text" else "") or ""
    if not any(c.isdigit() for c in said):
        return False
    if not rows:
        return not any(_plain(step.value or "") in _plain(said) for step in filled)
    named = f"{opener.within.name or opener.within.text or ''} " if opener.within is not None else ""
    its = [row for row in rows if _folded(row.name) in _folded(f"{named}{opener.name or opener.text or ''}")]
    return len(its) == 1 and any(_folded(said) == _folded(text) for text in its[0].texts)


def no_cents(goal: str, saved: Sequence[tuple[str, Sequence[Step]]], seen: str | None) -> list[Gap]:
    """A gap when the goal says what is shown at 0, the page shows money, and no check saves two amounts with cents.

    ``saved``: what each check puts into fields and saves.
    """
    if not _AT_ZERO.search(goal):
        return []
    amounts = {check_id: [step.value or "" for step in steps if is_number(step.value or "") and not (step.value or "").strip().startswith("-")] for check_id, steps in saved}
    like = next((check_id for check_id, values in amounts.items() if any(_plain(value).strip("0.") for value in values)), "")
    whole, parts = next(((m.group(), two) for row in rows_in(seen or "") for text in row.texts for m in _MONEY.finditer(text) if (two := two_parts(m.group()))), ("", None))
    if not like or parts is None or any(sum(_has_cents(value) for value in values) > 1 for values in amounts.values()):
        return []
    return [
        Gap(
            f"{ACROSS}{NO_CENTS}: the goal says what is shown at 0, and every check saves whole numbers, which come out even also in an app that does not round",
            f"Add a check that does what [{like}] does twice on one item, one after the other, with two amounts with cents that together are all that is there "
            f'(of {whole}: "{parts[0]}", then "{parts[1]}"), and expects what the goal says is shown at 0.',
        )
    ]


def _has_cents(value: str) -> bool:
    return bool(_plain(value).partition(".")[2].strip("0"))


def two_parts(whole: str) -> tuple[str, str] | None:
    """Two amounts with cents that come to ``whole``, and that do not when a program takes one after the other off without rounding."""
    found = _MONEY.search(whole)
    if found is None:
        return None
    cents = int(found[1].replace(",", "")) * 100 + int((found[2] or ".00")[1:])
    most = cents * 3 // 400 * 100  # three quarters, in whole units: what is left is an amount a person would pay too
    for first in (*(most - off for off in range(10, 100, 10)), *(whole_of - off for whole_of in (most, cents) for off in range(1, 100))):
        second = cents - first
        if first > 0 and first % 100 and second % 100 and cents / 100 - first / 100 - second / 100 != 0:
            return f"{first / 100:.2f}", f"{second / 100:.2f}"
    return None


def _plain(text: str) -> str:
    return re.sub(r"[\s,$€£₹¥]", "", text)


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())
