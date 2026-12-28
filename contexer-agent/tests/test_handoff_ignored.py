"""What git ignored when a run began is in no pull request and in no patch, whatever the ignore files say later.

Real runs with a scripted coding agent that also uses git, in a checkout with a local bare remote, then the real
hand-over with a fake GitHub API. No test here says what the run recorded: that comes from the run.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.contract.runrecord import read_record
from contexer.controller import RunOutcome, RunSettings
from contexer.github.handoff import Handoff, hand_off, make_patch, own_work, plan_handoff
from contexer.graph import GraphController
from tests.loop_helpers import COUNT_BUG_JS, GOOD_JS, copy_todo, fast_runner
from tests.test_issue_flow import FakeGitHub, _post_draft, git, github  # noqa: F401  (github is a fixture)
from tests.test_issue_handover import Jobs, jobs  # noqa: F401  (jobs is a fixture)

pytestmark = pytest.mark.anyio

PRIVATE = "what the person keeps\n"
RULES = "uploads/\n*.csv\n*.db\n.env\n"
Act = Callable[[Path], object]


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")


def _repository(root: Path, remote: Path) -> None:
    git(remote.parent, "init", "--quiet", "--bare", "-b", "main", str(remote))
    git(root, "init", "--quiet", "-b", "main")
    for setting in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(root, "config", *setting)
    git(root, "add", "-A", "--", ".", ":(exclude,glob)**/.contexer/contracts/**")
    git(root, "commit", "--quiet", "-m", "the app")
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "--quiet", "-u", "origin", "HEAD:main")


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The todo app with its count bug, on main and pushed, beside files of the person's that git ignores."""
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/todo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    root = copy_todo(tmp_path)
    _write(root, {".gitignore": RULES, "app.js": COUNT_BUG_JS})
    _repository(root, tmp_path / "remote.git")
    (root / ".git" / "info" / "exclude").write_text("private/\n", encoding="utf-8")
    _write(root, {"uploads/a.txt": PRIVATE, "seed.csv": PRIVATE, "private/p.txt": PRIVATE})
    with sqlite3.connect(root / "local.db") as database:
        database.execute("create table customers (name)")
    database.close()
    return root


class Acts(ScriptedAgent):
    """A scripted agent that does something of its own in the checkout before the files of each turn, or after them."""

    def __init__(self, turns: list[dict[str, str | None]], acts: list[Act], stuck: int = 0) -> None:
        super().__init__(turns)
        self.acts, self.stuck, self.started = acts, stuck, asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        n = len(self.prompts) + 1
        if n == self.stuck:
            self.started.set()
            await asyncio.sleep(3600)
        turn = await super().run_turn(workdir, prompt, **kwargs)
        if n <= len(self.acts):
            self.acts[n - 1](Path(workdir))
        return turn


def _controller(root: Path, agent: ScriptedAgent, rounds: int = 0) -> GraphController:
    return GraphController(root, agent, RunSettings(max_repair_rounds=rounds, review=False), runner=fast_runner())


async def _run(root: Path, act: Act) -> tuple[RunOutcome, Contract]:
    outcome = await _controller(root, Acts([{"app.js": GOOD_JS}], [act])).run(ContractStore(root).load("todo-basics"))
    assert outcome.terminal == "succeeded"
    return outcome, ContractStore(root).load("todo-basics")


def _hand_over(plan: Any, outcome: RunOutcome, contract: Contract) -> tuple[Handoff, FakeGitHub]:
    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.client)
    assert handoff is not None
    return handoff, fake


def _ever_on_the_remote(root: Path) -> set[str]:
    """Every path of every commit there, also one that a later commit deleted."""
    remote = git(root, "remote", "get-url", "origin")
    return set(git(Path(remote), "-c", "core.quotePath=false", "log", "--all", "-m", "--name-only", "--format=").splitlines()) - {""}


def _add_all(root: Path) -> None:
    git(root, "add", "-A", "--", ".", ":(exclude,glob)**/.contexer/**")


def _with_rules(text: str) -> Act:
    def act(root: Path) -> None:
        _write(root, {".gitignore": text})
        _add_all(root)

    return act


def _exclude_emptied(root: Path) -> None:
    (root / ".git" / "info" / "exclude").write_text("", encoding="utf-8")
    _add_all(root)


# The table of the hand-over: what the agent does, and which of the person's files git would take then.
WAYS: dict[str, tuple[Act, list[str]]] = {
    "a line with !": (_with_rules(RULES + "!uploads/\n!*.csv\n"), ["seed.csv", "uploads/a.txt"]),
    "the rules deleted": (_with_rules(".env\n"), ["local.db", "seed.csv", "uploads/a.txt"]),
    "git add -f": (lambda root: git(root, "add", "-f", "uploads/a.txt", "seed.csv"), ["seed.csv", "uploads/a.txt"]),
    "!*.db": (_with_rules(RULES + "!*.db\n"), ["local.db"]),
    "info/exclude emptied": (_exclude_emptied, ["private/p.txt"]),
}


