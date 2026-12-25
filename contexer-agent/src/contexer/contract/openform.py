"""A check that asks for a row's own text beside the open form of that row: the text is expected somewhere else (#405).

Seen live: a goal said that a wrong amount "is not saved" and shows a message. Three drafted checks pressed "Save" with one
and expected the message, and the old row beside the form. An app that shows the form in place of the row is right too, and
it failed. It was repaired for that, and the repair broke what the form saves.

So code takes such a check apart, whatever the model is told. The check keeps what it expects of the form. The texts the
list had before are expected where every layout shows them:

- after the same steps and the form's own "Cancel" (``-kept``). An app that has changed the row in the page fails there, and
  so does one that asks "Discard changes?" first, which the evidence of the check then says;
- when something was typed, after the same steps and the page opened again (``-reopened``). An app that sent the refused
  value to its server fails there. Only when the check itself opened the page the list is on: a list behind a click or a tab
  is not there after the page is opened again, and that would fail a right app.

One thing is no longer looked at, and the check says so: what the list shows while the form is open. An app that shows a
refused value there until "Cancel" is pressed passes. With no control that closes the form, in the checks or quoted in the
goal, there is no such place. The check is then left as it is and flagged (``beside_the_form``), and a person decides.

Only when it is clear, from the rows a program read of the page (``verification/readfacts.py``):

- a step names a row, and the text is one of the list that row is in, which no step types;
- a form is open when the steps end: the check expects a field the page did not have before, the message of a refusal the
  goal quotes, or a button the goal quotes in a sentence about a form. A button alone says nothing: "Done" may stand in the row;
- the goal does not say where the form opens or that the row stays in sight.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from contexer.contract.untouched import names_row
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words

# A drafted check: its id, what it is said to prove, and the check (``sendback.py: Drafted``).
_Drafted = tuple[str, str, Check]

BESIDE_THE_FORM = (
    "a form is open when these steps end, and the goal does not say that the list is seen beside it: an app that shows the form in its "
    "place would fail"
)
_GIVES = {"fill", "select", "check", "uncheck", "upload"}
_FIELD_ROLES = {"textbox", "combobox", "spinbutton", "searchbox", "listbox", "slider", "switch", "checkbox", "radio"}
# All that a control which closes a form is called: "Cancel subscription" ends something else.
# Not "Dismiss": that takes a message away.
_SHUTS = re.compile(r"\s*(?:cancel|close|discard|never ?mind)(?: (?:edit(?:s|ing)?|changes?|(?:the )?form))?\s*", re.IGNORECASE)
_A_FORM = re.compile(r"\b(?:forms?|fields?|dialog|edit(?:s|ed|ing|or)?)\b", re.IGNORECASE)
# The goal says where the form is, or that the row is still seen.
_SAYS_WHERE = re.compile(
    r"\b(?:beside|next to|alongside|side by side|(?:below|under(?:neath)?|above)(?! (?:[\d$€£]|zero\b|the (?:min|max|limit)))|inline|modal|dialog|pop-?up|drawer)\b"
    r"|\b(?:stays?|remains?|still|keeps?)\b[^.!?\n]{0,30}\b(?:visible|shown|in sight|on the page)\b|\bwhile\b[^.!?\n]{0,40}\bopen\b",
    re.IGNORECASE,
)
_REFUSAL = re.compile(r"\bnot (?:be )?(?:\w+ )?(?:saved|added|sent|stored|accepted|changed|allowed)\b|\b(?:refus|reject|invalid|error)", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])[\"'”’]*\s+(?=[A-Z\"“])|\n+")
_QUOTED = re.compile(r"[\"“]([^\"“”]{2,40})[\"”]")
_ON_PAGE = re.compile(r'^\s*- \w+ "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_MAX_SAID = 2
_NOT_LOOKED_AT = "While the form is open the list is not looked at."


def apart_from_the_form(goal: str, drafts: Sequence[_Drafted], seen: str | None) -> list[list[_Drafted]]:
    """For each of ``drafts``, in order, what it becomes: itself, or the checks it is taken apart into, its own id first.

    ``seen`` is the page the draft was made from.
    """
    found = [[draft] for draft in drafts]
    taken = {check_id for check_id, _d, _c in drafts}
    for at, (check_id, description, check) in enumerate(drafts):
        old = beside_the_form(goal, check, seen)
        shut = _what_shuts(goal, check, drafts, seen) if old else None
        if shut is None:
            continue
        rest = [expectation for expectation in check.expect if expectation not in old]
        old += [expectation for expectation in rest if expectation.kind == "no_errors"]
        said = [f'"{e.target.text}"' for e in old if e.target is not None]
        still = f"it still has {', '.join(said[:_MAX_SAID])}{f' and {len(said) - _MAX_SAID} more' if len(said) > _MAX_SAID else ''}."
        what = description.strip().rstrip(".")
        found[at] = [(check_id, description, check.model_copy(update={"expect": rest}))]
        ends = [("kept", f"after {shut.describe()}, {still} {_NOT_LOOKED_AT}", [Step(action="click", target=shut)])]
        if again := _opens_the_list_again(check, rows_in(seen or "")):
            ends.append(("reopened", f"when the page is opened again, {still}", again))
        for ending, where, steps in ends:
            name = _free(f"{check_id}-{ending}", taken)
            taken.add(name)
            found[at].append((name, f"{what}: {where}", check.model_copy(update={"steps": [*check.steps, *steps], "expect": old})))
    return found


def beside_the_form(goal: str, check: Check, seen: str | None) -> list[Expectation]:
    """What ``check`` expects of the list it opened a form from, while that form is open. Empty when it is not clear."""
    rows = rows_in(seen or "")
    lists = {row.heading for row in rows if names_row(check, row)}
    if not lists or _SAYS_WHERE.search(goal):
        return []
    before = _on_page(seen)
    if not any(_of_an_open_form(check, expectation, rows, before, goal) for expectation in check.expect):
        return []
    typed = [step.value for step in check.steps if step.value and step.action != "goto"]
    found: list[Expectation] = []
    for expectation in check.expect:
        text = expectation.target.text if expectation.kind == "visible" and expectation.target is not None else None
        if not text or any(whole_words(text).search(value) for value in typed):
            continue
        if any(whole_words(text).search(said) for row in rows if row.heading in lists for said in row.texts):
            found.append(expectation)
    return found if any(expectation.target is not None for expectation in check.expect if expectation not in found) else []


def form_flags(goal: str, check: Check, seen: str | None) -> list[str]:
    """One flag for the texts ``check`` expects beside its open form."""
    said = [f'"{expectation.describe()}"' for expectation in beside_the_form(goal, check, seen)]
    more = f" and {len(said) - _MAX_SAID} more" if len(said) > _MAX_SAID else ""
    return [f"{', '.join(said[:_MAX_SAID])}{more}: {BESIDE_THE_FORM}"] if said else []


def _on_page(seen: str | None) -> set[str]:
    """The names the page had when the draft read it."""
    return {_folded(name) for name in _ON_PAGE.findall(seen or "")}


def _what_shuts(goal: str, check: Check, drafts: Sequence[_Drafted], seen: str | None) -> Locator | None:
    """The control that closes the form: one this check names, one that a check of the draft with the same form names, one
    the goal quotes. "Cancel" before any other. Of several others none: a "Close" may close the message.

    One the page had before the form was open may close something else, and so may one that another control opens.
    """
    before, rows = _on_page(seen), rows_in(seen or "")
    opens = _pressed_in_a_row(check, rows)
    others = [other for _id, _d, other in drafts if other is not check and opens is not None and _pressed_in_a_row(other, rows) == opens]
    named = [target for one in (check, *others) for target in [*(e.target for e in one.expect), *(step.target for step in one.steps)] if target is not None]
    named = [target for target in named if target.role == "button" and target.within is None]
    named += [Locator(role="button", name=said.strip()) for said in _QUOTED.findall(goal)]
    found = {_folded(target.name or ""): target for target in reversed(named) if _SHUTS.fullmatch(target.name or "") and _folded(target.name or "") not in before}
    cancels = [target for name, target in found.items() if name.startswith("cancel")]
    return cancels[-1] if cancels else next(iter(found.values())) if len(found) == 1 else None


def _pressed_in_a_row(check: Check, rows: Sequence[PageRow]) -> Locator | None:
    """The first control ``check`` presses that names a row of the page: what opens the form of that row."""
    for step in check.steps:
        if step.action == "click" and any(names_row(check.model_copy(update={"steps": [step]}), row) for row in rows):
            return step.target
    return None


def _opens_the_list_again(check: Check, rows: Sequence[PageRow]) -> list[Step]:
    """The steps that open the page ``check`` found its list on, when opening it is all it took to get there. Empty when not.

    An address with a "#" is opened without it first: a browser loads nothing when only what follows the "#" is another one,
    and the app may have written another one there itself.
    """
    if not any(step.action in _GIVES or (step.action == "press" and step.value) for step in check.steps):
        return []  # nothing was typed, emptied or chosen: there is nothing that could have been saved
    opened: Step | None = None
    for step in check.steps:
        if step.action == "goto":
            opened = step
        elif step.action != "wait":
            first = check.model_copy(update={"steps": [step]})
            if opened is None or not any(names_row(first, row) for row in rows):
                return []
            whole, fragment, _rest = (opened.value or "").partition("#")
            return [opened.model_copy(update={"value": whole}) if whole else opened, opened] if fragment else [opened]
    return []


def _free(name: str, taken: set[str]) -> str:
    return next(free for n in range(1, len(taken) + 2) if (free := name if n == 1 else f"{name}-{n}") not in taken)


def _of_an_open_form(check: Check, expectation: Expectation, rows: Sequence[PageRow], before: set[str], goal: str) -> bool:
    """Whether ``expectation`` can hold only while a form is open that the steps opened."""
    target = expectation.target
    if target is None or expectation.kind not in ("visible", "value", "checked", "unchecked", "attribute"):
        return False
    if target.text:
        return expectation.kind == "visible" and _folded(target.text) not in before and _quotes(goal, target.text, _REFUSAL)
    name = target.label or target.placeholder or target.name or ""
    if not name or _folded(name) in before or any(whole_words(row.name).search(name) for row in rows):
        return False
    pressed = [step.target for step in check.steps if step.target is not None]
    if not pressed or target == pressed[0]:  # what opened it is no part of it
        return False
    return bool(target.label or target.placeholder) or target.role in _FIELD_ROLES or _quotes(goal, f'"{name}"', _A_FORM)


def _quotes(goal: str, text: str, beside: re.Pattern[str]) -> bool:
    """Whether a sentence of ``goal`` has ``text`` and what ``beside`` finds, other than in ``text``."""
    for sentence in _SENTENCE.split(goal.replace("“", '"').replace("”", '"')):
        said = _folded(sentence)
        if _folded(text) in said and beside.search(said.replace(_folded(text), " ")):
            return True
    return False


def _folded(text: str) -> str:
    return " ".join(text.lower().split())
