"""A text nobody could judge is in doubt wherever two looks are compared, and nowhere else. No browser is needed for that.

Whether a text can be read is not always told: something lies over it, it stands on a photo, a hair decides, or the time was
over. A look names each of those (``PageFacts.unread``), and it tells when it could not name them all. What went wrong while each
part of the comparison had its own idea of it: a list that was mended was "still there" with another text as the reason, one
that nobody had seen again was "gone", a covered hero was "new", and a good repair was undone.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.graph.look as graph_look
import contexer.graph.restyle as restyling
from contexer.contract import Contract
from contexer.contract.restyle import Item, Restyle
from contexer.look import drawn, ground, measure
from contexer.look.compare import absolute, findings, items_of, not_measured_again, still_there
from contexer.look.ground import Ground, Read
from contexer.look.measure import LookMeter
from contexer.look.models import Element, Heading, Look, Looks, PageFacts, Parts, Problem

pytestmark = pytest.mark.anyio

USUAL = 375
INTRO = Element(tag="p", name="Intro of the hero", classes=["hero-intro"])
NOTE = Element(tag="p", name="Words far down the page", classes=["foot-note"])
MANY = [Element(tag="p", name=f"Row {chr(97 + n // 26)}{chr(97 + n % 26)} of them all") for n in range(140)]
NAMES_THE_INTRO = "diff --git a/a.css b/a.css\n--- a/a.css\n+++ b/a.css\n@@ -1,0 +1 @@\n+.hero-intro { color: #2c4a4f }\n"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def low(element: Element, found: str = "1.61:1") -> Problem:
    return Problem(rule="low-contrast", element=element, found=found, needed="4.5:1", colours=["#2c4a4f", "#0f6f74"])


def page(*pale: Element | Problem, unread: Sequence[Element] = (), unknown: int | None = None, **more: Any) -> PageFacts:
    """One page: what is too pale on it, and what nobody could judge. ``unknown``: how many that were, when not all are named."""
    problems = [one if isinstance(one, Problem) else low(one) for one in pale]
    given = {"width": USUAL, "height": 812, "elements": 60, "tried": ["hover", "focus", "dark"], **more}
    return PageFacts(problems=problems, unread=list(unread), unknown_contrast=len(unread) if unknown is None else unknown, **given)


def look(*pages: PageFacts, **more: Any) -> Look:
    return Look(**{"path": "/", "pages": list(pages), **more})


def looks(*given: Look | PageFacts, widths: Sequence[int] = (USUAL,)) -> Looks:
    return Looks(looks=[one if isinstance(one, Look) else look(one) for one in given], widths=list(widths))


def origins(before: Looks, after: Looks, **more: Any) -> list[str]:
    return [found.origin for found in findings(before, after, **more) if found.rule == "low-contrast"]


def listed(before: Looks) -> list[Item]:
    return [item for item in items_of(absolute(before)) if item.rule == "low-contrast"]


def told(before: Looks, after: Looks) -> str:
    """What becomes of the one thing on the list."""
    [item] = listed(before)
    there = [finding.elements for _, finding in still_there([item], after, before=before)]
    return "still there" if there else "nobody can say" if not_measured_again([item], after, before=before) else "gone"


# -- is it new? ---------------------------------------------------------------------------------------------------


def test_a_text_nobody_could_judge_before_is_not_said_to_be_new() -> None:
    assert origins(looks(page()), looks(page(INTRO))) == ["new"]
    assert origins(looks(page(unread=[INTRO])), looks(page(INTRO))) == ["unclear"]
    assert origins(looks(page(unread=[NOTE])), looks(page(INTRO))) == ["new"]
    assert origins(looks(page(unread=[INTRO])), looks(page(INTRO)), diff=NAMES_THE_INTRO) == ["new"]


def test_what_a_dialog_covers_does_not_put_the_page_under_it_in_doubt() -> None:
    dialog = {"after": "goal/opens-the-dialog", "as_opened": False}
    before = looks(page(), look(page(unread=[INTRO]), **dialog))
    assert origins(before, looks(page(INTRO), look(page(unread=[INTRO]), **dialog))) == ["new"]
    # And the other way round: the page as it opens was judged, but not what the dialog leaves to be seen of it.
    assert origins(before, looks(page(), look(page(INTRO), **dialog))) == ["unclear"]


def test_a_text_that_one_look_of_the_same_page_could_judge_was_judged() -> None:
    """Two checks that only open the page: a slide was on top for one of them."""
    other = {"after": "goal/opens"}
    words = {"texts": [INTRO.name]}
    assert origins(looks(page(unread=[INTRO]), look(page(**words), **other)), looks(page(INTRO))) == ["new"]
    assert origins(looks(page(unread=[INTRO]), look(page(unread=[INTRO]), **other)), looks(page(INTRO))) == ["unclear"]
    assert origins(looks(page(unread=[INTRO]), look(page(), **other)), looks(page(INTRO))) == ["unclear"]  # it may not have been on it


@pytest.mark.parametrize("many", [1, 4, 5, 12])
def test_the_same_texts_in_many_looks_are_no_more_texts(many: int) -> None:
    few = MANY[:20]
    before = looks(page(unread=few), *(look(page(unread=few), after=f"goal/{n}", as_opened=False) for n in range(many - 1)))
    assert origins(before, looks(page(INTRO, unread=few))) == ["new"]


def test_a_text_that_is_not_among_those_nobody_could_judge_was_judged_however_many_they_are() -> None:
    assert origins(looks(page(unread=MANY)), looks(page(INTRO, unread=MANY))) == ["new"]


def test_when_not_all_of_them_are_named_every_text_is_in_doubt() -> None:
    assert origins(looks(page(unread=MANY[:100], unknown=140)), looks(page(INTRO))) == ["unclear"]
    assert origins(looks(page(unread=MANY[:100], unknown=140)), looks(page(INTRO)), diff=NAMES_THE_INTRO) == ["new"]
    # But not one that is known otherwise: it was pale, and is much paler now.
    assert origins(looks(page(low(INTRO, "4.2:1"), unread=MANY[:100], unknown=140)), looks(page(INTRO))) == ["new"]


def test_a_record_from_before_they_were_named_says_so() -> None:
    old = json.loads(looks(page(unknown=1)).model_dump_json())
    for one in old["looks"][0]["pages"]:
        del one["unread"]
    assert origins(Looks.model_validate(old), looks(page(INTRO))) == ["unclear"]


def test_the_dark_page_is_in_doubt_for_itself() -> None:
    def both(day: PageFacts, night: PageFacts) -> Looks:
        return looks(look(day, night.model_copy(update={"scheme": "dark"})))

    assert origins(both(page(unread=[INTRO]), page()), both(page(), page(INTRO))) == ["new"]
    assert origins(both(page(), page(unread=[INTRO])), both(page(), page(INTRO))) == ["unclear"]


def test_a_row_with_other_words_in_a_part_nobody_could_judge_is_in_doubt() -> None:
    """The words turn, and the element is the same. A text that was on the page beside it is another matter."""
    quote, next_quote = (Element(tag="p", name=words, classes=["quote"]) for words in ("Slow days are the best", "Bring a coat"))
    assert origins(looks(page(unread=[quote])), looks(page(next_quote))) == ["unclear"]
    assert origins(looks(page(unread=[quote], texts=[quote.name, next_quote.name])), looks(page(next_quote))) == ["new"]


# -- is it gone? ----------------------------------------------------------------------------------------------------


def test_another_text_that_can_be_judged_now_is_not_the_one_that_was_to_go() -> None:
    before = looks(page(INTRO, unread=[NOTE]))
    after = looks(page(NOTE, texts=[INTRO.name, NOTE.name]))
    assert told(before, after) == "gone"
    assert origins(before, after) == ["unclear"]  # and that is said of the other one
    assert told(before, looks(page(INTRO, NOTE))) == "still there"
    # One that was judged and is pale now came with the change: to paint the next text is no way to mend one.
    assert told(looks(page(INTRO, texts=[INTRO.name, NOTE.name])), after) == "still there"


EVENING, MORNING = (Element(tag="h1", role="heading", name=f"Good {when}") for when in ("evening", "morning"))


def said(*pale: Element, unread: Sequence[Element] = (), also: Sequence[str] = ()) -> Looks:
    """A page on which these stand, and nothing else but ``also``."""
    return looks(page(*pale, unread=unread, texts=[*(one.name for one in (*pale, *unread)), *also]))


def test_a_text_with_nothing_but_its_words_to_know_it_by_may_say_something_else_now() -> None:
    """A greeting over a photo says "Good evening", and by the next look "Good morning" on a pale band. Nobody knows that it is new."""
    names_it = "--- a/a.html\n+++ b/a.html\n@@ -1,0 +1 @@\n+<h1>Good morning</h1>\n"
    before = said(unread=[EVENING])
    assert origins(before, said(MORNING)) == ["unclear"]
    assert origins(before, said(MORNING), diff=names_it) == ["new"]
    # The first one is still there, so this is another. And so is one of another kind, or one that says which it is.
    assert origins(before, said(MORNING, also=[EVENING.name])) == ["new"]
    assert origins(before, said(MORNING, unread=[EVENING])) == ["new"]
    assert origins(before, said(Element(tag="p", name=MORNING.name))) == ["new"]
    assert origins(before, said(MORNING.model_copy(update={"id": "greeting"}))) == ["new"]


def test_nor_is_it_gone_when_it_may_be_the_one_with_other_words_that_nobody_could_judge() -> None:
    assert told(said(EVENING), said(unread=[MORNING])) == "nobody can say"
    # That one was there before, or is of another kind: it is not the one that was to go.
    assert told(said(EVENING, also=[MORNING.name]), said(unread=[MORNING])) == "gone"
    assert told(said(EVENING, unread=[MORNING]), said(unread=[MORNING])) == "gone"
    assert told(said(EVENING), said(unread=[Element(tag="p", name=MORNING.name)])) == "gone"
    assert told(said(EVENING), said(unread=[MORNING], also=[EVENING.name])) == "gone"  # it is there, and it can be read
    assert told(said(EVENING), said(also=["Nothing here"])) == "gone"


def test_a_pale_text_that_nobody_could_judge_again_is_not_gone() -> None:
    before = looks(page(INTRO))
    assert told(before, looks(page())) == "gone"
    assert told(before, looks(page(unread=[INTRO]))) == "nobody can say"
    assert told(before, looks(page(unread=[NOTE], texts=[INTRO.name, NOTE.name]))) == "gone"
    twice = looks(page(unread=[INTRO]), look(page(texts=[INTRO.name]), after="goal/opens"))
    assert told(before, twice) == "gone"  # it was opened again, and seen that time


@pytest.mark.parametrize("which", [3, 99, 100, 131])
def test_it_is_not_gone_either_when_the_look_could_not_name_it(which: int) -> None:
    before = looks(page(MANY[which]))
    assert told(before, looks(page(unread=MANY[:100], unknown=140))) == "nobody can say"
    assert told(before, looks(page(unread=[*MANY[:which], *MANY[which + 1 :]]))) == "gone"


def test_it_is_not_gone_when_it_has_other_words_now_and_something_like_it_cannot_be_told_from_it() -> None:
    before = looks(page(INTRO, unread=MANY[:100], unknown=140, texts=[INTRO.name]))
    renamed = INTRO.model_copy(update={"name": "Other words for it"})
    assert told(before, looks(page(renamed, texts=[renamed.name]))) != "gone"


def test_what_was_approved_and_not_seen_when_the_run_began_is_not_gone() -> None:
    """The list is of an earlier look. When the run looks for itself a banner lies over the hero."""
    [item] = listed(looks(page(INTRO)))
    first = looks(page(unread=[INTRO], texts=[INTRO.name]))
    assert not_measured_again([item], first, before=first) == [item]
    assert still_there([item], looks(page(INTRO, texts=[INTRO.name])), before=first)
    mended = looks(page(texts=[INTRO.name]))
    assert not still_there([item], mended, before=first) and not_measured_again([item], mended, before=first) == []


# -- at a width nobody could know -------------------------------------------------------------------------------------


def _at_431(now: PageFacts, then: PageFacts, before: PageFacts) -> drawn.Compared:
    usual = looks(before)
    there, untouched = (looks(one.model_copy(update={"width": 431}), widths=[431]) for one in (now, then))
    return drawn.compared(listed(usual), there, untouched, before=usual)


def test_a_text_the_untouched_app_did_not_show_there_did_not_come_with_the_change() -> None:
    both = {"texts": [INTRO.name, NOTE.name]}
    found = _at_431(page(NOTE, **both), page(unread=[NOTE], **both), page(INTRO, **both))
    assert (found.there, found.unsure, found.own, found.unread) == ([], [], [], [])
    found = _at_431(page(NOTE, **both), page(**both), page(INTRO, **both))
    assert [finding.elements for _, finding in found.there] == [[f'{NOTE.describe()} (#2c4a4f on #0f6f74)']]


def test_the_approved_text_is_not_gone_where_nobody_could_judge_it() -> None:
    found = _at_431(page(unread=[INTRO]), page(), page(INTRO))
    assert (found.there, [widths for _, widths in found.unread]) == ([], [[431]])
    assert _at_431(page(texts=[INTRO.name]), page(), page(INTRO)).unread == []
    # Under its own name it is what was to go, whatever the untouched app showed there.
    assert len(_at_431(page(INTRO), page(unread=[INTRO]), page(INTRO)).there) == 1


def test_one_opening_of_the_page_that_shows_the_text_is_enough() -> None:
    before = looks(page(INTRO))
    covered, shown = page(unread=[INTRO], width=431), page(texts=[INTRO.name], width=431)
    both = looks(look(covered), look(shown), widths=[431])
    assert drawn.compared(listed(before), both, looks(), before=before).unread == []
    assert [widths for _, widths in drawn.compared(listed(before), looks(covered, widths=[431]), looks(), before=before).unread] == [[431]]


# -- a look that could not name every text (one of an earlier version, or a page of very many) ------------------------------


def test_a_text_that_was_not_on_the_page_is_new_whatever_was_not_named_there() -> None:
    """All that is known of the unnamed ones is that they were on the page, and a look keeps what stood on it."""
    after = looks(page(INTRO, texts=[INTRO.name, NOTE.name]))
    assert origins(looks(page(unknown=1, texts=[NOTE.name])), after) == ["new"]
    assert origins(looks(page(unknown=1, texts=[NOTE.name, INTRO.name])), after) == ["unclear"]
    assert origins(looks(page(unknown=1)), after) == ["unclear"]  # nor does this one say what stood there


def test_a_list_of_texts_that_was_cut_says_nothing_of_one_that_is_not_on_it() -> None:
    full = [f"Row {n} of them all" for n in range(measure.MOST_TEXTS)]
    assert origins(looks(page(unknown=1, texts=full)), looks(page(INTRO))) == ["unclear"]
    assert origins(looks(page(unknown=1, texts=full[1:])), looks(page(INTRO))) == ["new"]


# -- what a run says of it, and does ------------------------------------------------------------------------------------


def _run(before: Looks, *after: Looks, remove: Sequence[Item] = ()) -> Any:
    for one in (seen_as for these in (before, *after) for seen_as in these.looks):  # what else is on them is as it was
        one.texts, one.parts = ["Plan your day"], Parts(headings=[Heading(words="Plan your day", font="Georgia", size=40)], page="#ffffff")
    restyle = Restyle(pages=["/"], remove=list(remove) or listed(before))
    said: list[str] = []
    ctx = SimpleNamespace(
        looks=dict(enumerate((before, *after))),
        look_findings={},
        mirror={"snapshots": {str(n): f"commit-{n}" for n in range(len(after) + 1)}},
        shadow=SimpleNamespace(diff=lambda _then, _now, max_chars, whole=False: ""),
        marks_gone={},
        secrets=lambda: [],
        contract=Contract(id="deslop", goal="Replace what looks generated.", restyle=restyle),
        settings=SimpleNamespace(look="repair", flaky_policy="warn"),
        event=lambda _kind, message, **_more: said.append(message),
        config=lambda: None,
        result=lambda _n: None,
        app=None,
        said=said,
    )
    return ctx


def _state(n: int = 1) -> Any:
    note = {"source": "browser", "category": "look", "backed": True, "severity": "medium", "explanation": "A text is too pale.", "seen": "/"}
    return {"n": n, "review_passed": 1, "review": [note], "look_before": {"ran": True}, "snapshots": {str(k): f"commit-{k}" for k in range(n + 1)}}


def test_a_text_that_could_be_judged_only_after_the_repair_does_not_undo_it() -> None:
    before = looks(page(texts=[INTRO.name, NOTE.name]))
    first, repaired = looks(page(INTRO, unread=[NOTE])), looks(page(NOTE, texts=[INTRO.name, NOTE.name]))
    ctx = _run(before, looks(page(unread=[NOTE])), repaired, remove=listed(looks(page(INTRO))))
    assert graph_look.looks_worse(ctx, _state(2)) == ""
    ctx.looks[1], ctx.look_findings = looks(page(texts=[INTRO.name, NOTE.name])), {}
    assert "(1 broken, 0 before it)" in graph_look.looks_worse(ctx, _state(2))
    # Nor is one that can no longer be judged a text the repair mended.
    ctx.looks[1], ctx.looks[2], ctx.look_findings = first, looks(page(NOTE, unread=[INTRO], texts=[INTRO.name, NOTE.name])), {}
    assert graph_look.looks_worse(ctx, _state(2)) == ""


def _notes(ctx: Any) -> list[str]:
    return [note.explanation for note in restyling._notes(restyling._compared(ctx, ctx.contract.restyle, 1))]


def test_a_text_that_was_covered_is_not_said_to_be_on_a_page_nobody_measured() -> None:
    before = looks(page(INTRO, texts=[INTRO.name]))
    ctx = _run(before, looks(page(unread=[INTRO], texts=[INTRO.name])))
    end = restyling.at_the_end(ctx, _state(), 1)
    assert end is not None and not end.done and "nobody can say whether it is gone" in end.line
    [note] = _notes(ctx)
    assert "nobody can say whether it is gone" in note
    assert "not measured again" not in end.line + note and "read" in note
    ctx = _run(before, looks())
    assert "not measured again" in restyling.at_the_end(ctx, _state(), 1).line and "not measured again" in _notes(ctx)[0]  # type: ignore[union-attr]


def test_a_text_that_is_covered_at_a_width_nobody_knew_is_for_a_person() -> None:
    before = looks(page(INTRO, texts=[INTRO.name]))
    after = looks(page(texts=[INTRO.name]))
    after.between = looks(page(unread=[INTRO], width=431), widths=[431])
    ctx = _run(before, after)
    end = restyling.at_the_end(ctx, _state(), 1)
    assert end is not None and not end.done and "gone at 375 px" in end.line and "nobody can say" in end.line, end
    assert "not measured there" not in end.line and "read" in end.line, end
    after.between = looks(page(texts=[INTRO.name], width=431), widths=[431])
    assert restyling.at_the_end(ctx, _state(), 1).done  # type: ignore[union-attr]


def test_a_run_does_not_begin_by_saying_that_a_covered_text_is_gone() -> None:
    first = looks(page(unread=[INTRO], texts=[INTRO.name]))
    ctx = _run(first, remove=listed(looks(page(INTRO))))
    ended = restyling.refused(ctx, {"n": 0, "look_before": {"ran": True}}, {})  # type: ignore[arg-type]
    assert "Nothing of what was approved to go is on the pages" not in str(ended) + " ".join(ctx.said)
    assert "read" in str(ended) + " ".join(ctx.said)


# -- what a look keeps of what it could not judge -----------------------------------------------------------------------

TEAL, DEEP, SEA, WHITE = (15, 111, 116), (35, 125, 130), (60, 140, 145), (255, 255, 255)
DARK_INK = (44, 74, 79, 1.0)


def read(*grounds: tuple[tuple[int, int, int], float], n: int = 0, ink: tuple[float, ...] = DARK_INK, **more: Any) -> Read:
    given = {"n": n, "needed": 4.5, "ink": ink, "grounds": [Ground(colour=colour, part=part) for colour, part in grounds], **more}
    return Read.model_validate({"on_top": True, "middle": True, **given})


class Screens:
    """A page to ``ground.py``: for each screen how long it takes to come, what is read on it, and what the page says of itself.

    ``trip``: how long the browser takes to answer anything at all. ``ms``: for how long the page stood still when it was read.
    """

    def __init__(self, *screens: tuple[float, Sequence[Read], str] | None, now: Any = "1", trip: float = 0.0, fails: str = "", ms: float = 500.0) -> None:
        self.screens, self.now, self.trip, self.fails, self.ms, self.asked = list(screens), now, trip, fails, ms, 0

    async def call(self, name: str, argument: Any = None, **_: Any) -> Any:
        self.asked += 1
        await asyncio.sleep(self.trip)
        if name == self.fails:
            raise RuntimeError("the script stopped at line 1, column 1")
        if name == "nextTexts":
            if not self.screens or self.screens[0] is None:
                self.screens = self.screens[1:]
                return None
            await asyncio.sleep(self.screens[0][0])
            return {"x": 0, "y": 0, "width": 9, "height": 9}
        if name == "readTexts":
            shown = self.screens.pop(0)
            assert shown is not None
            return {"found": [one.model_dump() for one in shown[1]], "calm": shown[2], "ms": self.ms}
        return self.now

    async def send(self, *_: Any, **__: Any) -> Any:
        self.asked += 1
        await asyncio.sleep(self.trip)
        screen = {"pageX": 0, "pageY": 0, "clientWidth": 375, "clientHeight": 812}
        return {"data": "", "cssLayoutViewport": screen, "cssVisualViewport": {"scale": 1}}


async def _pale(world: Screens, seconds: float = 1.5) -> tuple[list[int], float]:
    found, began = ground.Grounds(), time.monotonic()
    await measure._bounded(ground.read_grounds(world, f"{USUAL} light", found, seconds), seconds)  # type: ignore[arg-type]
    return sorted(found.low), time.monotonic() - began


async def _measured(world: Screens, *names: Element, **more: Any) -> PageFacts:
    """What a look keeps of a page of these texts, none of which the styles tell of."""
    meter = LookMeter(widths=[USUAL])
    meter._until = time.monotonic() + 12
    seen = PageFacts(**{"width": USUAL, "height": 812, "elements": 60, "unknown_contrast": len(names), "unread": list(names), "cut_short": True, **more})
    await meter._read_grounds(world, seen)  # type: ignore[arg-type]
    return seen


async def test_what_was_found_counts_when_the_next_screen_takes_too_long() -> None:
    pale, took = await _pale(Screens((0.05, [read((TEAL, 1.0))], "1"), (9, [read((TEAL, 1.0), n=1)], "1")), 0.6)
    assert pale == [0] and took < 8  # the next screen takes 9


async def test_two_hundred_texts_in_the_colour_of_their_ground_are_asked_about_together() -> None:
    white = [read((WHITE, 1.0), n=n, ink=(255, 255, 255, 1.0)) for n in range(200)]
    world = Screens((0.05, white, "1"), trip=0.003)
    pale, _ = await _pale(world)
    assert len(pale) == 200 and world.asked < 20


async def test_one_of_them_that_something_lies_over_is_not_judged() -> None:
    white = [read((WHITE, 1.0), n=n, ink=(255, 255, 255, 1.0), on_top=n != 1) for n in range(3)]
    assert (await _pale(Screens((0, white, "1"))))[0] == [0, 2]


@pytest.mark.parametrize("then", [0.4, 0.21])
async def test_words_that_fade_in_step_by_step_are_on_their_way(then: float) -> None:
    """A step each tenth of a second: the page stands still for either look, and the ground is the same in both."""
    first, second = (read((TEAL, 1.0), ink=(255, 255, 255, alpha)) for alpha in (0.2, then))
    assert (await _pale(Screens((0, [first], "1"), None, (0, [second], "2"), None, now="9", ms=40)))[0] == []
    assert (await _pale(Screens((0, [first], "1"), None, (0, [first], "2"), None, now="9", ms=40)))[0] == [0]


SAID_NOTHING_OF = {
    "a gradient it is pale on everywhere": read((TEAL, 0.34), (DEEP, 0.33), (SEA, 0.33)),
    "a band under three fifths of the words": read((TEAL, 0.59), (WHITE, 0.41)),
    "a colour that is nearly far enough": read((WHITE, 1.0), ink=(121, 121, 121, 1.0)),
    "something over a part of it": read((TEAL, 0.3), covered=0.7),
    "words on the move": read(moved=True),
}


@pytest.mark.parametrize("why", SAID_NOTHING_OF)
async def test_a_text_that_was_seen_and_not_judged_is_named_whatever_the_reason(why: str) -> None:
    unsure = await _measured(Screens((0, [SAID_NOTHING_OF[why]], "1")), INTRO)
    assert (unsure.problems, unsure.unknown_contrast, unsure.unread) == ([], 1, [INTRO])
    solid = await _measured(Screens((0, [read((TEAL, 1.0))], "1")), INTRO)
    assert ([one.element for one in solid.problems], solid.unknown_contrast, solid.unread) == ([INTRO], 0, [])
    assert origins(looks(unsure), looks(solid)) == ["unclear"]
    assert told(looks(solid), looks(unsure)) == "nobody can say"


@pytest.mark.parametrize("fails", ["nextTexts", "readTexts", "putTextsBack", "calledTexts"])
async def test_a_page_that_stops_answering_leaves_its_texts_named(fails: str) -> None:
    """A text over a photo is one of them: nobody asks for a picture of it, and it is not judged all the same."""
    seen = await _measured(Screens((0, [read((TEAL, 1.0))], "1"), fails=fails), INTRO, NOTE)
    assert len(seen.unread) == seen.unknown_contrast == 2 - len(seen.problems)
    assert NOTE in seen.unread
    if not seen.problems:
        assert told(looks(page(INTRO)), looks(seen)) == "nobody can say"


async def test_a_person_can_read_that_the_time_was_over() -> None:
    from contexer.cli.look_cli import _left_out

    slow = await _measured(Screens((0, [read((TEAL, 1.0))], "1"), (9, [], "1")), INTRO, NOTE)
    done = await _measured(Screens((0, [read((TEAL, 1.0)), read((TEAL, 0.5), n=1)], "1")), INTRO, NOTE)
    assert [len(one.problems) for one in (slow, done)] == [1, 1] and slow.cut_short and not done.cut_short
    [late], [line] = _left_out(looks(slow)), _left_out(looks(done))
    assert "contrast not judged" in line and line in late and "too long" in late and "too long" not in line
    assert "too long" in graph_look._left_out(looks(slow)) and not graph_look._left_out(looks(done))


async def test_a_person_can_read_that_it_was_a_fault_and_not_the_time() -> None:
    from contexer.cli.look_cli import _left_out

    broken = await _measured(Screens((0, [read((TEAL, 1.0))], "1"), fails="readTexts"), INTRO, NOTE)
    assert (broken.problems, len(broken.unread), broken.cut_short, broken.no_picture) == ([], 2, False, True)
    [line], said = _left_out(looks(broken)), graph_look._left_out(looks(broken))
    for one in (line, said):
        assert "too long" not in one and "picture of the page could not be read" in one, one


async def test_a_text_that_was_not_seen_in_the_middle_in_time_is_said_to_be_left() -> None:
    """Pale at the foot of the screen, and each screen after that shows others only."""
    others = [(0.4, [read((WHITE, 1.0), n=1)], "1") for _ in range(20)]
    left = await _measured(Screens((0, [read((TEAL, 1.0), middle=False)], "1"), None, *others), INTRO, NOTE)
    assert (left.problems, [one.name for one in left.unread], left.cut_short) == ([], [INTRO.name], True)


class Rows:
    """A long page to ``ground.py``: one text on each screen, and with each screen something stirs. ``trip``: what a screen takes."""

    def __init__(self, *rows: Read, trip: float = 0.01) -> None:
        self.rows, self.trip, self.first, self.now, self.stirs, self.seen = rows, trip, [], [], 0, []

    async def call(self, name: str, ask: Any = None, **_: Any) -> Any:
        if name == "nextTexts":
            await asyncio.sleep(self.trip)
            if ask and ask["some"] == "all":
                self.first = self.now = list(range(len(self.rows)))
            elif ask:
                self.now = self.first if ask["some"] == "rest" else list(ask["some"])
            self.stirs += 1
            return {"x": 0, "y": 0, "width": 9, "height": 9} if self.now else None
        if name == "readTexts":
            self.seen.append(self.now.pop(0))
            return {"found": [self.rows[self.seen[-1]].model_copy(update={"n": self.seen[-1]}).model_dump()], "calm": str(self.stirs), "ms": 0}
        return str(self.stirs)

    async def send(self, *_: Any, **__: Any) -> Any:
        screen = {"pageX": 0, "pageY": 0, "clientWidth": 375, "clientHeight": 812}
        return {"data": "", "cssLayoutViewport": screen, "cssVisualViewport": {"scale": 1}}


async def test_a_long_page_is_read_to_its_end_when_there_is_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "GROUND_SECONDS", 20.0)
    rows = [read((TEAL, 1.0)) if n % 10 == 0 else read((WHITE, 1.0)) for n in range(40)]
    seen = await _measured(Rows(*rows), *MANY[:40])
    assert ([one.element for one in seen.problems], seen.unread, seen.cut_short) == (MANY[:40:10], [], False)


async def test_a_page_that_is_too_long_is_read_until_the_time_is_over(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first words are pale, and something stirs with every screen: a second look at them comes before the end of the page."""
    monkeypatch.setattr(measure, "GROUND_SECONDS", 2.0)
    page, began = Rows(read((TEAL, 1.0)), *[read((WHITE, 1.0))] * 139, trip=0.05), time.monotonic()
    seen = await _measured(page, *MANY)
    took = time.monotonic() - began
    assert ([one.element for one in seen.problems], seen.cut_short) == ([MANY[0]], True)
    assert seen.unread == MANY[max(page.seen) + 1 :] or seen.unread == MANY[max(page.seen) :]  # the last one was on its way
    assert max(page.seen) > 9 and 1.7 < took < 3  # it goes on after the half in which it looks for the first time
