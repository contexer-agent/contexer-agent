"""What must stay when the looks of a page are replaced: checks made from the page as it is, and texts that are gone.

``contexer deslop`` has a coding agent restyle pages, and restyling by deleting is the cheapest way to have nothing left
that looks generated. So before anybody approves the work, each page gets one ordinary check: it opens, and its main
heading and its controls are there by role and name. No model writes them. They are read from the outline the browser
gives of the untouched page (``observer/playwright.py: capture_ui_snapshot``), whose names are the ones a check finds an
element by, and the command replays them on the untouched app first: one that does not hold there is no check.

Which names are held on to is the whole question. One that changes by itself fails a run that did nothing wrong, so a name
with a number, a date or somebody's address in it is left out, and so is an item of a list, which is data. An emoji or an
arrow beside a name is decoration that may go. A name another one contains is left out too: "Save" would be found in "Save
all" with its own button gone.

A check of a heading and some controls does not see a paragraph go. :func:`no_longer_said` compares the texts a person can
see (``said.py``), and :func:`newly_said` finds what a coding agent wrote there of its own. Both are notes and never a
verdict: a page may say something else the next time it is opened.

A name is the page's text. It is in a check, as it is in a check a model drafts, and in no sentence written here.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from contexer.verification.checks import MASK, Check, Expectation, Locator, Step, holds
from contexer.verification.models import AcceptanceCriterion

# A run replays them after every attempt, at about a second each, and a person reads them before approving.
MAX_KEPT_PAGES = 8
MAX_CONTROLS = 6
# What a person does something with on the page itself, then the ways to another page.
_CONTROLS = (
    ("button", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "slider", "spinbutton", "tab"),
    ("link", "menuitem"),
)
# Comes and goes by itself, or is over the page and not part of it.
_PASSING = frozenset({"alert", "alertdialog", "dialog", "status", "log", "timer", "marquee", "tooltip", "progressbar"})
# An item of a list or a table is data. The items of a menu are not.
_ITEMS = frozenset({"listitem", "row", "treeitem", "option", "gridcell", "cell"})
_MENUS = frozenset({"navigation", "menu", "menubar", "tablist", "toolbar"})
# A heading may be a sentence. The name of a control that is one is the page talking, not a control.
_MOST_WORDS = {"heading": 12}
_WORDS_OF_A_CONTROL = 5
_LONGEST_NAME = 80
_CHANGES = re.compile(
    r"\d|@|\b(january|february|march|april|june|july|august|september|october|november|december"
    r"|(mon|tues|wednes|thurs|fri|satur|sun)day|today|yesterday|tomorrow|tonight|ago|good (morning|afternoon|evening|night))\b",
    re.IGNORECASE,
)
_LINE = re.compile(r'(?P<role>[a-z]+)(?: "(?P<name>(?:[^"\\]|\\.)*)")?(?P<rest>(?: \[[^\]]*\])*)(?=:|\s|$)')
_LEVEL = re.compile(r"\[level=(\d)\]")
# A path a check can open (verification/checks.py: Step), and no longer than an address people use.
_PATH = re.compile(r"/(?!/)[^\s\\${}]{0,199}")
_PLAIN_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,79}")
_WORDS_OF_A_PATH = 5


@dataclass(frozen=True)
class _Named:
    role: str
    name: str
    level: int = 0


def kept(outlines: Mapping[str, str]) -> list[AcceptanceCriterion]:
    """One check for each page: it opens without errors and still has these names. ``outlines`` is by the path to open.

    A page without a name to hold on to gets none: it opens just as well when a change has emptied it.
    """
    made: list[AcceptanceCriterion] = []
    for path, outline in outlines.items():
        if len(made) == MAX_KEPT_PAGES:
            break
        named = _chosen(_read(outline)) if openable(path) else []
        if not named:
            continue
        expect = [Expectation(kind="visible", target=Locator(role=one.role, name=one.name)) for one in named]
        steps = [] if path == "/" else [Step(action="goto", value=path)]
        made.append(_criterion(f"page-{len(made) + 1}", Check(steps=steps, expect=[*expect, Expectation(kind="no_errors")])))
    return made


def openable(path: str) -> bool:
    """Whether a check can open this address: no space, no variable of the environment, and no other host in it."""
    return bool(_PATH.fullmatch(path))


def apart(criterion: AcceptanceCriterion) -> list[AcceptanceCriterion]:
    """``criterion`` as one check for each thing it expects: which of them does not hold on the untouched app."""
    check = criterion.check
    if check is None:
        return []
    return [_criterion(f"{criterion.id}.{n}", check.model_copy(update={"expect": [one]})) for n, one in enumerate(check.expect, 1)]


def together(criterion: AcceptanceCriterion, held: Collection[str]) -> AcceptanceCriterion | None:
    """``criterion`` with what held of it alone (ids of :func:`apart`). None when no name did: then it is no check."""
    left = [part.check.expect[0] for part in apart(criterion) if part.id in held and part.check is not None]
    if criterion.check is None or not any(one.target is not None for one in left):
        return None
    return _criterion(criterion.id, criterion.check.model_copy(update={"expect": left}))


def _criterion(cid: str, check: Check) -> AcceptanceCriterion:
    return AcceptanceCriterion(id=cid, description=_described(cid, check), verification_method="interactive_test", check=check)


def _described(cid: str, check: Check) -> str:
    """In our own words. The path is the page's text too, so one that reads like a sentence is a number here."""
    path = check.steps[0].value or "/" if check.steps else "/"
    plain = _PLAIN_PATH.fullmatch(path) and len(re.findall(r"[A-Za-z0-9]+", path)) <= _WORDS_OF_A_PATH
    page = f"The page {path}" if plain else f"Page {cid.removeprefix('page-').partition('.')[0]}"
    roles = Counter("heading" if one.target.role == "heading" else "control" for one in check.expect if one.target is not None)
    has = [part for part in ("its heading" if roles["heading"] else "", _count(roles["control"])) if part]
    errors = " without errors" if any(one.kind == "no_errors" for one in check.expect) else ""
    return f"{page} opens{errors}" + (f" and still shows {' and '.join(has)}" if has else "")


