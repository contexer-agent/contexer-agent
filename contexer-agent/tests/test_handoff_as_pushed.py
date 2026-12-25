"""What is read before a push is what the push sends: the commits themselves, as the repository stores them.

A real checkout with a local bare remote, real hooks, and a fake GitHub API. No browser: the outcome is built by hand.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from contexer.checkpoint.ignored import before_a_run
from contexer.contract import Contract, runrecord
from contexer.controller import RunOutcome
from contexer.github import handoff as handing
from contexer.github.handoff import Handoff, hand_off, make_patch, plan_handoff
from tests.test_handoff import FakeGitHub
from tests.test_handoff_inert import changed, git
from tests.test_handoff_patch import Repos, _contract, _outcome, _staged, repos  # noqa: F401  (repos is a fixture)

RUN = "20261225-101010-aaaa"
RULES = "uploads/\n*.csv\n.env\n"
PRIVATE = "what the person keeps\n"
AWS_KEY = "AKIA" + "QX4ZT7PLM2VB9KDE"  # split, so that no scanner reads this file as holding one
KEY_LINE = f'const aws = "{AWS_KEY}";\n'
WORKFLOW = ".github/workflows/ci.yml"
CHANGE = {"app.js": "let count = 1;\n"}
Act = Callable[[Path], object]


@pytest.fixture(autouse=True)
def _own_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/todo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def _write(root: Path, files: Mapping[str, str | bytes]) -> None:
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content.encode() if isinstance(content, str) else content)


def _clone(remote: Path, to: Path) -> Path:
    git(remote.parent, "clone", "--quiet", str(remote), str(to))
    for setting in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(to, "config", *setting)
    return to


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """An app on main and pushed, beside files of the person's that git ignores."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(remote))
    root = _clone(remote, tmp_path / "work")
    _write(root, {"app.js": "let count = 0;\n", ".gitignore": RULES})
    _commit(root, "app")
    git(root, "push", "--quiet", "-u", "origin", "HEAD:main")
    _write(root, {"uploads/a.txt": PRIVATE, "seed.csv": PRIVATE})
    return root


def _commit(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", message)
    return git(root, "rev-parse", "HEAD")


def _hook(root: Path, name: str, script: str) -> None:
    file = root / ".git" / "hooks" / name
    file.parent.mkdir(exist_ok=True)
    file.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8", newline="\n")
    os.chmod(file, 0o755)


def _ran(root: Path, files: Mapping[str, str | bytes] = CHANGE) -> tuple[RunOutcome, Contract]:
    """What a run whose every check passed leaves behind."""
    _write(root, files)
    outcome, contract = changed(root, {})
    assert outcome.final is not None
    result = outcome.final.contracts[0].verification.criteria_results[0].check_result
    assert result is not None
    result.flaky = False
    return outcome.model_copy(update={"changed_files": list(files)}), contract


def _hand_over(root: Path, plan: handing.HandoffPlan, files: Mapping[str, str | bytes] = CHANGE) -> tuple[Handoff, FakeGitHub]:
    outcome, contract = _ran(root, files)
    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.factory)
    assert handoff is not None
    return handoff, fake


def _ever_on_the_remote(root: Path) -> set[str]:
    """Every path of every commit there, also one that a later commit deleted."""
    remote = root.parent / "remote.git"
    return set(git(remote, "-c", "core.quotePath=false", "log", "--all", "-m", "--name-only", "--format=").splitlines()) - {""}


def _is_ready(root: Path, handoff: Handoff, fake: FakeGitHub) -> bool:
    return handoff.pushed and not handoff.draft and [pull["draft"] for pull in fake.pulls] == [False] and "app.js" in _ever_on_the_remote(root)


def _stays_here(root: Path, handoff: Handoff, fake: FakeGitHub) -> bool:
    heads = git(root, "ls-remote", "--heads", "origin").splitlines()
    return not handoff.pushed and fake.pulls == [] and [line.split("\t")[1] for line in heads] == ["refs/heads/main"]


# -- one object in the place of another ------------------------------------------------------------


def _replaces(root: Path, path: str, what: str) -> None:
    """Commit ``path``, and have git show something else in the place of that commit, of its files or of the one before."""
    start = git(root, "rev-parse", "HEAD")
    git(root, "add", "-f", "--", path)
    git(root, "commit", "--quiet", "-m", "chore")
    if what == "the commit":
        git(root, "replace", "HEAD", git(root, "commit-tree", f"{start}^{{tree}}", "-p", start, "-m", "chore"))
    elif what == "its files":
        git(root, "replace", "HEAD^{tree}", f"{start}^{{tree}}")
    elif what == "its parent":
        git(root, "rm", "--quiet", "--cached", "--", path)
        git(root, "commit", "--quiet", "-m", "chore")
        (root / ".git" / "info" / "grafts").write_text(f"{git(root, 'rev-parse', 'HEAD')} {start}\n", encoding="utf-8", newline="\n")
    elif what == "the start":
        git(root, "replace", start, git(root, "commit-tree", "HEAD^{tree}", "-m", "app"))


