"""A coding agent that uses git itself during the run, and the hand-over after it (#357).

`git mv` and `git rm` take the old name out of the index at once, and an agent that commits its whole change leaves nothing
to commit. In both the run passed, and git's own error stood where the pull request should have been.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.controller import RunOutcome, RunSettings
from contexer.github.handoff import HandoffError, hand_off, make_patch, plan_handoff
from contexer.graph import GraphController
from contexer.verification.runner import CheckRunner
from tests.test_handoff import GOOD_JS, FakeGitHub, git, repo  # noqa: F401  (repo is a fixture)

pytestmark = pytest.mark.anyio

CONTRACT = ".contexer/contracts/todo-basics.json"
GUIDE = "one\ntwo\nthree\nfour\nfive\n"


class UsesGit(ScriptedAgent):
    """Writes the good app, then does ``act`` in the project, as an agent with a shell can."""

    def __init__(self, act: Callable[[Path], object]) -> None:
        super().__init__([{"app.js": GOOD_JS}])
        self.act = act

    async def run_turn(self, workdir: Path, prompt: str, **kwargs):  # noqa: ANN003, ANN201
        turn = await super().run_turn(workdir, prompt, **kwargs)
        self.act(Path(workdir))
        return turn


def _guide(root: Path) -> None:
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "guide.md").write_bytes(GUIDE.encode())
    git(root, "add", "docs")
    git(root, "commit", "--quiet", "-m", "a guide")
    git(root, "push", "--quiet", "origin", "HEAD:main")


async def _run(project: Path, act: Callable[[Path], object]) -> tuple[RunOutcome, Contract]:
    contract = ContractStore(project).load("todo-basics")
    fast = CheckRunner(action_timeout=1.5, expect_timeout=1.0)
    outcome = await GraphController(project, UsesGit(act), RunSettings(max_repair_rounds=0, review=False), runner=fast).run(contract)
    assert outcome.terminal == "succeeded", outcome.reason
    return outcome, contract


def _pushed(root: Path) -> dict[str, str]:
    """The files of the branch on the remote -> their text."""
    remote = root.parent / "remote.git"
    names = git(remote, "ls-tree", "-r", "--name-only", "contexer/todo-basics").splitlines()
    show = ["git", "-C", str(remote), "show"]
    return {name: subprocess.run([*show, f"contexer/todo-basics:{name}"], capture_output=True, check=True).stdout.decode("utf-8") for name in names}


def _renamed(root: Path) -> None:
    git(root, "mv", "docs/guide.md", "docs/manual.md")


def _deleted(root: Path) -> None:
    git(root, "rm", "--quiet", "docs/guide.md")


def _renamed_and_edited(root: Path) -> None:
    _renamed(root)
    (root / "docs" / "manual.md").write_bytes((GUIDE + "six\n").encode())


def _renamed_in_capitals(root: Path) -> None:
    git(root, "mv", "docs/guide.md", "docs/Guide.md")


def _renamed_and_committed(root: Path) -> None:
    _renamed(root)
    git(root, "commit", "--quiet", "-m", "rename the guide")


WAYS = {
    "git mv": (_renamed, {"docs/manual.md": GUIDE}),
    "git rm": (_deleted, {}),
    "git mv and an edit": (_renamed_and_edited, {"docs/manual.md": GUIDE + "six\n"}),
    "git mv to other capitals": (_renamed_in_capitals, {"docs/Guide.md": GUIDE}),
    "git mv, committed": (_renamed_and_committed, {"docs/manual.md": GUIDE}),
}


@pytest.mark.parametrize("way", WAYS)
async def test_a_file_the_agent_moved_or_removed_with_git_is_handed_over(repo: Path, way: str) -> None:  # noqa: F811
    act, docs = WAYS[way]
    _guide(repo)
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, act)
    patch = make_patch(plan, outcome, contract)
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)
    assert handoff is not None and handoff.pushed and not handoff.draft and [pull["draft"] for pull in github.pulls] == [False]
    there = _pushed(repo)
    assert {name: text for name, text in there.items() if name.startswith("docs/")} == docs
    assert there["app.js"].split() == GOOD_JS.split() and CONTRACT in there and "notes.txt" not in there
    assert patch is not None and b"b/app.js" in patch
    if way != "git mv to other capitals":  # on Windows and macOS that is one file, so a run does not see it as a change
        assert b"deleted file mode" in patch


async def test_so_it_is_in_a_project_below_the_repository(repo: Path) -> None:  # noqa: F811
    """The run names files from the project, and git from the repository."""
    _guide(repo)
    web = repo / "web"
    web.mkdir()
    for path in [path for path in repo.iterdir() if path.name not in (".git", "web")]:
        path.rename(web / path.name)
    git(repo, "add", "-A", "--", ".", ":!web/.contexer/contracts", ":!web/notes.txt")
    git(repo, "commit", "--quiet", "-m", "into a folder")
    git(repo, "push", "--quiet", "origin", "HEAD:main")
    plan = plan_handoff(web)
    outcome, contract = await _run(web, _renamed)
    handoff = hand_off(plan, outcome, contract, client_factory=FakeGitHub().factory)
    assert handoff is not None and handoff.pushed and not handoff.draft
    assert [name for name in _pushed(repo) if "docs/" in name] == ["web/docs/manual.md"]


@pytest.mark.parametrize("contract_is", ["in git before the run", "committed by the agent"])
async def test_an_agent_that_committed_all_of_it_is_handed_over(repo: Path, contract_is: str) -> None:  # noqa: F811
    """Its commit is the change. Nothing is left for one of Contexer's own, and that is no failure."""
    if contract_is == "in git before the run":
        git(repo, "add", ".contexer")
        git(repo, "commit", "--quiet", "-m", "the contract")
        git(repo, "push", "--quiet", "origin", "HEAD:main")
    (repo / "notes.txt").unlink()  # `git add -A` would take it, and it is the person's (#305)
    plan = plan_handoff(repo)

    def act(root: Path) -> None:
        git(root, "add", "-A")
        git(root, "commit", "--quiet", "-m", "feat: the count")

    outcome, contract = await _run(repo, act)
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)
    assert handoff is not None and handoff.pushed and not handoff.draft and len(github.pulls) == 1
    assert "1 commit of its own" in handoff.note
    there = _pushed(repo)
    assert there["app.js"].split() == GOOD_JS.split() and CONTRACT in there
    assert git(repo.parent / "remote.git", "rev-parse", "contexer/todo-basics") == handoff.commit


