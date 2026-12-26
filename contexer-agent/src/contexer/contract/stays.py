"""Whether a check says that the rows it does not touch stay as they are, and whether a goal says that they change (#404).

What hangs on it (``untouched.py: holds_still``): the page's own value may take the place of another in a draft, and a run may
ask a person instead of having the app repaired. Read where it is not said, that lets an app pass which leaves the other rows
alone though the goal changes them. The other way round costs a flag and at most a repair. So only whole statements count:

- "the other loans stay unchanged", "are not changed", "leaves the others as they were", "does not affect the others";
- "updates only that loan", "only the edited loan changes";
- "changes nothing", "nothing else changes", "no other loan is changed";
- "is not saved";
- of the very row that is asked about, by its name: "the student loan stays as it was".

And only when the thing named is what the list holds: "changes only the selected currency" converts every balance. "Keeps",
"stays" and "not" are in many sentences that say something else ("the other loans keep their balance and get the new
interest"), and a negation before such a statement turns it round.
"""

from __future__ import annotations

import re
from collections.abc import Collection

_WORDS = re.compile(r"[^\W\d_]{2,}")
# What any row may be called, whatever the list holds.
_ANY_ROW = {"row", "item", "entry", "record", "line", "card", "one"}

_CHANGE = r"(?:chang|touch|affect|alter|modif|edit|updat)\w*"
_CHANGES = r"(?:changes?|touche?s?|affects?|alters?|modif(?:y|ies)|edits?|updates?)"
_CHANGED = r"(?:changed|touched|affected|altered|modified|edited|updated)"
_IS_NOT = r"(?:(?:is|are|was|were|has|have|does|do|did|must|may|should|can|could|will|would) (?:not|never|no longer)|(?:is|are|was|were|has|have|does|do|did|must|should|ca|could|wo|would)n['’]t|cannot)"
_AS_BEFORE = (
    r"(?:un(?:changed|touched|affected|modified|edited|altered)|intact|alone|(?:exactly )?as (?:it|they) (?:is|are|was|were)"
    r"|(?:exactly )?the same(?= as (?:before|it|they)\b|\s*(?:$|[.,;:)]|(?:and|while|but|after|when)\b)))"
)
_NOUN = r"(?P<noun>\w+(?: (?!(?:of|for|in|on|to|and|with|by)\b)\w+){0,2})"
# "the other loans", "the rest", "every other saved loan on the page". Not "of the other loans": then it is about their names.
_OTHERS = (
    rf"(?:(?:the|all|any|every|each|both|of) )*(?:others\b|the rest\b(?! of)|(?:other|remaining)\b(?: {_NOUN})?)"
    r"(?: (?:in|on) (?:the|that|this) \w+)?"
)
_THIS = rf"(?:(?:that|this|the (?:edited|changed|selected|chosen|same|clicked|pressed|corrected|updated)) {_NOUN})"
_STARTS = r"(?:^|[.,;:!?(–—] *|\b(?:and|while|but|that|so|then|whereas|where|as|because) )"
# Not "updates only that loan and the loans of the same bank".
_AND_MORE = r"(?:and|or) (?:the|its|their|every|each|all|any|an?|those|these|others?)\b"
_ENDS = rf"(?=\s*(?:$|[.;:!?)–—]|,(?! {_AND_MORE})|(?!{_AND_MORE})(?:and|but|while|when|after|in|on|at)\b))"

_SAID = [
    re.compile(said, re.IGNORECASE)
    for said in (
        rf"{_STARTS}{_OTHERS} (?:stays?|remains?|(?:is|are) (?:still |left |kept )?|(?:must|should|will) (?:stay|remain|be) ?)\s?{_AS_BEFORE}",
        rf"{_STARTS}{_OTHERS} {_IS_NOT}(?: be| been)? {_CHANGE}{_ENDS}",
        rf"\b(?:leav(?:es?|ing)|keep(?:s|ing)?) {_OTHERS} {_AS_BEFORE}",
        rf"\b(?:{_IS_NOT}|not|without|never) {_CHANGE}(?: any(?: of)?)? {_OTHERS}{_ENDS}",
        rf"\b{_CHANGES} (?:only|just) {_THIS}{_ENDS}",
        rf"\b{_CHANGES} {_THIS} only{_ENDS}",
        rf"{_STARTS}(?:only|just) {_THIS} (?:changes|(?:is|are|gets?) {_CHANGED}){_ENDS}",
        rf"\b(?:{_CHANGES}|saves|stores|adds) nothing(?: else)?{_ENDS}",
        rf"{_STARTS}nothing(?: else)?(?: (?:in|on) (?:the|that|this) \w+)? (?:changes|(?:is|gets) (?:{_CHANGED}|saved|stored)){_ENDS}",
        rf"{_STARTS}no other {_NOUN} (?:changes|(?:is|gets) {_CHANGED}){_ENDS}",
        rf"\b{_CHANGES} no other {_NOUN}{_ENDS}",
        rf"\b(?:{_IS_NOT})(?: be)? (?:saved|stored)\b",
    )
]
_NAME = "<name>"
_SAID_OF_ONE = (
    rf"{_STARTS}(?:the )?{_NAME} (?:stays?|remains?|(?:is|are) (?:still |left |kept )?)\s?{_AS_BEFORE}",
    rf"{_STARTS}(?:the )?{_NAME} {_IS_NOT}(?: be| been)? {_CHANGE}{_ENDS}",
    rf"\b(?:leav(?:es?|ing)|keep(?:s|ing)?) (?:the )?{_NAME} {_AS_BEFORE}",
)
# In the same part of the sentence before such a statement: it says the opposite, or only when something else holds.
_TURNED = re.compile(r"\b(?:not|never|no|cannot|without|instead|unless|until|if|longer|neither|nor|rather)\b|n['’]t\b", re.IGNORECASE)
_PART = re.compile(r"[.,;:!?]|\b(?:and|but|while)\b", re.IGNORECASE)
# Said with an exception or a condition it is another statement: "stay the same but show the new rate".
_ONLY_PARTLY = re.compile(
    r"\b(?:until|unless|instead of|twice|except\w*|apart from|other than|besides)\b|\bbut (?:for|its|their|with|the \w+ of)\b"
    r"|\b(?:and|but) (?:get|take|show|have|receive|lose|follow|use)\b",
    re.IGNORECASE,
)

