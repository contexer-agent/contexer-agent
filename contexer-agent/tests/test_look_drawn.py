"""The pages at widths nobody could know: which widths those are, and what of an approved list is on the pages there.

What went wrong with this in real runs. A gradient was kept for the widths that were never drawn, because the ranges were fixed
and a phone of 390 px was in none of them. An aside the app always showed from 1400 px up was called "approved to go". And an
aside that was made flat excused the approved gradient, which had another class by then, because the two were counted.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from typing import Any

import pytest

import contexer.look.drawn as drawn
from contexer.contract.restyle import Item
from contexer.look.change import Change
from contexer.look.compare import absolute, items_of
from contexer.look.drawn import DEVICES, RANGES, Compared, compared, draw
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

BANNER = Element(tag="section", classes=["banner"])
ASIDE = Element(tag="aside", classes=["promo"])
MAIN = Element(tag="main", name="Today")
VIOLET = [(124, 58, 237, 1.0), (219, 39, 119, 1.0)]
BLUE = [(37, 99, 235, 1.0), (14, 165, 233, 1.0)]


def _gradient(element: Element, stops: Sequence[tuple[int, int, int, float]] = VIOLET) -> Decor:
    return Decor(kind="gradient", element=element, area=200_000, stops=list(stops))


def _wide(element: Element, by: int) -> Problem:
    return Problem(rule="sideways-scroll", element=element, found=f"{by}px")


def _page(width: int, *things: Decor | Problem | Used, **more: Any) -> PageFacts:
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


def _wrote(*added: str, removed: Sequence[str] = (), file: str = "style.css") -> Change:
    lines = [*(f"-{line}" for line in removed), *(f"+{line}" for line in added)]
    return Change(f"--- a/{file}\n+++ b/{file}\n@@ -1,{len(removed)} +1,{len(added)} @@\n" + "\n".join(lines) + "\n")


# What a coding agent does that does its job: the banner is flat.
THE_JOB = _wrote(".banner { background: #fff; }", removed=[".banner { background: linear-gradient(90deg, #7c3aed, #db2777); }"])
NOT_KNOWN = Change("")

# The list was made from this: the banner has the gradient at the three usual widths, and no other element has one there.
BEFORE = _looks([_page(width, _gradient(BANNER)) for width in USUAL])
GRADIENT = items_of(absolute(BEFORE))


def _at(width: int, *things: Decor | Problem | Used, change: Change = THE_JOB, approved: Sequence[Item] = GRADIENT, before: Looks = BEFORE) -> Compared:
    """One page at one drawn width, after ``change``."""
    return compared(approved, _drawn(_page(width, *things)), before=before, change=change)


def _told(found: Compared) -> tuple[list[list[int]], list[list[int]], list[list[int]]]:
    """At which widths: what is still there, what nobody can say, and what is only said."""
    return [f.widths for _, f in found.there], [f.widths for _, f in found.unsure], [f.widths for f in found.beside]


def test_the_list_is_one_gradient() -> None:
    assert [(item.rule, item.path) for item in GRADIENT] == [("purple-gradient", "/")]


def test_a_page_with_nothing_of_it_has_nothing_of_it() -> None:
    assert _told(_at(1577)) == ([], [], [])


@pytest.mark.parametrize("change", [THE_JOB, _wrote("nothing"), NOT_KNOWN])
def test_the_approved_thing_itself_is_still_there_whatever_the_change_says(change: Change) -> None:
    found = _at(390, _gradient(BANNER), change=change)
    assert _told(found) == ([[390]], [], []) and found.there[0][0] == GRADIENT[0]


def test_what_the_change_does_not_name_is_said_and_no_more() -> None:
    """The aside the app shows from 1400 px up, in the very colours of the banner. So is an offer that is another one at every opening."""
    found = _at(1577, _gradient(ASIDE))
    assert _told(found) == ([], [], [[1577]])
    [beside] = found.beside
    assert (beside.rule, beside.path, beside.count) == ("purple-gradient", "/", 1) and "#7c3aed" in beside.said


def test_it_is_said_once_for_all_the_widths_it_was_seen_at() -> None:
    now = _drawn(_page(390, _gradient(BANNER)), _page(1024, _gradient(ASIDE)), _page(1577, _gradient(BANNER), _gradient(ASIDE)))
    found = compared(GRADIENT, now, before=BEFORE, change=THE_JOB)
    assert _told(found) == ([[390, 1577]], [], [[1024, 1577]])
    assert found.there[0][1].count == found.beside[0].count == 1


def test_the_approved_one_under_another_name_is_for_a_person_though_there_are_no_more_than_before() -> None:
    """The aside is flat, and the banner has another class and its gradient from 1400 px up. One before and one after."""
    intro = Element(tag="section", classes=["intro"])
    swapped = _wrote(".promo { background: #eee; }", "@media (min-width: 1400px) { .intro { background: linear-gradient(90deg, #7c3aed, #db2777); } }")
    found = _at(1577, _gradient(intro), change=swapped)
    assert _told(found) == ([], [[1577]], []) and found.unsure[0][0] == GRADIENT[0]


@pytest.mark.parametrize(
    "line",
    [
        "@media (min-width: 1400px) { main { background: linear-gradient(90deg, #7c3aed, #db2777); } }",
        "@media (min-width: 1400px) { main { background: linear-gradient(90deg, #7C3AEDFF, rgb(219 39 119)); } }",
    ],
)
def test_a_gradient_that_the_change_writes_is_not_the_apps_own_whatever_has_it(line: str) -> None:
    """Nothing of the aside is in the diff. The colours are."""
    assert _told(_at(1577, _gradient(ASIDE), change=_wrote(line))) == ([], [[1577]], [])
    assert _told(_at(1577, _gradient(ASIDE, BLUE), change=_wrote(line))) == ([], [], [])  # another colour, and of another kind


WITH_VARIABLES = "background: linear-gradient(90deg, var(--violet), var(--pink));"


@pytest.mark.parametrize(
    ("element", "removed", "added"),
    [
        # The project had the class, and the rule has more to it now.
        (ASIDE, [".promo { padding: 8px; }"], [f".promo {{ padding: 8px; {WITH_VARIABLES} }}"]),
        (MAIN, [], [f"@media (min-width: 1400px) {{ main {{ {WITH_VARIABLES} }} }}"]),
        # Only who has it is another one: the colours are in a line that was there.
        (MAIN, [".banner {", "  background: linear-gradient(90deg, #7c3aed, #db2777);", "}"], ["main,", "nav {", "  background: linear-gradient(90deg, #7c3aed, #db2777);", "}"]),
    ],
)
def test_a_rule_the_change_writes_for_an_element_may_have_made_what_it_has(element: Element, removed: list[str], added: list[str]) -> None:
    assert _told(_at(1577, _gradient(element), change=_wrote(*added, removed=removed))) == ([], [[1577]], [])


def test_a_file_that_was_only_indented_anew_wrote_nothing_that_was_there() -> None:
    """Every line of it is in the diff twice, those of the aside too."""
    aside = [".promo { background: linear-gradient(90deg, #7c3aed, #db2777); }", "aside { margin: 0; }"]
    rewritten = _wrote("  .banner { background: #fff; }", *(f"  {line}" for line in aside), removed=[".banner { background: linear-gradient(90deg, #7c3aed, #db2777); }", *aside])
    assert _told(_at(1577, _gradient(ASIDE), change=rewritten)) == ([], [], [[1577]])


@pytest.mark.parametrize(
    ("file", "line", "known"),
    [
        ("dist/late.css", "main { color: red; }", False),
        ("app/style.min.css", "main { color: red; }", False),
        ("style.css", ".x { content: '%s'; }" % ("x" * 3000), False),
        ("package-lock.json", '"version": "1.2.3"', True),
        ("tests/page.spec.ts", "await page.goto('/');", True),
    ],
)
def test_a_style_sheet_nobody_reads_leaves_it_open_what_the_change_made(file: str, line: str, known: bool) -> None:
    found = _at(1577, _gradient(ASIDE), change=_wrote(line, file=file))
    assert _told(found) == (([], [], [[1577]]) if known else ([], [[1577]], []))


def test_a_class_list_that_the_change_writes_is_the_same() -> None:
    """With a utility library no colour is in the diff, and no class is the element's own."""
    classes = ["min-[1400px]:bg-gradient-to-r", "from-violet-600", "to-pink-600", "p-6"]
    line = f'<main className="{" ".join(classes)}">'
    main = Element(tag="main", name="Today", classes=classes)
    assert _told(_at(1577, _gradient(main), change=_wrote(line, file="app.tsx"))) == ([], [[1577]], [])
    assert _told(_at(1577, _gradient(main), change=_wrote("<p>", removed=[line], file="app.tsx"))) == ([], [], [[1577]])


