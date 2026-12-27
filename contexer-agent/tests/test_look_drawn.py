"""The pages at widths nobody could know: which widths those are, and what of an approved list is on the pages there.

What went wrong with this in real runs. A gradient was kept for the widths that were never drawn, because the ranges were fixed
and a phone of 390 px was in none of them. An aside the app always showed from 1400 px up was called "approved to go". And the
approved gradient was called the app's own, because a build had given its element another class and the diff did not name that.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from typing import Any

import pytest

import contexer.look.drawn as drawn
from contexer.contract.restyle import Item
from contexer.look.compare import absolute, items_of
from contexer.look.drawn import DEVICES, RANGES, Compared, compared, draw, shows, to_show
from contexer.look.models import Decor, Element, Look, Looks, PageFacts, Problem, Used

USUAL = [375, 768, 1280]


# -- which widths ---------------------------------------------------------------------------------------------------


@pytest.fixture
def chance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drawn, "CHANCE", random.Random(7))


def test_the_ranges_leave_no_width_out_that_a_person_uses() -> None:
    assert RANGES[0][0] <= 320 and RANGES[-1][1] >= 2560
    assert all(high + 1 == low for (_, high), (low, _) in zip(RANGES, RANGES[1:]))
    assert all(any(low <= width <= high for low, high in RANGES) for width in DEVICES)
    assert {360, 390, 393, 412, 414, 430, 820, 1024, 1366, 1440, 1536, 1920, 2560} <= set(DEVICES)


def test_one_width_of_each_range_is_drawn_and_none_that_is_known(chance: None) -> None:
    known = [*USUAL, 390, 1920]
    for _ in range(500):
        widths = draw(known)
        assert [low <= width <= high for width, (low, high) in zip(widths, RANGES, strict=True)] == [True] * 4
        assert not set(known) & set(widths)


def test_the_widths_of_real_devices_come_more_often_and_never_surely(chance: None) -> None:
    often = Counter(width for _ in range(4000) for width in draw(USUAL))
    others = [often[width] for width in range(320, 481) if width not in {*DEVICES, *USUAL}]
    for phone in (360, 390, 393, 412, 414, 430):
        assert often[phone] > 5 * sum(others) / len(others) and often[phone] < 4000 / 4
    assert often[1920] > 200 and often[2560] > 200
    # And any other may come: a range somebody could rely on would be the hole again.
    assert sum(1 for count in others if count) > 0.95 * len(others)


def test_by_chance_is_nothing_that_can_be_computed() -> None:
    assert isinstance(drawn.CHANCE, random.SystemRandom)


# -- what is there --------------------------------------------------------------------------------------------------


def _of(classes: str = "", tag: str = "section", **more: str) -> Element:
    return Element(tag=tag, classes=classes.split()[:8], **more)


BANNER, ASIDE, MAIN = _of("banner"), _of("promo", "aside"), _of(tag="main", name="Today")
VIOLET = [(124, 58, 237, 1.0), (219, 39, 119, 1.0)]
BLUE = [(37, 99, 235, 1.0), (14, 165, 233, 1.0)]


def _gradient(element: Element, stops: Sequence[tuple[int, int, int, float]] = VIOLET) -> Decor:
    return Decor(kind="gradient", element=element, area=200_000, stops=list(stops))


def _wide(element: Element, by: int) -> Problem:
    return Problem(rule="sideways-scroll", element=element, found=f"{by}px")


Thing = Decor | Problem | Used


def _page(width: int, *things: Thing, **more: Any) -> PageFacts:
    return PageFacts(
        **{
            "width": width, "height": 800, "elements": 30, "tried": ["hover", "focus", "dark"],
            "decor": [one for one in things if isinstance(one, Decor)],
            "problems": [one for one in things if isinstance(one, Problem)],
            "used": [one for one in things if isinstance(one, Used)],
            **more,
        }
    )  # fmt: skip


def _looks(pages: Sequence[PageFacts], path: str = "/") -> Looks:
    return Looks(looks=[Look(path=path, pages=list(pages))], widths=[page.width for page in pages])


def _drawn(*pages: PageFacts, path: str = "/") -> Looks:
    """As a run has them: the page is opened anew for each width."""
    return Looks(looks=[Look(path=path, pages=[page]) for page in pages], widths=[page.width for page in pages])


def _listed(*things: Thing, only: str = "purple-gradient") -> tuple[Looks, list[Item]]:
    """The look a list was made from, with these at the three usual widths, and that list."""
    before = _looks([_page(width, *things) for width in USUAL])
    return before, [item for item in items_of(absolute(before)) if item.rule == only]


# The banner has the gradient at the three usual widths, and no other element has one there.
THE_LIST = _listed(_gradient(BANNER))
AS_LISTED = (_gradient(BANNER),)
Told = tuple[list[list[int]], list[list[int]], list[list[int]]]


def _at(width: int, *now: Thing, then: Sequence[Thing] | None = AS_LISTED, listed: tuple[Looks, list[Item]] = THE_LIST) -> Compared:
    """One page at one drawn width. ``then``: what the app had there before the change, None when it could not be asked."""
    before, approved = listed
    return compared(approved, _drawn(_page(width, *now)), _drawn(_page(width, *then)) if then is not None else Looks(), before=before)


def _told(found: Compared) -> Told:
    """At which widths: what is still there, what nobody can say, and what the app always had."""
    return [f.widths for _, f in found.there], [f.widths for _, f in found.unsure], [f.widths for f in found.own]


def test_the_list_is_one_gradient() -> None:
    assert [(item.rule, item.path) for item in THE_LIST[1]] == [("purple-gradient", "/")]


def test_a_page_with_nothing_of_it_has_nothing_of_it() -> None:
    assert _told(_at(1577)) == ([], [], [])


def test_the_approved_thing_itself_is_still_there() -> None:
    found = _at(390, *AS_LISTED)
    assert _told(found) == ([[390]], [], []) and found.there[0][0] == THE_LIST[1][0]


TAILWIND = "relative py-24 px-6 bg-gradient-to-r from-purple-600 to-pink-600 2xl:from-purple-700 2xl:to-pink-700"
LEFT_BEHIND = "relative py-24 px-6 bg-white 2xl:bg-gradient-to-r 2xl:from-purple-700 2xl:to-pink-700"


@pytest.mark.parametrize(
    ("was", "now"),
    [
        ("_hero_1a2b3_1", "_hero_9x8y7_1"),
        ("Hero_hero__x1Y2z", "Hero_hero__q9W8e"),
        ("hero svelte-1abcd2", "hero svelte-9xyzw8"),
        ("sc-aXZVg hZkPqR", "sc-aXZVg kWq2Lm"),
        ("css-1x2y3z", "css-9q8w7e"),
        ("MuiBox-root css-1x2y3z", "MuiBox-root css-9q8w7e"),
        (TAILWIND, LEFT_BEHIND),
        ("bg-gradient-to-r from-purple-600 to-pink-600", "bg-white 2xl:bg-gradient-to-r 2xl:from-purple-700"),
        ("", ""),
    ],
)
@pytest.mark.parametrize("stops", [VIOLET, BLUE])
def test_it_is_the_approved_one_whatever_class_the_build_or_the_change_gave_it(was: str, now: str, stops: Any) -> None:
    """Each was handed over as gone, with the gradient on every large screen: the diff names the class that somebody wrote."""
    then = _gradient(_of(was))
    assert _told(_at(1920, _gradient(_of(now), stops), then=[then], listed=_listed(then))) == ([[1920]], [], [])


def test_what_the_app_always_had_there_is_its_own_and_is_said_and_no_more() -> None:
    """The aside the app shows from 1400 px up, in the very colours of the banner."""
    found = _at(1577, _gradient(ASIDE), then=[*AS_LISTED, _gradient(ASIDE)])
    assert _told(found) == ([], [], [[1577]])
    [own] = found.own
    assert (own.rule, own.path, own.count) == ("purple-gradient", "/", 1) and "#7c3aed" in own.said
    hashed = _at(1577, _gradient(_of("_promo_9x8y7_1", "aside")), then=[*AS_LISTED, _gradient(_of("_promo_1a2b3_1", "aside"))])
    assert _told(hashed) == ([], [], [[1577]])


def test_it_is_said_once_for_all_the_widths_it_was_seen_at() -> None:
    both = _gradient(BANNER), _gradient(ASIDE)
    now, then = _drawn(_page(390, both[0]), _page(1024, both[1]), _page(1577, *both)), _drawn(*(_page(width, *both) for width in (390, 1024, 1577)))
    found = compared(THE_LIST[1], now, then, before=THE_LIST[0])
    assert _told(found) == ([[390, 1577]], [], [[1024, 1577]])
    assert found.there[0][1].count == found.own[0].count == 1


def test_what_the_app_did_not_have_there_came_with_the_change() -> None:
    """The aside is flat, and the banner has another class and its gradient from 1400 px up. One before and one after."""
    assert _told(_at(1577, _gradient(_of("intro")), then=[*AS_LISTED, _gradient(ASIDE)])) == ([[1577]], [], [])


def test_of_two_that_look_alike_the_approved_one_is_the_one_that_is_left() -> None:
    """Only utility classes, no name and no id. The app's own comes first on the page and is gone, and the other has new classes."""
    own, hero = _gradient(_of(TAILWIND.replace("py-24", "py-2"))), _gradient(_of(TAILWIND))
    assert _told(_at(1577, _gradient(_of(LEFT_BEHIND)), then=[own, hero], listed=_listed(hero))) == ([[1577]], [], [])