@pytest.mark.parametrize("committed", [False, True], ids=["staged", "committed"])
@pytest.mark.parametrize("way", WAYS)
async def test_what_git_ignored_before_the_run_is_in_no_pull_request_and_no_patch(checkout: Path, way: str, committed: bool) -> None:
    act, files = WAYS[way]

    def turn(root: Path) -> None:
        act(root)
        assert set(files) <= set(git(root, "diff", "--cached", "--name-only").splitlines())  # git did take them
        if committed:
            git(root, "commit", "--quiet", "-m", "all of it")

    plan, before = plan_handoff(checkout), {name: (checkout / name).read_bytes() for name in files}
    outcome, contract = await _run(checkout, turn)

    patch = make_patch(plan, outcome, contract)
    handoff, fake = _hand_over(plan, outcome, contract)
    in_patch = sorted(name for name in files if f"b/{name}".encode() in (patch or b""))
    assert (sorted(_ever_on_the_remote(checkout) & set(files)), in_patch) == ([], [])
    # The patch is made of the run's changed files and its commits: a file that was only staged is not in question there,
    # and none of them is one of the changed files, whatever the rules say by now.
    assert patch and b"b/app.js" in patch and PRIVATE.encode() not in patch
    assert plan.withheld == (files if committed else []) and not set(outcome.changed_files) & set(files)
    assert handoff.draft and all(name in handoff.note for name in files) and "ignored" in handoff.note
    assert {name: (checkout / name).read_bytes() for name in files} == before
    if committed:
        its_own = git(checkout, "rev-parse", "HEAD~1")
        assert not handoff.pushed and fake.pulls == [] and its_own[:8] in handoff.note and "Nothing left this computer" in handoff.note
    else:
        assert handoff.pushed and fake.pulls[0]["draft"] and "app.js" in _ever_on_the_remote(checkout)
        assert not set(git(checkout, "ls-tree", "-r", "--name-only", "HEAD").splitlines()) & set(files)


# -- what still goes, and what else does not --------------------------------------------------------


async def test_what_git_has_and_what_the_run_makes_still_goes(tmp_path: Path, checkout: Path) -> None:
    """``data/`` only holds ignored files, so git names the folder as well as the files: a new file in it is the run's."""
    _write(checkout, {"uploads/kept.txt": "in git\n", "data/old.csv": PRIVATE})
    git(checkout, "add", "-f", "uploads/kept.txt")
    git(checkout, "commit", "--quiet", "-m", "one upload is kept")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    plan = plan_handoff(checkout)

    def act(root: Path) -> None:
        _write(root, {"uploads/kept.txt": "changed\n", "data/new.csv": "the run's\n", "data/new.txt": "the run's\n"})
        git(root, "add", "-f", "uploads/kept.txt", "data/new.csv", "data/new.txt")

    outcome, contract = await _run(checkout, act)
    handoff, fake = _hand_over(plan, outcome, contract)
    assert handoff.pushed and not handoff.draft and not fake.pulls[0]["draft"] and "ignored" not in handoff.note
    assert {"uploads/kept.txt", "data/new.csv", "data/new.txt"} <= _ever_on_the_remote(checkout)
    assert git(tmp_path / "remote.git", "show", f"{handoff.branch}:uploads/kept.txt") == "changed"


async def test_odd_names_new_files_and_files_beside_the_project_stay_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project is a folder of the repository, and the agent's `git add` can take what is beside it."""
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/todo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    root = tmp_path / "work"
    root.mkdir()
    app = copy_todo(root, "app")
    _write(root, {".gitignore": "*.csv\n*.sql\nuploads/\n.env\n", "app/app.js": COUNT_BUG_JS})
    _repository(root, tmp_path / "remote.git")
    _write(root, {"dump.sql": PRIVATE, "app/a b[1].csv": PRIVATE, "app/ünï.csv": PRIVATE, "app/uploads/a.txt": PRIVATE})
    plan = plan_handoff(app)

    def act(_project: Path) -> None:
        _write(root, {".gitignore": ".env\n", "app/uploads/in/new.txt": "came in during the run\n"})
        _add_all(root)
        if sys.platform in ("win32", "darwin"):  # the same file by another spelling
            git(root, "add", "-f", "app/UPLOADS/a.txt")

    outcome, contract = await _run(app, act)
    handoff, fake = _hand_over(plan, outcome, contract)
    gone = {name.lower() for name in _ever_on_the_remote(root)}
    assert "app/app.js" in gone and not [name for name in gone if name.endswith((".csv", ".sql")) or "uploads" in name]
    assert handoff.pushed and fake.pulls[0]["draft"] and "dump.sql" in handoff.note and "a b[1].csv" in handoff.note