def test_the_words_of_the_approved_one_on_another_element_are_for_a_person() -> None:
    link, button = Element(tag="a", classes=["go"], name="Start now"), Element(tag="button", role="button", name="Start now")
    before = _looks([_page(width, _gradient(link)) for width in USUAL])
    found = _at(1577, _gradient(button), approved=items_of(absolute(before)), before=before)
    assert _told(found) == ([], [[1577]], [])


def test_with_no_diff_nobody_can_say_what_the_change_made() -> None:
    assert _told(_at(1577, _gradient(ASIDE), change=NOT_KNOWN)) == ([], [[1577]], [])


def test_what_a_person_kept_is_excused_by_what_it_is_and_not_by_how_many_there_are() -> None:
    logo = Element(tag="a", classes=["logo"], name="Todo")
    before = _looks([_page(width, _gradient(BANNER), _gradient(logo, BLUE)) for width in USUAL])
    only_violet = [item for item in items_of(absolute(before)) if item.rule == "purple-gradient"]
    named = _wrote(".logo { color: #111; }", ".intro { background: linear-gradient(90deg, #2563eb, #0ea5e9); }")
    for change in (named, NOT_KNOWN):
        assert _told(_at(1577, _gradient(logo, BLUE), change=change, approved=only_violet, before=before)) == ([], [], [])
    # The logo is flat, and the banner is blue under another name.
    intro = _gradient(Element(tag="section", classes=["intro"]), BLUE)
    assert _told(_at(1577, intro, change=named, approved=only_violet, before=before)) == ([], [[1577]], [])


