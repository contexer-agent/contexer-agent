"""Executable acceptance checks.

A ``Check`` is the machine-verifiable form of an acceptance criterion: a few
interaction steps followed by expectations about the resulting page. Checks
are written before any code exists, handed to the coding agent as a contract,
and executed by a real browser — so pass/fail comes from the running
application, never from a model's opinion of a DOM dump.

The vocabulary is deliberately small and closed. Anything an LLM produces
outside it fails validation and the criterion falls back to judgment, rather
than being half-executed.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Coroutine, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from functools import lru_cache, wraps
from typing import Any, Literal, ParamSpec, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, ValidationInfo, model_validator

from contexer.observer.network import answered_late, stalled
from contexer.oneline import one_line
from contexer.verification.under import ITEM, ITEM_ROLES
from contexer.verification.uploads import upload_value

# Roles accepted by Playwright's ``get_by_role``.
ARIA_ROLES = frozenset(
    {
        "alert", "alertdialog", "application", "article", "banner", "blockquote",
        "button", "caption", "cell", "checkbox", "code", "columnheader", "combobox",
        "complementary", "contentinfo", "definition", "deletion", "dialog",
        "directory", "document", "emphasis", "feed", "figure", "form", "generic",
        "grid", "gridcell", "group", "heading", "img", "insertion", "link", "list",
        "listbox", "listitem", "log", "main", "marquee", "math", "meter", "menu",
        "menubar", "menuitem", "menuitemcheckbox", "menuitemradio", "navigation",
        "none", "note", "option", "paragraph", "presentation", "progressbar",
        "radio", "radiogroup", "region", "row", "rowgroup", "rowheader",
        "scrollbar", "search", "searchbox", "separator", "slider", "spinbutton",
        "status", "strong", "subscript", "superscript", "switch", "tab", "table",
        "tablist", "tabpanel", "term", "textbox", "time", "timer", "toolbar",
        "tooltip", "tree", "treegrid", "treeitem",
    }
)

# Tag names models commonly write where an ARIA role is meant.
_ROLE_ALIASES = {
    "a": "link",
    "anchor": "link",
    "input": "textbox",
    "textarea": "textbox",
    "select": "combobox",
    "dropdown": "combobox",
    "image": "img",
    "nav": "navigation",
    **{f"h{n}": "heading" for n in range(1, 7)},
}

_LOCATOR_KEY_ALIASES = {
    "selector": "css",
    "testid": "test_id",
    "testId": "test_id",
    "data-testid": "test_id",
    "data_testid": "test_id",
}

LOCATOR_STRATEGIES = ("role", "text", "label", "placeholder", "test_id", "css")
# How a key that is a note begins: "_comment", "$schema", "//". Such a key is nobody's misspelling.
NOTE_KEYS = ("_", "$", "//")
# And the words models put beside a step or an expectation to say what it is for. Nothing is dropped with one (#498).
_NOTES = {
    "note", "notes", "comment", "comments", "description", "reason", "reasoning", "why", "rationale", "explanation", "purpose",
    "goal", "covers", "behaviour", "behavior", "id", "step",
}  # fmt: skip
# What says "not" in other languages of checks: in this one, the kind says it.
_NOT = {"negate", "negated", "negative", "not", "invert", "inverted", "inverse"}
# And what says it with ``false``: "expected": false.
_NOT_SO = {"expected", "exists", "exist", "visible", "present", "shown", "displayed", "should", "should_exist", "should_be_visible", "result"}
_SAYS_NOT = {"hidden", "unchecked"}
_OPPOSITE = {"visible": "hidden", "hidden": "visible", "checked": "unchecked", "unchecked": "checked"}
MAX_WAIT_MS = 10_000


class UnreadKey(ValueError):
    """A drafted check has a key that nothing reads."""


def _refuse_unread_keys(data: Any, model: type[BaseModel], what: str, info: ValidationInfo, *also: str) -> None:
    """Refuse a key that ``model`` does not have, in a check that nobody has approved.

    Seen live (#498): ``"negate": true`` beside the error a form must not show when it opens. The word was dropped, and the
    check that was offered for approval said the opposite. One that is saved loads as before: such a key is not in its hash.
    ``"negate": false`` is what the kind says already. Refused, it came back as the opposite kind, which the hint is about.
    """
    if not isinstance(data, dict) or not (info.context or {}).get("drafted"):
        return
    names = [field.alias or name for name, field in model.model_fields.items()]
    known = {*names, *model.model_fields}
    for key, value in data.items():
        word = str(key).lower()
        turns = word.lstrip("_$/") in _NOT  # also when it is written as a note
        if key in known or value is None or (turns and value is False):
            continue
        if not turns and (word.startswith(NOTE_KEYS) or word in _NOTES or word in also):
            continue
        hint = ""
        if turns:
            kind = _OPPOSITE.get(str(data.get("kind")))
            hint = f". To say the opposite use the kind '{kind}'" if kind else ". What must not be there is said with the kind 'hidden'"
        raise UnreadKey(f'"{key}" is not a key of {what}, so it would not be read: its keys are {", ".join(names)}{hint}')


def _says_not(data: Any, *, already: bool = False) -> bool:
    """Whether a key of ``data`` that nothing reads turns around what the rest of it says. ``already``: that is a "not" by
    itself, and ``"visible": false`` beside ``hidden`` is it said twice."""
    if not isinstance(data, dict):
        return False
    words = {str(key).lower().lstrip("_$/"): value for key, value in data.items()}
    turned = any(word in _NOT and value is not None and value is not False for word, value in words.items())
    return turned or (not already and any(word in _NOT_SO and value is False for word, value in words.items()))


def lost_its_not(raw: Any, check: Check) -> bool:
    """Whether ``check``, which came back for ``raw``, still expects what a "negate" of ``raw`` had turned around (#498).

    A model that is told of such a key may leave out the word and nothing else. The check is valid then, and says the opposite.
    """
    said = raw.get("expect") if isinstance(raw, dict) else None
    if not isinstance(said, list):
        return False
    for one in said:
        try:
            expectation = Expectation.model_validate(one)  # as a saved one is read: without the key
        except ValidationError:
            continue
        already = expectation.kind in _SAYS_NOT or expectation.max == 0
        if expectation in check.expect and any(_says_not(part, already=already) for part in (raw, one)):
            return True
    return False


class Locator(BaseModel):
    """How to find an element: exactly one strategy (``name`` refines ``role``), and what it is inside.

    ``within`` is another locator, one level deep: the one element this one is looked for in (#308). A key
    this model does not have is refused, by name. It used to be ignored, and a target says which element is
    meant: a draft that scoped every click to its card was approved, and replayed, without the scope.

    ``under`` belongs to a ``within`` that names one item of a list: the heading the item is under, for a page that
    has an item of that name in two lists (#350; ``under.py``). The role ``item`` is for a ``within`` alone, always with its
    ``under``: the item of that name whether the page has it as a list item or as plain blocks (#437; ``anyitem.py``).
    """

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    # How the page spells the name, when its words sit in neighbouring elements: found by the replay, never
    # written to a contract and no part of what is approved (#313).
    _spelled: re.Pattern[str] | None = PrivateAttr(default=None)
    # Set by the replay too, and in no hash: only what is called exactly that is meant (#437).
    _whole: bool = PrivateAttr(default=False)

    role: str | None = None
    name: str | None = None
    text: str | None = None
    label: str | None = None
    placeholder: str | None = None
    test_id: str | None = None
    css: str | None = None
    within: Locator | None = None
    under: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_keys(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalized = {_LOCATOR_KEY_ALIASES.get(k, k): v for k, v in data.items()}
        unknown = [str(k) for k in normalized if k not in cls.model_fields and not str(k).startswith(NOTE_KEYS)]
        if unknown:
            raise ValueError(
                f'"{unknown[0]}" is not a key of a target: its keys are {", ".join(cls.model_fields)}. '
                'To say which of several elements is meant, name the one it is inside with "within"'
            )
        role = normalized.get("role")
        if isinstance(role, str):
            role = role.strip().lower()
            normalized["role"] = _ROLE_ALIASES.get(role, role)
        return normalized

    @model_validator(mode="after")
    def _exactly_one_strategy(self) -> Locator:
        chosen = [s for s in LOCATOR_STRATEGIES if getattr(self, s)]
        if len(chosen) != 1:
            raise ValueError(f"locator needs exactly one of {LOCATOR_STRATEGIES}, got {chosen or 'none'}")
        if self.name and not self.role:
            raise ValueError("'name' is only valid together with 'role'")
        if self.role == ITEM and not (self.name and self.under):
            raise ValueError("an 'item' is the 'within' of a target, and takes its 'name' and 'under', the heading of its list")
        if self.role and self.role != ITEM and self.role not in ARIA_ROLES:
            raise ValueError(f"unknown ARIA role '{self.role}'")
        if self.within is not None and self.within.within is not None:
            raise ValueError("'within' is one level deep: the element a target is inside has no 'within' of its own")
        if self.under is not None:
            self.under = " ".join(self.under.split())
            if not (self.under and self.name and self.role in (*ITEM_ROLES, ITEM)):
                raise ValueError(f"'under' takes the text of a heading, beside the 'name' of one item: a {', '.join((*ITEM_ROLES, ITEM))}")
        return self

    def describe(self) -> str:
        """``button "Mark applied" in article "Card 2"``: what is looked for and, with ``within``, where."""
        if self.within is None:
            return self.alone()
        return f"{self.alone()} in {self.within.as_a_place()}"

    def as_a_place(self) -> str:
        """This element as another one is said to be in it: ``listitem "Milk"``, ``the item "Car loan" under "Saved loans"``."""
        return f"the {self.alone()}" if self.role == ITEM else self.alone().removeprefix("any ")

    def alone(self) -> str:
        """What is looked for, without where."""
        if self.role:
            under = f' under "{self.under}"' if self.under else ""
            return f'{self.role} "{self.name}"{under}' if self.name else f"any {self.role}"
        if self.text:
            return f'text "{self.text}"'
        if self.label:
            return f'field labelled "{self.label}"'
        if self.placeholder:
            return f'field with placeholder "{self.placeholder}"'
        if self.test_id:
            return f'[data-testid="{self.test_id}"]'
        return f"css `{self.css}`"

    def bare(self) -> Locator:
        """The same item wherever it is on the page: without its ``under``."""
        return self.model_copy(update={"under": None})

    def refuse_under(self) -> None:
        """A target is not ``under`` a heading itself: that says which item a target is inside."""
        if self.under is not None:
            raise ValueError("'under' says which item a target is inside: it goes in the 'within' of the target")


StepAction = Literal[
    "click", "fill", "press", "select", "check", "uncheck", "hover", "wait", "goto", "accept_dialog", "dismiss_dialog",
    "request", "upload",
]  # fmt: skip
# Steps that answer the browser dialog (confirm, alert, prompt) the NEXT step opens. They act on nothing themselves.
DIALOG_ACTIONS = {"accept_dialog": "accept", "dismiss_dialog": "dismiss"}
UNANSWERED_DIALOG = "dismissed: no step of the check answered it"

_TARGET_REQUIRED = {"click", "fill", "select", "check", "uncheck", "hover", "upload"}
_VALUE_REQUIRED = {"fill", "select", "press", "wait", "goto", "request", "upload"}
# An `upload` step sets a file input (its target) to a file of the project: the value is that file's path
# from the project root. What the path may be, and why, is in verification/uploads.py.
# A `request` step asks the app one thing over HTTP, with the session the check has: "GET /api/notes".
# A path of the app and nothing else: no host, so it cannot be sent anywhere but the app under test, and
# no ${NAME}, so a secret is never put in an address.
REQUEST_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
_REQUEST = re.compile(r"^(?P<method>[A-Za-z]+) (?P<path>/(?!/)[^\s\\${}]*)$")


def request_parts(value: str) -> tuple[str, str]:
    """The method and the path of a ``request`` step's value, or ValueError."""
    match = _REQUEST.match(value.strip())
    if match is None or match["method"].upper() not in REQUEST_METHODS:
        raise ValueError(
            f"'request' value must be a method ({', '.join(REQUEST_METHODS)}), a space and a path of the app "
            'starting with one "/", for example "GET /api/notes"'
        )
    return match["method"].upper(), match["path"]


class Step(BaseModel):
    """A single user interaction performed before expectations are evaluated."""

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    action: StepAction
    target: Locator | None = None
    value: str | None = None
    # `click` of a role and a name: only the one called exactly that. "Save loan" of another form is not taken for "Save".
    exactly: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _within_is_the_target_s(cls, data: Any) -> Any:
        """``within`` beside the target is read as the target's own: what a model meant is not dropped (#308)."""
        if not isinstance(data, dict) or data.get("within") is None:
            return data
        rest = {k: v for k, v in data.items() if k != "within"}
        target = rest.get("target")
        if isinstance(target, Locator):
            target = target.model_dump(exclude_none=True)
        if not isinstance(target, dict):
            raise ValueError("'within' says where the target is: this step has no target")
        if target.get("within") is not None:
            raise ValueError("'within' is given twice: say it once, in the target")
        return {**rest, "target": {**target, "within": data["within"]}}

    @model_validator(mode="before")
    @classmethod
    def _keys_are_read(cls, data: Any, info: ValidationInfo) -> Any:
        _refuse_unread_keys(data, cls, "a step", info, "within")
        return data

    @model_validator(mode="after")
    def _validate_shape(self) -> Step:
        if self.action in _TARGET_REQUIRED and self.target is None:
            raise ValueError(f"'{self.action}' needs a target")
        if self.target is not None:
            self.target.refuse_under()
        self.exactly = self.exactly or None  # false says nothing, and is in no hash
        if self.exactly and not (self.action == "click" and self.target is not None and self.target.role and self.target.name and self.target.within is None):
            raise ValueError("'exactly' belongs to a 'click' on a role and a name on the whole page")
        if self.action in _VALUE_REQUIRED and self.value is None:
            raise ValueError(f"'{self.action}' needs a value")
        if self.action == "wait":
            assert self.value is not None
            if not self.value.strip().isdigit() or int(self.value) > MAX_WAIT_MS:
                raise ValueError(f"'wait' value must be milliseconds between 0 and {MAX_WAIT_MS}")
        if self.action == "request":
            assert self.value is not None
            self.value = " ".join(request_parts(self.value))
        if self.action == "upload":
            assert self.value is not None
            self.value = upload_value(self.value)
        return self

    def describe(self) -> str:
        target = self.target.describe() if self.target else ""
        if self.action == "fill":
            return f'fill {target} with "{self.value}"'
        if self.action == "select":
            return f'select "{self.value}" in {target}'
        if self.action == "press":
            return f"press {self.value}" + (f" in {target}" if target else "")
        if self.action == "wait":
            return f"wait {self.value}ms"
        if self.action == "goto":
            return f"go to {self.value}"
        if self.action == "request":
            return f"request {self.value}"
        if self.action == "upload":
            return f"upload {self.value} to {target}"
        if self.action in DIALOG_ACTIONS:
            return f"{DIALOG_ACTIONS[self.action]} the dialog the next step opens"
        return f"{self.action} {target}{' (the one called exactly that)' if self.exactly else ''}"


ExpectKind = Literal[
    "visible", "hidden", "checked", "unchecked", "count", "text", "value", "attribute", "css", "url", "title",
    "no_errors", "status", "body", "order",
]
# An `order` expectation: what the items are compared by, and which way they run. Neighbours that are equal
# are in order either way.
OrderBy = Literal["text", "number", "date"]
OrderDirection = Literal["ascending", "descending"]
_DIRECTION_ALIASES = {"asc": "ascending", "desc": "descending"}

_NEEDS_TARGET = {"visible", "hidden", "checked", "unchecked", "count", "text", "value", "attribute", "css", "order"}
_TRUTHY = {"", "true", "checked", "on", "1", "yes"}
_NEEDS_COMPARATOR = {"text", "value", "attribute", "css", "url", "title", "status", "body"}
# What the last `request` step was answered with. There is no "before" to compare it with.
RESPONSE_KINDS = {"status", "body"}
# The fields each kind reads. What else is written in one is not looked at: refused in a new check, named in an old one (#427).
_COMPARATORS = ("equals", "contains", "matches", "changed")
_READ_BY: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("visible", "hidden", "checked", "unchecked"), ("target",)),
    "count": ("target", "min", "max"),
    **dict.fromkeys(("text", "value"), ("target", *_COMPARATORS)),
    "attribute": ("target", "attribute", *_COMPARATORS),
    "css": ("target", "css_property", *_COMPARATORS),
    "order": ("target", "attribute"),
    **dict.fromkeys(("url", "title", "status", "body"), _COMPARATORS),
    "no_errors": (),
}
# The kind that does read a field, for whoever wrote it in another.
_READ_IN = {
    **dict.fromkeys(_COMPARATORS, "use 'text' for what an element shows"), "min": "it belongs to 'count'", "max": "it belongs to 'count'",
    "attribute": "it belongs to 'attribute'", "css_property": "it belongs to 'css'", "target": "use 'text' for what an element shows",
}  # fmt: skip
_WRITTEN_AS = {"css_property": "property"}
_INSTEAD = {
    **dict.fromkeys(("checked", "unchecked"), "'checked' says that the box is ticked and 'unchecked' that it is not"),
    "count": "min and max say how many there are, and 'text' says what one of them shows",
}
# The ``context`` to validate a check with that nobody has approved: such a field is refused then.
DRAFTED = {"drafted": True}


class Expectation(BaseModel):
    """An assertion about the page after the steps ran.

    Comparators combine with AND. ``contains`` is case-insensitive and
    whitespace-normalised; ``equals`` is exact after whitespace normalisation;
    ``matches`` is a regular expression; ``changed`` compares against the value
    read on the page the steps begin on, before the first that does something.
    """

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True, populate_by_name=True)

    kind: ExpectKind
    target: Locator | None = None
    attribute: str | None = None
    css_property: str | None = Field(default=None, alias="property")
    equals: str | None = None
    contains: str | None = None
    matches: str | None = None
    changed: bool | None = None
    min: int | None = None
    max: int | None = None
    # `order` only: what every element the target matches is compared by, and which way the list runs. With
    # `attribute`, that attribute of each element is read in place of its text.
    by: OrderBy | None = None
    direction: OrderDirection | None = None
    # `order` only: the target is ONE item then, and stands before this other one, whatever the two say (#579). None
    # in a contract without it, which keeps its hash.
    before: Locator | None = None
    # `count` only: the count is taken inside every element this matches, and must hold in each of them. For
    # every other kind, where the target is belongs to the target (`Locator.within`: the ONE element it is
    # in), and a `within` written here is moved there. A count's is kept here and nowhere else: one written in
    # its target is moved here (#308).
    within: Locator | None = None
    # `hidden` of a role and a name only: the one called exactly that is meant, and an older element whose longer name
    # holds it is not in the way (runner.py: _held_before, #346). Never False: a contract without it keeps its hash.
    exactly: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _short_directions(cls, data: Any) -> Any:
        """``asc`` and ``desc`` are what models write; the language says the whole word."""
        if isinstance(data, dict) and isinstance(data.get("direction"), str):
            said = data["direction"].strip().lower()
            return {**data, "direction": _DIRECTION_ALIASES.get(said, said)}
        return data

    @model_validator(mode="before")
    @classmethod
    def _checked_attribute_means_state(cls, data: Any) -> Any:
        """``attribute "checked"`` only reflects the initial markup, never a user's click.

        Models reach for it to say "the box is ticked"; read it as the live state.
        """
        if (
            isinstance(data, dict)
            and data.get("kind") == "attribute"
            and str(data.get("attribute", "")).lower() == "checked"
            and data.get("changed") is None
            and data.get("contains") is None
            and data.get("matches") is None
        ):
            wanted = str(data.get("equals", "true")).strip().lower()
            state = {"kind": "checked" if wanted in _TRUTHY else "unchecked", "target": data.get("target")}
            return {**state, "within": data["within"]} if data.get("within") is not None else state
        return data

    @model_validator(mode="before")  # the last one is the first that runs: the one above drops what it does not need
    @classmethod
    def _keys_are_read(cls, data: Any, info: ValidationInfo) -> Any:
        _refuse_unread_keys(data, cls, "an expectation", info)
        return data

    def _not_read(self) -> list[str]:
        """The fields that are written here and that nothing reads: the check passes whatever they say."""
        read = _READ_BY[self.kind]
        return [name for name in _READ_IN if name not in read and getattr(self, name) is not None]

    @model_validator(mode="after")
    def _validate_shape(self) -> Expectation:
        if self.kind in _NEEDS_TARGET and self.target is None:
            raise ValueError(f"'{self.kind}' expectation needs a target")
        self._one_place_for_within()
        if self.target is not None:
            self.target.refuse_under()
        if self.kind == "attribute" and not self.attribute:
            raise ValueError("'attribute' expectation needs an attribute name")
        if self.kind == "css" and not self.css_property:
            raise ValueError("'css' expectation needs a property")
        if self.kind in _NEEDS_COMPARATOR and not self.has_comparator:
            raise ValueError(f"'{self.kind}' expectation needs equals, contains, matches, or changed")
        if self.kind in RESPONSE_KINDS and (self.changed is not None or self.target is not None):
            raise ValueError(f"'{self.kind}' is about the response to a request step: it takes equals, contains or matches only")
        if self.kind == "count":
            if self.min is None and self.max is None:
                raise ValueError("'count' expectation needs min or max")
            if self.min is not None and self.max is not None and self.min > self.max:
                raise ValueError("'count' min is greater than max")
        if self.kind == "order":
            if self.has_comparator:
                raise ValueError("'order' takes no equals, contains, matches or changed: it compares the items with each other")
            if self.min is not None or self.max is not None:
                raise ValueError("min and max belong to 'count', not to 'order'")
            if self.before is not None:
                self._one_before_another(self.before)
            else:
                self.by = self.by or "text"
                self.direction = self.direction or "ascending"
        elif self.by is not None or self.direction is not None:
            raise ValueError(f"'by' and 'direction' belong to 'order': a '{self.kind}' expectation has no use for them")
        elif self.before is not None:
            raise ValueError(f"'before' belongs to 'order': a '{self.kind}' expectation has no use for it")
        self.exactly = self.exactly or None
        if self.exactly and not (self.kind == "hidden" and self.target is not None and self.target.role and self.target.name and self.target.within is None):
            raise ValueError("'exactly' belongs to a 'hidden' expectation of a role and a name on the whole page")
        if self.matches is not None:
            try:
                re.compile(self.matches)
            except re.error as exc:
                raise ValueError(f"invalid regex {self.matches!r}: {exc}") from exc
        return self

    @model_validator(mode="after")
    def _refuse_what_is_not_read(self, info: ValidationInfo) -> Expectation:
        """In a check that is drafted or approved now. One that was approved before loads, and its line says what is not checked."""
        unread = self._not_read()
        if unread and (info.context or {}).get("drafted"):
            hint = (_INSTEAD.get(self.kind) if unread[0] in _COMPARATORS else None) or _READ_IN[unread[0]]
            named = " and ".join(_WRITTEN_AS.get(name, name) for name in unread)
            raise ValueError(f"a '{self.kind}' expectation has no use for {named}, so that would not be checked: {hint}")
        return self

    def _one_before_another(self, before: Locator) -> None:
        """Two items and nothing else: where they stand is all that is looked at."""
        if self.by is not None or self.direction is not None or self.attribute is not None:
            raise ValueError("'before' puts one item before another: it takes no 'by', 'direction' or 'attribute', which compare what a whole list says")
        before.refuse_under()
        if before == self.target:
            raise ValueError("'before' names the target itself: it takes the other item, the one that comes after")
        if self.target is not None and self.target.role and (self.target.role, self.target.within) == (before.role, before.within):
            if not (self.target.name and before.name):
                raise ValueError(f"a {before.role} with no name is every {before.role} there: 'before' takes two items, so give each of them its name")

    def _one_place_for_within(self) -> None:
        """A count's ``within`` is its own, every other kind's is its target's, and that of ``before`` too; given in both places it is refused."""
        inner = (self.target.within if self.target is not None else None) or (self.before.within if self.before is not None else None)
        if self.within is not None and inner is not None:
            raise ValueError("'within' is given twice: beside the target and in it. Say it once")
        if self.within is not None and self.within.within is not None:
            raise ValueError("'within' is one level deep: the element a target is inside has no 'within' of its own")
        if self.kind == "count":
            if self.target is not None and inner is not None:
                self.within, self.target = inner, self.target.model_copy(update={"within": None})
        elif self.within is not None:
            if self.target is None:
                raise ValueError(f"'within' says where the target is: a '{self.kind}' expectation has no target")
            if self.before is not None:
                self.before = self.before.model_copy(update={"within": self.within})
            self.target, self.within = self.target.model_copy(update={"within": self.within}), None

    @property
    def has_comparator(self) -> bool:
        return any(v is not None for v in (self.equals, self.contains, self.matches, self.changed))

    def holds_on_a_blank_page(self) -> bool:
        """Whether a page that has not drawn its data yet satisfies this: it is judged when the page is done (#325).

        "is hidden", "at most 2", "is not ticked", a text that is empty or does not say something. A `changed` has its
        own wait for what was there before (#420), and a `status` is no text of the page.
        """
        if self.kind == "count":
            return not self.min
        if self.kind in ("hidden", "unchecked"):
            return True
        return self.kind in _NEEDS_COMPARATOR - RESPONSE_KINDS and self.changed is None and self.compare("")

    def compare(self, actual: str | None, before: str | None = None) -> bool:
        """Apply this expectation's comparators to an observed value."""
        if actual is None:
            # Only "changed" can hold for an absent value (it disappeared).
            return self.changed is True and before is not None and not any(
                v is not None for v in (self.equals, self.contains, self.matches)
            )
        normalized = " ".join(actual.split())
        if self.equals is not None and normalized != " ".join(self.equals.split()):
            return False
        if self.contains is not None and " ".join(self.contains.split()).lower() not in normalized.lower():
            return False
        if self.matches is not None and re.search(self.matches, actual) is None:
            return False
        if self.changed is not None and (actual != before) != self.changed:
            return False
        return True

    def describe(self) -> str:
        unread = self._not_read()
        if not unread:
            return self._what_is_checked()
        parts = [self._describe_comparators()] if unread[0] in _COMPARATORS else []  # a kind reads all four or none
        for name in unread:
            if name == "target" and self.target is not None:
                parts.append(self.target.describe())
            elif name not in _COMPARATORS:
                parts.append(f"{_WRITTEN_AS.get(name, name)} {getattr(self, name)}")
        return f"{self._what_is_checked()} (not checked: {' and '.join(parts)})"

    def _what_is_checked(self) -> str:
        target = self.target.describe() if self.target else ""
        if self.kind == "visible":
            return f"{target} is visible"
        if self.kind == "hidden":
            return f"{target} is hidden or absent{' (the one called exactly that)' if self.exactly else ''}"
        if self.kind == "checked":
            return f"{target} is checked"
        if self.kind == "unchecked":
            return f"{target} is not checked"
        if self.kind == "no_errors":
            return "no uncaught exceptions, console errors or failed requests to the app"
        if self.kind == "count":
            if self.min is not None and self.max is not None:
                bound = f"between {self.min} and {self.max}" if self.min != self.max else f"exactly {self.min}"
            elif self.min is not None:
                bound = f"at least {self.min}"
            else:
                bound = f"at most {self.max}"
            if self.within is not None:
                return f"{bound} × {target} in {'' if self.within.role == ITEM else 'each '}{self.within.as_a_place()}"
            return f"{bound} × {target}"
        if self.before is not None:
            return f"{target} stands before {self.before.describe()}"
        if self.kind == "order":
            read = f'attribute "{self.attribute}" of {target}' if self.attribute else target
            return f"{read} in {self.direction} order by {self.by}"
        subject = {
            "text": f"text of {target}",
            "value": f"value of {target}",
            "attribute": f'attribute "{self.attribute}" of {target}',
            "css": f'css "{self.css_property}" of {target}',
            "url": "page URL",
            "title": "page title",
            "status": "status of the response",
            "body": "body of the response",
        }[self.kind]
        return f"{subject} {self._describe_comparators()}"

    def _describe_comparators(self) -> str:
        parts: list[str] = []
        if self.equals is not None:
            parts.append(f'equals "{self.equals}"')
        if self.contains is not None:
            parts.append(f'contains "{self.contains}"')
        if self.matches is not None:
            parts.append(f"matches /{self.matches}/")
        if self.changed is not None:
            parts.append("changes" if self.changed else "stays the same")
        return " and ".join(parts)


_P = ParamSpec("_P")
_T = TypeVar("_T")

# The secrets known to whatever is under way: a replay (`runner.py`), an agent's work (`crew/base.py`), a whole run
# (`graph/engine.py`). Each adds the list it has, and the lists are read when a text is masked, because a password
# typed later joins one.
_KNOWN_SECRETS: ContextVar[tuple[Sequence[str], ...]] = ContextVar("known_secrets", default=())


def masked_first(text: str) -> str:
    """``text`` with every secret masked, for code that is about to cut it.

    A result, a prompt and a log line are masked when they are finished, and by then a secret that began before the
    cut is no longer whole: its first characters matched nothing and were shown. Whatever cuts a text from a
    page, a file or a program's output calls this before it does. The keys and tokens in the environment and
    key-shaped text are masked always; the other secrets are those of every ``masking`` this runs inside.
    """
    return mask_here()(text)


def mask_here() -> Callable[[str], str]:
    """``masked_first`` as it is here, for code that runs elsewhere: an event of the page has no context of ours."""
    known = _KNOWN_SECRETS.get()

    def mask(text: str) -> str:
        from contexer.crew.transcript import Masker  # the masker is a helper used from below (decision 0004)

        # All the values at once, the longest first: one after the other, a value that is the start of another
        # one would leave the rest of that one behind.
        return Masker([value for values in known for value in values]).text(text)

    return mask


@contextmanager
def masking(secrets: Sequence[str]) -> Iterator[None]:
    """``masked_first`` masks ``secrets`` too inside this block, with what it masks around it."""
    before = _KNOWN_SECRETS.set((*_KNOWN_SECRETS.get(), secrets))
    try:
        yield
    finally:
        _KNOWN_SECRETS.reset(before)


def knows_secrets(agent: Callable[_P, Coroutine[Any, Any, _T]]) -> Callable[_P, Coroutine[Any, Any, _T]]:
    """An agent's function that is given ``secrets=``: they are masked while it writes its task too, before it runs."""

    @wraps(agent)
    async def run(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        with masking(cast("Sequence[str]", kwargs.get("secrets") or ())):
            return await agent(*args, **kwargs)

    return run


# How much of one item's text an `order` or a `count` with `within` shows in what it saw.
MAX_ITEM_SHOWN = 80
_NUMBER = re.compile(r"[-\u2212]?\d[\d,]*(?:\.\d+)?|[-\u2212]?\.\d+")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?")
_MONTHS = {
    name: number
    for number, names in enumerate(
        ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1
    )
    for name in (names, names[:3])
}
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_MONTH_DAY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


def count_option(name: str) -> str:
    """The expectation that says a select offers the option ``name``, as it is written in a check (#284).

    An option of a select is never ``visible`` (the browser draws the open list outside the page), so "the select
    has this option" is said by counting it: a count needs nothing to be seen, and no step to open the list.
    """
    return json.dumps({"kind": "count", "target": {"role": "option", "name": name}, "min": 1}, ensure_ascii=False)


WORD_CHAR = "A-Za-z0-9"


def word_edges(name: str) -> tuple[str, str]:
    """What stands before and after ``name`` in a pattern, so that it neither starts nor ends inside a word; '' at an end
    of the name that is no letter or digit."""
    said = name.strip()
    before = f"(?<![{WORD_CHAR}])" if re.match(f"[{WORD_CHAR}]", said) else ""
    return before, f"(?![{WORD_CHAR}])" if re.search(f"[{WORD_CHAR}]$", said) else ""


def for_the_browser(text: str) -> str:
    """``text`` as it is, in a pattern that Playwright may write into a selector.

    It stands there between two slashes and none inside it is escaped, so a name with a date ("Dentist 12/25/2026")
    ended the pattern early, and the check failed whatever the app did (#475). Python reads the escaped one the same.
    """
    return re.escape(text).replace("/", r"\/")


def whole_words(name: str) -> re.Pattern[str]:
    """``name`` as a part of a longer name that neither starts nor ends inside a word, whatever the case and spacing.

    Seen in a live run (#298): ``button "Save Frontend Developer 2" is visible`` passed on a button named
    "Unsave Frontend Developer 2" while Unsave did nothing. A part of a name is still enough ("Delete" finds
    "Delete Buy milk", "dark mode" finds "Toggle dark mode"), but not a part of a word: "Save" is not "Saved"
    and "item 1" is not "item 10". An end of the name that is no letter or digit ("×", "+ Add") is matched as it
    is, and so is a script whose words are not letters and digits of this alphabet.
    """
    before, after = word_edges(name)
    body = r"\s+".join(for_the_browser(part) for part in name.split())
    return re.compile(f"{before}{body}{after}", re.IGNORECASE)


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def holds(target: Locator, said: str) -> bool:
    """Whether an element that says ``said`` is found by ``target``: a role's name as whole words, a text as any part, whatever the case.

    The rule ``runner.py: _locate`` gives the browser, for code that reads a check with no page (#321). A target
    with neither a text nor a name holds nothing: it is not found by what an element says.
    """
    if target.role:
        return bool(target.name) and whole_words(target.name or "").search(said) is not None
    text = " ".join((target.text or "").split()).lower()
    return bool(text) and text in " ".join(said.split()).lower()


def only_by_name(target: Locator, said: str, item: str, typed: Sequence[str]) -> bool:
    """Whether an element that says ``said`` holds what ``target`` looks for only in the name ``typed`` gave its item (#321).

    It has to show all of a text the check typed for the item, as it was typed: "Delete star-two gamma" is a button
    "Star" only by the name "star-two gamma". "☆ Star" in the item "Star the report" shares a word with the name and
    is the app's own, and so is an element that says the target and nothing else. Of texts inside one another the
    longest is the name; the word that is looked for, typed alone, is no name.
    """
    wanted, flat = _folded(target.name or target.text or ""), " ".join(said.split())
    name = _folded(item)
    values = [value for value in (" ".join(v.split()) for v in typed) if _folded(value) != wanted and _folded(value) in name and holds(target, value)]
    whole = [value for value in values if not any(value != other and _folded(value) in _folded(other) for other in values)]
    if not holds(target, said) or target.role and _folded(said).startswith(f"{wanted} "):
        return False  # "Star report" on a button is "Star" and what it stars, as much as the item's name
    return any((rest := re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", " ", flat)) != flat and not holds(target, rest) for value in whole)


def show_item(text: str) -> str:
    """One item's text as evidence shows it: on one line, in quotes, cut at ``MAX_ITEM_SHOWN`` characters."""
    flat = " ".join(masked_first(text).split())
    return f'"{flat[:MAX_ITEM_SHOWN].rstrip()}…"' if len(flat) > MAX_ITEM_SHOWN else f'"{flat}"'


def _number_in(text: str) -> float | None:
    """The first number in ``text``: "$1,200.50" is 1200.5 and "3 left" is 3."""
    found = _NUMBER.search(text)
    if found is None:
        return None
    try:
        return float(found.group().replace(",", "").replace("\u2212", "-"))
    except ValueError:
        return None


def _date_in(text: str) -> datetime | None:
    """The first date in ``text``, when it is written one of the ways that can be read only one way.

    ``2026-12-01`` with or without a time, ``1 Dec 2026`` and ``December 1, 2026`` (English month names).
    ``01/12/2026`` is not read: it is the first of December to one reader and the twelfth of January to another.
    A time zone is not read either: the times of one list are taken to be in one zone.
    """
    try:
        iso = _ISO_DATE.search(text)
        if iso is not None:
            return datetime.fromisoformat(iso.group().replace(" ", "T"))
        for pattern, day, month in ((_DAY_MONTH, 1, 2), (_MONTH_DAY, 2, 1)):
            found = pattern.search(text)
            if found is not None and found.group(month).lower() in _MONTHS:
                return datetime(int(found.group(3)), _MONTHS[found.group(month).lower()], int(found.group(day)))
    except ValueError:  # the thirtieth of February
        return None
    return None


def order_problem(values: list[str], by: str, direction: str) -> str:
    """Why ``values`` are not in order, naming the first item that breaks it; '' when they are in order.

    ``text`` compares without case and with spaces normalised, character by character (not by a language's
    alphabet). ``number`` and ``date`` read the first number or date in each item, and an item with none is
    a problem: it has no place in the order. Neighbours that are equal are in order.
    """
    total = len(values)
    keys: list[Any] = []
    for position, value in enumerate(values, 1):
        key: Any
        if by == "number":
            key = _number_in(value)
        elif by == "date":
            key = _date_in(value)
        else:
            key = " ".join(value.split()).casefold()
        if key is None:
            what = "a number" if by == "number" else "a date this can read"
            return f"item {position} of {total} {show_item(value)} is not {what}"
        keys.append(key)
    for position in range(1, total):
        earlier, later = keys[position - 1], keys[position]
        if (earlier > later) if direction == "ascending" else (earlier < later):
            return f"out of order at item {position + 1} of {total}: {show_item(values[position - 1])} then {show_item(values[position])}"
    return ""


_DATA_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
DATA_NAME_RULE = "lower case letters, digits and dashes, at most 40 characters, such as no-reports"


def valid_data_name(name: str) -> bool:
    """Whether ``name`` can name starting data: in ``[app.data]`` of contexer.toml and in a check's ``"data"``."""
    return len(name) <= 40 and _DATA_NAME.fullmatch(name) is not None


class Check(BaseModel):
    """Steps to perform, then expectations that must all hold.

    ``login``: ``None`` follows the project (signed in when ``[auth]`` is
    configured), ``False`` runs signed out (e.g. "the dashboard redirects
    anonymous visitors"), ``True`` requires a signed-in session.
    """

    model_config = ConfigDict(extra="ignore")

    steps: list[Step] = Field(default_factory=list)
    expect: list[Expectation] = Field(min_length=1)
    login: bool | None = None
    # The starting data this check runs from, by its name under ``[app.data]`` in contexer.toml. Its command
    # runs before the check INSTEAD of ``[app] reset``, not after it: the named data is a whole starting
    # state ("an account with no reports"), and a state that was "the default, then this" would depend on
    # what the default leaves behind and cost two commands a check. A command that needs the default first
    # can run it itself (``npm run db:reset && npm run db:empty``). ``None``: the default reset, as before.
    data: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _keys_are_read(cls, data: Any, info: ValidationInfo) -> Any:
        _refuse_unread_keys(data, cls, "a check", info, "name", "title", "verification_method")  # the draft's own words for it, said again
        return data

    @model_validator(mode="after")
    def _data_is_a_name(self) -> Check:
        if self.data is not None and not valid_data_name(self.data):
            raise ValueError(f'"data" is the name of starting data the project defines: {DATA_NAME_RULE}')
        return self

    def describe_lines(self) -> list[str]:
        lines = ["as:     signed-out visitor"] if self.login is False else []
        if self.data is not None:
            lines.append(f"data:   {self.data}")
        lines.extend(f"do:     {s.describe()}" for s in self.steps)
        lines.extend(f"expect: {e.describe()}" for e in self.expect)
        return lines

    def secrets(self) -> list[str]:
        """Environment variables this check reads through ``${NAME}`` placeholders."""
        names: list[str] = []
        for step in self.steps:
            names.extend(_SECRET.findall(step.value or ""))
        return list(dict.fromkeys(names))


_SECRET = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class MissingSecretError(ValueError):
    """A ``${NAME}`` placeholder refers to an environment variable that is not set."""


class SecretNotAllowedError(MissingSecretError):
    """A ``${NAME}`` placeholder names an environment variable a check may not read."""


# Checks are also written by models, from goals that can come from an issue, and by the Tester while it reads
# a page. A check that could read any variable could type a model key or a repository token into the page, or
# put it in an address. So only these are expanded from the real environment: names that start with the
# prefix, and the names the project's own sign-in steps use (added by ``allow_secret_names``).
TEST_SECRET_PREFIX = "CONTEXER_TEST_"
_allowed_secret_names: set[str] = set()


def allow_secret_names(names: Iterable[str]) -> None:
    """Let checks read these environment variables: the ones ``[auth]`` in contexer.toml names."""
    _allowed_secret_names.update(names)


def _never_typed(name: str) -> bool:
    """Contexer's own credentials: repository tokens, model keys, tracing keys.

    ``contexer.toml`` is part of a pull request in the gate job, where the repository token is in the
    environment. A sign-in step that names it would type it into the app that pull request serves.
    """
    from contexer.llm.catalog import PROVIDERS
    from contexer.procutil import REPOSITORY_TOKENS

    return name in REPOSITORY_TOKENS or name.startswith("LANGFUSE_") or any(name == p.key_env for p in PROVIDERS)


def secret_allowed(name: str) -> bool:
    if name.startswith(TEST_SECRET_PREFIX):
        return True
    return name in _allowed_secret_names and not _never_typed(name)


def expand_secrets(value: str, env: dict[str, str] | None = None) -> str:
    """Replace ``${NAME}`` with the environment variable's value (never stored in contracts).

    Against the real environment only the allowed names are read (see ``allow_secret_names``), and a name the
    project's .env sets is found there too (``config/project.py: for_a_sign_in``). A mapping passed in is the
    caller's own and is used as it is.
    """
    from contexer.config.project import for_a_sign_in  # imports this module

    source = for_a_sign_in() if env is None else env

    def lookup(match: re.Match[str]) -> str:
        name = match.group(1)
        if env is None and not secret_allowed(name):
            raise SecretNotAllowedError(
                f"${{{name}}} may not be used in a check: only {TEST_SECRET_PREFIX}* and the names in [auth] of "
                "contexer.toml are read from the environment"
            )
        if name not in source:
            raise MissingSecretError(f"environment variable {name} is not set")
        return source[name]

    return _SECRET.sub(lookup, value)


MASK = "••••••"
# Shorter values would mask ordinary words; a real credential is longer.
_MIN_REDACTED_LENGTH = 3


# A page can show a value in two blocks, or with a character in it that shows nothing, and the text read from it then
# has that between its characters. A value this long is found all the same; a shorter one could be other words.
_MIN_SPREAD_LENGTH = 8
_SHOWS_NOTHING = r"[\s\x00-\x1f\x7f\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]"


@lru_cache(maxsize=256)
def _spread(value: str) -> re.Pattern[str] | None:
    """``value`` with white space and characters that show nothing allowed inside it; None when it is short."""
    seen = re.sub(_SHOWS_NOTHING, "", value)
    return re.compile(f"{_SHOWS_NOTHING}*".join(map(re.escape, seen))) if len(seen) >= _MIN_SPREAD_LENGTH else None


def redact(text: str, values: list[str]) -> str:
    """Replace every occurrence of a sensitive value with :data:`MASK`, also as an address writes it.

    A form sent as GET puts what was typed in the query: ``p@ss w0rd!`` as ``p%40ss+w0rd%21`` (#337). An address
    inside an address is escaped again: ``p%2540ss``.
    """
    for value in sorted({v for v in values if len(v) >= _MIN_REDACTED_LENGTH}, key=len, reverse=True):
        text = re.sub(_as_written(value), MASK, text)
        spread = _spread(value)
        if spread is not None:
            text = spread.sub(MASK, text)
    return text


def _as_written(value: str) -> str:
    """A pattern for ``value`` as it is, or with any of its characters escaped the way an address escapes them."""
    return "".join(_character(c) for c in value)


def _character(c: str) -> str:
    if c.isascii() and (c.isalnum() or c in "-._"):  # what no encoder escapes
        return re.escape(c)
    escaped = "".join(f"%(?:25)*{byte:02X}" for byte in c.encode("utf-8", "surrogatepass"))
    return f"(?:{re.escape(c)}|(?i:{escaped}){'|[+]|(?i:%(?:25)*2B)' if c == ' ' else ''})"


# Seconds an `expect:` is retried before it counts as not met (`CheckRunner.expect_timeout`), and what every
# wait of a replay is multiplied by when Contexer started a dev server: it compiles each page and API route the
# first time it is hit, which on a cold start or a busy machine takes seconds; static files answer at once.
# Here, and not beside their use, because the coding agent's prompt says both (controller/prompts.py).
EXPECT_TIMEOUT = 2.0
DEV_SERVER_TIMEOUT_SCALE = 2.5

# How long one check waits, at most, on the app's rate limit before it is replayed again: `[checks]
# rate_limit_wait`, seconds (#293). The default covers a limit counted by the minute; the setting takes no
# more than the limit, and no replay waits longer than it whatever a `Retry-After` says.
RATE_LIMIT_WAIT = 60.0
RATE_LIMIT_WAIT_LIMIT = 300.0


def bounded_wait(limit: float) -> float:
    """``limit`` as the seconds one check may wait: 0 to ``RATE_LIMIT_WAIT_LIMIT``, and 0 for what is no number."""
    return 0.0 if math.isnan(limit) else min(max(limit, 0.0), RATE_LIMIT_WAIT_LIMIT)


def rate_limit_total(limit: float) -> float:
    """What all the checks of one replay wait on the app's rate limit together: twice what one check waits."""
    return 2 * bounded_wait(limit)

# What every message about a rate-limited replay ends with (#283).
PAUSE_ADVICE = (
    "A pause between checks keeps a replay under the app's limit: set [checks] pause in contexer.toml (seconds), "
    "or raise the limit for the test account."
)


# What every message about a check that ended signed out, also after a new sign-in, ends with (#290).
SIGNED_OUT_ADVICE = (
    "If the app limits requests, set [checks] pause in contexer.toml (seconds); if the change touches sign-in or "
    "how a session is kept, look there."
)


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# How much of the other failure of a check that failed twice is quoted beside its result (#353).
_MAX_OTHER_CHARS = 240


# How the evidence of a `changed` ends that nobody can judge by its first text (runner.py: _compare, #420).
NOTHING_BEFORE = "nothing to compare with was read on this page before the steps"
SAME_SINCE = "an earlier step brought it up, and the steps after that changed nothing in it"
SAME_AT_FIRST = "the page the check came from said the same before the steps"
# And that of an `order` with `before`, on a board that can be read in two ways (before.py, #579).
NO_FIRST = "the screen does not tell which of them comes first"
UNTOLD = (NOTHING_BEFORE, SAME_SINCE, SAME_AT_FIRST, NO_FIRST)
# The doubts about which item a check means (``CheckResult.in_doubt``).
SEVERAL_BEFORE = "the page had several items of the name it acts in before this change"
WHICH_ITEM = "the page does not tell which item the check means"
THERE_BEFORE = "what still holds a name it expects to be gone was there before its steps"


# How much of a text the page said is shown in a line about where it stands.
_MAX_SAID_CHARS = 100


class ExpectationOutcome(BaseModel):
    """What the browser observed for one expectation."""

    description: str
    passed: bool
    actual: str = ""
    # It failed, and only because what the item is called holds the text that is looked for: without the elements
    # that show the item's own name it holds. The check's data is the cause and not the app's code (#321).
    by_own_name: bool = False
    # A failed "it is gone" only: all that keeps it from holding is an older element with a longer name, and the check
    # may be about another one, which is gone (runner.py: _held_before, #346). Such a check is doubted (crew/checkfacts.py).
    held_before: bool = False
    # A failed one only: its item is named ``under`` a heading the page has, and the page does not tell which item that
    # is (runner.py: _not_told, #350), or ``actual`` ends with one of ``UNTOLD``. Such a check is doubted
    # too: the page may be right.
    not_told: bool = False


class TwoNames(BaseModel):
    """A control a check used whose label holds words its visible text does not. Both are text from the page."""

    label: str
    shown: str
    # `shown` with a space between the pieces of its markup, where that differs: "Inbox 3" for `Inbox<b>3</b>`.
    spaced: str = ""


class OutOfSight(BaseModel):
    """A text that answers the last press of a check and stands outside the window (sight.py, #508)."""

    expectation: str  # as its outcome describes it
    pressed: str  # `button "Save"`, or `Enter in field labelled "Amount"`
    text: str  # text from the page: one line, masked
    away: int  # px from the edge of the window
    where: Literal["above", "below"]

    def line(self) -> str:
        return f'When {self.pressed} is pressed, "{one_line(self.text, _MAX_SAID_CHARS)}" stands {self.away:,} px {self.where} the window'


# A pass after a failure that proves nothing, because the data was not what the check failed on: a page that crashes while
# nothing is stored passes once a row is there (#364, #366). What a person does about it is not said to a coding agent.
LEFT_BY_OTHERS = "passed when replayed on the data the other checks left"
PUT_IT_BACK = "Such a pass counts only when the app's data is put back first: set [app] reset in contexer.toml."


# How a replay a rule doubts failed (`CheckResult.in_doubt`), where it is said beside another one.
FOR_A_PERSON = "a way only a person can judge"


class CheckResult(BaseModel):
    """Outcome of executing one check against the live application."""

    criterion_id: str
    passed: bool
    outcomes: list[ExpectationOutcome] = Field(default_factory=list)
    failed_step: str | None = None
    # A step could not act on its target. Either the feature is missing or the
    # check named it differently, so this is not proof of broken behaviour.
    blocked: bool = False
    # Why no browser could be started for the check, '' when one was: nothing is known of the app then (#429).
    no_browser: str = ""
    # Locator vocabulary of the page at the moment a step was blocked: on a long page, what is around the names in
    # ``looked_for`` (the element the step's target is inside, then the target), with lines that say what is left out.
    ui_at_failure: str = ""
    # Each name with its role, or what else it is (``pagecut.py: names_in``); '' for a text or a label.
    looked_for: dict[str, str] = Field(default_factory=dict)
    absent: list[str] | None = None  # which of them are not in the outline of the page; None: nobody looked
    read_to: int = 0  # how many characters of the page were looked through, when it is longer than that
    # Where the elements are that the step's or expectation's ``within`` matched, when it matched several: 'the first
    # under "Today", the second under "Current"'. A field of its own: a heading can hold a count or a time, and
    # ``failed_step`` tells one failure from another.
    several: str = ""
    page_errors: list[str] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    # Requests to the app that count as errors under `[checks] network_errors`: "GET /api/boom 500" (#211).
    network_errors: list[str] = Field(default_factory=list)
    # Every browser dialog the page opened during the check, with how it was answered.
    dialogs: list[str] = Field(default_factory=list)
    # Every file an `upload` step set: its path in the project and its size, never its content.
    uploads: list[str] = Field(default_factory=list)
    # Every step whose target matched more than one element the person can see, and which one was used.
    ambiguous: list[str] = Field(default_factory=list)
    # What a step pressed for something nothing on the page is called: the "Edit" in the row "Car loan" for "Edit Car loan" (#435).
    used_instead: list[str] = Field(default_factory=list)
    # Every route of `[checks.routes]` that answered a request of this check from a fixture file, as
    # "api.example.com answered from tests/fixtures/search.json". A check with one is weaker proof: it shows the
    # app against the fixture, not against the live service, and every reader of the result is told (#265).
    stubbed: list[str] = Field(default_factory=list)
    # What the steps made the page send that had no answer yet when the check opened a page again, or asked the server
    # itself (#460): "POST /api/loans had no answer after 10.2 s". What the app made of it is not known.
    left_unanswered: list[str] = Field(default_factory=list)
    # The tags this replay gave what it adds, where nothing puts the app's data back: the approved one -> the one that is in
    # the data now (ownnames.py, #585). Every other text here has the approved one.
    own_names: dict[str, str] = Field(default_factory=dict)
    # Why the page was not done when the check judged that something is not on it (#325): "GET /api/items had no answer
    # after 10.1 s". It may have been drawn later. Empty when the page was done, and when the check judges no such thing.
    not_done: str = ""
    # The controls the check used that a person reads under other words than their label's (#323):
    # `<button aria-label="Unpin">Release</button>`. A check passes on either. No verdict reads this; the lines a
    # person reads are made from it and the goal (verification/shown_name.py). Short, one line each, masked.
    two_names: list[TwoNames] = Field(default_factory=list)
    # A passed check only: what it expected to come with its last press, where that stands outside the window and nothing
    # brought it into sight (sight.py, #508). A fact beside the pass, and no verdict reads it (graph/out_of_sight.py).
    out_of_sight: list[OutOfSight] = Field(default_factory=list)
    duration_seconds: float = 0.0
    # Evidence files, when the runner was given an artifacts directory.
    screenshot: str | None = None
    trace: str | None = None
    # The first replay failed and the second, after a reset, passed (a run marks one that failed in an earlier
    # attempt on the same files too). The check counts as passed: an intermittent bug looks the same as a slow
    # page. It is named, with ``flaky_line``, in each check's row of the terminal and of report.html, and the
    # gate's decision lists it with a reason, which the job summary and the commit status carry. The previews
    # of a draft before it is approved (`contract draft`, an issue's checks) count it among those that pass.
    flaky: bool = False
    # What the first replay saw, when ``flaky``, and how it came to pass when that was not on the second replay:
    # "failed twice, then passed after a restart of the app" (graph/replays.py).
    first_failure: str = ""
    flaky_how: str = ""
    # A failed check only: the app moved the browser off the page the check opened before the check
    # did anything there ("from /app to /login"), and what that usually means for this project.
    redirect: str = ""
    redirect_advice: str = ""
    # A failed check only: the first target a step or an expectation looked for and the page did not have, in
    # the check's words (`field labelled "Search"`), and one line that says so with the closest elements the
    # page does have (verification/near.py, #257). `near` is text from the page: short, one line, masked.
    missing_target: str = ""
    near: str = ""
    # As `ExpectationOutcome.not_told`, for the step that could not act.
    not_told: bool = False
    # A failed check only: an expectation of a value in a row no step touches, as it is described -> what the page says in
    # its place when the check ended (contract/untouched.py, #404). `page_said_as_found`: it said the same before the
    # change, for every expectation that failed. Such a check is doubted (crew/checkfacts.py).
    page_says: dict[str, str] = Field(default_factory=dict)
    page_said_as_found: bool = False
    # What the check acts in matched several elements, and as many had that name on the page it was drafted from (#604).
    several_as_found: bool = False
    # The item, named with the heading it is ``under``, that a step was refused for; `near` then says why (#350). Not
    # `missing_target`: a step with that goes back to the drafting model (gate/redraft.py), which would guess again.
    refused_item: str = ""
    # The requests of this replay that the app's own server answered 429, as "GET /auth/me" (at most
    # observer/network.py: MAX_RATE_LIMITED), and the longest Retry-After it gave, in seconds (#283). A check
    # that failed with one is `limited`: the app's rate limit stopped the replay, and nothing was proven.
    rate_limited: list[str] = Field(default_factory=list)
    retry_after: float = 0.0
    # How long the runner waited before it replayed this check again, alone, after a replay the app limited;
    # `first_failure` then says what limited that one. A check that passed after the wait is proven, not flaky.
    waited: float = 0.0
    # A check the app limited and the runner did not replay again: the wait that was due (the app's
    # Retry-After, or the default with none) did not fit in what one check waits (`wait_limit`, `[checks]
    # rate_limit_wait`) or in what the replay had left to wait (`wait_left`). A shorter wait is not given:
    # the replay after it would be limited too (#293).
    wait_refused: float = 0.0
    wait_limit: float = 0.0
    wait_left: float = 0.0
    # How long this check was held before it ran, because the app limited the check before it and that one
    # had no replay left: the limit is on the account or the address, so this check would have met it too.
    held: float = 0.0
    # A failed check of a signed-in replay only, with no 429: the path of the `[auth]` sign-in page the browser
    # was on when the check ended, as contexer.toml gives it ("/login"). The app had ended the session, so the
    # page the check was judged on is the sign-in page: nothing was proven, and `missing_target`, `near`, `ui_at_failure` and
    # `redirect` are left empty, because they would describe that page (#290). Never set for a check whose own
    # steps open the sign-in page (verification/runner.py: on_sign_in_page).
    signed_out: str = ""
    # The runner signed in again and replayed this check once more, alone; `first_failure` then says the first
    # replay was signed out. A check that passed after it is proven, not flaky.
    signed_in_again: bool = False
    # A failed check only: it failed on its first replay, and the replay that tells flaky from failed was
    # stopped by the app (a 429, or signed out), also after the wait or the new sign-in it was given. This says
    # how, in the words of `stopped_how`. Everything else here is the first replay's: the check ran and failed
    # once, so it is failed, never "could not be checked" and never flaky (#295).
    second_replay_stopped: str = ""
    # How far this replay got: 0 when the app's page did not open or the check could not start, n when it ended
    # at step n (1 for the first), one more than its steps when it carried out all of them and ended before the
    # expectations were looked at (a dialog that never opened), two more when every expectation was looked at.
    got_to: int = 0
    # What the app's own server did not answer, answered too late for a click, or answered 5xx, as
    # "GET /api/expenses 503 after 20.9 s", and what the check sent it to change something, as
    # "POST /api/loans 200" (observer/network.py: RequestLog; a few of each, no query, no body). Kept for a check
    # that passed too. Evidence only: neither fails a check, and neither is in what two attempts are compared by.
    server_trouble: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    # Those of them that its last press made the page send, until the next step: which check a run tries with a double
    # click is read from it (graph/double_press.py, #630).
    press_sent: list[str] = Field(default_factory=list)
    # The requests that got no answer while the server answered others, as "GET /api/loans not answered after 14 s,
    # while the server answered others (normal for a long poll)", or why the check failed. Told, and nothing is
    # decided by it.
    unanswered: list[str] = Field(default_factory=list)
    # A failed check only: what another replay of it on the same files ended with, when that was something else,
    # as "failed differently: ...". `reached` says which of the two is the result (#353). `failed_twice`: a second
    # replay was made and failed too, for the same reason or for another. `other_stalled`: all that other replay
    # had to show was a server that stalled.
    other_replay: str = ""
    failed_twice: bool = False
    other_stalled: bool = False
    # Whether the app broke in another replay of it (`broke`): that stands beside the result only.
    other_broke: bool = False
    # Whether a replay of this check sent something that can have changed what is stored, to whatever server
    # (observer/network.py: may_store), or its page did not say whether it did. `writes` lists what the app's own
    # server was sent, for a reader.
    wrote: bool = False
    # A failed check only: a later replay of it passed, on data other checks had left and nobody had put back (#366).
    passed_on_left_data: bool = False
    # A failed check only: how many checks that ran earlier may have saved something the app still has, where that can be why
    # (verification/left_data.py, #537); or what makes a pass count that did not (`not_counted`, #573). For a person: not in
    # `summary` or `failure_report`, which a coding agent is given.
    left_data: str = ""

    def server_failed(self) -> bool:
        """Whether the app's server answered 5xx, gave no answer or was gone; an answer that only came late is none of these."""
        return any(not answered_late(said) for said in self.server_trouble)

    def reached(self) -> tuple[int, bool, bool, int]:
        """How far a replay that failed got, to compare two of one check: the larger is the result (#353, ``stands_over``).

        First ``got_to``. Then, at one step, a target that was found and did nothing before a target that was not
        found: the first was seen, the second is no proof of anything. Then a replay whose server answered before one
        whose server failed, and only then how many expectations held: "is hidden" holds on an error page too. The
        rule never hides a failure: both replays failed, and the other one is quoted beside the result.
        """
        return self.got_to, not self.failed_step, not self.server_failed(), sum(o.passed for o in self.outcomes)

    def stands_over(self, later: CheckResult, *, met: bool = True) -> bool:
        """Whether this replay is the result when ``later``, another one of the same check, failed too: when it got further.

        A replay a rule doubts (``in_doubt``) gets no repair. So it never stands over one that failed otherwise while the
        app's server broke, however far it got: that error is the code's to repair (#392). ``met`` off: not by how many
        expectations held.
        """
        if self.in_doubt() and later.server_broke():
            return False
        if later.in_doubt() and self.server_broke():
            return True
        mine, other = self.reached(), later.reached()
        return mine > other if met else mine[:3] > other[:3]

    def server_broke(self) -> bool:
        """Whether this failure is the code's to repair and the server answered an error that is not a stall."""
        return not self.in_doubt() and any(not stalled(line) for line in self.server_trouble)

    def broke(self) -> bool:
        """Whether the app broke in a replay of this check, whatever was expected: a server error that is no stall, or an exception
        of the page. A person who corrects the check has not mended that (``graph/replays.py: _last_ran``)."""
        return self.other_broke or bool(self.page_errors) or any(not stalled(line) for line in self.server_trouble)

    def failed_on(self) -> tuple[str, tuple[tuple[str, str], ...], str]:
        """What this failure is about, to tell two apart: the step, the expectations that did not hold, the exception."""
        failed = tuple((o.description, o.actual) for o in self.outcomes if not o.passed)
        return self.failed_step or "", failed, self.page_errors[0] if self.page_errors else ""

    def only_stalled(self) -> bool:
        """Whether the app's server was late, silent or not up while this ran, and no request says that anything broke.

        ``unanswered`` is not asked: an app that polls has one open in every replay, a stalled one too.
        """
        lines = [*self.server_trouble, *self._other_errors()]
        return bool(lines) and all(stalled(line) for line in lines)

    def in_doubt(self) -> str:
        """Why this failure may be the check's own and the page right, as the runner saw it; '' for any other failure.

        No coding turn is spent on such a failure (``crew/checkfacts.py: suspected``). The text holds nothing of the page.
        """
        if self.several_as_found:
            return SEVERAL_BEFORE
        failed = [o for o in self.outcomes if not o.passed]
        whys = [next((why for why in UNTOLD if o.actual.endswith(why)), "") for o in failed if o.not_told]
        if self.not_told or "" in whys:
            return WHICH_ITEM
        if whys and len(whys) == len(failed):  # one that plainly fails is the code's to repair
            return whys[0]
        if failed and not self.failed_step and all(o.held_before for o in failed):
            return THERE_BEFORE
        if failed and not self.failed_step and self.page_said_as_found:
            return "the page said the same before the change, in a row none of its steps touches"
        return ""

    def met_no_app(self) -> bool:
        """Whether this check ended before it saw anything of the app: no browser, no sign-in to start from, no server that listened.

        Only what is certain. A page that did not open in time, or a connection that was closed, may have crashed on the data.
        """
        step = self.failed_step or ""
        refused = step.startswith("navigation to ") and "ERR_CONNECTION_REFUSED" in step
        return bool(self.no_browser) or refused or step.startswith(("browser launch (", "sign-in ("))

    def quote(self, said: str) -> None:
        """Say what another replay came to (``other_replay``), after what is quoted already."""
        if said not in self.other_replay:
            self.other_replay = f"{self.other_replay}. Another {said}" if self.other_replay else said

    def beside(self, other: CheckResult) -> None:
        """Quote ``other``, another replay of this check that failed too, when it failed for another reason.

        The same words can have another reason: "not found" is what a page shows after a 500, and with nothing to show.
        What a doubted replay saw (``in_doubt``) is not quoted: a coding agent that is told of it changes a page that may
        be right (#346).
        """
        if self.passed or other.passed or other.limited:
            return
        self.failed_twice = True
        self.other_broke = self.other_broke or other.broke()
        if other.failed_on() == self.failed_on():
            mine = self.request_lines()
            broke = [line for line in other.server_trouble if not stalled(line) and line not in mine]
            if broke:
                self.other_stalled = False
                self.quote(f"failed the same way, with {', '.join(broke[:2])}")
            return
        doubt = other.in_doubt()
        said = " ".join((f"{other._what_happened()}; {other.near}" if other.near else other._what_happened()).split())
        said = said if len(said) <= _MAX_OTHER_CHARS else said[:_MAX_OTHER_CHARS].rstrip() + "..."
        requests = [*other.server_trouble, *other.unanswered][:2]
        self.other_stalled = other.only_stalled() and (self.other_stalled or not self.other_replay)
        how = f"failed in {FOR_A_PERSON}: {doubt}" if doubt else f"failed differently: {said}"
        self.quote(how + (f" ({', '.join(requests)})" if requests else ""))

    def not_counted(self) -> None:
        """Stay failed though a later replay passed, because other checks may have stored something in between."""
        self.passed_on_left_data = True
        self.left_data = PUT_IT_BACK
        self.quote(LEFT_BY_OTHERS)

    def takes_over(self, was: CheckResult) -> None:
        """Be the result in place of ``was``, an earlier failure of this check on the same files, and quote it.

        A page that crashes while nothing is stored fails otherwise once a row is there, and the crash is still in the
        code. What was only a stall is left out: it says nothing of the code, and a coding agent that is told of it
        repairs the stall (#353). The same goes for what ``was`` quoted itself.
        """
        held = "" if was.other_stalled else was.other_replay
        self.failed_twice = True
        self.other_broke = self.other_broke or was.broke()
        if not was.only_stalled():
            self.beside(was)
        if held:
            self.quote(held)

    def other_line(self) -> str:
        """For a failure whose other replay ended differently, one line that says how; '' for any other check."""
        return f"Its other replay {self.other_replay}" if self.other_replay and not self.passed else ""

    def request_lines(self) -> list[str]:
        """The requests behind a failure, each said once: what the server did, what it left open, the others that count as errors."""
        return [*self.server_trouble, *self.unanswered, *self._other_errors()]

    def _other_errors(self) -> list[str]:
        return [e for e in self.network_errors if not any(t == e or t.startswith(f"{e} ") for t in self.server_trouble)]

    @property
    def limited(self) -> bool:
        """The check did not pass and could not be checked: the app answered 429 while it ran, or had signed the replay out."""
        return not self.passed and bool(self.rate_limited or self.signed_out)

    def limit_reason(self) -> str:
        """``the app limited the replay's requests (429 on /auth/me)`` or ``the replay was signed out: ...``; '' for neither."""
        if self.rate_limited:
            return f"the app limited the replay's requests (429 on {_and([r.removeprefix('GET ') for r in self.rate_limited])})"
        return f"the replay was signed out: the browser was on {self.signed_out}" if self.signed_out else ""

    def _signed_out_line(self) -> str:
        again = (
            "Contexer signed in again and replayed it alone, and it ended on the sign-in page again."
            if self.signed_in_again
            else "Contexer made no new sign-in for it: one is made once for a check, a few times in a replay, and never after one that failed."
        )
        return f"{self.limit_reason()}. {again} Nothing was seen of what the check is about. {SIGNED_OUT_ADVICE}"

    def _not_waited(self) -> str:
        """Why a limited check got no wait and no second replay, and the setting that would give it one."""
        need, limit = self.wait_refused, self.wait_limit
        due = f"the app asked for a wait of {need:g} s" if self.retry_after > 0 else f"the app named no wait, so {need:g} s was due"
        setting = "[checks] rate_limit_wait in contexer.toml"
        if need <= limit:
            return (
                f"{due}, and this replay had {self.wait_left:g} s left of the {rate_limit_total(limit):g} s it waits on the "
                f"app's rate limit altogether, so it was not replayed again. A replay waits twice {setting} altogether "
                f"(seconds, at most {RATE_LIMIT_WAIT_LIMIT:g})."
            )
        raised = (
            f"To wait that long, set {setting} to {math.ceil(need)} or more (seconds, at most {RATE_LIMIT_WAIT_LIMIT:g})."
            if need <= RATE_LIMIT_WAIT_LIMIT
            else f"{setting} takes at most {RATE_LIMIT_WAIT_LIMIT:g} s, which is less."
        )
        return f"{due}, longer than Contexer waits for one check ({limit:g} s), so it was not replayed again. {raised}"

    def stopped_how(self) -> str:
        """For a limited check, what stopped it and what it had been given before, as one clause; '' for any other."""
        reason = self.limit_reason()
        if not self.limited:
            return ""
        if self.signed_in_again:
            return f"{reason}, also in the replay after a new sign-in"
        if self.wait_refused:
            return f"{reason}: {self._not_waited()}".rstrip(".")
        if self.waited:
            return f"{reason}, also in the replay after a wait of {self.waited:g} s"
        return f"{reason}, and no new sign-in was made for it" if self.signed_out else reason

    def once_line(self) -> str:
        """For a failure whose second replay the app stopped, one line that says so; '' for any other check."""
        if self.passed or not self.second_replay_stopped:
            return ""
        return (
            "It failed on its first replay and was seen once: the replay that tells flaky from failed could not be made, "
            f"because {self.second_replay_stopped}."
        )

    def limit_line(self) -> str:
        """For a check the app's rate limit or a lost session touched, what happened and what to do; '' for any other check."""
        if self.limited and not self.rate_limited:
            return self._signed_out_line()
        if self.limited and self.signed_in_again:
            return f"{self.limit_reason()}, in the replay after a new sign-in (before it, {self.first_failure}). {PAUSE_ADVICE}"
        if self.passed and not self.flaky and self.signed_in_again:
            return f"On its first replay {self.first_failure}; it passed when replayed alone after a new sign-in."
        if self.limited:
            first = f" It had been held for {self.held:g} s before it ran, for the limit the check before it met." if self.held else ""
            mine = f"This is the app's rate limit, not the change under test.{first} {PAUSE_ADVICE}"
            if self.wait_refused:
                return f"{self.limit_reason()}: {self._not_waited()} {mine}"
            asked = f" The app asked for {self.retry_after:g} s." if self.retry_after > self.waited else ""
            again = (
                f"it was replayed again, alone, after a wait of {self.waited:g} s, and was limited again.{asked}"
                if self.waited
                else f"it was not replayed again.{asked}"
            )
            return f"{self.limit_reason()}: {again} {mine}"
        if self.passed and not self.flaky and self.first_failure:  # a flaky pass says its own first failure
            after = f" after a wait of {self.waited:g} s" if self.waited else ""
            return f"On its first replay {self.first_failure}; it passed when replayed alone{after}. {PAUSE_ADVICE}"
        if self.passed and not self.flaky and self.held:
            return (
                f"It was held for {self.held:g} s before it ran: the app had limited the check before it (429) and asked for "
                f"that wait. {PAUSE_ADVICE}"
            )
        return ""

    def summary(self) -> str:
        """One-line evidence statement."""
        if self.limited:
            return self.limit_line()
        if self.passed and self.limit_line():
            return f"{self._what_happened()} ({self.limit_line()})"
        happened = self._what_happened() if self.passed or not self.near else f"{self._what_happened()}; {self.near}"
        once = "".join(f". {line}" for line in (self.once_line(), self.other_line()) if line)
        if self.passed or not self.redirect:
            return happened + once
        told = f"{happened} (the app sent the browser {self.redirect} before the check did anything there"
        return told + (f"; {self.redirect_advice})" if self.redirect_advice else ")") + once

    def _what_happened(self) -> str:
        if self.failed_step:
            return f"Could not perform {self.failed_step}"
        if self.passed:
            proven = "Executed in browser: " + "; ".join(o.description for o in self.outcomes)
            if self.uploads:
                proven += f"; uploaded {', '.join(self.uploads)}"
            if self.used_instead:
                proven += f" ({'; '.join(self.used_instead)})"
            if self.left_unanswered:
                proven += f" ({', '.join(self.left_unanswered)} when the check went on: what the app made of it is not known)"
            if self.not_done:
                proven += f" (judged before the page was done: {self.not_done})"
            if self.stubbed:
                proven += f" (with stubbed responses, not the live service: {', '.join(self.stubbed)})"
            if self.flaky:
                return f"{proven} (flaky: {self.flaky_how or 'the first replay failed, the second passed'}. First: {self.first_failure})"
            return proven
        failed = [o for o in self.outcomes if not o.passed]
        return "; ".join(f"expected {o.description}, got {o.actual}" for o in failed)

    def stubbed_line(self) -> str:
        """For a check a route answered, one line that says so and what that proves; '' for any other check."""
        if not self.stubbed:
            return ""
        return (
            f"Ran with stubbed responses ({', '.join(self.stubbed)}): it proves the app against the fixture, "
            "not against the live service."
        )

    def flaky_line(self) -> str:
        """For a flaky check, one line that says so and what it saw when it failed; '' for any other check."""
        if not self.flaky:
            return ""
        first = " ".join(self.first_failure.split()) or "not recorded"
        return f"It {self.flaky_how or 'failed once and then passed'} on the same code. First failure: {first}"

    def redacted(self, values: list[str]) -> CheckResult:
        """A copy with sensitive values (expanded ``${NAME}`` secrets) masked in every text field."""
        if not any(len(v) >= _MIN_REDACTED_LENGTH for v in values):
            return self
        return self.masked(lambda text: redact(text, values))

    def masked(self, mask: Callable[[str], str]) -> CheckResult:
        """A copy with ``mask`` applied to every text field the page could have put something in."""
        return self.model_copy(
            update={
                "failed_step": mask(self.failed_step) if self.failed_step else self.failed_step,
                "ui_at_failure": mask(self.ui_at_failure),
                "looked_for": {mask(name): role for name, role in self.looked_for.items()},
                "absent": [mask(name) for name in self.absent] if self.absent is not None else None,
                "several": mask(self.several),
                "ambiguous": [mask(said) for said in self.ambiguous],
                "used_instead": [mask(said) for said in self.used_instead],
                "first_failure": mask(self.first_failure),
                "page_errors": [mask(e) for e in self.page_errors],
                "console_errors": [mask(e) for e in self.console_errors],
                "network_errors": [mask(e) for e in self.network_errors],
                "dialogs": [mask(d) for d in self.dialogs],
                "redirect": mask(self.redirect),
                "missing_target": mask(self.missing_target),
                "refused_item": mask(self.refused_item),
                "rate_limited": [mask(r) for r in self.rate_limited],
                "signed_out": mask(self.signed_out),
                "second_replay_stopped": mask(self.second_replay_stopped),
                "server_trouble": [mask(r) for r in self.server_trouble],
                "writes": [mask(w) for w in self.writes],
                "press_sent": [mask(w) for w in self.press_sent],
                "unanswered": [mask(r) for r in self.unanswered],
                "left_unanswered": [mask(r) for r in self.left_unanswered],
                "not_done": mask(self.not_done),
                "other_replay": mask(self.other_replay),
                "near": mask(self.near),
                "page_says": {mask(expectation): mask(shown) for expectation, shown in self.page_says.items()},
                "two_names": [TwoNames(label=mask(t.label), shown=mask(t.shown), spaced=mask(t.spaced)) for t in self.two_names],
                "out_of_sight": [
                    o.model_copy(update={"expectation": mask(o.expectation), "pressed": mask(o.pressed), "text": mask(o.text)}) for o in self.out_of_sight
                ],
                "outcomes": [
                    o.model_copy(update={"actual": mask(o.actual), "description": mask(o.description)}) for o in self.outcomes
                ],
            }
        )

    def which_was_used(self) -> list[str]:
        """What is said to who repairs a failure of steps that several elements matched: the app may be right (#445)."""
        said = self.ambiguous[:3]
        return [*said, "the check may have used the wrong one: leave the app as it is when the other one does what the goal says"] if said else []

    def failure_report(self) -> str:
        """Multi-line expected-vs-actual report used in repair prompts."""
        if self.limited:
            # Nothing below would be true of the app: the page it was judged on is what the rate limit, or the
            # app ending the session, left.
            return f"[{self.criterion_id}] executable check COULD NOT BE CHECKED\n  {self.limit_line()}"
        status = "BLOCKED" if self.blocked else "FAILED"
        lines = [f"[{self.criterion_id}] executable check {status}"]
        if self.failed_step:
            lines.append(f"  could not perform {self.failed_step}")
        if self.near:
            lines.append(f"  {self.near}")
        for o in self.outcomes:
            if not o.passed:
                lines.append(f"  expected: {o.description}")
                lines.append(f"  actual:   {o.actual}")
        if self.several:
            lines.append(f"  where they are: {self.several}")
        if self.other_line():
            lines.append(f"  {self.other_line()}")
        shown = [o.actual for o in self.outcomes if not o.passed]  # `no_errors` names the requests it counted itself
        asked = [*self.server_trouble[:3], *self.unanswered[:2]]
        lines.extend(f"  request: {said}" for said in asked if not any(said in actual for actual in shown))
        if self.writes:
            lines.append(f"  sent to the app: {', '.join(self.writes)}")
        for err in self.page_errors[:3]:
            lines.append(f"  uncaught exception: {err}")
        if self.uploads:
            lines.append(f"  the check uploaded: {', '.join(self.uploads)}")
        lines.extend(f"  {said}" for said in self.used_instead)
        for said in self.which_was_used():
            # A check that failed after acting on one of several look-alikes may have acted on the wrong one.
            lines.append(f"  {said}")
        if self.stubbed:
            lines.append(f"  answered from a fixture, not by the live service: {', '.join(self.stubbed)}")
        if self.redirect:
            # The one-line summary said this and the report did not, so the agent was never told.
            moved = f"  the app sent the browser {self.redirect} before the check did anything there"
            lines.append(moved + (f": {self.redirect_advice}" if self.redirect_advice else ""))
        if self.once_line():
            lines.append(f"  {self.once_line()}")
        lines.extend(self.dialog_lines())
        if self.ui_at_failure:
            # Last: it is long, and `contexer verify` prints the first lines of this report.
            from contexer.verification.pagecut import cut_page  # it reads this module

            offered = cut_page(self.ui_at_failure, self.looked_for, max_lines=20, absent=self.absent, read_to=self.read_to)
            lines += [f"  {offered.heading()}", *(f"    {line}" for line in offered.lines)]
        return "\n".join(lines)

    def dialog_lines(self) -> list[str]:
        """What to say about a dialog the check did not answer: the check is what has to change, not the app."""
        unanswered = [d for d in self.dialogs if UNANSWERED_DIALOG in d]
        if not unanswered:
            return []
        return [
            *[f"  the page asked: {d}" for d in unanswered[:3]],
            "  A dialog nobody answers is dismissed, so what it guards did not happen. If the question belongs in the "
            'app, the check needs {"action": "accept_dialog"} before the step that opens it. Do not remove the '
            "question from the app to make the check pass.",
        ]
