"""A run that passes on files the pull request leaves out says so, and its pull request is a draft (#227).

Snapshots leave out `node_modules/`, `.env` and `*.db`, so a change there is in no diff and no commit. A
feature patched into `node_modules/<dep>`, a flag set in `.env` or a database pushed by hand can make the
checks pass while the committed change fails on a clean checkout. The run takes a fingerprint (path, size,
time) of those files before and after each coding turn and names what changed.

The coding agent is scripted; the snapshots, git, the app, the browser and the checks are real.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from contexer.agents import ScriptedAgent
from contexer.checkpoint.outside import changed, fingerprint, is_database, outside_line
from contexer.contract import ContractStore
from contexer.controller import RunSettings
from contexer.github.handoff import hand_off, plan_handoff
from contexer.graph import GraphController
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import GOOD_JS
from tests.test_handoff import FakeGitHub, git, repo  # noqa: F401  (the fixture: a checkout pushed to a bare remote)
from tests.test_issue_flow import _post_draft, github  # noqa: F401  (github is a fixture)
from tests.test_issue_handover import Jobs, jobs  # noqa: F401  (jobs is a fixture: the issue workflow's two jobs)

pytestmark = pytest.mark.anyio

PACKAGE = "node_modules/left-pad/index.js"
INSTALLED = "module.exports = (s, n) => String(s).padStart(n);\n"


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")


# -- the fingerprint ------------------------------------------------------------------------------------------


def _touched(root: Path, path: str, text: str) -> None:
    """Write ``text`` and move the file's time on, as a later write would on any clock."""
    _write(root, path, text)
    stat = (root / path).stat()
    os.utime(root / path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


def test_a_change_to_an_installed_package_an_env_file_or_a_database_is_found(tmp_path: Path) -> None:
    _write(tmp_path, PACKAGE, INSTALLED)
    _write(tmp_path, "node_modules/@acme/ui/dist/button.js", "export const Button = 1;\n")
    _write(tmp_path, ".env", "FLAG=off\n")
    _write(tmp_path, "prisma/dev.db", "rows")
    _write(tmp_path, "app.js", "console.log(1);\n")
    before = fingerprint(tmp_path)

    _touched(tmp_path, PACKAGE, INSTALLED.replace("padStart", "padEnd"))
    _touched(tmp_path, "node_modules/@acme/ui/dist/button.js", "export const Button = 2;\n")
    _touched(tmp_path, ".env", "FLAG=on!\n")
    _touched(tmp_path, "prisma/dev.db", "rows and more rows")
    _write(tmp_path, ".env.local", "NEW=1\n")
    _write(tmp_path, "node_modules/is-odd/index.js", "module.exports = () => true;\n")

    assert changed(before, fingerprint(tmp_path)) == [
        ".env",
        ".env.local",
        "node_modules/@acme/ui",
        "node_modules/is-odd",
        "node_modules/left-pad",
        "prisma/dev.db",
    ]


def test_what_the_snapshots_hold_and_a_tool_cache_are_not_part_of_it(tmp_path: Path) -> None:
    _write(tmp_path, PACKAGE, INSTALLED)
    before = fingerprint(tmp_path)

    _touched(tmp_path, "app.js", "console.log(2);\n")  # in the snapshot, so in the diff
    _write(tmp_path, ".env.example", "FLAG=\n")  # a template, in the snapshot
    _write(tmp_path, "node_modules/.vite/deps/chunk.js", "x")  # a dev server's cache
    _write(tmp_path, "node_modules/.package-lock.json", "{}")

    assert changed(before, fingerprint(tmp_path)) == []


def test_the_sentence_names_the_files_and_says_what_it_means() -> None:
    line = outside_line(["node_modules/left-pad", ".env"])
    assert "node_modules/left-pad" in line and ".env" in line and "leaves out" in line
    assert outside_line([]) == ""
    many = outside_line([f"node_modules/p{n}" for n in range(12)])
    assert "and 6 more" in many


def test_a_database_is_told_apart_from_what_no_app_writes_by_itself() -> None:
    assert all(map(is_database, ["dev.db", "prisma/dev.db", "data/app.SQLITE3", "instance/site.sqlite"]))
    # A package may be named like one, and so may an env file: neither is written by the running app.
    assert not any(map(is_database, [".env", "api/.env.local", ".env.db", ".dev.vars", "node_modules/left-pad", "api/node_modules/lite.db"]))


# -- a run ----------------------------------------------------------------------------------------------------


async def _run(root: Path, turns: list[dict[str, str | None]], said: list[str] | None = None):
    contract = ContractStore(root).load("todo-basics")
    fast = CheckRunner(action_timeout=1.5, expect_timeout=1.0)
    told = [] if said is None else said
    settings = RunSettings(max_repair_rounds=0, review=False)
    outcome = await GraphController(root, ScriptedAgent(turns), settings, runner=fast, on_detail=lambda event: told.append(event.message)).run(contract)
    return outcome, contract


async def test_a_run_that_patches_an_installed_package_names_it_and_opens_a_draft(repo: Path) -> None:  # noqa: F811
    _write(repo, PACKAGE, INSTALLED)  # installed before the run, as `npm install` leaves it
    plan = plan_handoff(repo)

    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, PACKAGE: INSTALLED.replace("padStart", "padEnd")}])

    assert outcome.terminal == "succeeded" and outcome.changed_files == ["app.js"]  # the snapshot never saw it
    assert outcome.outside_changes == ["node_modules/left-pad"]
    assert "node_modules/left-pad" in outcome.reason and any("node_modules/left-pad" in c for c in outcome.caveats)
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert "node_modules/left-pad" in report

    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.factory)
    assert handoff is not None and handoff.is_pull_request and handoff.draft
    pull = fake.pulls[0]
    assert pull["draft"] is True
    assert "node_modules/left-pad" in pull["body"] and "Opened as a draft" in pull["body"]
    assert "node_modules/left-pad" in handoff.note


