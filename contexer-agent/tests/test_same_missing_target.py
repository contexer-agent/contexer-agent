"""Checks that all miss the same target are not each replayed a second time (#261).

Seen on a real project: after two attempts that built no UI, 13 checks were replayed one at a time, each new
one failing at the same missing element, and each failure replayed once more to rule out flakiness: 9 and 10
minutes. A target two checks did not find, each in its own browser context, is not there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.verification.checks import Check, CheckResult
from contexer.verification.models import verdict_of
from contexer.verification.runner import CheckRunner, ReplayProgress, same_missing_target
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Ledger</title><link rel="icon" href="data:,"></head>
<body><h1>Ledger</h1><button>Add</button><p id="count">2 left</p>{more}</body></html>
"""


def check(*steps: dict, expect: dict | None = None) -> Check:
    return Check.model_validate({"steps": list(steps), "expect": [expect or {"kind": "no_errors"}]})


def click(name: str) -> dict:
    return {"action": "click", "target": {"role": "button", "name": name}}


class Counting(CheckRunner):
    """A runner that says how many times each check was run in a browser."""

    def __init__(self) -> None:
        super().__init__(action_timeout=2.0, expect_timeout=0.3)
        self.runs: list[str] = []

    async def _run_one(self, browser: Any, url: str, criterion_id: str, *args: Any, **kwargs: Any) -> CheckResult:
        self.runs.append(criterion_id)
        return await super()._run_one(browser, url, criterion_id, *args, **kwargs)


@pytest.fixture
def site(tmp_path: Path) -> Path:
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text(PAGE.format(more=""), encoding="utf-8")
    return folder


@pytest.fixture
def app_url(site: Path):
    with StaticAppServer(site) as server:
        yield server.url


async def test_checks_that_all_fail_on_one_missing_element_are_replayed_once_each(app_url: str) -> None:
    runner = Counting()
    checks = [
        ("edit-opens", check(click("Edit"))),
        ("edit-saves", check(click("Edit"), click("Save"))),
        ("edit-shown", check(expect={"kind": "visible", "target": {"role": "button", "name": "Edit"}})),
        ("add-works", check(click("Add"))),
    ]
    heard: list[ReplayProgress] = []
    results = await runner.run(app_url, checks, on_progress=heard.append)
    assert [r.passed for r in results] == [False, False, False, True]
    assert runner.runs == ["edit-opens", "edit-saves", "edit-shown", "add-works"]  # one replay per check, not two
    assert {r.missing_target for r in results[:3]} == {'button "Edit"'} and not any(r.flaky for r in results)
    # Whoever watches hears of each check once, and its verdict only when it is final.
    done = [p for p in heard if p.kind == "check-done"]
    assert sorted(p.criterion_id for p in done) == sorted(cid for cid, _ in checks)
    assert {p.criterion_id: p.passed for p in done} == {"edit-opens": False, "edit-saves": False, "edit-shown": False, "add-works": True}
    # How each ended, by the one rule a report uses: a step that found nothing to click refutes nothing.
    told = {p.criterion_id: p.verdict for p in done}
    assert told == {r.criterion_id: verdict_of(r.passed, r) for r in results}
    assert told["edit-opens"] == "unverified" and told["add-works"] == "verified"


async def test_one_check_that_misses_its_target_is_still_replayed(app_url: str) -> None:
    runner = Counting()
    [result] = await runner.run(app_url, [("edit-opens", check(click("Edit")))])
    assert not result.passed and runner.runs == ["edit-opens", "edit-opens"]  # one sighting is not enough to call it absent


async def test_checks_that_miss_different_targets_are_each_replayed(app_url: str) -> None:
    runner = Counting()
    results = await runner.run(app_url, [("edit", check(click("Edit"))), ("delete", check(click("Delete")))])
    assert not any(r.passed for r in results)
    assert sorted(runner.runs) == ["delete", "delete", "edit", "edit"]


async def test_a_check_that_fails_another_way_means_every_failure_is_replayed(app_url: str) -> None:
    runner = Counting()
    wrong_count = check(expect={"kind": "text", "target": {"css": "#count"}, "equals": "1 left"})
    results = await runner.run(app_url, [("edit-a", check(click("Edit"))), ("count", wrong_count), ("edit-b", check(click("Edit")))])
    assert not any(r.passed for r in results)
    assert sorted(runner.runs) == ["count", "count", "edit-a", "edit-a", "edit-b", "edit-b"]


async def test_a_target_that_shows_up_on_the_second_replay_still_makes_the_check_flaky(app_url: str, site: Path) -> None:
    """The replay that was put off is the same replay: from the data put back, and a pass there is a flaky pass."""
    runner = Counting()
    resets = 0

    async def put_back(*_: Any) -> None:
        nonlocal resets
        resets += 1
        if resets > 2:  # once each check had its first run, the page gets the two buttons
            (site / "index.html").write_text(PAGE.format(more="<button>Edit</button><button>Delete</button>"), encoding="utf-8")

    heard: list[ReplayProgress] = []
    results = await runner.run(
        app_url, [("edit", check(click("Edit"))), ("delete", check(click("Delete")))], before_each=put_back, on_progress=heard.append
    )
    assert [r.criterion_id for r in results] == ["edit", "delete"]  # in the order they were given
    assert all(r.passed and r.flaky and "Could not perform" in r.first_failure for r in results)
    assert [(p.criterion_id, p.passed, p.flaky) for p in heard if p.kind == "check-done"] == [("edit", True, True), ("delete", True, True)]


def test_a_target_another_check_found_is_not_called_absent() -> None:
    """Two checks missed "Edit" and a third clicked it: the page has it some of the time, so each failure is replayed."""
    checks = [("a", check(click("Edit"))), ("b", check(click("Edit"))), ("c", check(click("Edit")))]
    missed = [CheckResult(criterion_id=cid, passed=False, blocked=True, missing_target='button "Edit"') for cid in ("a", "b")]
    assert same_missing_target(checks[:2], missed) == 'button "Edit"'
    assert same_missing_target(checks, [*missed, CheckResult(criterion_id="c", passed=True)]) == ""
    assert same_missing_target(checks[:1], missed[:1]) == ""  # a single failure