def test_elements_that_nothing_tells_apart_are_counted() -> None:
    """Both are a ``<div>`` with a style of its own, and the second is there on large screens only."""
    bare, other = _gradient(_of(tag="div")), _gradient(_of(tag="div"), [(79, 70, 229, 1.0), (147, 51, 234, 1.0)])
    listed = _listed(bare)
    assert _told(_at(1577, other, then=[bare, other], listed=listed)) == ([], [], [[1577]])
    both = _at(1577, bare, other, then=[bare, other], listed=listed)
    assert _told(both) == ([[1577]], [], [[1577]]) and both.there[0][1].count == 1
    assert _told(_at(390, bare, then=[bare], listed=listed)) == ([[390]], [], [])


@pytest.mark.parametrize("there", [1, 2])
def test_fewer_of_those_than_the_app_had_may_be_the_approved_one_or_its_own(there: int) -> None:
    """Two cards of one class from 1400 px, one of them on the list. With one gone nobody can say which."""
    card = _gradient(_of("card", "div"))
    found = _at(1577, *[card] * there, then=[card, card], listed=_listed(card))
    assert _told(found) == (([], [[1577]], []) if there == 1 else ([[1577]], [], [[1577]]))


@pytest.mark.parametrize(
    ("was", "there", "now"),
    [
        (_of("hero"), _of("hero hero-xl"), _of("hero hero-xl")),  # a script adds a class from 1536 px
        (_of("_hero_1a2b3_1"), _of("_hero_1a2b3_1 _wide_1a2b3_9"), _of("_hero_9x8y7_1 _wide_9x8y7_9")),
        (_of("p-4", id="hero"), _of("p-8", id="hero"), _of("p-8", id="hero")),
        (_of("p-4", "button", name="Start"), _of("p-8", "button", name="Start"), _of("p-8", "button", name="Start")),
        (_of("cta", "button", name="Start"), _of("cta", "button", name="Start planning now"), _of("cta", "button", name="Start planning now")),
    ],
)
def test_the_approved_one_may_have_another_name_at_that_width_in_the_untouched_app_too(was: Element, there: Element, now: Element) -> None:
    listed = _listed(_gradient(was))
    assert _told(_at(1920, _gradient(now), then=[_gradient(there)], listed=listed)) == ([[1920]], [], [])
    # And the aside beside it is the app's own all the same.
    then = [_gradient(there), _gradient(ASIDE)]
    assert _told(_at(1920, _gradient(ASIDE), then=then, listed=listed)) == ([], [], [[1920]])


