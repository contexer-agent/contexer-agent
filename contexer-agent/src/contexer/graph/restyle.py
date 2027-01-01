"""A run that replaces how the pages look (``contract/restyle.py: Restyle``): is what a person approved to go gone?

Such a run is an ordinary one. Its checks say what has to stay, pass before the first turn, and decide what every check
decides. This module holds what is different (docs/decisions/0008):

* The pages are measured whatever ``[look] mode`` says: a person asked for it by starting the run. With no page to measure,
  or with nothing of the list left to remove, no coding turn is paid for.
* After an attempt whose checks passed the pages are asked whether each approved thing is gone. What is still there starts
  the one repair turn a review may start, with the same limits, undone when it breaks a check.
* A run that leaves one of them, or a page nobody measured again, ends for a person to look at. That is the one place where
  a look decides something, because a person approved that list. What else is found is a note, as in any run.
* The texts a person could read are compared too: taking them out is the cheapest way to a page with nothing left on it to
  complain about. One that is gone is a note that holds the pull request, not a verdict: a page may say something else each
  time. One that is new is a note too, for a person: no program can say whether "Trusted by 10,000 nurses" is true.
* In the app's own style what is not on the list stays as it is, and what changed of it starts the repair turn too
  (``look/parts.py``). A page that lost the font of its headings or the colour it stands on is not in its own style any
  more, whatever is gone from the list: that ends for a person. The rest is a note, and so is a picture that is gone, which
  is missed with any look. A page nobody could compare has not kept its look for all anybody knows: for a person too.
* A look that was chosen has to have come (``look/arrived.py``): with its ground or the font of its headings on no page, the
  run ends for a person.
* The three widths the pages are measured at stand in ``contexer.toml``, where a coding agent can read them. So the pages of
  an attempt that passed are opened once more at widths that are drawn then (``look/drawn.py``), each in a window that has
  the width from the start. Before that nothing is opened at another width: an app can log it. Where something of the kind is
  there, the app as it was found is opened at that width too (``found_code.py``): what it did not have is still there, and what
  it had and nobody was asked about is one line. Where it could not be asked, or a page not be measured, a person decides. So
  they do where it does not show again what was approved to go: a build folder that no snapshot holds has the change in it still.
* What told one item of a list from another may go with the old look: every text is there, and nobody sees any more which of
  them is urgent. That is read from the change (``look/marks.py``), because a coding agent restyles pages nobody opens, and it is
  a note like a text that is gone. The linked pages that were not opened are named at the end.
* A page that was read only after the checks had changed the app's data (``Look.after_checks``) may miss a text for that, and
  show another. Neither starts a turn.

The sentences here are Contexer's. What a page says (its address, its elements, its texts) travels in ``seen``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict

from contexer.checkpoint.shadow import SnapshotError
from contexer.contract import Contract
from contexer.contract.restyle import Direction, Item, Restyle
from contexer.contract.store import approved_automatically
from contexer.crew.reviewer import ReviewNote
from contexer.crew.transcript import Masker
from contexer.gate.models import LookSummary, RestyledItem, RestyleSummary
from contexer.graph.context import RunContext
from contexer.graph.found_code import on_the_found_code
from contexer.graph.look import (
    RunIt,
    _checks_act,
    _findings,
    _keep,
    _looks,
    _said,
    _session,
    _settings,
    _with_pictures_of,
    looks_worse,
    spent_on_advice,
)
from contexer.graph.replays import _app_answers
from contexer.graph.state import LoopState
from contexer.look import drawn
from contexer.look.arrived import Arrived, Part, arrived, first_font
from contexer.look.compare import not_measured_again, only_unread, seen_whole, still_there
from contexer.look.directions import as_a_look, font_stack
from contexer.look.keep import newly_said, no_longer_said, worded
from contexer.look.marks import Mark, marks_gone
from contexer.look.measure import PAGE_SECONDS, VIEWPORT, LookMeter, measure_pages
from contexer.look.models import Finding, Look, Looks, Parts
from contexer.look.pages import not_opened
from contexer.look.parts import Change, changed
from contexer.look.paths import page_of
from contexer.look.said import SaidMeter
from contexer.look.words import explain, seen, widths_said
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, masking

logger = logging.getLogger(__name__)

AGAIN_DIR = "again"  # in an attempt's folder: the pictures of the pages that were opened once more
AGAIN_SECONDS = 40.0  # for all of those together
BETWEEN_DIR = "between"  # the same for the pages at widths drawn by chance
BETWEEN_SECONDS = 60.0  # for each of those widths
# A page that could not be measured there is opened again by itself: this long for it at one width, and for all of those together.
ALONE_SECONDS, ALL_ALONE_SECONDS = 30.0, 120.0
MAX_NAMED = 3  # things a sentence names; the rest are counted
MAX_CHANGES_NAMED = 4  # changes that were not on the list, in a sentence
MAX_TEXTS_NAMED = 5  # texts of one page that a note quotes, in its block
_LONGEST_TEXT = 120
# An address that can stand in a sentence. Any other is the page talking.
_PLAIN_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,60}")


def restyle_of(contract: Contract | None) -> Restyle | None:
    """What a person approved to go and to come, when the contract is about that."""
    return contract.restyle if contract is not None else None


def keeps_its_look(ctx: RunContext) -> bool:
    """Whether the app stays as it is but for what is on the list."""
    restyle = restyle_of(ctx.contract)
    return restyle is not None and restyle.style == "own"


def measure_whatever_is_set(ctx: RunContext) -> None:
    """The pages are measured, and what the change breaks on them may be repaired, also with ``[look] mode = "off"``."""
    if restyle_of(ctx.contract) is not None and ctx.settings.look != "repair":
        ctx.settings = ctx.settings.model_copy(update={"look": "repair"})


def taken_as_said(ctx: RunContext, state: LoopState, contract: Contract | None, correction: str) -> dict[str, Any]:
    """A correction in such a run: it goes to the coding agent with the whole job, in the person's words. {} for another contract.

    Nothing is drafted from it. The checks were read from the pages and the list was measured, so there is nothing a model
    could change in them that a person would want approved again.
    """
    if not correction or restyle_of(contract) is None:
        return {}
    ctx.event("strategy", "The correction goes to the coding agent as you wrote it; the approved list and the checks stand.")
    return {"correction": "", "corrections": [*state.get("corrections", []), correction], "restate": correction}


# -- before the first turn ----------------------------------------------------------------------------------------


def refused(ctx: RunContext, state: LoopState, updates: dict[str, Any]) -> dict[str, Any]:
    """Why no coding turn is to be paid for, as the end of the run; {} when there is something to do and to measure."""
    restyle = restyle_of(ctx.contract)
    if restyle is None or state.get("n", 0) > 0 or updates.get("terminal"):
        return {}
    before = _looks(ctx, 0)
    unknown = not_measured_again(restyle.remove, before or Looks(), before=before)
    unread = only_unread(unknown, before or Looks(), before=before)  # another slide may be on top after the change
    if len(unknown) == len(restyle.remove) and not unread:
        why = str((updates.get("look_before") or state.get("look_before") or {}).get("why") or "").rstrip(".")
        reason = (
            f"The pages could not be measured{f' ({why})' if why else ''}, so nobody could say afterwards whether anything on the list is gone. "
            "No coding turn was spent."
        )
        return {"terminal": "needs_human", "reason": reason}
    assert before is not None
    if not unknown and not still_there(restyle.remove, before, before=before):
        reason = "Nothing of what was approved to go is on the pages any more, so there is nothing to do. No coding turn was spent."
        return {"terminal": "needs_human", "reason": reason}
    if unknown:
        ctx.event("strategy", _not_seen_yet(unknown, unread, len(restyle.remove), before))
    return {}


def _not_seen_yet(unknown: Sequence[Item], unread: Sequence[Item], of: int, before: Looks) -> str:
    """Why some things of the list were not seen when the run began. A page that took too long is not a page with a fault."""
    paths = {item.path for item in unknown if item not in unread}
    whys = {look.problem.rstrip(".") for look in before.looks if look.problem and look.as_opened and look.path in paths}
    why = f" ({whys.pop()})" if len(whys) == 1 else ""
    because = [f"{_pages(item.path for item in unknown if item not in unread)} not measured in full{why}"] if paths else []
    because += [f"{NOT_JUDGED}{_where(unread)}"] if unread else []
    one = len(unknown) == 1
    return (
        f"{_things(len(unknown), of)} could not be looked for before the change, because {' and '.join(because)}. "
        f"{'It stays' if one else 'They stay'} on the list and {'is' if one else 'are'} looked for again after the change."
    )


# -- after an attempt whose checks passed -------------------------------------------------------------------------


@dataclass
class _Compared:
    """One attempt against the approved list."""

    of: int = 0
    there: list[tuple[Item, Finding]] = field(default_factory=list)
    unknown: list[Item] = field(default_factory=list)  # their page was not measured again
    unjudged: list[Item] = field(default_factory=list)  # those of them whose page was, and nobody could tell whether the text can be read
    # Gone at the usual widths. At one that was drawn there is something of the kind, and the app as it was found did not settle whose.
    unsure: list[tuple[Item, Finding]] = field(default_factory=list)
    why_unsure: str = ""  # as a part of a sentence, like the next one
    ask: dict[int, list[str]] = field(default_factory=dict)  # by width: the pages to ask it about
    about: dict[str, list[str]] = field(default_factory=dict)  # by page: the rules of what is asked about
    unseen: list[tuple[Item, list[int]]] = field(default_factory=list)  # and these on a page that was not measured there, or not in full: where
    why_unseen: str = ""  # what was tried, as the end of a sentence
    own: list[Finding] = field(default_factory=list)  # others of the kind there, which the app had before
    lost: dict[str, list[str]] = field(default_factory=dict)  # by page: the texts nobody can read there any more
    added: dict[str, list[str]] = field(default_factory=dict)  # by page: the texts it did not say before
    other_data: set[str] = field(default_factory=set)  # pages that were read only after the checks had changed the app's data
    changes: list[Change] = field(default_factory=list)  # what was to stay and is not as it was
    unread: list[str] = field(default_factory=list)  # pages nobody could read again, so what they lost is not known
    look: Direction | None = None  # the look that was chosen; None where the app's own was to stay
    arrived: Arrived | None = None  # and what of it is on the pages
    # Where the app's own look was to stay: the pages nobody could compare.
    uncompared: list[_Uncompared] = field(default_factory=list)
    one_way: list[str] = field(default_factory=list)  # pages that were seen at the usual widths only
    widths: list[int] = field(default_factory=list)  # those
    marks: list[Mark] = field(default_factory=list)  # what told items of a list apart in the code, and does not any more
    not_opened: list[str] = field(default_factory=list)  # pages that others link to and nobody looked at

    @property
    def items(self) -> list[Item]:
        """What is still there, each once, in the order of the list."""
        once: list[Item] = []
        for item, _ in self.there:
            if item not in once:
                once.append(item)
        return once

    @property
    def open(self) -> int:
        return len(self.items) + len(self.unknown) + len(self.unsure) + len(self.unseen)

    @property
    def lost_its_look(self) -> list[Change]:
        """What the app was recognised by and is not any more, where it was to stay."""
        return [one for one in self.changes if one.decides]

    @property
    def missing(self) -> list[Part]:
        """What the chosen look is recognised by and is on none of the pages."""
        return [part for part in _DECIDES if self.arrived is not None and self.arrived.nowhere(part)]

    @property
    def undecided(self) -> bool:
        """Nobody can say whether the look is the one that was approved."""
        return bool(self.uncompared) or (self.arrived is not None and not self.arrived.read)

    @property
    def not_seen(self) -> list[str]:
        """The pages that opening them once more may tell something about."""
        return list(dict.fromkeys([*(item.path for item in self.unknown), *self.unread, *(one.path for one in self.uncompared if one.why != "before")]))


def _compared(ctx: RunContext, restyle: Restyle, n: int, *, between: bool = True) -> _Compared:
    """``between``: with what was seen at the widths that were drawn, which an attempt is opened at only when it is about to be handed over."""
    before, after, own = _looks(ctx, 0) or Looks(), _looks(ctx, n) or Looks(), keeps_its_look(ctx)
    there_too = after.between if between and after.between is not None else Looks(widths=[])
    pages, look = _pages_of(restyle, before), None if own else restyle.direction
    named = as_a_look(look) if look is not None else None
    there = still_there(restyle.remove, after, before=before, named=named)
    unknown = not_measured_again(restyle.remove, after, before=before, named=named)
    untouched = there_too.as_found or Looks()
    other = drawn.compared(restyle.remove, there_too, untouched, before=before, known=[item for item, _ in there], named=named)
    there += other.there
    known = [item for item, _ in there]
    unknown = [item for item in unknown if item not in known]
    unjudged = only_unread(unknown, after, before=before)
    unsure = [(item, finding) for item, finding in other.unsure if item not in unknown]
    known += [*unknown, *(item for item, _ in unsure)]
    dark = {look.path for look in before.looks for page in look.pages if page.scheme == "dark"}
    left = [item for item in restyle.remove if between and item not in known and item.rule != "new-size"]  # a size is not asked after there
    missed = [(item, _missed(there_too, item.path, item.when, dark=item.path in dark)) for item in left]
    unseen = [(item, widths) for item, widths in missed if widths or not there_too.widths]
    unread = [(item, widths) for item, widths in other.unread if item in left and not any(item == one for one, _ in unseen)]
    other_data = set(_read(after)) - {look.path for look in after.looks if look.as_opened and look.texts and not look.after_checks}
    return _Compared(
        of=len(restyle.remove),
        there=there,
        unknown=unknown,
        unjudged=unjudged,
        unsure=unsure,
        why_unsure=_why_unsure(untouched, unsure),
        ask=other.ask if there_too.as_found is None else {},
        about=other.about,
        unseen=[*unseen, *unread],
        why_unseen="; ".join(filter(None, [_why_unseen(there_too, [item.path for item, _ in unseen]), f"{NOT_JUDGED}{_where([item for item, _ in unread])}" if unread else ""])),
        own=other.own,
        lost=_lost(before, after),
        added=_added(before, after, but=other_data),
        other_data=other_data,
        changes=changed(before, after, restyle.remove, own=own),
        unread=[path for path in _read(before) if path not in _read(after)],
        look=look,
        arrived=arrived(look, after, pages) if look is not None else None,
        uncompared=_uncompared(before, after, pages) if own else [],
        one_way=[path for path in pages if between and (_missed(there_too, path) or not there_too.widths)],
        widths=after.widths,
        marks=_marks(ctx, n),
        not_opened=not_opened([*before.looks, *after.looks], [*before.opened, *after.opened]),
    )


def _marks(ctx: RunContext, n: int) -> list[Mark]:
    """What told items of a list apart before attempt ``n`` and does not after it. Read once, and never fails a run."""
    snapshots = ctx.mirror.get("snapshots") or {}
    if n not in ctx.marks_gone and {"0", str(n)} <= snapshots.keys():
        try:
            ctx.marks_gone[n] = marks_gone(Masker(ctx.secrets()).text(ctx.shadow.diff(snapshots["0"], snapshots[str(n)], max_chars=None, whole=True)))
        except SnapshotError as exc:
            logger.debug("What told items of a list apart was not looked for: %s", type(exc).__name__)
    return ctx.marks_gone.get(n, [])


def _pages_of(restyle: Restyle, before: Looks) -> list[str]:
    """The approved pages as the looks name them."""
    return list(dict.fromkeys(_path_of(address, before) for address in restyle.pages))


def _path_of(address: str, before: Looks) -> str:
    return before.opened.get(address) or page_of(address)


def _missed(there: Looks, path: str, when: str = "", *, dark: bool = False) -> list[int]:
    """The widths at which this page was not seen whole: the rule of the usual ones (``not_measured_again``), for each by itself."""
    looks = [look for look in there.looks if look.path == path and not look.missing]
    return [width for width in there.widths if not any(seen_whole(look, [width], when, dark=dark) for look in looks)]


# Of a page of the app as it was found that does not show again what was approved to go.
ANOTHER_APP = "it did not show what was approved to go"
# Of a text that something lies over now, that stands on a photo, or that nobody got to in time.
NOT_JUDGED = "nobody could tell whether the text can be read"


def _why_unsure(untouched: Looks, unsure: Sequence[tuple[Item, Finding]]) -> str:
    """Why the app as it was found did not say whose these are."""
    unseen = [f.path for item, f in unsure if _missed(untouched.model_copy(update={"widths": f.widths}), f.path, item.when)]
    said = [f"the app as it was found could not be asked: {_why_unseen(untouched, unseen)}"] if unseen else []
    # An element that has only the hash of a build for a name, or one of several that nothing tells apart.
    return "; ".join([*said, *(["the app as it was found had something there that may be either"] if len(unseen) < len(unsure) else [])])


def _why_unseen(looks: Looks, paths: Sequence[str]) -> str:
    """What was tried, and only that: ``/ was not opened there, because the app did not start``."""
    whys: dict[str, list[str]] = {}
    for path in dict.fromkeys(paths):
        tried = [look for look in looks.looks if look.path == path]
        problem = next((look.problem for look in reversed(tried) if look.problem), "")
        if not tried:
            why = f"not opened there{f', because {looks.why}' if looks.why else ''}"
        elif problem == ANOTHER_APP:
            why = (
                "opened with the files from before the change, and what was approved to go was not there, so that was not the app the list was made from "
                "(a build folder or a database that no snapshot holds may have the change in it still)"
            )
        elif any(look.pages for look in tried):
            why = f"not measured there in full{f' ({problem})' if problem else ''}"
        else:
            why = f"not measured there{f' ({problem})' if problem else ''}"
        whys.setdefault(why, []).append(path)
    return "; ".join(f"{_pages(those)} {why}" for why, those in whys.items())


_DECIDES: tuple[Part, ...] = ("ground", "heading-font")  # what a look is recognised by; an accent that is nowhere is only said


@dataclass(frozen=True)
class _Uncompared:
    """A page of which nobody can say whether it looks as it did."""

    path: str
    why: Literal["before", "after", "ground"]  # it could not be read then, or it stands on no plain colour any more
    stood_on: str = ""  # with "ground": the colour it had


def _uncompared(before: Looks, after: Looks, pages: Iterable[str]) -> list[_Uncompared]:
    then, now = _parts_of(before), _parts_of(after)
    found: list[_Uncompared] = []
    for path in pages:
        if path not in then:
            found.append(_Uncompared(path, "before"))
        elif path not in now:
            found.append(_Uncompared(path, "after"))
        elif then[path][0].page and not any(parts.page for parts in now[path]):
            found.append(_Uncompared(path, "ground", then[path][0].page))
    return found


def _parts_of(looks: Looks) -> dict[str, list[Parts]]:
    parts: dict[str, list[Parts]] = {}
    for look in looks.looks:
        if look.as_opened and not look.missing and look.parts is not None:
            parts.setdefault(look.path, []).append(look.parts)
    return parts


def _read(looks: Looks) -> list[str]:
    return list(dict.fromkeys(look.path for look in looks.looks if look.as_opened and look.texts))


def _lost(before: Looks, after: Looks) -> dict[str, list[str]]:
    """The texts of each page as it opened before that no opening of it after shows. A page nobody read again has none."""
    lost: dict[str, list[str]] = {}
    for look in before.looks:
        if not look.as_opened or not look.texts or look.path in lost:
            continue
        readings = [again.texts for again in after.looks if again.path == look.path and again.as_opened and again.texts]
        if not readings:
            continue
        gone = no_longer_said(look.texts, readings[0])
        for reading in readings[1:]:
            too = set(no_longer_said(look.texts, reading))
            gone = [text for text in gone if text in too]
        if gone:
            lost[look.path] = gone
    return lost


def _added(before: Looks, after: Looks, *, but: Collection[str]) -> dict[str, list[str]]:
    """The texts that every opening of a page shows now and none did before. Not of the pages in ``but``: a check may have added the row."""
    added: dict[str, list[str]] = {}
    for path in _read(before):
        was = [text for look in before.looks if look.path == path and look.as_opened for text in look.texts]
        readings = [newly_said(was, again.texts) for again in after.looks if again.path == path and again.as_opened and again.texts]
        if path in but or not readings:
            continue
        in_all = set.intersection(*(set(map(worded, reading)) for reading in readings))
        if new := [text for text in readings[0] if worded(text) in in_all]:
            added[path] = new
    return added


async def still_open(ctx: RunContext, state: LoopState, run_it: RunIt) -> list[ReviewNote]:
    """What the passing attempt left undone, as notes that may start its one repair; said in one line. [] in any other run.

    ``run_it``: how the app comes to run on the files as they are when it does not, which is so after a resume. Without it a run
    that was stopped here would be looked at at the usual widths only.
    """
    restyle = restyle_of(ctx.contract)
    if restyle is None:
        return []
    n = state["n"]
    if restyle.direction is not None:
        ctx.look_findings.pop(n, None)
        _findings(ctx, state, n, known=[as_a_look(restyle.direction)])  # its values are not "new to this app"
    found = _compared(ctx, restyle, n)
    why = "" if _app_answers(ctx) or (_looked_at_the_drawn(ctx, n) and not found.ask) else await run_it(ctx)
    again = [*found.lost, *found.added, *(path for one in found.changes for path in one.paths), *found.not_seen]
    if again:
        await _open_again(ctx, n, list(dict.fromkeys(again)))
    await _open_at_other_widths(ctx, n, restyle, why)
    await _ask_the_untouched(ctx, state, restyle, run_it, why)
    found = _compared(ctx, restyle, n)
    left = found.open + len(found.lost) + len(found.changes) + len(found.missing) + len(found.uncompared) + len(found.marks)
    ctx.event("strategy", " ".join(part for part in (f"After attempt {n}:", _line(found), _caveat(found)) if part), left=left)
    return _notes(found)


def _notes(found: _Compared) -> list[ReviewNote]:
    def note(explanation: str, where: str, **more: Any) -> ReviewNote:
        return ReviewNote(**{"source": "browser", "category": "look", "backed": True, "severity": "medium", **more}, explanation=explanation, seen=where)

    notes = [note(f"This was approved to go and is still there: {explain(finding)}", seen(finding)) for _, finding in found.there]
    notes += [
        note(
            f"This was approved to go, and {NOT_JUDGED if item in found.unjudged else 'its page was not measured'} again, so nobody can say whether it is gone: {item.said}",
            item.path,
            for_person=True,
        )
        for item in found.unknown
    ]
    notes += [
        note(
            f"This may be what was approved to go, moved or renamed, or something the app has of its own at {widths_said(finding.widths)}. The list was "
            f"made at {widths_said(found.widths)}, and the app as it was found did not settle it, so nobody can say. {explain(finding)}",
            seen(finding),
            for_person=True,
        )
        for _, finding in found.unsure
    ]
    notes += [
        note(
            f"This was approved to go and is gone at {widths_said(found.widths)}. It could not be looked for at other widths, so nobody can say whether it "
            f"is gone there: {item.said}",
            item.path,
            for_person=True,
        )
        for item, _ in found.unseen
    ]
    for path, texts in found.lost.items():
        many, quoted = len(texts), _quoted(path, texts)
        gone = f"{many} text{'' if many == 1 else 's'} that could be read on this page before the change cannot be read there any more."
        if path in found.other_data:
            notes.append(note(f"{gone} The checks had changed the app's data by then and nothing put it back, so that may be why.", quoted, for_person=True))
        else:
            notes.append(note(f"{gone} Show {'it' if many == 1 else 'them'} again, in the same words.", quoted, severity="high"))
    notes += [
        note(
            "Items of a list were told apart by how they look, and are not any more: the code chose a class or a style by this condition, and nothing shows it "
            "now. Show it again on every item it is true for, in the look the pages have now: a short word, or a colour of that look for its text. What was "
            "approved to go stays gone.",
            f"{mark.says}{f' chose {_chose(mark)}' if any(mark.chose) else ''}",
            file=mark.file,
            source="scan",  # read from the change, and not in the browser
            severity="high",
        )
        for mark in found.marks
    ]
    for one in found.changes:
        if one.unsure or (one.kind == "picture" and found.other_data.issuperset(one.paths)):
            notes.append(note(f"This was not on the list: {one.said}", one.seen, for_person=True))
            continue
        # A picture is something the page says, as its texts are.
        back = "Show it again, in its place and its size. A gradient or a glow in it becomes a flat colour." if one.kind == "picture" else "Put it back as it was."
        notes.append(note(f"This was not on the list and was to stay: {one.said} {back}", one.seen, severity="high" if one.kind == "picture" else "medium"))
    for part in found.missing:
        assert found.look is not None and found.arrived is not None
        what = (
            f"no page stands on its ground. Give every page the background {found.look.light.paper}."
            if part == "ground"
            else f"most of the headings are not set in its font. Set them in {font_stack(found.look.heading_font) or 'the font the project has for it'}."
        )
        notes.append(note(f"The look that was chosen has not come: {what}", ", ".join(found.arrived.asked[part])))
    for one in found.uncompared:
        if one.why == "ground":
            said = f"This page stood on {one.stood_on} and stands on a picture or a gradient now, which was not on the list. Put the colour back."
        else:
            said = f"Nobody can say whether this page kept the app's own look: it could not be read {one.why} the change."
        notes.append(note(said, one.path, for_person=one.why != "ground"))
    if found.arrived is not None and not found.arrived.read:
        notes.append(note("Nobody can say whether the look that was chosen has come, because no page could be read after the change.", "", for_person=True))
    for path, texts in found.added.items():
        one = len(texts) == 1
        new = f"{len(texts)} text{' on this page was' if one else 's on this page were'} not there before the change."
        read = f"Read {'it' if one else 'them'}: only a person can say whether {'it is' if one else 'they are'} true."
        notes.append(note(f"{new} {read}", _quoted(path, texts), severity="low", for_person=True))
    return notes


def _chose(mark: Mark) -> str:
    return " or ".join(f'"{one}"' for one in mark.chose if one)


def _quoted(path: str, texts: Sequence[str]) -> str:
    """Some of them in the order of the page: the longest, because a claim is longer than a label."""
    longest = sorted(range(len(texts)), key=lambda n: -len(texts[n]))[:MAX_TEXTS_NAMED]
    quoted = [text if len(text) <= _LONGEST_TEXT else f"{text[:_LONGEST_TEXT].rstrip()}..." for text in (texts[n] for n in sorted(longest))]
    more = len(texts) - len(quoted)
    return f"{path}: {' | '.join(quoted)}{f' and {more} more' if more else ''}"


def _names_them(many: int, by_page: Mapping[str, Sequence[str]]) -> str:
    """What the review does with these texts, as the end of a sentence."""
    if any(len(texts) > MAX_TEXTS_NAMED for texts in by_page.values()):
        return "the review names the longest of them"
    return f"the review names {'it' if many == 1 else 'them'}"


def without_what_is_open(notes: Sequence[ReviewNote], left: Sequence[ReviewNote]) -> list[ReviewNote]:
    """``notes`` of any run (graph/look.py) but for those that ``left`` says already, as something that was to go."""
    return [note for note in notes if not any(note.seen == mine.seen and mine.explanation.endswith(note.explanation) for mine in left)]


async def _open_again(ctx: RunContext, n: int, paths: Sequence[str]) -> None:
    """Open these pages once more, and measure and read them: a text that came late is not gone, and a page may have taken too long."""
    before, after = _looks(ctx, 0) or Looks(), _looks(ctx, n) or Looks(widths=_settings(ctx).widths)
    addresses = {path: address for address, path in before.opened.items()}
    meter = SaidMeter(ctx.attempt_dir(n).path / AGAIN_DIR, _settings(ctx).widths)
    wanted = [addresses.get(path, path) for path in paths if path in addresses or ":id" not in path]
    await _open(ctx, {VIEWPORT[0]: wanted}, {VIEWPORT[0]: meter}, AGAIN_SECONDS)
    config = ctx.config()
    acted = not (config is not None and config.app.reset) and _checks_act(ctx)
    seen_again = [look.model_copy(update={"after_checks": acted}) for look in meter.looks if look.pages]
    if seen_again:
        after.looks += _with_pictures_of(ctx, ctx.attempt_dir(n).path / AGAIN_DIR, seen_again)
        _keep(ctx, n, after)


def _looked_at_the_drawn(ctx: RunContext, n: int) -> bool:
    after = _looks(ctx, n)
    return after is not None and after.between is not None and after.between.measured


async def _open_at_other_widths(ctx: RunContext, n: int, restyle: Restyle, why: str = "") -> None:
    """Look at the approved pages of an attempt that passed at widths that are drawn now, once. ``why``: why no app runs to open them in.

    The next turn may be told them, so an attempt after this one gets others.
    """
    after = _looks(ctx, n)
    if after is None or _looked_at_the_drawn(ctx, n):
        return
    known = [width for m in range(1, n) if (earlier := _looks(ctx, m)) is not None and earlier.between is not None for width in earlier.between.widths]
    widths = drawn.draw([*_settings(ctx).widths, *after.widths, *known])
    wanted = dict.fromkeys(widths, _addresses(restyle))
    after.between = Looks(widths=widths, why=why) if why else await _opened_at(ctx, ctx.attempt_dir(n).path / BETWEEN_DIR, wanted)
    _keep(ctx, n, after)


async def _ask_the_untouched(ctx: RunContext, state: LoopState, restyle: Restyle, run_it: RunIt, why: str) -> None:
    """Look at the pages as they were found, only those and at only the widths where something of the kind is there now. Once."""
    n, after, before = state["n"], _looks(ctx, state["n"]), _looks(ctx, 0) or Looks()
    found = _compared(ctx, restyle, n)
    ask = found.ask
    if after is None or after.between is None or not ask:
        return
    folder = ctx.attempt_dir(n).path / BETWEEN_DIR
    known_by = _known_by(restyle, found, before)
    wanted: dict[int, list[str]] = {}
    for path, shown in known_by.items():
        for width in sorted({*(width for width, paths in ask.items() if path in paths), *shown}) if shown else ():
            wanted.setdefault(width, []).extend(address for address in _addresses(restyle) if _path_of(address, before) == path)

    async def look() -> Looks:
        try:
            missing = await run_it(ctx)  # it was started for this, so nobody is signed in to it
            return Looks(why=missing) if missing else await _opened_at(ctx, folder, wanted)
        finally:
            ctx.signed_in_state = None  # this app is stopped after it, and the next replay signs in by itself

    seen_then, problem = Looks(), ""
    if wanted:
        seen_then, problem, _ = await on_the_found_code(
            ctx,
            state,
            lambda: why or "nothing runs it",
            look,
            same=None,  # the build of the attempt may be in no snapshot
            said=f"{_pages(known_by, 'have', 'has')} something at {widths_said(sorted(ask))} that was approved to go or that the app had there before: opened once",
            doing=f"Opening {'a page' if len(known_by) == 1 else f'{len(known_by)} pages'} at {widths_said(sorted(ask))}",
            start_again=True,
        )
    after.between.as_found = _of_the_list(seen_then or Looks(why=problem), known_by, sorted(ask))
    _keep(ctx, n, after)


def _known_by(restyle: Restyle, found: _Compared, before: Looks) -> dict[str, dict[int, Any]]:
    """What each page that is asked about something has to show again: what was approved on it of that kind (``drawn.py: to_show``).

    Not all of the list. A pale "Saved just now" says something else a minute later, and is no reason to doubt a gradient.
    """
    return {path: drawn.to_show([item for item in restyle.remove if item.rule in rules], path, before) for path, rules in found.about.items()}


def _of_the_list(seen: Looks, known_by: Mapping[str, Mapping[int, Any]], widths: list[int]) -> Looks:
    """What was seen of the app as it was found at ``widths``, of the pages that are known to be the ones the list was made from.

    ``known_by``: what each has to show again, by usual width (``drawn.py: to_show``). A page that does not counts as not
    seen, with why. It may be another app, or show its things now and then: neither says whose a thing is.
    """
    found = Looks(widths=widths, why=seen.why)
    for path, shown in known_by.items():
        its = [look for look in seen.looks if look.path == path]
        if not shown:
            its = [Look(path=path, problem="nobody had seen on it what was approved to go")]
        elif its and not drawn.shows(seen, path, shown):
            usual = [look for look in its if not look.pages or any(page.width in shown for page in look.pages)]
            whole = {page.width for look in usual if not look.problem for page in look.pages}
            another = NOT_JUDGED if drawn.not_judged(seen, path, shown) else ANOTHER_APP
            its = [Look(path=path, problem=another if whole >= shown.keys() else next((look.problem for look in reversed(usual) if look.problem), ""))]
        found.looks += [look for look in its if not look.pages or any(page.width in widths for page in look.pages)]
    return found


def _addresses(restyle: Restyle) -> list[str]:
    return [address for address in restyle.pages if "${" not in address]


async def _opened_at(ctx: RunContext, folder: Path, wanted: Mapping[int, Sequence[str]]) -> Looks:
    """The addresses of each width, each in a window that has the width from the start.

    A page that could not be measured is opened once more, alone and with more time: a machine that is busy is no news of the app.
    """
    found, before = Looks(widths=list(wanted)), _looks(ctx, 0) or Looks()

    async def look(at: Mapping[int, Sequence[str]], seconds: float, limit: float = PAGE_SECONDS) -> None:
        meters = {width: LookMeter(folder, [width], shots=False, limit=limit) for width in at}
        found.why = await _open(ctx, at, meters, seconds)
        found.looks += [one for meter in meters.values() for one in meter.looks]

    await look(wanted, BETWEEN_SECONDS * len(wanted))
    began = time.monotonic()
    for address in dict.fromkeys(address for addresses in wanted.values() for address in addresses):
        left = ALL_ALONE_SECONDS - (time.monotonic() - began)
        missed = [width for width in _missed(found, _path_of(address, before)) if address in wanted[width]]
        if missed and left > 0:
            await look(dict.fromkeys(missed, [address]), left, ALONE_SECONDS)
            if found.why:  # it is not this page alone that cannot be opened
                break
    return found


async def _open(ctx: RunContext, wanted: Mapping[int, Sequence[str]], meters: Mapping[int, LookMeter], seconds: float) -> str:
    """Open pages of the running app, as the replay left it but with its data put back. Never fails a run. Why not, or ''.

    ``wanted``: the addresses by how wide the window is that they are opened in. ``meters``: what measures them, by the same.
    """
    app, folder = ctx.app, next(iter(meters.values())).folder
    if app is None or not _app_answers(ctx) or folder is None or not any(wanted.values()):
        return "" if _app_answers(ctx) else "the app was not running"
    try:
        session = _session(ctx, folder)
        if session.routes_error is not None:
            return "a route of [checks.routes] cannot be used"
        if session.auth is not None and ctx.signed_in_state is None:
            return "nothing had signed in to the app"
        put_back = session.reset_before_each(app)
        if put_back is not None and await put_back() is not None:
            return "the [app] reset did not work"
        pause = max(session.verifier.runner.pause, ctx.runner.limits.pace)  # as between two checks

        async def each() -> None:
            for number, (width, meter) in enumerate(meters.items()):
                await asyncio.sleep(pause if number else 0)
                await measure_pages(
                    app.url,
                    wanted[width],
                    meter,
                    storage_state=ctx.signed_in_state,
                    routes=session.routes,
                    headless=ctx.runner.headless,
                    navigation_timeout=ctx.runner.navigation_timeout,
                    timeout_scale=DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0,
                    pause=pause,
                    width=width,
                )

        with masking(session.verifier.runner.secrets):
            await asyncio.wait_for(each(), seconds)
    except TimeoutError:
        ctx.event("strategy", f"The pages were not all opened a second time: it took longer than {seconds:.0f} s.")
        return f"opening the pages took longer than {seconds:.0f} s"
    except Exception as exc:  # noqa: BLE001 - looking must never cost a run: what the first look said stands
        ctx.event("strategy", f"The pages were not all opened a second time: {_said(ctx, exc)}.")
        return f"the browser did not get there ({type(exc).__name__})"
    return ""


async def worse_after_repair(ctx: RunContext, state: LoopState) -> str:
    """Why the repair turn is not kept although every check passes, or '': the pages are further from what was approved after it.

    The look comes first, the app's own or the one that was chosen. A repair that brings it back is kept with more of the
    list on the pages, or more that is broken: they are the person's pages then, and what is wrong with them is said. In any
    other run only what is broken counts.

    A page nobody could measure is opened once more, and what is not known of it then counts for neither side: a slow
    machine is no reason to throw a good repair away. The end of the run says what nobody saw.
    """
    restyle, accepted = restyle_of(ctx.contract), state.get("review_passed")
    if restyle is None or accepted is None or not spent_on_advice(state):
        return looks_worse(ctx, state)
    n = state["n"]
    was, now = _compared(ctx, restyle, accepted, between=False), _compared(ctx, restyle, n, between=False)
    if now.not_seen:
        await _open_again(ctx, n, now.not_seen)
        now = _compared(ctx, restyle, n, between=False)
    lost, left = (len(found.lost_its_look) + len(found.missing) for found in (was, now))
    if lost != left:
        what = "the pages had lost more of the app's own look" if now.look is None else "less of the look that was chosen was on the pages"
        return f"{what} after it than before it" if left > lost else ""
    nobody_knows = [*was.unknown, *now.unknown]
    then, there = (sum(item not in nobody_knows for item in found.items) for found in (was, now))
    more = f"more of what was approved to go was on the pages after it ({there}) than before it ({then})" if there > then else ""
    return looks_worse(ctx, state) or more


# -- for the report ----------------------------------------------------------------------------------------------------


def what_became_of_it(ctx: RunContext, n: int | None) -> RestyleSummary | None:
    """The approved list for run.json, the report and the pull request: each thing with its state after attempt ``n``.

    ``None`` for the number of an attempt when none was kept: then the files are as they were, and so is all of it.
    """
    restyle = restyle_of(ctx.contract)
    if restyle is None:
        return None
    found = _compared(ctx, restyle, n) if n else _Compared(there=[])
    items: list[RestyledItem] = []
    for item in restyle.remove:
        unseen = [widths for other, widths in found.unseen if other == item]
        at = {width for other, finding in (*found.there, *found.unsure) if other == item for width in finding.widths}.union(*unseen)
        if not n or item in found.items:
            state = "still there"
        elif unseen or item in found.unknown:
            state = "not measured"
        else:
            state = "unclear" if at else "gone"
        said = _what_is_left(item, found)[0] if item in found.items else item.said
        items.append(RestyledItem(said=said, path=item.path, seen=item.seen, state=state, widths=sorted(at)))
    fresh = restyle.style == "fresh" and restyle.direction is not None
    approval = ctx.contract.approval if ctx.contract is not None else None
    return RestyleSummary(
        style=restyle.style,
        look=restyle.direction.name if fresh and restyle.direction is not None else "",
        items=items,
        by_person=approval is None or not approved_automatically(approval.by),
    )


class ForTheRepair(TypedDict):
    """What the turn that repairs the rest is told beside the notes (``crew/reviewer.py: restyle_repair_prompt``)."""

    gone: list[str]  # of the approved list, in Contexer's own words
    own: bool
    put_back: bool  # something changed that was to stay


def for_the_repair(ctx: RunContext, n: int) -> ForTheRepair:
    now, restyle = what_became_of_it(ctx, n), restyle_of(ctx.contract)
    gone = [item.said for item in now.items if item.state == "gone"] if now is not None else []
    found = _compared(ctx, restyle, n) if restyle is not None else _Compared()
    put_back = bool(found.marks) or any(not one.unsure for one in found.changes)
    return ForTheRepair(gone=gone, own=keeps_its_look(ctx), put_back=put_back)


def left_by_a_cut_short_run(ctx: RunContext, n: int | None) -> tuple[LookSummary | None, str]:
    """For a run that did not reach its own end: the list in the files it leaves (attempt ``n``), and what to say of it. Never fails the stop.

    What is measured by then counts, and nothing is measured any more. So a thing may be gone and nobody can say it.
    """
    try:
        restyle = what_became_of_it(ctx, n)
        if restyle is None:
            return None, ""
        unknown = any(item.state == "not measured" for item in restyle.items)
        restyle.cut_short = unknown or not n
        look = LookSummary(mode=ctx.settings.look, widths=list(_settings(ctx).widths), why="the run ended before its pages were measured to the end", restyle=restyle)
        return look, " The pages were not measured to the end, so nobody can say yet whether what was approved to go is gone." if unknown else ""
    except Exception:  # noqa: BLE001 - the files go back and run.json is written whatever this says
        return None, ""


# -- the end ------------------------------------------------------------------------------------------------------


@dataclass
class End:
    done: bool  # everything that was approved to go is gone, and was seen to be
    line: str
    caveat: str = ""


def at_the_end(ctx: RunContext, state: LoopState, n: int | None) -> End | None:
    """What came of the approved list in the files that are handed over (attempt ``n``); None for any other run."""
    restyle = restyle_of(ctx.contract)
    if restyle is None or n is None:
        return None
    if restyle.direction is not None and n not in ctx.look_findings:
        _findings(ctx, state, n, known=[as_a_look(restyle.direction)])  # for the report, as in ``still_open``
    found = _compared(ctx, restyle, n)
    done = not found.open and not found.lost_its_look and not found.missing and not found.undecided
    return End(done=done, line=_line(found), caveat=_caveat(found))


def _caveat(found: _Compared) -> str:
    """What a person should know beside the list, and decides nothing."""
    said, many = [], sum(map(len, found.lost.values()))
    if many:
        said.append(
            f"{many} text{'' if many == 1 else 's'} that could be read before the change cannot be read on the same page any more; "
            f"{_names_them(many, found.lost)}."
        )
    if marks := len(found.marks):
        is_, it = (" that told items of a list apart is", "it") if marks == 1 else ("s that told items of a list apart are", "them")
        said.append(f"{marks} mark{is_} gone ({', '.join(mark.says for mark in found.marks)}); the review names {it}.")
    if new := {worded(text) for texts in found.added.values() for text in texts}:  # one of a shared header is one
        said.append(f"{len(new)} text{' is' if len(new) == 1 else 's are'} new on the pages; {_names_them(len(new), found.added)}.")
    if others := [one for one in found.changes if not one.decides]:
        said.append(f"{len(others)} change{' was' if len(others) == 1 else 's were'} not on the list: {_named(others)}.")
    if unread := [path for path in found.unread if not any(one.path == path for one in found.uncompared)]:
        said.append(f"What {_pages(unread, 'say and show', 'says and shows')} now was not compared with before: {'it' if len(unread) == 1 else 'they'} could not be read again.")
    if found.look is not None and found.arrived is not None:
        if found.arrived.nowhere("accent"):
            said.append(f"The accent of the look that was chosen ({found.look.light.accent}) is on no page.")
        if left_out := [path for path in found.arrived.asked["ground"] if any(path in found.arrived.left_out(part) for part in _DECIDES)]:
            said.append(f"{_pages(left_out, 'have', 'has')} not all of the look that was chosen.")
    if one_way := [path for path in found.one_way if not any(item.path == path for item in (*found.unknown, *(item for item, _ in found.unseen)))]:
        said.append(f"{_pages(one_way)} measured in full at {widths_said(found.widths)} only, and not at every other width.")
    if len(found.own) == 1:
        [one] = found.own
        said.append(f"This is {_at(one)} with the files from before the change too, so it counts as your app's own: {_lower(one.said)}.")
    elif found.own:
        said.append(f"These are there with the files from before the change too, so they count as your app's own: {_at_their_widths(found.own)}.")
    if many := len(found.not_opened):
        was, it = ("page that others link to was", "it") if many == 1 else ("pages that others link to were", "them")
        which = f" ({named})" if (named := _plain(found.not_opened)) else ""
        said.append(
            f"{many} {was} not opened{which}, so nobody saw what the change did to {it}: open {it} yourself, or name {it} the next time."
        )
    return " ".join(said)


def _at(one: Finding) -> str:
    return f"at {widths_said(one.widths)} on {_plain([one.path]) or 'a page'}"


def _at_their_widths(findings: Sequence[Finding]) -> str:
    """``a purple gradient, #7c3aed to #db2777, at 1577 px on /``, of each."""
    named = [f"{_lower(one.said)}, {_at(one)}" for one in findings[:MAX_NAMED]]
    return "; ".join([*named, *([f"{len(findings) - MAX_NAMED} more"] if len(findings) > MAX_NAMED else [])])


