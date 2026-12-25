"""What is read before a push is what the push sends: the commits themselves, as the repository stores them.

A real checkout with a local bare remote, real hooks, and a fake GitHub API. No browser: the outcome is built by hand.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from contexer.contract import Contract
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