@pytest.mark.parametrize(
    ("was", "there", "now"),
    [
        ("css-1x2y3z", "css-7k7k7k", "css-9q8w7e"),  # the style depends on the width, so the hash does
        ("MuiBox-root css-1x2y3z", "MuiBox-root css-7k7k7k", "MuiBox-root css-9q8w7e"),
        ("jss12", "jss14", "jss14"),
        (TAILWIND, LEFT_BEHIND, LEFT_BEHIND),
    ],
)
def test_where_nothing_tells_that_it_is_the_approved_one_a_person_looks(was: str, there: str, now: str) -> None:
    listed = _listed(_gradient(_of(was)))
    assert _told(_at(1920, _gradient(_of(now)), then=[_gradient(_of(there))], listed=listed)) == ([], [[1920]], [])


def test_an_aside_is_the_apps_own_where_the_approved_one_is_not_shown_at_all() -> None:
    """The banner is for phones and the aside for large screens, and nothing they are known by is the same."""
    assert _told(_at(1577, _gradient(ASIDE), then=[_gradient(ASIDE)])) == ([], [], [[1577]])


def test_with_the_app_not_asked_nobody_can_say_whose_it_is() -> None:
    assert _told(_at(1577, _gradient(ASIDE), then=None)) == ([], [[1577]], [])
    # Its page was opened and not seen whole: what it had there may be on the part nobody saw.
    now, half = _drawn(_page(1577, _gradient(ASIDE))), _drawn(_page(1577, truncated=True))
    assert _told(compared(THE_LIST[1], now, half, before=THE_LIST[0])) == ([], [[1577]], [])


