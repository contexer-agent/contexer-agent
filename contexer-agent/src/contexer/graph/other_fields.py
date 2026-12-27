"""The fields of the form that no check changes are tried before a passed run is handed over (#446).

A passed check shows how the form is opened and saved (``contract/otherfields.py``). Code replays that way twice when the app
takes it and keeps everything: once to read the fields, and once with all the others changed. What was lost is replayed twice
more: typed without a save, as a value that was never in the field was not lost, and once again whole, as a loss that does not
happen twice is not said. When the app refuses the save, the fields are tried alone, a few of them. When nothing was lost, one
number is cleared and saved, in one replay more (#510): only with a ``[app] reset``, which puts the data back, as an app may drop
an item with an empty quantity.

What was lost is a fact a browser showed, and no model had a part in it. So it is asked for in the one repair a review has,
when the goal says that changes are kept, and a run does not end as succeeded with it. With a goal that says nothing of that,
it is a note for a person: the field may be older than the work and none of its business.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from contexer.contract.gaps import says_kept
from contexer.contract.otherfields import (
    Cleared,
    FormField,
    Judged,
    Lost,
    Way,
    attempt,
    changed_itself,
    clearing,
    held,
    judged,
    look,
    new_value,
    not_changed,
    says_more,
    to_clear,
    typed_only,
    way_in,
)
from contexer.crew.reviewer import ReviewNote
from contexer.verification.checks import Check, CheckResult
from contexer.verification.formfields import fields_of_the_form
from contexer.verification.runner import BeforeStep
from contexer.verification.runner import Judged as OnJudged

# Replays one check on the delivered code, from the start data. The fields of the form at its end; None when it did not get there.
Replay = Callable[[Check, Way], Awaitable[list[FormField] | None]]
# One replay of a check in the browser. It gives the page the check ended on to the first function, and the page of each step to the second.
Run = Callable[[Check, OnJudged, BeforeStep], Awaitable[CheckResult | None]]
_MOST_ALONE = 6
_MOST_NAMED = 6
_MOST_CHARS = 60


@dataclass
class Tried:
    lost: list[Lost] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    not_told: list[str] = field(default_factory=list)
    cleared: Cleared | None = None  # a number that was emptied and came back as another one (#510)


def replays(run: Run) -> Replay:
    """The fields of the form at the end of each replay that ``run`` makes.

    After a number was emptied there are none when the page says more than after the same save with a number (``says_more``).
    """
    shown: dict[str, list[str]] = {}  # what the page said after a save, by the fields that were typed into

    async def replay(check: Check, way: Way) -> list[FormField] | None:
        read, texts = list[list[FormField]](), dict[int, str]()  # by the step they were read before: one can be taken again
        saves_at = next((at for at, step in enumerate(check.steps, 1) if at > len(way.opens) and step == way.saves), len(check.steps) + 1)

        async def before(step: int, page: Any) -> None:
            if saves_at <= step <= saves_at + 2:  # before the save, right after it, and before the page is opened again
                texts[step] = await page.locator("body").inner_text(timeout=2000)

        async def look(_id: str, _check: Check, page: Any, _folder: Path | None) -> None:
            read.append(await fields_of_the_form(page, way))

        ran = await run(check, look, before)
        if ran is None or not read:
            return None
        said, typed = [*texts.values(), "\n".join(ran.dialogs)], repr([(step.action, step.target) for step in check.steps])
        if way.clears and says_more(said, shown.get(typed)):
            return None
        shown[typed] = said
        return read[-1]

    return replay


async def try_other_fields(
    goal: str,
    checks: Sequence[tuple[str, Check]],
    replay: Replay,
    today: dt.date | None = None,
    put_back: Callable[[], Awaitable[None]] | None = None,
) -> Tried:
    """Change what no check of ``checks``, which have all passed, changes in the form one of them saves.

    ``put_back`` gives the app the data it had. Without one no number is cleared.
    """
    way, day = way_in(goal, checks), today or dt.date.today()
    before = await replay(look(way), way) if way is not None else None
    if way is None or not before:
        return Tried()
    others = not_changed(way, before, checks, goal)

    async def once(some: Sequence[FormField]) -> Judged:
        back = await replay(attempt(way, some, day), way)
        return judged(way, before, some, back or [], day)

    can = [one for one in others if new_value(one, day) is not None]
    found = await once(can) if can else Judged()
    if not found.saved and len(can) > 1:
        for one in can[:_MOST_ALONE]:
            alone = await once([one])
            found.lost += alone.lost
            found.kept += alone.kept
    if found.lost:
        names = {one.name for one in found.lost}
        doubted = [one for one in can if one.name in names]
        names = held(doubted, await replay(typed_only(way, doubted, day), way) or [], day)
        doubted = [one for one in doubted if one.name in names]
        again = {one.name for one in (await once(doubted)).lost} if doubted else set[str]()
        found.lost = [one for one in found.lost if one.name in again]
    # The app keeps what is typed. What it makes of nothing is tried on one number, once.
    empty, cleared = to_clear(way, before, found.kept, checks) if put_back is not None and not found.lost else None, None
    if empty is not None and put_back is not None:
        try:
            back = await replay(clearing(way, can if found.saved else [empty], empty, day), replace(way, clears=True))
        finally:
            await put_back()
        cleared = changed_itself(way, before, empty, back or [], day, goal)
    told = {*found.kept, *(one.name for one in found.lost)}
    not_told = [one.name or f"a {one.kind} field without a name" for one in others if one.name not in told]
    return Tried(found.lost, found.kept, not_told, cleared)


def lost_note(tried: Tried, goal: str, mask: Callable[[str], str] = str) -> ReviewNote | None:
    """What was lost, as a note code stands behind; None when nothing was. The names and values are words of the page: short, masked."""
    if not tried.lost:
        return None
    asked = says_kept(goal)
    names, one = _named([one.name for one in tried.lost], mask), len(tried.lost) == 1
    return ReviewNote(
        severity="high" if asked else "medium",
        category="logic",
        source="form",
        backed=True,
        for_person=not asked,
        explanation=f"The app loses what is typed into {names}: a program typed a new value, saved and opened the page again, and the old "
        f"value was there. Another field of the same save was kept. No check changes {'it' if one else 'them'}.",
        evidence="\n".join(
            f'"{_short(lost.name, mask)}": typed "{_short(lost.typed, mask)}"; after the page was opened again it had "{_short(lost.back, mask)}"'
            for lost in tried.lost
        ),
    )


def cleared_note(tried: Tried, mask: Callable[[str], str] = str) -> ReviewNote | None:
    """A number the app made up for an empty field, for a person: the goal says nothing of it, so no repair is asked for (#510)."""
    one = tried.cleared
    if one is None:
        return None
    return ReviewNote(
        severity="medium",
        category="logic",
        source="form",
        backed=True,
        for_person=True,
        explanation=f'{_named([one.name], mask)} had "{_short(one.before, mask)}"; a program cleared it and saved, and it had '
        f'"{_short(one.after, mask)}" after the page was opened again.',
        evidence=f'"{_short(one.name, mask)}": had "{_short(one.before, mask)}", was cleared and saved; after the page was opened again it had "{_short(one.after, mask)}"',
    )


def not_put_back_note(problem: str, mask: Callable[[str], str] = str) -> ReviewNote:
    """The app's data is what the save with the empty field made of it, as the ``[app] reset`` after it failed. ``problem`` has its command."""
    return ReviewNote(
        severity="medium",
        category="other",
        source="form",
        backed=True,
        for_person=True,
        explanation=f"A program cleared a number in the form and saved, and the app's data was not put back after it: {mask(problem)}. Run the reset yourself.",
    )


def unsettled_note(lost_before: Sequence[str], tried: Tried, goal: str, mask: Callable[[str], str] = str) -> ReviewNote | None:
    """A field that was lost before the repair, and of which this look can say neither that it is kept nor that it is lost.

    ``lost_before`` has the names as :func:`names_of` gave them. Without this note, a repair that takes the field out of the
    form, or makes the app refuse the save, would end the run as succeeded.
    """
    told = {*names_of(tried.kept, mask), *names_of([one.name for one in tried.lost], mask)}
    open_still = [name for name in lost_before if name not in told]
    if not open_still:
        return None
    asked = says_kept(goal)
    return ReviewNote(
        severity="high" if asked else "medium",
        category="logic",
        source="form",
        backed=True,
        for_person=not asked,
        explanation=f"The app lost what was typed into {_named(open_still, mask)} before the repair, and after it a program could not tell whether a "
        "new value is kept there: the form has no such field any more, or the save was refused.",
    )


def names_of(names: Sequence[str], mask: Callable[[str], str] = str) -> list[str]:
    """``names`` as a run keeps them in its state: masked, on one line and short."""
    return [_short(name, mask) for name in names]


def lost_line(notes: Sequence[ReviewNote]) -> str:
    """What the end of a run says of it; '' when nothing was lost that the goal says is kept."""
    return " ".join(note.explanation for note in notes if note.source == "form" and not note.for_person)


def tried_lines(tried: Tried, mask: Callable[[str], str] = str) -> list[str]:
    """What a person reads beside the result: which fields were tried without a check, and which could not be."""
    lines: list[str] = []
    if tried.kept:
        lines.append(f"No check changes {_named(tried.kept, mask)}. A program did, saved, and found the new value after the page was opened again.")
    if tried.not_told:
        lines.append(f"No check changes {_named(tried.not_told, mask)}, and a program could not tell whether the app keeps a new value there.")
    return lines


def _named(names: Sequence[str], mask: Callable[[str], str]) -> str:
    said = [f'"{_short(name, mask)}"' for name in names[:_MOST_NAMED]] + ([f"{len(names) - _MOST_NAMED} more"] if len(names) > _MOST_NAMED else [])
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"


def _short(text: str, mask: Callable[[str], str]) -> str:
    line = " ".join(mask(text).split())
    return line if len(line) <= _MOST_CHARS else line[: _MOST_CHARS - 1] + "…"
