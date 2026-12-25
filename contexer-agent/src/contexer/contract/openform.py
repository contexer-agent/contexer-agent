"""A check that asks for a row's own text beside the open form of that row: the text is expected somewhere else (#405).

Seen live: a goal said that a wrong amount "is not saved" and shows a message. Three drafted checks pressed "Save" with one
and expected the message, and the old row beside the form. An app that shows the form in place of the row is right too, and
it failed. It was repaired for that, and the repair broke what the form saves.

So code takes such a check apart, whatever the model is told. The check keeps what it expects of the form. The texts the
list had before are expected in a second check: the same steps, the page opened again, the texts. What was not saved is seen
there in every layout, and an app that saved it fails. Nothing the draft expected is lost.

Only when it is clear, from the rows a program read of the page (``verification/readfacts.py``):

- a step names a row, and the text is one of the list that row is in, which no step types;
- the form is open when the steps end: the check expects a field or a button of it that the page did not have before, or
  the message of a refusal the goal quotes;
- the goal does not say where the form opens or that the row stays in sight.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.untouched import names_row
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, Expectation, Step, whole_words

# A drafted check: its id, what it is said to prove, and the check (``sendback.py: Drafted``).
_Drafted = tuple[str, str, Check]

_FIELD_ROLES = {"textbox", "combobox", "spinbutton", "searchbox", "listbox", "slider", "switch", "checkbox", "radio"}
_CLOSES = re.compile(r"\b(save|update|apply|submit|confirm|done|ok|cancel|close|discard)\b", re.IGNORECASE)
# The goal says where the form is, or that the row is still seen.
_SAYS_WHERE = re.compile(
    r"\b(beside|next to|alongside|side by side|below|under(?:neath)?|above|inline|modal|dialog|pop-?up|drawer)\b"
    r"|\b(?:stays?|remains?|still|keeps?)\b[^.!?\n]{0,30}\b(?:visible|shown|in sight|on the page)\b|\bwhile\b[^.!?\n]{0,40}\bopen\b",
    re.IGNORECASE,
)
_REFUSAL = re.compile(r"\bnot (?:be )?(?:\w+ )?(?:saved|added|sent|stored|accepted|changed|allowed)\b|\b(?:refus|reject|invalid|error)", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])[\"'”’]*\s+(?=[A-Z\"“])|\n+")
_ON_PAGE = re.compile(r'^\s*- \w+ "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_MAX_SAID = 2


def apart_from_the_form(goal: str, drafts: Sequence[_Drafted], seen: str | None) -> list[_Drafted]:
    """``drafts``, each check that asks for a row beside its open form as two. ``seen`` is the page the draft was made from."""
    rows = rows_in(seen or "")
    if not rows or _SAYS_WHERE.search(goal):
        return list(drafts)
    before = {_folded(name) for name in _ON_PAGE.findall(seen or "")}
    taken = {check_id for check_id, _d, _c in drafts}
    found: list[_Drafted] = []
    for check_id, description, check in drafts:
        old = _old_texts(check, rows, before, goal)
        rest = [expectation for expectation in check.expect if expectation not in old]
        if not old or not any(expectation.target is not None for expectation in rest):
            found.append((check_id, description, check))
            continue
        name = next(name for n in range(1, len(taken) + 2) if (name := f"{check_id}-kept" if n == 1 else f"{check_id}-kept-{n}") not in taken)
        taken.add(name)
        again = next((step for step in reversed(check.steps) if step.action == "goto"), Step(action="goto", value="/"))
        clean = [expectation for expectation in rest if expectation.kind == "no_errors"]
        said = [f'"{e.target.text}"' for e in old if e.target is not None]
        more = f" and {len(said) - _MAX_SAID} more" if len(said) > _MAX_SAID else ""
        found += [
            (check_id, description, check.model_copy(update={"expect": rest})),
            (
                name,
                f"{description.strip().rstrip('.')}: when the page is opened again, it still has {', '.join(said[:_MAX_SAID])}{more}.",
                check.model_copy(update={"steps": [*check.steps, again], "expect": [*old, *clean]}),
            ),
        ]
    return found


def _old_texts(check: Check, rows: Sequence[PageRow], before: set[str], goal: str) -> list[Expectation]:
    """What ``check`` expects of the list it opened a form from, while that form is open. Empty when it is not clear."""
    lists = {row.heading for row in rows if names_row(check, row)}
    if not lists or not any(_of_an_open_form(check, expectation, rows, before, goal) for expectation in check.expect):
        return []
    typed = [step.value for step in check.steps if step.value and step.action != "goto"]
    found: list[Expectation] = []
    for expectation in check.expect:
        text = expectation.target.text if expectation.kind == "visible" and expectation.target is not None else None
        if not text or any(whole_words(text).search(value) for value in typed):
            continue
        if any(whole_words(text).search(said) for row in rows if row.heading in lists for said in row.texts):
            found.append(expectation)
    return found


def _of_an_open_form(check: Check, expectation: Expectation, rows: Sequence[PageRow], before: set[str], goal: str) -> bool:
    """Whether ``expectation`` can hold only while a form is open that the steps opened."""
    target = expectation.target
    if target is None or expectation.kind not in ("visible", "value", "checked", "unchecked", "attribute"):
        return False
    if target.text:
        return expectation.kind == "visible" and _folded(target.text) not in before and _refused(target.text, goal)
    name = target.label or target.placeholder or target.name or ""
    if not name or _folded(name) in before or any(whole_words(row.name).search(name) for row in rows):
        return False
    pressed = [step.target for step in check.steps if step.target is not None]
    if not pressed or target == pressed[0]:  # what opened it is no part of it
        return False
    return bool(target.label or target.placeholder) or target.role in _FIELD_ROLES or bool(_CLOSES.search(name))


def _refused(text: str, goal: str) -> bool:
    """Whether ``goal`` quotes ``text`` where it says that something is not taken."""
    return any(_folded(text) in _folded(sentence) and _REFUSAL.search(sentence) for sentence in _SENTENCE.split(goal))


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