def test_the_approved_element_under_its_own_name_is_still_there_whoever_can_be_asked() -> None:
    """With `--url` nobody can be asked. The one a person approved to go is no riddle for that, in its colours or in others."""
    for thing in (*AS_LISTED, _gradient(BANNER, BLUE)):
        assert _told(_at(1577, thing, then=None)) == ([[1577]], [], [])
    found = _at(1577, *AS_LISTED, _gradient(ASIDE), then=None)
    assert _told(found) == ([[1577]], [], []) and found.there[0][1].count == 1
    # One that has nothing to know it by is like every other of its tag, and a class that half of all elements have is nothing.
    for classes in ("", TAILWIND, "card", "MuiBox-root"):
        alike = _gradient(_of(classes))
        assert _told(_at(1577, alike, then=None, listed=_listed(alike))) == ([], [[1577]], []), classes
    named = _gradient(_of("card", name="Plans"))
    assert _told(_at(1577, named, then=None, listed=_listed(named))) == ([[1577]], [], [])


def test_the_app_is_asked_about_the_pages_and_widths_with_something_there_and_no_others() -> None:
    before, approved = THE_LIST
    now = _drawn(_page(390), _page(700, _gradient(BANNER)), _page(1577, _gradient(ASIDE), _gradient(BANNER)))
    asked = compared(approved, now, Looks(), before=before)
    assert asked.ask == {700: ["/"], 1577: ["/"]} and asked.about == {"/": ["purple-gradient"]}
    # Once it answered there is nothing left to ask, and what is still there at the usual widths needs no answer.
    assert not compared(approved, now, _drawn(_page(700, *AS_LISTED), _page(1577, *AS_LISTED)), before=before).ask
    assert not compared(approved, now, Looks(), before=before, known=approved).ask


def test_a_page_that_had_to_be_opened_twice_is_asked_once() -> None:
    """The first opening was cut short with half of the page, on both sides."""
    now = _drawn(_page(1577, _gradient(ASIDE), truncated=True), _page(1577, _gradient(ASIDE)))
    then = _drawn(_page(1577, truncated=True), _page(1577, *AS_LISTED, _gradient(ASIDE)))
    found = compared(THE_LIST[1], now, then, before=THE_LIST[0])
    assert _told(found) == ([], [], [[1577]]) and found.own[0].count == 1


def test_what_a_person_kept_needs_no_answer() -> None:
    logo = _gradient(_of("logo", "a", name="Todo"), BLUE)
    listed = _listed(*AS_LISTED, logo)
    assert _told(_at(1577, logo, then=None, listed=listed)) == ([], [], [])
    # Another class since the build, and a person had seen it at the usual widths: nothing to tell them.
    built, rebuilt = (_gradient(_of(name, "a"), BLUE) for name in ("_logo_1a2b3_1", "_logo_9x8y7_1"))
    assert _told(_at(1577, rebuilt, then=[*AS_LISTED, built], listed=_listed(*AS_LISTED, built))) == ([], [], [])
    # The logo is flat, and the banner is blue under another name.
    intro = _gradient(_of("intro"), BLUE)
    assert _told(_at(1577, intro, then=[*AS_LISTED, logo], listed=listed)) == ([[1577]], [], [])
    # What was kept is not the approved one under another name, though that one has its class and is not shown there.
    menu = _gradient(_of("logo wide", "a", name="Menu"))
    on_a_phone = _looks([_page(375, menu, logo), _page(768, logo), _page(1280, logo)])
    phones = on_a_phone, [item for item in items_of(absolute(on_a_phone)) if item.rule == "purple-gradient"]
    assert _told(_at(1577, logo, _gradient(ASIDE), then=[logo, _gradient(ASIDE)], listed=phones)) == ([], [], [[1577]])
    # And one more of the same is one more than was kept.
    assert _told(_at(1577, logo, logo, then=[*AS_LISTED, logo], listed=listed)) == ([[1577]], [], [])


