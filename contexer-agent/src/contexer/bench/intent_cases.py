"""Cases for the agent suite: the Intent agent, from a goal to draft checks.

One case a fixture app whose first page is a file code can read (``app/index.html`` with something on
it). The agent is given the app's goal, as its approved contract states it, and that page as an outline
built by code from the file: no browser runs, and the outline says so. The approved checks are never
shown.

Code scores what code can know without running the app, as the mean of two shares:

* the drafted checks that are valid in the check language (what ``run_intent`` kept, of that and what
  it had to drop);
* of the kept checks, the ones that begin on something the page has: the first element a check acts on
  (or, for a check with no such step, the first it expects something of) is found in the page's
  source. A locator code cannot read (most CSS), a check that first goes to another address and a
  check that runs signed out are not judged, and do not count for or against.

Nothing drafted scores 0. Not scored: whether a check is about the goal, or would pass on a correct
app. The gate suite measures the second for contracts a person approved; ``--live`` for compiled ones.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from contexer.bench.agent import Case, Score
from contexer.crew.intent import IntentResult, run_intent
from contexer.verification.checks import Check, Locator
from contexer.verification.under import ITEM

_NOTE = (
    "The outline below was built by code from the app's index.html; no browser ran. "
    "What the app adds or changes with JavaScript is not in it."
)
# Elements whose role is their tag's, and the ones whose content is not shown.
_ROLES = {
    "button": "button", "a": "link", "select": "combobox", "textarea": "textbox", "ul": "list", "ol": "list", "li": "listitem",
    "nav": "navigation", "main": "main", "form": "form", "table": "table", "dialog": "dialog", "img": "img", "header": "banner",
    "footer": "contentinfo", **{f"h{n}": "heading" for n in range(1, 7)},
}  # fmt: skip
_INPUT_ROLES = {"checkbox": "checkbox", "radio": "radio", "submit": "button", "button": "button", "number": "spinbutton", "range": "slider"}
_FIELD_ROLES = {"textbox", "checkbox", "radio", "combobox", "spinbutton", "slider"}
_HIDDEN = {"script", "style", "title", "head", "template", "noscript"}
_VOID = {"input", "img", "br", "hr", "meta", "link"}
# The simple selectors code reads: #id, .class, a tag name, [data-testid="x"].
_CSS_ID = re.compile(r"^#([\w-]+)$")
_CSS_CLASS = re.compile(r"^\.([\w-]+)$")
_CSS_TAG = re.compile(r"^[a-z][a-z0-9]*$")
_CSS_TEST_ID = re.compile(r"""^\[data-testid=["']?([\w-]+)["']?\]$""")
# The fewest elements an outline has for the page to be worth a case: a shell a framework fills in has none.
_MIN_ELEMENTS = 3


@dataclass
class Page:
    """What a page's source says is on it, as far as a locator of the check language can ask."""

    # (role, accessible name) in document order.
    roles: list[tuple[str, str]] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    test_ids: dict[str, str] = field(default_factory=dict)
    ids: set[str] = field(default_factory=set)
    classes: set[str] = field(default_factory=set)
    tags: set[str] = field(default_factory=set)

    def has(self, locator: Locator | dict[str, Any]) -> bool | None:
        """Whether the page has what ``locator`` names. None: code cannot tell from the source."""
        found = locator if isinstance(locator, Locator) else Locator.model_validate(locator)
        if found.role == ITEM:
            return None  # whatever its role, so the source does not say
        if found.role:
            names = [name for role, name in self.roles if role == found.role]
            if not found.name or any(_within(found.name, name) for name in names):
                return bool(names)
            # A field inside its label is named by it, and the source does not say which label is whose.
            return bool(names) and found.role in _FIELD_ROLES and any(_within(found.name, label) for label in self.labels)
        if found.text:
            return any(_within(found.text, text) for text in self.texts)
        if found.label:
            return any(_within(found.label, label) for label in self.labels)
        if found.placeholder:
            return any(_within(found.placeholder, placeholder) for placeholder in self.placeholders)
        if found.test_id:
            return found.test_id in self.test_ids
        css = (found.css or "").strip()
        for pattern, known in ((_CSS_ID, self.ids), (_CSS_CLASS, self.classes), (_CSS_TEST_ID, set(self.test_ids)), (_CSS_TAG, self.tags)):
            match = pattern.match(css)
            if match:
                return (match.group(1) if match.groups() else css) in known
        return None

    def outline(self) -> str:
        """The page as the agent is shown it: one element a line, the way an accessibility snapshot names them."""
        lines = [f'- {role} "{name}"' if name else f"- {role}" for role, name in self.roles]
        lines += [f'- text "{text}" [data-testid={test_id}]' for test_id, text in self.test_ids.items()]
        return "\n".join([_NOTE, *lines])


def _within(wanted: str, text: str) -> bool:
    """A locator finds a text that contains its own, whatever the case and the spacing."""
    return " ".join(wanted.split()).lower() in " ".join(text.split()).lower()


class _Reader(HTMLParser):
    """Reads a page's source into a :class:`Page`. Tolerant: a page that is not well formed is read as far as it goes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = Page()
        # Open elements: tag, attributes, the text inside so far, where its role stands in ``page.roles``.
        self._open: list[tuple[str, dict[str, str], list[str], int | None]] = []
        self._label_for: dict[str, str] = {}
        self._inputs: list[tuple[int, str]] = []  # (position in roles, the element's id)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = {name: value or "" for name, value in attrs}
        page = self.page
        page.tags.add(tag)
        if given.get("id"):
            page.ids.add(given["id"])
        page.classes.update(given.get("class", "").split())
        if given.get("aria-label"):
            page.labels.append(given["aria-label"])
        if given.get("placeholder"):
            page.placeholders.append(given["placeholder"])
        role = given.get("role") or (_INPUT_ROLES.get(given.get("type", "text"), "textbox") if tag == "input" else _ROLES.get(tag, ""))
        if tag == "a" and "href" not in given:
            role = ""
        at: int | None = None
        if role:
            name = given.get("aria-label") or given.get("alt") or (given.get("value", "") if role == "button" else "") or given.get("placeholder", "")
            at = len(page.roles)
            page.roles.append((role, name))
            if tag in ("input", "select", "textarea") and given.get("id"):
                self._inputs.append((at, given["id"]))
        if tag not in _VOID:
            self._open.append((tag, given, [], at))
        elif given.get("data-testid"):
            page.test_ids[given["data-testid"]] = ""

    def handle_endtag(self, tag: str) -> None:
        if not any(name == tag for name, _given, _parts, _at in self._open):
            return  # an end with no start (a void element written as a pair, a stray tag): nothing to close
        while self._open:
            name, given, parts, at = self._open.pop()
            text = " ".join(" ".join(parts).split())
            if given.get("data-testid"):
                self.page.test_ids[given["data-testid"]] = text
            if name == "label" and text:
                self.page.labels.append(text)
                if given.get("for"):
                    self._label_for[given["for"]] = text
            # An element named by its content: a button, a link, a heading. A name it was given (aria-label) stays.
            by_content = name in ("button", "a", "option") or (len(name) == 2 and name[0] == "h" and name[1].isdigit())
            if at is not None and text and by_content and not self.page.roles[at][1]:
                self.page.roles[at] = (self.page.roles[at][0], text)
            if name == tag:
                return

    def handle_data(self, data: str) -> None:
        if not data.strip() or any(tag in _HIDDEN for tag, _given, _parts, _at in self._open):
            return
        self.page.texts.append(" ".join(data.split()))
        for _tag, _given, parts, _at in self._open:
            parts.append(data)

    def finished(self) -> Page:
        self.close()
        for at, element_id in self._inputs:  # a field is named by its label before its placeholder
            if element_id in self._label_for:
                self.page.roles[at] = (self.page.roles[at][0], self._label_for[element_id])
        return self.page


def read_page(html: str) -> Page:
    """What ``html`` says is on the page: its elements by role and name, its texts, labels, placeholders and test ids."""
    reader = _Reader()
    reader.feed(html)
    return reader.finished()


@dataclass(frozen=True)
class IntentTask:
    goal: str
    # The page as the agent is shown it, and as the scorer asks it.
    page: str
    read: Page


def cases(fixtures: Path) -> list[Case]:
    """One case a fixture app under ``fixtures`` with a goal and a first page code can read, in name order."""
    found: list[Case] = []
    for app in sorted(p for p in Path(fixtures).iterdir() if p.is_dir()) if Path(fixtures).is_dir() else []:
        folder, source = app / "app", app / "app" / "index.html"
        goals = [_goal(path) for path in sorted((folder / ".contexer" / "contracts").glob("*.json"))]
        goal = " ".join(goal for goal in goals if goal)
        if not goal or not source.is_file():
            continue
        page = read_page(source.read_text(encoding="utf-8"))
        if len(page.roles) < _MIN_ELEMENTS:
            continue  # a shell the app fills in when it runs: there is nothing to draft a check from, or to score by
        found.append(Case(name=app.name, task=IntentTask(goal=goal, page=page.outline(), read=page), project=folder))
    return found


def _goal(contract: Path) -> str:
    try:
        return str(json.loads(contract.read_text(encoding="utf-8")).get("goal") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""


async def run(case: Case, model: Any, *, run_dir: Path | None) -> IntentResult:
    """The Intent agent once on the case's goal and page. Nobody answers questions: it takes its first reading."""
    return await run_intent(case.task.goal, model, ui_snapshot=case.task.page, assume=True, run_dir=run_dir)


def score(case: Case, answer: IntentResult) -> Score:
    """The mean of two shares: checks that are valid, and valid checks that begin on something the page has."""
    kept, dropped = answer.checks, answer.dropped
    if not kept:
        why = f" ({answer.status}: {answer.error})" if answer.error else ""
        return Score(0.0, (f"no check was drafted that code could use{why}",))
    notes = [f"{check_id} is not a valid check: {why}"[:200] for check_id, why in dropped]
    valid = len(kept) / (len(kept) + len(dropped))
    judged = [(check.id, target, case.task.read.has(target)) for check in kept if (target := _first_target(check.check)) is not None]
    judged = [(check_id, target, there) for check_id, target, there in judged if there is not None]
    notes += [f"{check_id} begins on {target.describe()}, which the page does not have" for check_id, target, there in judged if not there]
    if not judged:
        return Score(valid, tuple(notes))
    on_page = sum(1 for _id, _target, there in judged if there) / len(judged)
    return Score((valid + on_page) / 2, tuple(notes))


def _first_target(check: Check) -> Locator | None:
    """The first element ``check`` names on the page the app shows first; None when it starts somewhere else."""
    if check.login is False:
        return None  # signed out, the app shows another page than the one that was read
    for step in check.steps:
        if step.action == "goto" and (step.value or "/").strip() not in ("/", "/index.html"):
            return None
        if step.target is not None:
            return step.target
    return next((expected.target for expected in check.expect if expected.target is not None), None)
