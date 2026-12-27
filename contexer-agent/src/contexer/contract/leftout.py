"""The values of a thing that the form which was built to edit it has no field for (#509).

Seen live: "Edit" was to open the values of a loan in a form. A loan has five, the form had two, every check passed, and the run
ended with "Succeeded". The line of #409 (``unused.py``) named the other three for the form that adds a loan.

After a passed run a program opens the new form (``graph/other_fields.py``). Here its fields are compared with those of the
page's own form for such a thing, and the ones it lacks are said of it. That can cost a coding turn, so a field is called
missing only when all of this holds, and keeps its old line otherwise:

- the two forms are about one thing: the control that opens the new one, or the list it stands in, has a word of the page's form,
  the field the check saves is a field of both, and so is every other field of the new form. One that is not may be the
  missing one under another name;
- the new form is all there is of it: its buttons save it or close it, no tab, step or closed part, nothing that was not read, and
  nothing more is filled in after the save (:func:`_is_all_of_it`);
- the value is nowhere else in it, as a field that cannot be changed or as a text (:func:`_is_shown`);
- the goal does not say that it stays as it is (:func:`_stays`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from contexer.contract.gaps import STAYS_FILLED
from contexer.contract.openform import opens_to_edit
from contexer.contract.otherfields import Way, look
from contexer.contract.unused import NAMELESS, UnusedField, closest, cut_name, stems, telling, unused_lines, words_of
from contexer.pagefacts import PageFields, fields_in, rows_in

_MOST_SAID = 4
_MOST_CHARS = 60
_ASIDE = re.compile(r"\s*\([^()]*(?:\)|…$)")
_SENTENCE = re.compile(r"[^.!?;\n]+")
_IN_QUOTES = re.compile(r"\"[^\"]*\"|“[^”]*”")
# A button that ends the form or empties it. "×" is one, and a button without a name is not.
_ENDS = re.compile(r"\W*(?:cancel|close|dismiss|discard|never ?mind|delete|remove|clear|reset|undo)\b.*|\W*(?:save|update|apply)(?: \w+)?\W*|[x×✕✖✗]", re.IGNORECASE | re.DOTALL)
_GOES_ON = re.compile(r"\b(?:next|continue|proceed|step)\b", re.IGNORECASE)
_STEP = re.compile(r"\bstep\s+\d|\b\d+\s*(?:of|/)\s*\d+\b", re.IGNORECASE)
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_A_DATE = re.compile(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}[./]\d{{1,2}}[./]\d{{2,4}}\b|\b(?:{_MONTHS})\w*\.? \d|\b\d{{1,2}}\.? (?:{_MONTHS})|\b(?:date|due|day)\b", re.IGNORECASE)
_NAMES_IT = frozenset({"name", "title"})
_EDIT = re.compile(r"\b(?:edit|chang|correct|updat|modif|adjust)\w*", re.IGNORECASE)
# The goal speaks of every value of the thing. Short on purpose: "edit the loan" alone does not say which values.
_ALL = re.compile(
    r"\b(?:its|all(?: of)?(?: the| its)?|every)\s+(?:saved |current |own )?(?:values?|details?|fields?)\b", re.IGNORECASE
)
_NO = re.compile(r"\b(?:not|never|without|cannot|no|but|except|unless|besides|other than|apart from|instead of|read-?only)\b|n['’]t\b", re.IGNORECASE)
# "All fields are required", "clear every field": about what is in the fields, not about which there are.
_ABOUT_INPUT = re.compile(r"\b(?:required|mandatory|empty|blank|valid|invalid|missing|errors?|clears?|resets?|search|filter|sort)\b", re.IGNORECASE)
_AS_IT_IS = re.compile(r"\b(?:stays?|remains?|keeps?|fixed|locked|unchanged|immutable|only)\b", re.IGNORECASE)
_ONLY = re.compile(r"\b(?:only|just)\b", re.IGNORECASE)
_FORM = re.compile(r"\b(?:forms?|fields?|dialog)\b", re.IGNORECASE)


class Control(BaseModel):
    """One field as it stands on the page: the names it can be known by, the first as a person reads it, and what its type says it is."""

    names: list[str] = Field(default_factory=list)
    kind: str = ""  # "date", "month", "file"...; '' for a type that says nothing


class BuiltForm(BaseModel):
    """The form a check opens, as ``verification/formfields.py`` read all that is in it."""

    fields: list[Control] = Field(default_factory=list)
    # Those nobody can type into: read-only, switched off, or not on the screen.
    shut: list[Control] = Field(default_factory=list)
    # Fields that came with the form or stand on its page, and are not in it.
    near: list[Control] = Field(default_factory=list)
    buttons: list[str] = Field(default_factory=list)  # without the one that saves
    texts: list[str] = Field(default_factory=list)
    # Something of it was not read, or was still being drawn.
    unread: bool = False
    # A choice is in it, and another choice may show more fields.
    switches: bool = False
    beside: list[PageFields] = Field(default_factory=list)  # the other forms of the page
    # It opened on another page than the one it was opened from.
    elsewhere: bool = False


@dataclass(frozen=True)
class Compared:
    """``missing``: the fields the built form has not. ``untold``: those code can say nothing of, which keep their old line."""

    missing: list[UnusedField] = field(default_factory=list)
    untold: list[UnusedField] = field(default_factory=list)
    opener: str = ""
    # The goal speaks of all the values, so the missing ones are asked for.
    asked: bool = False

    def sentence(self, mask: Callable[[str], str] = str, most: int = _MOST_SAID) -> str:
        """What is missing, of the form it is missing from; '' when nothing is."""
        if not self.missing:
            return ""
        names = _said_names(self.missing, mask)
        names = [*names[:most], *([f"{len(names) - most} more"] if len(names) > most else [])]
        said = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
        heading = _short(self.missing[0].form, mask)
        own = f'The form "{heading}"' if heading else "Another form of the app"
        return f'The form that "{_short(self.opener, mask)}" opens has no field for {said}. {own} has {"it" if len(self.missing) == 1 else "them"}.'

    def lines(self, mask: Callable[[str], str] = str) -> list[str]:
        """What takes the place of the lines of #409."""
        return [*([self.sentence(mask)] if self.missing else []), *unused_lines(self.untold)]