def test_the_apps_own_in_another_colour_is_no_violet_gradient() -> None:
    assert _told(_at(1577, _gradient(ASIDE, BLUE), then=[*AS_LISTED, _gradient(ASIDE)])) == ([], [], [])


def test_the_same_kind_of_thing_on_another_page_is_not_asked_after() -> None:
    now = _drawn(_page(390, _gradient(ASIDE)), path="/about")
    assert _told(compared(THE_LIST[1], now, Looks(), before=THE_LIST[0])) == ([], [], [])


def test_what_is_still_there_at_the_usual_widths_is_not_asked_after_again() -> None:
    before, approved = THE_LIST
    assert _told(compared(approved, _drawn(_page(390, *AS_LISTED)), Looks(), before=before, known=approved)) == ([], [], [])


def test_one_tile_of_a_kind_that_is_a_pattern_only_by_the_dozen_is_not_worth_a_word() -> None:
    def tiles(count: int, name: str) -> list[Thing]:
        return [Decor(kind="nested-card", element=_of(name, "div"), group=2, area=9000) for _ in range(count)]

    listed = _listed(*tiles(6, "card"), only="nested-cards")
    then = [*tiles(6, "card"), *tiles(1, "note")]
    assert _told(_at(1577, *tiles(1, "note"), then=then, listed=listed)) == ([], [], [])
    assert _told(_at(1577, *tiles(1, "card"), then=then, listed=listed)) == ([[1577]], [], [])


# -- is it the app the list was made from ----------------------------------------------------------------------------


def _as_it_opened(*looks: Look) -> Looks:
    return Looks(looks=list(looks), widths=list(USUAL))


def test_an_app_is_known_by_what_was_approved_under_its_exact_name() -> None:
    before, approved = THE_LIST
    asked = to_show(approved, "/", before)
    [width] = asked  # one opening is enough
    assert width in USUAL
    assert shows(_drawn(_page(width, _gradient(ASIDE), *AS_LISTED)), "/", asked)
    for other in ((), (_gradient(ASIDE),), (_gradient(BANNER, BLUE),), (_gradient(_of("_banner_9x8y7_1")),)):
        assert not shows(_drawn(_page(width, *other)), "/", asked), other
    assert not shows(_drawn(_page(1577, *AS_LISTED)), "/", asked) and not shows(_drawn(_page(width, *AS_LISTED), path="/about"), "/", asked)


def test_all_of_it_has_to_be_there_and_a_width_more_is_opened_only_for_what_no_other_shows() -> None:
    """The banner may come from a style file and the block from a database, and only one of them went back."""
    block, pale = _gradient(_of("intro")), Problem(rule="low-contrast", element=MAIN, found="1.6:1")
    before = _looks([_page(375, *AS_LISTED, _wide(BAR, 40)), _page(768, *AS_LISTED), _page(1280, *AS_LISTED, block, pale)])
    asked = to_show(items_of(absolute(before)), "/", before)
    assert sorted(asked) == [375, 1280]
    there = {375: [*AS_LISTED, _wide(BAR, 40)], 1280: [*AS_LISTED, block, pale]}
    assert shows(_drawn(*(_page(width, *things) for width, things in there.items())), "/", asked)
    for width, things in there.items():
        for one in things:
            less = {**there, width: [thing for thing in things if thing is not one]}
            assert not shows(_drawn(*(_page(width, *left) for width, left in less.items())), "/", asked), one


def test_a_value_that_strays_is_what_a_page_is_known_by_too() -> None:
    before, approved = A_STRAY
    asked = to_show(approved, "/", before)
    [width] = asked
    assert shows(_drawn(_page(width, _text(GREY, 30), _text(NEARLY, 2))), "/", asked)
    assert not shows(_drawn(_page(width, _text(GREY, 41))), "/", asked)


