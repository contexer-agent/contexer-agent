"""A value a check expects of a row that none of its steps touches, where the page says another value (#404).

Seen live: a page lists two loans, the goal edits one, and the draft expected ``Balance $20,000 | Rate 0%`` of the other.
That loan has always said ``Rate 6%``. No step changes it, so no right app passes. The trial of the draft stopped at the
first step, so the text was never compared with the page; the run then had the app repaired for it.

The rule compares an expected text with the rows of the page (``verification/readfacts.py``). It speaks only when all of this holds:

- a row has the same text with other numbers in it, it shares at least one of them, and more than any other row does;
- no step names that row, and a step names another row of the same list: then what the check does is known. One step that
  acts by a CSS selector or a test id, or on a control several rows have, and it is not;
- the numbers that differ are typed by no step, and the goal does not give them for the same thing: "greater than 0" in a
  sentence about an amount says nothing of a rate;
- they do not look like what one row changes in another: a count or a place that goes on by one, or the number another row
  has in that place.

It is a reason to flag a draft. It is never a reason for a check to pass. A value in words ("Active", "Paused") is not compared.

A row no step names may change all the same: a share, a total, "sets the interest of all other loans". So the flag says what
the page has, and more follows only when the check itself says that the other rows stay as they are (``holds_still``): the
drafting model may then put in the page's value, and a run may doubt the check instead of repairing the app.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.oneline import one_line
from contexer.pagefacts import PageRow
from contexer.verification.checks import Check, Expectation, Locator, whole_words

_NUMBER = re.compile(r"\d(?:[\d.,]*\d)?")
_WORD = re.compile(r"[^\W\d_]{2,}")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# What a field's name gives as an example names no row: "Loan name (e.g. Student loan)".
_EXAMPLE = re.compile(r"\([^)]*\)|\be\.?g\.?(?=\W).*|\bfor example\b.*", re.IGNORECASE)
_MAX_ROW_CHARS = 60

# How a check says that what it does not touch stays as it is. It has to say that in so many words: that the others stay or
# are not changed, that only the one it acts on is, that nothing else changes, or that what was typed is not saved. "Nothing",
# "only the" and "no other" alone can be said of anything: "Nothing is owed once it is paid off".
_CHANGE = r"(?:chang|touch|affect|alter|modif|edit|updat)\w*"
_NOT_CHANGED = rf"(?:(?:not|never|no longer|cannot|n't) (?:be |been )?{_CHANGE})"
_STAY = rf"(?:un(?:changed|touched|affected|modified|edited)|intact|alone|stay\w*|remain(?:s|ed)?|keeps?|kept|as (?:it|they) (?:is|are|was|were)|{_NOT_CHANGED})"
_THE_OTHERS = r"(?:others?|the rest|the remaining|neighbou?r\w*)"
# From one word to the other in one part of the sentence: "the new values are kept, and the other loans get them too".
_ON = r"(?:(?!\b(?:and|but|while)\b)[^.!?,;\n]){0,40}"
_THIS_ONE = r"(?:that|this|the (?:edited|changed|selected|chosen|same|clicked|pressed|corrected|updated))"
_REST_STAYS = re.compile(
    rf"\b{_THE_OTHERS}\b{_ON}\b{_STAY}\b|\b{_STAY}\b{_ON}\b{_THE_OTHERS}\b"
    rf"|\b{_CHANGE} (?:only|just) {_THIS_ONE}\b|\b{_CHANGE} {_THIS_ONE}(?: \w+){{1,3}} only\b"
    rf"|\b(?:only|just) {_THIS_ONE}(?: \w+){{1,3}} (?:(?:is|are|was|were|gets?|be) )?{_CHANGE}"
    rf"|\b{_CHANGE} (?:nothing|no other)\b|\bno other\b{_ON}\b{_CHANGE}|\bnothing (?:else )?{_ON}\b(?:{_CHANGE}|saved)\b"
    r"|\b(?:not|never|cannot|n't) (?:be )?(?:sav|chang|appl)ed\b",
    re.IGNORECASE,
)
# What one row had goes to another, or is worked out over all of them: then the others do change, whatever else is said.
_GOES_ON = re.compile(
    r"\b(?:mov(?:e|es|ed|ing)|transfer\w*|carr(?:y|ies|ied)|spread\w*|split\w*|divid\w+|pass(?:es|ed)?)\b[^.!?\n]{0,40}\b(?:to|on|over|among|between|across)\b"
    r"|\b(?:goes|added) (?:on )?to\b|\bnext (?!to\b|page\b|step\b|time\b)\w+|\b(?:recalculat|redistribut|recomput)\w*|\bworked out\b",
    re.IGNORECASE,
)
# A row or a text that is worked out from other rows.
_WORKED_OUT = re.compile(r"\b(?:totals?|sub-?totals?|sum|all|overall|average|combined|altogether|share|rank|place|position|left|of \d+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class OtherValue:
    """What a check expects, what the page says there, and the row it says it in. All but the first is text from the page."""

    expected: str
    shown: str
    row: str

    def line(self) -> str:
        """What is added to what the browser saw of the expectation."""
        return f'; the page says "{self.shown}" in the row "{self.name}", which no step of this check touches'

    @property
    def name(self) -> str:
        """The row as it is said to a person: on one line, and not without end."""
        return one_line(self.row, _MAX_ROW_CHARS)


def rest_stays(description: str) -> bool:
    """Whether a check that is described so says that what it does not touch stays as it is."""
    return _REST_STAYS.search(description) is not None and not _GOES_ON.search(description)


def holds_still(other: OtherValue, description: str, goal: str) -> bool:
    """Whether ``other`` has to be what the page still says after the steps of a check described as ``description``.

    Not when the goal names that row or moves something from one to another, and not when the row or the text is worked out
    from others: "All loans", "71% of all debt".
    """
    named = whole_words(other.row).search(goal) is not None
    worked_out = _WORKED_OUT.search(other.row) or _WORKED_OUT.search(other.shown) or _GOES_ON.search(goal)
    return rest_stays(description) and not named and not worked_out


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
    if row in named or not named or _acts_on_more(check, rows):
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


def _acts_on_more(check: Check, rows: Sequence[PageRow]) -> bool:
    """Whether a step of ``check`` acts where ``rows`` do not say which row that is: by a selector or a test id, or on a
    control that several rows have."""
    for target in (step.target for step in check.steps if step.target is not None):
        where = target.within or target
        if where.css or where.test_id:
            return True
        name = " ".join((target.name or target.text or "").split()).casefold()
        if target.within is None and name and sum(any(f'"{name}"' in " ".join(c.split()).casefold() for c in row.controls) for row in rows) > 1:
            return True
    return False


def _said(target: Locator | None) -> list[str]:
    if target is None:
        return []
    own = [said for said in (target.name, target.text, target.label, target.placeholder, target.test_id) if said]
    return [*own, *_said(target.within)]


def values_in(check: Check, rows: Sequence[PageRow], goal: str = "") -> dict[str, OtherValue]:
    """The expectations of a value no step of ``check`` changes, as they are described, each with what ``rows`` have in its place."""
    found = {expectation.describe(): value_nobody_changes(check, expectation, rows, goal) for expectation in check.expect}
    return {described: other for described, other in found.items() if other is not None}
