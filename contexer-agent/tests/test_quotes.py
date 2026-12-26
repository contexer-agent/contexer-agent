"""Where a line a model quoted is in a file (#248).

A review note says a line of code is wrong. Code looks for the line it quotes before the claim counts:
word for word, near the line the note names. In a real review a note said a function returns 61 for an
input the file returns null for; a note that has to show its line is at least about code that is there.
"""

from __future__ import annotations

import pytest

from contexer.crew.quotes import MIN_QUOTE_CHARS, NEAR_LINES, found_at

FILE = [
    "export function numericValue(raw) {",
    "  const text = String(raw).trim();",
    '  if (text.includes(",")) return null;',
    "  const parsed = Number.parseFloat(text);",
    "  return Number.isNaN(parsed) ? null : parsed;",
    "}",
    "",
    "export function label(value) {",
    "  return value === null ? 'none' : String(value);",
    "}",
    *[f"// filler {n}" for n in range(11, 40)],
    "  return value === null ? 'none' : String(value);",
]


def test_a_line_quoted_word_for_word_is_found_at_its_number() -> None:
    assert found_at('if (text.includes(",")) return null;', FILE, near=3) == 3


def test_spaces_and_the_marks_around_a_quote_do_not_matter_and_letters_do() -> None:
    assert found_at('`  if (text.includes(","))   return null;`', FILE, near=3) == 3
    assert found_at('IF (TEXT.INCLUDES(",")) RETURN NULL;', FILE, near=3) == 0  # code is not found by its lower case


def test_a_part_of_the_line_is_enough_when_it_is_long_enough() -> None:
    assert found_at("Number.parseFloat(text)", FILE, near=4) == 4
    assert len("}") < MIN_QUOTE_CHARS and found_at("}", FILE, near=6) == 0  # a brace is on every other line
    assert found_at("return", FILE, near=5) == 0


@pytest.mark.parametrize("copied", ['+  if (text.includes(",")) return null;', '3: if (text.includes(",")) return null;', '-  if (text.includes(",")) return null;'])
def test_what_a_copy_from_the_diff_or_from_a_numbered_read_puts_in_front_is_read_past(copied: str) -> None:
    assert found_at(copied, FILE, near=3) == 3


def test_only_lines_near_the_one_named_count_and_the_closest_wins() -> None:
    quote = "return value === null ? 'none' : String(value);"

    assert found_at(quote, FILE, near=9) == 9
    assert found_at(quote, FILE, near=9 + NEAR_LINES) == 9
    assert found_at(quote, FILE, near=9 + NEAR_LINES + 1) == 0  # six lines off is another place
    assert found_at(quote, FILE, near=38) == 40  # the same text twice: the one beside the line named
    assert found_at(quote, FILE, near=500) == 0


def test_with_no_line_named_the_first_place_it_is_at_counts() -> None:
    assert found_at("return value === null ? 'none' : String(value);", FILE) == 9


def test_of_several_quoted_lines_the_first_long_enough_decides() -> None:
    assert found_at('}\n\nexport function label(value) {\n  return value === null', FILE, near=8) == 8


def test_a_line_that_is_not_in_the_file_is_not_found() -> None:
    assert found_at('if (text.includes(".")) return 61;', FILE, near=3) == 0
    assert found_at("", FILE, near=3) == 0 and found_at("   ", FILE) == 0
    assert found_at("return value === null", [], near=1) == 0