def test_an_app_is_known_only_by_what_was_seen_as_its_page_opened() -> None:
    """Behind a click there is nothing that opening the page again would show."""
    before, approved = THE_LIST
    [look] = before.looks
    assert to_show(approved, "/", _as_it_opened(look.model_copy(update={"as_opened": False, "after": "goal/menu"}))) == {}
    assert to_show(approved, "/about", before) == {} == to_show(approved, "/", Looks())
    # What was there at one opening and not at the other is asked for: a page that shows it now and then says nothing for sure.
    now_and_then = _as_it_opened(look, Look(path="/", pages=[_page(width) for width in USUAL]))
    assert to_show(approved, "/", now_and_then) == to_show(approved, "/", before)


# -- what is broken -------------------------------------------------------------------------------------------------

BAR, TABLE = _of("toolbar", "div"), _of("prices", "table")
SCROLLS = _looks([_page(375, _wide(BAR, 40)), _page(768), _page(1280)])
IT_SCROLLS = SCROLLS, items_of(absolute(SCROLLS))


def test_a_page_that_is_mended_for_one_phone_only_is_not_mended() -> None:
    """Right at 375 px, and at 330 px the same bar pushes the page out still."""
    found = _at(330, _wide(BAR, 22), then=[_wide(BAR, 85)], listed=IT_SCROLLS)
    [(item, finding)] = found.there
    assert item == IT_SCROLLS[1][0] and finding.widths == [330] and "22" in finding.said


def test_a_table_that_was_always_too_wide_for_that_phone_is_said() -> None:
    assert _told(_at(330, _wide(TABLE, 60), then=[_wide(BAR, 85), _wide(TABLE, 60)], listed=IT_SCROLLS)) == ([], [], [[330]])
    assert _told(_at(330, _wide(TABLE, 60), then=[_wide(BAR, 85)], listed=IT_SCROLLS)) == ([[330]], [], [])


def test_an_app_that_is_measured_on_a_desk_only_does_not_have_to_fit_a_phone() -> None:
    """``[look] widths = [1280]`` says for which screens it is made. What does not depend on the room is asked after there too."""
    pale = Problem(rule="low-contrast", element=BAR, found="2.1:1")
    before = _looks([_page(1280, _wide(BAR, 40), pale, *AS_LISTED)])
    things = [_wide(BAR, 400), pale, *AS_LISTED]
    on_a_phone, on_a_laptop = (_at(width, *things, then=things, listed=(before, items_of(absolute(before)))) for width in (390, 1024))
    assert {item.rule for item, _ in on_a_phone.there} == {"low-contrast", "purple-gradient"} and not on_a_phone.unsure and not on_a_phone.own
    assert {item.rule for item, _ in on_a_laptop.there} == {"sideways-scroll", "low-contrast", "purple-gradient"}


# -- values that stray ------------------------------------------------------------------------------------------------


def _text(value: str, count: int, element: Element = MAIN) -> Used:
    return Used(prop="colour", value=value, role="text", count=count, element=element)


GREY, NEARLY, NEAR_TOO = "#444444", "#454545", "#434343"
A_STRAY = _listed(_text(GREY, 40), _text(NEARLY, 1, BANNER), only="new-colour")


def test_a_value_that_was_to_go_is_still_there_and_another_is_judged_like_the_rest() -> None:
    assert [item.rule for item in A_STRAY[1]] == ["new-colour"]

    def at(stray: Used, *then: Used) -> Told:
        return _told(_at(1577, _text(GREY, 40), stray, then=[_text(GREY, 40), *then] if then else None, listed=A_STRAY))

    assert at(_text(NEARLY, 1, ASIDE)) == ([[1577]], [], [])  # the value was to go, whichever element has it
    assert at(_text(NEAR_TOO, 1, ASIDE), _text(NEAR_TOO, 1, ASIDE)) == ([], [], [[1577]])
    assert at(_text(NEAR_TOO, 1, ASIDE), _text(NEARLY, 1, BANNER)) == ([[1577]], [], [])
    assert at(_text(NEAR_TOO, 1, ASIDE)) == ([], [[1577]], [])


def test_a_size_that_grows_with_the_screen_is_not_asked_after() -> None:
    of = [Used(prop="size", value="16px", count=40), Used(prop="size", value="15px", count=1)]
    listed = _listed(*of, only="new-size")
    assert [item.rule for item in listed[1]] == ["new-size"]
    assert _told(_at(1577, *of, then=None, listed=listed)) == ([], [], [])