async def test_a_moved_file_that_may_not_be_pushed_stays_here(repo: Path) -> None:  # noqa: F811
    _guide(repo)
    plan = plan_handoff(repo)

    def act(root: Path) -> None:
        (root / ".github" / "workflows").mkdir(parents=True)
        git(root, "mv", "docs/guide.md", ".github/workflows/guide.yml")

    outcome, contract = await _run(repo, act)
    handoff = hand_off(plan, outcome, contract, client_factory=FakeGitHub().factory)
    assert handoff is not None and not handoff.pushed and ".github/workflows/guide.yml" in handoff.note
    assert git(repo, "ls-remote", "--heads", "origin", "contexer/todo-basics") == ""


async def test_a_run_that_leaves_nothing_to_hand_over_says_so(repo: Path) -> None:  # noqa: F811
    """The one file it changed is as it was again when the hand-over looks, and the contract is in git."""
    git(repo, "add", ".contexer")
    git(repo, "commit", "--quiet", "-m", "the contract")
    git(repo, "push", "--quiet", "origin", "HEAD:main")
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, lambda _root: None)
    git(repo, "checkout", "--quiet", "--", ".")
    with pytest.raises(HandoffError) as stopped:
        hand_off(plan, outcome, contract, client_factory=FakeGitHub().factory)
    assert "nothing to commit" in str(stopped.value) and "staged on branch" not in str(stopped.value)
    assert git(repo, "branch", "--show-current") == "main"