def _named(changes: Sequence[Change]) -> str:
    more = [f"{len(changes) - MAX_CHANGES_NAMED} more"] if len(changes) > MAX_CHANGES_NAMED else []
    return "; ".join([*(_lower(one.said) for one in changes[:MAX_CHANGES_NAMED]), *more])


def _line(found: _Compared) -> str:
    """How many are gone, how many are not, and how many nobody can tell. Then whether the look is the one that was approved."""
    lost = found.lost_its_look
    kept = [f"The app's own look was to stay, and it did not: {_named(lost)}."] if lost else []
    kept += _not_come(found) if found.look is not None else _nobody_can_say(found.uncompared, too=bool(lost))
    items, unknown = found.items, [item for item in found.unknown if item not in found.unjudged]
    if not found.open:
        return " ".join([f"{_things(found.of, found.of)} approved to go {'is' if found.of == 1 else 'are'} gone.", *kept])
    said = []
    if items:
        named = [_where_seen(item, found) for item in items[:MAX_NAMED]]
        more = [f"{len(items) - MAX_NAMED} more"] if len(items) > MAX_NAMED else []
        said.append(f"{_things(len(items), found.of)} approved to go {_is(items)} still there{_where(items)}: {'; '.join([*named, *more])}.")
    if unknown:
        said.append(f"{_things(len(unknown), found.of)} approved to go {_is(unknown)} on a page that was not measured again{_where(unknown)}, so nobody can say whether {'it is' if len(unknown) == 1 else 'they are'} gone.")
    if unjudged := found.unjudged:
        said.append(
            f"{_things(len(unjudged), found.of)} approved to go could not be looked for again{_where(unjudged)}: {NOT_JUDGED} now, so nobody can say whether "
            f"{'it is' if len(unjudged) == 1 else 'they are'} gone."
        )
    if found.unsure:
        seen_there = _at_their_widths([finding for _, finding in found.unsure])
        said.append(
            f"{_gone_there(found, [item for item, _ in found.unsure])} at every width. What is there may be it, moved or renamed, or the app's own, and "
            f"{found.why_unsure}. There is {seen_there}."
        )
    if found.unseen:
        said.append(f"{_gone_there(found, [item for item, _ in found.unseen])} at other widths: {found.why_unseen}.")
    return " ".join([*said, *kept])