def _count(controls: int) -> str:
    return "" if not controls else "1 control" if controls == 1 else f"{controls} controls"


# -- the outline ---------------------------------------------------------------------------------------------------


def _read(outline: str) -> list[_Named]:
    """The headings and controls of an outline that are part of the page itself, in its order."""
    found: list[_Named] = []
    around: list[tuple[int, str]] = []  # the elements this line stands in: how far each is indented, and its role
    for line in outline.splitlines():
        bare = line.lstrip(" ")
        depth = len(line) - len(bare)
        around = [one for one in around if one[0] < depth]
        parsed = _LINE.match(_unquoted(bare.removeprefix("- ")))
        if not bare.startswith("- ") or parsed is None:
            continue
        role, inside = parsed["role"], {one[1] for one in around}
        around.append((depth, role))
        if inside & _PASSING or (inside & _ITEMS and not inside & _MENUS):
            continue
        if role == "heading" or any(role in group for group in _CONTROLS):
            level = _LEVEL.search(parsed["rest"])
            found.append(_Named(role, _spoken(parsed["name"] or ""), int(level[1]) if level else 0))
    return found


def named_in(outline: str) -> list[tuple[str, str]]:
    """What a page is about, for a sample made with its own words: (role, name) of its headings and controls, then its items.

    The role of an item is "item": one of a list or a row of a table, by the text that stands on its own line.
    """
    items: list[tuple[str, str]] = []
    around: list[tuple[int, str]] = []
    for line in outline.splitlines():
        bare = line.lstrip(" ")
        depth = len(line) - len(bare)
        around = [one for one in around if one[0] < depth]
        written = _unquoted(bare.removeprefix("- "))
        parsed = _LINE.match(written)
        if not bare.startswith("- ") or parsed is None:
            continue
        around.append((depth, parsed["role"]))
        if parsed["role"] in _ITEMS and not {one[1] for one in around} & (_MENUS | _PASSING):
            text = _spoken(parsed["name"] or "") or " ".join(written[parsed.end() :].removeprefix(":").strip().strip('"').split())
            if text and len(text) <= _LONGEST_NAME:
                items.append(("item", text))
    return [one for one in [*((one.role, one.name) for one in _read(outline)), *items] if one[1] and MASK not in one[1]]