def test_a_gradient_that_was_painted_another_colour_for_one_width_is_found_too() -> None:
    assert _told(_at(390, _gradient(BANNER, BLUE))) == ([[390]], [], [])
    assert _told(_at(1577, _gradient(ASIDE, BLUE))) == ([], [], [])  # it is no violet gradient, and nobody asked about blue ones


def test_the_same_kind_of_thing_on_another_page_is_not_asked_after() -> None:
    now = _drawn(_page(390, _gradient(ASIDE)), path="/about")
    assert _told(compared(GRADIENT, now, before=BEFORE, change=NOT_KNOWN)) == ([], [], [])


def test_one_tile_of_a_kind_that_is_a_pattern_only_by_the_dozen_is_not_worth_a_word() -> None:
    def tiles(count: int, name: str) -> list[Decor]:
        return [Decor(kind="nested-card", element=Element(tag="div", classes=[name]), group=2, area=9000) for _ in range(count)]

    before = _looks([_page(width, *tiles(6, "card")) for width in USUAL])
    approved = items_of(absolute(before))
    assert [item.rule for item in approved] == ["nested-cards"]
    assert _told(_at(1577, *tiles(1, "note"), approved=approved, before=before)) == ([], [], [])
    assert _told(_at(1577, *tiles(1, "card"), approved=approved, before=before)) == ([[1577]], [], [])


