"""A coding turn changed the file the reset command loads before every check, and the run says so (#354).

Seen live twice: checks named rows the seed did not have, the coding agent wrote them into `tests/contexer/seed.sql`, and the checks
passed. That can be right. It can also be the answer written into the test, so a person has to hear of it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from contexer.appserver.reset import data_files
from tests.test_server_trouble import _app, _run

RESET = "reset = 'echo data/seed.sql'\n"


def test_only_data_is_named_and_not_the_programs_the_command_runs(tmp_path: Path) -> None:
    for name in ("seed.sql", "app.py", "seed.py", "rows.csv", ".env", "wrangler.toml", "package.json", "fixtures.json"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    command = "python app.py --with rows.csv --env .env -c wrangler.toml package.json"
    assert data_files(tmp_path, command, {"empty": "python seed.py", "full": "load < seed.sql fixtures.json other.sql"}) == [
        "fixtures.json", "rows.csv", "seed.py", "seed.sql",
    ]  # fmt: skip
    assert data_files(tmp_path, None, {}) == []


@pytest.mark.anyio
async def test_a_run_says_that_the_data_the_checks_start_from_was_changed(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path, RESET)
    (project / "data").mkdir()
    (project / "data" / "seed.sql").write_text("select 1;\n", encoding="utf-8")
    ran = await _run(project, contracts, {}, turns=[{"data/seed.sql": "insert into loans values (1);\n", "a.txt": "x"}])
    assert ran.outcome.terminal == "succeeded", ran.outcome.reason
    [said] = [line for line in ran.outcome.caveats if "data/seed.sql" in line]
    assert "[app] reset" in said and said in ran.outcome.reason


@pytest.mark.anyio
async def test_a_run_that_left_it_alone_says_nothing_of_it(tmp_path: Path) -> None:
    project, contracts = _app(tmp_path, RESET)
    (project / "data").mkdir()
    (project / "data" / "seed.sql").write_text("select 1;\n", encoding="utf-8")
    ran = await _run(project, contracts, {}, turns=[{"a.txt": "x"}])
    assert not [line for line in ran.outcome.caveats if "seed.sql" in line]