def _gone_there(found: _Compared, items: Sequence[Item]) -> str:
    """Gone where a person looked too, and not known to be gone everywhere."""
    those = "it is" if len(items) == 1 else "they are"
    return f"{_things(len(items), found.of)} approved to go {_is(items)} gone at {widths_said(found.widths)}, and nobody can say whether {those} gone"


def _where_seen(item: Item, found: _Compared) -> str:
    said, widths = _what_is_left(item, found)
    return f"{_lower(said)}{f', at {widths_said(widths)}' if widths else ''}"


def _what_is_left(item: Item, found: _Compared) -> tuple[str, list[int]]:
    """The thing as the list has it, or with how much of it is left; and where, when that is at widths of its own only."""
    left = [finding for other, finding in found.there if other == item]
    widths = {width for finding in left for width in finding.widths}
    one, only_there = left[0], bool(widths) and widths.isdisjoint(found.widths)
    if one.count >= item.count or item.rule == "sideways-scroll":  # that one is of the page, however many push it
        said = one.said if only_there else item.said
    elif one.count == 1:
        said = f"{one.said} (1 of {item.count})"
    else:
        said = re.sub(rf"\b{one.count}\b", f"{one.count} of {item.count}", one.said, count=1)
    return said, sorted(widths) if only_there else []