def _unquoted(line: str) -> str:
    """A line the browser put in single quotes, because YAML would read it as something else, without them."""
    if not line.startswith("'"):
        return line
    quoted = re.match(r"'((?:[^']|'')*)'", line)
    return quoted[1].replace("''", "'") if quoted else line


def _spoken(written: str) -> str:
    try:
        said = str(json.loads(f'"{written}"'))
    except ValueError:
        said = written
    return " ".join(said.split())


def _chosen(found: Sequence[_Named]) -> list[_Named]:
    """The main heading, then the controls: those a person does something with on the page before those that lead away."""
    levels = [one.level or 9 for one in found if one.role == "heading"]
    main = next((_usable(one) for one in found if one.role == "heading" and (one.level or 9) == min(levels)), None)
    controls: list[_Named] = []
    for group in _CONTROLS:
        controls += [use for one in found if one.role in group and (use := _usable(one)) and _alone(use, one, found)]
    return [*([main] if main else []), *controls[:MAX_CONTROLS]]


def _usable(one: _Named) -> _Named | None:
    """``one`` by the part of its name that says something, or None when that may change or is no name."""
    if MASK in one.name:  # before the ends are trimmed: the mask is made of signs too
        return None
    name = re.sub(r"^[^\w\"'(]+|[^\w\"')!?.]+$", "", one.name)
    if not re.search(r"[^\W\d_]", name) or len(name) > _LONGEST_NAME or len(name.split()) > _MOST_WORDS.get(one.role, _WORDS_OF_A_CONTROL):
        return None
    return None if _CHANGES.search(name) or "${" in name or _symbols(name) else _Named(one.role, name, one.level)


def _symbols(name: str) -> bool:
    """Whether a picture stands inside the name: without it the words would be read as another name."""
    return any(ord(c) >= 0x2190 and not c.isalnum() and not "\u3000" <= c <= "\u303f" for c in name)


def _alone(use: _Named, written: _Named, found: Iterable[_Named]) -> bool:
    """Whether a check that looks for ``use`` finds this element and no other one."""
    target = Locator(role=use.role, name=use.name)
    return sum(1 for other in found if other.role == written.role and holds(target, other.name)) == 1


# -- texts ---------------------------------------------------------------------------------------------------------


def no_longer_said(before: Sequence[str], after: Sequence[str]) -> list[str]:
    """The texts of ``before`` whose words are nowhere in ``after``, in their order, each once.

    Words are compared, not strings: a stylesheet decides on capitals, a restyled page may split a sentence over other
    elements or drop the emoji before it, and a number that counts something counts on. A text that was there twice is
    gone when it is there once.
    """
    was, now = f" {' '.join(map(worded, before))} ", f" {' '.join(map(worded, after))} "
    gone: dict[str, str] = {}
    for text in before:
        words = worded(text)
        if words and _times(words, now) < _times(words, was):
            gone.setdefault(words, text)
    return list(gone.values())


def newly_said(before: Sequence[str], after: Sequence[str]) -> list[str]:
    """The texts of ``after`` whose words are nowhere in ``before``, compared in the same way.

    One that is said twice now is not new, and neither is a part of one that was there. So a claim that only got another
    number is not found.
    """
    was = f" {' '.join(map(worded, before))} "
    new: dict[str, str] = {}
    for text in after:
        words = worded(text)
        if words and f" {words} " not in was:
            new.setdefault(words, text)
    return list(new.values())


def worded(text: str) -> str:
    """The words of a text and nothing else: the same for two that differ in capitals, signs or a number."""
    return " ".join(re.sub(r"\d+", "#", word) for word in re.findall(r"\w+", text.casefold()))


def _times(words: str, text: str) -> int:
    return len(re.findall(rf"(?<= ){re.escape(words)}(?= )", text))