async def test_a_hook_that_stages_everything_does_not_bring_them_in(checkout: Path) -> None:
    """The person's own pre-commit hook, as formatters are set up: it runs after Contexer looked at what is staged."""
    hook = checkout / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ngit add -A -- . ':!.contexer'\n", encoding="utf-8", newline="\n")
    os.chmod(hook, 0o755)
    plan = plan_handoff(checkout)
    outcome, contract = await _run(checkout, lambda root: _write(root, {".gitignore": ".env\n"}))
    handoff, fake = _hand_over(plan, outcome, contract)
    assert not _ever_on_the_remote(checkout) & {"seed.csv", "uploads/a.txt", "local.db"}
    assert not handoff.pushed and fake.pulls == [] and "seed.csv" in handoff.note


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has junctions")
@pytest.mark.parametrize("staged", ["nothing", "all", "committed"])
async def test_what_is_behind_a_link_the_run_made_is_not_the_projects(tmp_path: Path, checkout: Path, staged: str) -> None:
    """git reads a junction as a folder of the repository, wherever it leads: here to files of the same names, and one more."""
    import _winapi

    outside, links = tmp_path / "elsewhere", [checkout / "config", checkout / "shared"]
    _write(checkout, {"config/names.txt": "names\n"})
    git(checkout, "add", "config")
    git(checkout, "commit", "--quiet", "-m", "names")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    _write(outside, {"names.txt": PRIVATE, "more.txt": PRIVATE})
    plan = plan_handoff(checkout)

    def act(root: Path) -> None:
        os.rename(root / "config", tmp_path / "moved")
        for link in links:
            _winapi.CreateJunction(str(outside), str(link))
        if staged != "nothing":
            _add_all(root)
        if staged == "committed":
            git(root, "commit", "--quiet", "-m", "all of it")

    try:
        outcome, contract = await _run(checkout, act)
        patch = make_patch(plan, outcome, contract)
        handoff, fake = _hand_over(plan, outcome, contract)
    finally:
        for link in links:
            os.rmdir(link)
    remote = Path(git(checkout, "remote", "get-url", "origin"))
    assert patch and b"b/app.js" in patch and PRIVATE.encode() not in patch and b"names.txt" not in patch
    assert PRIVATE.strip() not in git(remote, "log", "--all", "-p") and not {"config/more.txt", "shared/more.txt"} & _ever_on_the_remote(checkout)
    assert handoff.draft and "config" in outcome.outside_changes and "shared" in outcome.outside_changes
    if staged == "committed":
        assert not handoff.pushed and "shared/more.txt" in handoff.note and "Nothing left this computer" in handoff.note
    else:
        assert handoff.pushed and fake.pulls[0]["draft"] and "shared" in fake.pulls[0]["body"]
        assert git(remote, "show", f"{handoff.branch}:config/names.txt") == "names"
    assert {path.name: path.read_text(encoding="utf-8") for path in outside.iterdir()} == {"names.txt": PRIVATE, "more.txt": PRIVATE}


# -- a run that was stopped and goes on ----------------------------------------------------------------