def _not_come(found: _Compared) -> list[str]:
    """What the chosen look is recognised by and no page has."""
    assert found.look is not None and found.arrived is not None
    if not found.arrived.read:
        return ["No page could be read after the change, so nobody can say whether the look that was chosen has come."]
    what = {
        "ground": f"no page stands on its ground ({found.look.light.paper})",
        "heading-font": f"most of the headings are not set in its font ({first_font(found.look)}, or one that stands in for it)",
    }
    missing = [what[part] for part in found.missing]
    return [f"The look that was chosen has not come: {' and '.join(missing)}."] if missing else []


def _nobody_can_say(pages: Sequence[_Uncompared], *, too: bool) -> list[str]:
    """Why the app's own look cannot be said to have stayed."""
    whys = dict.fromkeys((one.why, one.stood_on) for one in pages)
    said = []
    for why, stood_on in whys:
        those = [one.path for one in pages if (one.why, one.stood_on) == (why, stood_on)]
        if why == "ground":
            said.append(f"{_pages(those, 'stood', 'stood')} on {stood_on} and {'stands' if len(those) == 1 else 'stand'} on a picture or a gradient now")
        else:
            said.append(f"{_pages(those, 'could', 'could')} not be read {why} the change")
    if not said:
        return []
    begin = "Of the rest nobody can say it" if too else "The app's own look was to stay, and nobody can say whether it did"
    return [f"{begin}: {'; '.join(said)}."]