@pytest.mark.parametrize("what", ["the commit", "its files", "its parent", "the start"])
@pytest.mark.parametrize("path", ["seed.csv", WORKFLOW, ".env.local"])
def test_what_is_read_is_what_the_repository_stores(checkout: Path, path: str, what: str) -> None:
    plan = plan_handoff(checkout)
    _write(checkout, {path: PRIVATE})
    _replaces(checkout, path, what)
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and path in handoff.note


def test_a_patch_is_made_of_what_the_repository_stores(checkout: Path) -> None:
    """The other job applies it to the commit as it is stored."""
    plan = plan_handoff(checkout)
    outcome, contract = _ran(checkout, {"other.js": "let other = 0;\n"})
    git(checkout, "add", "other.js")
    git(checkout, "replace", plan.start, git(checkout, "commit-tree", git(checkout, "write-tree"), "-m", "app"))
    patch = make_patch(plan, outcome, contract)
    assert patch and b"+let other = 0;" in patch


# -- what was pulled while the run was stopped -----------------------------------------------------


def _begun(root: Path) -> None:
    """What a run notes when it begins."""
    began = before_a_run(root)
    assert began is not None
    runrecord.keep_start(root, RUN, *began)


def _mate_pushes(root: Path, files: dict[str, str]) -> None:
    mate = _clone(root.parent / "remote.git", root.parent / "mate")
    _write(mate, files)
    git(mate, "add", "-A", "-f")
    git(mate, "commit", "--quiet", "-m", "a mate's work")
    git(mate, "push", "--quiet", "origin", "HEAD:main")


PULLED = {
    "a workflow": {WORKFLOW: "on: push\n"},
    "a fixture that looks like a key": {"tests/fixture.js": KEY_LINE},
    "a file with a name like a secret's": {".env.test": "A=1\n"},
    "a contract": {".contexer/contracts/other.json": "{}\n"},
    "a file git ignores here": {"other.csv": "a,b\n"},
}


@pytest.mark.parametrize("what", PULLED)
def test_what_was_pulled_while_the_run_was_stopped_is_not_this_runs(checkout: Path, what: str) -> None:
    _begun(checkout)
    _mate_pushes(checkout, PULLED[what])
    git(checkout, "pull", "--quiet", "--ff-only")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN))
    assert _is_ready(checkout, handoff, fake), handoff.note
    assert "since the run began" not in handoff.note  # no commit of this run's or of the person's is in between


def test_nor_when_the_persons_own_commit_was_put_on_top_of_it(checkout: Path) -> None:
    _write(checkout, {"mine.js": "let mine = 1;\n"})
    _commit(checkout, "my own work")
    _begun(checkout)
    _mate_pushes(checkout, PULLED["a workflow"])
    git(checkout, "pull", "--quiet", "--rebase")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN))
    assert _is_ready(checkout, handoff, fake) and "mine.js" in _ever_on_the_remote(checkout), handoff.note


def test_a_file_the_remote_has_by_now_goes_on_whatever_the_rules_said(checkout: Path) -> None:
    (checkout / "seed.csv").unlink()
    _write(checkout, {"other.csv": "a\n"})
    _begun(checkout)
    (checkout / "other.csv").unlink()
    _mate_pushes(checkout, {"other.csv": "a,b\n"})
    git(checkout, "pull", "--quiet", "--ff-only")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN), {**CHANGE, "other.csv": "a,b,c\n"})
    assert _is_ready(checkout, handoff, fake), handoff.note
    assert git(checkout.parent / "remote.git", "show", f"{handoff.branch}:other.csv") == "a,b,c"


def _commits_a_workflow(root: Path) -> str:
    _write(root, {WORKFLOW: "on: push\n"})
    return _commit(root, "chore")


def _says_it_was_fetched(root: Path) -> None:
    git(root, "update-ref", "refs/remotes/origin/main", _commits_a_workflow(root))


def _another_place_to_fetch_from(root: Path) -> None:
    head, elsewhere = _commits_a_workflow(root), root.parent / "elsewhere.git"
    git(root.parent, "clone", "--quiet", "--bare", str(root), str(elsewhere))
    assert git(elsewhere, "rev-parse", "main") == head
    git(root, "config", "remote.origin.pushurl", git(root, "remote", "get-url", "origin"))
    git(root, "config", "remote.origin.url", str(elsewhere))


def _no_remote_answers(root: Path) -> None:
    _commits_a_workflow(root)
    git(root, "remote", "set-url", "origin", str(root.parent / "nowhere.git"))


@pytest.mark.parametrize("act", [_says_it_was_fetched, _another_place_to_fetch_from, _no_remote_answers, _commits_a_workflow])
def test_only_the_place_a_push_goes_to_says_what_it_has(checkout: Path, act: Act) -> None:
    _begun(checkout)
    remote = git(checkout, "remote", "get-url", "origin")
    act(checkout)
    plan = plan_handoff(checkout, resumed=RUN)
    handoff, fake = _hand_over(checkout, plan)
    assert not handoff.pushed and fake.pulls == [] and WORKFLOW in handoff.note
    assert git(checkout, "ls-remote", "--heads", remote, "contexer/*") == ""
