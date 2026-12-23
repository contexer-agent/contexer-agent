"""What the front page and the guides say about versions and measurements holds (#331)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from packaging.version import Version

from contexer import __version__

PACKAGE = Path(__file__).resolve().parents[1]
README = PACKAGE.parent / "README.md"
RESULTS = PACKAGE / "bench" / "RESULTS.md"
# What a person reads to use Contexer as it is. Records of past work (docs/agentic, production, archive) are not guides.
GUIDES = [README, PACKAGE / "README.md", PACKAGE / "PYPI.md", *sorted((PACKAGE / "docs").glob("*.md"))]

# A version a guide says it is about: "version 0.9.2", "`contexer v0.9.2`", "...@v0.9.2". History is written without
# the word ("until 0.5.0", "measured on 0.3.0"), so it stays true and is not matched.
_CLAIMED = re.compile(r"(?:\bversion\s+v?|\bcontexer v|@v)(\d+\.\d+\.\d+)", re.IGNORECASE)


def _outdated(text: str) -> list[str]:
    ours = {found for found in _CLAIMED.findall(text) if Version(found) < Version(__version__)}
    return sorted(ours)


@pytest.mark.parametrize("guide", GUIDES, ids=lambda path: path.relative_to(PACKAGE.parent).as_posix())
def test_no_guide_names_a_version_older_than_the_package(guide: Path) -> None:
    text = re.sub(r"uses: actions/\S+", "", guide.read_text(encoding="utf-8"))  # other projects' versions
    assert _outdated(text) == []


def test_an_old_version_is_found_and_history_is_not() -> None:
    assert _outdated("Version 0.1.0 works. You see `contexer v0.1.1`. uses: a/b@v0.1.2") == ["0.1.0", "0.1.1", "0.1.2"]
    assert _outdated(f"Version {__version__}. Until 0.5.0 there were two; measured on 0.3.0.") == []


def _measured_rows() -> list[list[str]]:
    section = README.read_text(encoding="utf-8").split("## How accurate is it?", 1)[1].split("\n## ", 1)[0]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in section.splitlines() if line.startswith("|")]
    return rows[2:]


def _results_sections() -> list[str]:
    """Every `##`/`###` section of RESULTS.md, with `46 / 46` written `46/46`."""
    text = re.sub(r"(\d) / (\d)", r"\1/\2", RESULTS.read_text(encoding="utf-8"))
    return re.split(r"\n(?=#{2,3} )", text)


def test_every_measurement_on_the_front_page_is_in_the_results_with_its_date_and_version() -> None:
    rows = _measured_rows()
    assert len(rows) >= 3
    for row in rows:
        date, version = re.search(r"\d{4}-\d\d-\d\d", row[-1]), re.search(r"\d+\.\d+\.\d+", row[-1])
        assert date and version, f"no date and version: {row}"
        numbers = re.findall(r"\d+/\d+|\d+(?=%)|\d+(?=–\d+%)", " ".join(row[1:-1]))
        assert numbers, row
        holding = [s for s in _results_sections() if date[0] in s and version[0] in s and all(n in s for n in numbers)]
        assert holding, f"RESULTS.md has no section with {numbers}, {date[0]} and {version[0]}"