async def _stopped(root: Path, act: Act) -> str:
    """A run whose first turn does ``act`` and leaves the bug, stopped in the second. No pull request was asked for."""
    agent = Acts([{"app.js": COUNT_BUG_JS + "// tried\n"}], [act], stuck=2)
    controller = _controller(root, agent, rounds=2)
    task = asyncio.create_task(controller.run(ContractStore(root).load("todo-basics")))
    started = asyncio.create_task(agent.started.wait())
    await asyncio.wait({task, started}, timeout=90, return_when=asyncio.FIRST_COMPLETED)
    if not started.done():  # with no browser the run ends in the first turn's replay: four times 90 s, on the slowest machines of CI
        started.cancel()
        await asyncio.wait_for(task, 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert controller.last_outcome is not None
    return controller.last_outcome.run_id


async def _resumed(root: Path, run_id: str, act: Act) -> tuple[Any, RunOutcome, Contract]:
    plan = plan_handoff(root, resumed=run_id)
    outcome = await _controller(root, Acts([{"app.js": GOOD_JS}], [act]), rounds=2).resume(run_id)
    assert outcome.terminal == "succeeded"
    return plan, outcome, ContractStore(root).load("todo-basics")


async def test_a_commit_from_before_the_run_was_stopped_is_read_too(checkout: Path) -> None:
    start = git(checkout, "rev-parse", "HEAD")

    def commits(root: Path) -> None:
        _with_rules(".env\n")(root)
        git(root, "commit", "--quiet", "-am", "all of it")

    run_id = await _stopped(checkout, commits)
    its_own = git(checkout, "rev-parse", "HEAD")
    plan, outcome, contract = await _resumed(checkout, run_id, lambda _root: None)
    handoff, fake = _hand_over(plan, outcome, contract)
    assert not _ever_on_the_remote(checkout) & {"seed.csv", "uploads/a.txt", "local.db"}
    assert not handoff.pushed and fake.pulls == [] and "seed.csv" in handoff.note and its_own[:8] in handoff.note
    assert plan.start == start and "since the run began" in handoff.note  # by the agent, or by the person while it was stopped


async def test_a_resumed_run_goes_by_what_was_ignored_when_it_first_began(checkout: Path) -> None:
    def commits(root: Path) -> None:
        _write(root, {".gitignore": RULES + "!*.csv\n"})
        git(root, "commit", "--quiet", "-am", "a rule and a try")

    run_id = await _stopped(checkout, commits)
    plan, outcome, contract = await _resumed(checkout, run_id, _add_all)
    asked = own_work(plan, outcome)
    handoff, fake = _hand_over(plan, outcome, contract)
    assert "seed.csv" not in _ever_on_the_remote(checkout) and "app.js" in _ever_on_the_remote(checkout)
    assert handoff.pushed and fake.pulls[0]["draft"] and "seed.csv" in handoff.note
    assert asked == []  # nobody is asked whether it may be published


async def test_a_resumed_run_knows_what_was_not_in_git_when_it_first_began(checkout: Path) -> None:
    _write(checkout, {"letter.txt": PRIVATE})

    def commits(root: Path) -> None:
        git(root, "add", "-A")
        git(root, "commit", "--quiet", "-m", "all of it")

    run_id = await _stopped(checkout, commits)
    handoff, fake = _hand_over(*await _resumed(checkout, run_id, lambda _root: None))
    assert "letter.txt" not in _ever_on_the_remote(checkout) and not handoff.pushed and fake.pulls == []
    assert "Not pushed: letter.txt was in the project before the run" in handoff.note


async def test_a_commit_of_the_persons_that_was_written_anew_is_read_too(checkout: Path) -> None:
    """The commit the run began on is in no history then: what the new one holds was not there before the run."""

    def amends(root: Path) -> None:
        _with_rules(".env\n")(root)
        git(root, "commit", "--quiet", "-a", "--amend", "--no-edit")

    run_id = await _stopped(checkout, amends)
    record = read_record(checkout, run_id)
    plan, outcome, contract = await _resumed(checkout, run_id, lambda _root: None)
    handoff, fake = _hand_over(plan, outcome, contract)
    assert not _ever_on_the_remote(checkout) & {"seed.csv", "uploads/a.txt", "local.db"}
    assert not handoff.pushed and fake.pulls == [] and "seed.csv" in handoff.note
    assert record is not None and {"seed.csv", "uploads/", "local.db", "private/"} <= set(record.ignored)


def test_the_command_says_which_run_it_goes_on_with(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from contexer.cli import app, run_cli
    from contexer.github.handoff import HandoffError

    asked: list[Any] = []

    def plan(project: Path, **kwargs: Any) -> Any:
        asked.append(kwargs)
        raise HandoffError("asked")

    monkeypatch.setattr(run_cli, "plan_handoff", plan)
    CliRunner().invoke(app, ["run", "--resume", "20261225-101010-aaaa", "--pr", "--dir", str(checkout)])
    assert asked == [{"resumed": "20261225-101010-aaaa"}]


# -- one job builds, another publishes ---------------------------------------------------------------


def test_the_job_that_publishes_opens_a_draft_and_names_them(jobs: Jobs, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    run_turn = ScriptedAgent.run_turn

    async def and_commits(self: ScriptedAgent, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        turn = await run_turn(self, workdir, prompt, **kwargs)
        _add_all(Path(workdir))
        git(Path(workdir), "commit", "--quiet", "-m", "all of it")
        return turn

    monkeypatch.setattr(ScriptedAgent, "run_turn", and_commits)
    (jobs.first / ".git" / "info" / "exclude").write_text("*.csv\n", encoding="utf-8")
    _write(jobs.first, {"seed.csv": PRIVATE, **{f"z/{n}.csv": "x\n" for n in range(1100)}})
    jobs.turns.write_text(json.dumps([{"app.js": GOOD_JS, ".gitignore": "!*.csv\n"}]), encoding="utf-8")
    _post_draft(jobs.fake)
    jobs.says("/contexer approve")
    built = jobs.build()
    assert built.exit_code == 0, built.output
    assert len(jobs.handover().withheld) == 1000  # what one job hands to the other has a size limit
    published = jobs.publish()
    assert published.exit_code == 0, published.output
    assert "seed.csv" not in _ever_on_the_remote(jobs.first) and "app.js" in _ever_on_the_remote(jobs.first)
    assert jobs.fake.pulls[0]["draft"] and "seed.csv" in jobs.fake.comments[-1]["body"]