def compare(goal: str, way: Way | None, built: BuiltForm | None, unused: Sequence[UnusedField], seen: str | None = None) -> Compared:
    """Which of ``unused``, the fields no check changes, the form that ``way`` opens has no field for.

    ``seen`` is what the draft read of the pages: the page's own form, when the new one opened on another page.
    """
    if way is None or built is None or not built.fields or not way.opens or way.opens[-1].target is None:
        return Compared(untold=list(unused))
    opened = way.opens[-1].target
    missing, here, asked = list[UnusedField](), list[UnusedField](), True
    for heading in dict.fromkeys(one.form for one in unused):
        mine = [one for one in unused if one.form == heading]
        own = _own_form(heading, built, seen)
        names = _names_of(own) if own is not None else {name: also for one in mine for name, also in one.names().items()}
        if not _about_one_thing(way, heading, names, seen):
            continue
        found = [_which(one, names) for one in built.fields]
        here += [one for one in mine if one.field in found]
        witness = _said_by(way, names)
        if own is None or witness not in found or not _all_known(found, own) or not _is_all_of_it(way, built):
            continue
        tell = telling(heading, names)
        shown = _item(opened.name or opened.text or "")
        missing += [
            one
            for one in mine
            if one.field not in found
            and one.field in names
            and not STAYS_FILLED.search(one.field)
            and not _is_shown(one, built, names, shown)
            and not _stays(goal, tell.get(one.field, set()))
        ]
        asked = asked and _speaks_of_all(goal, list(tell.values()))
    if len({one.form for one in missing}) > 1:
        missing = []  # it edits one thing, and which of the two forms is for that is not known
    untold = [one for one in unused if one not in missing and one not in here]
    return Compared(missing, untold, opened.name or opened.text or "", bool(missing) and asked and not built.switches)


def _own_form(heading: str, built: BuiltForm, seen: str | None) -> PageFields | None:
    """The page's own form under ``heading``, as it is beside the built one; as the draft read it when that opened on another page."""
    groups = [group for group in built.beside if cut_name(group.heading) == heading]
    if not groups and built.elsewhere:
        groups = [group for group in fields_in(seen or "") if cut_name(group.heading) == heading]
    return groups[0] if len(groups) == 1 else None


def _names_of(own: PageFields) -> dict[str, Sequence[str]]:
    return {cut_name(name): own.also.get(name, []) for name in own.names}


def _about_one_thing(way: Way, heading: str, names: Mapping[str, Sequence[str]], seen: str | None) -> bool:
    """Whether what opens the form is about what the page's own form is for: "Edit Car loan" and "Quick Add Loan"."""
    step = way.opens[-1]
    target, inside = step.target, step.target.within if step.target is not None else None
    said = [one for where in (target, inside) if where is not None for one in (where.name, where.text, where.under) if one]
    said += [row.heading for row in opens_to_edit(look(way), step, rows_in(seen or ""))]
    return bool(stems(" ".join(said)) & stems(" ".join([heading, *names])))


