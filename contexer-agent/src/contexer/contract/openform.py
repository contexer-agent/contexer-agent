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

The same check may expect what the form's own fields hold, as if that were text. Seen live: "Edit" was to open the values of a
loan in a form, and the draft expected the texts "8000", "4.5" and "150". A field holds no text, so no right app passes; the
coding agent wrote a line into the app for it. The list writes "$8,000", "4.5%" and "$150": a bare number is what one types.
Such values are no texts of the row and are not moved (``values_of_the_open_form``). The model is asked once to read the fields
(``sendback.py``), and what it leaves is flagged. Said only of a form that has just been opened and that nothing was typed in.
Its answer has to be able to hold, and to fail when no form opens (``read_from_fields``): a field compares letter by letter, so
"8,000" is not 8000, and a field the page had before with that value in it says nothing about the form.

And a ``within`` that names a list item the page does not have (#501). Seen live: the loans of a profile page were plain blocks,
and 14 of 15 drafted checks pressed "Edit Car loan" and then filled a field ``in listitem "Car loan"``. The replay refuses that,
rightly, and only after the coding agent had been paid to repair an app that was right. ``unlisted_within`` takes such a
``within`` off a field or button after the step that opens the row, when the page was read whole and no element of that role on
its outline holds the name. It is not taken off what the row already has, nor off an expectation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal

from contexer.contract.untouched import names_row
from contexer.pagefacts import PageRow, rows_in, was_cut
from contexer.verification.checks import Check, Expectation, Locator, Step, whole_words

# A drafted check: its id, what it is said to prove, and the check (``sendback.py: Drafted``).
_Drafted = tuple[str, str, Check]

BESIDE_THE_FORM = (
    "a form is open when these steps end, and the goal does not say that the list is seen beside it: an app that shows the form in its "
    "place would fail"
)
HELD_IN_FIELDS = (
    "a field of the open form holds that, and what a field holds is no text on the page: an app that shows it only in its form would fail. "
    "Expect the `value` of the field"
)
_GIVES = {"fill", "select", "check", "uncheck", "upload"}
# A control that opens a form in which a row is changed.
_EDITS = re.compile(r"\b(?:edit|change|update|modify|correct)\b", re.IGNORECASE)
# A number as a page writes it, with the sign beside it, and one as it is typed.
_CODES = "USD|EUR|GBP|CHF|INR|JPY|CNY|CAD|AUD|SEK|NOK|DKK|PLN|CZK|BRL|ZAR|kr|zł"
_MONEY = rf"[$€£¥₹]|(?<![^\W\d_])(?:{_CODES})(?![^\W\d_])"
_SHOWN = re.compile(
    rf"(?P<before>(?:{_MONEY})\s?)?(?P<number>\d{{1,3}}(?:[ \u00a0\u202f'’]\d{{3}})+(?:[.,]\d+)?(?![\d.,]*\d)|\d+(?:[.,]\d+)*)(?P<after>\s?(?:%|{_MONEY}))?"
)
_TYPED = re.compile(r"\d+(?:\.\d+)?")
_DOTTED = re.compile(r"\d{1,3}(?:\.\d{3})+")  # 8.000 is eight thousand in one country and eight in another
_COMMAS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_LETTER = re.compile(r"[^\W\d_]")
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
# A field in the outline of a page, and all that stands under it: its placeholder, its value, its options.
_FIELD = re.compile(rf'^(?P<pad> *)- (?:{"|".join(sorted(_FIELD_ROLES))})\b(?: "(?P<name>(?:[^"\\]|\\.)*)")?(?P<rest>.*(?:\n(?P=pad) +.*)*)', re.MULTILINE)
_PLACEHOLDER = re.compile(r"^\s*- /placeholder: (.*)$", re.MULTILINE)
_NOT_CHOSEN = re.compile(r"^\s*- option (?!.*\[selected\]).*$", re.MULTILINE)
_MAX_SAID = 2
_MAX_VALUES = 4
_NOT_LOOKED_AT = "While the form is open the list is not looked at."
# The roles of the items of a list or a table, and an element's line in an outline: `  - listitem "Car loan"`.
_ITEM_ROLES = {"listitem", "row", "article"}
_OUTLINE_ITEM = re.compile(r"\s*- (?P<role>\w+)\b")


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
            name = free_id(f"{check_id}-{ending}", taken)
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
    of_the_form = values_of_the_open_form(goal, check, seen)
    found: list[Expectation] = []
    for expectation in check.expect:
        text = expectation.target.text if expectation.kind == "visible" and expectation.target is not None else None
        if not text or expectation in of_the_form or any(whole_words(text).search(value) for value in typed):
            continue
        if any(whole_words(text).search(said) for row in rows if row.heading in lists for said in row.texts):
            found.append(expectation)
    return found if any(expectation.target is not None for expectation in check.expect if expectation not in found) else []


def values_of_the_open_form(goal: str, check: Check, seen: str | None) -> list[Expectation]:
    """The texts ``check`` expects that are values in the fields of the form it has just opened. Empty when that is not clear.

    Clear is it by a number the row writes otherwise. Beside one, the name of the row and any bare part of what it says are
    values too: whoever wrote "8000" was not reading the list.
    """
    rows = rows_in(seen or "")
    acts = [step for step in check.steps if step.action != "wait"]
    own = [row for row in rows if acts and acts[-1].action == "click" and _names(check, acts[-1], row)]
    if not own:
        return []
    before = _on_page(seen)
    if not opens_to_edit(check, acts[-1], own) and not any(_of_an_open_form(check, e, rows, before, goal) for e in check.expect):
        return []
    texts = [(e, " ".join(e.target.text.split())) for e in check.expect if e.kind == "visible" and e.target is not None and e.target.text]
    if not any(_is_typed_otherwise(text, own) for _e, text in texts):
        return []
    return [expectation for expectation, text in texts if _is_typed_otherwise(text, own) or _is_a_value(text, own)]


def opens_to_edit(check: Check, step: Step, rows: Sequence[PageRow]) -> list[PageRow]:
    """The rows of ``rows`` that ``step`` of ``check`` opens to be changed: it presses a control of theirs that says so."""
    target = step.target
    if step.action != "click" or target is None:
        return []
    said = " ".join(one for one in (target.name, target.text, target.label, target.test_id) if one)
    named = [row for row in rows if _names(check, step, row)]
    # Without the names of the rows, which may have such a word themselves. "Edit Update invoice" is not about "Invoice".
    for name in sorted({row.name for row in named}, key=len, reverse=True):
        said = whole_words(name).sub(" ", said)
    longer = [row for row in named if not any(row.name != other.name and whole_words(row.name).search(other.name) for other in named)]
    return longer if _EDITS.search(said) else []


def unlisted_within(check: Check, seen: str | None) -> Check:
    """``check`` with the ``within`` taken off each field or button after the step that opens a row to be changed, when that
    ``within`` names a list item the page does not have (#501). ``check`` itself when there is no such ``within``, or when the
    page was not read whole.

    The row is the one that step opens, and the item is of a role in ``_ITEM_ROLES`` whose name no element of that role on the
    outline of ``seen`` holds. A control the row already has keeps its scope. Expectations are left as they are.
    """
    if not seen or was_cut(seen):
        return check
    rows = rows_in(seen)
    opened: list[PageRow] = []
    steps: list[Step] = []
    changed = False
    for step in check.steps:
        if opened and (fixed := _unlisted_within_gone(step, opened, rows, seen)) is not None:
            steps.append(fixed)
            changed = True
            continue
        steps.append(step)
        if not opened:
            opened = opens_to_edit(check, step, rows)
    return check.model_copy(update={"steps": steps}) if changed else check


def _unlisted_within_gone(step: Step, opened: Sequence[PageRow], rows: Sequence[PageRow], seen: str) -> Step | None:
    """``step`` with the ``within`` of its target taken off, or None when ``step`` keeps it."""
    target = step.target
    if target is None or target.within is None or target.css or target.test_id:
        return None
    field_or_button = target.role in {*_FIELD_ROLES, "button"} or (target.role is None and bool(target.label or target.placeholder))
    where = target.within
    if not field_or_button or where.role not in _ITEM_ROLES or not where.name or where.css or where.test_id:
        return None
    if not any(_folded(row.name) == _folded(where.name) for row in opened):
        return None
    own = target.name or target.label or target.placeholder or target.text or ""
    if own and any(f'"{_folded(own)}"' in _folded(control) for row in rows for control in row.controls):
        return None  # a control the row has already, such as its "Delete" button
    if _held_by_an_item(seen, where.role, where.name):
        return None
    return step.model_copy(update={"target": target.model_copy(update={"within": None})})


def _held_by_an_item(seen: str, role: str, name: str) -> bool:
    """Whether an element of ``role`` on the outline ``seen`` holds ``name``: its own name, or a text under it."""
    lines = seen.split("\n")
    wanted = whole_words(name)
    for at, line in enumerate(lines):
        found = _OUTLINE_ITEM.match(line)
        if found is None or found["role"] != role:
            continue
        under = [line]
        for below in lines[at + 1 :]:
            if below.strip() and _indent(below) <= _indent(line):
                break
            under.append(below)
        if wanted.search(" ".join(" ".join(under).split())):
            return True
    return False


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def shuts_a_form(step: Step) -> bool:
    """Whether ``step`` closes a form without saving it: "Cancel", "Close", or the Escape key."""
    if step.action == "press":
        return (step.value or "").strip().casefold() == "escape"
    return step.action == "click" and step.target is not None and bool(_SHUTS.fullmatch(step.target.name or step.target.text or ""))


def _names(check: Check, step: Step, row: PageRow) -> bool:
    return names_row(check.model_copy(update={"steps": [step]}), row)


def _is_typed_otherwise(text: str, rows: Sequence[PageRow]) -> bool:
    """Whether ``text`` is a number of ``rows`` as it is typed, and everywhere they have it the page writes it with a sign, with
    commas or in the way of another country. Not "12" of a row that says "12 in stock | $12"."""
    if not _TYPED.fullmatch(text):
        return False
    shown = [number for row in rows for said in row.texts for number in _SHOWN.finditer(said) if Decimal(text) in _numbers(number["number"])]
    return bool(shown) and all(
        number["number"] != text or number["after"] == "%" or ((number["before"] or number["after"]) and not _DOTTED.fullmatch(text)) for number in shown
    )


def _numbers(shown: str) -> set[Decimal]:
    """What the number a page writes as ``shown`` can be: "1.234,56" is one, "8.000" is 8 or 8000."""
    found: set[Decimal] = set()
    for groups, point in ((",", "."), (".", ","), (" \u00a0\u202f'’", "."), (" \u00a0\u202f'’", ",")):
        if re.fullmatch(rf"(?:\d{{1,3}}(?:[{groups}]\d{{3}})+|\d+)(?:[{point}]\d+)?", shown):
            found.add(Decimal(re.sub(f"[{groups}]", "", shown).replace(point, ".")))
    return found


def _is_a_value(text: str, rows: Sequence[PageRow]) -> bool:
    """Whether ``text`` is the name of one of ``rows``, or a bare part of what it says: with no sign of the page's own, and not a
    value with its label ("First payment 2027-01-15"), which is how a list says it."""
    if any(_folded(text) == _folded(row.name) for row in rows):
        return True
    if "%" in text or re.search(_MONEY, text) or (_LETTER.search(text) and re.search(r"\d", text)):
        return False
    return any(_folded(text) != _folded(said) and whole_words(text).search(said) for row in rows for said in row.texts)


def read_from_fields(values: Sequence[Expectation], check: Check, seen: str | None) -> bool:
    """Whether ``check`` reads each of ``values`` from a field of its own, or still expects it as the text it was.

    Each as a field can hold it, and from a field that says something: one that has a name, and that did not hold the value
    on the page the draft read (``seen``), before the form was open.
    """
    left = [e for e in values if e not in check.expect]
    if not left:
        return True
    reads = [(_called(e.target), " ".join(e.equals.split())) for e in check.expect if e.kind == "value" and e.target is not None and e.equals]
    if len({field for field, _value in reads}) != len(reads):
        return False  # one field cannot hold two values
    held = [value for field, value in reads if field and not _held_before(field, value, seen)]
    for value in left:
        found = next((one for one in held if one in _as_held(value, rows_in(seen or ""))), None)
        if found is None:
            return False
        held.remove(found)
    return True


def _called(target: Locator) -> str:
    """The name ``target`` finds a field by, folded. Empty for a selector or a test id: nobody can tell which field that is."""
    return _folded(target.label or target.placeholder or (target.name if target.role in _FIELD_ROLES else None) or "")


def _held_before(field: str, value: str, seen: str | None) -> bool:
    """Whether the page ``seen`` has a field that is found by the name ``field`` and holds ``value``."""
    for found in _FIELD.finditer(seen or ""):
        names = [_folded(name) for name in (found["name"] or "", *_PLACEHOLDER.findall(found["rest"])) if name]
        holds = _COMMAS.sub("", _NOT_CHOSEN.sub("", _PLACEHOLDER.sub("", found["rest"])))
        if any(field in name for name in names) and whole_words(_COMMAS.sub("", value)).search(holds):
            return True
    return False


def _as_held(value: Expectation, rows: Sequence[PageRow]) -> set[str]:
    """What a field can hold for the text of ``value``: that text, a number without its commas, and as ``rows`` spell it."""
    text = " ".join(((value.target.text if value.target is not None else None) or "").split())
    spelled = {" ".join(found[0].split()) for row in rows for said in (row.name, *row.texts) for found in whole_words(text).finditer(said)}
    return {text, _COMMAS.sub("", text), *spelled}


def form_flags(goal: str, check: Check, seen: str | None) -> list[str]:
    """One flag for the texts ``check`` expects beside its open form, and one for those a field of that form holds."""
    said = [f'"{expectation.describe()}"' for expectation in beside_the_form(goal, check, seen)]
    more = f" and {len(said) - _MAX_SAID} more" if len(said) > _MAX_SAID else ""
    return ([f"{', '.join(said[:_MAX_SAID])}{more}: {BESIDE_THE_FORM}"] if said else []) + field_flags(goal, check, seen)


def field_flags(goal: str, check: Check, seen: str | None) -> list[str]:
    """One flag for the numbers ``check`` expects as text that a field of the open form holds."""
    held = [e.target.text or "" for e in values_of_the_open_form(goal, check, seen) if e.target is not None]
    said = [f'text "{text}"' for text in held if _TYPED.fullmatch(" ".join(text.split()))]
    more = f" and {len(said) - _MAX_VALUES} more" if len(said) > _MAX_VALUES else ""
    return [f"{', '.join(said[:_MAX_VALUES])}{more}: {HELD_IN_FIELDS}"] if said else []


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
        if step.action == "click" and any(_names(check, step, row) for row in rows):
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
            if opened is None or not any(_names(check, step, row) for row in rows):
                return []
            whole, fragment, _rest = (opened.value or "").partition("#")
            return [opened.model_copy(update={"value": whole}) if whole else opened, opened] if fragment else [opened]
    return []


def free_id(name: str, taken: set[str]) -> str:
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
