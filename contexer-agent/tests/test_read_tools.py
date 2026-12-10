"""The read tools give a window and a few matches, and say how to get more (#241, readers that converge).

An agent's conversation is sent again at every step, so what a read returns is paid for at every step
after it. A file read is a window of about 100 lines (SWE-agent measured that a 100-line viewer did
better than whole files, and a 30-line one did worse); a search is a few short matches. Both end with
one line that says what was left out and how to ask for it. The hard caps are the old ones.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.crew import readtools
from contexer.crew.readtools import project_tools


def _tool(project: Path, name: str) -> Any:
    return next(tool for tool in project_tools(project) if tool.name == name)


def _numbered(answer: str) -> list[int]:
    """The line numbers a read returned, without its closing line."""
    return [int(line.split(":", 1)[0]) for line in answer.splitlines() if line.split(":", 1)[0].isdigit()]


def _file(project: Path, name: str, lines: int) -> None:
    (project / name).write_text("".join(f"const line{n} = {n};\n" for n in range(1, lines + 1)), encoding="utf-8")


# -- read_file ---------------------------------------------------------------------


def test_a_file_read_is_a_window_of_100_lines_that_says_how_to_ask_for_the_next(tmp_path: Path) -> None:
    _file(tmp_path, "app.js", 340)
    read = _tool(tmp_path, "read_file")

    first = read.invoke({"path": "app.js"})

    assert _numbered(first) == list(range(1, 101))
    closing = first.splitlines()[-1]
    assert "1-100 of 340" in closing and "start=101" in closing and "read_file" in closing
    # The closing line is enough to go on: the next window starts where it says.
    second = read.invoke({"path": "app.js", "start": 101})
    assert _numbered(second) == list(range(101, 201)) and "start=201" in second.splitlines()[-1]
    last = read.invoke({"path": "app.js", "start": 301})
    assert _numbered(last) == list(range(301, 341))
    assert "301-340 of 340" in last.splitlines()[-1] and "start=" not in last.splitlines()[-1]


def test_a_caller_gets_as_many_lines_as_it_asks_for_up_to_the_old_cap(tmp_path: Path) -> None:
    _file(tmp_path, "long.js", 1_000)
    read = _tool(tmp_path, "read_file")

    assert _numbered(read.invoke({"path": "long.js", "lines": 250})) == list(range(1, 251))
    most = read.invoke({"path": "long.js", "lines": 5_000})
    assert _numbered(most) == list(range(1, readtools._MAX_READ_LINES + 1)) and readtools._MAX_READ_LINES == 400
    assert "start=401" in most.splitlines()[-1]
    assert _numbered(read.invoke({"path": "long.js", "start": 10, "lines": 5})) == [10, 11, 12, 13, 14]


def test_a_short_file_comes_whole_and_a_few_lines_past_the_window_do_not_cost_a_step(tmp_path: Path) -> None:
    _file(tmp_path, "small.js", 30)
    _file(tmp_path, "nearly.js", 115)
    _file(tmp_path, "over.js", 150)
    read = _tool(tmp_path, "read_file")

    small = read.invoke({"path": "small.js"})
    assert _numbered(small) == list(range(1, 31))
    assert "1-30 of 30" in small.splitlines()[-1] and "end of the file" in small.splitlines()[-1]
    # 15 lines past the window: a second call for them would send the first 100 again.
    assert _numbered(read.invoke({"path": "nearly.js"})) == list(range(1, 116))
    assert _numbered(read.invoke({"path": "over.js"})) == list(range(1, 101))
    # A caller that asked for a few lines gets those and no more.
    assert _numbered(read.invoke({"path": "small.js", "lines": 20})) == list(range(1, 21))


def test_the_window_is_never_under_the_100_lines_that_were_measured_to_work() -> None:
    assert readtools.DEFAULT_READ_LINES >= 100


# -- grep --------------------------------------------------------------------------


@pytest.mark.parametrize("asked", [{"pattern": "needle"}, {"pattern": "needl.", "regex": True}], ids=["literal", "regex"])
def test_a_search_returns_a_few_matches_and_says_how_many_more_there_are(tmp_path: Path, asked: dict[str, Any]) -> None:
    (tmp_path / "many.txt").write_text("needle here\n" * 500, encoding="utf-8")
    grep = _tool(tmp_path, "grep")

    answer = grep.invoke(asked).splitlines()

    assert len(answer) == readtools.DEFAULT_MATCHES + 1 == 21
    assert answer[0] == "many.txt:1: needle here"
    assert "480 more" in answer[-1] and "narrow the pattern" in answer[-1].lower() and "limit" in answer[-1]
    # Asked for more, it gives more, and never more than the old cap.
    more = grep.invoke({**asked, "limit": 45}).splitlines()
    assert len(more) == 46 and "455 more" in more[-1]
    most = grep.invoke({**asked, "limit": 5_000}).splitlines()
    assert len(most) == readtools._MAX_MATCHES + 1 == 61 and "440 more" in most[-1]


@pytest.mark.parametrize("asked", [{"pattern": "needle"}, {"pattern": "needl.", "regex": True}], ids=["literal", "regex"])
def test_a_search_that_was_not_cut_has_no_closing_line(tmp_path: Path, asked: dict[str, Any]) -> None:
    (tmp_path / "few.txt").write_text("needle one\nother\nneedle two\n", encoding="utf-8")

    assert _tool(tmp_path, "grep").invoke(asked) == "few.txt:1: needle one\nfew.txt:3: needle two"


@pytest.mark.parametrize("asked", [{"pattern": "needle"}, {"pattern": "needl.", "regex": True}], ids=["literal", "regex"])
def test_a_long_matching_line_is_cut_short_around_the_match(tmp_path: Path, asked: dict[str, Any]) -> None:
    (tmp_path / "wide.txt").write_text("start " + "x" * 1_000 + " the needle is here " + "y" * 600 + "\nneedle\n", encoding="utf-8")

    wide, short = _tool(tmp_path, "grep").invoke(asked).splitlines()

    assert wide.startswith("wide.txt:1: ...") and wide.endswith("...")
    assert "needle" in wide and len(wide) <= len("wide.txt:1: ") + readtools.GREP_LINE_CHARS + 6
    assert readtools.GREP_LINE_CHARS < readtools._MAX_LINE_CHARS == 300
    assert short == "wide.txt:2: needle"


@pytest.mark.parametrize("asked", [{"pattern": "needle"}, {"pattern": "needl.", "regex": True}], ids=["literal", "regex"])
def test_counting_what_was_left_out_is_bounded_too(tmp_path: Path, asked: dict[str, Any]) -> None:
    (tmp_path / "flood.txt").write_text("needle\n" * 5_000, encoding="utf-8")

    answer = _tool(tmp_path, "grep").invoke(asked).splitlines()

    assert len(answer) == 21 and f"at least {readtools._MAX_COUNTED:,} more" in answer[-1]


def test_a_regular_expression_gets_its_whole_limit_however_long_its_process_takes_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen on a laptop running three test processes at once: `tot.l` answered "ran into the limit of 2 seconds".

    The search runs in a process of its own, and starting Python under load took most of the limit. What
    the limit is for is the search: a pattern that never ends. Starting the process is not counted.
    """
    (tmp_path / "app.js").write_text("const total = 1;\n", encoding="utf-8")
    slow_start = "import time\ntime.sleep(2.5)\n"  # longer than the whole limit, before the search begins
    monkeypatch.setattr(readtools, "_REGEX_CHILD", slow_start + readtools._REGEX_CHILD)

    assert _tool(tmp_path, "grep").invoke({"pattern": "tot.l", "regex": True}) == "app.js:1: const total = 1;"


def test_the_tools_say_in_their_descriptions_what_a_caller_gets_by_default(tmp_path: Path) -> None:
    read, grep = project_tools(tmp_path)

    assert "100" in read.description and "400" in read.description
    assert "20" in grep.description and "60" in grep.description
    assert set(grep.args) == {"pattern", "path", "regex", "limit"}
