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


def test_the_size_of_the_suite_is_said_the_same_everywhere() -> None:
    """The front page's count is of a CI run it names; the others went stale at 2,500 (#331)."""
    said = {g.name: set(re.findall(r"[Aa]bout (\d,\d{3}) tests", g.read_text(encoding="utf-8"))) for g in GUIDES}
    assert set().union(*said.values()) == {"6,200"}, said


def test_the_release_steps_say_that_the_guides_name_the_new_version() -> None:
    steps = (PACKAGE.parent / "CONTRIBUTING.md").read_text(encoding="utf-8").split("## Making a release", 1)[1].split("\n## ", 1)[0]
    assert "tests/test_docs_claims.py" in steps and "docs/usage.md" in steps and "pyproject.toml" in steps


def test_what_counts_as_local_is_said_where_the_flag_is() -> None:
    text = " ".join((PACKAGE / "docs" / "usage.md").read_text(encoding="utf-8").split())
    assert not [name for name in ("`127.1`", "`*.lan`", "`100.64.0.0/10`", "`http://web:3000`", "backslash") if name not in text]


def test_the_limits_do_not_say_the_checkers_check_stays_on_this_machine() -> None:
    text = (PACKAGE / "docs" / "data-and-limits.md").read_text(encoding="utf-8")
    assert "against the app on this machine" not in text and "the address the run was given" in text


def test_a_guide_that_lists_the_dollar_limit_says_which_agent_keeps_it() -> None:
    limits = (PACKAGE / "docs" / "guide.md").read_text(encoding="utf-8").split("Limits you set:", 1)[1].split("\n\n", 1)[0]
    assert "--max-usd" in limits and "Claude Code" in limits


def test_the_guide_says_that_an_approval_by_yes_counts_on_a_live_address() -> None:
    section = (PACKAGE / "docs" / "usage.md").read_text(encoding="utf-8").split("## Check an app that already runs", 1)[1].split("\n## ", 1)[0]
    assert "an earlier `--yes`" in " ".join(section.split())


def test_the_release_steps_run_the_model_gates_on_the_merged_commit_before_the_tag() -> None:
    steps = (PACKAGE.parent / "CONTRIBUTING.md").read_text(encoding="utf-8").split("## Making a release", 1)[1].split("\n## ", 1)[0]
    merged, gates, tag = steps.index("Merge the pull request"), steps.index("need a model key"), steps.index("push the tag")
    assert merged < gates < tag and "merged commit" in " ".join(steps.split())