# -- what is broken -------------------------------------------------------------------------------------------------

BAR = Element(tag="div", classes=["toolbar"])
TABLE = Element(tag="table", classes=["prices"])
SCROLLS = _looks([_page(375, _wide(BAR, 40)), _page(768), _page(1280)])
IT_SCROLLS = items_of(absolute(SCROLLS))


def test_a_page_that_is_mended_for_one_phone_only_is_not_mended() -> None:
    """Right at 375 px, and at 330 px the same bar pushes the page out still."""
    found = _at(330, _wide(BAR, 22), approved=IT_SCROLLS, before=SCROLLS)
    [(item, finding)] = found.there
    assert item == IT_SCROLLS[0] and finding.widths == [330] and "22" in finding.said


def test_a_table_that_is_too_wide_for_that_phone_is_said_unless_the_change_touched_it() -> None:
    assert _told(_at(330, _wide(TABLE, 60), approved=IT_SCROLLS, before=SCROLLS)) == ([], [], [[330]])
    touched = _wrote(".prices { min-width: 390px; }")
    assert _told(_at(330, _wide(TABLE, 60), change=touched, approved=IT_SCROLLS, before=SCROLLS)) == ([], [[330]], [])


def test_an_app_that_is_measured_on_a_desk_only_does_not_have_to_fit_a_phone() -> None:
    """``[look] widths = [1280]`` says for which screens it is made. What does not depend on the room is asked after there too."""
    pale = Problem(rule="low-contrast", element=BAR, found="2.1:1")
    before = _looks([_page(1280, _wide(BAR, 40), pale, _gradient(BANNER))])
    approved = items_of(absolute(before))
    things = [_wide(BAR, 400), pale, _gradient(BANNER)]
    on_a_phone, on_a_laptop = (_at(width, *things, approved=approved, before=before) for width in (390, 1024))
    assert {item.rule for item, _ in on_a_phone.there} == {"low-contrast", "purple-gradient"} and not on_a_phone.unsure and not on_a_phone.beside
    assert {item.rule for item, _ in on_a_laptop.there} == {"sideways-scroll", "low-contrast", "purple-gradient"}


# -- values that stray ------------------------------------------------------------------------------------------------


def _text(value: str, count: int, element: Element = MAIN) -> Used:
    return Used(prop="colour", value=value, role="text", count=count, element=element)


GREY, NEARLY = "#444444", "#454545"
STRAYED = _looks([_page(width, _text(GREY, 40), _text(NEARLY, 1, BANNER)) for width in USUAL])
A_STRAY = items_of(absolute(STRAYED))


def test_a_value_that_was_to_go_is_still_there_and_another_is_judged_like_the_rest() -> None:
    assert [item.rule for item in A_STRAY] == ["new-colour"]

    def at(stray: Used, change: Change = THE_JOB) -> Any:
        return _told(_at(1577, _text(GREY, 40), stray, change=change, approved=A_STRAY, before=STRAYED))

    assert at(_text(NEARLY, 1, ASIDE)) == ([[1577]], [], [])  # the value was to go, whichever element has it
    assert at(_text("#434343", 1, ASIDE)) == ([], [], [[1577]])
    assert at(_text("#434343", 1, ASIDE), _wrote(".promo { margin: 0; }")) == ([], [[1577]], [])
    assert at(_text("#434343", 1, ASIDE), _wrote("small { color: #434343; }")) == ([], [[1577]], [])
    assert at(_text("#434343", 1, ASIDE), NOT_KNOWN) == ([], [[1577]], [])


def test_a_size_that_grows_with_the_screen_is_not_asked_after() -> None:
    of = [Used(prop="size", value="16px", count=40), Used(prop="size", value="15px", count=1)]
    before = _looks([_page(width, *of) for width in USUAL])
    approved = items_of(absolute(before))
    assert [item.rule for item in approved] == ["new-size"]
    assert _told(_at(1577, *of, approved=approved, before=before)) == ([], [], [])