def _which(one: Control, names: Mapping[str, Sequence[str]]) -> str | None:
    """The field of ``names`` that ``one`` is; None when it is none of them, or two are as close."""
    for said in one.names:
        if exact := [name for name in names if not NAMELESS.match(name) and words_of(name) == words_of(said)]:
            return exact[0] if len(exact) == 1 else None
    for name in names:  # a date field is the date field that has no name
        nameless = NAMELESS.match(name)
        if nameless is not None and nameless["kind"] == one.kind:
            return name
    for said in one.names:
        if len(close := closest(said, names)) == 1:
            return next(iter(close))
    return None


def _said_by(way: Way, names: Mapping[str, Sequence[str]]) -> str | None:
    target = way.typed.target
    said = [one for one in (target.label, target.name, target.placeholder, target.test_id) if one] if target is not None else []
    return _which(Control(names=said), names)


def _all_known(found: Sequence[str | None], own: PageFields) -> bool:
    """Whether every field of the built form is one of the page's own form, and no two are the same one."""
    has = Counter(cut_name(name) for name in own.names)
    return all(name is not None and count <= has[name] for name, count in Counter(found).items())


def _is_all_of_it(way: Way, built: BuiltForm) -> bool:
    """Whether the form shows all it has: no next step, no tab, nothing folded away, and one press saves it."""
    saves = way.saves.target
    called = " ".join(one for one in (saves.name, saves.text, saves.label) if one) if saves is not None else ""
    if built.unread or not way.ends or _GOES_ON.search(called) or any(_STEP.search(text) for text in built.texts):
        return False
    return all(_ENDS.fullmatch(name) and not _GOES_ON.search(name) for name in built.buttons)


def _is_shown(one: UnusedField, built: BuiltForm, names: Mapping[str, Sequence[str]], item: str) -> bool:
    """Whether the form may show that value without a field to type it into. ``item`` is what the thing is called."""
    if any(_which(shut, names) in (None, one.field) for shut in built.shut) or any(_which(near, names) == one.field for near in built.near):
        return True
    words, nameless = words_of(one.field), NAMELESS.match(one.field)
    for text in built.texts:
        if words <= words_of(text) or (nameless is not None and nameless["kind"] in ("date", "month", "week", "time") and _A_DATE.search(text)):
            return True
        if "date" in words and _A_DATE.search(text):
            return True
        if words & _NAMES_IT and item and " ".join(text.split()).casefold() == item:
            return True
    return False


def _item(opener: str) -> str:
    """What the thing is called: "Edit Car loan" opens "car loan"."""
    return " ".join(_EDIT.sub(" ", opener).split()).casefold()


def _stays(goal: str, tells: set[str]) -> bool:
    """Whether a sentence of ``goal`` that has a word of the field says that it is not changed."""
    for sentence in _SENTENCE.findall(goal):
        said = _IN_QUOTES.sub(" ", sentence)
        if (_NO.search(said) or _AS_IT_IS.search(said)) and tells & _said_in(said):
            return True
    return False


def _said_in(sentence: str) -> set[str]:
    """The words of a sentence of the goal, with those in brackets: "its values (the amount and the rate)"."""
    return stems(sentence.replace("(", " ").replace(")", " "))


def _speaks_of_all(goal: str, of_fields: Sequence[set[str]]) -> bool:
    """Whether ``goal`` says that all the values of the thing are edited, and does not say which these are.

    ``of_fields`` has the words that tell each of its fields from the others.
    """
    says = False
    for whole in _SENTENCE.findall(goal):
        said, named = _IN_QUOTES.sub(" ", whole), sum(1 for words in of_fields if words & _said_in(whole))
        of_all = _ALL.search(said) is not None and _EDIT.search(whole) is not None
        # "Only the amount can be changed", "its values (amount and rate)", "The form has the amount and the rate".
        if named and (_ONLY.search(said) or of_all or (named > 1 and (_EDIT.search(whole) or _FORM.search(said)))):
            return False
        says = says or (of_all and not _NO.search(said) and not _ABOUT_INPUT.search(said))
    return says


def _said_names(fields: Sequence[UnusedField], mask: Callable[[str], str]) -> list[str]:
    """What the fields are called in a sentence, without what a placeholder adds in brackets where that leaves them apart."""
    short = [_ASIDE.sub("", one.field).strip() or one.field for one in fields]
    said: list[str] = []
    for one, name in zip(fields, short, strict=True):
        if nameless := NAMELESS.match(one.field):
            said.append(nameless["what"].removesuffix(" field without a name"))
        else:
            said.append(f'"{_short(name if short.count(name) == 1 else one.field, mask)}"')
    return said


def _short(text: str, mask: Callable[[str], str]) -> str:
    line = " ".join(mask(text).split())
    return line if len(line) <= _MOST_CHARS else line[: _MOST_CHARS - 1] + "…"
