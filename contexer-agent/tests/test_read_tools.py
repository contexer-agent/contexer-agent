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


# -- a path that is not there, and a pattern searched as text (#247, #244) -----------------------
#
# Recorded on a real repository: `grep` on AGENTS.md, CLAUDE.md and src/worker/parsing, none of which
# was there, answered "No match for '...'", which reads as "the file is there and does not say this".
# `formatDate|export function` and `route\(` sent with regex false got the same answer.


def _project(root: Path) -> Path:
    for name in ("README.md", "src/app.js", "src/worker/parse.ts", "src/worker/dal/reports.ts"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("export function parse(line) { return line; }\n", encoding="utf-8")
    for closed in (".env", ".git/config", "node_modules/pkg/index.js", ".contexer/contracts/a.json", "id_rsa", "src/worker/.env.local"):
        (root / closed).parent.mkdir(parents=True, exist_ok=True)
        (root / closed).write_text("SECRET=1\n", encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("name", "asked"),
    [
        ("grep", {"pattern": ".", "path": "AGENTS.md"}),
        ("grep", {"pattern": "parse", "path": "AGENTS.md", "regex": True}),
        ("read_file", {"path": "AGENTS.md"}),
    ],
    ids=["grep", "grep-regex", "read_file"],
)
def test_a_path_that_is_not_there_is_said_and_the_folder_is_listed(tmp_path: Path, name: str, asked: dict[str, Any]) -> None:
    answer = _tool(_project(tmp_path), name).invoke(asked)

    assert answer.startswith("Error: there is no file or folder 'AGENTS.md'") and "No match" not in answer
    assert "README.md" in answer and "src/" in answer  # what is there, a folder marked as one
    # Never a name the tools would refuse to open: listing it would say that it exists.
    for closed in (".env", ".git", "node_modules", ".contexer", "id_rsa"):
        assert closed not in answer, closed


def test_the_folder_listed_is_the_nearest_one_that_exists(tmp_path: Path) -> None:
    grep = _tool(_project(tmp_path), "grep")

    answer = grep.invoke({"pattern": "parse", "path": "src/worker/parsing/lines.ts"})

    assert answer.startswith("Error: there is no file or folder 'src/worker/parsing/lines.ts'")
    assert "`src/worker/` holds: dal/, parse.ts" in answer and ".env.local" not in answer
    assert "README.md" not in answer  # the root is not the nearest folder


def test_at_most_ten_names_are_listed_the_likeliest_first_and_the_rest_are_counted(tmp_path: Path) -> None:
    for n in range(30):
        (tmp_path / f"module{n:02}.ts").write_text("x\n", encoding="utf-8")
    (tmp_path / "zz-handlers.ts").write_text("x\n", encoding="utf-8")

    answer = _tool(tmp_path, "read_file").invoke({"path": "zz-handler.ts"})

    names = answer.split("holds: ", 1)[1].split(" (and ")[0].split(", ")
    assert len(names) == 10 and names[0] == "zz-handlers.ts"  # the name it most likely meant, though last by the alphabet
    assert "(and 21 more)" in answer and len(answer) < 400


def test_a_missing_path_in_a_closed_folder_or_outside_the_project_is_refused_as_before(tmp_path: Path) -> None:
    project = _project(tmp_path / "project")
    (tmp_path / "outside.txt").write_text("not the project's\n", encoding="utf-8")
    grep, read = _tool(project, "grep"), _tool(project, "read_file")

    for asked in (".git/nothing", "node_modules/nothing/x.js", ".contexer/runs/none"):
        for answer in (grep.invoke({"pattern": "x", "path": asked}), read.invoke({"path": asked})):
            assert "closed to this tool" in answer and "holds" not in answer, asked
    for asked in ("../nothing.txt", "../../etc"):
        for answer in (grep.invoke({"pattern": "x", "path": asked}), read.invoke({"path": asked})):
            assert "outside the project" in answer and "holds" not in answer and "outside.txt" not in answer, asked


def test_a_link_that_leads_out_of_the_project_is_not_listed(tmp_path: Path) -> None:
    """Its name is inside the project and what it holds is not: listing it would invite a read the tools refuse."""
    project = _project(tmp_path / "project")
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "keys.txt").write_text("not the project's\n", encoding="utf-8")
    try:
        (project / "shared").symlink_to(tmp_path / "private", target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create links")

    answer = _tool(project, "read_file").invoke({"path": "AGENTS.md"})

    assert "README.md" in answer and "shared" not in answer and "keys.txt" not in answer


def test_reading_a_folder_says_that_it_is_one_and_what_it_holds(tmp_path: Path) -> None:
    answer = _tool(_project(tmp_path), "read_file").invoke({"path": "src/worker"})

    assert answer.startswith("Error: 'src/worker' is a folder") and "dal/, parse.ts" in answer


@pytest.mark.parametrize("pattern", ["formatDate|export class", r"route\(", "parse.*nothing", "[A-Z]+Error"])
def test_a_literal_search_for_what_looks_like_a_regular_expression_says_how_it_was_searched(tmp_path: Path, pattern: str) -> None:
    answer = _tool(_project(tmp_path), "grep").invoke({"pattern": pattern})

    assert answer.startswith(f"No match for '{pattern}'.")
    assert "literal text" in answer and "regex" in answer and "true" in answer
    assert len(answer) < 200


def test_the_hint_is_only_for_a_literal_search_with_no_match_and_such_a_pattern(tmp_path: Path) -> None:
    grep = _tool(_project(tmp_path), "grep")
    (tmp_path / "table.md").write_text("| a|b | c |\n", encoding="utf-8")

    assert grep.invoke({"pattern": "nowhere at all"}) == "No match for 'nowhere at all'."  # plain text: nothing to add
    assert grep.invoke({"pattern": "nowhere|at all", "regex": True}) == "No match for 'nowhere|at all'."  # it was a regex
    assert grep.invoke({"pattern": "a|b"}) == "table.md:1: | a|b | c |"  # found as text: nothing to explain


def test_the_tools_say_in_their_descriptions_what_a_caller_gets_by_default(tmp_path: Path) -> None:
    read, grep = project_tools(tmp_path)

    assert "100" in read.description and "400" in read.description
    assert "20" in grep.description and "60" in grep.description
    assert set(grep.args) == {"pattern", "path", "regex", "limit"}
