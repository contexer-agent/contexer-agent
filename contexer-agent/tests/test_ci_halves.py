"""CI runs the suite on Linux in three parts and on Windows in two, side by side. Together the parts of a system are the
whole suite, and each test is in one.

One job took 40 to 44 minutes on 2026-12-25 and was cancelled at its limit of 45 with every test passed, and so was one
of two halves three days later (#561). On Windows the whole suite was cancelled the same way twice on 2026-12-28. The danger of a split is a test that is in no part: the run is green and nobody
sees that it never ran.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.conftest import part_of

HERE = Path(__file__).resolve()
CI = HERE.parents[2] / ".github" / "workflows" / "ci.yml"


@pytest.mark.parametrize("total", [1, 2, 3])
@pytest.mark.parametrize("count", [0, 1, 2, 7])
def test_the_parts_together_are_every_test_once(count: int, total: int) -> None:
    tests = list(range(count))
    parts = [part_of(tests, f"{number}/{total}") for number in range(1, total + 1)]

    assert sorted(test for mine, _others in parts for test in mine) == tests
    assert all(sorted([*mine, *others]) == tests for mine, others in parts)
    assert all(abs(len(mine) - count / total) < 1 for mine, _others in parts)


@pytest.mark.parametrize("part", ["", "2", "0/2", "3/2", "-1/2", "1/0", "a/b", "1/2/3", "1 / 2"])
def test_a_part_that_is_none_is_refused_and_runs_nothing(part: str) -> None:
    with pytest.raises(pytest.UsageError, match="--part"):
        part_of([1, 2, 3], part)


@pytest.mark.parametrize("system", ["ubuntu", "windows"])
def test_pytest_collects_each_test_in_one_part(system: str) -> None:
    def collected(*part: str) -> list[str]:
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", f"tests/{HERE.name}", *part]
        listed = subprocess.run(command, cwd=HERE.parents[1], capture_output=True, text=True, encoding="utf-8", timeout=120, check=True)
        return [line for line in listed.stdout.splitlines() if "::" in line]

    whole, *parts = collected(), *(collected("--part", part) for part in _parts(system))
    assert all(parts) and sorted(test for part in parts for test in part) == sorted(whole)


def _test_job() -> dict[str, Any]:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]["test"]


def _parts(system: str) -> list[str | None]:
    """What the machines of ``system`` run, in their order; None is the whole suite."""
    return [machine.get("part") for machine in _test_job()["strategy"]["matrix"]["include"] if machine["os"].startswith(system)]


def test_ci_runs_every_part_on_linux_and_windows_and_the_whole_suite_on_macos() -> None:
    job = _test_job()
    machines = job["strategy"]["matrix"]["include"]

    assert _parts("ubuntu") == ["1/3", "2/3", "3/3"]
    assert _parts("windows") == ["1/2", "2/2"]
    assert _parts("macos") == [None]
    assert machines[0]["name"] == "Tests"  # who waits for the tests waits for that name
    assert len({machine["name"] for machine in machines}) == len(machines)
    assert job["strategy"]["fail-fast"] is False  # one part that fails does not end the others


def test_ci_hands_the_part_to_pytest_and_lints_and_types_on_each_system() -> None:
    steps = {step["name"]: step for step in _test_job()["steps"] if "name" in step}
    assert "${{ matrix.part && format('--part {0}', matrix.part) || '' }}" in re.sub(r"\s+", " ", steps["Tests"]["run"])
    # Once for each system: the first part and the machines that run no part.
    for name in ("Lint", "Type check"):
        assert steps[name]["if"] == "!matrix.part || startsWith(matrix.part, '1/')"
