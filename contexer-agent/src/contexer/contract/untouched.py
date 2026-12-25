"""A value a check expects of a row that none of its steps touches, where the page says another value (#404).

Seen live: a page lists two loans, the goal edits one, and the draft expected ``Balance $20,000 | Rate 0%`` of the other.
That loan has always said ``Rate 6%``. No step changes it, so no right app passes. The trial of the draft stopped at the
first step, so the text was never compared with the page; the run then had the app repaired for it.

The rule compares an expected text with the rows of the page (``verification/readfacts.py``). It speaks only when all of this holds:

- a row has the same text with other numbers in it, it shares at least one of them, and more than any other row does;
- no step names that row, and a step names another row of the same list: then what the check does is known;
- the numbers that differ are typed by no step, and the goal does not give them for the same thing: "greater than 0" in a
  sentence about an amount says nothing of a rate;
- they do not look like what one row changes in another: a count or a place that goes on by one, or the number another row
  has in that place.

It is a reason to flag a draft and to doubt a failed check. It is never a reason for a check to pass. A value in words
("Active", "Paused") is not compared.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.pagefacts import PageRow
from contexer.verification.checks import Check, Expectation, Locator, whole_words

_NUMBER = re.compile(r"\d(?:[\d.,]*\d)?")
_WORD = re.compile(r"[^\W\d_]{2,}")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# What a field's name gives as an example names no row: "Loan name (e.g. Student loan)".
_EXAMPLE = re.compile(r"\([^)]*\)|\be\.?g\.?(?=\W).*|\bfor example\b.*", re.IGNORECASE)


@dataclass(frozen=True)
class OtherValue:
    """What a check expects, what the page says there, and the row it says it in. All but the first is text from the page."""

    expected: str
    shown: str
    row: str

    def line(self) -> str:
        """What is added to what the browser saw of the expectation."""
        return f'; the page says "{self.shown}" in the row "{self.row}", which no step of this check touches'


def value_nobody_changes(check: Check, expectation: Expectation, rows: Sequence[PageRow], goal: str = "") -> OtherValue | None:
    """What the page says in the place of ``expectation``'s text, when no step of ``check`` changes it; None when not sure."""
    expected = expected_value(expectation)
    if not expected or not check.steps:
        return None
    wanted = [_number(found) for found in _NUMBER.findall(expected)]
    if any(whole_words(expected).search(text) for row in rows for text in row.texts):
        return None
    fits: list[tuple[int, PageRow, str, list[str]]] = []
    for row in rows:
        for shown, numbers in _same_but_for_numbers(expected, row.texts):
            if numbers == wanted:
                return None  # the page says so in another form of the number, "$20000" for "$20,000"
            fits.append((sum(one == other for one, other in zip(wanted, numbers, strict=True)), row, shown, numbers))
    if not fits:
        return None
    fits.sort(key=lambda fit: -fit[0])
    shared, row, shown, numbers = fits[0]
    if not shared or (len(fits) > 1 and fits[1][0] == shared):
        return None
    named = [other for other in rows if other.heading == row.heading and names_row(check, other)]
    if row in named or not named:
        return None
    typed = {_number(found) for step in check.steps for found in _NUMBER.findall(step.value or "")}
    if _goal_gives(goal, expected, numbers):
        return None
    for at, (one, other) in enumerate(zip(wanted, numbers, strict=True)):
        if one == other:
            continue
        beside = {fit_numbers[at] for _shared, of, _shown, fit_numbers in fits if of is not row}
        if one in typed or one in beside or _goes_on_by_one(one, other):
            return None
    return OtherValue(expected, shown, row.name)


def _word_before_each(text: str) -> list[str]:
    """The word a person reads before each number of ``text``: "Balance" and "Rate"; '' where there is none."""
    found: list[str] = []
    end = 0
    for number in _NUMBER.finditer(text):
        words = _WORD.findall(text[end : number.start()]) or _WORD.findall(text[number.end() :])[:1]
        found.append(words[-1] if words else "")
        end = number.end()
    return found


def _goal_gives(goal: str, expected: str, shown: Sequence[str]) -> bool:
    """Whether a sentence of ``goal`` has a number of ``expected`` that is not in ``shown`` at its place, together with the
    word that stands before it there. With no word: the number alone."""
    sentences = [(sentence, {_number(found) for found in _NUMBER.findall(sentence)}) for sentence in _SENTENCE.split(goal)]
    for word, found, other in zip(_word_before_each(expected), _NUMBER.findall(expected), shown, strict=True):
        number = _number(found)
        if number != other and any(number in said and (not word or whole_words(word).search(sentence)) for sentence, said in sentences):
            return True
    return False


def goal_gives(goal: str, expectation: Expectation, shown: str) -> bool:
    """The same for a text that a replay kept (``CheckResult.page_says``): the runner does not know the goal."""
    expected, numbers = expected_value(expectation), [_number(found) for found in _NUMBER.findall(shown)]
    return len(numbers) != len(_NUMBER.findall(expected)) or _goal_gives(goal, expected, numbers)


def expected_value(expectation: Expectation) -> str:
    """The text of an expectation this rule can compare: a text with a number that has to be visible. '' for any other."""
    target = expectation.target
    if expectation.kind != "visible" or target is None or not target.text or target.within is not None or expectation.within is not None:
        return ""
    text = " ".join(target.text.split())
    return text if _NUMBER.search(text) and "${" not in text else ""


def _same_but_for_numbers(expected: str, texts: Sequence[str]) -> list[tuple[str, list[str]]]:
    """The texts that hold ``expected`` with other numbers: that part of each, and its numbers in order."""
    parts = [r"\s+".join(re.escape(word) for word in part.split(" ")) for part in _NUMBER.split(expected)]
    same = re.compile(rf"(?<![\w.,]){f'({_NUMBER.pattern})'.join(parts)}(?!\w|[.,]\d)", re.IGNORECASE)
    found = [same.search(text) for text in texts if not text.endswith("…")]
    return [(hit[0], [_number(number) for number in hit.groups()]) for hit in found if hit is not None]


def _number(said: str) -> str:
    """One number written in several ways as one text: "20,000", "20000.00" and "20 000" are "20000"."""
    plain = said.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?|\d+(\.\d+)?", said) else said
    return re.sub(r"\.0+$|(\.\d*?)0+$", r"\1", plain) if re.fullmatch(r"\d+\.\d+", plain) else plain


def _goes_on_by_one(one: str, other: str) -> bool:
    return one.isdigit() and other.isdigit() and abs(int(one) - int(other)) == 1


def names_row(check: Check, row: PageRow) -> bool:
    """Whether a step of ``check`` names ``row``, in what it acts on, in what that is inside, or in what it types."""
    name = whole_words(row.name)
    return any(name.search(_EXAMPLE.sub(" ", said)) for step in check.steps for said in [*_said(step.target), step.value or ""])


def _said(target: Locator | None) -> list[str]:
    if target is None:
        return []
    own = [said for said in (target.name, target.text, target.label, target.placeholder, target.test_id) if said]
    return [*own, *_said(target.within)]


def values_in(check: Check, rows: Sequence[PageRow], goal: str = "") -> dict[str, OtherValue]:
    """The expectations of a value no step of ``check`` changes, as they are described, each with what ``rows`` have in its place."""
    found = {expectation.describe(): value_nobody_changes(check, expectation, rows, goal) for expectation in check.expect}
    return {described: other for described, other in found.items() if other is not None}