async def test_a_run_with_no_such_change_says_what_it_says_today(repo: Path) -> None:  # noqa: F811
    _write(repo, PACKAGE, INSTALLED)
    _write(repo, ".env", "FLAG=on\n")
    plan = plan_handoff(repo)

    outcome, contract = await _run(repo, [{"app.js": GOOD_JS}])

    assert outcome.terminal == "succeeded" and outcome.outside_changes == [] and outcome.caveats == []
    assert outcome.reason.startswith("Every check proven") and "leaves out" not in outcome.reason
    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.factory)
    assert handoff is not None and not handoff.draft and fake.pulls[0]["draft"] is False
    assert "leaves out" not in fake.pulls[0]["body"] and "leaves out" not in handoff.note


@pytest.mark.parametrize(
    ("turn", "named"),
    [
        pytest.param({"seed.db": "rows and more\n"}, [], id="the one kept in git"),
        pytest.param({"seed.db": None}, [], id="the one kept in git, deleted"),
        pytest.param({"local.db": "rows and more\n"}, ["local.db"], id="the ignored one"),
        pytest.param({"seed.db": "rows and more\n", "local.db": "rows and more\n"}, ["local.db"], id="both"),
    ],
)
async def test_a_database_kept_in_git_is_in_the_commit_and_not_outside_it(repo: Path, turn: dict[str, str | None], named: list[str]) -> None:  # noqa: F811
    """#399: every `*.db` was named by its ending as held by no snapshot, and the pull request became a draft."""
    _write(repo, ".gitignore", "*.db\n!seed.db\n")
    _write(repo, "seed.db", "rows\n")
    _write(repo, "local.db", "rows\n")
    git(repo, "add", ".gitignore", "seed.db")
    git(repo, "commit", "--quiet", "-m", "a database in git")
    git(repo, "push", "--quiet", "origin", "main")
    plan = plan_handoff(repo)

    said: list[str] = []
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, **turn}], said)

    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.outside_changes == named and outcome.changed_files == ["app.js", *(path for path in turn if path == "seed.db")]
    assert "seed.db" not in outcome.reason and "seed.db" not in " ".join(outcome.caveats)
    assert [line for line in said if "held by no snapshot" in line] == [f"Changed in this turn and held by no snapshot, diff or commit: {path}" for path in named]
    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.factory)
    assert handoff is not None and handoff.is_pull_request and handoff.draft is bool(named)


async def test_an_install_in_a_turn_that_changed_the_dependencies_is_not_held_against_it(repo: Path) -> None:  # noqa: F811
    _write(repo, PACKAGE, INSTALLED)
    manifest = '{"name": "todo", "private": true, "dependencies": {"left-pad": "^1.3.0"}}\n'

    outcome, _contract = await _run(repo, [{"app.js": GOOD_JS, "package.json": manifest, PACKAGE: INSTALLED + "// 1.3.0\n"}])

    # `npm install` after a change to package.json rewrites node_modules; a clean install does the same.
    assert outcome.terminal == "succeeded" and outcome.outside_changes == []


def test_the_issue_workflow_opens_a_draft_that_names_it_too(jobs: Jobs) -> None:  # noqa: F811
    # The two-job workflow with the default token starts no other workflow on its pull request: no gate replays it.
    _write(jobs.first, PACKAGE, INSTALLED)
    jobs.turns.write_text(json.dumps([{"app.js": GOOD_JS, PACKAGE: INSTALLED.replace("padStart", "padEnd")}]), encoding="utf-8")
    _post_draft(jobs.fake)
    jobs.says("/contexer approve")

    assert jobs.build().exit_code == 0
    assert jobs.publish().exit_code == 0

    pull = jobs.fake.pulls[0]
    assert pull["draft"] and "node_modules/left-pad" in pull["body"]
