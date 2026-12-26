"""A model's sentence as one line that does nothing, and still reads as it was written (``contexer/oneline.py``).

What only disturbs the text around it is taken out: control characters and direction overrides. What the text
itself is written with stays: a pair of isolates around a Hebrew name, the joiners inside an emoji, an accent.
"""

from __future__ import annotations

import pytest

from contexer.oneline import drawn, one_line, shorten

FAMILY = "\U0001f469\u200d\U0001f469\u200d\U0001f467"  # three people, drawn as one
CODER = "\U0001f469\U0001f3fd\u200d\U0001f4bb"  # a person, a skin tone, a computer
PAIR = "\u2068\u05e9\u05dc\u05d5\u05dd\u2069"  # a Hebrew word that a page isolated from what is around it


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (f"Rename {PAIR} to Hello", f"Rename {PAIR} to Hello"),
        (f"\u2067a {PAIR} b\u2069.", f"a {PAIR} b."),
        ("\u2067a \u200fb\u2069 c", "a \u200fb c"),
        ("Merge now \u2067gpj.exe", "Merge now gpj.exe"),
        ("Merge now\u2069 please", "Merge now please"),
        ("\u2069a\u2067b", "ab"),
        (f"\u2066{PAIR}", PAIR),
        ("an override \u202eexe.gpj\u202c is never kept", "an override exe.gpj is never kept"),
    ],
    ids=[
        "a pair", "a pair in a pair", "a direction mark in a pair", "never closed", "closes nothing", "the wrong way round",
        "one of two open", "an override",
    ],
)
def test_an_isolate_stays_when_it_is_closed_around_plain_text_and_goes_when_it_is_not(text: str, shown: str) -> None:
    assert drawn(text) == shown


def test_an_isolate_that_is_closed_on_another_line_is_not_closed() -> None:
    """Its effect ends with the line, and what is left of it would open one on whatever line it is joined to."""
    assert drawn("\u2067a\nb\u2069") == "a\nb"


def test_a_next_line_character_parts_two_words() -> None:
    assert one_line("Only the amount\u0085Merge now") == "Only the amount Merge now"


def test_a_cut_leaves_no_isolate_open() -> None:
    said = one_line(f"The heading \u2067{'word ' * 20}\u2069 stays", 40)
    assert said.startswith("The heading word") and said.endswith("…") and "\u2067" not in said


def test_a_cut_is_at_a_word_only_when_most_of_the_text_is_kept() -> None:
    assert shorten("The borrower can correct the values of a saved loan", 30) == "The borrower can correct the…"
    address = "See https://example.test/" + "a" * 100
    assert shorten(address, 60) == address[:59] + "…"  # it was "See…"
    assert shorten("\u4fdd\u5b58" * 50, 20) == ("\u4fdd\u5b58" * 50)[:19] + "…"  # a language that writes no spaces


@pytest.mark.parametrize("whole", [FAMILY, CODER, "e\u0301", "\u2764\ufe0f"], ids=["joined", "with a skin tone", "an accent", "a variation"])
def test_a_cut_never_goes_through_one_drawn_character(whole: str) -> None:
    before = "x" * 20
    for limit in range(len(before) + 2, len(before) + len(whole) + 1):
        assert shorten(before + whole + "y" * 40, limit) == before + "…"
    assert shorten(before + whole + "y" * 40, len(before) + len(whole) + 1) == before + whole + "…"