def _things(some: int, of: int) -> str:
    return f"{some} of {of} thing{'' if of == 1 else 's'}"


def _is(items: Sequence[Item]) -> str:
    return "is" if len(items) == 1 else "are"


def _lower(said: str) -> str:
    text = " ".join(said.split()).rstrip(".")
    return text[:1].lower() + text[1:]


def _where(items: Sequence[Item]) -> str:
    paths = _plain(item.path for item in items)
    return f" on {paths}" if paths else ""


def _pages(paths: Iterable[str], many: str = "were", one: str = "was") -> str:
    """The pages and what they did: ``/ was``, ``/a and /b were``, or their number where an address does not read like one."""
    asked = list(dict.fromkeys(paths))
    named = _plain(asked) or ("a page" if len(asked) == 1 else f"{len(asked)} pages")
    return f"{named} {one if len(asked) == 1 else many}"


def _plain(paths: Iterable[str]) -> str:
    """The pages, where their addresses read like addresses."""
    asked = list(dict.fromkeys(paths))
    if not asked or len(asked) > MAX_NAMED or not all(_PLAIN_PATH.fullmatch(path) for path in asked):
        return ""
    return asked[0] if len(asked) == 1 else f"{', '.join(asked[:-1])} and {asked[-1]}"


# -- the look that comes ------------------------------------------------------------------------------------------