# What one row had goes to another, or is worked out over all of them: then the others do change, whatever else is said.
_GOES_ON = re.compile(
    r"\b(?:mov(?:e|es|ed|ing)|transfer\w*|carr(?:y|ies|ied)|spread\w*|split\w*|divid\w+|pass(?:es|ed)?)\b[^.!?\n]{0,40}\b(?:to|on|over|among|between|across)\b"
    r"|\b(?:goes|added) (?:on )?to\b|\b(?:recalculat|redistribut|recomput)\w*|\bworked out\b"
    r"|\b(?:only|just|to|of|for|from) the next (?!page\b|step\b|time\b)\w+",
    re.IGNORECASE,
)
_MANY = r"(?:all|every|each|both|(?<!no )others?|the rest|remaining)"
# In one part of a sentence that nothing in it turns round.
_ON = r"(?:(?!\b(?:not|leav(?:es?|ing)|keep(?:s|ing)?|without|no|never|nor|and|only|as)\b|n['’]t)[^.,;:!?\n]){0,60}"
_TO_CHANGE = (
    r"(?:sets?|setting|gives?|giving|appl(?:y|ies|ying)|chang(?:es?|ing)|updat(?:es?|ing)|lower(?:s|ing)?|rais(?:es?|ing)|converts?|scales?|adjusts?"
    r"|reduces?|increases?)"
)
_GET_CHANGED = (
    r"(?:gets?|takes?|receives?|loses?|drops?|changes?|follows?|goes|moves?"
    r"|(?:is|are) (?:set|updated|changed|given|lowered|raised|scaled|reduced|increased))"
)
_OTHERS_CHANGE = re.compile(
    rf"\b{_TO_CHANGE}\b{_ON}\b{_MANY}\b|\b{_MANY}(?: \w+){{0,3}} {_GET_CHANGED}\b", re.IGNORECASE
)


def rest_stays(description: str, called: Collection[str] | None = None, row: str = "") -> bool:
    """Whether a check that is described so says that what it does not touch stays as it is, ``row`` among it.

    ``called``: what the list and its rows are called. None while the page was not read: then any thing may be meant.
    """
    said = " ".join(description.split())
    if _ONLY_PARTLY.search(said) or others_change(said, row):
        return False
    # That very row by its name: "the student loan stays as it was". Before the page was read it may be any words.
    name = _spaced(row) or (r"\w+(?: \w+){0,5}" if called is None else "")
    of_the_row = [re.compile(one.replace(_NAME, name), re.IGNORECASE) for one in _SAID_OF_ONE] if name else []
    return any(_is_said(said, found, called) for pattern in [*_SAID, *of_the_row] for found in pattern.finditer(said))


def others_change(text: str, row: str = "") -> bool:
    """Whether ``text``, a goal or what a check is said to prove, says that rows change which nobody acts on, or that ``row`` does."""
    if _GOES_ON.search(text) or _OTHERS_CHANGE.search(text):
        return True
    name = _spaced(row)
    return bool(name) and re.search(rf"\b{_TO_CHANGE}\b{_ON}(?<!\w){name}(?!\w)|(?<!\w){name}(?!\w)(?: \w+){{0,3}} {_GET_CHANGED}\b", text, re.IGNORECASE) is not None


def _spaced(name: str) -> str:
    return r"\s+".join(re.escape(word) for word in name.split())


def _is_said(text: str, found: re.Match[str], called: Collection[str] | None) -> bool:
    before = _PART.split(text[: found.start()])[-1]
    if _TURNED.search(before):
        return False
    noun = found.groupdict().get("noun")
    if not noun or called is None:
        return True
    words = [_one(word) for word in _WORDS.findall(noun)]
    return bool(words) and (words[-1] in _ANY_ROW or words[-1] in {_one(word) for name in called for word in _WORDS.findall(name)})


def _one(word: str) -> str:
    """A word as one of its kind: "Saved loans" holds a "loan"."""
    word = word.casefold()
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word
